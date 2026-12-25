"""Generate a source-bound plan with verified native checkpoints in an owned CAD session."""
import argparse
import json
import hashlib
import math
import os
import shutil
import uuid
from pathlib import Path

from plan_runtime_identity import bind_generation_directory, digest, read, verify, write_new
from rule_action_plan import entry_rule_preflight
from source_plan_host import run_generation_sequence


def apply_short_dimension_avoidance(dimensions, threshold_mm=600.0, *, axes=()):
    """Legacy opt-in. Reuse the same D17 solver and leave frozen labels untouched."""
    from daily_fit import fit_chains
    rows=[dict(c) for c in dimensions or []]
    selected=[c for c in rows if c.get('key') and c.get('oppositeText') is None
              and not any(c.get(k) for k in ('textAlongMM','textNormalMM'))
              and any(math.dist(a[:2],b[:2])<threshold_mm for a,b in zip(c.get('points',[]),c.get('points',[])[1:]))]
    # Keep adjacent tiers in the obstacle set even if they need no edits.
    work=[c if c in selected else dict(c,locked=True) for c in rows]
    report={}
    fit_chains(dict(dimensions=work,axes=axes),dict(dimensions=rows),report)
    return rows,[dict(key=c['key'],textNormalMM=c['textNormalMM']) for c in selected if c.get('textNormalMM')]


def _build_prepared_plan(spec, basis, ac_model=None, *, bathroom_topology=None, vent_adoptions=(), heater_evidence=None):
    if bathroom_topology is not None:
        from p1_room_writer import normalize
        spec, depth = normalize(spec, basis.get('constructionDepth') or {}, bathroom_topology, vent_adoptions)
        basis = dict(basis, constructionDepth=depth)
    prepared = dict(spec)
    wh = basis.get('wallHeights')
    if wh and wh.get('floors'):
        frozen = {w['handle'] for floor in wh['floors'] for w in floor.get('walls', [])}
        spec_walls = {h for fw in spec.get('walls', []) for h in fw.get('handles', [])}
        if not spec_walls:
            raise ValueError('plan.json 缺少 walls 分楼层句柄分配，无法进行逐墙核对')
        if frozen != spec_walls:
            raise ValueError('plan.json 的墙句柄分配与 review-basis.json wallHeights 不一致')
        prepared['verifyAllWalls'] = True
        prepared['excludedWalls'] = [row['handle'] for row in wh.get('excludedWalls', [])]
    else:
        prepared.setdefault('verifyAllWalls', False)
        prepared.setdefault('excludedWalls', [])
    if spec.get('autoShortDimensionAvoidance', False) is not False and prepared.get('dimensions'):
        threshold = float(spec.get('shortDimensionThresholdMM', 600.0))
        dims, _ = apply_short_dimension_avoidance(prepared.get('dimensions', []), threshold_mm=threshold,axes=prepared.get('axes',[]))
        prepared['dimensions'] = dims
    from ac_room_coverage import required_room
    from indoor_ac import project_from_basis
    ac = project_from_basis(basis)
    names = [r['name'] for r in spec.get('rooms', []) if required_room(r['name'])]
    if names and ac is None:
        raise ValueError('应设空调房间缺少 review-basis.json 的 indoorAC 逐房依据')
    depth = basis.get('constructionDepth')
    use_sec2_ac = bool(
        (depth and (depth.get('requireTemplateNativeSymbols') or depth.get('requireSection2Layers')))
        or (ac and ac.get('useSection2NativeSymbols'))
    )
    if ac is not None:
        from collections import Counter
        from indoor_ac import generate as generate_indoor_ac
        frozen = Counter(r['name'] for system in ac['systems'] for r in system['rooms'])
        if Counter(names) - frozen:
            raise ValueError('空调依据未覆盖全部房名实例')
        fragment = generate_indoor_ac(ac, ac_model, native_section2=use_sec2_ac,
                                      defer_cabinet_conflicts=True)
        # Only the current selection can describe devices written in this run.
        prepared['outdoorPlacement'] = fragment.pop('outdoorPlacement')
        for key, values in fragment.items():
            if isinstance(values, list):
                existing = list(prepared.get(key) or [])
                if key == 'layerSpecs':
                    known = {row['name'] for row in existing}
                    values = [row for row in values if row['name'] not in known]
                prepared[key] = existing + values
            elif values and not prepared.get(key):
                prepared[key] = values
    if depth:
        from plan_source_graphics import validate_panels
        validate_panels(prepared,basis)
        from plan_source_graphics import fit_stacked_panels
        fit_stacked_panels(prepared,basis)
        from plan_construction_depth import build_plan_fragment
        depth_fragment = build_plan_fragment(depth, spec)
        for key, values in depth_fragment.items():
            if isinstance(values, list):
                existing = list(prepared.get(key) or [])
                if key == 'layerSpecs':
                    known = {row['name'] for row in existing}
                    values = [row for row in values if row['name'] not in known]
                prepared[key] = existing + values
            elif values and not prepared.get(key):
                prepared[key] = values
    if 'noticeRepairs' in prepared:
        raise ValueError('提示返修回执仅由写前核对生成')
    if depth and prepared.get('depthPaperSheets'):
        from rule_notice_cells import restore_notices
        prepared['depthPaperSheets']=[dict(s) for s in prepared['depthPaperSheets']]
        restored=restore_notices(depth,prepared)
        if restored:
            prepared['noticeRepairs']=restored
    if bathroom_topology is not None:
        from p1_room_writer import check_pd1_template_clones
        check_pd1_template_clones(prepared, depth or {}, bathroom_topology)
    from plan_physical_checks import prepare_physical
    prepare_physical(prepared, basis, ac_model, evidence=heater_evidence)
    if depth:
        from plan_kitchen_leaders import route
        routes = route(prepared, basis, heater_evidence)
        if routes:
            prepared['kitchenLeaderAudit'] = routes
    if prepared.get('captions'):
        from door_flip import writer_captions
        prepared['captions'] = writer_captions(prepared['captions'], basis)
    return prepared


