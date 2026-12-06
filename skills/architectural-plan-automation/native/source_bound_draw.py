"""Generate a source-bound plan with a separate owned CAD process for each native write."""
import argparse
import json
import math
import os
import shutil
import uuid
from pathlib import Path

from plan_runtime_identity import bind_generation_directory, digest, read, verify, write_new
from rule_action_plan import entry_rule_preflight
from source_plan_host import run_generation_step


def suggest_short_dimension_opposite_text(points, threshold_mm=600.0):
    """Suggest oppositeText segment indices for short segments (< threshold_mm) to avoid digit overlaps."""
    if not isinstance(points, (list, tuple)) or len(points) < 3:
        return []
    lengths = [math.dist(points[i][:2], points[i + 1][:2]) for i in range(len(points) - 1)]
    flips = []
    idx = 0
    n = len(lengths)
    while idx < n:
        if lengths[idx] >= threshold_mm:
            idx += 1
            continue
        end = idx
        while end < n and lengths[end] < threshold_mm:
            end += 1
        if end - idx == 1:
            flips.append(idx)
        else:
            offset = 0 if lengths[idx] <= lengths[idx + 1] else 1
            flips.extend(range(idx + offset, end, 2))
        idx = end
    return flips


def apply_short_dimension_avoidance(dimensions, threshold_mm=600.0):
    """Copy dimension chains, pre-populating oppositeText where absent and short segments exist."""
    updated = []
    applied = []
    for chain in dimensions or []:
        row = dict(chain)
        if row.get('oppositeText') is None:
            dim_scale = float(row.get('scale') or 100.0)
            eff_thresh = min(threshold_mm, dim_scale * 3.2) if dim_scale <= 75.0 else threshold_mm
            suggested = suggest_short_dimension_opposite_text(row.get('points', []), threshold_mm=eff_thresh)
            if suggested:
                row['oppositeText'] = suggested
                applied.append({
                    'key': row.get('key', ''),
                    'oppositeText': suggested,
                    'thresholdMM': eff_thresh,
                })
        updated.append(row)
    return updated, applied


def _build_prepared_plan(spec, basis, ac_model=None, *, bathroom_topology=None, vent_adoptions=()):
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
    if spec.get('autoShortDimensionAvoidance', True) is not False and prepared.get('dimensions'):
        threshold = float(spec.get('shortDimensionThresholdMM', 600.0))
        dims, _ = apply_short_dimension_avoidance(prepared.get('dimensions', []), threshold_mm=threshold)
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
        fragment = generate_indoor_ac(ac, ac_model, native_section2=use_sec2_ac)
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
    return prepared


def _resolve_ac_model(source, source_hash, plan_path, basis_path, ac_model_path=None):
    from indoor_ac import model_from_survey, reopened_model

    if ac_model_path is not None:
        candidate = Path(ac_model_path).resolve(strict=True)
        if candidate.name.lower() == 'survey.json':
            return model_from_survey(candidate, source)
        return reopened_model(candidate, source)

    search_roots = list(dict.fromkeys([Path(plan_path).resolve().parent, Path(basis_path).resolve().parent]))
    candidates = []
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


