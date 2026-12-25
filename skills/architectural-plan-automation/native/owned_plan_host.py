"""Shared helpers for owned AutoCAD isolation sessions, profiles, and plotters."""

from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import uuid


PLAN_JOB_TIMEOUT_SECONDS = 1200


class JobError(RuntimeError):
    pass


class RetryableHostError(JobError):
    pass


def verify_owned_quit(session, state):
    """Match the queued native request and its idle readback to the exited worker."""
    def record(path):
        return json.loads((session / path).read_text(encoding="utf-8-sig"))

    if any(session.glob("isolation-stop-*.json")):
        raise ValueError("自有宿主存在显式停止记录 " + str(session))
    owner = record("isolation-host-receipt.json")
    active = record("queue/step.active.json")
    ack = record("quit/step.done.json")
    pid = owner.get("processId")
    if (not pid or not owner.get("nonce") or state.get("nonce") != owner["nonce"]
            or state.get("processId") != pid or state.get("workerExited") is not True
            or state.get("workerExitCode") != 0 or state.get("stillRunningOwnedWorker") is not False
            or state.get("forcedTermination") is not False or state.get("userCadTouched") is not False
            or any(Path(r.get("session", "")).resolve() != session.resolve() for r in (owner, state))
            or active.get("op") != "quit" or not active.get("id") or active["id"] != ack.get("id")
            or Path(active.get("dir", "")).resolve() != (session / "quit").resolve()
            or ack.get("ok") is not True or ack.get("processId") != pid or ack.get("phase") != "queued"
            or ack.get("idleSamples", 0) < 3 or ack.get("stableMS", 0) < 3000
            or ack.get("dbmod", 1) & 1):
        raise ValueError("原生空闲退出、请求身份或进程回执不一致 " + str(session))
    if state.get("readyIdentityConfirmed") is not True or state.get("nativeQuitConfirmed") is not True:
        raise ValueError("控制器未确认就绪或原生退出 " + str(session))
    for name, phase in (("quiet-ready.json", "session-ready"), ("native.quit.done", "QuitWillStart")):
        marker = record(name)
        if (marker.get("processId") != pid or marker.get("nonce") != owner["nonce"]
                or Path(marker.get("session", "")).resolve() != session.resolve()
                or marker.get("phase") != phase or (phase == "QuitWillStart" and marker.get("id") != active["id"])):
            raise ValueError("隔离会话控制器标记不符 " + str(session))
    begin = record("quit/native-begin.json")
    if (begin.get("processId"), begin.get("id"), begin.get("phase")) != (pid, active["id"], "BeginQuit"):
        raise ValueError("原生退出事件身份不符 " + str(session))


def wait_for_owned_quit(supervisor, check_owned_prompt, timeout):
    """Let the existing owned-dialog handler run if acknowledged native QUIT stalls."""
    deadline = time.monotonic() + timeout
    try:
        return supervisor.wait(timeout=min(8, timeout))
    except subprocess.TimeoutExpired:
        if supervisor.poll() is None and time.monotonic() < deadline:
            try:
                check_owned_prompt()
            except (OSError, subprocess.SubprocessError):
                # The CAD process can exit between the timeout and the identity check.
                pass
    return supervisor.wait(timeout=max(0, deadline - time.monotonic()))


def file_hash(path):
    with Path(path).open('rb') as stream:
        if hasattr(hashlib, 'file_digest'):
            return hashlib.file_digest(stream, 'sha256').hexdigest().upper()
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
        return h.hexdigest().upper()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def require(condition, message):
    if not condition:
        raise JobError(message)


def prune_stale_runs(runs_dir, *, keep=20, min_age_seconds=3600, exclude=(), now=None):
    """Best-effort retention cleanup for finished owned CAD session directories."""
    runs_dir = Path(runs_dir)
    if not runs_dir.is_dir():
        return []
    current_time = time.time() if now is None else float(now)
    excluded = set()
    for item in exclude:
        try:
            excluded.add(Path(item).resolve())
        except OSError:
            pass
    managed = []
    try:
        entries = list(runs_dir.iterdir())
    except OSError:
        return []
    for entry in entries:
        try:
            if not entry.is_dir() or not entry.name.startswith(('review-', 'isolated-plan-', 'source-plan-')):
                continue
            managed.append((entry.stat().st_mtime, entry))
        except OSError:
            continue
    managed.sort(key=lambda pair: pair[0], reverse=True)
    deleted = []
    for mtime, entry in managed[max(0, int(keep)):]:
        try:
            if entry.resolve() in excluded:
                continue
            if not (entry / 'isolation-final.json').is_file():
                continue
            if (current_time - mtime) < min_age_seconds:
                continue
            shutil.rmtree(entry, ignore_errors=True)
            deleted.append(entry)
        except OSError:
            continue
    return deleted


def ps_command(script, *arguments):
    return ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script), *map(str, arguments)]


def trusted_directories(value):
    return [os.path.normcase(os.path.normpath(os.path.expandvars(path)))
            for path in value.split(';') if path]


