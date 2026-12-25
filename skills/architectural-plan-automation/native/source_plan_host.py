"""Owned AutoCAD single-session host for generic SourcePlan intake, writing, and renumbering."""
import argparse
from contextlib import ExitStack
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
    cad_serial_guard,
    cleanup_stale_profile_pointer,
    default_cache_runs_dir,
    prune_stale_runs,
    ps_command,
    restore_default_profile,
    trusted_only_worker_profile,
    wait_for_owned_quit,
    verify_owned_quit,
)
from plan_runtime_identity import check_load, digest, read, read_machine, write_new


def _quoted(path):
    return '"' + Path(path).as_posix().replace('"', '') + '"'


class _NativeShutdownAccessViolation(ValueError):
    """All steps acknowledged; the owned process faulted during normal shutdown."""


def _read_launcher_log(path: Path) -> str:
    """Read launcher.log bytes written by Windows PowerShell (UTF-8 or GB18030)."""
    raw = path.read_bytes()
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('gb18030', errors='replace')


def _is_shutdown_av_modal_stop(session: Path, state: dict) -> bool:
    """Return True only when exit code 70 is an attested post-step shutdown AV modal dialog."""
    if state.get('workerExitCode') != 70:
        return False
    if not (
        state.get('workerExited') is True
        and state.get('stillRunningOwnedWorker') is False
        and state.get('timedOut') is False
        and state.get('inputDesktopChanged') is False
        and state.get('workerForegroundEvents', 0) == 0
        and state.get('workerUserDesktopShowEvents', 0) == 0
        and not state.get('supervisorErrors')
        and state.get('userCadTouched') is not True
    ):
        return False

    active_file = session / 'queue' / 'step.active.json'
    if not active_file.is_file():
        return False
    try:
        if read(active_file).get('op') != 'quit':
            return False
    except (OSError, ValueError):
        return False

    step_dirs = sorted(p for p in session.glob('step-*') if p.is_dir())
    if not step_dirs:
        return False
    for step_dir in step_dirs:
        done_file = step_dir / 'step.done.json'
        if not done_file.is_file():
            return False
        try:
            if read(done_file).get('ok') is not True:
                return False
        except (OSError, ValueError):
            return False

    log_file = session / 'launcher.log'
    if not log_file.is_file():
        return False
    log_text = _read_launcher_log(log_file)
    if 'Unhandled Access Violation' not in log_text:
        return False
    return any(marker in log_text for marker in ('AutoCAD 错误中断', 'DIALOG title=[AutoCAD', 'Fatal Error'))


def _verify_source_plan_isolation(session):
    if (session / 'problem.txt').exists():
        raise ValueError((session / 'problem.txt').read_text('utf-8-sig'))
    state = read(session / 'isolation-final.json')
    ok = (
        (session / 'done').is_file()
        and state.get('workerExited') is True
        and state.get('stillRunningOwnedWorker') is False
        and state.get('forcedTermination') is False
        and state.get('timedOut') is False
        and state.get('inputDesktopChanged') is False
        and state.get('workerForegroundEvents', 0) == 0
        and state.get('workerUserDesktopShowEvents', 0) == 0
        and not state.get('supervisorErrors')
    )
    code = state.get('workerExitCode')
    if (ok and code in (0xC0000005, -1073741819)
            and read(session / 'quit/step.done.json').get('ok') is True):
        raise _NativeShutdownAccessViolation(f'隔离 SourcePlan 在退出阶段发生访问冲突（0xC0000005）：{session}')
    if _is_shutdown_av_modal_stop(session, state):
        raise _NativeShutdownAccessViolation(
            f'隔离 SourcePlan 在退出阶段弹出访问冲突中断框（70）：{session}'
        )
    if not ok or code != 0:
        raise ValueError(f'隔离 SourcePlan 宿主未正常退出（{code}）：{session}')
    verify_owned_quit(session, state)


def _atomic_write_text(path, content):
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(content, encoding='utf-8')
    os.replace(tmp, path)


