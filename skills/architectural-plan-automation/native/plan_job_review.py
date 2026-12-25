"""Run source-bound drawing verification on a candidate before publication."""
import argparse
from plan_review_records import (
    rule_attention,
    _matches_expected_walls,
    reusable_wall_readback,
    historical_generation,
    historical_replay_scope,
    inherited_ledgers,
)
from plotted_caption_heights import required_opening_caption_height
import csv
import json
import os
import shutil
import time
from pathlib import Path
from plan_drawing_scope import assess
from plan_runtime_identity import digest, read, write_new


def finish_documents(directory, current, source_drawing, expected_layouts, basis=None):
    import pymupdf
    plots = directory / "plots"
    receipt = read(plots / "result.json")
    if receipt["sourceSHA256"] != digest(current) or receipt["layouts"] != expected_layouts:
        raise ValueError("实打与最终图或应有图幅不符")
    path = directory / (source_drawing.stem + "_同版实打.pdf")
    if basis is not None:
        from plotted_caption_heights import check
        write_new(directory / "plotted-caption-heights.json", check(plots, basis, expected_layouts))
    with pymupdf.open() as merged:
        for i in range(len(expected_layouts)):
            page = plots / f"sheet-{i+1}.pdf"
            if digest(page) != receipt["products"][page.name]:
                raise ValueError("单幅 PDF 指纹不符")
            with pymupdf.open(page) as doc:
                if len(doc) != 1 or not doc[0].get_drawings():
                    raise ValueError("空白或多页布局实打")
                merged.insert_pdf(doc)
        groups = [n for n in range(1, merged.xref_length()) if merged.xref_get_key(n, "Type")[1] == "/OCG"]
        if groups:
            refs = " ".join(f"{n} 0 R" for n in groups)
            merged.xref_set_key(merged.pdf_catalog(), "OCProperties", f"<< /OCGs [{refs}] /D << /BaseState /ON /Order [{refs}] >> >>")
        # This new, unencrypted PDF has no inherited trailer ID. Preserve that when merging identical sheets.
        merged.save(path, garbage=2, deflate=True, no_new_id=True)
    from plan_release_admission import verify_merged_print
    verify_merged_print(path, plots, expected_layouts)
    return path