def sanitize_acad_search_path(acad_value):
    """Strip stale per-session runs directories and deduplicate AutoCAD ACAD search paths."""
    custom_cache = os.environ.get('PLAN_SKILL_CACHE_DIR')
    custom_runs_norm = (
        os.path.normcase(os.path.normpath(os.path.expandvars(str(Path(custom_cache.strip()) / 'runs'))))
        if custom_cache and custom_cache.strip() else ''
    )
    cleaned = []
    seen = set()
    for raw in str(acad_value or '').split(';'):
        entry = raw.strip()
        if not entry:
            continue
        norm = os.path.normcase(os.path.normpath(os.path.expandvars(entry)))
        if (
            '\\host\\runs\\source-plan-' in norm
            or '\\host\\runs\\review-' in norm
            or '\\host\\runs\\isolated-plan-' in norm
            or norm.endswith('\\host\\runs')
            or '\\planautomationcache\\runs\\source-plan-' in norm
            or '\\planautomationcache\\runs\\review-' in norm
            or '\\planautomationcache\\runs\\isolated-plan-' in norm
            or norm.endswith('\\planautomationcache\\runs')
            or (custom_runs_norm and (norm == custom_runs_norm or norm.startswith(custom_runs_norm + '\\')))
        ):
            continue
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(entry)
    return ';'.join(cleaned)


