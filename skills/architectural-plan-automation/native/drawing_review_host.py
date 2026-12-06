"""Owned AutoCAD readback, measured repairs and layout-specific plotting."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
import winreg
from pathlib import Path
from owned_plan_host import prune_stale_runs, ps_command, restore_default_profile, trusted_only_worker_profile
from plan_cad_mutex import PlanCadMutex
from plan_runtime_identity import check_load, digest, host_resources, read, write_new


def _quoted(path):
    return '"' + Path(path).as_posix().replace('"', '') + '"'


class _ReviewShutdownAccessViolation(RuntimeError):
    """The review step and native quit completed before an exit-time access violation."""


def _verify_review_isolation(session):
    if (session / "problem.txt").exists():
        raise RuntimeError((session / "problem.txt").read_text("utf-8-sig"))
    state = read(session / "isolation-final.json")
    ok = (
        (session / "completed.txt").is_file()
        and state.get("workerExited") is True
        and state.get("forcedTermination") is False
        and state.get("timedOut") is False
        and state.get("inputDesktopChanged") is False
        and state.get("workerForegroundEvents", 0) == 0
        and state.get("workerUserDesktopShowEvents", 0) == 0
        and not state.get("supervisorErrors")
    )
    code = state.get('workerExitCode')
    quit_file = session / 'quit/step.done.json'
    if (ok and code in (0xC0000005, -1073741819) and not state.get('stillRunningOwnedWorker')
            and quit_file.is_file() and read(quit_file).get('ok') is True):
        raise _ReviewShutdownAccessViolation(f'复核宿主退出阶段访问冲突（0xC0000005）：{session}')
    if not ok or code != 0 or state.get('stillRunningOwnedWorker'):
        raise RuntimeError(f'隔离宿主未正常完成（{code}）：{session}')


def _retain_exit_receipts(session, output):
    launch = read(session / 'isolation-host-receipt.json')
    final = read(session / 'isolation-final.json')
    quit_reply = read(session / 'quit/step.done.json')
    if (launch.get('contract') != 'stage1.isolated-host-launch.v1'
            or final.get('contract') != 'stage1.isolated-host-final.v1'
            or quit_reply.get('ok') is not True or not quit_reply.get('id')
            or not launch.get('creationUtc') or not launch.get('processId')
            or session.name != 'review-'+str(launch.get('nonce'))
            or launch['processId'] != final.get('processId') or launch['nonce'] != final.get('nonce')
            or any(Path(r.get('session','')).resolve()!=session for r in (launch,final))):
        raise ValueError('复核进程启动与退出回执身份不一致：'+str(session))
    for name in ('isolation-host-receipt.json','isolation-final.json'):
        shutil.copyfile(session / name, output / name)
    lock = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    write_new(output / 'owned-step.json', dict(
        releaseSHA256=digest(lock) if lock else None, sourceSHA256=read(output/'result.json')['sourceSHA256'],
        nativeReceiptSHA256=digest(output/'result.json'), launchSHA256=digest(output/'isolation-host-receipt.json'),
        shutdownSHA256=digest(output/'isolation-final.json')))


class ReviewSession:
    """Keep one isolated AutoCAD 2020 + TArch host alive across reopen/repair/plot steps."""

    def __init__(self, workspace, *, allow_font=False, timeout_seconds=450, receipt_directory=None):
        self.workspace = Path(workspace).resolve()
        self.allow_font = bool(allow_font)
        self.timeout_seconds = int(timeout_seconds)
        self.skill = Path(__file__).resolve().parents[1]
        self.host = self.workspace / "host"
        self.machine = self.host / "machine.json"
        self.config = read(self.machine)
        self.base_resources = host_resources(self.machine)
        self.nonce = uuid.uuid4().hex
        self.session = self.host / "runs" / ("review-" + self.nonce)
        self.stage = Path(self.config["stagingRoot"]) / ("PlanReview_" + self.nonce)
        self.module = self.skill / "tools/PlanDrawingReview.dll"
        self.ctrl = self.host / "controller/启动隔离桌面宿主.ps1"
        self.proc = None
        self.log = None
        self.font_prompt = None
        self.staged = None
        self.step_count = 0
        self.closed = False
        self.receipt_directory = receipt_directory
        self.owns_stage = False
        self._cad_mutex = PlanCadMutex(owner_tag="review-" + self.nonce, wait_seconds=10.0)

    def __enter__(self):
        self._cad_mutex.acquire()
        try:
            return self._launch()
        except BaseException:
            self.__exit__(*__import__("sys").exc_info())
            raise

    def _launch(self):
        check_load(self.module, "tools/PlanDrawingReview.dll", owner=self.skill)
        self.session.mkdir(parents=True)
        (self.session / "queue").mkdir()
        prune_stale_runs(self.session.parent, exclude=(self.session,))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.config["profileRegistry"]) as key:
            self.config["previousDefaultProfile"] = winreg.QueryValue(key, None)
        self.config["profile"] = trusted_only_worker_profile(self.config)
        self.config.update(session=str(self.session), nonce=self.nonce)
        write_new(self.session / "worker-config.json", self.config)
        self.stage.mkdir()
        self.owns_stage = True
        self.staged = self.stage / self.module.name
        shutil.copyfile(self.module, self.staged)
        if digest(self.module) != digest(self.staged):
            raise ValueError("暂存模块复制失败")
        check_load(self.staged, "tools/PlanDrawingReview.dll", owner=self.skill)
        (self.stage / "job.txt").write_text(str(self.session), "utf-8-sig")
        for name, path in self.config["fonts"].items():
            shutil.copyfile(path, self.session / name)
        linefile = Path(self.base_resources["linetype.dbf"]["path"])
        shutil.copyfile(linefile, self.session / linefile.name)
        script = [
            '(setenv "ACAD" (strcat ' + _quoted(self.session) + ' ";" ' + _quoted(linefile.parent) + ' ";" (getenv "ACAD")))',
            '(setvar "FILEDIA" 0)',
            '(setvar "BACKGROUNDPLOT" 0)',
            '(if (not (member "tch_kernal.arx" (arx))) (arxload ' + _quoted(self.config["supportComponent"]) + ' nil))',
            '(command "_.NETLOAD" ' + _quoted(self.staged) + ')',
        ]
        if self.allow_font:
            for dep in ("tch_kerncmd.arx", "tch_annotate.arx", "tch_public.arx"):
                path = Path(self.config["supportComponent"]).parent / dep
                self.base_resources[dep] = {"path": str(path), "sha256": digest(path)}
                script.append('(arxload ' + _quoted(path) + ' nil)')
        script.append("PLANREVIEWSESSION")
        boot = self.session / "review.scr"
        boot.write_bytes(("\r\n".join(script) + "\r\n").encode("mbcs"))
        args = ps_command(
            self.ctrl,
            "-RunDirectory", self.session,
            "-BootScriptPath", boot,
            "-Template", self.config["template"],
            "-Profile", self.config["profile"],
            "-AcadPath", self.config["acadPath"],
            "-Nonce", self.nonce,
            "-CloseOwnStartupTips",
            "-TimeoutSeconds", str(self.timeout_seconds),
        )
        self.log = (self.session / "launcher.log").open("wb")
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        self._wait_ready(145)
        return self

    def _ensure_font_watcher(self):
        if self.font_prompt is None and (self.session / "isolation-host-receipt.json").exists():
            watcher = self.skill / "tools/continue-owned-font-prompt.ps1"
            if watcher.is_file():
                self.font_prompt = subprocess.Popen(
                    ps_command(watcher, "-Session", self.session, "-Watch"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )

    def _ack_startup_tip(self):
        helper = self.skill / "tools/ack-owned-update-failure.ps1"
        if helper.is_file() and (self.session / "isolation-host-receipt.json").exists():
            subprocess.run(
                ps_command(helper, "-Session", self.session),
                stdout=self.log,
                stderr=subprocess.STDOUT,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

    def _wait_ready(self, seconds):
        ready_file = self.session / "session-ready.json"
        deadline = time.monotonic() + seconds
        next_ack = time.monotonic() + 10
        while time.monotonic() < deadline:
            if (self.session / "problem.txt").exists():
                raise RuntimeError((self.session / "problem.txt").read_text("utf-8-sig"))
            self._ensure_font_watcher()
            if ready_file.is_file():
                try:
                    if read(ready_file).get("ready") is True:
                        return
                except (OSError, ValueError):
                    pass
            if self.proc.poll() is not None:
                raise RuntimeError("自有复核 CAD 宿主提前退出：" + str(self.session))
            if time.monotonic() >= next_ack:
                next_ack = time.monotonic() + 15
                self._ack_startup_tip()
            time.sleep(0.15)
        raise TimeoutError("等待复核 CAD 会话就绪超时：" + str(self.session))

    def _dispatch_step(self, op, step_dir, timeout_seconds=180):
        step_id = uuid.uuid4().hex
        tmp = self.session / "queue" / (step_id + ".tmp")
        tmp.write_text(json.dumps({"id": step_id, "op": op, "dir": str(step_dir)}, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.session / "queue/step.json")
        done_file = step_dir / "step.done.json"
        deadline = time.monotonic() + timeout_seconds
        next_ack = time.monotonic() + 10
        while time.monotonic() < deadline:
            self._ensure_font_watcher()
            if (self.session / "problem.txt").exists():
                raise RuntimeError((self.session / "problem.txt").read_text("utf-8-sig"))
            if done_file.is_file():
                try:
                    reply = read(done_file)
                except (OSError, ValueError):
                    time.sleep(0.05)
                    continue
                if reply.get("id") != step_id:
                    raise RuntimeError("复核步骤回执身份不符：" + str(step_dir))
                if reply.get("ok") is not True:
                    raise RuntimeError(reply.get("error") or "复核步骤执行失败")
                return reply
            if self.proc.poll() is not None:
                raise RuntimeError("复核 CAD 宿主意外退出：" + str(self.session))
            if time.monotonic() >= next_ack:
                next_ack = time.monotonic() + 15
                self._ack_startup_tip()
            time.sleep(0.1)
        raise TimeoutError(f"等待复核步骤 {op} 超时：{step_dir}")

    def execute(self, source, output, layouts=(), repairs=None, font=False):
        source = Path(source).resolve(strict=True)
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=False)
        if len(set(layouts)) != len(layouts) or any(not s.strip() or "\n" in s or "\r" in s for s in layouts):
            raise ValueError("重复或无效的布局名")
        if layouts and repairs:
            raise ValueError("先保存，重开后再实打")
        if font and not self.allow_font:
            raise ValueError("当前复核会话未预加载天正字体命令组件")
        check_load(self.staged, "tools/PlanDrawingReview.dll", owner=self.skill)
        self.step_count += 1
        step_dir = self.session / f"step-{self.step_count:03d}"
        step_dir.mkdir(parents=True)
        source_hash = digest(source)
        started = time.time()
        (output / "session.txt").write_text(str(self.session), "utf8")
        shutil.copyfile(source, step_dir / "work.dwg")
        if digest(step_dir / "work.dwg") != source_hash:
            raise ValueError("输入副本发生变化")
        step_resources = dict(self.base_resources)
        if layouts:
            (step_dir / "layouts.txt").write_text("\n".join(layouts) + "\n", "utf-8-sig")
        if repairs:
            shutil.copyfile(repairs, step_dir / "repairs.tsv")
            if any(line.startswith("column-axis\t") for line in Path(repairs).read_text("utf-8-sig").splitlines()):
                layer = next(l for l in read(self.skill / "assets/annotation-template/standard.json")["layers"] if l["role"] == "axisLine")
                (step_dir / "column-layer.tsv").write_text(
                    "\t".join(map(str, [layer["name"], layer["aci"], round(layer["lineweightA3A4MM"] * 100)])),
                    "utf-8-sig",
                )
                library = Path(self.base_resources["linetype.dbf"]["path"]).with_name("ACAD.LIN")
                step_resources["axis-linetype"] = {"path": str(library), "sha256": digest(library)}
                shutil.copyfile(library, step_dir / "axis.lin")
        op = "font" if font else "plot" if layouts else "repair" if repairs else "read"
        self._dispatch_step(op, step_dir)
        names = [] if font else ["model.jsonl", "layouts.json", "textstyles.json"]
        if not font and (step_dir / "paper.json").is_file():
            names.append("paper.json")
        if font or repairs:
            names.append("repaired.dwg")
        if layouts:
            names += ["plots.tsv", "viewports.json", *["sheet-" + str(i + 1) + ".pdf" for i in range(len(layouts))]]
        for name in names:
            shutil.copyfile(step_dir / name, output / name)
        if source_hash != digest(source):
            raise ValueError("原文件已变化")
        write_new(
            output / "result.json",
            dict(
                sourceSHA256=source_hash,
                moduleSHA256=digest(self.staged),
                resources=step_resources,
                layouts=list(layouts),
                seconds=round(time.time() - started, 2),
                products={name: digest(output / name) for name in names},
            ),
        )

    def __exit__(self, exc_type, exc, tb):
        if self.closed:
            return
        self.closed = True
        try:
            if (
                exc_type is None
                and self.proc is not None
                and self.proc.poll() is None
                and (self.session / "session-ready.json").is_file()
            ):
                quit_dir = self.session / "quit"
                quit_dir.mkdir(exist_ok=True)
                try:
                    self._dispatch_step("quit", quit_dir, timeout_seconds=30)
                    self.proc.wait(timeout=35)
                except (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError):
                    pass
            if (
                self.proc is not None
                and (self.session / "isolation-host-receipt.json").exists()
                and not (self.session / "isolation-final.json").exists()
            ):
                subprocess.run(
                    ps_command(self.ctrl, "-RunDirectory", self.session, "-ExpectedNonce", self.nonce, "-StopOwnedWorker"),
                    stdout=self.log or subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    timeout=45,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if self.proc.poll() is None:
                    self.proc.wait(timeout=15)
        finally:
            try:
                if self.font_prompt is not None and self.font_prompt.poll() is None:
                    self.font_prompt.terminate()
                    try:
                        self.font_prompt.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                if self.log is not None:
                    self.log.close()
                if (self.session / "isolation-final.json").exists():
                    restore_default_profile(self.session)
                if self.owns_stage and self.stage.exists():
                    for name in ("job.txt", self.module.name):
                        (self.stage / name).unlink(missing_ok=True)
                    self.stage.rmdir()
                if exc_type is None:
                    _verify_review_isolation(self.session)
                    if self.receipt_directory is not None:
                        _retain_exit_receipts(self.session, self.receipt_directory)
            finally:
                self._cad_mutex.release()


def run_review_step(workspace, source, output, *, allow_font=False, **options):
    """Expose one read, repair, font or plot result only after verified native exit."""
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    source_hash = digest(source)
    for attempt in (1,2):
        if digest(source) != source_hash:
            raise ValueError('复核阶段输入已变化：'+str(source))
        with tempfile.TemporaryDirectory(dir=output.parent, prefix='.review-stage-') as temp:
            pending = Path(temp)/output.name
            cad = ReviewSession(workspace, allow_font=allow_font or bool(options.get('font')), receipt_directory=pending)
            try:
                with cad as session:
                    session.execute(source, pending, **options)
            except _ReviewShutdownAccessViolation as exc:
                write_new(output.parent / f'{output.name}-rejected-{cad.nonce}.json', dict(
                    sourceSHA256=source_hash, attempt=attempt, reason=str(exc),
                    launch=read(cad.session/'isolation-host-receipt.json'),
                    shutdown=read(cad.session/'isolation-final.json')))
                if attempt == 2:
                    raise
                continue
            proof = read(pending/'result.json')
            if (digest(source)!=source_hash or proof['sourceSHA256']!=source_hash
                    or any(digest(pending/name)!=sha for name,sha in proof['products'].items())):
                raise ValueError('独立重开、返修或实打的输入输出指纹不符：'+str(output))
            pending.rename(output)
            return


def run(source, output, workspace, layouts=(), repairs=None, font=False):
    with ReviewSession(workspace, allow_font=font) as session:
        session.execute(source, output, layouts=layouts, repairs=repairs, font=font)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("source", "output", "workspace"):
        p.add_argument(name, type=Path)
    p.add_argument("--layout", action="append", default=[])
    p.add_argument("--repairs", type=Path)
    p.add_argument("--font", action="store_true")
    a = p.parse_args()
    run(a.source, a.output, a.workspace, a.layout, a.repairs, a.font)
