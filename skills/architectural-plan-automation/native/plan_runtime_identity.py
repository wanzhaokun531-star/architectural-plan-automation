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


def read_machine(machine):
    """Resolve SHX paths against the chosen machine.json, including alternate workspaces."""
    config = read(machine)
    if not isinstance(config, dict):
        raise ValueError("宿主配置应为对象")
    fonts = config.get("fonts")
    if isinstance(fonts, dict):
        base = Path(machine).resolve().parent
        for name, value in fonts.items():
            if isinstance(value, str) and value.strip():
                path = Path(value)
                if not path.is_absolute():
                    if path.anchor:
                        raise ValueError(f"字体路径缺少完整盘符或根目录 {value}")
                    fonts[name] = str((base / path).resolve())
    return config


def host_resource_paths(machine):
    config = read_machine(machine)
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


def generation_assets(root, inputs, basis_directory=None):
    """Resolve every external drawing used by the native writer once, before staging."""
    plan_path = inputs["planSpec"]
    plan = read(plan_path)
    basis_path = inputs["reviewBasis"]
    basis_dir = Path(basis_directory or basis_path.parent)
    depth = read(basis_path).get("constructionDepth") or {}
    template = root / "assets/annotation-template/平面标注.dwg"
    paths = {"annotationTemplate": input_file(template)}
    for name in ("ACAD.LIN", "floor-three-zero.dwg"):
        override = plan_path.parent / name
        paths[name] = input_file(override if override.exists() else root / "assets" / name)

    def drawing(directory, value):
        path = directory / value
        if not path.exists() and str(value) == template.name:
            path = template
        return input_file(path)

    template_value = plan.get("constructionTemplateDwg") or depth.get("constructionTemplateDwg")
    if template_value:
        directory = plan_path.parent if plan.get("constructionTemplateDwg") else basis_dir
        paths["constructionTemplate"] = drawing(directory, template_value)
    sheets = [(plan_path.parent, row) for row in plan.get("depthPaperSheets") or ()]
    sheets.extend((basis_dir, row) for row in (depth.get("titleAndArea") or {}).get("sheets") or ())
    for index, (directory, sheet) in enumerate(sheets):
        if sheet.get("titleblockDwg"):
            paths[f"titleblock-{index}"] = drawing(directory, sheet["titleblockDwg"])
    return paths


def route_machine(selected, route, explicit=None, registered=None):
    installed = selected / "host/machine.json"
    if not explicit:
        return installed
    explicit = Path(explicit).resolve()
    if route and explicit != installed.resolve():
        mirror = explicit.parent.parent
        if explicit != mirror / "host/machine.json":
            raise ValueError("冻结分流写手只读取所选发行的 host/machine.json")
        try:
            compare(registered, release_files(mirror), "历史工作副本")
        except (OSError, ValueError) as error:
            raise ValueError(f"冻结分流写手需要与登记逐文件相同的工作副本：{error}") from error
    return explicit


def release_for(root, source, mode, allow_route=True):
    root = Path(root).resolve(strict=True)
    routes = root / "assets/local-generation-routes.json"
    route = read(routes).get("projects", {}).get(digest(source)) if mode == "generate" and allow_route and routes.exists() else None
    selected = Path(route["runtime"]).resolve(strict=True) if route else root
    return selected, route