def _resolve_ac_model(source, source_hash, plan_path, basis_path, ac_model_path=None, *, basis=None):
    from indoor_ac import model_from_survey, reopened_model

    if ac_model_path is not None:
        candidate = Path(ac_model_path).resolve(strict=True)
        if candidate.name.lower() == 'survey.json':
            return model_from_survey(candidate, source)
        return reopened_model(candidate, source)

    candidates = []
    if isinstance(basis, dict) and isinstance(basis.get('sourceSurvey'), str) and basis['sourceSurvey'].strip():
        raw_survey = Path(basis['sourceSurvey'].strip())
        resolved_survey = raw_survey if raw_survey.is_absolute() else (Path(basis_path).resolve().parent / raw_survey).resolve()
        candidates.append(resolved_survey)

    search_roots = list(dict.fromkeys([Path(plan_path).resolve().parent, Path(basis_path).resolve().parent]))
    for parent in search_roots:
        summary_file = parent / 'intake-summary.json'
        if summary_file.is_file():
            try:
                summary = read(summary_file)
                if summary.get('sourceSHA256') == source_hash and summary.get('surveyDirectory'):
                    candidates.append(Path(summary['surveyDirectory']) / 'survey.json')
            except (OSError, ValueError, KeyError):
                pass
        candidates.append(parent / 'survey.json')
        candidates.extend(sorted(parent.glob('survey-*/survey.json'), key=lambda p: p.stat().st_mtime, reverse=True))
    for cand in candidates:
        if cand.is_file():
            try:
                return model_from_survey(cand, source)
            except (OSError, ValueError, KeyError):
                continue
    return None