def generate(source, plan_path, basis_path, output, work, ac_model_path=None, basis_directory=None):
    runtime = Path(__file__).resolve().parents[1]
    spec = read(plan_path)
    basis = read(basis_path)
    version = verify(os.environ['PLAN_DRAW_RELEASE_LOCK'])
    source_hash = digest(source)
    if source_hash != spec['sourceSHA256'] or source_hash != basis['sourceSHA256']:
        raise ValueError('原图与 plan.json 或 review-basis.json 指纹不符')
    if source == output or output.exists() or Path(version['selected']).resolve() != runtime.resolve():
        raise ValueError('生成需使用当前发行并指定全新的输出路径')

    folder = work / ('plan-' + uuid.uuid4().hex[:10])
    folder.mkdir(parents=True)
    bind_generation_directory(os.environ['PLAN_DRAW_RELEASE_LOCK'], folder)

    witnesses = {}
    opening_keys = [c['key'] for c in spec.get('dimensions', []) if 'opening' in c.get('role', '')]
    all_dim_keys = [c['key'] for c in spec.get('dimensions', [])]
    if opening_keys:
        witnesses['D24'] = opening_keys
    if all_dim_keys:
        witnesses['D30'] = all_dim_keys

    preflight = entry_rule_preflight(
        runtime,
        'generate',
        {
            'requiredRules': 'D24 D30',
            'projectAdapterSource': source_hash,
            'planSpec': str(plan_path),
            'sourceDimensionWitnesses': witnesses,
        },
        enforce=True,
    )
    write_new(folder / 'rule-entry.json', preflight)

    ac_model = None
    if basis.get('indoorAC'):
        ac_model = _resolve_ac_model(source, source_hash, plan_path, basis_path, ac_model_path)
        if ac_model is None:
            from drawing_review_host import ReviewSession
            from indoor_ac import reopened_model
            with ReviewSession(runtime) as reader:
                reader.execute(source, folder/'ac-source')
            ac_model = reopened_model(folder/'ac-source/model.jsonl', source)
    topology = None
    adoptions = []
    if 'constructionDepth' in basis:
        from p0_review import from_basis, locate_survey, source_rows
        from p1_rooms import analyze
        original_basis = Path(version.get('inputs', {}).get('reviewBasis', {}).get('path') or basis_path)
        if basis_directory:
            original_basis = Path(basis_directory) / Path(basis_path).name
        evidence, _ = from_basis(basis, original_basis)
        if not basis.get('sourceSurvey') and ac_model_path and Path(ac_model_path).name.lower() == 'survey.json':
            survey = Path(ac_model_path)
        else:
            survey = locate_survey(source, original_basis, basis, folder, runtime)
        topology = analyze(source_rows(survey, source_hash))
        adoptions = evidence.get('bathroomExhaust', [])
    prepared_plan = _build_prepared_plan(spec, basis, ac_model, bathroom_topology=topology,
                                         vent_adoptions=adoptions)
    placement = prepared_plan.pop('outdoorPlacement', None)
    if placement is not None:
        write_new(folder/'p2-outdoor-placement.json', dict(sourceSHA256=source_hash, **placement))
    if topology is not None:
        write_new(folder / 'p1-room-plan.json', dict(sourceSHA256=source_hash, surveySHA256=digest(survey),
            topology=topology, bathroomExhaust=adoptions,
            plannedPD1=[hole for hole in prepared_plan.get('kitchenBathHoles', ()) if hole.get('code') == 'PD1']))
    write_extra_assets = []
    tpl_path = prepared_plan.get('constructionTemplateDwg')
    if tpl_path:
        tpl_file = Path(tpl_path)
        if tpl_file.is_file():
            write_extra_assets.append((tpl_file, 'construction-template.dwg'))
            prepared_plan['constructionTemplateDwg'] = 'construction-template.dwg'
    tb_staged = {}
    for s_idx, sheet in enumerate(prepared_plan.get('depthPaperSheets') or ()):
        tb = sheet.get('titleblockDwg')
        if not tb:
            continue
        tb_file = Path(tb)
        if tb_file.is_file():
            key = str(tb_file.resolve())
            if key not in tb_staged:
                staged_name = f'depth-titleblock-{len(tb_staged)}.dwg'
                tb_staged[key] = staged_name
                write_extra_assets.append((tb_file, staged_name))
            sheet['titleblockDwg'] = tb_staged[key]
    prepared_plan_path = folder / 'prepared-plan.json'
    write_new(prepared_plan_path, prepared_plan)

    template_dwg = runtime / 'assets/annotation-template/平面标注.dwg'
    lin_file = plan_path.parent / 'ACAD.LIN'
    if not lin_file.is_file():
        lin_file = runtime / 'assets/ACAD.LIN'
    datum_dwg = plan_path.parent / 'floor-three-zero.dwg'
    if not datum_dwg.is_file():
        datum_dwg = runtime / 'assets/floor-three-zero.dwg'
    column_dwg = runtime / 'assets/column-material.dwg'
    step_symbols_dwg = runtime / 'assets/native-step-symbols.dwg'
    write_extra = [
        (template_dwg, '平面标注.dwg'),
        (prepared_plan_path, 'plan.json'),
        (lin_file, 'ACAD.LIN'),
        (datum_dwg, 'floor-three-zero.dwg'),
    ] + write_extra_assets
    if column_dwg.is_file():
        write_extra.append((column_dwg, 'column-material.dwg'))
    if step_symbols_dwg.is_file():
        write_extra.append((step_symbols_dwg, 'native-step-symbols.dwg'))

    job = folder / 'writer'
    numbers_job = folder / 'opening-numbers'
    run_generation_step(runtime,
        'write',
        source,
        job,
        extra=write_extra,
    )
    proof = read(job / 'receipt.json')
    if proof['sourceSHA256'] != source_hash or proof['products']['candidate.dwg'] != digest(job / 'candidate.dwg'):
        raise ValueError('写入回执与候选图不符')
    if (job / 'module-readback.sha256').read_text('utf-8-sig').strip().upper() != version['files']['tools/SourcePlan.dll']:
        raise ValueError('实际托管写图模块与发行指纹不符')
    created = read(job / 'written.json')
    expected = {v['key'] for group in ('dimensions', 'axes') for v in spec.get(group, [])}
    expected.update('datum-' + v['value'] for v in spec.get('datums', []))
    if set(created) != expected:
        raise ValueError('实际完成的尺寸、轴端及完成面标高与冻结清单不符')

    candidate = job / 'candidate.dwg'
    expected_numbers = {c['handle']: c['number'] for c in spec.get('captions', []) if c.get('newNumber')}
    if expected_numbers:
        run_generation_step(runtime,
            'captions',
            candidate,
            numbers_job,
            extra=[(prepared_plan_path, 'plan.json')],
        )
        number_receipt = read(numbers_job / 'receipt.json')
        if number_receipt['sourceSHA256'] != digest(candidate):
            raise ValueError('编号作业输入与本轮几何输出不一致')
        observed_numbers = read(numbers_job / 'renumbered.json')
        bound_refs_file = numbers_job / 'caption-references.json'
        bound_refs = read(bound_refs_file) if bound_refs_file.is_file() else {}
        if set(observed_numbers) != set(expected_numbers) or any(
            observed_numbers[h] != expected_numbers[h]
            and not (observed_numbers[h] == '' and h in bound_refs)
            for h in expected_numbers
        ):
            raise ValueError('实际改号与逐樘采用清单不一致')
        if (numbers_job / 'module-readback.sha256').read_text('utf-8-sig').strip().upper() != version['files']['tools/SourcePlan.dll']:
            raise ValueError('独立改号模块与发行指纹不一致')
        candidate = numbers_job / 'candidate.dwg'
        proof = number_receipt
        if digest(candidate) != proof['products']['candidate.dwg']:
            raise ValueError('独立门窗编号候选校验失败')

    output.parent.mkdir(parents=True, exist_ok=True)
    sibling = output.with_name('.' + uuid.uuid4().hex + '.dwg')
    try:
        shutil.copyfile(candidate, sibling)
        if digest(sibling) != proof['products']['candidate.dwg']:
            raise ValueError('候选副本写入校验失败')
        os.replace(sibling, output)
    finally:
        sibling.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--basis', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--ac-model', type=Path)
    parser.add_argument('--basis-directory', type=Path)
    args = parser.parse_args(argv)
    generate(
        args.source.resolve(strict=True),
        args.plan.resolve(strict=True),
        args.basis.resolve(strict=True),
        args.output.resolve(),
        args.work.resolve(),
        ac_model_path=args.ac_model, basis_directory=args.basis_directory,
    )


if __name__ == '__main__':
    main()
