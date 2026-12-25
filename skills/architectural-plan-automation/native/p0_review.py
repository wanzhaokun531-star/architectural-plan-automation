"""Independent final audit of the original survey and the reopened drawing."""
import argparse
import hashlib
import json
from pathlib import Path

from indoor_ac import reopened_model
from plan_runtime_identity import digest, read, write_new


def source_rows(survey, source_sha):
    from p0_openings import with_native_kinds
    survey = Path(survey)
    receipt = read(survey.parent / 'receipt.json')
    if (receipt.get('mode') != 'survey' or receipt.get('sourceSHA256') != source_sha
            or receipt.get('products', {}).get(survey.name) != digest(survey)):
        raise ValueError('体检回执与原图或测量文件指纹不符')
    rows = read(survey)['objects']
    if not rows:
        raise ValueError('原图体检未枚举模型对象')
    return with_native_kinds(rows, survey)


def locate_survey(source, basis_path, basis, directory, workspace):
    from p1_kitchens import kitchen_clue
    explicit = basis.get('sourceSurvey')
    if explicit:
        candidates = [(Path(basis_path).parent / explicit).resolve(strict=True)]
    else:
        roots = (Path(basis_path).parent, Path(source).parent / 'intake', Path(source).parent.parent / 'intake')
        candidates = [p for root in roots for p in sorted(root.glob('survey-*/survey.json'))]
    for candidate in candidates:
        if not explicit:
            receipt = candidate.parent / 'receipt.json'
            if not receipt.is_file() or read(receipt).get('sourceSHA256') != basis['sourceSHA256']:
                continue
        rows = source_rows(candidate, basis['sourceSHA256'])
        if not any(r.get('isDynamicBlock') and type((r.get('geometry') or {}).get('visibleForPlot')) is not bool
                   and kitchen_clue(r) is not None for r in rows):
            return candidate
        # The older survey can include every hidden appliance state. Re-read this source with the active writer.
        break
    from plan_source_intake import run_intake
    summary = run_intake(source, Path(directory) / 'p0-source', workspace)
    return Path(summary['surveyDirectory']) / 'survey.json'


def load_evidence(path, source_sha, expected_sha=None):
    raw = Path(path).read_bytes()
    if expected_sha and hashlib.sha256(raw).hexdigest().upper() != expected_sha:
        raise ValueError('P0 独立依据文件指纹不符')
    evidence = json.loads(raw)
    if evidence.get('draft') is True or str(evidence.get('status', '')).strip().lower() == 'draft':
        raise ValueError('P0 独立依据仍是草稿。请定案后另存正式依据，再冻结路径及 SHA-256。')
    if evidence.get('sourceSHA256') != source_sha:
        raise ValueError('P0 独立依据未绑定本次原图')
    for key in ('noKitchens', 'noWetAreas'):
        census = evidence.get(key)
        if isinstance(census, dict) and ('recordFile' in census or 'recordSHA256' in census):
            record = (Path(path).parent / census.get('recordFile', '')).resolve()
            if not record.is_file() or digest(record) != census.get('recordSHA256'):
                raise ValueError(key + ' 楼层核查记录与冻结指纹不符')
    fixtures = evidence.get('otherKitchenLayerFixtures', {})
    if not isinstance(fixtures, dict):
        raise ValueError('厨卫层其他设备用途须按原图句柄登记')
    for handle, fact in fixtures.items():
        if not isinstance(fact, dict) or not isinstance(fact.get('recordFile'), str):
            raise ValueError('厨卫层设备缺用途核查文件：' + handle)
        record = (Path(path).parent / fact['recordFile']).resolve()
        if not record.is_file() or digest(record) != fact.get('recordSHA256'):
            raise ValueError('厨卫层设备用途核查文件指纹不符：' + handle)
    for item in [*evidence.get('datums', ()), *evidence.get('nonFinishDatums', ())]:
        for key in ('recordFile', 'modelFile', 'measurementFile'):
            if item.get(key):
                item[key] = str((Path(path).parent / item[key]).resolve())
    for adoption in evidence.get('bathroomExhaust', ()):
        if not isinstance(adoption, dict):
            raise ValueError('卫生间排风采用项须为对象')
        from p0_evidence_verifier import verify_bathroom_exhaust_record
        verify_bathroom_exhaust_record(adoption, evidence, Path(path).resolve().parent)
        if 'recordFile' in adoption or 'recordSHA256' in adoption:
            record = (Path(path).parent / adoption.get('recordFile', '')).resolve()
            if not record.is_file() or digest(record) != adoption.get('recordSHA256'):
                raise ValueError('卫生间排风采用记录与所附文件指纹不符')
            adoption['recordFile'] = str(record)
    evidence['_evidenceDirectory'] = str(Path(path).resolve().parent)
    return evidence


