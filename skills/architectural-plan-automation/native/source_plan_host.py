"""Owned AutoCAD single-session host for generic SourcePlan intake, writing, and renumbering."""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from functools import partial
import time
import uuid
import winreg
from pathlib import Path

from owned_plan_host import (
    prune_stale_runs,
    ps_command,
    restore_default_profile,
    trusted_only_worker_profile,
)
from plan_cad_mutex import PlanCadMutex
from plan_runtime_identity import check_load, digest, read, write_new


def _quoted(path):
    return '"' + Path(path).as_posix().replace('"', '') + '"'


class _NativeShutdownAccessViolation(ValueError):
    """All steps acknowledged; the owned process faulted during normal shutdown."""


def _verify_source_plan_isolation(session):
    if (session / 'problem.txt').exists():
        raise ValueError((session / 'problem.txt').read_text('utf-8-sig'))
    state = read(session / 'isolation-final.json')
    ok = (
        (session / 'done').is_file()
        and state.get('workerExited') is True
        and state.get('forcedTermination') is False
        and state.get('timedOut') is False
        and state.get('inputDesktopChanged') is False
        and state.get('workerForegroundEvents', 0) == 0
        and state.get('workerUserDesktopShowEvents', 0) == 0
        and not state.get('supervisorErrors')
    )
    code = state.get('workerExitCode')
    if (ok and code in (0xC0000005, -1073741819) and not state.get('stillRunningOwnedWorker')
            and read(session / 'quit/step.done.json').get('ok') is True):
        raise _NativeShutdownAccessViolation(f'隔离 SourcePlan 在退出阶段发生访问冲突（0xC0000005）：{session}')
    if not ok or code != 0:
        raise ValueError(f'隔离 SourcePlan 宿主未正常退出（{code}）：{session}')


def _atomic_write_text(path, content):
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(content, encoding='utf-8')
    os.replace(tmp, path)


CAPTION_BATCH_SIZE = 17