def project_caption_batch_size(spec):
    if 'captionBatchSize' not in spec:
        return None
    limit=spec['captionBatchSize']
    if type(limit) is not int or not 5 <= limit <= 40:
        raise ValueError('项目编号批量须为 5 到 40 的整数')
    return limit


def _configured_caption_batch_size(default=17):
    raw = os.environ.get('PLAN_CAPTION_BATCH_SIZE')
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(5, min(40, val))


CAPTION_BATCH_SIZE = 17
# Bound each isolated host by the same native limit as a complete small job.
CAPTION_SINGLE_LIMIT = 40


def _caption_chunks(rows, limit, balanced):
    if not balanced:
        return [rows[i:i+limit] for i in range(0,len(rows),limit)]
    count = (len(rows)+limit-1)//limit
    size,extra = divmod(len(rows),count)
    offsets = [i*size+min(i,extra) for i in range(count+1)]
    return [rows[a:b] for a,b in zip(offsets,offsets[1:])]


def _restored_frame(heartbeat, owner):
    """A heartbeat is a scheduling hint only. The exit receipt is still mandatory."""
    if (heartbeat.get('contract')!='stage1.isolated-host-heartbeat.v1'
            or any(heartbeat.get(k)!=owner.get(k) for k in ('processId','session','nonce'))
            or heartbeat.get('workerExited') is not False or heartbeat.get('monitorError')
            or heartbeat.get('timedOut') or heartbeat.get('inputDesktopChanged')):
        return None
    visible = [w for w in heartbeat.get('latestWindows') or ()
               if w.get('Visible') and w.get('Pid')==owner['processId']
               and w.get('EnumerationDesktop')==owner['desktopName']]
    if any(w.get('ClassName')=='#32770' for w in visible):
        return None
    frames = [w for w in visible if str(w.get('ClassName')).startswith('AfxMDIFrame')]
    if len(frames)!=1 or not frames[0].get('Hwnd'):
        return None
    text = str(frames[0].get('Title') or '').casefold()
    if not text or 'work.dwg' in text:
        return None
    return frames[0]['Hwnd'],text


