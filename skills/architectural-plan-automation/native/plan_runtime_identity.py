"""Pin the selected drawing release, its working resources and each owned CAD load."""
import argparse
import hashlib
import json
import os
import sys
import time
import shutil
import tempfile
import shlex
from pathlib import Path


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest().upper()


def read(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def write_new(path, data):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


def release_files(root):
    root = Path(root).resolve(strict=True)
    result = {}
    folders = {"native": {".py"}, "tools": {".arx", ".dll", ".ps1", ".exe", ".py"},
               "assets": {".json", ".tsv", ".dwg", ".ctb", ".pc3", ".shx", ".lin"},
               "host/controller": {".py", ".cs", ".ps1", ".dll", ".exe"},"host/bridge":{".arx",".sha256"},
               "references":{".md"}}
    for folder, suffixes in folders.items():
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(root)
            if path.suffix.lower() not in suffixes or not path.is_file():
                continue
            if set(relative.parts) & {"build", "__pycache__", "runs", "release-locks"}:
                continue
            result[relative.as_posix()] = digest(path)
    result["SKILL.md"] = digest(root / "SKILL.md")
    for key in ("tools/Invoke-PlanDraw.ps1", "assets/annotation-template/standard.json"):
        if key not in result:
            raise ValueError("发行缺少 " + key)
    unified_ok = {"tools/SourcePlan.dll", "tools/SourcePlanLevel.arx", "tools/PlanDrawingReview.dll"} <= result.keys()
    legacy_ok = "tools/PlanNative.arx" in result
    if not (unified_ok or legacy_ok):
        raise ValueError("发行缺少核心原生引擎模块（SourcePlan.dll / SourcePlanLevel.arx / PlanDrawingReview.dll）")
    return result


def compare(expected, actual, name):
    changes = sorted(k for k in set(expected) | set(actual) if expected.get(k) != actual.get(k))
    if changes:
        raise ValueError(name + " 指纹变化：" + ", ".join(changes[:12]))


def registered_files(root, profile, label):
    """Read the required registration and compare every file with the chosen runtime."""
    profile = Path(profile)
    if not profile.is_file():
        raise ValueError(f"{label}缺少登记文件 {profile}")
    registration = read(profile)
    expected = registration.get("files") if isinstance(registration, dict) else None
    if not isinstance(expected, dict) or not expected:
        raise ValueError(f"{label}文件清单无效 {profile}")
    actual = release_files(root)
    compare(expected, actual, label)
    return actual


def routed_files(root, source_sha, route):
    files = registered_files(route["runtime"], Path(root) / "assets/release-locks" / (source_sha + ".json"), "项目分流发行")
    if files["tools/Invoke-PlanDraw.ps1"] != route["entrySHA256"]:
        raise ValueError("项目分流入口已变化")
    return files


def host_resource_paths(machine):
    config = read(machine)
    kernel = Path(config["supportComponent"])
    files = {"cad": config["acadPath"], "tianzheng": kernel, "template": config["template"],
             "linetype.dbf": kernel.parent.parent / "SYS" / "linetype.dbf", **config["fonts"]}
    return {k: input_file(v) for k, v in files.items()}


def input_file(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"作业依赖应为文件：{path}")
    return path


def fingerprint(paths):
    return {k: {"path": str(path), "sha256": digest(path)} for k, path in paths.items()}


def host_resources(machine):
    return fingerprint(host_resource_paths(machine))


def project_input_paths(route, actual_inputs=()):
    paths = {k: input_file(route[k]) for k in ("project", "adoption") if route and route.get(k)}
    for name, path in actual_inputs:
        paths[name] = input_file(path)
    if "project" in paths:
        project = paths["project"]
        for number, line in enumerate(project.read_text("utf-8-sig").splitlines(), 1):
            fields = shlex.split(line, comments=False, posix=False)
            if fields and fields[0] == "FILE":
                if len(fields) < 3:
                    raise ValueError(f"项目引用缺少 FILE 名或文件路径：{project}:{number}")
                paths["FILE " + fields[1]] = input_file(project.parent / fields[2].strip('"'))
    return paths


def release_for(root, source, mode, allow_route=True):
    root = Path(root).resolve(strict=True)
    routes = root / "assets/local-generation-routes.json"
    route = read(routes).get("projects", {}).get(digest(source)) if mode == "generate" and allow_route and routes.exists() else None
    selected = Path(route["runtime"]).resolve(strict=True) if route else root
    return selected, route


def begin(root, source, mode, lock, machine=None, module=None, allow_route=True, actual_inputs=()):
    root = Path(root).resolve(strict=True)
    entry_files = registered_files(root, root / "assets/release-locks/default.json", "本机登记发行")
    selected, route = release_for(root, source, mode, allow_route)
    files = routed_files(root, digest(source), route) if route else entry_files
    machine = Path(machine) if machine else selected/"host/machine.json"
    data = dict(version=1, source=str(Path(source).resolve(strict=True)), sourceSHA256=digest(source), mode=mode,
                selected=str(selected), entry=str(Path(root).resolve(strict=True)), files=files,
                machine=str(machine.resolve(strict=True)), machineSHA256=digest(machine), host=host_resources(machine),
                inputs={}, entryFiles=entry_files if selected!=root else {}, started=time.time())
    data["inputs"] = fingerprint(project_input_paths(route, actual_inputs))
    if module:
        expected_mod = files.get("tools/PlanNative.arx") or files.get("tools/SourcePlan.dll")
        if not expected_mod or digest(module) != expected_mod:
            raise ValueError("显式原生模块与已选发行不一致")
    write_new(lock, data)
    return data


def verify(lock):
    if os.environ.get("PLAN_DRAW_RELEASE_SHA") and digest(lock)!=os.environ["PLAN_DRAW_RELEASE_SHA"]:
        raise ValueError("作业版本记录在运行中发生变化")
    data = read(lock)
    compare(data["files"], release_files(data["selected"]), "运行中发行")
    if data.get("entryFiles"):
        compare(data["entryFiles"],release_files(data["entry"]),"运行中入口发行")
    compare(data["host"], host_resources(data["machine"]), "运行中宿主")
    if digest(data["source"]) != data["sourceSHA256"] or digest(data["machine"]) != data["machineSHA256"]:
        raise ValueError("作业源图或宿主配置已变化")
    if any(digest(v["path"])!=v["sha256"] for v in data["inputs"].values()):
        raise ValueError("分流项目依据已变化")
    return data


def check_load(module, role="tools/SourcePlan.dll", lock=None, owner=None):
    lock = lock or os.environ.get("PLAN_DRAW_RELEASE_LOCK")
    if lock:
        bound=read(lock)
        if os.environ.get("PLAN_DRAW_RELEASE_SHA") and digest(lock)!=os.environ["PLAN_DRAW_RELEASE_SHA"]:
            raise ValueError("作业版本记录在运行中发生变化")
        files = bound["files"]
        if owner and bound.get("entryFiles") and Path(owner).resolve() == Path(bound["entry"]).resolve():
            files = bound["entryFiles"]
        if digest(module)!=files.get(role):
            raise ValueError("CAD 实际加载的模块与作业登记不一致：" + str(module))


def bind_generation_directory(lock, folder):
    lock = Path(lock)
    write_new(lock.with_name(lock.name + '.generation.json'),
              dict(releaseSHA256=digest(lock), directory=str(Path(folder).resolve(strict=True))))


def _verify_owned_stages(lock, work, binding):
    """Recheck every accepted native process and walk the DWG chain from the original."""
    lock_sha = digest(lock)
    lock = Path(lock)
    run = read(lock.with_name(lock.name + '.generation.json'))
    directory = Path(run['directory']).resolve(strict=True)
    if (run.get('releaseSHA256') != lock_sha or directory.parent != Path(work).resolve(strict=True)
            or not directory.name.startswith('plan-') or not directory.is_dir()):
        raise ValueError('生成工作目录与本次版本锁不符')
    spec = read(binding['inputs']['planSpec']['path'])
    target_numbers = {str(c['handle']) for c in spec.get('captions', []) if c.get('newNumber')}
    by_input = {}
    seen_sessions = set()
    for marker in directory.rglob('owned-step.json'):
        proof = read(marker)
        if proof['releaseSHA256'] != lock_sha:
            continue
        folder = marker.parent
        for field, name in (('launchSHA256','isolation-host-receipt.json'), ('shutdownSHA256','isolation-final.json'),
                            ('nativeReceiptSHA256','receipt.json')):
            if digest(folder / name) != proof[field]:
                raise ValueError('原生宿主回执指纹不符 ' + str(folder / name))
        launch, close, rec = [read(folder / n) for n in ('isolation-host-receipt.json', 'isolation-final.json', 'receipt.json')]
        if (not launch.get('nonce') or launch['nonce'] in seen_sessions or not launch.get('processId')
                or any(launch[k] != close.get(k) for k in ('session', 'nonce', 'processId'))
                or launch['session'] != rec['session'] or close.get('workerExited') is not True
                or close.get('workerExitCode') != 0 or close.get('forcedTermination') is not False
                or close.get('timedOut') is not False or close.get('inputDesktopChanged') is not False
                or close.get('workerForegroundEvents') != 0 or close.get('workerUserDesktopShowEvents') != 0
                or close.get('supervisorErrors') or close.get('stillRunningOwnedWorker') is not False):
            raise ValueError('原生宿主身份或退出状态不符 ' + str(folder))
        if (rec['workerSHA256'] != binding['files']['tools/SourcePlan.dll']
                or rec['levelWorkerSHA256'] != binding['files']['tools/SourcePlanLevel.arx']
                or (folder/'module-readback.sha256').read_text('utf-8-sig').strip().upper() != rec['workerSHA256']
                or digest(rec['source']) != rec['sourceSHA256']
                or digest(folder/'candidate.dwg') != rec['products']['candidate.dwg']):
            raise ValueError('原生阶段模块、输入或候选图不符 ' + str(folder))
        if rec['sourceSHA256'] in by_input:
            raise ValueError('出现相同输入的多个原生阶段 ' + str(folder))
        seen_sessions.add(launch['nonce'])
        by_input[rec['sourceSHA256']] = (folder, rec, proof)
    current = binding['sourceSHA256']
    accepted = []
    observed = set()
    while current in by_input:
        folder, rec, proof = by_input.pop(current)
        if rec['mode'] != ('captions' if accepted else 'write'):
            raise ValueError('原生写图与改号阶段次序错误 ' + str(folder))
        if rec['mode'] == 'captions':
            numbers = folder/'renumbered.json'
            if digest(numbers) != rec['products']['renumbered.json']:
                raise ValueError('原生改号读回指纹不符 ' + str(numbers))
            handles = set(read(numbers))
            if not handles or observed & handles:
                raise ValueError('原生分批改号出现空批或重复对象 ' + str(numbers))
            observed.update(handles)
        accepted.append(dict(path=str(folder/'receipt.json'), sha256=proof['nativeReceiptSHA256'],
                             source=current, output=rec['products']['candidate.dwg'],
                             shutdownSHA256=proof['shutdownSHA256'], launchSHA256=proof['launchSHA256']))
        current = rec['products']['candidate.dwg']
    if not accepted or by_input or observed != target_numbers:
        raise ValueError('原生写图或分批改号未形成完整且唯一的原图至成图链')
    return accepted


def verify_generation_hosts(lock, work):
    binding = verify(lock)
    if 'planSpec' in binding.get('inputs', {}) and str(binding.get('mode', '')).lower() == 'generate':
        accepted = _verify_owned_stages(lock, work, binding)
        publication = Path(lock).parent / 'publication'
        if publication.exists():
            staged = list(publication.glob('*.dwg'))
            if len(staged) != 1 or digest(staged[0]) != accepted[-1]['output']:
                raise ValueError('正式入口候选图与末次正常退出宿主的输出不符')
        write_new(Path(lock).parent / "native-loads.json", accepted)
        return
    accepted = []
    expected_sp = binding["files"].get("tools/SourcePlan.dll")
    expected_lvl = binding["files"].get("tools/SourcePlanLevel.arx")
    if expected_sp:
        for path in Path(work).rglob("receipt.json"):
            if path.stat().st_mtime < binding["started"]:
                continue
            info = read(path)
            if "workerSHA256" not in info or info.get("mode") not in ("write", "captions", "repair"):
                continue
            if info["workerSHA256"] != expected_sp:
                raise ValueError("实际 SourcePlan 写图模块不符 " + str(path))
            if expected_lvl and info.get("levelWorkerSHA256") and info["levelWorkerSHA256"] != expected_lvl:
                raise ValueError("实际 SourcePlanLevel 模块不符 " + str(path))
            accepted.append({"path": str(path), "sha256": digest(path), "source": info.get("sourceSHA256")})
    expected_native = binding["files"].get("tools/PlanNative.arx")
    if expected_native and not any(row["source"] == binding["sourceSHA256"] for row in accepted):
        for path in Path(work).rglob("host.json"):
            if path.stat().st_mtime < binding["started"]:
                continue
            info = read(path)
            if "session" not in info or "nonce" not in info:
                continue
            if "moduleSHA256" not in info:
                raise ValueError("缺少 CAD 宿主模块指纹 " + str(path))
            if info["moduleSHA256"] != expected_native:
                raise ValueError("实际 CAD 写图模块不符 " + str(path))
            accepted.append({"path": str(path), "sha256": digest(path), "source": info.get("execution", {}).get("sourceSHA256")})
    if not any(row["source"] == binding["sourceSHA256"] for row in accepted):
        raise ValueError("缺少本次从原图启动的 CAD 宿主读回")
    write_new(Path(lock).parent / "native-loads.json", accepted)


def configure_native_linetypes(config, selected_profile):
    """Set only the owned child profile's support-file path, before AutoCAD starts."""
    import winreg
    library=Path(config["supportComponent"]).parent.parent/"SYS"/"linetype.dbf"
    with library.open("rb") as stream:
        if not stream.read(1):raise ValueError("天正线型数据库为空 "+str(library))
    key=config["profileRegistry"]+"\\"+selected_profile+"\\General"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,winreg.KEY_QUERY_VALUE|winreg.KEY_SET_VALUE) as settings:
        value,kind=winreg.QueryValueEx(settings,"ACAD")
        paths=[os.path.normcase(os.path.normpath(v)) for v in value.split(";") if v]
        if os.path.normcase(os.path.normpath(library.parent)) not in paths:
            winreg.SetValueEx(settings,"ACAD",0,kind,str(library.parent)+";"+value)


