"""Independent source inventory and immutable assembly references. No CAD writes."""
import hashlib
import json
import math
from pathlib import Path

from plan_runtime_identity import digest, read, release_files


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(',', ':')).encode()).hexdigest().upper()


def common_stations(stations, openings):
    """Only split solid intervening piers. An axis inside a window is not a jamb."""
    spans = [sorted(r['coords']) for r in openings]
    return sorted(set(float(x) for x in stations
                      if any(b < x-.05 for a,b in spans) and any(a > x+.05 for a,b in spans)
                      and not any(a-.05 <= x <= b+.05 for a,b in spans)))


def side_inventory(rows, side):
    """Derive evidence directly from source walls, not the generated dimension list."""
    from plan_outer_dims_profile import (_extract_orthogonal_walls, _structural_columns,
                                         _facade_opening_records_for_side)
    walls = _extract_orthogonal_walls(rows)
    if not walls:
        return dict(supports=[], oppositeColumns=[], openings=[], shared=[])
    env = {d+'min': min(w[d+'0'] for w in walls) for d in 'xy'}
    env.update({d+'max': max(w[d+'1'] for w in walls) for d in 'xy'})
    along, normal, direction = ('x','y','V') if side in ('north','south') else ('y','x','H')
    upper = side in ('north','east')
    edge = env[normal+('max' if upper else 'min')]
    far = env[normal+('min' if upper else 'max')]
    supports = []
    aligned = []
    for wall in walls:
        if wall['orient'] != direction:
            continue
        x = wall['c'+along]
        aligned.append(x)
        if (abs(wall[normal+str(int(upper))]-edge) <= 1.0 and
                wall['length'] >= 1200 and (wall['totalWidth'] or 200) >= 180):
            supports.append(dict(coord=x, handle=wall['handle']))
    cols = [(h,x,y) if along=='x' else (h,y,x) for h,x,y in _structural_columns(rows)]
    opposite = []
    for h,x,y in cols:
        if (y-far)*(edge-far) >= 0:
            continue
        if any(abs(v-x)<=1 for v in aligned) or any(
                abs(u-x)<=1 and abs(v-edge) < abs(v-far) for _,u,v in cols):
            continue
        opposite.append(dict(coord=x, handle=h))
    openings = _facade_opening_records_for_side(rows, side=side, env=env)
    shared = common_stations([r['coord'] for r in supports], openings)
    return dict(supports=supports, oppositeColumns=opposite, openings=openings, shared=shared)


def compare_side(facts, side, axial, opening, projected=()):
    issues = []
    def add(code, chain, msg):
        issues.append(dict(check=code, object=chain['handle'], detail=f"{side} {chain['handle']} {msg}"))
    for chain in (axial,opening):
        if not chain:
            continue
        xs = chain['stations']
        if len(xs)<2 or not (all(a<b for a,b in zip(xs,xs[1:])) or all(a>b for a,b in zip(xs,xs[1:]))):
            add('D30-station-order',chain,'测站缺失、重复或错序')
    if axial:
        for r in facts['oppositeColumns']:
            x = r['coord']
            if any(abs(x-p)<=1 for p in axial['stations']) and not any(abs(x-p)<=1 for p in projected):
                add('D03-opposite-column',axial,f"测站 {x:g} 只对应对侧外挑柱 {r['handle']}，缺本侧支承")
    if opening and opening['stations']:
        xs = opening['stations']
        for x in facts['shared']:
            if min(xs)<x<max(xs) and not any(abs(x-p)<=.05 for p in xs):
                add('D24-common-axis',opening,f"墙段缺有效共用轴测站 {x:g}")
    return issues


def inventory(source_sha, survey_path, by_floor, decisions, runtime):
    sheets = {}
    for level, rows in by_floor.items():
        sheets[str(level)] = dict(objects={r['handle']:r['type'] for r in rows},
                                   sides={s:side_inventory(rows,s) for s in ('north','south','east','west')})
    return dict(contract='plan.source-expectations.v1', sourceSHA256=source_sha,
                surveySHA256=digest(survey_path), decisionsSHA256=fingerprint(decisions),
                runtimeSHA256=fingerprint(release_files(runtime)), floors=sheets)