class SourcePlanSession:
    """Keep one isolated AutoCAD 2020 + TArch host alive across survey/write/captions/repair steps."""

    def __init__(self, workspace=None, *, dll_path=None, timeout_seconds=450):
        self.skill = Path(__file__).resolve().parents[1]
        self.workspace = Path(workspace).resolve() if workspace else self.skill
        self.host = self.workspace / 'host'
        self.machine = self.host / 'machine.json'
        self.config = read_machine(self.machine)
        self.timeout_seconds = int(timeout_seconds)
        self.dll_module = Path(dll_path).resolve(strict=True) if dll_path else (self.skill / 'tools/SourcePlan.dll').resolve(strict=True)
        self.level_module = (self.skill / 'tools/SourcePlanLevel.arx').resolve(strict=True)
        self.ctrl = self.host / 'controller/启动隔离桌面宿主.ps1'
        self.nonce = uuid.uuid4().hex
        self.session = default_cache_runs_dir(self.workspace) / ('source-plan-' + self.nonce)
        self.stage = Path(self.config['stagingRoot']) / ('SourcePlan_' + self.nonce)
        self.owns_stage = False
        self.staged_dll = None
        self.staged_level = None
        self.proc = None
        self.log = None
        self.watcher = None
        self.generation_sequence = False
        self.step_count = 0
        self.closed = False
        self.entered = False
        self.profile_leases = ExitStack()

    def __enter__(self):
        if self.closed or self.entered:
            raise RuntimeError("隔离宿主会话不能重复进入")
        self.profile_leases.enter_context(cad_serial_guard(wait_seconds=60 if os.environ.get('PLAN_DRAW_RELEASE_LOCK') else 0))
        self.entered = True
        try:
            if os.environ.get('PLAN_DRAW_RELEASE_LOCK'):
                check_load(self.dll_module, 'tools/' + self.dll_module.name, owner=self.skill)
                check_load(self.level_module, 'tools/SourcePlanLevel.arx', owner=self.skill)
            self.session.mkdir(parents=True)
            (self.session / 'queue').mkdir()
            prune_stale_runs(self.session.parent, exclude=(self.session,))
            cleanup_stale_profile_pointer(self.config, self.session.parent)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.config['profileRegistry']) as key:
                self.config['previousDefaultProfile'] = winreg.QueryValue(key, None)
            self.config['profile'] = trusted_only_worker_profile(self.config, self.profile_leases, self.session)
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
                '-SampleMilliseconds', '240',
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
            try:
                subprocess.run(
                    ps_command(helper, '-Session', self.session),
                    stdout=self.log,
                    stderr=subprocess.STDOUT,
                    timeout=12,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except subprocess.TimeoutExpired:
                # A shell timeout says nothing about the CAD command. Poll its own
                # identity-bound receipt, keeping the original command deadline.
                with (self.session / 'prompt-timeouts.log').open('a',encoding='utf8') as log:
                    log.write(str(time.time())+' owned update prompt helper timed out\n')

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
                        level_log = self.session / 'level-load.txt'
                        if not level_log.is_file():
                            raise RuntimeError('SourcePlan 启动校验失败：未生成 level-load.txt（AutoLISP 启动脚本可能提前中断）：' + str(self.session))
                        loaded_text = level_log.read_text('utf-8-sig', errors='ignore').lower()
                        if 'sourceplanlevel' not in loaded_text or '"failed"' in loaded_text or '(failed ' in loaded_text:
                            raise RuntimeError('原生标高模块 SourcePlanLevel.arx 加载失败：' + str(level_log))
                        kerncmd = Path(self.config['supportComponent']).parent / 'tch_kerncmd.arx'
                        if kerncmd.is_file() and 'tch_kerncmd.arx' not in loaded_text:
                            raise RuntimeError(
                                '天正命令模块 tch_kerncmd.arx 未加载（可能因隔离 CAD 配置 ACAD 搜索路径超长截断）：'
                                + str(level_log)
                            )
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
        next_ack = time.monotonic() + 60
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
        staged_resources, locked = {}, {}
        if extra and os.environ.get('PLAN_DRAW_RELEASE_LOCK'):
            lock = os.environ['PLAN_DRAW_RELEASE_LOCK']
            if os.environ.get('PLAN_DRAW_RELEASE_SHA') and digest(lock) != os.environ['PLAN_DRAW_RELEASE_SHA']:
                raise ValueError('写图资源作业锁已变化')
            version = read(lock)
            locked = {Path(v['path']).resolve(): v['sha256'] for v in version['inputs'].values()}
            locked.update({(self.skill / name).resolve(): sha for name, sha in
                           (version.get('entryFiles') or version['files']).items() if name.startswith('assets/')})
        for item in extra:
            if isinstance(item, (tuple, list)):
                src_res, target_name = Path(item[0]).resolve(strict=True), str(item[1])
            else:
                src_res = Path(item).resolve(strict=True)
                target_name = src_res.name
            target = step_dir / target_name
            expected = locked.get(src_res) or digest(src_res)
            shutil.copy2(src_res, target)
            staged_resources[target_name] = digest(target)
            if staged_resources[target_name] != expected:
                raise ValueError('写图资源实际副本与锁定指纹不符：' + str(src_res))

        for name in ('plan.json', 'project-repair.json'):
            if name in staged_resources:
                if name == 'project-repair.json':
                    repair = read(step_dir/name)
                    if repair.get('furnitureSets') and repair.get('originalSHA256') != sha:
                        raise ValueError('组合家具的源图指纹不符')
                from door_flip import check_staged_captions
                check_staged_captions(read(step_dir / name))
        reply = self._dispatch_step(op, step_dir)

        fixed_names = [
            'objects.jsonl', 'tables.json', 'view.pdf', 'candidate.dwg',
            'written.json', 'rooms.json', 'furniture.json', 'openings-added.json', 'coincident-lines.json',
            'module-readback.sha256', 'renumbered.json', 'survey.json',
            'dimensions.tsv', 'native-levels.log', 'stage.log', 'stairs.json',
            'caption-references.json', 'repair-summary.json', 'columns-replaced.json',
            'actual-dimension-styles.json', 'dim-western-before.json', 'glyph-measurement.json', 'node-tests.json',
        ]
        if self.generation_sequence:
            fixed_names.append('step.done.json')
        matched_names = list(fixed_names)
        for pat in ('list-*.txt', 'command-caption-*.txt', 'stair-write-*.json', 'stair-controls-*.json'):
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
                'resourceSHA256': staged_resources,
                **({'sessionStep': dict(index=self.step_count, id=reply['id'])} if self.generation_sequence else {}),
            },
        )
        return out / 'receipt.json'

    def execute(self, op, source, output, extra=()):
        return _run_plan_steps(op, source, output, extra, self._execute_one)

    def _settle_before_quit(self):
        # StepEnd acknowledges CloseAndDiscard before returning to the CAD event loop.
        # Observe the restored frame across fresh samples from our own controller.
        start = time.monotonic()
        info = dict(nonce=self.nonce,step=self.step_count,stableSamples=0,state='bounded-wait')
        try:
            owner = read(self.session/'isolation-host-receipt.json')
            if (owner.get('nonce')!=self.nonce or owner.get('session')!=str(self.session)
                    or not owner.get('desktopName') or not owner.get('processId')):
                return
            info['pid'] = owner['processId']
            frame = last = None
            while time.monotonic()-start < 4 and self.proc.poll() is None:
                if (self.session/'problem.txt').exists():
                    break
                try:
                    pulse = read(self.session/'isolation-host-heartbeat.json')
                    count = pulse.get('sampleCount')
                    if type(count) is int and (last is None or count>last):
                        current = _restored_frame(pulse,owner)
                        if last is not None:
                            same = current and current==frame and count==last+1
                            info['stableSamples'] = info['stableSamples']+1 if same else int(bool(current))
                            if info['stableSamples']>=3:
                                info.update(state='restored',lastSample=count,hwnd=current[0])
                                break
                        last,frame = count,current
                except (OSError,ValueError,TypeError,AttributeError,KeyError):
                    frame = None
                    info['stableSamples'] = 0
                time.sleep(.04)
            info['waitMS'] = round((time.monotonic()-start)*1000)
            _atomic_write_text(self.session/'shutdown-guard.json',json.dumps(info))
        except (OSError,ValueError,TypeError,AttributeError,KeyError):
            # Missing telemetry must not prevent orderly shutdown or grant acceptance.
            pass

    def __exit__(self, exc_type, exc, tb):
        if self.closed:
            return
        self.closed = True
        with self.profile_leases:
            self._shutdown(exc_type)

    def _shutdown(self, exc_type):
        try:
            if (
                self.proc is not None
                and self.proc.poll() is None
                and (self.session / 'session-ready.json').is_file()
            ):
                quit_dir = self.session / 'quit'
                quit_dir.mkdir(exist_ok=True)
                try:
                    # A failed drawing step still has to leave the document and
                    # satisfy the same idle guard as a successful one.
                    if self.step_count:
                        self._settle_before_quit()
                    self._dispatch_step('quit', quit_dir, timeout_seconds=60)
                    wait_for_owned_quit(self.proc, self._ack_startup_tip, 35)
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
            finally:
                try:
                    restore_default_profile(self.session)
                except OSError:
                    pass
            if self.owns_stage and self.stage.exists():
                for name in ('job.txt', self.dll_module.name, self.level_module.name):
                    (self.stage / name).unlink(missing_ok=True)
                try:
                    self.stage.rmdir()
                except OSError:
                    pass
        if exc_type is None:
            _verify_source_plan_isolation(self.session)


