"""Serialize owned CAD jobs, with process identity and kernel-guarded file updates."""
import ctypes
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

_HELD = {}  # (process ID, normalized path) -> (outer acquisition token, depth)

if os.name == "nt":
    from ctypes import wintypes
    import msvcrt

    class _Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                    ("hEvent", wintypes.HANDLE)]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def _api(name, returns, *arguments):
        function = getattr(_kernel, name)
        function.restype = returns
        function.argtypes = arguments
        return function

    _open_process = _api("OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _wait_process = _api("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _close_handle = _api("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _get_times = _api("GetProcessTimes", wintypes.BOOL, wintypes.HANDLE,
                      *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    _lock_file = _api("LockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                      wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped))
    _unlock_file = _api("UnlockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
                        wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped))
else:
    import fcntl


def default_lock_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "PlanSkill" / "cad-host.lock"


def _process_identity(pid):
    """Return (alive, creation time). Unknown access or status is never proof of exit."""
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return None, None
    if os.name == "nt":
        handle = _open_process(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if not handle:
            return (False if ctypes.get_last_error() == 87 else None), None  # ERROR_INVALID_PARAMETER
        try:
            status = _wait_process(handle, 0)
            if status == 0:  # WAIT_OBJECT_0 on a process handle means it exited
                return False, None
            if status != 258:  # WAIT_TIMEOUT is the live case
                return None, None
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not _get_times(handle, *map(ctypes.byref, (created, exited, kernel, user))):
                return True, None
            return True, (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            _close_handle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, None
    except (OSError, OverflowError):
        return None, None
    try:
        # Linux starttime is field 22; the parenthesized command may contain spaces.
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return True, int(stat[19])
    except (OSError, IndexError, ValueError):
        return True, None


def is_pid_alive(pid: int) -> bool:
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return False
    return _process_identity(pid)[0] is not False


def _reclaimable(info):
    if not isinstance(info, dict):
        return False
    alive, creation = _process_identity(info.get("pid"))
    previous = info.get("creationTime")
    return alive is False or (alive is True and creation is not None
                              and type(previous) is int and previous > 0 and creation != previous)


@contextmanager
def _guard(lock_path, deadline, poll_interval):
    # The companion inode stays in place. Each acquisition gets its own OS handle.
    # Closing the handle, including on process death, releases the byte-range lock.
    guard_path = lock_path.with_name(lock_path.name + ".guard")
    with guard_path.open("a+b", buffering=0) as stream:
        if os.name == "nt":
            handle = msvcrt.get_osfhandle(stream.fileno())
            overlapped = _Overlapped()
        while True:
            if os.name == "nt":
                if _lock_file(handle, 3, 0, 1, 0, ctypes.byref(overlapped)):  # EXCLUSIVE | FAIL_IMMEDIATELY
                    break
                error = ctypes.get_last_error()
                if error != 33:  # ERROR_LOCK_VIOLATION
                    raise ctypes.WinError(error)
            else:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"CAD 任务互斥守卫正在使用：{guard_path}")
            time.sleep(min(poll_interval, remaining))
        try:
            yield
        finally:
            if os.name == "nt":
                if not _unlock_file(handle, 0, 1, 0, ctypes.byref(overlapped)):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _read_lock(path):
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (UnicodeError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _publish(path, record):
    # A process dying before publication can leave only this private draft.
    # Remove the old name first: after a previous crash it may still be a hard link.
    pending = path.with_name(path.name + ".pending")
    pending.unlink(missing_ok=True)
    try:
        with pending.open("x", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False)
        os.link(pending, path)  # Never replace a concurrently published record.
    finally:
        pending.unlink(missing_ok=True)


class PlanCadMutex:
    """Re-entrant within one owning process. Only its outer acquisition changes ownership."""

    def __init__(self, lock_path: Path | None = None, *, owner_tag: str = "",
                 wait_seconds: float = 0.0, poll_interval: float = 0.5, stale_seconds: float = 1800.0):
        self.lock_path = (Path(lock_path) if lock_path else default_lock_path()).resolve()
        self.owner_tag = owner_tag
        self.wait_seconds = max(0.0, float(wait_seconds))
        self.poll_interval = max(0.05, float(poll_interval))
        self.stale_seconds = stale_seconds  # Accepted for existing callers; age cannot establish process death.
        self._depth = 0
        self._owner_pid = None
        self._token = None

    def acquire(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        key = (pid, os.path.normcase(str(self.lock_path)))
        deadline = time.monotonic() + self.wait_seconds
        while True:
            with _guard(self.lock_path, deadline, self.poll_interval):
                info = _read_lock(self.lock_path)
                held = _HELD.get(key)
                if self._depth and self._owner_pid == pid and (not info or info.get("token") != self._token):
                    raise RuntimeError("CAD 互斥锁的持有者身份已经改变")
                if held and info and info.get("pid") == pid and info.get("token") == held[0]:
                    token, depth = held
                else:
                    if info is not None and _reclaimable(info) and _read_lock(self.lock_path) == info:
                        self.lock_path.unlink(missing_ok=True)
                        info = None
                    token, depth = None, 0
                    if info is None:
                        _, creation = _process_identity(pid)
                        if creation is None and os.name == "nt":
                            raise RuntimeError("无法读取本进程创建时间，未能取得 CAD 互斥锁")
                        new_token = uuid.uuid4().hex
                        record = dict(pid=pid, creationTime=creation, token=new_token, owner=self.owner_tag,
                                      startedEpoch=time.time(), startedUtc=datetime.now(timezone.utc).isoformat())
                        try:
                            _publish(self.lock_path, record)
                        except FileExistsError:
                            info = _read_lock(self.lock_path)
                        else:
                            token = new_token
                if token is not None:
                    _HELD[key] = (token, depth + 1)
                    if self._owner_pid != pid:
                        self._depth = 0
                    self._owner_pid, self._token = pid, token
                    self._depth += 1
                    return self
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                holder = (info or {}).get("pid", "?")
                raise RuntimeError(f"已有另一 CAD 隔离宿主任务或身份待核的锁 (PID={holder}, lock={self.lock_path})")
            time.sleep(min(self.poll_interval, remaining))

    def release(self):
        pid = os.getpid()
        if not self._depth or self._owner_pid != pid:
            return
        key = (pid, os.path.normcase(str(self.lock_path)))
        deadline = time.monotonic() + max(self.wait_seconds, 10.0)
        with _guard(self.lock_path, deadline, self.poll_interval):
            if not self._depth:
                return
            held = _HELD.get(key)
            if held and held[0] == self._token:
                if held[1] > 1:
                    _HELD[key] = (self._token, held[1] - 1)
                else:
                    info = _read_lock(self.lock_path)
                    if info and info.get("token") == self._token:
                        self.lock_path.unlink()
                    _HELD.pop(key)
            self._depth -= 1
            if not self._depth:
                self._token = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        self.release()