def verify_bundle(plan, basis, directory, runtime):
    root = Path(directory)
    ledger = root/'source-expectations.json'
    keys = [x.get('sourceExpectationsSHA256') for x in (basis,plan) if x is not None]
    if not any(keys) and not ledger.exists():
        return False  # historical inputs are checked against reopened geometry, never upgraded
    if not ledger.is_file() or any(v!=digest(ledger) for v in keys):
        raise ValueError('源图应有清单缺失或装配指纹改变')
    record = read(root/'assembly-receipt.json')
    expected = read(ledger)
    if (expected['sourceSHA256']!=basis['sourceSHA256'] or
            expected['surveySHA256']!=digest(basis['sourceSurvey']) or
            record.get('sourceExpectationsSHA256')!=digest(ledger) or
            fingerprint(read(root/'source-decisions.json'))!=expected['decisionsSHA256'] or
            fingerprint(release_files(runtime))!=expected['runtimeSHA256'] or
            record['reviewBasisSHA256']!=digest(root/'review-basis.json') or
            read(root/'review-basis.json')!=basis or
            record['planSHA256']!=digest(root/'plan.json') or
            (record.get('p0EvidenceSHA256') and record['p0EvidenceSHA256']!=digest(root/'p0-evidence.json')) or
            (plan is not None and read(root/'plan.json')!=plan)):
        raise ValueError('原图、调查、采用依据、程序或装配结果已变动，须重新装配')
    if 'sourcePolicy' in read(root/'source-decisions.json'):
        for obj in (basis, read(root/'plan.json')):
            check_stations(expected, obj.get('dimensions',[]))
    return True


def check_stations(expected, dimensions):
    # Projecting a column across sides requires separate design evidence. Source-only mode has none.
    for level, sheet in expected['floors'].items():
        for side, facts in sheet['sides'].items():
            groups = {}
            dim = int(side in ('east','west'))
            for row in dimensions:
                if str(row.get('floor'))!=level or row.get('side')!=side or row.get('tier') not in (1,2):
                    continue
                tier = row['tier']
                if tier in groups:
                    raise ValueError(f'{level}层 {side} D30 重复尺寸链 {row["key"]}')
                groups[tier] = dict(handle=row['key'], stations=[p[dim] for p in row['points']])
            if expected.get('grid'):
                frozen=expected['grid']['levels'][level]['sides'][side]
                for tier,key in ((1,'opening'),(2,'axes'),(3,'total')):
                    hits=[d for d in dimensions if d.get('side')==side and str(d.get('floor'))==level
                          and d.get('tier')==tier]
                    actual=[p[dim] for p in hits[0]['points']] if len(hits)==1 else []
                    if actual!=frozen[key]:
                        raise ValueError(f'{level}层 {side} {key} 测站与原图清单不一致')
            conflicts = compare_side(facts, side, groups.get(2), groups.get(1))
            if facts['shared'] and not groups.get(1):
                raise ValueError(f'{level}层 {side} D24 缺洞口尺寸链')
            if groups.get(1) and not groups.get(2):
                raise ValueError(f'{level}层 {side} D03 缺轴间尺寸链')
            if conflicts:
                raise ValueError(f'{level}层 ' + ' / '.join(x['check']+' '+x['detail'] for x in conflicts))


def check_native_types(rows, basis):
    """Never accept a title-shaped block or a dimension block as a native entity."""
    issues = []
    by_handle = {r.get('handle'):r for r in rows}
    for sheet in ((basis.get('constructionDepth') or {}).get('titleAndArea') or {}).get('sheets',[]):
        h = sheet.get('titleSourceHandle')
        if sheet.get('insertTitleGroup'):
            from native_title import inserted_title
            if h in by_handle or not inserted_title(sheet,rows):
                issues.append(dict(check='P01-native-title',object=h,detail='图名未唯一替换为本幅的天正图名'))
        elif h and by_handle.get(h,{}).get('type') != 'TDbDrawingName':
            issues.append(dict(check='P01-native-title',object=h,detail=f"{sheet.get('layout')} 图名 {h} 缺失或非原生"))
    for row in rows:
        if (row.get('type'),row.get('layer')) in [('AcDbLine','A-DOTE'),('AcDbPolyline','Defpoints')] and row.get('linetypeScale')!=1:
            issues.append(dict(check='Y03-object-scale',object=row['handle'],
                               detail=f"轴线 {row['handle']} 实体线型比例 {row.get('linetypeScale')}，应为 1"))
    return issues