def review(source, drawing, basis_path, directory, workspace, correct=False, layouts=(), final=False,
           basis_directory=None, *, ac_plot_check=False, pending_authorization=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    state = {"drawing": drawing, "phase": "读取冻结依据"}
    try:
        ok = _review(source, drawing, basis_path, directory, workspace, correct, layouts,
                     final, basis_directory, ac_plot_check, state, pending_authorization)
        if final and not ok and not layouts:
            try:
                from plan_caption_review import process
                process(directory, source, workspace, correct)
            except Exception as error:
                # An optional trial must not replace the already frozen, rejected review.
                print('门号联合试排待核，原复核结论保持：',error,flush=True)
        return ok
    except Exception as error:
        from plan_release_admission import classify_review
        issue = dict(check='review-error', phase=state['phase'], detail=str(error) or type(error).__name__)
        failure = dict(verified=False, issues=[issue], counts={'review-error': 1},
                       deliveryFiles=[], layouts=[], drawing=str(state["drawing"]), inputDrawing=str(drawing))
        if ac_plot_check:
            failure['auditScope'] = 'read-only-ac-plot'
        for name, path in [('drawingSHA256', state['drawing']), ('sourceSHA256', source),
                           ('basisSHA256', directory / 'source-basis.json' if (directory/'source-basis.json').is_file() else basis_path)]:
            if Path(path).is_file():
                failure[name] = digest(path)
        admission = classify_review(failure)
        failure.update(
            releaseState=admission['releaseState'],
            allRulesPassed=admission['allRulesPassed'],
            releaseAdmission=admission,
        )
        write_new(directory / 'review.json', failure)
        (directory / '终核未通过.txt').write_text('复核未通过\n' + issue['detail'] + '\n', 'utf-8-sig')
        raise


def _review(source, drawing, basis_path, directory, workspace, correct, layouts,
            final, basis_directory, ac_plot_check, state, pending_authorization):
    from drawing_review_host import ReviewSession, run_review_step
    from functools import partial
    from plan_review_equivalence import (
        TimingTracker,
        build_evidence_digests,
        compute_review_equivalence_key,
        survey_input_digests,
        write_host_exit_events,
    )
    timer = TimingTracker()
    with timer.phase("preflight_and_basis"):
        basis = read(basis_path)
        if digest(source) != basis["sourceSHA256"]:
            raise ValueError("深化依据与原图不符")
        from source_requirements import verify_bundle
        verify_bundle(None, basis, basis_directory or Path(basis_path).parent, Path(__file__).resolve().parents[1])
        assembly_link=Path(str(drawing)+'.assembly.json')
        if (final and basis.get('sourceExpectationsSHA256') and not assembly_link.exists()
                and not Path(str(drawing)+'.origin.json').exists()):
            raise ValueError('新装配候选缺少原生生成凭据，不能终核')
        if assembly_link.exists():
            link=read(assembly_link)
            if (link['sourceSHA256']!=digest(source) or link['drawingSHA256']!=digest(drawing)
                    or link['sourceExpectationsSHA256']!=basis.get('sourceExpectationsSHA256')
                    or link['basisSHA256']!=digest(basis_path)):
                raise ValueError('生成图与原图、应有清单或依据不一致')
        binding = directory / "source-basis.json"
        shutil.copyfile(basis_path, binding)
        if digest(binding) != digest(basis_path):
            raise ValueError("项目依据复制失败")
        basis = read(binding)
        from p0_lineage import requested, business_rows
        guarded = requested(basis)
        if final and Path(str(drawing)+'.origin.json').exists() and not guarded:
            raise ValueError('带原图核账凭据的候选图必须使用原装配依据')
        if ac_plot_check:
            if correct or final:
                raise ValueError('空调只读实打不能与修图或整图终核合用')
            if not (basis.get('indoorAC') or {}).get('systems'):
                raise ValueError('空调只读实打需要已登记的机组和依据')
            if not basis.get('layouts') or (layouts and list(layouts) != basis['layouts']):
                raise ValueError('空调只读实打必须覆盖依据中的全部布局')
        current = Path(drawing).resolve(strict=True)
        p0 = None
        evidence = None
        frozen_route = False
        survey = None
        used_survey_inputs = None
        if final:
            from p0_review import from_basis, locate_survey
            lock_path = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
            frozen_route = historical_generation(source, lock_path, os.environ.get('PLAN_DRAW_RELEASE_SHA'),
                                                 drawing, binding)
            if not frozen_route:
                original_basis = Path(basis_directory or Path(basis_path).parent) / Path(basis_path).name
                evidence, evidence_path = from_basis(basis, original_basis)
                survey = locate_survey(source, original_basis, basis, directory, workspace)
                used_survey_inputs = survey_input_digests(survey)
        elif layouts and basis.get('p0Evidence') and basis.get('constructionDepth'):
            from p0_review import from_basis
            original_basis = Path(basis_directory or Path(basis_path).parent) / Path(basis_path).name
            evidence, _ = from_basis(basis, original_basis)
    initial = current
    started = time.time()
    repaired_notes = []
    from contextlib import ExitStack
    from plan_drawing_scope import compare_repaired_openings
    state['phase'] = '独立重开与模型核对'
    with ExitStack() as sessions:
        from indoor_ac import reopened_model
        models = {}  # Read-only inputs, scoped to this audit and keyed by DWG + model SHA.
        def read_model(folder, drawing):
            return reopened_model(folder/'model.jsonl', drawing, cache=models)

        def open_reader():
            # A frozen final may also need a separate SourcePlan stair read before plotting.
            stairs = (basis.get('constructionDepth') or {}).get('returnStairDesign')
            if ac_plot_check or (final and (not frozen_route or stairs)):
                return partial(run_review_step, workspace, allow_font=correct)
            return sessions.enter_context(ReviewSession(workspace, allow_font=correct)).execute
        def assess_repair(current, capture, repairs=()):
            capture_step(current, capture)
            proof = compare_repaired_openings(directory / "read-0", capture, repairs)
            write_new(capture / "protected-openings.json", proof)
            return assess(capture, basis, source, drawing=current, cache=models)

        capture_step = open_reader()
        capture = directory / "read-0"
        paired = (final and not frozen_route and not correct and (basis.get('dailyDetails') or (guarded and survey and evidence))
                  and basis.get('layouts') and (not layouts or list(layouts)==basis['layouts']))
        pair_complete = False
        original_model = original_error = None
        def capture_original(reader):
            from p0_original_cache import capture_validated_original
            return capture_validated_original(source, Path(__file__).resolve().parents[1], workspace,
                                              directory/'p0-original', survey, reader)

        independent = partial(run_review_step, workspace, native_object_support=True)
        with timer.phase("reopen_and_model_assess"):
            if paired:
                if (basis.get('dailyDetails') or {}).get('flights'):
                    capture_step = partial(capture_step, flight_lists=True)
                if digest(source) != digest(current):
                    from p0_original_cache import OriginalReadbackError
                    def read_pair(raw, dest):
                        nonlocal pair_complete
                        if pair_complete or dest.name != 'p0-original-attempt-1':
                            return independent(raw, dest)
                        capture_step(current, capture, paired_layouts=basis['layouts'], original=(raw, dest))
                        pair_complete = True
                    try:
                        original_model = capture_original(read_pair)
                    except OriginalReadbackError as exc:
                        original_error = exc
                if not pair_complete:  # Valid P0 cache or a separate original read.
                    capture_step(current,capture,paired_layouts=basis['layouts'])
            else:
                capture_step(current, capture)
            if ac_plot_check:
                result = dict(issues=[], counts={}, scope={}, repairs=[])
            else:
                result = assess(capture, basis, source, drawing=current, cache=models)
            write_new(directory / "checks-0.json", result)
        typography = {"opening-property-height", "opening-paper-height", "dimension-text-style-width"}
        if correct and typography.intersection(result["counts"]):
            # The writer and reader get separate CAD processes and documents.
            sessions.close()
            from source_plan_host import run_generation_step
            rows = read_model(capture, current)
            config = {"typographyOnly": True, "dimensionHandles": [
                r["handle"] for r in rows if r["type"] == "TDbDimension2"
                and r.get("dimensionReadError") is None], "captions": [
                {"handle": r["handle"], "number": r["openingLabel"]} for r in rows
                if r["type"] in ("TDbOpening", "TDbCornerWin") and r.get("openingLabel")]}
            repair_spec = directory / "typography-repair.json"
            write_new(repair_spec, config)
            repair_dir = directory / "typography-repair"
            run_generation_step(workspace, "repair", current, repair_dir, extra=[(repair_spec, "project-repair.json")])
            current = state["drawing"] = repair_dir / "candidate.dwg"
            capture_step = open_reader()
            capture = directory / "after-typography"
            result = assess_repair(current, capture)
            write_new(directory / "checks-after-typography.json", result)
            repaired_notes.append("尺寸样式宽度和门窗特性、有效字高已独立重开")
        if correct and result["counts"].get("opening-width"):
            font = directory / "opening-font"
            capture_step(current, font, font=True)
            current = state["drawing"] = font / "repaired.dwg"
            repaired_notes.append(f"门窗字宽规范化 {result['counts']['opening-width']} 项")
            capture = directory / "after-font"
            result = assess_repair(current, capture)
            write_new(directory / "checks-after-font.json", result)
        if correct and result["repairs"]:
            plan = directory / "repairs.tsv"
            plan.write_text("\n".join("\t".join(map(str, r)) for r in result["repairs"]) + "\n", "utf-8-sig")
            repair = directory / "repair"
            capture_step(current, repair, repairs=plan)
            repaired_notes.append(f"局部几何/图层纠偏 {len(result['repairs'])} 项")
            current = state["drawing"] = repair / "repaired.dwg"
            capture_before_local = capture
            capture = directory / "read-1"
            from plan_drawing_scope import local_result
            from rule_observations import read_rows
            operations = result["repairs"]
            before_rows = read_rows(capture_before_local, result["drawingSHA256"])
            result = assess_repair(current, capture, operations)
            after_rows = read_rows(capture, result["drawingSHA256"])
            result["localRechecks"] = []
            for op in operations:
                matched = local_result(op, before_rows, after_rows)
                result["localRechecks"].append(dict(operation=op, matched=matched))
                if not matched:
                    result["issues"].append(dict(check="local-recheck", object=op[1], view=None,
                        detail=f"局部返修独立重开未核实 {op[0]}"))
                    result["counts"]["local-recheck"] = result["counts"].get("local-recheck", 0) + 1
            write_new(directory / "checks-1.json", result)
        model_rows = read_model(capture, current)
        paper_data = read(capture / "paper.json") if (capture / "paper.json").is_file() else None
        ac = None
        ac_evidence = {}
        if final or 'indoorAC' in basis:
            with timer.phase("indoor_ac"):
                from indoor_ac import check as check_indoor_ac, check_notes_contradiction, project_from_basis, source_room_survey
                model = read_model(capture, current)
                project = project_from_basis(basis)
                room_source = source_room_survey(basis, basis_directory or Path(basis_path).parent, source, survey) if project else None
                if guarded:
                    model = business_rows(model,basis['sourceGuard'])
                    if room_source is not None:
                        room_source = business_rows(room_source,basis['sourceGuard'])
                ac = check_indoor_ac(model, project, source_rows=room_source)
                if guarded:
                    from p0_equipment import coverage
                    ac['coverage']=coverage((basis.get('sourceGuard') or {}).get('rooms',[]),ac)
                    for item in ac['coverage']:
                        if item['status'] in ('冲突','缺失'):
                            ac['issues'].append('原图房间 '+item['handle']+' '+item['name']+' '+item['status'])
                            ac['verified']=False
                ac['drawingSHA256'] = digest(current)
                ac_check_path = directory/'indoor-ac-check.json'
                write_new(ac_check_path, ac)
                ac_evidence['check'] = dict(name=ac_check_path.name, path=str(ac_check_path), sha256=digest(ac_check_path))
                if ac['rooms'] or ac['issues']:
                    result['scope']['indoorAC'] = sum(len(room['rooms']) for room in ac['rooms'])
                if ac['issues']:
                    for msg in ac['issues']:
                        chk = 'indoor-ac'
                        if 'ac-service-zone-mismatch' in msg:
                            chk = 'ac-service-zone-mismatch'
                        elif 'ac-multifunction-sizing-mismatch' in msg:
                            chk = 'ac-multifunction-sizing-mismatch'
                        result['issues'].append(dict(check=chk, object='indoorAC', view=None, detail=msg))
                        result['counts'][chk] = result['counts'].get(chk, 0) + 1
                note_contradictions = check_notes_contradiction(basis.get('notes', []), ac)
                if note_contradictions:
                    result['issues'].extend(note_contradictions)
                    result['counts']['checklist-notes-contradiction'] = len(note_contradictions)
        if final and not frozen_route:
            with timer.phase("p0_independent"):
                from p0_original_cache import OriginalReadbackError
                from p0_review import report
                def capture_source_walls():
                    if original_error is not None:
                        raise original_error
                    return original_model or capture_original(independent)

                try:
                    p0 = report(source, current, survey, capture / 'model.jsonl', evidence, evidence_path,
                                source_capture=capture_source_walls,
                                expected_evidence_sha=(basis.get('p0Evidence') or {}).get('sha256'))
                except OriginalReadbackError as error:
                    p0 = dict(contract='plan.independent-quality.v1', verified=False,
                              originalObjectSetVerified=False, originalNativeWidthsComplete=False,
                              sourceSHA256=digest(source), drawingSHA256=digest(current), surveySHA256=digest(survey),
                              sourceWallReadbackSHA256=None,
                              issues=[dict(check='p0-original-host-readback', object='原图', detail=str(error))])
                if guarded:
                    from p0_lineage import audit_candidate
                    try:
                        ledger=audit_candidate(initial,source,binding,original_basis.parent,directory,model_rows)
                    except (OSError,ValueError,KeyError,TypeError,IndexError) as ex:
                        ledger=dict(verified=False,issues=[dict(check='p0-source-proof',object='原图',detail=str(ex))])
                    ledger.update(rootSourceSHA256=digest(source),drawingSHA256=digest(current))
                    write_new(directory/'source-accounting.json',ledger)
                    p0['issues'].extend(ledger['issues'])
                    p0['verified']=p0['verified'] and ledger['verified']
                    p0['sourceAccountingSHA256']=digest(directory/'source-accounting.json')
                if basis.get('componentReview')=='source-doors-and-porch-v1':
                    from plan_component_review import component_review
                    from p0_review import source_rows
                    measured = component_review(source_rows(survey,digest(source)),model_rows,basis,evidence)
                    measured.update(sourceSHA256=digest(source),drawingSHA256=digest(current))
                    write_new(directory/'component-readback.json',measured)
                    p0['issues'].extend(measured['issues'])
                    p0['verified'] = p0['verified'] and not measured['issues']
                write_new(directory / 'p0-independent.json', p0)
                seen_keys = {(it.get('check'), it.get('object'), it.get('view')) for it in result['issues']}
                for issue in p0['issues']:
                    k_tup = (issue.get('check'), issue.get('object'), issue.get('view'))
                    if k_tup in seen_keys:
                        continue
                    seen_keys.add(k_tup)
                    result['issues'].append(issue)
                    key = issue['check']
                    result['counts'][key] = result['counts'].get(key, 0) + 1
        depth_evidence = {}
        depth_check = None
        depth_basis = None if ac_plot_check else basis.get('constructionDepth')
        paper_required = final and not frozen_route
        paper_status = '未执行'
        if depth_basis and p0 and p0.get('bathroomTopology') is not None:
            from p1_room_writer import normalize_depth
            topology = p0['bathroomTopology']
            try:
                depth_basis = normalize_depth(depth_basis, topology, evidence.get('bathroomExhaust', []))
            except ValueError as error:
                result['issues'].append(dict(check='bathroom-design-basis', object='卫生间', detail=str(error)))
                result['counts']['bathroom-design-basis'] = 1
        if depth_basis:
            from plan_construction_depth import check_model as check_depth_model
            p0_src_model_for_depth = directory / 'p0-original' / 'model.jsonl'
            src_rows_for_depth = None
            if final and not frozen_route and p0_src_model_for_depth.is_file():
                src_rows_for_depth = read_model(p0_src_model_for_depth.parent, source)
            from plan_physical_checks import with_obstacles
            depth_basis = with_obstacles(depth_basis, basis.get("indoorAC"))
            depth_basis_run = dict(depth_basis, _sourceSHA256=basis.get('sourceSHA256'), _basisDirectory=str(Path(basis_directory) if basis_directory else Path(basis_path).parent))
            depth_rows = model_rows
            if final and depth_basis_run.get('returnStairDesign'):
                from return_stairs import read_native, read_for_review
                try:
                    with timer.phase('stair_business_reopen'):
                        if correct or frozen_route:
                            native_stairs = read_native(workspace, current, directory)
                        else:
                            native_stairs = read_for_review(workspace, current, directory, capture, model_rows)
                        depth_basis_run['_stairReopen'] = native_stairs
                except Exception as exc:
                    depth_basis_run['_stairReadError']='原生楼梯重开未完成 '+str(exc)
            if survey and depth_basis_run.get('waterHeaters'):
                from plan_physical_checks import bind_source_geometry
                depth_rows = list(bind_source_geometry(model_rows, read(survey).get('objects', [])))
            depth_check = check_depth_model(depth_rows, paper_data, depth_basis_run, strict=bool(final), source_rows=src_rows_for_depth, heater_evidence=evidence)
            if final and not frozen_route:
                from p0_skp_guard import check_project_skp_sources
                applicability = check_project_skp_sources(source, evidence, depth_basis, original_basis.parent)
                if applicability:
                    depth_check['issues'].extend(applicability)
                    depth_check['verified'] = False
                    for item in applicability:
                        key = item['check']
                        depth_check['counts'][key] = depth_check['counts'].get(key, 0) + 1
            if final and not frozen_route:
                from daily_details import inspect as inspect_details
                detail_issues=[]
                detail_source = read(survey).get('objects',[]) if survey else []
                details=inspect_details(model_rows,basis,detail_source,detail_issues,
                    read(capture/'viewports.json') if (capture/'viewports.json').is_file() else None)
                if details['flights']:
                    from daily_details import read_flights
                    try:
                        read_flights(workspace,current,directory,basis,details,detail_issues,capture if paired else None)
                    except Exception as err:
                        detail_issues.append(dict(check='native-flight-business-read',object='楼梯',detail=str(err)))
                depth_check['dailyDetails']=details
                for hit in detail_issues:
                    depth_check['verified']=False
                    depth_check['issues'].append(hit)
                    key=hit['check']
                    depth_check['counts'][key]=depth_check['counts'].get(key,0)+1
            depth_check['drawingSHA256'] = digest(current)
            depth_check_path = directory / 'construction-depth-check.json'
            write_new(depth_check_path, depth_check)
            depth_evidence['check'] = dict(name=depth_check_path.name, path=str(depth_check_path), sha256=digest(depth_check_path))
            if depth_check['issues']:
                result['issues'].extend(
                    dict(check=item['check'], object=item['object'], view=None, detail=item['detail'])
                    for item in depth_check['issues']
                )
                for k, cnt in depth_check['counts'].items():
                    result['counts'][k] = result['counts'].get(k, 0) + cnt
        elif final:
            if not frozen_route:
                result['issues'].append(dict(
                    check='construction-depth-missing',
                    object='constructionDepth',
                    view=None,
                    detail='终版复核缺少 review-basis.json 的 constructionDepth 施工图深度核验清单（仅已核验的本次历史分流复现可豁免）',
                ))
                result['counts']['construction-depth-missing'] = 1
            from plan_construction_depth import check_rainwater_sequence, extract_rainwater_pipes
            pipe_issues = check_rainwater_sequence(extract_rainwater_pipes(model_rows))
            if pipe_issues:
                result['issues'].extend(
                    dict(check=item['check'], object=item['object'], view=None, detail=item['detail'])
                    for item in pipe_issues
                )
                result['counts']['rainwater-pipe-gap'] = len(pipe_issues)
        p0_src_model = directory / 'p0-original' / 'model.jsonl'
        outer_res = None
        has_outer_scope = bool(
            basis.get('dimensions') or basis.get('axes') or basis.get('perimeterCoverage')
        ) or any(r.get('type') in ('TDbDimension2', 'TDbWall') for r in model_rows)
        if final and not frozen_route and not ac_plot_check and survey and not has_outer_scope:
            has_outer_scope = any(r.get('type') == 'TDbWall' for r in read(survey).get('objects', []))
        if (final and not frozen_route and not ac_plot_check and p0 and p0.get('originalObjectSetVerified')
                and p0_src_model.is_file() and has_outer_scope):
            with timer.phase("outer_dims_independent"):
                from plan_outer_dims_deriver import verify_drawing_outer_dims_independently
                src_rows_outer = read_model(p0_src_model.parent, source)
                from plan_physical_checks import bind_source_geometry
                if survey:
                    src_rows_outer = list(bind_source_geometry(src_rows_outer, read(survey).get('objects', [])))
                # Also enforce the source inventory when the project has no AC or heater check.
                model_rows = list(bind_source_geometry(model_rows, src_rows_outer))
                outer_res = verify_drawing_outer_dims_independently(
                    src_rows_outer,
                    model_rows,
                    plot_scale=float(basis.get('plotScale') or 100.0),
                    axis_role_overrides=basis.get('axisRoles'),
                    strict_a14=bool(basis.get('strictA14', True)),
                    declared_dimensions=basis.get('dimensions') or [],
                    outdoor_steps=(depth_basis or {}).get('outdoorSteps') or [],
                )
                from source_requirements import check_native_types
                extra_checks = check_native_types(model_rows, basis)
                if basis.get('sourceExpectationsSHA256'):
                    ledger=read(Path(basis_directory or Path(basis_path).parent)/'source-expectations.json')
                    if ledger.get('grid'):
                        from grid_audit import audit_grid
                        grid_result=audit_grid(ledger['grid'],model_rows)
                        grid_result['drawingSHA256']=digest(current)
                        write_new(directory/'grid-readback.json',grid_result)
                        extra_checks.extend(grid_result['issues'])
                outer_res["issues"].extend(extra_checks)
                if extra_checks:
                    outer_res["verified"] = False
                outer_res["drawingSHA256"] = digest(current)
                if basis.get('elevationTextMoves'):
                    from plan_placement import check_elevation_moves
                    errors = list(check_elevation_moves(basis['elevationTextMoves'],src_rows_outer,model_rows))
                    outer_res['elevationTextChecks'] = dict(count=len(basis['elevationTextMoves']),issues=errors)
                    if errors:
                        outer_res['issues'].extend(errors)
                        outer_res['verified'] = False
                write_new(directory / 'outer-dims-independent.json', outer_res)
                for iss in outer_res.get('issues') or ():
                    result['issues'].append(
                        dict(check=iss['check'], object=iss.get('object'), view=None, detail=iss.get('detail', ''))
                    )
                    key = iss['check']
                    result['counts'][key] = result['counts'].get(key, 0) + 1
        ok = not result["issues"] and bool(sum(result["scope"].values()))
        deliver = []
        registered_systems = (basis.get('indoorAC') or {}).get('systems', [])
        if (final or ac_plot_check) and registered_systems:
            matched_handles = {h for m in (ac or {}).get('rooms', []) for h in m.get('rooms', [])}
            diags = (ac or {}).get('roomDiagnostics') or []
            if diags:
                accounted_handles = {
                    r.get('handle')
                    for d in diags
                    if isinstance(d, dict) and d.get('status') in ('verified', 'pending_non_through_wall', 'room_error', 'blocked_by_other_room')
                    for r in (d.get('rooms') or ())
                    if r.get('handle')
                } | matched_handles
                missing_diags = [d for d in diags if isinstance(d, dict) and d.get('status') == 'missing']
            else:
                accounted_handles = matched_handles
                missing_diags = []
            missing_desc = []
            for sys_entry in registered_systems:
                for r in sys_entry.get('rooms', []):
                    rh = r.get('handle')
                    if rh and rh not in accounted_handles:
                        fl = r.get('floor')
                        fl_str = (
                            f"{fl}层 " if fl is not None and not str(fl).endswith('层')
                            else (f"{fl} " if fl else "")
                        )
                        missing_desc.append(f"{fl_str}{r.get('name', '未命名房间')}({rh})")
            for md in missing_diags:
                for r in md.get('rooms') or ():
                    desc = f"{md.get('floor')}层 {r.get('name', '未命名房间')}({r.get('handle') or '无句柄'})"
                    if desc not in missing_desc:
                        missing_desc.append(desc)
            if missing_desc:
                result['issues'].append(dict(check='indoor-ac-coverage', object='indoorAC', detail='冻结的应核机组与重开配对机组数量不符：' + '，'.join(missing_desc)))
                result['counts']['indoor-ac-coverage'] = 1
                ok = False
        if final or ac_plot_check:
            if not basis.get("layouts"):
                raise ValueError("缺少由原图冻结的图幅和布局清单")
            if layouts and list(layouts) != basis["layouts"]:
                raise ValueError("完整终核必须覆盖依据中的全部布局")
            layouts = basis["layouts"]
            actual = read(capture / "layouts.json")
            if len(layouts) != len(set(layouts)) or set(actual) != set(layouts):
                raise ValueError("最终有效布局与源图幅不一致 " + str(actual))
        want_ac_print = bool((final or ac_plot_check) and ac and ac['rooms'])
        want_depth_print = bool(depth_basis and depth_basis.get('paperCollisionCheck', True))
        if layouts and (ok or want_ac_print or want_depth_print):
            with timer.phase("plots_and_print"):
                if paired:
                    plot_receipt=read(directory/'plots/result.json')
                    if (plot_receipt['sourceSHA256']!=digest(current) or plot_receipt['layouts']!=list(layouts)
                            or digest(capture/'isolation-final.json')!=digest(directory/'plots/isolation-final.json')):
                        raise ValueError('终核副本、实打及退出回执不一致')
                else:
                    capture_step(current, directory / "plots", layouts=layouts)
                if final and not frozen_route and not ac_plot_check and has_outer_scope:
                    from plan_physical_paper import reconcile_witnesses, plot_witnesses
                    key = 'outer-visible-start'
                    try:
                        chains = reconcile_witnesses(outer_res, model_rows, basis.get('dimensions') or [])
                        measured = plot_witnesses(directory / 'plots', layouts, chains)
                        if len(measured) != len(chains):
                            raise ValueError('实打测量链数与独立重开清单不符')
                        write_new(directory / 'witness-starts.json', measured)
                        failures = [
                            dict(check=key, object=rec['chain'], view=rec['layout'],
                                 detail='外围界线起笔未实测到纸面 18 mm，详见 witness-starts.json')
                            for rec in measured if rec['missing'] or any(abs(x - 18) > .15 for x in rec['starts'])
                        ]
                    except (ValueError, KeyError, OSError, TypeError, IndexError, RuntimeError) as exc:
                        failures = [dict(check=key, object='dimensions', view=None, detail=str(exc))]
                    if failures:
                        result['issues'].extend(failures)
                        result['counts'][key] = result['counts'].get(key, 0) + len(failures)
                        ok = False
                if not want_depth_print:
                    # AC-only and historical checks do not run the depth paper audit.
                    from dimension_readback import print_gaps
                    gaps = print_gaps(read_model(directory/'plots', current),
                                      read_model(capture, current))
                    if gaps:
                        result['issues'].extend(gaps)
                        result['counts']['dimension-readback'] = result['counts'].get('dimension-readback', 0) + len(gaps)
                        ok = False
                if want_ac_print:
                    from indoor_ac import check_print
                    from plan_print_review import validate_ac_print
                    try:
                        paper = check_print(directory/'plots',current,ac,cache=models)
                        ac_print_path = directory/'indoor-ac-print.json'
                        write_new(ac_print_path, paper)
                        ac_evidence['print'] = dict(name=ac_print_path.name, path=str(ac_print_path), sha256=digest(ac_print_path))
                        validate_ac_print(read(ac_print_path), ac['rooms'], layouts, directory/'plots', current)
                    except (ValueError, KeyError, OSError, TypeError) as exc:
                        result['issues'].append(dict(check='indoor-ac-print', object='indoorAC', view=None, detail=str(exc)))
                        result['counts']['indoor-ac-print'] = 1
                        ok = False
                if want_depth_print:
                    from plan_construction_depth import check_print_collisions
                    from plan_print_review import read_depth_print
                    paper_status = '未通过'
                    try:
                        plot_rows = read_model(directory/'plots', current)
                        depth_print = check_print_collisions(
                            directory / 'plots', current, plot_rows, depth_basis, heater_evidence=evidence,
                            earlier=read_model(capture, current),
                            local_layouts=None if final or ac_plot_check else read(capture / 'layouts.json'),
                        )
                        depth_print_path = directory / 'construction-depth-print.json'
                        write_new(depth_print_path, depth_print)
                        depth_evidence['print'] = dict(name=depth_print_path.name, path=str(depth_print_path), sha256=digest(depth_print_path))
                        proof = read_depth_print(depth_evidence['print'], current, layouts)
                        if proof['verified']:
                            paper_status = '已通过'
                        else:
                            seen_p_checks = {(it.get('check'), it.get('view'), it.get('object')) for it in result['issues']}
                            for col in proof['collisions']:
                                chk = col.get('check') or 'construction-depth-print'
                                obj_name = ','.join(col.get('objects') or ())
                                if chk != 'construction-depth-print' and (chk, col.get('layout'), obj_name) in seen_p_checks:
                                    continue
                                result['issues'].append(dict(check=chk, object=obj_name, view=col['layout'], detail=col['detail']))
                                result['counts'][chk] = result['counts'].get(chk, 0) + 1
                    except (ValueError, KeyError, OSError, TypeError) as exc:
                        result['issues'].append(dict(check='construction-depth-print', object='纸面防撞', detail=str(exc)))
                        result['counts']['construction-depth-print'] = 1
                    ok = ok and (paper_status == '已通过')
        if paper_required and paper_status == '未执行':
            result['issues'].append(dict(check='construction-depth-print', object='纸面防撞', detail='纸面防撞未执行'))
            result['counts']['construction-depth-print'] = 1
            ok = False
        if ok and layouts and (final or ac_plot_check):
            state["phase"] = "逐幅字高与同版实打合并"
            printed = finish_documents(directory, current, initial, list(layouts), None if ac_plot_check else basis)
            deliver.append(dict(name=printed.name, path=str(printed), sha256=digest(printed)))
    if final and not frozen_route and not ac_plot_check:
        from rule_observations import assess as assess_rules
        state["phase"]="逐条规则证据核对"
        try:
            record=assess_rules(directory,current,basis,result,capture,initial=initial,
                                basis_directory=basis_directory or Path(basis_path).parent)
            if record.get('notices'):
                write_new(directory/'precision-notices.json',dict(drawingSHA256=digest(current),items=record['notices']))
            dest=directory/'rule-observations.json'
            write_new(dest,record)
            result['ruleObservationSummary']=dict(path=str(dest),sha256=digest(dest),
                                                  coverage=record['coverage'],statuses=record['statuses'])
            result['ruleAttention']=rule_attention(record)
            for key,check in record['records'].items():
                if check['status']!='failed' or key not in ('P01','TL04','N04','D22','Q03','Y05','Y09','B11','B04','Y07','Y10','A07','D09','O06','L07',
                      'NC13','NC16','D19','D23','O02','O09','Y01','R04','QA03','SE11',
                      'SE01','SE03','SE07','SE10','SE14','SE16','SE18','SE19','SE23',
                      'A26','A27','D31','D14','O04','N03','B01','SE12','Q08','G04','Q05','B03','C20','A05','A20','A21','T01','T02','T04','T06','C12','C13','C14'):
                    continue
                if key=='L07':
                    errors=check.get('terminalCheck',{}).get('errors') or []
                    if errors and all(isinstance(e,dict) and 'opening' in e.get('pair',[]) and
                            any(i['check']=='construction-depth-print' and i.get('view')==e.get('layout')
                                and i.get('detail')==e.get('detail') and i.get('object')==','.join(e['objects'])
                                for i in result['issues']) for e in errors):
                        ok=False
                        continue
                result['issues'].append(dict(check='rule-readback',object=key,view=None,
                    detail='逐项独立复核发现差异，详见 rule-observations.json '+key))
                result['counts']['rule-readback']=result['counts'].get('rule-readback',0)+1
                ok=False
        except (ValueError,TypeError,KeyError,IndexError,OSError) as exc:
            result['issues'].append(dict(check='rule-evidence',object='逐条规则',view=None,detail=str(exc)))
            result['counts']['rule-evidence']=1
            ok=False
    if final and not ok and basis.get("wallHeights"):
        from wall_height_pipeline import reconcile_wall_heights_from_model
        try:
            measured = reconcile_wall_heights_from_model(
                capture, current, basis["wallHeights"], directory / "walls", source_sha=basis["sourceSHA256"]
            )
            if not measured["verified"] or measured["outputSHA256"] != digest(current):
                raise ValueError("逐墙读回有偏差或图纸版本不符")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            result["issues"].append(dict(check="wall-readback",object="逐墙",view=None,detail=str(exc)))
            result["counts"]["wall-readback"]=1
    if ok and final:
        state["phase"] = "终版逐墙复核"
        if not basis.get("wallHeights"):
            raise ValueError("缺少源楼层及逐墙目标高度")
        reused_walls = reusable_wall_readback(current, basis, directory, initial)
        if reused_walls is not None:
            walls_dir = directory / "walls"
            walls_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(reused_walls, walls_dir / "storey-wall-height-readback.json")
            check = read(walls_dir / "storey-wall-height-readback.json")
        else:
            from wall_height_pipeline import reconcile_wall_heights_from_model
            check = reconcile_wall_heights_from_model(
                capture, current, basis["wallHeights"], directory / "walls", source_sha=basis["sourceSHA256"]
            )
        if not check["verified"] or check["outputSHA256"] != digest(current):
            raise ValueError("同版逐墙复核未闭合")
        checklist = directory / (initial.stem + "_同版核对单.txt")
        lines = [
            "【一、机检实测结论】",
            "最终 DWG SHA256　" + digest(current),
            *(["初版生成 DWG SHA256　" + digest(initial), "本次复核闭环修复　" + "；".join(repaired_notes)] if current != initial else []),
            "同版实打图幅　" + "、".join(layouts),
            "原生读回　" + "，".join(k + " " + str(v) for k, v in result["scope"].items()),
            "逐墙读回　" + str(len(check["walls"])) + " 段" + ("（复用同版已重开墙高凭据）" if reused_walls is not None else ""),
            "复核用时　" + str(round(time.time() - started, 1)) + " 秒",
        ]
        bathrooms = (p0 or {}).get('bathroomTopology', {})
        if bathrooms.get('verified'):
            by_floor = {}
            for room in bathrooms['rooms']:
                floor = str(room.get('floor') or '未标层')
                totals = by_floor.setdefault(floor, [0,0,0])
                totals[0] += 1
                totals[1] += len(room['observedNames'])
                totals[2] += len(room['observedPD1'])
            for floor, (count, names, holes) in by_floor.items():
                lines.append(f'卫生间独立重开　楼层 {floor}　{count} 间，实读房名 {names} 处，PD1 {holes} 组。')
        lines.append("P0 复核范围　原图外墙门窗、厨卫留洞、完成面标高来源、偏墙定位轴及关联测站。"
                     if p0 else "历史登记路线复现　P0 独立检查覆盖未验证。")
        state["phase"] = "交付核对单与遗留清单"
        inherited_notes, inherited_files = inherited_ledgers(initial, current, directory)
        lines.extend(inherited_notes)
        deliver.extend(inherited_files)
        paper_evidence = directory / "plotted-caption-heights.json"
        if paper_evidence.exists():
            items = read(paper_evidence)["captions"]
            cap_h = required_opening_caption_height(basis)
            lines.append(f"门窗编号 {len(items)} 樘：天正特性文字高度 {cap_h:g}，逐樘同版 PDF 量测纸面字高 {cap_h:g} mm（容差 ±0.085 mm）。")
        if basis.get("dimensions"):
            lines.append("已逐段重开核对尺寸文字样式 _TCH_DIM 的宽度因子 0.7。")
        if 'print' in ac_evidence and ac and ac.get("rooms"):
            room_total = sum(len(r["rooms"]) for r in ac["rooms"])
            block_total = len({r["block"] for r in ac["rooms"]})
            measured_pipes = sum(1 for r in ac["rooms"] if r.get("pipe") is not None)
            inferred_pipes = len(ac["rooms"]) - measured_pipes
            if inferred_pipes == 0:
                lines.append(
                    f"室内空调 {room_total} 间（{len(ac['rooms'])} 台系统，外机块 {block_total} 个）："
                    f"冷媒管实测 {measured_pipes}/{len(ac['rooms'])} 台（单墙零折点直穿与同版 PDF 笔画实测），"
                    "同时核对出风朝向、KD1/KD2、外机块内三件及防重叠。"
                )
            else:
                lines.append(
                    f"室内空调 {room_total} 间（{len(ac['rooms'])} 台系统，外机块 {block_total} 个）："
                    f"冷媒管实体实测 {measured_pipes} 台，纯符号配置推定（未绘冷媒管、跳过管线实打）{inferred_pipes} 台；"
                    "已独立重开核对室内机块、穿墙留洞块、KD1/KD2、外机块内三件及同版 PDF 框内 AC/防重叠。"
                )
        outdoor = (ac or {}).get('outdoorPlacement')
        if outdoor and outdoor['frames']:
            nearest = min(outdoor['pairs'], key=lambda pair: pair['clearanceMM'], default=None)
            lines.append(f"室外机实测 {len(outdoor['frames'])} 个机框，同层核对 {len(outdoor['pairs'])} 对，"
                         f"净距下限 {outdoor['minimumMM']:g} mm。")
            if nearest:
                lines.append(f"最小净距 {nearest['clearanceMM']:.3f} mm，楼层 {nearest['floor']}，"
                             f"机身 {' / '.join(nearest['blocks'])}。")
            for note in outdoor['warnings'] + outdoor.get('selection',{}).get('warnings',[]):
                lines.append('室外机待核　' + str(note))
        if depth_check and depth_check.get("verified"):
            pipes_str = "、".join(depth_check.get("rainwaterPipesFound") or ()) or "无"
            lines.append(
                f"施工图深度核验通过（模型）：模板底栏与图签独立分块、图名与图签同名、厨卫留洞 PD1~PD3、楼梯上下行与室外砖砌踏步及雨水立管（{pipes_str}）。"
            )
        lines.append('纸面防撞' + paper_status)
        if basis.get("notes"):
            lines.append("【二、项目配置附注（非机检实测声明）】")
            lines.extend(basis.get("notes", []))
        from plan_release_admission import classify_review, resolve_pending_authorization
        all_pending_items = (
            list((depth_check or {}).get("pendingItems") or ())
            + list((p0 or {}).get("pendingItems") or ())
            + list((ac or {}).get("pendingItems") or ())
        )
        basis_dir_for_auth = Path(basis_directory) if basis_directory else Path(basis_path).parent
        raw_pending_auth = pending_authorization or basis.get("pendingAuthorization") or ((basis.get("constructionDepth") or {}).get("pendingAuthorization"))
        resolved_pending_auth = resolve_pending_authorization(raw_pending_auth, base_dirs=(basis_dir_for_auth, directory))
        if all_pending_items:
            pending_csv = directory / "construction-depth-pending.csv"
            cur_sha = digest(current)
            with pending_csv.open("w", encoding="utf-8-sig", newline="") as f_csv:
                writer = csv.writer(f_csv)
                writer.writerow(["DWG SHA-256", "对象", "类别", "原因"])
                for p_item in all_pending_items:
                    obj_str = " ".join(
                        part for part in (
                            f"第{p_item['floor']}层" if p_item.get("floor") is not None else "",
                            str(p_item.get("room") or p_item.get("object") or p_item.get("handle") or ""),
                        ) if part
                    ) or str(p_item.get("code") or "待核项")
                    code_str = str(p_item.get("code") or "待核")
                    reason_str = str(p_item.get("reason") or "待专业核定")
                    writer.writerow([cur_sha, obj_str, code_str, reason_str])
                    lines.append(f"施工图深度待核　{obj_str} / {code_str} / {reason_str}")
            depth_evidence["pendingCSV"] = dict(name=pending_csv.name, path=str(pending_csv), sha256=digest(pending_csv))
            deliver.append(dict(name=initial.stem + '_施工图深度遗留清单.csv', path=str(pending_csv),
                                sha256=depth_evidence["pendingCSV"]["sha256"]))
        pre_admission = classify_review(
            dict(
                verified=ok,
                issues=result['issues'],
                sourceSHA256=digest(source),
                drawingSHA256=digest(current),
                pendingItems=all_pending_items,
                pendingAuthorization=resolved_pending_auth,
                constructionDepthEvidence=depth_evidence,
                deliveryFiles=deliver,
            ),
            base_dirs=(basis_dir_for_auth, directory),
            verify_csv_on_disk=True,
        )
        if pre_admission["releaseState"] == "all_passed":
            lines.insert(0, "发布判定　all_passed（全部规则通过，无遗留项）")
        elif pre_admission["releaseState"] == "authorized_pending_delivery":
            lines.insert(0, "发布判定　authorized_pending_delivery（按项目授权带遗留交付，allRulesPassed=false，详见遗留清单 CSV）")
        else:
            lines.insert(0, f"发布判定　rejected（{pre_admission['reason']}，allRulesPassed=false，禁止正式发布）")
        checklist.write_text("\n".join(lines) + "\n", "utf-8-sig")
        deliver.append(dict(name=checklist.name, path=str(checklist), sha256=digest(checklist)))
    if final and not ok:
        all_pending_items_fail = (
            list((depth_check or {}).get("pendingItems") or ())
            + list((p0 or {}).get("pendingItems") or ())
            + list((ac or {}).get("pendingItems") or ())
        )
        diagnostics = ['终核未通过', '纸面防撞' + paper_status]
        for p_item in all_pending_items_fail:
            fl = p_item.get("floor")
            obj_str = " ".join(
                part for part in (
                    f"{fl}层" if fl is not None and not str(fl).endswith('层') else (str(fl) if fl else ""),
                    str(p_item.get("room") or p_item.get("object") or ""),
                ) if part
            ) or str(p_item.get("code") or "待核项")
            code_str = str(p_item.get("code") or "待核")
            reason_str = str(p_item.get("reason") or "待专业核定")
            diagnostics.append(f"设计待定　{obj_str} / {code_str} / {reason_str}")
        from rule_runtime_evidence import diagnostic, diagnostic_line
        result['issueDiagnostics'] = [diagnostic(item) for item in result['issues']]
        diagnostics.extend(diagnostic_line(item) for item in result['issueDiagnostics'])
        (directory / '终核未通过.txt').write_text('\n'.join(diagnostics) + '\n', 'utf-8-sig')
    from plan_release_admission import classify_review, resolve_pending_authorization
    final_pending_items = (
        list((depth_check or {}).get("pendingItems") or ())
        + list((p0 or {}).get("pendingItems") or ())
        + list((ac or {}).get("pendingItems") or ())
    )
    basis_dir_final = Path(basis_directory) if basis_directory else Path(basis_path).parent
    raw_auth_final = pending_authorization or basis.get("pendingAuthorization") or ((basis.get("constructionDepth") or {}).get("pendingAuthorization"))
    resolved_auth_final = resolve_pending_authorization(raw_auth_final, base_dirs=(basis_dir_final, directory))
    review_payload = dict(
        verified=ok,
        outerDimensionsRequired=bool(final and not frozen_route and not ac_plot_check and has_outer_scope),
        auditScope='full-final' if final and not frozen_route else 'read-only-ac-plot' if ac_plot_check else 'partial',
        finalReviewContext=dict(source=str(Path(source).resolve()), basis=str(Path(basis_path).resolve()),
                                basisDirectory=str(basis_dir_final.resolve()), workspace=str(Path(workspace).resolve()),
                                sourceSurvey=str(survey.resolve()) if survey is not None else None,
                                surveyInputs=used_survey_inputs),
        issues=result['issues'],
        paperCollision=dict(required=paper_required, status=paper_status),
        basisSHA256=digest(binding),
        sourceSHA256=digest(source),
        inputDrawing=str(initial),
        drawing=str(current),
        drawingSHA256=digest(current),
        deliveryFiles=deliver,
        counts=result["counts"],
        independentP0=('passed' if p0 and p0['verified'] else 'issues' if p0
                       else 'historical-replay' if frozen_route else 'not-final'),
        scope=result["scope"],
        layouts=list(layouts) if ok else [],
        **({"diagnosticLayouts": list(layouts)} if layouts and (directory / "plots/result.json").is_file() else {}),
        **({"pendingItems": final_pending_items} if final_pending_items else {}),
        **({"pendingAuthorization": resolved_auth_final} if resolved_auth_final is not None else {}),
        **({"componentAudit": p0["componentAudit"]} if p0 and p0.get("componentAudit") else {}),
        **({"indoorACEvidence": ac_evidence} if ac_evidence else {}),
        **({"constructionDepthEvidence": depth_evidence} if depth_evidence else {}),
    )
    if ok and final and layouts:
        review_payload["formalArtifacts"] = dict(drawingSHA256=digest(current), layouts=list(layouts),
            plotReceiptSHA256=digest(directory / "plots/result.json"),
            mergedPDF=dict(name=printed.name, sha256=digest(printed)),
            checklist=dict(name=checklist.name, sha256=digest(checklist)))
    admission = classify_review(
        review_payload,
        base_dirs=(basis_dir_final, directory),
        verify_csv_on_disk=bool(ok and final),
    )
    timing_path = timer.write(directory / "timing-breakdown.json")
    host_events_path = write_host_exit_events(directory)
    skill_root = Path(__file__).resolve().parents[1]
    equiv_info = None
    try:
        equiv_info = compute_review_equivalence_key(
            skill_root,
            source,
            current,
            binding,
            basis_directory=basis_dir_final,
            final=bool(final),
            strict=bool(final),
            ac_plot_check=bool(ac_plot_check),
            layouts=list(layouts),
            workspace=workspace,
            source_survey=survey,
        )
    except (OSError, ValueError):
        equiv_info = None
    evidence_digests = build_evidence_digests(directory, review_payload)
    review_payload.update(
        releaseState=admission['releaseState'],
        allRulesPassed=admission['allRulesPassed'],
        releaseAdmission=admission,
        evidenceDigests=evidence_digests,
        telemetry=dict(
            timingBreakdown=str(timing_path),
            hostExitEvents=str(host_events_path),
        ),
        **({"reviewEquivalenceKey": equiv_info["reviewEquivalenceKey"],
            "equivalenceManifest": equiv_info["equivalenceManifest"]} if equiv_info else {}),
    )
    if (directory/'rule-observations.json').is_file():
        review_payload['ruleAttention']=result.get('ruleAttention',[])
        if (directory/'precision-notices.json').is_file():
            review_payload['precisionNotices']=read(directory/'precision-notices.json')['items']
        review_payload['ruleObservations']=dict(path=str(directory/'rule-observations.json'),
                                                sha256=digest(directory/'rule-observations.json'))
    if result.get('issueDiagnostics'):
        review_payload['issueDiagnostics'] = result['issueDiagnostics']
    if (final and not ok and review_payload.get('diagnosticLayouts') and result['issues']
            and not admission['canPublish']):
        from plan_local_repair import diagnostic_preview
        # Preserve rejection and its original audit even if diagnostic export is unsafe.
        try:
            preview=diagnostic_preview(directory,current,list(layouts),result['issues'])
            review_payload['diagnosticPreview']=dict(path=preview,sha256=digest(preview),publishable=False)
        except (OSError,ValueError,KeyError,RuntimeError) as error:
            review_payload['diagnosticFailure']=str(error)
    write_new(directory / "review.json", review_payload)
    return ok and (not final or admission["canPublish"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("source", "drawing", "basis", "work", "workspace"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--layout", action="append", default=[])
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--ac-plot-check", action="store_true")
    parser.add_argument("--basis-directory", type=Path)
    parser.add_argument("--pending-authorization", type=Path)
    a = parser.parse_args()
    raise SystemExit(0 if review(a.source, a.drawing, a.basis, a.work, a.workspace, a.repair, a.layout,
                                 a.final, a.basis_directory, ac_plot_check=a.ac_plot_check,
                                 pending_authorization=a.pending_authorization) else 2)