def from_basis(basis, basis_path):
    ref = basis.get('p0Evidence')
    evidence, path = {}, None
    if ref is not None:
        path = (Path(basis_path).parent / ref['path']).resolve(strict=True)
        if not ref.get('sha256'):
            raise ValueError('P0 独立依据缺少冻结指纹')
        evidence = load_evidence(path, basis['sourceSHA256'], ref['sha256'])
    # Frozen, source-bound per-opening adoptions override only their named dimensions.
    from p0_openings import _handle_records, build_wall_floor_map
    openings = _handle_records(evidence.get('openings'))
    dimensions = dict(openings.get('dimensions') or {})
    seen = set()
    fields = {'expectedWidthMM': 'openingWidth', 'expectedHeightMM': 'openingHeight',
              'expectedWidth1MM': 'cornerWidth1', 'expectedWidth2MM': 'cornerWidth2',
              'expectedWinSillMM': 'openingWinSill', 'expectedDoorSillMM': 'openingDoorSill', 'endpoints': 'endpoints'}
    for item in basis.get('captions') or ():
        h = str(item['handle']).strip().upper()
        if h in seen:
            raise ValueError(f'冻结门窗采用表重复登记句柄 {h}')
        seen.add(h)
        adopted = {field: item[k] for k, field in fields.items() if item.get(k) is not None}
        if not adopted:
            continue
        original = dimensions.get(h, {})
        if any(k in original and original[k] != v for k, v in adopted.items()):
            raise ValueError(f'洞口 {h} 的两份冻结尺寸依据冲突')
        merged = dict(original, **adopted)
        if not merged.get('source'):
            merged['source'] = f'冻结审图依据 captions[{h}]'
        else:
            merged['captionSource'] = f'冻结审图依据 captions[{h}]'
        dimensions[h] = merged
    col_local_dims = list((basis.get('constructionDepth') or {}).get('columnLocalDims') or ())
    wall_floor_map, wall_floor_conflicts = build_wall_floor_map(basis.get('wallHeights'))
    if not evidence.get('skpEnvelopeReport') and (basis.get('constructionDepth') or {}).get('skpReference'):
        report = dict(basis['constructionDepth']['skpReference'])
        for field in ('reportFile', 'modelFile', 'path'):
            if report.get(field):
                report[field] = str((Path(basis_path).parent / report[field]).resolve())
        evidence['skpEnvelopeReport'] = report
    guard=basis.get('sourceGuard') or {}
    if guard or 'guardSHA256' in evidence:
        from p0_lineage import fingerprint
        if evidence.get('guardSHA256')!=fingerprint(guard) or guard.get('rootSourceSHA256')!=basis.get('sourceSHA256'):
            raise ValueError('参考范围与根图及装配证据不匹配')
    return dict(
        evidence,
        _referenceGuard={k:guard.get(k,[]) for k in ('referenceHandles','referenceAreas')},
        sourceSHA256=basis.get('sourceSHA256'),
        openings=dict(openings, dimensions=dimensions),
        _columnLocalDims=col_local_dims,
        _dailyQuality=basis.get("dailyQuality"),
        _wallFloorMap=wall_floor_map,
        _wallFloorConflicts=wall_floor_conflicts,
    ), path


def registered_decisions(source_sha):
    """Project holds travel with the release and apply to any copy of the same source."""
    register = Path(__file__).resolve().parents[1] / 'assets/project-design-decisions' / (source_sha + '.json')
    if not register.exists():
        return [], None
    raw = register.read_bytes()
    data = json.loads(raw)
    if data.get('sourceSHA256') != source_sha or not isinstance(data.get('pendingDecisions'), list):
        raise ValueError('项目待确认登记与原图不符')
    return data['pendingDecisions'], hashlib.sha256(raw).hexdigest().upper()