def _claim_profile(profile, leases):
    """Keep a single live handle per worker profile, including across separate run roots."""
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    create = api.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = api.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    name = 'Local\\PlanWorker-' + hashlib.sha256(profile.casefold().encode()).hexdigest()
    ctypes.set_last_error(0)
    handle = create(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        close(handle)
        return False
    leases.callback(close, handle)
    return True


@contextmanager
def cad_serial_guard(wait_seconds=0):
    """One live CAD launcher per Windows session, independent of profile and run root."""
    with ExitStack() as lease:
        # Fixed key outside the CodexS1Native_* profile namespace. Never try another profile.
        deadline=time.monotonic()+wait_seconds
        while not _claim_profile("PlanAutomation.CAD.Serial", lease):
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise JobError("平面 CAD 会话正忙。请等当前会话退出并恢复默认配置后重试。")
            time.sleep(min(remaining,1.0))
        yield


def _confirmed_profile_exit(session, profile, configuration):
    owner = read_json(session / 'isolation-host-receipt.json')
    settings = read_json(session / 'worker-config.json')
    final = read_json(session / 'isolation-final.json')
    if (owner.get('profile') != profile or settings.get('profile') != profile
            or settings.get('profileRegistry') != configuration['profileRegistry']
            or settings.get('previousDefaultProfile') != configuration['previousDefaultProfile']
            or settings.get('nonce') != owner.get('nonce')
            or session.name not in ('review-' + owner['nonce'], 'source-plan-' + owner['nonce'])
            or Path(owner['executable']) != Path(configuration['acadPath'])
            or final.get('timedOut') is not False or final.get('supervisorErrors')
            or final.get('workerForegroundEvents') or final.get('workerUserDesktopShowEvents')
            or final.get('inputDesktopChanged') is not False or not _worker_is_confirmed_exited(session)):
        return False
    verify_owned_quit(session, final)
    return True


def _idle_worker_profile(configuration, trusted, leases, hint=None):
    """Use the last native session path recorded by the owned startup script."""
    import winreg
    original = configuration['profile']
    root = configuration['profileRegistry']
    pattern = re.compile(re.escape(original) + r'_PlanTrusted_[0-9a-f]{12}')
    parent = winreg.HKEY_CURRENT_USER

    def candidates():
        # The hint only changes order. Recheck ownership, paths, exit, default and lease.
        with winreg.OpenKey(parent, root) as profiles:
            current = winreg.QueryValue(profiles, None).casefold()
            if isinstance(hint, str) and pattern.fullmatch(hint) and hint.casefold() != current:
                yield hint
            recent = []
            for i in range(winreg.QueryInfoKey(profiles)[0]):
                try:
                    name = winreg.EnumKey(profiles, i)
                    if name == hint or not pattern.fullmatch(name) or name.casefold() == current:
                        continue
                    with winreg.OpenKey(profiles, name + r'\General') as general:
                        recent.append((winreg.QueryInfoKey(general)[2], name))
                except OSError as exc:
                    if getattr(exc, 'winerror', None) == 1450:
                        raise
        for _, name in sorted(recent, reverse=True):
            yield name

    for name in candidates():
        try:
            target = root + '\\' + name
            with ExitStack() as claim:
                if not _claim_profile(name, claim):
                    continue
                with winreg.OpenKey(parent, target) as owner:
                    if winreg.QueryValueEx(owner, 'PlanDrawSourceProfile')[0] != original:
                        continue
                with winreg.OpenKey(parent, target + r'\Variables') as values:
                    if (str(winreg.QueryValueEx(values, 'SECURELOAD')[0]) != '2'
                            or trusted_directories(winreg.QueryValueEx(values, 'TRUSTEDPATHS')[0]) != trusted):
                        continue
                with winreg.OpenKey(parent, target + r'\General') as general:
                    first = winreg.QueryValueEx(general, 'ACAD')[0].split(';', 1)[0]
                session = Path(os.path.expandvars(first))
                if (not re.fullmatch(r'[a-zA-Z]:', session.drive) or not session.is_absolute()
                        or session.parent.name.casefold() != 'runs'
                        or not re.fullmatch(r'(review|source-plan)-[0-9a-f]{32}', session.name)
                        or not _confirmed_profile_exit(session, name, configuration)):
                    continue
                with winreg.OpenKey(parent, root) as profiles:
                    if winreg.QueryValue(profiles, None).casefold() == name.casefold():
                        continue
                leases.callback(claim.pop_all().close)
                return name
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            if getattr(exc, 'winerror', None) == 1450:
                raise  # An unreadable profile is not a reason to clone a new one.
    return None


def _profile_writer(set_value):
    """Bound the total retry budget for this one leased profile, before launching CAD."""
    waits = iter((1, 3, 6))

    def write(*args):
        while True:
            try:
                return set_value(*args)
            except OSError as exc:
                if getattr(exc, 'winerror', None) != 1450:
                    raise
                delay = next(waits, None)
                if delay is None:
                    raise
                time.sleep(delay)
    return write


def trusted_only_worker_profile(configuration, leases, session=None):
    """One profile setup for both hosts. No automatic profile rotation on allocation failure."""
    hint = None
    if session is not None:
        pointer = session.parent / 'last-owned-profile.json'
        try:
            hint = read_json(pointer)['profile']
        except (OSError, KeyError, ValueError, TypeError):
            pass
    try:
        profile = _prepare_profile(configuration, leases, hint)
    except OSError as exc:
        if session is not None:
            write_json(session / 'profile-failure.json', dict(stage='before-launch',
                       winerror=getattr(exc, 'winerror', None), detail=str(exc)))
        raise
    if session is not None:
        try:
            write_json(pointer, dict(profile=profile))
        except OSError:
            pass
    return profile


def _prepare_profile(configuration, leases, hint):
    """Use only the installed trusted paths in a separate CAD worker profile."""
    import winreg
    root = configuration['profileRegistry']
    original = configuration['profile']
    require(original.startswith('CodexS1Native_') and '\\' not in original and '/' not in original,
            '隔离配置名称无效')
    profile = original + '_PlanTrusted'
    parent = winreg.HKEY_CURRENT_USER
    source = root + '\\' + original
    target = root + '\\' + profile
    original_values = source + r'\Variables'
    with winreg.OpenKey(parent, original_values) as values:
        trusted = winreg.QueryValueEx(values, 'TRUSTEDPATHS')[0]
        security, kind = winreg.QueryValueEx(values, 'SECURELOAD')
        require(kind in (winreg.REG_SZ, winreg.REG_DWORD) and str(security) in ('1', '2'),
                '安装配置的安全加载策略无效')

    alternate = False
    try:
        with winreg.OpenKey(parent, target) as owner, winreg.OpenKey(parent, target + r'\Variables') as existing:
            require(winreg.QueryValueEx(owner, 'PlanDrawSourceProfile')[0] == original,
                    '同名 CAD 配置已有其他所有者')
            alternate = trusted_directories(winreg.QueryValueEx(existing, 'TRUSTEDPATHS')[0]) != trusted_directories(trusted)
    except FileNotFoundError:
        pass
    if alternate or not _claim_profile(profile, leases):
        reuse = _profile_writer(_idle_worker_profile)(configuration, trusted_directories(trusted), leases, hint)
        if reuse:
            profile = reuse
        else:
            profile += '_' + uuid.uuid4().hex[:12]
            require(_claim_profile(profile, leases), '隔离配置正在使用')
        target = root + '\\' + profile

    write_value = _profile_writer(winreg.SetValueEx)
    def copy_settings(old, new):
        with winreg.OpenKey(parent, old) as src, winreg.CreateKeyEx(parent, new, 0, winreg.KEY_WRITE) as dst:
            children, value_count, _ = winreg.QueryInfoKey(src)
            for i in range(value_count):
                name, value, kind = winreg.EnumValue(src, i)
                write_value(dst, name, 0, kind, value)
            for i in range(children):
                name = winreg.EnumKey(src, i)
                copy_settings(old + '\\' + name, new + '\\' + name)

    # This profile belongs to the installed worker. Never broaden TRUSTEDPATHS
    # or approve unsigned applications registered by unrelated CAD tools.
    try:
        with winreg.OpenKey(parent, target) as dest:
            require(winreg.QueryValueEx(dest, 'PlanDrawSourceProfile')[0] == original,
                    '同名 CAD 配置已有其他所有者')
    except FileNotFoundError:
        try:
            with winreg.OpenKey(parent, target):
                raise JobError('专用 CAD 配置已存在且缺少来源标记')
        except FileNotFoundError:
            copy_settings(source, target)
            with winreg.OpenKey(parent, target, 0, winreg.KEY_SET_VALUE) as dest:
                write_value(dest, 'PlanDrawSourceProfile', 0, winreg.REG_SZ, original)
    with winreg.OpenKey(parent, target + r'\Variables', 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as values:
        require(trusted_directories(winreg.QueryValueEx(values, 'TRUSTEDPATHS')[0]) == trusted_directories(trusted),
                '测试配置的受信目录与安装配置不同，请核对专用宿主')
        secure = '2' if kind == winreg.REG_SZ else 2
        if winreg.QueryValueEx(values, 'SECURELOAD') != (secure, kind):
            write_value(values, 'SECURELOAD', 0, kind, secure)
        actual, actual_kind = winreg.QueryValueEx(values, 'SECURELOAD')
        require(str(actual) == '2' and actual_kind == kind, '专用宿主的安全加载策略未生效')
    # Keep the previous verified session pointer intact until all other writes succeeded.
    sync_worker_plotter_dirs(configuration, profile, writer=write_value)
    base = None
    try:
        with winreg.OpenKey(parent, source + r'\General') as general:
            value, kind = winreg.QueryValueEx(general, 'ACAD')
            if isinstance(value, str) and value.strip():
                base = sanitize_acad_search_path(value), kind
    except FileNotFoundError:
        pass
    from plan_runtime_identity import configure_native_linetypes
    configure_native_linetypes(configuration, profile, base=base, writer=write_value)
    return profile


def default_cache_runs_dir(workspace):
    """Route recyclable CAD session caches outside the locked skill install directory while keeping custom workspaces intact."""
    ws = Path(workspace).resolve()
    override = os.environ.get('PLAN_SKILL_CACHE_DIR')
    if override and override.strip():
        return Path(override.strip()).resolve() / 'runs'
    if (ws / 'SKILL.md').is_file() and (ws / 'package-manifest.json').is_file():
        base = Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir())
        return (base / 'PlanAutomationCache' / 'runs').resolve()
    return (ws / 'host/runs').resolve()


def _worker_is_confirmed_exited(session, *, pid_alive_fn=None):
    """Verify the owned CAD worker process has exited before touching the registry."""
    session = Path(session)
    if pid_alive_fn is None:
        from plan_host_support import is_pid_alive
        pid_alive_fn = is_pid_alive
    final_path = session / 'isolation-final.json'
    launch_path = session / 'isolation-host-receipt.json'
    if final_path.is_file():
        try:
            final = read_json(final_path)
        except (OSError, ValueError):
            return False
        if final.get('workerExited') is not True or final.get('stillRunningOwnedWorker') is True:
            return False
        pid = final.get('processId')
        if isinstance(pid, int) and pid > 0 and pid_alive_fn(pid):
            return False
        return True
    if launch_path.is_file():
        try:
            launch = read_json(launch_path)
        except (OSError, ValueError):
            return False
        pid = launch.get('processId')
        if isinstance(pid, int) and pid > 0:
            return not bool(pid_alive_fn(pid))
        return False
    # Worker never launched (e.g., exception before launch) -> no live owned worker
    return True


def restore_default_profile(session, *, pid_alive_fn=None):
    """Restore previousDefaultProfile ONLY when owned worker has exited AND registry still points to this worker profile."""
    session = Path(session)
    cfg_path = session / 'worker-config.json'
    if not cfg_path.is_file():
        return {'restored': False, 'reason': 'missing_worker_config'}
    try:
        configuration = read_json(cfg_path)
    except (OSError, ValueError):
        return {'restored': False, 'reason': 'invalid_worker_config'}
    registry = configuration.get('profileRegistry')
    previous = configuration.get('previousDefaultProfile')
    worker_profile = configuration.get('profile')
    if not registry or not previous or not worker_profile or previous == worker_profile:
        return {'restored': False, 'reason': 'no_restore_target'}
    if not _worker_is_confirmed_exited(session, pid_alive_fn=pid_alive_fn):
        return {'restored': False, 'reason': 'worker_still_running'}
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        current, kind = winreg.QueryValueEx(key, '')
        if current == worker_profile:
            winreg.SetValueEx(key, '', 0, kind, previous)
            return {'restored': True, 'reason': 'restored', 'previous': previous, 'replaced': worker_profile}
        return {'restored': False, 'reason': 'user_switched_profile', 'current': current}


def cleanup_stale_profile_pointer(configuration, runs_dir, *, pid_alive_fn=None):
    """Pre-launch cleanup: if registry still points to a dead worker's *_PlanTrusted* profile, restore its previousDefaultProfile."""
    registry = (configuration or {}).get('profileRegistry')
    runs_dir = Path(runs_dir)
    if not registry or not runs_dir.is_dir():
        return {'cleaned': False, 'reason': 'not_applicable'}
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry, 0, winreg.KEY_QUERY_VALUE) as key:
            current, _ = winreg.QueryValueEx(key, '')
    except OSError:
        return {'cleaned': False, 'reason': 'registry_unreadable'}
    if not isinstance(current, str) or '_PlanTrusted' not in current:
        return {'cleaned': False, 'reason': 'not_worker_profile', 'current': current}

    candidates = []
    try:
        for entry in runs_dir.iterdir():
            if entry.is_dir() and (entry / 'worker-config.json').is_file():
                candidates.append((entry.stat().st_mtime, entry))
    except OSError:
        return {'cleaned': False, 'reason': 'scan_failed'}
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    for _, entry in candidates[:25]:
        try:
            cfg = read_json(entry / 'worker-config.json')
        except (OSError, ValueError):
            continue
        if cfg.get('profileRegistry') == registry and cfg.get('profile') == current:
            res = restore_default_profile(entry, pid_alive_fn=pid_alive_fn)
            if res.get('restored'):
                return {'cleaned': True, 'session': str(entry), **res}
            return {'cleaned': False, 'session': str(entry), **res}
    return {'cleaned': False, 'reason': 'no_matching_session', 'current': current}