def begin(root, source, mode, lock, machine=None, module=None, allow_route=True, actual_inputs=(), basis_directory=None):
    root = Path(root).resolve(strict=True)
    entry_files = registered_files(root, root / "assets/release-locks/default.json", "本机登记发行")
    selected, route = release_for(root, source, mode, allow_route)
    files = routed_files(root, digest(source), route) if route else entry_files
    machine = route_machine(selected, route, machine, files)
    if route:
        selected = machine.parent.parent.resolve(strict=True)
    data = dict(version=1, source=str(Path(source).resolve(strict=True)), sourceSHA256=digest(source), mode=mode,
                selected=str(selected), entry=str(Path(root).resolve(strict=True)), files=files,
                machine=str(machine.resolve(strict=True)), machineSHA256=digest(machine), host=host_resources(machine),
                inputs={}, entryFiles=entry_files if selected!=root else {}, started=time.time())
    inputs = project_input_paths(route, actual_inputs)
    python = read(machine).get("python")
    if python:
        inputs["hostPython"] = input_file(python)
    if route and "reviewBasis" in inputs:
        reviewer = root / "host/machine.json"
        inputs["reviewMachine"] = input_file(reviewer)
        inputs.update({"reviewHost " + k: path for k, path in host_resource_paths(reviewer).items()})
        inputs["reviewPython"] = input_file(read(reviewer)["python"])
    if "planSpec" in inputs:
        inputs.update(generation_assets(root, inputs, basis_directory))
    if "reviewBasis" in inputs:
        basis = read(inputs["reviewBasis"])
        if basis.get("sourceExpectationsSHA256"):
            directory = Path(basis_directory or inputs["reviewBasis"].parent)
            for name in ("source-expectations.json", "source-decisions.json", "assembly-receipt.json",
                         "plan.json", "review-basis.json"):
                inputs["assembly " + name] = input_file(directory / name)
            inputs["sourceSurvey"] = input_file(basis["sourceSurvey"])
            if (directory / "p0-evidence.json").exists():
                inputs["assembly p0"] = input_file(directory / "p0-evidence.json")
            if "drawing" in inputs:
                link = Path(str(inputs["drawing"]) + ".assembly.json")
                if link.exists():
                    inputs["assemblyEvidence"] = input_file(link)
    data["inputs"] = fingerprint(inputs)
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


def run_historical(lock, powershell, arguments):
    """Old writers verify a legacy release tree. The outer lock verifies both releases."""
    import subprocess
    import uuid
    from owned_plan_host import cad_serial_guard
    bound = verify(lock)
    if not bound.get("entryFiles") or bound["selected"] == bound["entry"]:
        raise ValueError("历史写手需要已登记的分流发行")
    script = Path(bound["selected"]) / "tools/Invoke-PlanDraw.ps1"
    if digest(script) != bound["files"].get("tools/Invoke-PlanDraw.ps1"):
        raise ValueError("历史入口与分流锁不符")
    child_lock = Path(lock).with_name("historical-" + uuid.uuid4().hex + ".json")
    if len(arguments) % 2 or any(not key.startswith("-") for key in arguments[::2]):
        raise ValueError("历史启动参数必须为成对的名称和值")
    options = dict(zip((key[1:] for key in arguments[::2]), arguments[1::2]))
    with cad_serial_guard():
        write_new(child_lock, dict(bound, entry=bound["selected"], entryFiles={}, parentLockSHA256=digest(lock),
                                   launcherArguments=options))
        env = dict(os.environ, PLAN_DRAW_RELEASE_LOCK=str(child_lock), PLAN_DRAW_RELEASE_SHA=digest(child_lock),
                   SOURCE_PLAN_RUNTIME=bound["selected"], JIASHAN_DRAW_RUNTIME=bound["selected"],
                   PLAN_DRAW_WORKSPACE=bound["selected"])
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                 "-File", str(Path(bound["entry"]) / "tools/Invoke-FrozenPlanDraw.ps1")],
                                env=env, check=False)
    verify(lock)
    return result.returncode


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


def _check_session_step(folder, rec, index, ids):
    point = rec.get('sessionStep') or {}
    done = folder / 'step.done.json'
    if (point.get('index') != index or not point.get('id') or point['id'] in ids
            or not done.is_file() or digest(done) != rec['products'].get(done.name)):
        raise ValueError('连续生成步骤序号、身份或回执指纹不符')
    reply = read(done)
    if reply.get('id') != point['id'] or reply.get('ok') is not True or reply.get('error'):
        raise ValueError('连续生成步骤未正常完成')
    ids.add(point['id'])


