"""Machine-wide single-CAD-task mutex with dead-PID and stale-timeout recovery."""
import ctypes
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_THREAD_LOCK = threading.Lock()
_REENTRY_COUNTS = {}

_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def default_lock_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "PlanSkill" / "cad-host.lock"


def is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            # ERROR_ACCESS_DENIED (5) means process exists under another token
            return err == 5
        try:
            code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == _STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_lock_info(lock_path: Path):
    try:
        return json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _is_stale(info, stale_seconds: float, now: float) -> bool:
    if not isinstance(info, dict):
        return True
    pid = info.get("pid")
    if not is_pid_alive(pid):
        return True
    started = info.get("startedEpoch")
    if not isinstance(started, (int, float)):
        return True
    return (now - float(started)) > stale_seconds


class PlanCadMutex:
    """Crash-safe, same-PID re-entrant single-CAD-host file lock."""

    def __init__(
        self,
        lock_path: Path | None = None,
        *,
        owner_tag: str = "",
        wait_seconds: float = 0.0,
        poll_interval: float = 0.5,
        stale_seconds: float = 1800.0,
    ):
        self.lock_path = Path(lock_path) if lock_path else default_lock_path()
        self.owner_tag = owner_tag
        self.wait_seconds = max(0.0, float(wait_seconds))
        self.poll_interval = max(0.05, float(poll_interval))
        self.stale_seconds = max(10.0, float(stale_seconds))
        self._acquired = False

    def acquire(self):
        key = str(self.lock_path.resolve(strict=False)).lower()
        deadline = time.monotonic() + self.wait_seconds
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            with _THREAD_LOCK:
                if _REENTRY_COUNTS.get(key, 0) > 0:
                    _REENTRY_COUNTS[key] += 1
                    self._acquired = True
                    return self
                now = time.time()
                payload = json.dumps(
                    {
                        "pid": os.getpid(),
                        "owner": self.owner_tag,
                        "startedEpoch": now,
                        "startedUtc": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                    },
                    ensure_ascii=False,
                )
                try:
                    fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    info = _read_lock_info(self.lock_path)
                    if _is_stale(info, self.stale_seconds, now):
                        try:
                            self.lock_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        continue
                    holder_pid = info.get("pid") if isinstance(info, dict) else "?"
                    holder_tag = info.get("owner") if isinstance(info, dict) else ""
                    if time.monotonic() >= deadline:
                        raise RuntimeError(
                            f"已有另一 CAD 隔离宿主任务正在运行 (PID={holder_pid}, owner={holder_tag}, lock={self.lock_path})；"
                            "请等待其完成后再启动新任务。"
                        )
                else:
                    try:
                        os.write(fd, payload.encode("utf-8"))
                    finally:
                        os.close(fd)
                    _REENTRY_COUNTS[key] = 1
                    self._acquired = True
                    return self
            time.sleep(self.poll_interval)

    def release(self):
        if not self._acquired:
            return
        key = str(self.lock_path.resolve(strict=False)).lower()
        with _THREAD_LOCK:
            self._acquired = False
            cnt = _REENTRY_COUNTS.get(key, 0)
            if cnt > 1:
                _REENTRY_COUNTS[key] = cnt - 1
                return
            _REENTRY_COUNTS.pop(key, None)
            info = _read_lock_info(self.lock_path)
            if info is None or info.get("pid") == os.getpid():
                try:
                    self.lock_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        self.release()
