"""Read-only validation of the two CAD jobs. No drawing generation or publication."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation'
sys.path.insert(0, str(SKILL / 'native'))
from plan_runtime_identity import read, digest
from source_requirements import check_native_types, verify_bundle
from plan_outer_dims_deriver import verify_drawing_outer_dims_independently
from rule_observations import repair_and_generation


def require(ok, message):
    if not ok:
        raise ValueError(message)


def capture(directory, drawing):
    meta = read(directory / 'result.json')
    require(meta['sourceSHA256'] == digest(drawing), f'Wrong revision {drawing}')
    for name, sha in meta['products'].items():
        require(digest(directory / name) == sha, f'Changed CAD output {name}')
    return meta


def inspect(directory, source):
    review = read(directory / 'review.json')
    path = Path(review['drawing'])
    require(digest(path) == review['drawingSHA256'], 'Replaced drawing')
    require(review['sourceSHA256'] == source['sourceSHA256'], 'Different original')
    capture(directory / 'read-0', path)
    plots = capture(directory / 'plots', path)
    rows = [json.loads(line) for line in (directory / 'read-0/model.jsonl').read_text(
        encoding='utf-8-sig').splitlines() if line.strip()]
    basis = read(directory / 'source-basis.json')
    result = verify_drawing_outer_dims_independently(source['objects'], rows,
        declared_dimensions=basis['dimensions'], outdoor_steps=basis['constructionDepth'].get('outdoorSteps', []))
    issues = result['issues'] + check_native_types(rows, basis)
    return dict(drawing=str(path), sha=digest(path), sheets=plots['layouts'],
        checks=Counter(i['check'] for i in issues), issues=issues, types=Counter(r['type'] for r in rows),
        releaseState=review['releaseState'], reviewIssues=Counter(i['check'] for i in review['issues']),
        resources=plots['resources'], products=plots['products']), {r['handle']:r for r in rows}


def measurements(chains, model, written):
    rows = []
    for ch in chains:
        key = ch['key']
        h = written[key]
        entity = model[h]
        require(entity['type'] == 'TDbDimension2', 'Wrong dimension type ' + h)
        axis = int(ch['orientation'] != 'horizontal')
        points = [p[axis] for p in ch['points']]
        actual = [p[axis] for p in entity['grips'][2:len(points)+2]]
        values = entity['dimensionValues']
        require(len(actual) == len(points) == len(values)+1 and
                all(abs(a-b) <= .05 for a,b in zip(points,actual)) and
                all(abs(abs(a-b)-v) <= 1 for a,b,v in zip(actual,actual[1:],values)), 'Station mismatch ' + key)
        rows.append(dict(key=key, handle=h, stations=actual, values=values))
    require(len({r['handle'] for r in rows}) == len(rows) > 0, 'Missing or duplicate dimensions')
    return rows


def translated_sample(source, bundle):
    from copy import deepcopy
    from plan_outer_dims_profile import derive_outer_three_tier_spec
    from source_requirements import side_inventory
    offset = (41027.25,-85100.5)

    def relocate(obj):
        if isinstance(obj,dict):
            return {k:relocate(v) for k,v in obj.items()}
        if isinstance(obj,list):
            if 2 <= len(obj) <= 3 and all(type(x) in (int,float) for x in obj):
                return [obj[0]+offset[0],obj[1]+offset[1],*obj[2:]]
            return [relocate(x) for x in obj]
        return obj

    def normalized(rows, level, shift):
        spec = derive_outer_three_tier_spec(rows,floor_label=level)
        result = {}
        for chain in spec['dimensions']:
            axis = int(chain['side'] in ('west','east'))
            result[chain['side'],chain['tier']] = [round(p[axis]-shift[axis],3) for p in chain['points']]
        for side in ('west','north','east','south'):
            axis = int(side in ('west','east'))
            facts = side_inventory(rows,side)
            result[side,'shared'] = sorted(round(p-shift[axis],3) for p in facts['shared'])
            result[side,'opposite'] = sorted(round(x['coord']-shift[axis],3) for x in facts['oppositeColumns'])
        return result

    counts = {}
    for level,sheet in read(bundle/'source-expectations.json')['floors'].items():
        rows = [r for r in source['objects'] if r['handle'] in sheet['objects']]
        moved = []
        for i,r in enumerate(rows):
            other = deepcopy(r)
            other['handle'] = f'{100000+i:X}'
            for key in ('geometry','bounds','wallStart','wallEnd','grips'):
                if key in r:
                    other[key] = relocate(r[key])
            moved.append(other)
        original = normalized(rows,level,(0,0))
        require(original and original==normalized(moved,level,offset),'Translation or handle dependent '+level)
        counts[level] = dict(objects=len(rows),chains=sum(isinstance(t,int) for s,t in original))
    return dict(offset=offset,perFloor=counts)


def tamper_test(bundle, basis, plan):
    from copy import deepcopy
    from tempfile import TemporaryDirectory
    from plan_runtime_identity import registered_files
    with TemporaryDirectory() as tmp:
        profile = read(SKILL/'assets/release-locks/default.json')
        profile['files']['assets/annotation-template/平面标注.dwg'] = '0'*64
        test = Path(tmp)/'altered.json'
        test.write_text(json.dumps(profile),encoding='utf8')
        try:
            registered_files(SKILL,test,'模板反例')
        except ValueError as err:
            require('平面标注.dwg' in str(err),str(err))
        else:
            raise ValueError('Stale template accepted')
    a,b = deepcopy(plan),deepcopy(basis)
    for obj in (a,b):
        obj['dimensions'][0]['points'][0][0] += 7
    try:
        verify_bundle(a,b,bundle,SKILL)
    except ValueError as err:
        return dict(templateRejected=True,pairedOverrideRejected=str(err))
    raise ValueError('Identical unaudited override accepted')


def main():
    parser = argparse.ArgumentParser()
    for name in ('bundle','prior','audit','other','report'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--diagnostic', action='append', type=Path, default=[])
    args = parser.parse_args()
    basis = read(args.bundle / 'review-basis.json')
    plan = read(args.bundle / 'plan.json')
    require(verify_bundle(plan,basis,args.bundle,SKILL), 'No ledger')
    source = read(Path(basis['sourceSurvey']))
    source['sourceSHA256'] = basis['sourceSHA256']
    prior,_ = inspect(args.prior, source)
    current,model = inspect(args.audit, source)
    require(basis == read(args.audit / 'source-basis.json'), 'Different basis')
    other = Path(read(args.other / 'review.json')['drawing'])
    try:
        capture(args.prior / 'read-0',other)
    except ValueError as e:
        require('Wrong revision' in str(e), str(e))
    else:
        raise ValueError('Wrong revision accepted')
    _,generation,writer = repair_and_generation(Path(current['drawing']))
    observed = read(args.audit / 'rule-observations.json')
    require(generation and observed['generationObserved'] and observed['drawingSHA256']==current['sha'],
            'Missing generation trace')
    dims = measurements(plan['dimensions'],model,read(writer / 'written.json'))
    require(set(generation['objects']['dimensions']) == {r['handle'] for r in dims},'Dimension ledger incomplete')
    template = digest(SKILL/'assets/annotation-template/平面标注.dwg')
    require(read(writer/'receipt.json')['resourceSHA256']['平面标注.dwg']==template, 'Wrong template')
    previews = []
    for index in args.diagnostic:
        info = read(index)
        require(not info['verified'] and not info['publishable'] and info['issues'] and
                digest(info['pdf']) == info['pdfSHA256'] and
                info['drawingSHA256'] == digest(index.parent.parent/'repair/candidate.dwg'), 'Unsafe preview')
        previews.append(info)
    report = dict(translation=translated_sample(source,args.bundle), tamper=tamper_test(args.bundle,basis,plan),source=basis['sourceSHA256'],prior=prior,current=current,dimensions=dims,
        template=template, otherRevisionRejected=digest(other), diagnostics=previews,
        rules=observed['statuses'], operation=observed['records']['D30'].get('nativeOperation'))
    with args.report.open('x',encoding='utf-8') as out:
        json.dump(report,out,indent=2,ensure_ascii=False)
    print(prior['checks'],current['checks'],current['releaseState'],len(dims),len(previews))


if __name__ == '__main__':
    main()