def _run_plan_steps(op, source, output, extra, execute_one, *, isolated_once=None):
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
    if len({r['handle'] for r in new_rows}) != len(new_rows):
        raise ValueError('门窗编号清单有重复句柄')
    project_limit = project_caption_batch_size(plan)
    batch_size = project_limit or _configured_caption_batch_size(CAPTION_BATCH_SIZE)
    if len(new_rows) <= batch_size:
        return execute_one(op, source, output, extra)

    recovered = False
    if (project_limit is None and isolated_once is not None and not os.environ.get('PLAN_CAPTION_BATCH_SIZE','').strip()
            and len(new_rows) <= CAPTION_SINGLE_LIMIT):
        # Keep a complete small schedule in one owned session. Never carry a
        # rejected DWG into the retry. Only a proven shutdown AV can regroup.
        original = digest(source), digest(plan_path)
        try:
            return isolated_once(op, source, output, extra)
        except _NativeShutdownAccessViolation:
            if original != (digest(source), digest(plan_path)) or Path(output).exists():
                raise ValueError('编号重分组前输入已变化或已有输出')
            recovered = True
            execute_one = isolated_once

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
    balanced = (project_limit is None and isolated_once is not None and not recovered and len(new_rows)>CAPTION_SINGLE_LIMIT
                and not os.environ.get('PLAN_CAPTION_BATCH_SIZE','').strip())
    chunks = _caption_chunks(new_rows, CAPTION_SINGLE_LIMIT if balanced else batch_size, balanced)
    plan_sha = digest(plan_path)
    for batch_index,chunk in enumerate(chunks,1):
        batch = folder / f'batch-{batch_index}'
        spec = folder / f'plan-{batch_index}.json'
        write_new(spec, dict(plan, captions=chunk))
        batch_extra = [(spec, 'plan.json'), *extra_others]
        run = isolated_once if balanced else execute_one
        pinned = digest(current),digest(spec)
        if pinned[0] != (proof[-1]['output'] if proof else start_hash) or digest(plan_path)!=plan_sha:
            raise ValueError('门窗分批前输入已变化')
        try:
            rec = read(run(op, current, batch, batch_extra))
        except _NativeShutdownAccessViolation:
            # Only the rejected batch is split. Never reuse its output or replay accepted batches.
            if (not balanced or recovered or len(chunk)<=CAPTION_BATCH_SIZE or batch.exists()
                    or pinned!=(digest(current),digest(spec)) or digest(plan_path)!=plan_sha):
                raise
            recovered=True
            spec.rename(folder/f'rejected-plan-{batch_index}.json')
            remaining = [row for group in chunks[batch_index-1:] for row in group]
            chunks[batch_index-1:] = _caption_chunks(remaining,CAPTION_BATCH_SIZE,False)
            chunk = chunks[batch_index-1]
            write_new(spec,dict(plan,captions=chunk))
            pinned = digest(current),digest(spec)
            rec = read(run(op,current,batch,batch_extra))
        if pinned!=(digest(current),digest(spec)) or digest(plan_path)!=plan_sha:
            raise ValueError('门窗分批期间输入已变化')
        if rec['sourceSHA256'] != digest(current) or rec['products']['candidate.dwg'] != digest(batch / 'candidate.dwg'):
            raise ValueError('门窗分组读写指纹不符')
        if (rec.get('mode') != 'captions' or rec['resourceSHA256']['plan.json'] != digest(spec)
                or rec['products']['renumbered.json'] != digest(batch / 'renumbered.json')):
            raise ValueError('门窗分组计划或编号回执指纹不符')
        if proof and modules != (rec['workerSHA256'],rec['levelWorkerSHA256']):
            raise ValueError('门窗分组执行模块不一致')
        modules = rec['workerSHA256'],rec['levelWorkerSHA256']
        observed = read(batch / 'renumbered.json')
        expected_handles = {r['handle'] for r in chunk}
        if set(observed) != expected_handles or set(observed) & set(numbers):
            raise ValueError('门窗分组对象数或句柄不符')
        numbers.update(observed)
        ref_file = batch / 'caption-references.json'
        refs = {}
        if ref_file.is_file():
            if rec['products'].get(ref_file.name) != digest(ref_file):
                raise ValueError('门窗分组引用凭据不符')
            refs = read(ref_file)
            bound_refs.update(refs)
        for row in chunk:
            h = row['handle']
            if observed[h] != row['number'] and not (observed[h] == '' and h in refs):
                raise ValueError('门窗分组实读编号不符 '+h)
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
            batches=proof, regroupedAfterShutdown=recovered,
        ),
    )
    return folder / 'receipt.json'