def _roamable_root_folder(profile_registry):
    """Read AutoCAD RoamableRootFolder from the parent product registry key, falling back to %APPDATA%."""
    import winreg
    registry = str(profile_registry or '').rstrip('\\/')
    if registry.lower().endswith('\\profiles'):
        product_key = registry.rsplit('\\', 1)[0]
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, product_key, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, 'RoamableRootFolder')
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except OSError:
            pass
    appdata = os.environ.get('APPDATA')
    if appdata and appdata.strip():
        return str(Path(appdata.strip()) / 'Autodesk' / 'AutoCAD 2020' / 'R23.1' / 'chs')
    return ''


def _expand_plotter_paths(raw_value, *, roaming_folder=''):
    """Expand semicolon-delimited AutoCAD plotter/style directories with %RoamableRootFolder% support."""
    result = []
    seen = set()
    for entry in str(raw_value or '').split(';'):
        item = entry.strip().strip('"')
        if not item:
            continue
        if roaming_folder:
            item = re.sub(r'(?i)%RoamableRootFolder%', lambda _: roaming_folder, item)
        expanded = os.path.expandvars(item)
        if '%' in expanded and not _safe_is_dir(Path(expanded)):
            continue
        norm = os.path.normcase(os.path.normpath(expanded))
        if norm not in seen:
            seen.add(norm)
            result.append(Path(expanded))
    return result


