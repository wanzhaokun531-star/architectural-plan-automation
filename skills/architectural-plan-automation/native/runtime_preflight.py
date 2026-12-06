"""Read-only discovery, runtime preflight, and rule contract checks; never launches CAD."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path


UNIFIED_MODES = {
    'intake': {
        'entry': 'tools/Invoke-PlanIntake.ps1',
        'reason': '只读原图一次性体检、冲突筛查与 draft 骨架生成',
    },
    'generate': {
        'entry': 'tools/Invoke-PlanDraw.ps1 -PlanSpec <plan.json> -ReviewBasis <basis.json>',
        'reason': '统一数据驱动整图深化（含分批改号、双跑/多跑楼梯、室内空调与布局实打准备）',
    },
    'local-repair': {
        'entry': 'tools/Invoke-PlanLocalRepair.ps1',
        'reason': '已有成图局部标注微调与可选 -PlotCheck 单会话纸面复核',
    },
    'indoor-ac': {
        'entry': 'tools/Invoke-PlanIndoorAC.ps1',
        'reason': '已有成图室内空调与穿墙孔专项修订（acOnly）',
    },
    'review': {
        'entry': 'tools/Invoke-PlanReview.ps1',
        'reason': '已有成图独立重开复核、同版 PDF 实打与 PlanDrawingReview 逐墙高度终核',
    },
    'linework-inspect': {
        'entry': 'tools/Invoke-PlanDraw.ps1 -InspectFramedLinework',
        'reason': '只读普通 CAD 线稿图框、楼层与门洞清点',
    },
}


# The four release-bound entry points run begin() before dispatch. Intake
# uses SourcePlanSession directly; linework-inspect uses accoreconsole.
BOUND_MODES = {'generate', 'local-repair', 'indoor-ac', 'review'}
MODE_FILES = {
    'intake': ('native/plan_source_intake.py', 'native/source_plan_host.py', 'native/p0_openings.py',
               'native/p0_axes.py', 'native/p1_rooms.py', 'native/p1_kitchens.py', 'native/p0_holes.py', 'native/ac_room_coverage.py',
               'native/plan_runtime_identity.py', 'native/plan_cad_mutex.py', 'tools/SourcePlan.dll',
               'tools/SourcePlanLevel.arx', 'host/controller/OwnedHostHelpers.dll'),
    'generate': ('tools/Invoke-PlanRelease.ps1', 'native/source_bound_draw.py', 'native/p0_review.py',
                 'native/p1_room_review.py', 'native/p2_ac_review.py'),
    'local-repair': ('native/plan_local_repair.py',),
    'indoor-ac': ('native/indoor_ac.py', 'native/p2_ac_review.py'),
    'review': ('native/plan_job_review.py', 'native/plan_print_review.py', 'native/p0_review.py',
               'native/p1_room_review.py', 'native/p2_ac_review.py'),
    'linework-inspect': ('native/framed_linework.py',),
}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def typography_contract(skill):
    folder = Path(skill) / 'assets/annotation-template'
    raw = (folder / 'standard.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest().upper()
    standard = json.loads(raw.decode('utf-8-sig'))
    rows = (folder / 'typography.tsv').read_text('ascii').splitlines()
    if not rows or rows[0].split() != ['PLANFONTS1', digest] or rows[-1] != 'END':
        raise ValueError('原生文字执行参数与现行规则指纹不一致，先同步资源；不回退旧常数。')
    found = {}
    for row in rows[1:-1]:
        fields = row.split()
        if len(fields) != 7 or fields[0] != 'STYLE' or fields[1] in found:
            raise ValueError('原生文字执行参数重复或格式不符')
        values = tuple(map(float, fields[4:]))
        if not all(math.isfinite(x) for x in values):
            raise ValueError('文字参数非有限数')
        found[fields[1]] = (fields[2], fields[3], *values)
    expected = {
        s['name']: (s['font'], s['bigFont'], float(s['heightMM']), float(s['width']), float(s['fixedHeight']))
        for s in standard['finalTypographyPolicy']['styles']
    }
    styles = {row['name']: row for row in standard['finalTypographyPolicy']['styles']}
    if (styles['_TCH_DIM']['width'] != 0.7 or styles['_TCH_WINDOW'].get('nativeTextHeight') != 2.5
            or styles['_TCH_WINDOW'].get('verifyPrintedHeightMM') != 2.5):
        raise ValueError('平面文字规则要求尺寸宽度0.7、门窗特性及实打字高均为2.5')
    if found != expected:
        raise ValueError('文字执行参数与当前强规则值不一致')
    return {'policySHA256': digest, 'styles': sorted(found), 'verified': True}


def discover_workspace(explicit, cwd, skill, mode='generate'):
    skill = Path(skill).resolve()
    ctrl_name = 'host/machine.json' if mode == 'linework-inspect' else 'host/controller/启动隔离桌面宿主.ps1'
    if (skill / ctrl_name).is_file() and (skill / 'host/machine.json').is_file():
        if explicit and Path(explicit).resolve() != skill:
            raise ValueError('已安装的独立 skill 仅使用本次发行目录中的隔离宿主')
        return skill
    location = skill / 'host/location.json'
    if location.is_file() and read(location).get('mode') == 'standalone-installed-host':
        raise ValueError('工作目录缺少本版独立宿主或本机配置，请安装完整 skill')
    configured = explicit or os.environ.get('PLAN_DRAW_WORKSPACE')
    if configured:
        root = Path(configured).resolve()
        if (root / ctrl_name).is_file() and (root / 'host/machine.json').is_file():
            return root
        raise ValueError('指定的隔离宿主工作区无效：' + str(root))
    cwd = Path(cwd).resolve()
    for root in (skill, cwd, *cwd.parents):
        if (root / ctrl_name).is_file() and (root / 'host/machine.json').is_file():
            return root
    raise ValueError('未找到隔离宿主及 host/machine.json，请先运行 tools/Install-PlanDraw.ps1。')


def inspect_runtime(skill, workspace, mode='generate'):
    skill = Path(skill).resolve()
    workspace = Path(workspace).resolve()
    controller = workspace / 'host/controller'
    machine = workspace / 'host/machine.json'
    files = [machine]
    if mode != 'linework-inspect':
        files.extend(controller / name for name in ('启动隔离桌面宿主.ps1', 'IsolatedCadHostNative.cs', 'OwnedHostHelpers.dll'))
        files.extend(skill / name for name in ('tools/SourcePlan.dll', 'tools/SourcePlanLevel.arx'))
        if mode != 'intake':
            files.append(skill / 'tools/PlanDrawingReview.dll')
    missing = []
    configured = machine.is_file()
    if configured:
        config = read(machine)
        if mode == 'linework-inspect' and config.get('acadPath'):
            files.append(Path(config['acadPath']).with_name('accoreconsole.exe'))
        required = ('acadPath',) if mode == 'linework-inspect' else ('profile', 'profileRegistry', 'acadPath', 'template', 'supportComponent')
        for key in required:
            if not config.get(key):
                missing.append(f'{machine}#{key}')
        for key in (('acadPath',) if mode == 'linework-inspect' else ('acadPath', 'template', 'supportComponent')):
            if config.get(key):
                files.append(Path(config[key]))
    missing.extend(str(path) for path in files if not path.is_file())
    return {
        'ready': not missing,
        'workspaceRoot': str(workspace),
        'portableHost': True,
        'workerConfig': str(machine) if configured else None,
        'missing': missing,
        'scope': '统一引擎、隔离桌面宿主与本机 CAD 资源检查；不证明图纸验收已通过',
    }


def inspect_project_routes(skill, source=None, workspace_root=None):
    """Read local project generation routes without treating route entries as generic module admission."""
    route_file = Path(skill) / 'assets/local-generation-routes.json'
    routes = []
    by_hash = {}
    if route_file.is_file():
        projects = read(route_file).get('projects', {})
        for source_sha, entry in sorted(projects.items()):
            runtime_path = Path(entry.get('runtime', ''))
            entry_script = runtime_path / 'tools/Invoke-PlanDraw.ps1'
            runtime_exists = runtime_path.is_dir()
            entry_verified = (entry_script.is_file() and
                              hashlib.sha256(entry_script.read_bytes()).hexdigest().upper() ==
                              str(entry.get('entrySHA256', '')).upper())
            route_error = None
            try:
                from plan_runtime_identity import host_resource_paths, project_input_paths, routed_files
                routed_files(skill, source_sha.upper(), entry)
                machine = (Path(workspace_root) if workspace_root is not None else runtime_path) / 'host/machine.json'
                host_resource_paths(machine)
                project_input_paths(entry)
            except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
                route_error = str(error)
            row = {
                'sourceSHA256': source_sha.upper(),
                'runtime': str(runtime_path),
                'runtimeExists': runtime_exists,
                'entryVerified': entry_verified,
                'modes': ['generate'] if entry_verified and not route_error else [],
                'error': route_error,
            }
            routes.append(row)
            by_hash[source_sha.upper()] = row
    source_route = None
    if source is not None:
        source_sha = hashlib.sha256(Path(source).read_bytes()).hexdigest().upper()
        matched = by_hash.get(source_sha)
        if matched:
            source_route = {
                'sourceSHA256': source_sha,
                'matched': True,
                'runtime': matched['runtime'],
                'runtimeExists': matched['runtimeExists'],
                'entryVerified': matched['entryVerified'],
                'admittedModes': matched['modes'],
                'error': matched['error'],
            }
        else:
            source_route = {'sourceSHA256': source_sha, 'matched': False, 'admittedModes': []}
    return {'routes': routes, 'sourceRoute': source_route}


def inspect_source_plan_engine(skill):
    """Report availability and hashes of the unified SourcePlan + PlanDrawingReview engine."""
    skill = Path(skill).resolve()
    writer_dll = skill / 'tools/SourcePlan.dll'
    level_arx = skill / 'tools/SourcePlanLevel.arx'
    review_dll = skill / 'tools/PlanDrawingReview.dll'
    missing_ac_deps = [pkg for pkg in ('shapely', 'scipy', 'pymupdf') if importlib.util.find_spec(pkg) is None]
    try:
        from plan_runtime_identity import registered_files
        registered_files(skill, skill / 'assets/release-locks/default.json', '本机登记发行')
        registration_error = None
    except (ImportError, OSError, ValueError, KeyError, TypeError) as error:
        registration_error = str(error)
    missing_by_mode = {}
    for mode, meta in UNIFIED_MODES.items():
        files = (meta['entry'].split()[0], 'native/owned_plan_host.py', 'native/plan_skill_scope.py', *MODE_FILES[mode])
        missing = [name for name in files if not (skill / name).is_file()]
        if mode in BOUND_MODES and registration_error:
            missing.append(registration_error)
        if mode == 'indoor-ac':
            missing.extend(missing_ac_deps)
        missing_by_mode[mode] = missing
    available = not any(missing_by_mode.values())
    return {
        'available': available,
        'missingByMode': missing_by_mode,
        'writerDLL': str(writer_dll),
        'writerSHA256': hashlib.sha256(writer_dll.read_bytes()).hexdigest().upper() if writer_dll.is_file() else None,
        'levelARX': str(level_arx),
        'levelSHA256': hashlib.sha256(level_arx.read_bytes()).hexdigest().upper() if level_arx.is_file() else None,
        'reviewDLL': str(review_dll),
        'reviewSHA256': hashlib.sha256(review_dll.read_bytes()).hexdigest().upper() if review_dll.is_file() else None,
        'intakeEntry': 'tools/Invoke-PlanIntake.ps1',
        'drawEntry': 'tools/Invoke-PlanDraw.ps1 -PlanSpec <plan.json> -ReviewBasis <basis.json>',
        'localRepairEntry': 'tools/Invoke-PlanLocalRepair.ps1',
        'reviewEntry': 'tools/Invoke-PlanReview.ps1',
        'indoorACEntry': 'tools/Invoke-PlanIndoorAC.ps1',
        'indoorACReady': not missing_by_mode['indoor-ac'],
        'indoorACMissingDeps': missing_ac_deps,
        'constructionDepthContract': 'assets/annotation-template/construction-depth-template.json',
        'capabilities': [
            'blank-source-openings',
            'tmulti-stair',
            'non-dbtext-rooms',
            'dynamic-block-rooms',
            'opening-style-normalization',
            'native-column-replacement',
            'tch-dim-auto-calibration',
            'short-dim-pre-avoidance',
            'plan-draft-intake',
            'in-place-local-repair',
            'full-model-residual-gate',
            'indoor-ac-rules',
            'native-wall-height-readback',
            'construction-depth-gates',
            'kitchen-bath-holes-pd1-pd3',
            'drainage-and-rainwater-pipes',
            'template-bottom-strip-and-titleblock',
            'outdoor-step-riser-check',
        ],
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace-root', type=Path)
    p.add_argument('--source', type=Path, help='Optional source DWG to check against registered local generation routes')
    p.add_argument('--mode', choices=sorted(UNIFIED_MODES), default='generate')
    p.add_argument('--module-only', action='store_true')
    p.add_argument('--direct', action='store_true', help='Check the current release for an explicit -PlanSpec instead of applying the historical source route')
    p.add_argument('--list-modes', action='store_true', help='List unified engine modes and project routes; does not start CAD')
    args = p.parse_args(argv)
    skill = Path(__file__).resolve().parents[1]
    try:
        contract = typography_contract(skill)
        route_info = inspect_project_routes(skill, args.source, args.workspace_root)
        engine_info = inspect_source_plan_engine(skill)
        source_route = route_info['sourceRoute']
        routed = bool(source_route and source_route['matched'] and not args.direct)
        missing_by_mode = {key: list(value) for key, value in engine_info['missingByMode'].items()}
        if missing_by_mode['generate']:
            for registered_route in route_info['routes']:
                registered_route['modes'] = []
        if source_route and source_route['matched']:
            if missing_by_mode['generate']:
                source_route['admittedModes'] = []
            if routed and source_route.get('error'):
                missing_by_mode['generate'].append(source_route['error'])
        if args.list_modes:
            modes = {}
            for mode, meta in UNIFIED_MODES.items():
                modes[mode] = {
                    'admitted': not missing_by_mode[mode],
                    'missing': missing_by_mode[mode],
                    'entry': meta['entry'],
                    'reason': meta['reason'],
                }
            if routed and 'generate' in source_route['admittedModes']:
                guidance = (
                    '当前原图已命中本机已登记分流项目，可通过 tools/Invoke-PlanDraw.ps1 -Mode generate 执行；'
                    '未命中分流的新原图请先运行 tools/Invoke-PlanIntake.ps1 并使用 '
                    'tools/Invoke-PlanDraw.ps1 -PlanSpec <plan.json> -ReviewBasis <basis.json>。'
                )
            elif not missing_by_mode['generate']:
                guidance = (
                    '已启用统一数据驱动引擎 SourcePlan.dll + SourcePlanLevel.arx + PlanDrawingReview.dll，整图生成依赖已核验。'
                    '新原图切勿克隆独立发行包或改写 C++/C#：请先运行 tools/Invoke-PlanIntake.ps1 '
                    '一次性体检并生成 plan、review-basis 与独立 P0 依据草稿，集中确认后补全数据直接调用 '
                    'tools/Invoke-PlanDraw.ps1 -Source <原图> -PlanSpec <plan.json> -ReviewBasis <basis.json> -Output <新DWG>；'
                    '纸面微调阶段仅走 tools/Invoke-PlanLocalRepair.ps1 -PlotCheck 快速局部修正并实打（跳过逐墙重核）；'
                    '确认无遮挡后仅走 1 次 Invoke-PlanReview.ps1 -Final（由 PlanDrawingReview.dll 直接重开读取全墙高度）；'
                    '已有成图空调专项走 tools/Invoke-PlanIndoorAC.ps1。'
                )
            else:
                guidance = '整图生成暂不可用：' + '，'.join(missing_by_mode['generate'])
            result = {
                'engine': 'SourcePlan',
                'sourcePlanSHA256': engine_info['writerSHA256'],
                'sourcePlanLevelSHA256': engine_info['levelSHA256'],
                'drawingReviewSHA256': engine_info['reviewSHA256'],
                'typographyContract': contract,
                'modes': modes,
                'registeredProjectRoutes': route_info['routes'],
                'sourcePlanEngine': engine_info,
                'effectiveGuidance': guidance,
                'generationRoute': 'historical' if routed else 'direct',
            }
            if source_route is not None:
                result['sourceRoute'] = source_route
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        compatible = not missing_by_mode[args.mode]
        result = {
            'engine': 'SourcePlan',
            'mode': args.mode,
            'generationRoute': 'historical' if routed else 'direct',
            'compatible': compatible,
            'missing': missing_by_mode[args.mode],
            'typographyContract': contract,
            'sourcePlanEngine': engine_info,
        }
        if route_info['sourceRoute'] is not None and route_info['sourceRoute']['matched']:
            result['routedProjectMatch'] = route_info['sourceRoute']
        if not args.module_only and compatible:
            if args.mode == 'generate' and (routed or args.direct) and args.workspace_root:
                workspace = args.workspace_root.resolve(strict=True)
            else:
                workspace = discover_workspace(args.workspace_root, Path.cwd(), skill, args.mode)
            result['runtime'] = inspect_runtime(skill, workspace, args.mode)
        result['ready'] = bool(result['compatible'] and result.get('runtime', {}).get('ready', True))
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {'ready': False, 'error': str(error)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ready'] else 2


if __name__ == '__main__':
    from plan_skill_scope import activate_plan_process
    activate_plan_process()
    raise SystemExit(main())