def run_generation_step(workspace, op, source, output, extra=()):
    """Run the writer and each caption batch in their own serial, verified CAD process."""
    return _run_plan_steps(op, source, output, extra, partial(_run_owned_stage, workspace),
                           isolated_once=partial(_run_owned_stage, workspace, single_attempt=True))


def _seal_step(cad, folder, attempt, **details):
    if isinstance(getattr(cad,'intake_receipt',None),tuple) and folder.name=='writer':
        path,sha=cad.intake_receipt
        if digest(path)!=sha:raise ValueError('接续体检回执变化')
        done=cad.session/'step-001/step.done.json'
        shutil.copyfile(path,folder/'initial-survey.json')
        shutil.copyfile(done,folder/'initial-step.done.json')
        details['intake']=dict(survey=sha,done=digest(done))
    for name in ('isolation-host-receipt.json', 'isolation-final.json'):
        shutil.copyfile(cad.session / name, folder / name)
    lock = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    write_new(folder / 'owned-step.json', dict(
        releaseSHA256=digest(lock) if lock else None, nativeReceiptSHA256=digest(folder / 'receipt.json'),
        launchSHA256=digest(folder / 'isolation-host-receipt.json'),
        shutdownSHA256=digest(folder / 'isolation-final.json'), attempts=attempt, **details))