def check_source_adoptions(plan, basis, basis_path, *, source=None):
    """Resolve the frozen project facts before any source or candidate CAD session starts."""
    from p0_evidence_verifier import approved_document_cache, audit_evidence_references
    from p0_review import from_basis
    from p0_skp_guard import check_skp_envelope_admission, check_project_skp_sources

    evidence, _ = from_basis(basis, basis_path)
    ev_dir = evidence.get('_evidenceDirectory') or Path(basis_path).parent
    depth = basis.get('constructionDepth') or {}
    openings = evidence.get('openings') or {}
    report = evidence.get('skpEnvelopeReport')
    depth_report = depth.get('skpReference')
    issues = check_project_skp_sources(source, evidence, depth, Path(basis_path).parent) if source else []
    if any(plan.get(k) for k in ('openingUpdates', 'openingDeletes', 'openingAdds', 'openingMoves')):
        issues.extend(audit_evidence_references(evidence))
        source_list = {}
        if basis.get('sourceSurvey') and any(
            isinstance(item, dict) and item.get('basis') == 'source-dwg'
            for item in (openings.get('dimensions') or {}).values()
        ):
            from p0_review import source_rows
            survey = (Path(basis_path).parent / basis['sourceSurvey']).resolve()
            source_list = {str(row.get('handle', '')).upper(): row.get('sourceListDimensions') or {}
                           for row in source_rows(survey, basis['sourceSHA256'])}
        for mutation in plan.get('openingUpdates') or ():
            handle = str(mutation.get('handle') or '').upper()
            adoption = (openings.get('dimensions') or {}).get(handle) or {}
            fields = {'width': 'openingWidth', 'height': 'openingHeight', 'winSill': 'openingWinSill',
                      'doorSill': 'openingDoorSill', 'width1': 'cornerWidth1', 'width2': 'cornerWidth2'}
            if adoption.get('basis') == 'source-dwg':
                actual = source_list.get(handle) or {}
                keys = [key for key in fields if mutation.get(key) is not None]
                if (keys and not any(mutation.get(k) is not None for k in ('dist1', 'dist2'))
                        and all(type(mutation[key]) in (int, float)
                                and actual.get(fields[key]) == mutation[key] for key in keys)
                        and str(adoption.get('sourceHandle') or handle).upper() == handle):
                    continue
            for key, field in fields.items():
                if key in mutation and mutation[key] != adoption.get(field):
                    issues.append(dict(check='p0-opening-write-unbound', object=handle,
                                       detail=f'拟写 {key} 未与逐樘冻结采用值核符。'))
            if not (adoption.get('reference') or adoption.get('recordFile') or adoption.get('evidenceRef')
                    or str(adoption.get('basis', '')).lower() in ('skp', 'skp-auto', 'skp-measured')):
                issues.append(dict(check='p0-opening-write-unbound', object=handle,
                                   detail='洞口改写缺少可复核的逐樘采用依据。保留原几何可省略改写。'))
        for raw in plan.get('openingDeletes') or ():
            handle = str(raw).upper()
            if not (openings.get('deleted') or {}).get(handle):
                issues.append(dict(check='p0-opening-write-unbound', object=handle,
                                   detail='删除洞口缺少逐樘批准依据。'))
        for mutation in plan.get('openingAdds') or ():
            op_id = str(mutation.get('id') or '').upper()
            approvals = openings.get('added') or {}
            matched = [v for k, v in approvals.items() if isinstance(v, dict) and
                       (str(k).upper() == op_id or str(v.get('operationId') or '').upper() == op_id)]
            if not op_id or len(matched) != 1:
                issues.append(dict(check='p0-opening-write-unbound', object=op_id, detail='新增洞口需用稳定作业编号关联书面批准记录。'))
        for mutation in plan.get('openingMoves') or ():
            handle = str(mutation.get('handle') or '').upper()
            adopted = (openings.get('dimensions') or {}).get(handle) or {}
            if (not adopted.get('endpoints') or not adopted.get('recordFile') and not adopted.get('reference')
                    or mutation.get('reverseHinge',False) != adopted.get('reverseHinge',False)
                    or mutation.get('mirrorAcrossWall',False) != adopted.get('mirrorAcrossWall',False)
                    or not mutation.get('delta') or adopted.get('delta') != mutation['delta']):
                issues.append(dict(check='p0-opening-write-unbound', object=handle, detail='移动洞口缺少已批准的位移与最终端点。'))
    result = check_skp_envelope_admission(report or depth_report, openings_evidence=openings,
        source_sha=basis.get('sourceSHA256'), base_dir=ev_dir if report else Path(basis_path).parent,
        document_cache=approved_document_cache(evidence, ev_dir))
    issues.extend(result['issues'])
    roof = depth.get('roofSuOverlay') or {}
    used = roof.get('checkedCategories') if roof.get('hasSuModel') is True else ()
    if used:
        check = check_skp_envelope_admission(depth_report, require_report=True,
            source_sha=basis.get('sourceSHA256'), base_dir=Path(basis_path).parent)
        issues.extend(check['issues'])
        for category in used:
            geom = (roof.get('categoryGeometries') or {}).get(category)
            if not geom or geom != (check['metrics'].get('categoryGeometries') or {}).get(category):
                issues.append(dict(check='roof-projection-geometry-unbound', object=category,
                                   detail='已采用屋面类别缺少报告中的参考几何。'))
    if issues:
        raise ValueError('写前采用核验未通过：' + ' / '.join(
            f"{i['check']}[{i['object']}] {i['detail']}" for i in issues))
    return evidence