def _verify_intake(folder,meta,writer,ids):
    survey,done=folder/'initial-survey.json',folder/'initial-step.done.json'
    if digest(survey)!=meta['survey'] or digest(done)!=meta['done']:
        raise ValueError('接续体检指纹不符')
    s,r=read(survey),read(done)
    if (s.get('mode')!='survey' or not r.get('id') or r['id'] in ids or r.get('ok') is not True or r.get('error')
            or any(s.get(key)!=writer[key] for key in ('session','sourceSHA256','workerSHA256','levelWorkerSHA256'))
            or digest(s['source'])!=writer['sourceSHA256']):
        raise ValueError('接续体检与写图身份或来源不符')
    ids.add(r['id'])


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
    sequence = None
    pair={}
    tail={}
    joined=set()
    isolated=set()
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
        if proof.get('afterStairs') is True or proof.get('flightsLast') is True:
            if proof.get('flightsLast') is True:joined.add(folder)
            if ((folder==directory/'writer' and folder not in joined) or 'sessionStep' not in rec
                    or close.get('nativeQuitConfirmed') is not True or proof.get('firstCaptionGroup')
                    or type(proof.get('sequenceLength')) is not int):
                raise ValueError('楼梯后处理阶段未隔离')
            tail[folder]=(proof['sequenceLength'],launch['nonce'],proof['launchSHA256'],proof['shutdownSHA256'])
        elif proof.get('firstCaptionGroup') is True:
            first=directory/'opening-numbers'/'batch-1'
            if (folder not in (directory/'writer',first) or proof.get('sequenceLength')!=2
                    or close.get('nativeQuitConfirmed') is not True or 'sessionStep' not in rec
                    or sequence or launch.get('nonce') in seen_sessions-set(pair.values())):
                raise ValueError('首批门窗宿主身份或目录不符')
            pair[folder]=launch.get('nonce')
        elif 'sequenceLength' in proof or 'sessionStep' in rec:
            size = proof.get('sequenceLength')
            identity = (size, proof['launchSHA256'], proof['shutdownSHA256'])
            if (type(size) is not int or size < 2 or 'sessionStep' not in rec
                    or (seen_sessions and sequence != identity) or close.get('nativeQuitConfirmed') is not True):
                raise ValueError('连续生成宿主或阶段数量不符')
            sequence = identity
        elif sequence or launch.get('nonce') in seen_sessions:
            raise ValueError('非连续作业重复使用宿主或混入连续生成作业')
        else:
            isolated.add(folder)
        if (not launch.get('nonce') or not launch.get('processId')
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
    columns = spec.get('columnReplacements') or []
    columns_done = False
    moves = spec.get('elevationTextMoves') or []
    moves_done = False
    step_ids = set()
    if tail:
        from source_plan_host import CAPTION_SINGLE_LIMIT,flights_last
        if joined and (joined!=set(tail) or not flights_last(spec) or directory/'writer' not in joined):
            raise ValueError('末步建梯作业条件或宿主不符')
        if (pair or sequence or isolated!=(set() if joined else {directory/'writer'}) or len(seen_sessions)!=(1 if joined else 2)
                or len(set(tail.values()))!=1 or next(iter(tail.values()))[0]!=len(tail)
                or sum(f.get('kind')=='TRStair' for f in spec.get('nativeFlights',[]))<2
                or not 0<len(target_numbers)<=2*CAPTION_SINGLE_LIMIT
                or len(tail)!=1+int(len(target_numbers)>CAPTION_SINGLE_LIMIT)+bool(columns)+bool(moves)+bool(joined)
                or len(tail)<2):
            raise ValueError('楼梯后处理进程、批次或保存点不符')
    if pair:
        from source_plan_host import CAPTION_SINGLE_LIMIT
        if (len(pair)!=2 or len(set(pair.values()))!=1 or sequence or
                len(target_numbers)<=CAPTION_SINGLE_LIMIT or len(by_input)<3):
            raise ValueError('首批门窗宿主或批次数量不符')
    from source_plan_host import CAPTION_SINGLE_LIMIT
    split_chain = sequence and len(target_numbers)>CAPTION_SINGLE_LIMIT
    if split_chain and (len(target_numbers)>2*CAPTION_SINGLE_LIMIT or not (columns or moves)
                        or sequence[0]!=3+bool(columns)+bool(moves)):
        raise ValueError('连续分批改号与后处理阶段不符')
    if sequence and (len(by_input) != sequence[0] or len(seen_sessions) != 1):
        raise ValueError('连续生成步骤数量或宿主数不符')
    surveyed=0
    while current in by_input:
        folder, rec, proof = by_input.pop(current)
        if pair and (folder in pair)!=(len(accepted)<2):
            raise ValueError('首批门窗未按顺序接续')
        if pair and folder in pair:
            if accepted and (proof['launchSHA256'],proof['shutdownSHA256'])!=(
                    accepted[0]['launchSHA256'],accepted[0]['shutdownSHA256']):
                raise ValueError('首批门窗启动及退出凭据不一致')
        if tail:
            if joined:
                _check_session_step(folder,rec,len(accepted)+4,step_ids)
                if not accepted:
                    prepared=directory/'prepared-plan.json'
                    if (folder!=directory/'writer' or digest(prepared)!=rec['resourceSHA256']['plan.json']
                            or read(prepared).get('nativeFlights')):
                        raise ValueError('首步提前建梯或写图不符')
            elif bool(accepted)!=(folder in tail):
                raise ValueError('后处理未接续独立写图')
            elif accepted:
                _check_session_step(folder,rec,len(accepted),step_ids)
        if sequence or folder in pair:
            if 'intake' in proof:
                if accepted or folder!=directory/'writer':raise ValueError('仅允许首步接续体检')
                _verify_intake(folder,proof['intake'],rec,step_ids)
                surveyed=1
            _check_session_step(folder, rec, len(accepted) + 1 + surveyed, step_ids)
        if moves_done:
            raise ValueError('标高文字移动后出现未登记的写图步骤')
        if rec['mode'] == 'repair' and folder == directory / 'native-elevations':
            stage_spec = directory / 'elevation-repair.json'
            summary = folder / 'repair-summary.json'
            from guarded_elevation_text import repair_spec, require_binding
            guard = None
            if 'rootSourceSHA256' in spec:
                basis = read(binding['inputs']['reviewBasis']['path'])
                require_binding(spec,basis,binding['sourceSHA256'])
                guard = basis['sourceGuard']
            expected = repair_spec(binding['sourceSHA256'],current,moves,guard)
            if (not accepted or not moves or columns_done != bool(columns)
                    or observed != target_numbers or not stage_spec.is_file() or read(stage_spec) != expected
                    or digest(stage_spec) != rec.get('resourceSHA256',{}).get('project-repair.json')
                    or not summary.is_file() or digest(summary) != rec['products'].get('repair-summary.json')
                    or read(summary).get('elevationTextMoves') != len(moves)):
                raise ValueError('标高移字输入、顺序或原生回执与作业锁不符')
            moves_done = True
        elif rec['mode'] == 'repair':
            stage_spec = directory / 'column-repair.json'
            records = folder / 'columns-replaced.json'
            resources = rec.get('resourceSHA256') or {}
            expected_spec = {'originalSHA256': binding['sourceSHA256'], 'inputSHA256': current,
                             **({'rootSourceSHA256': spec['rootSourceSHA256'], 'sourceChanges': spec['sourceChanges']}
                                if 'rootSourceSHA256' in spec else {}),
                             'columnReplacements': columns}
            if joined:
                expected_spec['lastFlights']=spec['nativeFlights']
                summary=folder/'repair-summary.json'
                if (digest(summary)!=rec['products'].get(summary.name)
                        or read(summary).get('flightsInserted')!=len(spec['nativeFlights'])):
                    raise ValueError('末步建梯原生回执不符')
            if (not accepted or columns_done or not columns or observed != target_numbers or
                    folder != directory / 'native-columns' or not stage_spec.is_file() or
                    digest(stage_spec) != resources.get('project-repair.json') or read(stage_spec) != expected_spec or
                    not resources.get('column-material.dwg') or
                    resources['column-material.dwg'] != binding['files'].get('assets/column-material.dwg') or
                    not records.is_file() or digest(records) != rec['products'].get('columns-replaced.json')):
                raise ValueError('独立柱转换阶段、材料或逐件凭据与作业锁不符 ' + str(folder))
            actual = read(records)
            if ([str(r.get('sourceHandle') or '').upper() for r in actual] !=
                    [str(r.get('handle') or '').upper() for r in columns] or
                    any(r.get('type') != 'TDbColumn' or not r.get('handle') for r in actual) or
                    len({r['handle'] for r in actual}) != len(columns)):
                raise ValueError('原生柱转换未逐件核销 ' + str(records))
            columns_done = True
        elif columns_done or rec['mode'] != ('captions' if accepted else 'write'):
            raise ValueError('原生写图与改号阶段次序错误 ' + str(folder))
        if rec['mode'] == 'captions':
            numbers = folder/'renumbered.json'
            if digest(numbers) != rec['products']['renumbered.json']:
                raise ValueError('原生改号读回指纹不符 ' + str(numbers))
            handles = set(read(numbers))
            if pair or split_chain or (tail and len(target_numbers)>CAPTION_SINGLE_LIMIT):
                if (tail or split_chain) and folder!=directory/'opening-numbers'/('batch-'+str(len(accepted))):
                    raise ValueError('后处理改号批次次序不符')
                first_plan=folder.parent/(folder.name.replace('batch-','plan-')+'.json')
                if (len(handles)>CAPTION_SINGLE_LIMIT or not first_plan.is_file()
                        or digest(first_plan)!=rec['resourceSHA256']['plan.json']
                        or {r['handle'] for r in read(first_plan)['captions']}!=handles):
                    raise ValueError('分批门窗对象或数量不符')
            if not handles or observed & handles:
                raise ValueError('原生分批改号出现空批或重复对象 ' + str(numbers))
            observed.update(handles)
        accepted.append(dict(path=str(folder/'receipt.json'), sha256=proof['nativeReceiptSHA256'],
                             source=current, output=rec['products']['candidate.dwg'],
                             shutdownSHA256=proof['shutdownSHA256'], launchSHA256=proof['launchSHA256']))
        current = rec['products']['candidate.dwg']
    if (not accepted or by_input or observed != target_numbers or columns_done != bool(columns)
            or moves_done != bool(moves)):
        raise ValueError('原生写图或分批改号未形成完整且唯一的原图至成图链')
    return accepted


def historical_exit(session, binding):
    from owned_plan_host import default_cache_runs_dir
    session = Path(session).resolve(strict=True)
    selected = Path(binding["selected"]).resolve()
    allowed_parents = {
        (selected / "host/runs").resolve(),
        default_cache_runs_dir(selected).resolve(),
    }
    if session.parent not in allowed_parents:
        raise ValueError(f"历史写手回执来自其他宿主：{session}")
    launch, close = read(session / "isolation-host-receipt.json"), read(session / "isolation-final.json")
    if (not launch.get("nonce") or not launch.get("processId") or Path(launch["session"]).resolve() != session
            or any(launch[k] != close.get(k) for k in ("session", "nonce", "processId"))
            or close.get("workerExited") is not True or close.get("workerExitCode") != 0
            or close.get("forcedTermination") is not False or close.get("timedOut") is not False
            or close.get("stillRunningOwnedWorker") is not False or close.get("inputDesktopChanged") is not False
            or close.get("workerForegroundEvents") != 0 or close.get("workerUserDesktopShowEvents") != 0
            or close.get("supervisorErrors")):
        raise ValueError(f"历史写手退出身份或状态不符：{session}")
    return dict(session=str(session), nonce=launch["nonce"], processId=launch["processId"],
                shutdownSHA256=digest(session / "isolation-final.json"))


def historical_loads(binding, work, staged_sha=None):
    route = read(Path(binding["entry"]) / "assets/local-generation-routes.json")["projects"][binding["sourceSHA256"]]
    writer = route.get("writerSHA256")
    work = Path(work)
    source = binding["sourceSHA256"]
    if writer:
        if writer == binding["files"].get("tools/ProjectPlan.dll"):
            modes = ["JIAWRITE"]
        elif writer == binding["files"].get("tools/SourcePlan.dll"):
            spec = read(Path(binding["selected"]) / "assets/source-plan/plan.json")
            modes = ["SOURCEPLANWRITE"]
            if any(c.get("newNumber") for c in spec.get("captions", ())):
                modes.append("SOURCEPLANCAPTIONS")
        else:
            raise ValueError("历史写手指纹缺少相应的实载核验入口")
        receipts = {}
        for path in work.rglob("receipt.json"):
            if path.stat().st_mtime >= binding["started"]:
                info = read(path)
                if info.get("mode") in modes:
                    receipts.setdefault(info["mode"], []).append((path, info))
        loads = []
        for mode in modes:
            matches = [(p, i) for p, i in receipts.get(mode, ()) if i.get("sourceSHA256") == source]
            if len(matches) != 1:
                raise ValueError("缺少唯一的本次历史写图阶段：" + mode)
            path, info = matches[0]
            folder = path.parent
            session = Path((folder / "session.txt").read_text("utf-8-sig").strip())
            exit_info = historical_exit(session, binding)
            readback = folder / "module-readback.sha256"
            output = digest(folder / "candidate.dwg")
            if (info.get("workerSHA256") != writer or digest(info["source"]) != source
                    or readback.read_text("utf-8-sig").strip().upper() != writer
                    or info["products"].get("module-readback.sha256") != digest(readback)
                    or digest(session / "module-readback.sha256") != digest(readback)
                    or info["products"].get("candidate.dwg") != output or digest(session / "candidate.dwg") != output):
                raise ValueError("历史写图实载模块、输入或候选图不符：" + mode)
            loads.append(dict(path=str(path), sha256=digest(path), mode=mode, moduleSHA256=writer,
                              source=source, output=output, **exit_info))
            source = output
        if staged_sha and staged_sha != source:
            raise ValueError("历史托管写手产物与出图候选不符")
        return loads

    writer = binding["files"]["tools/PlanNative.arx"]
    loads = []
    for path in work.rglob("host.json"):
        if path.stat().st_mtime < binding["started"]:
            continue
        info = read(path)
        op = info.get("execution") or {}
        if op.get("mode") not in ("generate", "template-finalize"):
            continue
        session = Path(info["session"])
        exit_info = historical_exit(session, binding)
        actual = list((session / "staging-final-archive").glob("PlanNative_*.arx"))
        if (info.get("nonce") != exit_info["nonce"] or info.get("moduleSHA256") != writer
                or len(actual) != 1 or digest(actual[0]) != writer):
            raise ValueError("历史原生写手与会话归档模块不符")
        output = digest(path.parent / "job/candidate.dwg")
        if op["mode"] == "generate":
            ledger = read(path.parent / "job/plan-rule-ledger.json")
            if (ledger.get("mode") != "generate" or ledger.get("engineSHA256") != writer
                    or ledger.get("sourceSHA256") != source or ledger.get("outputSHA256") != output):
                raise ValueError("历史整图原生写手台账与输入输出不符")
        loads.append(dict(path=str(path), sha256=digest(path), mode=op["mode"], moduleSHA256=writer,
                          source=op["sourceSHA256"], output=output, **exit_info))
    first = [row for row in loads if row["mode"] == "generate" and row["source"] == source]
    if len(first) != 1:
        raise ValueError("未找到从登记原图启动的唯一历史原生写手")
    if staged_sha and (first[0]["output"] != staged_sha and not any(
            row["mode"] == "template-finalize" and row["source"] == first[0]["output"]
            and row["output"] == staged_sha for row in loads)):
        raise ValueError("历史原生写手阶段未连至最终候选")
    return loads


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
    if binding.get("entryFiles") and binding.get("mode") == "generate":
        publication = Path(lock).parent / "publication"
        staged = list(publication.glob("*.dwg")) if publication.is_dir() else []
        if publication.is_dir() and len(staged) != 1:
            raise ValueError("历史正式入口缺少唯一候选 DWG")
        accepted = historical_loads(binding, work, digest(staged[0]) if staged else None)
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


def configure_native_linetypes(config, selected_profile, *, base=None, writer=None):
    """Set only the owned child profile's support-file path, before AutoCAD starts."""
    import winreg
    library=Path(config["supportComponent"]).parent.parent/"SYS"/"linetype.dbf"
    with library.open("rb") as stream:
        if not stream.read(1):raise ValueError("天正线型数据库为空 "+str(library))
    key=config["profileRegistry"]+"\\"+selected_profile+"\\General"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,winreg.KEY_QUERY_VALUE|winreg.KEY_SET_VALUE) as settings:
        previous=winreg.QueryValueEx(settings,"ACAD")
        value,kind=base or previous
        paths=[os.path.normcase(os.path.normpath(v)) for v in value.split(";") if v]
        if os.path.normcase(os.path.normpath(library.parent)) not in paths:
            value=str(library.parent)+";"+value
        if previous != (value,kind):
            (writer or winreg.SetValueEx)(settings,"ACAD",0,kind,value)
            if winreg.QueryValueEx(settings,"ACAD") != (value,kind):
                raise ValueError("专用宿主搜索路径读回不一致")


