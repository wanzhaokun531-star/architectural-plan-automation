"""Check worker liveness and protect publication to a single output directory."""
import ctypes
import os
import time
from contextlib import contextmanager
from pathlib import Path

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


@contextmanager
def publication_guard(lock_path, deadline, poll_interval):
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
                raise RuntimeError(f"成果发布目录正在使用：{guard_path}")
            time.sleep(min(poll_interval, remaining))
        try:
            yield
        finally:
            if os.name == "nt":
                if not _unlock_file(handle, 0, 1, 0, ctypes.byref(overlapped)):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
