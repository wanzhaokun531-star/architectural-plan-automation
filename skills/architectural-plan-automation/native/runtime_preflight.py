"""Read-only discovery, runtime preflight, and rule contract checks; never launches CAD."""
import argparse
import hashlib
import subprocess
import sys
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
               'native/plan_runtime_identity.py', 'native/plan_host_support.py', 'tools/SourcePlan.dll',
               'tools/SourcePlanLevel.arx', 'host/controller/OwnedHostHelpers.dll'),
    'generate': ('native/plan_pdf_ink.py', 'tools/Invoke-FrozenPlanDraw.ps1', 'tools/Invoke-PlanRelease.ps1', 'native/source_bound_draw.py', 'native/p0_review.py',
                 'native/p1_room_review.py', 'native/p2_ac_review.py'),
    'local-repair': ('native/plan_local_repair.py', 'native/plan_pdf_ink.py'),
    'indoor-ac': ('native/plan_pdf_ink.py', 'native/indoor_ac.py', 'native/p2_ac_review.py'),
    'review': ('native/plan_pdf_ink.py', 'native/plan_job_review.py', 'native/plan_print_review.py', 'native/p0_review.py',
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


def check_rule_value_consistency(skill, *, strict=False):
    """Cross-check opening caption height & width across standard.json, typography.tsv, and all-plan-rules.json (A6 self-check)."""
    import re
    skill = Path(skill)
    std_path = skill / 'assets/annotation-template/standard.json'
    tsv_path = skill / 'assets/annotation-template/typography.tsv'
    rules_path = skill / 'assets/plan-policy/all-plan-rules.json'

    sources = {}
    conflicts = []

    if std_path.is_file():
        try:
            std = read(std_path)
        except (OSError, ValueError):
            std = None
        if isinstance(std, dict):
            styles = {s['name']: s for s in (std.get('finalTypographyPolicy') or {}).get('styles', []) if isinstance(s, dict) and s.get('name')}
            win = styles.get('_TCH_WINDOW') or {}
            if win.get('heightMM') is not None:
                sources['standard.json:_TCH_WINDOW.heightMM'] = float(win['heightMM'])
            if win.get('width') is not None:
                sources['standard.json:_TCH_WINDOW.width'] = float(win['width'])

    if tsv_path.is_file():
        try:
            lines = tsv_path.read_text('ascii', errors='replace').splitlines()
        except OSError:
            lines = []
        for line in lines:
            parts = line.split()
            if len(parts) == 7 and parts[0] == 'STYLE' and parts[1] == '_TCH_WINDOW':
                try:
                    sources['typography.tsv:_TCH_WINDOW.heightMM'] = float(parts[4])
                    sources['typography.tsv:_TCH_WINDOW.width'] = float(parts[5])
                except ValueError:
                    pass

    if rules_path.is_file():
        try:
            rdata = read(rules_path)
        except (OSError, ValueError):
            rdata = None
        rlist = rdata.get('rules') if isinstance(rdata, dict) else (rdata if isinstance(rdata, list) else ())
        for entry in rlist or ():
            if not isinstance(entry, dict):
                continue
            rid = entry.get('id')
            if rid not in ('L08', 'TL04'):
                continue
            text = str(entry.get('rule') or '')
            m_h = re.search(r'(?:纸面名义字高统一为|纸面|特性文字高度)\s*(\d+(?:\.\d+)?)\s*(?:mm)?', text, re.I)
            if m_h:
                sources[f'all-plan-rules.json:{rid}.heightMM'] = float(m_h.group(1))
            m_w = re.search(r'宽度因子\s*(\d+(?:\.\d+)?)', text)
            if m_w:
                sources[f'all-plan-rules.json:{rid}.width'] = float(m_w.group(1))

    height_sources = {k: v for k, v in sources.items() if k.endswith('.heightMM')}
    width_sources = {k: v for k, v in sources.items() if k.endswith('.width')}
    if len({round(v, 4) for v in height_sources.values()}) > 1:
        summary = ' vs '.join(f'{k}={v:g}mm' for k, v in sorted(height_sources.items()))
        conflicts.append({
            'parameter': 'opening_caption_height_mm',
            'sources': height_sources,
            'detail': f'门窗字高机读规则数值冲突（即便各文件 SHA 均有效）：{summary}',
        })
    if len({round(v, 4) for v in width_sources.values()}) > 1:
        summary = ' vs '.join(f'{k}={v:g}' for k, v in sorted(width_sources.items()))
        conflicts.append({
            'parameter': 'opening_caption_width_factor',
            'sources': width_sources,
            'detail': f'门窗字宽机读规则数值冲突：{summary}',
        })

    result = {
        'consistent': not conflicts,
        'sources': sources,
        'conflicts': conflicts,
    }
    if strict and conflicts:
        raise ValueError('；'.join(c['detail'] for c in conflicts))
    return result


def discover_workspace(explicit, cwd, skill, mode='generate'):
    skill = Path(skill).resolve()
    root = Path(explicit).resolve() if explicit else skill
    if not (root / 'host/machine.json').is_file():
        raise ValueError('所选工作区缺少 host/machine.json：' + str(root))
    return root


PRINT_PACKAGES = ('shapely', 'scipy', 'pymupdf', 'PIL', 'numpy')
MODE_PACKAGES = {
    'generate': PRINT_PACKAGES, 'review': PRINT_PACKAGES, 'indoor-ac': PRINT_PACKAGES,
    'intake': ('shapely',), 'local-repair': (), 'linework-inspect': ('ezdxf',),
}


def package_failures(python, packages, cache):
    """Import using the executable the selected launcher will actually start."""
    key = (str(python), tuple(packages))
    if key not in cache:
        probe = """import importlib, json, sys
failures = []
if sys.version_info < (3, 11) or sys.maxsize <= 2 ** 32:
    failures.append('Requires Python >= 3.11 (64-bit)')
for name in sys.argv[1:]:
    try:
        module = importlib.import_module(name)
        if name == 'shapely':
            module.union_all([], grid_size=0.0001)
        if name == 'PIL':
            importlib.import_module('PIL.ImageDraw')
    except Exception as error:
        failures.append(name + ' (' + str(error) + ')')
print(json.dumps(failures))
"""
        try:
            check = subprocess.run([str(python), '-B', '-X', 'utf8', '-c', probe, *packages],
                                   capture_output=True, text=True, encoding='utf-8', timeout=30, check=True)
            cache[key] = json.loads(check.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            cache[key] = [f'Python 依赖探测失败 {python}：{error}']
    return cache[key]


def registry_failures(config):
    import winreg
    name = config['profile']
    if not name.startswith('CodexS1Native_') or '/' in name or chr(92) in name:
        return ['所选配置不是有效的隔离宿主 profile：' + name]
    registry = config['profileRegistry'] + '\\' + config['profile'] + r'\Variables'
    problems = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry) as key:
            trusted = winreg.QueryValueEx(key, 'TRUSTEDPATHS')[0]
            secure, kind = winreg.QueryValueEx(key, 'SECURELOAD')
        if kind not in (winreg.REG_SZ, winreg.REG_DWORD) or str(secure) not in ('1', '2'):
            problems.append(registry + '#SECURELOAD')
        entries = [Path(os.path.expandvars(x.strip().strip('"'))).resolve() for x in trusted.split(';') if x.strip()]
        # Stage DLL/ARX modules are loaded from fresh per-session subdirectories.
        # Split the recursive suffix before resolving: Windows normalizes trailing dots.
        recursive = [Path(os.path.expandvars(x[:-4])).resolve() for value in trusted.split(';')
                     if (x := value.strip().strip('"').replace('/', '\\')).endswith(r'\...')]
        stage = Path(config['stagingRoot']).resolve()
        kernel = Path(config['supportComponent']).resolve().parent
        if not any(stage.is_relative_to(root) for root in recursive):
            problems.append(registry + '#TRUSTEDPATHS stagingRoot')
        if kernel not in entries and not any(kernel.is_relative_to(root) for root in recursive):
            problems.append(registry + '#TRUSTEDPATHS supportComponent')
    except (OSError, TypeError, ValueError, AttributeError) as error:
        problems.append(f'{registry} TRUSTEDPATHS / SECURELOAD：{error}')
    return problems


def inspect_runtime(skill, workspace, mode='generate', *, historical=False, plot_check=False, cache=None):
    skill, workspace = Path(skill).resolve(), Path(workspace).resolve()
    controller = workspace / 'host/controller'
    machine = workspace / 'host/machine.json'
    files, missing = [machine], []
    if mode != 'linework-inspect':
        files.extend(controller / name for name in ('启动隔离桌面宿主.ps1', 'IsolatedCadHostNative.cs'))
        if historical:
            files.append(workspace / 'tools/PlanNative.arx')
        else:
            files.extend((controller / 'OwnedHostHelpers.dll', skill / 'tools/SourcePlan.dll', skill / 'tools/SourcePlanLevel.arx'))
            if mode != 'intake':
                files.append(skill / 'tools/PlanDrawingReview.dll')
    if machine.is_file():
        try:
            from plan_runtime_identity import read_machine
            config = read_machine(machine)
        except (OSError, ValueError) as error:
            missing.append(f'{machine}：{error}')
            config = {}
        for key in ('acadPath', 'python', 'template', 'stagingRoot', 'supportComponent', 'profileRegistry', 'profile'):
            if key in config and not isinstance(config[key], str):
                missing.append(str(machine) + '#' + key)
                config.pop(key)
        required = ['acadPath', 'python']
        if mode == 'linework-inspect':
            if config.get('acadPath'):
                files.append(Path(config['acadPath']).with_name('accoreconsole.exe'))
        else:
            required += ['supportComponent', 'template', 'stagingRoot', 'profile', 'profileRegistry']
            files.extend(Path(config[k]) for k in ('supportComponent', 'template') if config.get(k))
            if config.get('supportComponent'):
                files.append(Path(config['supportComponent']).parent.parent / 'SYS/linetype.dbf')
            fonts = config.get('fonts') or {}
            if not isinstance(fonts, dict):
                fonts = {}
                missing.append(str(machine) + '#fonts')
            for font in ('tssdeng.shx', 'hztxt.shx', 'simplex.shx', 'gbcbig.shx'):
                if not fonts.get(font):
                    missing.append(str(machine) + '#fonts/' + font)
            for font, location in fonts.items():
                if isinstance(location, str) and location:
                    files.append(Path(location))
                else:
                    missing.append(str(machine) + '#fonts/' + font)
            if config.get('stagingRoot'):
                stage = Path(config['stagingRoot'])
                if not stage.is_dir() or not os.access(stage, os.W_OK):
                    missing.append(f'{stage} (stagingRoot)')
            if all(config.get(k) for k in ('stagingRoot', 'supportComponent', 'profile', 'profileRegistry')):
                missing.extend(registry_failures(config))
        missing.extend(f'{machine}#{k}' for k in required if not config.get(k))
        files.extend(Path(config[k]) for k in ('acadPath', 'python') if config.get(k))
        if config.get('python') and Path(config['python']).is_file():
            packages = PRINT_PACKAGES if plot_check and mode == 'local-repair' else MODE_PACKAGES[mode]
            missing.extend(package_failures(config['python'], packages, {} if cache is None else cache))
    missing.extend(str(path) for path in files if not path.is_file())
    return {'ready': not missing, 'workspaceRoot': str(workspace), 'portableHost': True,
            'workerConfig': str(machine) if machine.is_file() else None, 'missing': missing}


def inspect_project_routes(skill, source=None, workspace_root=None, *, module_only=False, cache=None, review_basis=None):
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
            package_verified = False
            package_error = None
            host_runnable = False
            host_error = None
            selected = runtime_path
            try:
                from plan_runtime_identity import project_input_paths, route_machine, routed_files
                registered = routed_files(skill, source_sha.upper(), entry)
                project_input_paths(entry)
                package_verified = bool(runtime_exists and entry_verified)
            except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
                package_error = str(error)
                route_error = package_error
            if package_error is None and not module_only:
                try:
                    explicit = Path(workspace_root) / 'host/machine.json' if workspace_root else None
                    selected = route_machine(runtime_path, entry, explicit, registered).parent.parent
                    check = inspect_runtime(runtime_path, selected, historical=True, cache=cache)
                    problems = list(check['missing'])
                    declared = Path(skill) / 'assets/project-review-bases' / (source_sha + '.json')
                    if review_basis or declared.is_file():
                        reviewer = inspect_runtime(skill, skill, 'review', cache=cache)
                        problems.extend('独立终核宿主：' + error for error in reviewer['missing'])
                    if problems:
                        raise ValueError('，'.join(problems))
                    host_runnable = True
                except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
                    host_error = str(error)
                    route_error = host_error
            elif package_error is None and module_only:
                host_runnable = False
            row = {
                'sourceSHA256': source_sha.upper(),
                'runtime': str(runtime_path),
                'runtimeExists': runtime_exists,
                'selectedRuntime': str(selected) if not (module_only or route_error) else str(runtime_path),
                'entryVerified': entry_verified,
                'packageVerified': package_verified,
                'packageError': package_error,
                'hostRunnable': host_runnable,
                'hostError': host_error,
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
                'selectedRuntime': matched['selectedRuntime'],
                'entryVerified': matched['entryVerified'],
                'packageVerified': matched['packageVerified'],
                'packageError': matched['packageError'],
                'hostRunnable': matched['hostRunnable'],
                'hostError': matched['hostError'],
                'admittedModes': matched['modes'],
                'error': matched['error'],
            }
        else:
            source_route = {'sourceSHA256': source_sha, 'matched': False, 'admittedModes': []}
    return {'routes': routes, 'sourceRoute': source_route}


def inspect_source_plan_engine(skill, *, module_only=False, plot_check=False, cache=None):
    """Report availability and hashes of the unified SourcePlan + PlanDrawingReview engine."""
    skill = Path(skill).resolve()
    writer_dll = skill / 'tools/SourcePlan.dll'
    level_arx = skill / 'tools/SourcePlanLevel.arx'
    review_dll = skill / 'tools/PlanDrawingReview.dll'
    cache = {} if cache is None else cache
    missing_ac_deps = package_failures(sys.executable, PRINT_PACKAGES, cache) if module_only else []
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
        if module_only:
            packages = PRINT_PACKAGES if plot_check and mode == 'local-repair' else MODE_PACKAGES[mode]
            missing.extend(package_failures(sys.executable, packages, cache))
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
    p.add_argument('--review-basis', type=Path, help='Include the independent review host for an explicit historical basis')
    p.add_argument('--mode', choices=sorted(UNIFIED_MODES), default='generate')
    p.add_argument('--module-only', action='store_true')
    p.add_argument('--plot-check', action='store_true', help='Include the optional local-repair PDF checks')
    p.add_argument('--direct', action='store_true', help='Check the current release for an explicit -PlanSpec instead of applying the historical source route')
    p.add_argument('--list-modes', action='store_true', help='List unified engine modes and project routes; does not start CAD')
    p.add_argument('--strict-rule-consistency', action='store_true', help='Fail preflight if machine-readable rule files disagree on key numeric parameters (A6)')
    args = p.parse_args(argv)
    skill = Path(__file__).resolve().parents[1]
    try:
        contract = typography_contract(skill)
        rule_consistency = check_rule_value_consistency(skill, strict=args.strict_rule_consistency)
        cache = {}
        route_info = inspect_project_routes(skill, args.source, args.workspace_root, module_only=args.module_only,
                                           cache=cache, review_basis=args.review_basis)
        engine_info = inspect_source_plan_engine(skill, module_only=args.module_only, plot_check=args.plot_check, cache=cache)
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
        runtimes = {}
        if not args.module_only:
            for mode in (UNIFIED_MODES if args.list_modes else (args.mode,)):
                historical = mode == 'generate' and routed
                workspace = Path(source_route['selectedRuntime']) if historical else args.workspace_root or skill
                check = inspect_runtime(workspace if historical else skill, workspace, mode, historical=historical,
                                        plot_check=args.plot_check, cache=cache)
                runtimes[mode] = check
                missing_by_mode[mode] = list(dict.fromkeys([*missing_by_mode[mode], *check['missing']]))
        if not args.module_only and 'indoor-ac' in runtimes:
            engine_info['indoorACReady'] = not missing_by_mode['indoor-ac']
            engine_info['indoorACMissingDeps'] = [item for item in runtimes['indoor-ac']['missing']
                                                if any(item.startswith(p + ' (') for p in PRINT_PACKAGES)]
        if args.list_modes:
            engine_info['available'] = not any(missing_by_mode.values())
            modes = {}
            for mode, meta in UNIFIED_MODES.items():
                modes[mode] = {
                    'admitted': not missing_by_mode[mode],
                    'missing': missing_by_mode[mode],
                    'workspaceRoot': runtimes.get(mode, {}).get('workspaceRoot'),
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
                    '新原图切勿克隆独立发行包或改写 C++/C#：请先运行 tools/Invoke-PlanIntake.ps1（或 MCP cad_plan_intake）'
                    '一次性体检，集中确认后可用 native/plan_spec_assembler.py（或 MCP cad_plan_assemble_spec）从精简决定表装配 '
                    'plan.json / review-basis.json / p0-evidence.json，再调用 '
                    'tools/Invoke-PlanDraw.ps1 -Source <原图> -PlanSpec <plan.json> -ReviewBasis <basis.json> -Output <新DWG>'
                    '（或 MCP cad_plan_draw_and_publish，ac_model 可选，stage=candidate 时使用其返回的 effectiveReviewBasis，并带 request_id 防重发冲突）；'
                    '纸面微调阶段仅走 tools/Invoke-PlanLocalRepair.ps1 -PlotCheck（或 MCP cad_plan_local_repair）快速局部修正并实打（跳过逐墙重核）；'
                    '确认无遮挡后仅走 1 次 tools/Invoke-PlanReview.ps1 -Final -PublishDirectory（或 MCP cad_plan_review_final）直接终核签发同一返修候选；'
                    '已有成图空调专项走 tools/Invoke-PlanIndoorAC.ps1（或 MCP cad_plan_indoor_ac）。'
                )
            else:
                guidance = '整图生成暂不可用：' + '，'.join(missing_by_mode['generate'])
            result = {
                'engine': 'SourcePlan',
                'sourcePlanSHA256': engine_info['writerSHA256'],
                'sourcePlanLevelSHA256': engine_info['levelSHA256'],
                'drawingReviewSHA256': engine_info['reviewSHA256'],
                'typographyContract': contract,
                'ruleValueConsistency': rule_consistency,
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
            'ruleValueConsistency': rule_consistency,
            'sourcePlanEngine': engine_info,
        }
        if route_info['sourceRoute'] is not None and route_info['sourceRoute']['matched']:
            result['routedProjectMatch'] = route_info['sourceRoute']
        if args.mode in runtimes:
            result['runtime'] = runtimes[args.mode]
        result['ready'] = bool(result['compatible'] and result.get('runtime', {}).get('ready', True))
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {'ready': False, 'error': str(error)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ready'] else 2


if __name__ == '__main__':
    from plan_skill_scope import activate_plan_process
    activate_plan_process()
    raise SystemExit(main())