def commit_new_file(staged, target):
    """Atomically publish a same-volume temporary file without replacing an existing name."""
    if os.name == 'nt':
        os.rename(staged, target)  # Windows rename fails if the destination already exists.
    else:
        os.link(staged, target)  # POSIX rename would replace an existing destination.


def _open_publication_file(path, *, rollback=False):
    if os.name != 'nt':
        return path.open('rb')
    # The staging handle follows its own file through rename on any supported volume.
    # A rollback handle denies edits and renames until disposition of that exact file.
    import _winapi
    import msvcrt
    access = _winapi.GENERIC_READ | (0x10000 if rollback else 0)  # DELETE
    share = 1 if rollback else 1 | 4  # FILE_SHARE_READ, optionally FILE_SHARE_DELETE
    flags = 0x00200000 if rollback else 0  # Open the name itself for rollback, never follow reparse points.
    handle = _winapi.CreateFile(str(path), access, share, 0, _winapi.OPEN_EXISTING, flags, 0)
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _winapi.CloseHandle(handle)
        raise
    return os.fdopen(descriptor, 'rb')


def _mark_for_delete(stream):
    import ctypes
    import msvcrt
    from ctypes import wintypes
    set_info = ctypes.WinDLL('kernel32', use_last_error=True).SetFileInformationByHandle
    set_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    set_info.restype = wintypes.BOOL
    delete = ctypes.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile
    if not set_info(msvcrt.get_osfhandle(stream.fileno()), 4, ctypes.byref(delete), ctypes.sizeof(delete)):
        raise ctypes.WinError(ctypes.get_last_error())