def publish_staged(folder, destination, lock):
    destination=Path(destination).absolute();folder=Path(folder).resolve(strict=True)
    accepted=read(Path(lock).parent/"drawing-review/review.json");dwg=Path(accepted["drawing"])
    source_drawing=Path(accepted["inputDrawing"])
    if not accepted["verified"] or digest(dwg)!=accepted["drawingSHA256"]:
        raise ValueError("待发布图与独立重开核验不一致")
    destination.parent.mkdir(parents=True,exist_ok=True)
    files=[(p,p.name) for p in sorted(folder.iterdir()) if p.is_file() and p!=source_drawing and
           not (dwg!=source_drawing and p.suffix.lower() in (".pdf",".csv",".txt",".json"))]
    for p in accepted.get("deliveryFiles",[]):
        f=Path(p["path"])
        if digest(f)!=p["sha256"] or Path(p["name"]).name!=p["name"]:raise ValueError("附属成果发生变化")
        files.append((f,p["name"]))
    files.append((dwg,source_drawing.name))
    moves=[];created=[]
    guard=destination.with_name(destination.name+".publish-lock")
    with guard.open("x") as marker:
        try:
            for src,name in files:
                target=destination.parent/name
                if target.exists():
                    if digest(target)!=digest(src):raise FileExistsError(target)
                    continue
                with tempfile.NamedTemporaryFile(dir=destination.parent,prefix=".plan-",delete=False) as tmp:
                    staged=Path(tmp.name);moves.append((staged,target))
                    with src.open("rb") as stream:shutil.copyfileobj(stream,tmp)
                if digest(staged)!=digest(src):raise ValueError("成果暂存校验失败")
            for staged,target in moves:
                os.link(staged,target);created.append(target)
        except BaseException:
            for target in reversed(created):target.unlink()
            raise
        finally:
            for staged,_ in moves:staged.unlink(missing_ok=True)
            marker.close();guard.unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("action", choices=("begin","verify","record","publish","hosts"))
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--source", type=Path)
    p.add_argument("--mode", default="generate")
    p.add_argument("--module", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--machine", type=Path)
    p.add_argument("--direct", action="store_true")
    p.add_argument("--actual-input",nargs=2,action="append",default=[])
    a=p.parse_args()
    if a.action=="begin":
        begin(a.root,a.source,a.mode,a.lock,a.machine,a.module,not a.direct,a.actual_input)
    elif a.action=="verify":
        verify(a.lock)
    elif a.action=="hosts":
        verify_generation_hosts(a.lock,a.root)
    elif a.action=="publish":
        publish_staged(a.root,a.output,a.lock)
    else:
        write_new(a.lock,{"files":release_files(a.root)})


if __name__=="__main__":
    main()
