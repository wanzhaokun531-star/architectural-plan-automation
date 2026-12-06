"""Shared helpers for owned AutoCAD isolation sessions, profiles, and plotters."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import uuid


PLAN_JOB_TIMEOUT_SECONDS = 1200


class JobError(RuntimeError):
    pass


class RetryableHostError(JobError):
    pass


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest().upper()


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


def trusted_only_worker_profile(configuration):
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

    def normalized(paths):
        return [os.path.normcase(os.path.normpath(os.path.expandvars(p))) for p in paths.split(';') if p]

    try:
        with winreg.OpenKey(parent, target) as owner, winreg.OpenKey(parent, target + r'\Variables') as existing:
            if (winreg.QueryValueEx(owner, 'PlanDrawSourceProfile')[0] == original
                    and normalized(winreg.QueryValueEx(existing, 'TRUSTEDPATHS')[0]) != normalized(trusted)):
                profile += '_' + uuid.uuid4().hex[:12]
                target = root + '\\' + profile
    except FileNotFoundError:
        pass

    def copy_settings(old, new):
        with winreg.OpenKey(parent, old) as src, winreg.CreateKeyEx(parent, new, 0, winreg.KEY_WRITE) as dst:
            children, value_count, _ = winreg.QueryInfoKey(src)
            for i in range(value_count):
                name, value, kind = winreg.EnumValue(src, i)
                winreg.SetValueEx(dst, name, 0, kind, value)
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
                winreg.SetValueEx(dest, 'PlanDrawSourceProfile', 0, winreg.REG_SZ, original)
    with winreg.OpenKey(parent, target + r'\Variables', 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as values:
        require(trusted_directories(winreg.QueryValueEx(values, 'TRUSTEDPATHS')[0]) == trusted_directories(trusted),
                '测试配置的受信目录与安装配置不同，请核对专用宿主')
        winreg.SetValueEx(values, 'SECURELOAD', 0, kind, '2' if kind == winreg.REG_SZ else 2)
        actual, actual_kind = winreg.QueryValueEx(values, 'SECURELOAD')
        require(str(actual) == '2' and actual_kind == kind, '专用宿主的安全加载策略未生效')
    try:
        with winreg.OpenKey(parent, source + r'\General') as src_gen, \
             winreg.OpenKey(parent, target + r'\General', 0, winreg.KEY_SET_VALUE) as dst_gen:
            src_acad, src_acad_kind = winreg.QueryValueEx(src_gen, 'ACAD')
            if isinstance(src_acad, str) and src_acad.strip():
                winreg.SetValueEx(dst_gen, 'ACAD', 0, src_acad_kind, src_acad)
    except FileNotFoundError:
        pass
    from plan_runtime_identity import configure_native_linetypes
    configure_native_linetypes(configuration, profile)
    return profile


def restore_default_profile(session):
    configuration = read_json(session / 'worker-config.json')
    registry = configuration.get('profileRegistry')
    previous = configuration.get('previousDefaultProfile')
    if not registry or not previous or not (session / 'isolation-final.json').is_file():
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        current, kind = winreg.QueryValueEx(key, '')
        if current == configuration['profile']:
            winreg.SetValueEx(key, '', 0, kind, previous)


def install_template_plotters(resources, configuration, session):
    """Install named resources before CAD caches its printer/style lists."""
    import winreg
    manifest = read_json(resources / 'plotters/manifest.json')
    profile = configuration['profileRegistry'] + '\\' + configuration['profile'] + '\\General'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, profile) as key:
        directories = {suffix: Path(os.path.expandvars(winreg.QueryValueEx(key, setting)[0])) for suffix, setting in
                       (('.pc3', 'PrinterConfigDir'), ('.ctb', 'PrinterStyleSheetDir'))}
    installed = []
    for name, digest in manifest['files'].items():
        source = resources / 'plotters' / name
        require(source.name == name and source.suffix in directories and file_hash(source) == digest,
                '打印资源名称、类型或指纹不符合随包清单')
        folder = directories[source.suffix].resolve(strict=True)
        target = folder / name
        require(target.parent == folder, '打印资源目标超出指定配置目录')
        state_path = folder / '.plan-template-managed.json'
        managed = read_json(state_path) if state_path.exists() else {}
        existed = target.exists()
        if existed and file_hash(target) != digest:
            previous = file_hash(target)
            require(managed.get(name) == previous, f'同名打印配置内容不同且非本工具登记，保留原件：{target}')
            shutil.copy2(target, session / (name + '.before'))
            with target.open('wb') as stream:
                stream.write(source.read_bytes())
        elif not existed:
            # Exclusive creation protects a concurrently installed configuration.
            with target.open('xb') as stream:
                stream.write(source.read_bytes())
        require(file_hash(target) == digest, '打印资源落盘指纹不一致')
        managed[name] = digest
        write_json(state_path, managed)
        installed.append({'file': str(target), 'sha256': digest, 'alreadyPresent': existed})
    write_json(session / 'template-plot-resources.json', {'files': installed, 'unmanagedFilesOverwritten': False})