def _standard_plotter_dirs(profile_registry):
    roaming = _roamable_root_folder(profile_registry)
    if not roaming:
        return {'.pc3': None, '.ctb': None, '_roaming': None}
    root = Path(os.path.expandvars(roaming.strip().strip('"')))
    pc3_dir = root / 'plotters' if (root / 'plotters').is_dir() else (root / 'Plotters')
    ctb_dir = pc3_dir / 'Plot Styles'
    return {'.pc3': pc3_dir, '.ctb': ctb_dir, '_roaming': root}


def _same_norm_dir(left, right):
    if left is None or right is None:
        return False
    try:
        l_norm = os.path.normcase(os.path.normpath(str(Path(left).resolve(strict=False))))
        r_norm = os.path.normcase(os.path.normpath(str(Path(right).resolve(strict=False))))
        return l_norm == r_norm
    except OSError:
        return False


def _safe_is_dir(folder):
    if folder is None:
        return False
    try:
        return folder.is_dir()
    except OSError:
        return False


def _is_within_dir(resolved_path, folder_resolved):
    try:
        resolved_path.relative_to(folder_resolved)
        return True
    except ValueError:
        return False


def _dir_has_all_template_files(folder, required_files):
    if not _safe_is_dir(folder) or not required_files:
        return False
    try:
        folder_resolved = folder.resolve(strict=True)
    except OSError:
        return False
    for name, expected_sha in required_files.items():
        candidate = folder_resolved / name
        try:
            if candidate.parent != folder_resolved or not candidate.is_file():
                return False
            resolved_target = candidate.resolve(strict=True)
            if not _is_within_dir(resolved_target, folder_resolved) or not resolved_target.is_file():
                return False
            if file_hash(resolved_target) != expected_sha:
                return False
        except OSError:
            return False
    return True