def reconcile_source(originals, native_rows):
    """The two native readers enumerate the same DWG model space using separate commands."""
    def index(rows):
        keys = [(r['type'], str(r['handle']).upper()) for r in rows]
        if len(keys) != len(set(keys)):
            raise ValueError('原图对象清单存在重复句柄')
        return dict(zip(keys, rows))
    from dimension_readback import failures
    errors = failures(native_rows, '原图')
    if errors:
        raise ValueError('原图尺寸未完整读取 ' + ', '.join(e['object'] for e in errors))
    survey, native = index(originals), index(native_rows)
    if survey.keys() != native.keys():
        differences = sorted(survey.keys() ^ native.keys())
        raise ValueError(f'原图体检与独立重开枚举不齐，共 {len(differences)} 项：{differences[:10]}')
    for key, wall in survey.items():
        if key[0] in ('TDbOpening', 'TDbCornerWin'):
            for field in ('openingWidth', 'openingHeight', 'cornerWidth1', 'cornerWidth2', 'openingWinSill', 'openingDoorSill'):
                wall[field] = native[key].get(field)
            wall['nativeOpeningEnds'] = (native[key].get('grips') or [])[1:3]
            wall['nativeGeometryRead'] = True
        if key[0] == 'TDbWall':
            actual = native[key]
            if any(actual.get(field) is None for field in ('wallLeft', 'wallRight')):
                raise ValueError(f'原墙 {key[1]} 缺原生左右宽读回')
            for field in ('wallStart', 'wallEnd', 'wallLeft', 'wallRight'):
                if field in actual:
                    wall[field] = actual[field]


def assess_p0(originals, model, evidence):
    import p0_axes
    import p0_components
    import p0_datums
    import p0_evidence_verifier
    import p0_holes
    import p0_openings
    import p0_skp_guard
    from p1_room_review import audit as audit_bathrooms
    from p1_hole_regions import complete
    from dimension_readback import failures
    issues = failures(model, '成图')
    adopted_layout = None
    if 'layoutAdoption' in evidence:
        from plan_layout_adoptions import verify
        try:
            adopted_layout = verify(evidence['layoutAdoption'],evidence.get('sourceSHA256'),model)
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
            issues.append(dict(check='p0-layout-adoption', object='平面采用依据',detail=str(exc)))
    for decision in evidence.get('pendingDecisions', ()):
        if not isinstance(decision, dict) or not decision.get('object') or not decision.get('question'):
            raise ValueError('待确认设计决定须注明对象或区域及待确认内容')
        issues.append(dict(check='p0-design-decision-pending', object=str(decision['object']),
                           detail=str(decision['question'])))
    issues.extend(p0_evidence_verifier.audit_evidence_references(evidence))
    skp_guard = p0_skp_guard.check_skp_envelope_admission(
        evidence.get('skpEnvelopeReport'),
        openings_evidence=evidence.get('openings'),
        base_dir=evidence.get('_evidenceDirectory'), source_sha=evidence.get('sourceSHA256'),
        document_cache=p0_evidence_verifier.approved_document_cache(evidence, evidence.get('_evidenceDirectory') or '.'),
    )
    issues.extend(skp_guard['issues'])
    trace={}
    inferred={}
    if evidence.get('_dailyQuality'):
        from daily_quality import scenarios,fixtures
        floors={} if evidence.get('_wallFloorConflicts') else evidence.get('_wallFloorMap',{})
        inferred,trace=scenarios(originals,floors,evidence.get('openings') or {},evidence.get('confirmedComponents'))
        anchors=fixtures(originals,evidence.get('fixtureAnchors',[]),evidence['sourceSHA256'])
        trace.update(anchors=anchors,sourceSHA256=evidence['sourceSHA256'])
        if json.loads(json.dumps(trace))!=evidence['_dailyQuality']:
            issues.append(dict(check='source-topology-drift',object='原图',detail='独立重开与装配时的围合或洁具依据不符'))
            anchors,inferred={},{}
        evidence=dict(evidence,_fixtureCentres=anchors,
                      _stableWindowSides={h:v['side'] for h,v in inferred.items() if v['kind']=='window'})
    bathrooms = audit_bathrooms(originals, model, evidence)
    pd1_targets = {}
    hole_basis, coverage = complete(evidence, bathrooms, originals, pd1_targets=pd1_targets)
    issues.extend(coverage)
    issues.extend(p0_holes.check(originals, model, hole_basis, pd1_targets=pd1_targets))
    space_inputs = dict(evidence.get('openings') or {})
    rooms = space_inputs.get('interiorSpaces') or {}
    if rooms and (not isinstance(rooms,dict) or not evidence.get('sourceSHA256') or
                  any(not isinstance(v,dict) or v.get('sourceSHA256')!=evidence['sourceSHA256']
                      for v in rooms.values())):
        issues.append(dict(check='p0-interior-space-source',object='室内空间',detail='空间确认与本单源图不一致'))
        space_inputs.pop('interiorSpaces',None)
    prefix_audit = {}
    for checker, inputs in ((p0_openings, dict(space_inputs, _sourceSHA256=evidence.get("sourceSHA256"),
                                               storeyRegistration=evidence.get('offsetAxisStoreys') or {})),
                            (p0_datums, evidence), (p0_axes, evidence)):
        if checker is p0_openings:
            issues.extend(checker.check(originals, model, inputs,
                ordinary_numbers=p0_evidence_verifier.ordinary_exterior_numbers(evidence),
                prefix_audit=prefix_audit,inferred=inferred))
        else:
            issues.extend(checker.check(originals, model, inputs))
    components = p0_components.check(originals, model, evidence)
    issues.extend(components['issues'])
    issues.extend(bathrooms['issues'])
    return dict(contract='plan.independent-quality.v1', verified=not issues, bathroomTopology=bathrooms,
                **({'adoptedLayout':adopted_layout} if adopted_layout else {}),
                sourceTopology=trace, openingPrefixAudit=prefix_audit, componentAudit=components,
                pendingItems=components['pendingItems'],
                scopeExclusions=p0_datums.scope_exclusions(source_rows=originals, model_rows=model,
                                                           evidence=evidence),
                sourceObjects=len(originals), modelObjects=len(model), issues=issues)