def _withdraw_created(target, staged_file, expected):
    identity = os.fstat(staged_file.fileno())
    if os.name == 'nt':
        with _open_publication_file(target, rollback=True) as current:
            if (os.path.samestat(identity, os.fstat(current.fileno()))
                    and hashlib.file_digest(current, 'sha256').hexdigest().upper() == expected):
                _mark_for_delete(current)
    elif os.path.samestat(identity, target.lstat()) and digest(target) == expected:
        target.unlink()


def publish_staged(folder, destination, lock, *, pending_authorization=None):
    from contextlib import ExitStack
    from plan_host_support import publication_guard
    from plan_release_admission import evaluate_publish_gate, publish_reviewed_directory
    folder = Path(folder).resolve(strict=True)
    destination = Path(destination).absolute()
    review_json = Path(lock).parent / "drawing-review/review.json"
    accepted = read(review_json)
    dwg = Path(accepted['drawing'])
    initial = Path(accepted['inputDrawing'])
    if any(parent.name == '交付' for parent in destination.parents):
        if destination.parent.parent.name != '交付':
            raise ValueError('正式成果须发布到交付目录下全新的单个批次目录')
        result = publish_reviewed_directory(destination.parent, dwg, review_json.parent,
            pending_authorization=pending_authorization, output_name=destination.name)
        if not result['published']:
            raise ValueError('正式发布被拒 [rejected]：' + result['reason'])
        return
    if any((parent / 'review-completed.json').is_file() for parent in destination.parents):
        raise FileExistsError('既有正式批次不可改写：' + str(destination))
    gate = evaluate_publish_gate(
        review_json,
        dwg,
        pending_authorization=pending_authorization,
        publication_directory=destination.parent,
    )
    if not gate['canPublish']:
        raise ValueError(f"正式发布被拒 [{gate['releaseState']}]：{gate['reason']}")

    files = {}
    def register(path, name, expected):
        if Path(name).name != name or not name or digest(path) != expected:
            raise ValueError('附属成果发生变化：' + name)
        target = destination.parent / name
        if target in files and files[target][1] != expected:
            raise ValueError('同名交付项目指纹冲突：' + name)
        files[target] = (path, expected)

    for path in sorted(folder.iterdir()):
        if not path.is_file() or path == initial:
            continue
        if dwg != initial and path.suffix.lower() in ('.pdf', '.csv', '.txt', '.json'):
            continue
        register(path, path.name, digest(path))
    for product in accepted.get('deliveryFiles', []):
        register(Path(product['path']), product['name'], product['sha256'])
    register(dwg, initial.name, accepted['drawingSHA256'])

    destination.parent.mkdir(parents=True, exist_ok=True)
    guard_dir = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'PlanSkill' / 'publish-locks'
    guard_dir.mkdir(parents=True, exist_ok=True)
    directory_key = os.path.normcase(str(destination.parent.resolve())).encode('utf-8')
    guard = guard_dir / hashlib.sha256(directory_key).hexdigest()
    # Use the private job directory on the same volume so a crash cannot leave loose files in delivery.
    staging_parent = folder.parent if folder.stat().st_dev == destination.parent.stat().st_dev else destination.parent
    with publication_guard(guard, time.monotonic() + 30, 0.1), tempfile.TemporaryDirectory(dir=staging_parent) as staging, ExitStack() as handles:
        moves = []
        for target, (src, expected) in files.items():
            if target.exists():
                if digest(target) != expected:
                    raise FileExistsError(target)
                continue
            staged = Path(staging) / target.name
            shutil.copyfile(src, staged)
            if digest(staged) != expected:
                raise ValueError('成果暂存校验失败：' + target.name)
            moves.append((staged, target))
        created = []
        try:
            for staged, target in moves:
                staged_file = handles.enter_context(_open_publication_file(staged))
                commit_new_file(staged, target)
                created.append((target, staged_file))
        except BaseException as failure:
            for target, staged_file in reversed(created):
                try:
                    _withdraw_created(target, staged_file, files[target][1])
                except FileNotFoundError:
                    pass  # The file has already been withdrawn.
                except OSError as error:
                    failure.add_note(f'未能撤回 {target}：{error}')
            raise