def _run_first_caption_group(workspace, folder, source, assets, run_steps, head=None):
    """Finish and seal the writer and first bounded batch before any other host starts."""
    from contextlib import ExitStack
    single = partial(_run_owned_stage,workspace,single_attempt=True)
    separate = partial(_run_owned_stage,workspace)
    pinned={Path(p):digest(p) for p in [source,os.environ['PLAN_DRAW_RELEASE_LOCK'],*(
        item[0] if isinstance(item,(tuple,list)) else item for item in assets)]}
    writer=folder/'writer'
    schedule=folder/'opening-numbers'
    cad=head[0] if head else SourcePlanSession(workspace)
    cad.generation_sequence=True
    checkpoints=[]

    def guard():
        if any(digest(path)!=sha for path,sha in pinned.items()):
            raise ValueError('首批门窗期间原图、版本锁或资源已变化')
        for path,dwg,receipt in checkpoints:
            if digest(path/'candidate.dwg')!=dwg or digest(path/'receipt.json')!=receipt:
                raise ValueError('首批门窗期间保存点已变化')

    def initial(action,current,target,extra):
        idx=len(checkpoints)
        if idx==2:
            return single(action,current,target,extra)
        expected=[('write',source,writer),('captions',writer/'candidate.dwg',schedule/'batch-1')][idx]
        if (action,current,target)!=expected:
            raise ValueError('首批门窗阶段顺序不符')
        guard()
        path=cad._execute_one(action,current,target,extra)
        rec=read(path)
        dwg=digest(target/'candidate.dwg')
        if (rec['sourceSHA256']!=digest(current) or rec['products']['candidate.dwg']!=dwg
                or rec['session']!=str(cad.session) or rec['mode']!=action):
            raise ValueError('首批门窗宿主或回执不符')
        checkpoints.append((target,dwg,digest(path)))
        if idx==1:
            stack.close()
            guard()
            for stage,_,_ in checkpoints:
                _seal_step(cad,stage,1,sequenceLength=2,firstCaptionGroup=True)
        return path

    def step(action,current,target,extra):
        if action=='write':
            return initial(action,current,target,extra)
        if action=='captions':
            return _run_plan_steps(action,current,target,extra,separate,isolated_once=initial)
        if len(checkpoints)!=2 or not cad.closed:
            raise ValueError('首批门窗还未退出')
        return run_generation_step(workspace,action,current,target,extra)

    try:
        with ExitStack() as stack:
            if head:stack.callback(head[1])
            else:stack.enter_context(cad)
            result=run_steps(step)
            if len(checkpoints)!=2:
                raise ValueError('缺少首批门窗保存点')
            guard()
            return result
    except _NativeShutdownAccessViolation as exc:
        # Only a failed quit of the *first* host permits replay from the root.
        if (len(checkpoints)!=2 or (writer/'owned-step.json').exists() or
                any(path.resolve().parent!=folder.resolve() for path in [writer,schedule])):
            raise
        guard()
        rejected=folder/('rejected-'+cad.nonce)
        rejected.mkdir()
        write_new(rejected/'failure.json',dict(reason=str(exc),inputSHA256=pinned[Path(source)],
                                                shutdown=read(cad.session/'isolation-final.json')))
        for path in (writer,schedule):
            path.rename(rejected/path.name)
        return run_steps(partial(run_generation_step,workspace))