class SourcePlanSession:
    """Keep one isolated AutoCAD 2020 + TArch host alive across survey/write/captions/repair steps."""

    def __init__(self, workspace=None, *, dll_path=None, timeout_seconds=450):
        self.skill = Path(__file__).resolve().parents[1]
        self.workspace = Path(workspace).resolve() if workspace else self.skill
        self.host = self.workspace / 'host'
        self.machine = self.host / 'machine.json'
        self.config = read(self.machine)
        self.timeout_seconds = int(timeout_seconds)
        self.dll_module = Path(dll_path).resolve(strict=True) if dll_path else (self.skill / 'tools/SourcePlan.dll').resolve(strict=True)
        self.level_module = (self.skill / 'tools/SourcePlanLevel.arx').resolve(strict=True)
        self.ctrl = self.host / 'controller/启动隔离桌面宿主.ps1'
        self.nonce = uuid.uuid4().hex
        self.session = self.host / 'runs' / ('source-plan-' + self.nonce)
        self.stage = Path(self.config['stagingRoot']) / ('SourcePlan_' + self.nonce)
        self.owns_stage = False
        self.staged_dll = None
        self.staged_level = None
        self.proc = None
        self.log = None
        self.watcher = None
        self.step_count = 0
        self.closed = False
        self._cad_mutex = PlanCadMutex(owner_tag='source-plan-' + self.nonce, wait_seconds=10.0)

    def __enter__(self):
        self._cad_mutex.acquire()
        try:
            if os.environ.get('PLAN_DRAW_RELEASE_LOCK'):
                check_load(self.dll_module, 'tools/' + self.dll_module.name, owner=self.skill)
                check_load(self.level_module, 'tools/SourcePlanLevel.arx', owner=self.skill)
            self.session.mkdir(parents=True)
            (self.session / 'queue').mkdir()
            prune_stale_runs(self.session.parent, exclude=(self.session,))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.config['profileRegistry']) as key:
                self.config['previousDefaultProfile'] = winreg.QueryValue(key, None)
            self.config['profile'] = trusted_only_worker_profile(self.config)
            self.config.update(session=str(self.session), nonce=self.nonce)
            write_new(self.session / 'worker-config.json', self.config)
            self.stage.mkdir()
            self.owns_stage = True
            self.staged_dll = self.stage / self.dll_module.name
            shutil.copyfile(self.dll_module, self.staged_dll)
            if digest(self.staged_dll) != digest(self.dll_module):
                raise ValueError('SourcePlan DLL staging identity mismatch')
            self.staged_level = self.stage / self.level_module.name
            shutil.copyfile(self.level_module, self.staged_level)
            if digest(self.staged_level) != digest(self.level_module):
                raise ValueError('SourcePlanLevel ARX staging identity mismatch')
            (self.stage / 'job.txt').write_text(str(self.session), 'utf-8-sig')
            for name, asset in self.config.get('fonts', {}).items():
                shutil.copyfile(asset, self.session / name)
            sysdir = Path(self.config['supportComponent']).parent.parent / 'SYS'
            script = [
                '(setenv "ACAD" (strcat ' + _quoted(self.session) + ' ";" ' + _quoted(sysdir) + ' ";" (getenv "ACAD")))',
                '(setvar "FILEDIA" 0)',
                '(setvar "BACKGROUNDPLOT" 0)',
                '(setvar "QAFLAGS" 2)',
                '(if (not (member "tch_kernal.arx" (arx))) (arxload ' + _quoted(self.config['supportComponent']) + ' nil))',
            ]
            for dep in ('tch_kerncmd.arx', 'tch_annotate.arx', 'tch_public.arx', 'tch_stair.arx'):
                dep_path = Path(self.config['supportComponent']).parent / dep
                if dep_path.is_file():
                    script.append('(arxload ' + _quoted(dep_path) + ' nil)')
            result_log = _quoted(self.session / 'level-load.txt')
            script.append('(setq sourceplanload (arxload ' + _quoted(self.staged_level) + ' "FAILED"))')
            script.append(
                '(progn (setq plancheckfile (open ' + result_log + ' "w")) '
                '(princ (list sourceplanload (arx) (getcname "SOURCEPLANLEVEL")) plancheckfile) '
                '(close plancheckfile))'
            )
            script.append('(command "_.NETLOAD" ' + _quoted(self.staged_dll) + ')')
            script.append('SOURCEPLANSESSION')
            boot = self.session / 'plan.scr'
            boot.write_bytes(('\r\n'.join(script) + '\r\n').encode('mbcs'))
            args = ps_command(
                self.ctrl,
                '-RunDirectory', self.session,
                '-BootScriptPath', boot,
                '-Template', self.config['template'],
                '-Profile', self.config['profile'],
                '-AcadPath', self.config['acadPath'],
                '-Nonce', self.nonce,
                '-CloseOwnStartupTips',
                '-TimeoutSeconds', str(self.timeout_seconds),
            )
            self.log = (self.session / 'launcher.log').open('wb')
            self.proc = subprocess.Popen(
                args,
                stdout=self.log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._wait_ready(160)
            return self
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def _ensure_font_watcher(self):
        if self.watcher is None and (self.session / 'isolation-host-receipt.json').exists():
            helper = self.skill / 'tools/continue-owned-font-prompt.ps1'
            if helper.is_file():
                self.watcher = subprocess.Popen(
                    ps_command(helper, '-Session', self.session, '-Watch'),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )

    def _ack_startup_tip(self):
        helper = self.skill / 'tools/ack-owned-update-failure.ps1'
        if helper.is_file() and (self.session / 'isolation-host-receipt.json').exists():
            subprocess.run(
                ps_command(helper, '-Session', self.session),
                stdout=self.log,
                stderr=subprocess.STDOUT,
                timeout=12,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

    def _wait_ready(self, seconds):
        ready_file = self.session / 'session-ready.json'
        deadline = time.monotonic() + seconds
        next_ack = time.monotonic() + 10
        while time.monotonic() < deadline:
            if (self.session / 'problem.txt').exists():
                raise ValueError((self.session / 'problem.txt').read_text('utf-8-sig'))
            self._ensure_font_watcher()
            if ready_file.is_file():
                try:
                    if read(ready_file).get('ready') is True:
                        return
                except (OSError, ValueError):
                    pass
            if self.proc.poll() is not None:
                raise RuntimeError('自有 SourcePlan CAD 宿主提前退出：' + str(self.session))
            if time.monotonic() >= next_ack:
                next_ack = time.monotonic() + 15
                self._ack_startup_tip()
            time.sleep(0.15)
        raise TimeoutError('等待 SourcePlan CAD 会话就绪超时：' + str(self.session))

    def _dispatch_step(self, op, step_dir, timeout_seconds=360):
        step_id = uuid.uuid4().hex
        _atomic_write_text(
            self.session / 'queue/step.json',
            json.dumps({'id': step_id, 'op': op, 'dir': str(step_dir)}, ensure_ascii=False),
        )
        done_file = step_dir / 'step.done.json'
        deadline = time.monotonic() + timeout_seconds
        next_ack = time.monotonic() + 10
        while time.monotonic() < deadline:
            self._ensure_font_watcher()
            if (self.session / 'problem.txt').exists():
                raise ValueError((self.session / 'problem.txt').read_text('utf-8-sig'))
            if done_file.is_file():
                try:
                    reply = read(done_file)
                except (OSError, ValueError):
                    time.sleep(0.05)
                    continue
                if reply.get('id') != step_id:
                    raise RuntimeError('SourcePlan 步骤回执身份不符：' + str(step_dir))
                if reply.get('ok') is not True:
                    raise ValueError(reply.get('error') or 'SourcePlan 步骤执行失败')
                return reply
            if self.proc.poll() is not None:
                raise RuntimeError('SourcePlan CAD 宿主意外退出：' + str(self.session))
            if time.monotonic() >= next_ack:
                next_ack = time.monotonic() + 15
                self._ack_startup_tip()
            time.sleep(0.1)
        raise TimeoutError(f'等待 SourcePlan 步骤 {op} 超时：{step_dir}')

    def _execute_one(self, op, source, output, extra=()):
        if op not in ('survey', 'write', 'captions', 'repair'):
            raise ValueError('Unsupported SourcePlan op: ' + str(op))
        src = Path(source).resolve(strict=True)
        out = Path(output).resolve()
        out.mkdir(parents=True, exist_ok=False)
        (out / 'session.txt').write_text(str(self.session), 'utf8')
        self.step_count += 1
        step_dir = self.session / f'step-{self.step_count:03d}'
        step_dir.mkdir(parents=True)
        sha = digest(src)
        started = time.time()
        shutil.copyfile(src, step_dir / 'work.dwg')
        if digest(step_dir / 'work.dwg') != sha:
            raise ValueError('工作副本 SHA-256 校验失败')
        for item in extra:
            if isinstance(item, (tuple, list)):
                src_res, target_name = Path(item[0]).resolve(strict=True), str(item[1])
            else:
                src_res = Path(item).resolve(strict=True)
                target_name = src_res.name
            shutil.copy2(src_res, step_dir / target_name)

        self._dispatch_step(op, step_dir)

        fixed_names = [
            'objects.jsonl', 'tables.json', 'view.pdf', 'candidate.dwg',
            'written.json', 'rooms.json', 'furniture.json',
            'module-readback.sha256', 'renumbered.json', 'survey.json',
            'dimensions.tsv', 'native-levels.log', 'stage.log', 'stairs.json',
            'caption-references.json', 'repair-summary.json', 'columns-replaced.json',
            'actual-dimension-styles.json', 'dim-western-before.json', 'glyph-measurement.json',
        ]
        matched_names = list(fixed_names)
        for pat in ('list-*.txt', 'command-caption-*.txt'):
            matched_names.extend(f.name for f in sorted(step_dir.glob(pat)))
        products = {}
        for name in matched_names:
            candidate_file = step_dir / name
            if candidate_file.is_file():
                shutil.copyfile(candidate_file, out / name)
                products[name] = digest(out / name)
        if digest(src) != sha:
            raise ValueError('原文件在作业期间发生变化')
        if op in ('write', 'captions', 'repair'):
            if not (out / 'module-readback.sha256').is_file():
                raise ValueError('缺少写入模块回读指纹')
            if (out / 'module-readback.sha256').read_text('utf-8-sig').strip().upper() != digest(self.staged_dll):
                raise ValueError('managed writer load identity differs')
        write_new(
            out / 'receipt.json',
            {
                'source': str(src),
                'sourceSHA256': sha,
                'workerSHA256': digest(self.dll_module),
                'levelWorkerSHA256': digest(self.level_module),
                'mode': op,
                'session': str(self.session),
                'seconds': round(time.time() - started, 2),
                'products': products,
            },
        )
        return out / 'receipt.json'

    def execute(self, op, source, output, extra=()):
        return _run_plan_steps(op, source, output, extra, self._execute_one)

    def __exit__(self, exc_type, exc, tb):
        if self.closed:
            return
        self.closed = True
        try:
            if (
                self.proc is not None
                and self.proc.poll() is None
                and (self.session / 'session-ready.json').is_file()
            ):
                quit_dir = self.session / 'quit'
                quit_dir.mkdir(exist_ok=True)
                try:
                    self._dispatch_step('quit', quit_dir, timeout_seconds=35 if exc_type is None else 15)
                    self.proc.wait(timeout=35 if exc_type is None else 15)
                except (OSError, RuntimeError, ValueError, TimeoutError, subprocess.SubprocessError):
                    pass
            if (
                self.proc is not None
                and (self.session / 'isolation-host-receipt.json').exists()
                and not (self.session / 'isolation-final.json').exists()
            ):
                subprocess.run(
                    ps_command(self.ctrl, '-RunDirectory', self.session, '-ExpectedNonce', self.nonce, '-StopOwnedWorker'),
                    stdout=self.log or subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    timeout=45,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if self.proc.poll() is None:
                    self.proc.wait(timeout=15)
        finally:
            try:
                if self.watcher is not None and self.watcher.poll() is None:
                    self.watcher.terminate()
                    try:
                        self.watcher.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        pass
                if self.log is not None:
                    self.log.close()
                if (self.session / 'isolation-final.json').is_file():
                    restore_default_profile(self.session)
                if self.owns_stage and self.stage.exists():
                    for name in ('job.txt', self.dll_module.name, self.level_module.name):
                        (self.stage / name).unlink(missing_ok=True)
                    try:
                        self.stage.rmdir()
                    except OSError:
                        pass
            finally:
                self._cad_mutex.release()
        if exc_type is None:
            _verify_source_plan_isolation(self.session)


def _run_plan_steps(op, source, output, extra, execute_one):
    if op != 'captions':
        return execute_one(op, source, output, extra)
    plan_item = next(
        (
            item for item in extra
            if (isinstance(item, (tuple, list)) and len(item) >= 2 and item[1] == 'plan.json')
            or (not isinstance(item, (tuple, list)) and Path(item).name == 'plan.json')
        ),
        None,
    )
    has_repair_json = any(
        (isinstance(item, (tuple, list)) and len(item) >= 2 and item[1] == 'project-repair.json')
        or (not isinstance(item, (tuple, list)) and Path(item).name == 'project-repair.json')
        for item in extra
    )
    if plan_item is None or has_repair_json:
        return execute_one(op, source, output, extra)
    plan_path = Path(plan_item[0] if isinstance(plan_item, (tuple, list)) else plan_item).resolve(strict=True)
    plan = read(plan_path)
    new_rows = [row for row in plan.get('captions', []) if row.get('newNumber')]
    new_rows.sort(key=lambda row: 1 if str(row.get('kind', '')).lower() in ('opening', 'hole', 'wall-opening') else 0)
    if len(new_rows) <= CAPTION_BATCH_SIZE:
        return execute_one(op, source, output, extra)

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    current = Path(source).resolve(strict=True)
    start_hash = digest(current)
    started = time.time()
    numbers = {}
    bound_refs = {}
    products = {}
    proof = []
    extra_others = [item for item in extra if item is not plan_item]
    for start in range(0, len(new_rows), CAPTION_BATCH_SIZE):
        batch_index = 1 + start // CAPTION_BATCH_SIZE
        chunk = new_rows[start:start + CAPTION_BATCH_SIZE]
        batch = folder / f'batch-{batch_index}'
        spec = folder / f'plan-{batch_index}.json'
        write_new(spec, dict(plan, captions=chunk))
        batch_extra = [(spec, 'plan.json'), *extra_others]
        rec = read(execute_one(op, current, batch, batch_extra))
        if rec['sourceSHA256'] != digest(current) or rec['products']['candidate.dwg'] != digest(batch / 'candidate.dwg'):
            raise ValueError('门窗分组读写指纹不符')
        observed = read(batch / 'renumbered.json')
        expected_handles = {r['handle'] for r in chunk}
        if set(observed) != expected_handles or set(observed) & set(numbers):
            raise ValueError('门窗分组对象数或句柄不符')
        numbers.update(observed)
        ref_file = batch / 'caption-references.json'
        if ref_file.is_file():
            bound_refs.update(read(ref_file))
        for pat in ('list-relabelled-*.txt', 'command-caption-*.txt'):
            for p in sorted(batch.glob(pat)):
                shutil.copyfile(p, folder / p.name)
                products[p.name] = digest(folder / p.name)
        proof.append({
            'receiptSHA256': digest(batch / 'receipt.json'), 'session': rec['session'],
            'input': rec['sourceSHA256'],
            'output': rec['products']['candidate.dwg'],
        })
        current = batch / 'candidate.dwg'

    for name in ('candidate.dwg', 'module-readback.sha256', 'session.txt'):
        shutil.copyfile(current.parent / name, folder / name)
        products[name] = digest(folder / name)
    write_new(folder / 'renumbered.json', numbers)
    products['renumbered.json'] = digest(folder / 'renumbered.json')
    write_new(folder / 'caption-references.json', bound_refs)
    products['caption-references.json'] = digest(folder / 'caption-references.json')
    if digest(source) != start_hash or products['candidate.dwg'] != proof[-1]['output']:
        raise ValueError('门窗前后版本不符')
    write_new(
        folder / 'receipt.json',
        dict(
            source=str(source),
            sourceSHA256=start_hash,
            workerSHA256=rec['workerSHA256'],
            levelWorkerSHA256=rec['levelWorkerSHA256'],
            mode=op,
            session=rec['session'],
            seconds=round(time.time() - started, 2),
            products=products,
            batches=proof,
        ),
    )
    return folder / 'receipt.json'


def run_generation_step(workspace, op, source, output, extra=()):
    """Run the writer and each caption batch in their own serial, verified CAD process."""
    return _run_plan_steps(op, source, output, extra, partial(_run_owned_stage, workspace))


def _run_owned_stage(workspace, action, input_file, output_dir, assets):
    folder = Path(output_dir).resolve()
    if folder.exists():
        raise FileExistsError(folder)
    folder.parent.mkdir(parents=True, exist_ok=True)
    input_sha = digest(input_file)
    for attempt in (1, 2):
        if digest(input_file) != input_sha:
            raise ValueError('原生阶段输入指纹已变化：' + str(input_file))
        cad = SourcePlanSession(workspace)
        with tempfile.TemporaryDirectory(dir=folder.parent, prefix='.source-stage-') as temp:
            pending = Path(temp) / 'output'
            try:
                with cad:
                    cad._execute_one(action, input_file, pending, assets)
            except _NativeShutdownAccessViolation as err:
                failure = dict(operation=action, attempt=attempt, inputSHA256=input_sha,
                               shutdown=read(cad.session / 'isolation-final.json'), reason=str(err))
                write_new(folder.parent / f'{folder.name}-rejected-{cad.nonce}.json', failure)
                if attempt == 2:
                    raise
                continue
            receipt = read(pending / 'receipt.json')
            if (receipt['sourceSHA256'] != input_sha or digest(input_file) != input_sha
                    or digest(pending / 'candidate.dwg') != receipt['products']['candidate.dwg']):
                raise ValueError('独立原生阶段输入输出指纹不符：' + str(folder))
            # Keep permanent copies of the actual process identity and shutdown proof.
            for name in ('isolation-host-receipt.json', 'isolation-final.json'):
                shutil.copyfile(cad.session / name, pending / name)
            lock = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
            write_new(pending / 'owned-step.json', dict(
                releaseSHA256=digest(lock) if lock else None, nativeReceiptSHA256=digest(pending / 'receipt.json'),
                launchSHA256=digest(pending / 'isolation-host-receipt.json'),
                shutdownSHA256=digest(pending / 'isolation-final.json'), attempts=attempt))
            pending.rename(folder)
            return folder / 'receipt.json'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('job', type=Path)
    parser.add_argument('dll', type=Path)
    parser.add_argument('action', choices=('SOURCEPLANSURVEY', 'SOURCEPLANWRITE', 'SOURCEPLANCAPTIONS', 'SOURCEPLANREPAIR'))
    parser.add_argument('extra', nargs='*')
    args = parser.parse_args(argv)
    op_map = {
        'SOURCEPLANSURVEY': 'survey',
        'SOURCEPLANWRITE': 'write',
        'SOURCEPLANCAPTIONS': 'captions',
        'SOURCEPLANREPAIR': 'repair',
    }
    skill = Path(os.environ.get('SOURCE_PLAN_RUNTIME', str(Path(__file__).resolve().parents[1]))).resolve(strict=True)
    with SourcePlanSession(skill, dll_path=args.dll) as cad:
        cad.execute(op_map[args.action], args.source, args.job, extra=args.extra)


if __name__ == '__main__':
    main()