def _write_plotter_file_atomic(folder, target, payload, *, replace_existing):
    fd, tmp_name = tempfile.mkstemp(dir=folder, prefix='.plan-plt-', suffix='.tmp')
    temporary = Path(tmp_name)
    try:
        try:
            stream = os.fdopen(fd, 'wb')
        except BaseException:
            os.close(fd)
            raise
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(temporary, target)
        else:
            os.rename(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _ensure_template_plotters_in_dirs(resources, directories, session=None):
    """Verify or install template plotters in resolved directories; reuse identical read-only files without writing metadata."""
    resources = Path(resources)
    manifest = read_json(resources / 'plotters/manifest.json')
    installed = []
    for name, digest in manifest['files'].items():
        source = resources / 'plotters' / name
        suffix = source.suffix.lower()
        require(source.name == name and suffix in directories and file_hash(source) == digest,
                '打印资源名称、类型或指纹不符合随包清单')
        folder = Path(directories[suffix]).resolve(strict=True)
        target = folder / name
        require(target.parent == folder, '打印资源目标超出指定配置目录')
        state_path = folder / '.plan-template-managed.json'
        existed = target.exists() or target.is_symlink()
        wrote_file = False
        if existed:
            try:
                resolved_existing = target.resolve(strict=True)
            except OSError:
                raise JobError(f'打印资源目标不可访问：{target}')
            require(_is_within_dir(resolved_existing, folder) and resolved_existing.is_file(),
                    f'打印资源目标超出指定配置目录：{target}')
        if existed and file_hash(resolved_existing) == digest:
            # 仅核验并复用既有同指纹资源时，绝不向可能只读的共享目录写登记清单。
            pass
        elif existed:
            managed = read_json(state_path) if state_path.exists() else {}
            require(isinstance(managed, dict), f'打印资源登记清单格式无效：{state_path}')
            previous = file_hash(resolved_existing)
            require(managed.get(name) == previous, f'同名打印配置内容不同且非本工具登记，保留原件：{target}')
            payload = source.read_bytes()
            if session is not None:
                shutil.copy2(resolved_existing, Path(session) / (name + '.before'))
            _write_plotter_file_atomic(folder, target, payload, replace_existing=True)
            wrote_file = True
        else:
            payload = source.read_bytes()
            try:
                _write_plotter_file_atomic(folder, target, payload, replace_existing=False)
                wrote_file = True
            except FileExistsError:
                try:
                    resolved_concurrent = target.resolve(strict=True)
                except OSError:
                    raise JobError(f'并发安装的同名打印配置不可访问：{target}')
                require(_is_within_dir(resolved_concurrent, folder) and resolved_concurrent.is_file(),
                        f'并发安装的同名打印配置超出指定配置目录：{target}')
                require(file_hash(resolved_concurrent) == digest, f'并发安装的同名打印配置指纹不符，保留原件：{target}')
                existed = True
        resolved_final = target.resolve(strict=True)
        require(_is_within_dir(resolved_final, folder) and file_hash(resolved_final) == digest, '打印资源落盘指纹不一致')
        if wrote_file:
            managed = read_json(state_path) if state_path.exists() else {}
            require(isinstance(managed, dict), f'打印资源登记清单格式无效：{state_path}')
            managed[name] = digest
            write_json(state_path, managed)
        installed.append({'file': str(target), 'sha256': digest, 'alreadyPresent': existed})
    probe_plot_host_visibility(directories, list(manifest['files'].keys()))
    probe_plot_sha256_match(directories, manifest['files'])
    if session is not None:
        write_json(Path(session) / 'template-plot-resources.json', {'files': installed, 'unmanagedFilesOverwritten': False})
    return installed


def probe_plot_host_visibility(directories, required_files):
    """Probe 1: Verify plotter/stylesheet directories and required files exist and are readable on host."""
    require(isinstance(directories, dict), '打印前置探测[1/4 宿主可见性]失败：缺少打印目录映射')
    req_list = list(required_files or [])
    require(bool(req_list), '打印前置探测[1/4 宿主可见性]失败：缺少必需打印文件清单')
    missing = []
    for name in req_list:
        if not isinstance(name, str) or not name.strip() or Path(name).name != name:
            missing.append(f'{name}(invalid-name)')
            continue
        suffix = Path(name).suffix.lower()
        folder = directories.get(suffix)
        if not folder or not Path(folder).is_dir():
            missing.append(f'{name}(missing-dir:{suffix})')
            continue
        folder_resolved = Path(folder).resolve(strict=True)
        candidate = folder_resolved / name
        if candidate.parent != folder_resolved or not candidate.is_file():
            missing.append(f'{name}(not-found)')
            continue
        try:
            resolved_target = candidate.resolve(strict=True)
        except OSError:
            missing.append(f'{name}(unreadable)')
            continue
        if not _is_within_dir(resolved_target, folder_resolved) or not resolved_target.is_file():
            missing.append(f'{name}(outside-dir)')
            continue
        try:
            with resolved_target.open('rb') as stream:
                stream.read(1)
        except OSError:
            missing.append(f'{name}(unreadable)')
    require(not missing, f'打印前置探测[1/4 宿主可见性]失败：{", ".join(missing)}')
    return {'probe': 'host_visibility', 'ok': True, 'checked': len(req_list)}


def probe_plot_sha256_match(directories, expected_manifest):
    """Probe 2: Verify installed plotter/stylesheet files match manifest SHA-256."""
    require(isinstance(directories, dict), '打印前置探测[2/4 SHA-256 校验]失败：缺少打印目录映射')
    require(isinstance(expected_manifest, dict) and bool(expected_manifest), '打印前置探测[2/4 SHA-256 校验]失败：缺少预期指纹清单')
    mismatches = []
    for name, expected_sha in expected_manifest.items():
        if not isinstance(name, str) or not name.strip() or Path(name).name != name:
            mismatches.append(f'{name}(invalid-name)')
            continue
        suffix = Path(name).suffix.lower()
        folder = directories.get(suffix)
        if not folder or not Path(folder).is_dir():
            mismatches.append(f'{name}(no-dir)')
            continue
        folder_resolved = Path(folder).resolve(strict=True)
        target = folder_resolved / name
        if target.parent != folder_resolved or not target.is_file():
            mismatches.append(f'{name}(missing)')
            continue
        try:
            resolved_target = target.resolve(strict=True)
        except OSError:
            mismatches.append(f'{name}(unreadable)')
            continue
        if not _is_within_dir(resolved_target, folder_resolved) or not resolved_target.is_file():
            mismatches.append(f'{name}(outside-dir)')
            continue
        try:
            actual_sha = file_hash(resolved_target)
        except OSError:
            mismatches.append(f'{name}(unreadable)')
            continue
        expected_norm = str(expected_sha or '').strip().upper()
        if not expected_norm or actual_sha.upper() != expected_norm:
            mismatches.append(f'{name}(sha-mismatch)')
    require(not mismatches, f'打印前置探测[2/4 SHA-256 校验]失败：{", ".join(mismatches)}')
    return {'probe': 'sha256_match', 'ok': True, 'checked': len(expected_manifest)}


def probe_plot_pstyle_mode_match(dwg_pstyle_mode, stylesheet_name):
    """Probe 3: Verify DWG PSTYLEMODE matches requested stylesheet (.ctb=1, .stb=0); NEVER run CONVERTPSTYLES."""
    suffix = Path(str(stylesheet_name or '').strip()).suffix.lower() if isinstance(stylesheet_name, str) else ''
    require(suffix in ('.ctb', '.stb'), f'打印前置探测[3/4 样式表类型]失败：不支持的样式表 {stylesheet_name}')
    if isinstance(dwg_pstyle_mode, bool):
        raise JobError(f'打印前置探测[3/4 PSTYLEMODE]失败：无效的 PSTYLEMODE={dwg_pstyle_mode!r}')
    if isinstance(dwg_pstyle_mode, int):
        mode = dwg_pstyle_mode
    elif isinstance(dwg_pstyle_mode, str) and dwg_pstyle_mode.strip() in ('0', '1'):
        mode = int(dwg_pstyle_mode.strip())
    else:
        raise JobError(f'打印前置探测[3/4 PSTYLEMODE]失败：无效的 PSTYLEMODE={dwg_pstyle_mode!r}')
    require(mode in (0, 1), f'打印前置探测[3/4 PSTYLEMODE]失败：PSTYLEMODE 必须为 0 或 1，实际 {mode}')
    expected_suffix = '.ctb' if mode == 1 else '.stb'
    require(
        suffix == expected_suffix,
        f'打印前置探测[3/4 PSTYLEMODE 模式冲突]：图纸 PSTYLEMODE={mode} 仅支持 {expected_suffix}，禁止自动 CONVERTPSTYLES 盲转 {stylesheet_name}',
    )
    return {'probe': 'pstyle_mode_match', 'ok': True, 'pstyleMode': mode, 'stylesheet': stylesheet_name}


def probe_plot_device_and_paper(
    device_name,
    canonical_media,
    *,
    available_devices=None,
    available_media=None,
    directories=None,
):
    """Probe 4: Verify plot device (.pc3) and canonical paper/media name are valid."""
    require(isinstance(device_name, str) and device_name.strip(), '打印前置探测[4/4 设备校验]失败：缺少打印设备名称')
    dev = device_name.strip()
    if available_devices is not None:
        normalized = {str(d).strip().lower() for d in available_devices}
        require(dev.lower() in normalized, f'打印前置探测[4/4 设备校验]失败：设备 {dev} 不在可用列表中')
    elif isinstance(directories, dict) and directories.get('.pc3'):
        require(Path(dev).name == dev, f'打印前置探测[4/4 设备校验]失败：非法设备文件名 {dev}')
        pc3_dir = Path(directories['.pc3'])
        require(pc3_dir.is_dir(), f'打印前置探测[4/4 设备校验]失败：打印设备目录不存在 {pc3_dir}')
        pc3_resolved = pc3_dir.resolve(strict=True)
        target_dev = pc3_resolved / dev
        require(target_dev.parent == pc3_resolved and target_dev.is_file(),
                f'打印前置探测[4/4 设备校验]失败：未找到设备文件 {dev}')
        try:
            resolved_dev = target_dev.resolve(strict=True)
        except OSError:
            raise JobError(f'打印前置探测[4/4 设备校验]失败：设备文件不可读 {dev}')
        require(_is_within_dir(resolved_dev, pc3_resolved) and resolved_dev.is_file(),
                f'打印前置探测[4/4 设备校验]失败：设备文件超出打印目录边界 {dev}')
    else:
        raise JobError('打印前置探测[4/4 设备校验]失败：缺少可用设备列表或打印目录')
    require(isinstance(canonical_media, str) and canonical_media.strip(), '打印前置探测[4/4 纸张校验]失败：缺少标准图幅名称')
    media = canonical_media.strip()
    media_verified = False
    if available_media is not None:
        normalized_media = {str(m).strip().lower() for m in available_media}
        require(media.lower() in normalized_media, f'打印前置探测[4/4 纸张校验]失败：图幅 {media} 不在设备 {dev} 支持列表中')
        media_verified = True
    return {'probe': 'device_and_paper', 'ok': True, 'device': dev, 'media': media, 'mediaVerified': media_verified}


def probe_plot_readiness(
    *,
    directories,
    expected_manifest,
    dwg_pstyle_mode,
    stylesheet_name,
    device_name,
    canonical_media,
    available_devices=None,
    available_media=None,
):
    """Execute all 4 independent pre-plot probes before AutoCAD plotting."""
    require(
        isinstance(expected_manifest, dict) and bool(expected_manifest),
        '打印前置探测[2/4 SHA-256 校验]失败：缺少预期指纹清单',
    )
    require(
        available_media is not None,
        '打印前置探测[4/4 纸张校验]失败：完整打印就绪检查必须提供所选设备的可用图幅清单',
    )
    pstyle_res = probe_plot_pstyle_mode_match(dwg_pstyle_mode, stylesheet_name)
    sheet = stylesheet_name
    require(isinstance(sheet, str) and sheet.strip() and Path(sheet).name == sheet,
            f'打印前置探测[1/4 宿主可见性]失败：非法样式表文件名 {stylesheet_name}')
    manifest_keys_lower = {str(k).lower() for k in expected_manifest.keys()}
    required_files = list(expected_manifest.keys())
    if sheet.lower() not in manifest_keys_lower:
        required_files.append(sheet)
    return {
        'hostVisibility': probe_plot_host_visibility(directories, required_files),
        'sha256Match': probe_plot_sha256_match(directories, expected_manifest),
        'pstyleModeMatch': pstyle_res,
        'deviceAndPaper': probe_plot_device_and_paper(
            device_name,
            canonical_media,
            available_devices=available_devices,
            available_media=available_media,
            directories=directories,
        ),
    }


def sync_worker_plotter_dirs(configuration, target_profile, *, skill_root=None, writer=None):
    """Sync and self-heal PrinterConfigDir/PrinterStyleSheetDir on the isolated worker profile and verify bundled plotters."""
    import winreg
    root = configuration['profileRegistry']
    original = configuration['profile']
    require(
        isinstance(target_profile, str) and target_profile.startswith(original + '_PlanTrusted')
        and '\\' not in target_profile and '/' not in target_profile,
        '隔离配置名称无效，拒绝同步打印目录',
    )
    resources = Path(skill_root or Path(__file__).resolve().parents[1]) / 'assets'
    manifest = read_json(resources / 'plotters/manifest.json')
    required_by_suffix = {'.pc3': {}, '.ctb': {}}
    for name, digest in manifest['files'].items():
        suffix = Path(name).suffix.lower()
        if suffix in required_by_suffix:
            required_by_suffix[suffix][name] = digest

    std_dirs = _standard_plotter_dirs(root)
    roaming = str(std_dirs['_roaming']) if std_dirs['_roaming'] is not None else ''
    source_general = root + '\\' + original + '\\General'
    target_general = root + '\\' + target_profile + '\\General'

    # 先完整解析两个打印目录并校验/安装全部随包资源，再原子提交隔离 Profile 注册表项。
    planned = []
    directories = {}
    resolved = {}
    for suffix, setting in (('.pc3', 'PrinterConfigDir'), ('.ctb', 'PrinterStyleSheetDir')):
        raw_src = ''
        src_kind = winreg.REG_EXPAND_SZ
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, source_general, 0, winreg.KEY_READ) as src_gen:
                raw_src, src_kind = winreg.QueryValueEx(src_gen, setting)
        except OSError:
            pass
        candidates = _expand_plotter_paths(raw_src, roaming_folder=roaming)
        std_dir = std_dirs[suffix]
        verified_dir = next(
            (p for p in candidates if _safe_is_dir(p) and _dir_has_all_template_files(p, required_by_suffix[suffix])),
            None,
        )
        matched_dir = verified_dir or next(
            (p for p in candidates if _safe_is_dir(p) and _same_norm_dir(p, std_dir)),
            None,
        )

        if matched_dir is not None:
            chosen_dir = matched_dir
            is_leading = bool(candidates and _same_norm_dir(candidates[0], matched_dir))
            healed = not is_leading
            if is_leading and isinstance(raw_src, str) and src_kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                write_value = raw_src
                write_kind = src_kind
            else:
                write_value = str(matched_dir)
                write_kind = winreg.REG_SZ
        else:
            healed = True
            chosen_dir = None
            if std_dir is not None:
                if std_dir.is_dir():
                    chosen_dir = std_dir
                elif std_dirs['_roaming'] is not None and std_dirs['_roaming'].is_dir():
                    std_dir.mkdir(parents=True, exist_ok=True)
                    chosen_dir = std_dir
            require(
                chosen_dir is not None and chosen_dir.is_dir(),
                f'无法解析有效的 AutoCAD 标准打印目录（{setting}），拒绝向外部目录写入模板打印资源',
            )
            write_value = str(chosen_dir)
            write_kind = winreg.REG_SZ

        directories[suffix] = chosen_dir.resolve(strict=True)
        planned.append((setting, write_kind, write_value))
        resolved[setting] = {'directory': str(chosen_dir), 'healed': healed}

    installed = _ensure_template_plotters_in_dirs(resources, directories, session=None)

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, target_general, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    ) as dst_gen:
        previous = {}
        for setting, _, _ in planned:
            try:
                previous[setting] = winreg.QueryValueEx(dst_gen, setting)
            except FileNotFoundError:
                previous[setting] = None
        written = []
        try:
            for setting, write_kind, write_value in planned:
                if previous[setting] == (write_value, write_kind):
                    continue
                (writer or winreg.SetValueEx)(dst_gen, setting, 0, write_kind, write_value)
                written.append(setting)
        except BaseException:
            for setting in reversed(written):
                prev = previous.get(setting)
                try:
                    if prev is None:
                        winreg.DeleteValue(dst_gen, setting)
                    else:
                        winreg.SetValueEx(dst_gen, setting, 0, prev[1], prev[0])
                except OSError:
                    pass
            raise

    return {'profile': target_profile, 'directories': resolved, 'files': installed}


def install_template_plotters(resources, configuration, session=None):
    """Install named resources before CAD caches its printer/style lists."""
    import winreg
    root = configuration['profileRegistry']
    roaming = _roamable_root_folder(root)
    profile = root + '\\' + configuration['profile'] + '\\General'
    directories = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, profile, 0, winreg.KEY_READ) as key:
        for suffix, setting in (('.pc3', 'PrinterConfigDir'), ('.ctb', 'PrinterStyleSheetDir')):
            raw_val = winreg.QueryValueEx(key, setting)[0]
            candidates = _expand_plotter_paths(raw_val, roaming_folder=roaming)
            selected = next((p for p in candidates if p.is_dir()), None)
            require(selected is not None, f'打印资源目录不存在：{setting}={raw_val}')
            directories[suffix] = selected.resolve(strict=True)
    return _ensure_template_plotters_in_dirs(resources, directories, session=session)