def package_content_digest(root):
    """Compute a deterministic canonical SHA-256 over all tracked skill release files."""
    files = release_files(root)
    raw = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper()


def verify_version_content_uniqueness(package_version, content_digest, version_registry):
    """Fail if an already-recorded packageVersion is bound to a different content digest."""
    ver = str(package_version or "").strip()
    dig = str(content_digest or "").strip().upper()
    if not ver or not dig:
        raise ValueError("packageVersion 与 contentDigest 不能为空")
    if isinstance(version_registry, (str, Path)):
        reg_path = Path(version_registry)
        data = read(reg_path) if reg_path.is_file() else {}
    elif isinstance(version_registry, dict):
        data = version_registry
    else:
        raise TypeError("version_registry 须为 dict 或 JSON 路径")
    mapping = data.get("versions") if isinstance(data, dict) and isinstance(data.get("versions"), dict) else data
    existing = mapping.get(ver) if isinstance(mapping, dict) else None
    if isinstance(existing, dict):
        existing = existing.get("contentDigest") or existing.get("packageContentSHA256") or existing.get("digest")
    if existing is not None and str(existing).strip():
        existing_norm = str(existing).strip().upper()
        if existing_norm != dig:
            raise ValueError(f"版本与内容指纹冲突：packageVersion={ver} 已绑定 {existing_norm}，禁止复用给新内容 {dig}")
        return {"ok": True, "packageVersion": ver, "contentDigest": dig, "matchedExisting": True}
    return {"ok": True, "packageVersion": ver, "contentDigest": dig, "matchedExisting": False}


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "run-historical":
        raise SystemExit(run_historical(Path(sys.argv[2]), sys.argv[3], sys.argv[4:]))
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
    p.add_argument("--basis-directory", type=Path)
    p.add_argument("--actual-input",nargs=2,action="append",default=[])
    a=p.parse_args()
    if a.action=="begin":
        begin(a.root,a.source,a.mode,a.lock,a.machine,a.module,not a.direct,a.actual_input,a.basis_directory)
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