def bounded_stair_run(spec):
    n=sum(bool(r.get('newNumber')) for r in spec.get('captions',[]))
    return (sum(a.get('kind')=='TRStair' for a in spec.get('nativeFlights',[]))>1
            and os.environ.get('PLAN_DRAW_RELEASE_LOCK') and not project_caption_batch_size(spec)
            and not os.environ.get('PLAN_CAPTION_BATCH_SIZE','').strip()
            and 0<n<=CAPTION_SINGLE_LIMIT*2
            and (n>CAPTION_SINGLE_LIMIT or spec.get('columnReplacements') or spec.get('elevationTextMoves')))


def flights_last(spec):
    # Never run a caption command after repeated TRStair in one process.
    return (bool(spec.get('columnReplacements')) and not any(spec.get(k) for k in
            ('rootSourceSHA256','elevationTextMoves','stairJobs','multiFlights'))
            and len(spec.get('nativeFlights',[]))>1 and all(
                f.get('kind')=='TRStair' and len(f.get('members',[]))>=4 for f in spec['nativeFlights']))


def run_generation_sequence(workspace, folder, source, assets, spec, run_steps, *, packed_head=None):
    """Share only the owned host. Each native step still opens a separate checked DWG copy."""
    rows = [r for r in spec.get('captions', []) if r.get('newNumber')]
    standalone = partial(run_generation_step, workspace)
    multiple=sum(a.get('kind')=='TRStair' for a in spec.get('nativeFlights',[]))>1
    if bounded_stair_run(spec):
        if packed_head and hasattr(packed_head[0],'intake_receipt'):
            packed_head[1]();packed_head=None
        from generation_tail import after_stairs
        return after_stairs(workspace,folder,source,assets,spec,run_steps,packed_head)
    head=packed_head if packed_head and hasattr(packed_head[0],'intake_receipt') else None
    if packed_head and (not head or multiple or not rows or project_caption_batch_size(spec)
                        or os.environ.get('PLAN_CAPTION_BATCH_SIZE','').strip()):
        packed_head[1]()
        head=None
    if multiple:
        return run_steps(standalone)
    if project_caption_batch_size(spec) is not None:
        return run_steps(standalone)
    # A bounded two-batch job with a repair can use the existing continuous
    # chain. Keep the per-command cap and every independent DWG checkpoint.
    split = (CAPTION_SINGLE_LIMIT < len(rows) <= 2*CAPTION_SINGLE_LIMIT
             and bool(spec.get('columnReplacements') or spec.get('elevationTextMoves')))
    if (not split and os.environ.get('PLAN_DRAW_RELEASE_LOCK') and CAPTION_SINGLE_LIMIT<len(rows)
            and not os.environ.get('PLAN_CAPTION_BATCH_SIZE','').strip()):
        return _run_first_caption_group(workspace,folder,source,assets,run_steps,**(dict(head=head) if head else {}))
    if (not os.environ.get('PLAN_DRAW_RELEASE_LOCK')
            or not (rows or spec.get('elevationTextMoves') or spec.get('columnReplacements')) or (len(rows) > CAPTION_SINGLE_LIMIT and not split)
            or os.environ.get('PLAN_CAPTION_BATCH_SIZE', '').strip()):
        return run_steps(standalone)

    lock = Path(os.environ['PLAN_DRAW_RELEASE_LOCK'])
    pinned = {Path(p): digest(p) for p in [source, lock, *(
        item[0] if isinstance(item, (tuple, list)) else item for item in assets)]}
    numbers = folder/'opening-numbers'
    expected = [('write',folder/'writer')]
    if rows:
        expected.extend(('captions', numbers/f'batch-{i}' if split else numbers) for i in range(1,3 if split else 2))
    for key,name in (('columnReplacements','native-columns'),('elevationTextMoves','native-elevations')):
        if spec.get(key):
            expected.append(('repair',folder/name))
    cad = head[0] if head else SourcePlanSession(workspace)
    cad.generation_sequence = True
    checkpoints = []

    def execute(action, current, target, extra):
        index = len(checkpoints)
        previous = checkpoints[-1][0] / 'candidate.dwg' if index else source
        before = checkpoints[-1][1] if index else pinned[Path(source)]
        if split and index==3:
            previous=numbers/'candidate.dwg'  # aggregate copy, same digest as the last batch
        if (index >= len(expected) or expected[index] != (action,target)
                or current != previous or digest(current) != before):
            raise ValueError('连续生成步骤或输入不符')
        receipt = cad._execute_one(action, current, target, extra)
        rec = read(receipt)
        output_sha = digest(target / 'candidate.dwg')
        if (rec['sourceSHA256'] != before or rec['products']['candidate.dwg'] != output_sha
                or rec['session'] != str(cad.session) or rec['mode'] != action):
            raise ValueError('连续生成保存点与步骤回执不符')
        checkpoints.append((target, output_sha, digest(receipt)))
        return receipt

    def step(action, current, target, extra):
        return _run_plan_steps(action, current, target, extra, execute, isolated_once=execute)

    def check_inputs():
        if any(digest(path) != value for path, value in pinned.items()):
            raise ValueError('连续生成期间原图、版本锁或资源已变化')

    complete = False
    try:
        with ExitStack() as stack:
            if head:stack.callback(head[1])
            else:stack.enter_context(cad)
            result = run_steps(step)
            if len(checkpoints) != len(expected):
                raise ValueError('连续生成缺少阶段保存点')
            complete = True
    except _NativeShutdownAccessViolation as exc:
        # Never resume an unaccepted DWG. Only the existing attested shutdown fault
        # may restart the original job via the established isolated-stage path.
        if not complete:
            raise
        check_inputs()
        rejected = folder / ('rejected-' + cad.nonce)
        rejected.mkdir()
        write_new(rejected / 'failure.json', dict(reason=str(exc), inputSHA256=pinned[Path(source)],
                                                  shutdown=read(cad.session / 'isolation-final.json')))
        paths = list(dict.fromkeys(numbers if p.parent==numbers else p for p, _, _ in checkpoints))
        if spec.get('columnReplacements'):
            paths.append(folder / 'column-repair.json')
        if spec.get('elevationTextMoves'):
            paths.append(folder / 'elevation-repair.json')
        for path in paths:
            if path.resolve(strict=True).parent != folder.resolve(strict=True):
                raise ValueError('拒收目录超出本次作业')
            path.rename(rejected / path.name)
        return run_steps(standalone)

    check_inputs()
    for target, output_sha, receipt_sha in checkpoints:
        if digest(target / 'candidate.dwg') != output_sha or digest(target / 'receipt.json') != receipt_sha:
            raise ValueError('连续生成保存点已变化')
        _seal_step(cad, target, 1, sequenceLength=len(checkpoints))
    return result


def _run_owned_stage(workspace, action, input_file, output_dir, assets, *, single_attempt=False):
    folder = Path(output_dir).resolve()
    if folder.exists():
        raise FileExistsError(folder)
    folder.parent.mkdir(parents=True, exist_ok=True)
    input_sha = digest(input_file)
    for attempt in ((1,) if single_attempt else (1, 2)):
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
                if single_attempt or attempt == 2:
                    raise
                continue
            receipt = read(pending / 'receipt.json')
            if (receipt['sourceSHA256'] != input_sha or digest(input_file) != input_sha
                    or digest(pending / 'candidate.dwg') != receipt['products']['candidate.dwg']):
                raise ValueError('独立原生阶段输入输出指纹不符：' + str(folder))
            _seal_step(cad, pending, attempt)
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