def report(source, drawing, survey, model_file, evidence, evidence_path=None, *, source_capture=None,
           expected_evidence_sha=None):
    source_sha = digest(source)
    originals = source_rows(survey, source_sha)
    source_model_sha = None
    coverage_error = ''
    if source_capture is not None:
        source_model = source_capture()
        original_readback = reopened_model(source_model, source)
        source_model_sha = digest(source_model)
        try:
            reconcile_source(originals, original_readback)
        except ValueError as error:
            coverage_error = str(error)
    else:
        coverage_error = '缺原图独立重开全量枚举。请提供与原图指纹绑定的 --source-model。'
    holds, holds_sha = registered_decisions(source_sha)
    if holds:
        supplied = evidence.get('pendingDecisions', [])
        evidence = dict(evidence, pendingDecisions=holds + [item for item in supplied if item not in holds])
    from p0_lineage import business_rows
    scope=evidence.get('_referenceGuard') or {}
    full=reopened_model(model_file,drawing)
    result=assess_p0(business_rows(originals,scope),business_rows(full,scope),evidence)
    result.update(fullSourceCount=len(originals),fullModelCount=len(full))
    if source_capture is not None:
        from dimension_readback import failures
        result['issues'].extend(failures(original_readback, '原图'))
    if coverage_error:
        result['issues'].append(dict(check='p0-source-coverage', object='原图', detail=coverage_error))
        result['verified'] = False
    evidence_sha = digest(evidence_path) if evidence_path else None
    if expected_evidence_sha and evidence_sha != expected_evidence_sha:
        raise ValueError('审图期间 P0 独立依据文件指纹发生变化')
    result.update(sourceSHA256=source_sha, drawingSHA256=digest(drawing), surveySHA256=digest(survey),
                  modelSHA256=digest(model_file), evidenceSHA256=evidence_sha, projectDecisionsSHA256=holds_sha)
    result.update(sourceWallReadbackSHA256=source_model_sha, originalObjectSetVerified=not coverage_error,
                  originalNativeWidthsComplete=all(r.get('wallLeft') is not None and r.get('wallRight') is not None
                  for r in originals if r.get('type') == 'TDbWall'))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='用归档读回复验 P0；所有输入按原生回执校验。')
    for argument in ('source', 'drawing', 'survey', 'model', 'evidence', 'output'):
        parser.add_argument(argument, type=Path)
    parser.add_argument('--source-model', type=Path)
    args = parser.parse_args()
    frozen_sha = digest(args.evidence)
    evidence = load_evidence(args.evidence, digest(args.source), frozen_sha)
    result = report(args.source, args.drawing, args.survey, args.model, evidence, args.evidence,
                    source_capture=(lambda: args.source_model) if args.source_model else None,
                    expected_evidence_sha=frozen_sha)
    write_new(args.output, result)
    print(json.dumps({'verified': result['verified'], 'issues': len(result['issues']),
                      'output': str(args.output)}, ensure_ascii=False))
    raise SystemExit(0 if result['verified'] else 2)
