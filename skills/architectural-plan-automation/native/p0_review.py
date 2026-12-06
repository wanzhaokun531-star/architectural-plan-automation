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
    explicit = basis.get('sourceSurvey')
    if explicit:
        return (Path(basis_path).parent / explicit).resolve(strict=True)
    roots = (Path(basis_path).parent, Path(source).parent / 'intake', Path(source).parent.parent / 'intake')
    for root in roots:
        for candidate in sorted(root.glob('survey-*/survey.json')):
            receipt = candidate.parent / 'receipt.json'
            if receipt.is_file() and read(receipt).get('sourceSHA256') == basis['sourceSHA256']:
                return candidate
    # Old projects may have no archived survey. Acquire one before the review host takes the mutex.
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
        if 'recordFile' in adoption or 'recordSHA256' in adoption:
            record = (Path(path).parent / adoption.get('recordFile', '')).resolve()
            if not record.is_file() or digest(record) != adoption.get('recordSHA256'):
                raise ValueError('卫生间排风采用记录与所附文件指纹不符')
            adoption['recordFile'] = str(record)
    return evidence


def from_basis(basis, basis_path):
    ref = basis.get('p0Evidence')
    if ref is None:
        return {}, None
    path = (Path(basis_path).parent / ref['path']).resolve(strict=True)
    if not ref.get('sha256'):
        raise ValueError('P0 独立依据缺少冻结指纹')
    return load_evidence(path, basis['sourceSHA256'], ref['sha256']), path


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
        keys = [(r['type'], r['handle']) for r in rows]
        if len(keys) != len(set(keys)):
            raise ValueError('原图对象清单存在重复句柄')
        return dict(zip(keys, rows))
    survey, native = index(originals), index(native_rows)
    if survey.keys() != native.keys():
        differences = sorted(survey.keys() ^ native.keys())
        raise ValueError(f'原图体检与独立重开枚举不齐，共 {len(differences)} 项：{differences[:10]}')
    for key, wall in survey.items():
        if key[0] == 'TDbWall':
            actual = native[key]
            if any(actual.get(field) is None for field in ('wallLeft', 'wallRight')):
                raise ValueError(f'原墙 {key[1]} 缺原生左右宽读回')
            for field in ('wallStart', 'wallEnd', 'wallLeft', 'wallRight'):
                if field in actual:
                    wall[field] = actual[field]


def assess_p0(originals, model, evidence):
    import p0_axes
    import p0_datums
    import p0_holes
    import p0_openings
    from p1_room_review import audit as audit_bathrooms
    from p1_hole_regions import complete
    issues = []
    for decision in evidence.get('pendingDecisions', ()):
        if not isinstance(decision, dict) or not decision.get('object') or not decision.get('question'):
            raise ValueError('待确认设计决定须注明对象或区域及待确认内容')
        issues.append(dict(check='p0-design-decision-pending', object=str(decision['object']),
                           detail=str(decision['question'])))
    bathrooms = audit_bathrooms(originals, model, evidence)
    pd1_targets = {}
    hole_basis, coverage = complete(evidence, bathrooms, originals, pd1_targets=pd1_targets)
    issues.extend(coverage)
    issues.extend(p0_holes.check(originals, model, hole_basis, pd1_targets=pd1_targets))
    for checker, inputs in ((p0_openings, evidence.get('openings', {})),
                            (p0_datums, evidence), (p0_axes, evidence)):
        issues.extend(checker.check(originals, model, inputs))
    issues.extend(bathrooms['issues'])
    return dict(contract='plan.independent-quality.v1', verified=not issues, bathroomTopology=bathrooms,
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
    result = assess_p0(originals, reopened_model(model_file, drawing), evidence)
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