def _checkpoint(folder, action, parent, expected, module):
    """A later operation must consume the previous verified bytes, including on the isolated path."""
    proof = read(folder/'receipt.json')
    products = proof['products']
    if (proof['mode'] != action or proof['sourceSHA256'] != expected or digest(parent) != expected
            or digest(folder/'candidate.dwg') != products['candidate.dwg']
            or proof['workerSHA256'] != module
            or (folder/'module-readback.sha256').read_text('utf-8-sig').strip().upper() != module):
        raise ValueError('生成阶段输入、输出或模块指纹不一致 '+folder.name)
    return proof


def generate(source, plan_path, basis_path, output, work, ac_model_path=None, basis_directory=None, required_rules=None, *, packed_head=None):
    from plan_review_equivalence import TimingTracker

    timer = TimingTracker()
    runtime = Path(__file__).resolve().parents[1]
    with timer.phase('verify_lock_and_inputs'):
        version = verify(os.environ['PLAN_DRAW_RELEASE_LOCK'])
        workspace = Path(version['machine']).parent.parent
        inputs = version['inputs']
        def read_pinned(role, path):
            raw = Path(path).read_bytes()
            if hashlib.sha256(raw).hexdigest().upper() != inputs[role]['sha256']:
                raise ValueError('写图输入与作业锁不符：' + role)
            return json.loads(raw)
        spec = read_pinned('planSpec', plan_path)
        basis = read_pinned('reviewBasis', basis_path)
        from plotted_caption_heights import required_opening_caption_height
        required_opening_caption_height(basis)
        source_hash = digest(source)
        if source_hash != spec['sourceSHA256'] or source_hash != basis['sourceSHA256']:
            raise ValueError('原图与 plan.json 或 review-basis.json 指纹不符')
        if source == output or output.exists() or Path(version['selected']).resolve() != runtime.resolve():
            raise ValueError('生成需使用当前发行并指定全新的输出路径')

        original_basis = Path(inputs.get('reviewBasis', {}).get('path') or basis_path)
        if basis_directory:
            original_basis = Path(basis_directory) / Path(basis_path).name
        import p0_lineage as lineage
        from source_requirements import verify_bundle
        verify_bundle(spec, basis, original_basis.parent, runtime)
        guard = None
        if lineage.requested(spec) or lineage.requested(basis):
            guard = lineage.check_bundle(source, basis_path, original_basis.parent, plan_path)
            if Path(str(output) + '.origin.json').exists():
                raise FileExistsError('候选图来源凭据已存在')
        from plan_precheck import geometry,check_moves
        geometry(spec,basis)
        evidence = check_source_adoptions(spec, basis, original_basis, source=source)
        check_moves(spec,basis,evidence)


    folder = work / ('plan-' + uuid.uuid4().hex[:10])
    folder.mkdir(parents=True)
    try:
        bind_generation_directory(os.environ['PLAN_DRAW_RELEASE_LOCK'], folder)

        witnesses = {}
        opening_keys = [c['key'] for c in spec.get('dimensions', []) if 'opening' in c.get('role', '')]
        all_dim_keys = [c['key'] for c in spec.get('dimensions', [])]
        if opening_keys:
            witnesses['D24'] = opening_keys
        if all_dim_keys:
            witnesses['D30'] = all_dim_keys

        with timer.phase('rule_preflight'):
            preflight = entry_rule_preflight(
                runtime,
                'generate',
                {
                    'requiredRules': 'D24 D30 ' + (required_rules or ''),
                    'projectAdapterSource': source_hash,
                    'planSpec': str(plan_path),
                    'sourceDimensionWitnesses': witnesses,
                },
                enforce=True,
            )
            write_new(folder / 'rule-entry.json', preflight)

        with timer.phase('ac_and_topology_prep'):
            ac_model = None
            if (basis.get('indoorAC') or (basis.get('constructionDepth') or {}).get('waterHeaters')
                    or any(d.get('role') == 'local' and d.get('scale') == 75 for d in spec.get('dimensions', []))):
                ac_model = _resolve_ac_model(source, source_hash, plan_path, basis_path, ac_model_path, basis=basis)
                if ac_model is None:
                    from drawing_review_host import ReviewSession
                    from indoor_ac import reopened_model
                    with ReviewSession(workspace) as reader:
                        reader.execute(source, folder/'ac-source')
                    ac_model = reopened_model(folder/'ac-source/model.jsonl', source)
            topology = None
            adoptions = []
            if 'constructionDepth' in basis:
                from p0_review import locate_survey, source_rows
                from p1_rooms import analyze_from_evidence
                if not basis.get('sourceSurvey') and ac_model_path and Path(ac_model_path).name.lower() == 'survey.json':
                    survey = Path(ac_model_path)
                else:
                    survey = locate_survey(source, original_basis, basis, folder, workspace)
                topology = analyze_from_evidence(source_rows(survey, source_hash), evidence)
                adoptions = evidence.get('bathroomExhaust', [])

        with timer.phase('prepare_plan'):
            prepared_plan = _build_prepared_plan(spec, basis, ac_model, bathroom_topology=topology,
                                                 vent_adoptions=adoptions, heater_evidence=evidence)
            from plan_precheck import prepared_leaders
            prepared_leaders(prepared_plan)
            routes = prepared_plan.pop('kitchenLeaderAudit', None)
            if routes:
                write_new(folder/'kitchen-leaders.json', dict(sourceSHA256=source_hash, groups=routes))
                for group in routes:
                    if group['status'] == 'pending':
                        print('厨卫引注待核',group['floor'],group['wall'],group['reason'],flush=True)
            placement = prepared_plan.pop('outdoorPlacement', None)
            if placement is not None:
                write_new(folder/'p2-outdoor-placement.json', dict(sourceSHA256=source_hash, **placement))
                for index in placement.get('unplacedSystems', ()):
                    print('空调未布置，需复核：' + placement['systems'][index]['reason'], flush=True)
            if topology is not None:
                write_new(folder / 'p1-room-plan.json', dict(sourceSHA256=source_hash, surveySHA256=digest(survey),
                    topology=topology, bathroomExhaust=adoptions,
                    plannedPD1=[hole for hole in prepared_plan.get('kitchenBathHoles', ()) if hole.get('code') == 'PD1']))
            write_extra_assets = []
            tpl_path = prepared_plan.get('constructionTemplateDwg')
            if tpl_path:
                template_role = 'constructionTemplate' if 'constructionTemplate' in inputs else 'annotationTemplate'
                tpl_file = Path(inputs[template_role]['path'])
                write_extra_assets.append((tpl_file, 'construction-template.dwg'))
                prepared_plan['constructionTemplateDwg'] = 'construction-template.dwg'
            tb_staged = {}
            for s_idx, sheet in enumerate(prepared_plan.get('depthPaperSheets') or ()):
                tb = sheet.get('titleblockDwg')
                if not tb:
                    continue
                tb_file = Path(inputs[f'titleblock-{s_idx}']['path'])
                key = str(tb_file.resolve(strict=True))
                if key not in tb_staged:
                    staged_name = f'depth-titleblock-{len(tb_staged)}.dwg'
                    tb_staged[key] = staged_name
                    write_extra_assets.append((tb_file, staged_name))
                sheet['titleblockDwg'] = tb_staged[key]
            if guard:
                lineage.authorize(prepared_plan, read(basis['sourceSurvey'])['objects'],
                                  guard['changes'], guard['floors'])
            column_jobs = prepared_plan.pop('columnReplacements', [])
            if guard and any('elevationTextMoves' in d for d in (prepared_plan,basis,guard)):
                from guarded_elevation_text import require_binding
                require_binding(prepared_plan,basis,source_hash)
            elevation_jobs = prepared_plan.pop('elevationTextMoves', [])
            if elevation_jobs and elevation_jobs != basis.get('elevationTextMoves'):
                raise ValueError('原图标高移字须与本单复核依据一致')
            column_dwg = runtime / 'assets/column-material.dwg'
            if column_jobs and not column_dwg.is_file():
                raise ValueError('原生柱转换缺少发行登记的柱样本')
            from source_plan_host import bounded_stair_run,flights_last
            last={}
            if packed_head and bounded_stair_run(spec) and flights_last(spec):
                if guard or prepared_plan.get('nativeFlights')!=spec['nativeFlights']:
                    raise ValueError('楼梯清单或来源保护不符')
                last['lastFlights']=prepared_plan.pop('nativeFlights')
            prepared_plan_path = folder / 'prepared-plan.json'
            write_new(prepared_plan_path, prepared_plan)

            template_dwg = Path(inputs['annotationTemplate']['path'])
            lin_file = Path(inputs['ACAD.LIN']['path'])
            datum_dwg = Path(inputs['floor-three-zero.dwg']['path'])
            step_symbols_dwg = runtime / 'assets/native-step-symbols.dwg'
            write_extra = [
                (template_dwg, '平面标注.dwg'),
                (prepared_plan_path, 'plan.json'),
                (lin_file, 'ACAD.LIN'),
                (datum_dwg, 'floor-three-zero.dwg'),
            ] + write_extra_assets
            if step_symbols_dwg.is_file():
                write_extra.append((step_symbols_dwg, 'native-step-symbols.dwg'))

        job = folder / 'writer'
        numbers_job = folder / 'opening-numbers'
        expected_numbers = {c['handle']: c['number'] for c in spec.get('captions', []) if c.get('newNumber')}
        column_dir = folder / 'native-columns'
        text_dir = folder / 'native-elevations'

        def run_steps(step):
            with timer.phase('cad_build'):
                step(
                    'write',
                    source,
                    job,
                    extra=write_extra,
                )
                module = version['files']['tools/SourcePlan.dll']
                proof = _checkpoint(job, 'write', source, source_hash, module)
                created = read(job / 'written.json')
                expected = {v['key'] for group in ('dimensions', 'axes') for v in spec.get(group, [])}
                expected.update('datum-' + v['value'] for v in spec.get('datums', []))
                if set(created) != expected:
                    raise ValueError('实际完成的尺寸、轴端及完成面标高与冻结清单不符')

            candidate = job / 'candidate.dwg'
            if expected_numbers:
                with timer.phase('cad_captions'):
                    step(
                        'captions',
                        candidate,
                        numbers_job,
                        extra=[(prepared_plan_path, 'plan.json')],
                    )
                    proof = _checkpoint(numbers_job,'captions',candidate,proof['products']['candidate.dwg'],module)
                    observed_numbers = read(numbers_job / 'renumbered.json')
                    bound_refs_file = numbers_job / 'caption-references.json'
                    bound_refs = read(bound_refs_file) if bound_refs_file.is_file() else {}
                    if set(observed_numbers) != set(expected_numbers) or any(
                        observed_numbers[h] != expected_numbers[h]
                        and not (observed_numbers[h] == '' and h in bound_refs)
                        for h in expected_numbers
                    ):
                        raise ValueError('实际改号与逐樘采用清单不一致')
                    candidate = numbers_job / 'candidate.dwg'

            if column_jobs:
                with timer.phase('cad_columns'):
                    column_spec = folder / 'column-repair.json'
                    write_new(column_spec, {'originalSHA256': source_hash, 'inputSHA256': digest(candidate),
                                            **({'rootSourceSHA256':source_hash, 'sourceChanges':guard['changes']} if guard else {}),
                                            'columnReplacements': column_jobs, **last})
                    step('repair', candidate, column_dir,
                                        extra=[(column_spec, 'project-repair.json'), (column_dwg, 'column-material.dwg')])
                    proof = _checkpoint(column_dir,'repair',candidate,proof['products']['candidate.dwg'],module)
                    completed = read(column_dir / 'columns-replaced.json')
                    expected_sources = [str(c.get('handle') or '').upper() for c in column_jobs]
                    observed_sources = [str(c.get('sourceHandle') or '').upper() for c in completed]
                    final_handles = {c.get('handle') for c in completed}
                    if (proof['resourceSHA256']['project-repair.json'] != digest(column_spec)
                            or proof['products']['columns-replaced.json'] != digest(column_dir/'columns-replaced.json')
                            or expected_sources != observed_sources or
                            len(final_handles) != len(column_jobs) or not all(final_handles) or
                            any(c.get('type') != 'TDbColumn' for c in completed)):
                        raise ValueError('独立柱转换回执与逐件源句柄不符')
                    candidate = column_dir / 'candidate.dwg'
            if elevation_jobs:
                with timer.phase('cad_elevation_text'):
                    text_spec = folder / 'elevation-repair.json'
                    from guarded_elevation_text import repair_spec
                    write_new(text_spec, repair_spec(source_hash,digest(candidate),elevation_jobs,guard))
                    step('repair', candidate, text_dir,
                                        extra=[(text_spec, 'project-repair.json')])
                    proof = _checkpoint(text_dir,'repair',candidate,proof['products']['candidate.dwg'],module)
                    if (digest(text_spec) != proof['resourceSHA256'].get('project-repair.json') or
                            digest(text_dir / 'repair-summary.json') != proof['products'].get('repair-summary.json') or
                            read(text_dir / 'repair-summary.json').get('elevationTextMoves') != len(elevation_jobs)):
                        raise ValueError('标高文字移动阶段输入或原生回执不符')
                    candidate = text_dir / 'candidate.dwg'
            return candidate, proof

        candidate, proof = run_generation_sequence(workspace, folder, source, write_extra, spec, run_steps, **(dict(packed_head=packed_head) if packed_head else {}))

        with timer.phase('atomic_copy_output'):
            output.parent.mkdir(parents=True, exist_ok=True)
            sibling = output.with_name('.' + uuid.uuid4().hex + '.dwg')
            try:
                shutil.copyfile(candidate, sibling)
                if digest(sibling) != proof['products']['candidate.dwg']:
                    raise ValueError('候选副本写入校验失败')
                os.replace(sibling, output)
                if guard or spec.get('sourceExpectationsSHA256'):
                    steps = [job/'receipt.json']
                    if expected_numbers:
                        steps.append(numbers_job/'receipt.json')
                    if column_jobs:
                        steps.append(column_dir/'receipt.json')
                    if elevation_jobs:
                        steps.append(text_dir/'receipt.json')
                    if guard:
                        lineage.stamp(output, source, basis_path, original_basis.parent, steps)
                from rule_observations import generation_record
                write_new(folder/'rule-generation.json',generation_record(
                    preflight,read(prepared_plan_path),output,job,numbers_job if expected_numbers else None,
                    ([column_dir] if column_jobs else [])+([text_dir] if elevation_jobs else [])))
                if not guard and spec.get('sourceExpectationsSHA256'):
                    verify_bundle(spec,basis,original_basis.parent,runtime)
                    write_new(Path(str(output)+'.assembly.json'), dict(
                        contract='plan.source-generation.v1',drawingSHA256=digest(output),
                        sourceSHA256=source_hash,basisSHA256=digest(original_basis),
                        sourceExpectationsSHA256=spec['sourceExpectationsSHA256'],
                        generationSHA256=digest(folder/'rule-generation.json'),
                        steps=[dict(path=str(p),sha=digest(p)) for p in steps]))
            finally:
                sibling.unlink(missing_ok=True)
    finally:
        timer.write(folder / 'timing-breakdown.json')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--basis', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--ac-model', type=Path)
    parser.add_argument('--basis-directory', type=Path)
    parser.add_argument('--required-rules')
    args = parser.parse_args(argv)
    generate(
        args.source.resolve(strict=True),
        args.plan.resolve(strict=True),
        args.basis.resolve(strict=True),
        args.output.resolve(),
        args.work.resolve(),
        ac_model_path=args.ac_model, basis_directory=args.basis_directory, required_rules=args.required_rules,
    )


if __name__ == '__main__':
    main()
