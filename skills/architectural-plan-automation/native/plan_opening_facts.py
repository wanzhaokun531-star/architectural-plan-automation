"""Current survey evidence for hinged leaves, exterior normals and offset partitions."""
import math
from collections import defaultdict

from shapely.geometry import LineString, Point

import p0_axes as axes
import p0_openings as openings


def _visible_arcs(node):
    if node.get('visibleForPlot') is False:
        return
    if node.get('type') == 'AcDbArc':
        yield node
    for child in node.get('children', ()):
        yield from _visible_arcs(child)


def swing(row):
    """Return a measured swing half-plane and hinge positions, never an inferred door grade."""
    spans = openings.opening_spans(row)
    if len(spans) != 1 or openings._kind(row) != 'door':
        return None
    span = spans[0]
    a,b = span.coords
    t = int(abs(b[1]-a[1]) > abs(b[0]-a[0]))
    k = 1-t
    if abs(b[k]-a[k])>.02 or span.length<1:
        return None
    mid = span.centroid.coords[0]
    arcs = list(_visible_arcs(row.get('geometry') or {}))
    if not 1 <= len(arcs) <= 2:
        return None
    signs, hinges = set(), []
    for arc in arcs:
        c = openings._xy(arc.get('center'))
        start = openings._xy(arc.get('a'))
        end = openings._xy(arc.get('b'))
        sweep,radius = arc.get('sweep'),arc.get('radius')
        if (not c or not start or not end or not isinstance(sweep,(float,int))
                or not isinstance(radius,(float,int)) or not .25*span.length <= radius <= span.length+.5
                or not .15 < abs(sweep) <= math.pi+.01):
            return None
        if (min(math.dist(c,a),math.dist(c,b)) > span.length*.12
                or min(abs(p[k]-mid[k]) for p in (start,end)) > span.length*.12
                or max(abs(math.dist(c,p)-radius) for p in (start,end)) > .5):
            return None
        angle = math.atan2(start[1]-c[1],start[0]-c[0])+sweep/2
        off = c[k]+radius*(math.cos(angle),math.sin(angle))[k]-mid[k]
        if abs(off)<.05*span.length:
            return None
        signs.add(1 if off>0 else -1)
        hinges.append(list(c))
    if len(signs)!=1 or (len(hinges)==2 and math.dist(*hinges)<span.length/2):
        return None
    sign = signs.pop()
    return dict(openingSide=sign, normal=[sign if j==k else 0 for j in (0,1)],
                hingePoints=hinges, captionSide=-sign)


def _parallel_runs(plan, rows):
    for i,line in enumerate(plan.get('lines', ())):
        if line.get('a') and line.get('b'):
            yield dict(handle='plan-line-'+str(i), vertices=[line['a'],line['b']])
    for r in rows:
        if str(r.get('layer','')).upper() not in ('A-DOTE','DOTE','AXIS','A-AXIS'):
            continue
        g = r.get('geometry') or {}
        if g.get('visibleForPlot') is False or g.get('closed'):
            continue
        points = g.get('vertices') or [g.get('a'),g.get('b')]
        for a,b in zip(points,points[1:]):
            if a and b:
                yield dict(handle=r['handle'],vertices=[a,b])


def _partition(wall, ends, left, right, runs, grid, dimensions, envelope):
    """No-axis needs positive interior evidence AND exclusion from the current axis network."""
    if not grid or not dimensions or not runs or envelope is None or envelope.is_empty:
        return False, '本层墙网、独立轴线或轴间尺寸不全'
    a,b = ends
    normal = axes._normal(a,b)
    k = int(abs(normal[1])>abs(normal[0]))
    if abs(a[k]-b[k])>.02 or wall.get('wallUsage')!='内墙':
        return False, '缺少正交内墙原生依据'
    if any(wall['handle'] in g.get('handles',()) for g in grid):
        return False, '承担本层定位，须核对轴号与测站绑定'
    aligned = list(axes._coincident_lines(runs, ends, normal, left, right))
    if aligned:
        return False, '墙厚内存在同向定位线 '+','.join(aligned)
    line = LineString(ends)
    for ratio in (.25,.5,.75):
        point = line.interpolate(ratio,normalized=True).coords[0]
        for d in (left+30, -right-30):
            if not envelope.contains(Point([p+d*n for p,n in zip(point,normal)])):
                return False, '实墙两面未同时落入本层围合'
    stations = [g['station'] for g in grid if g['direction']=='xy'[k]]
    measuring = [p[k] for d in dimensions if d['orientation']==('horizontal','vertical')[k]
                 for p in d.get('points', ())]
    if not stations or not measuring:
        return False, '该向缺少有效轴位或连续定位尺寸'
    for coord in stations+measuring:
        offset = (coord-a[k])*normal[k]
        if -right-axes.TOL_MM <= offset <= left+axes.TOL_MM:
            return False, '墙带内有同向轴位或测站'
    return True, '原生内墙，两侧在围合内，未承担本层轴网、独立轴线或轴间测站定位'


def _interior_number(row, info, doors):
    """O01/O02. Only ordinary, whole-hundred openings with native LIST dimensions."""
    if info.get('side')!='interior' or not info.get('interiorSpace'):
        return None
    kind = info['kind']
    if kind not in ('door','window') or info.get('doorType') not in ('','ordinary'):
        return None
    h = row['handle']
    if h in doors and openings._door_evidence(doors,h)!='ordinary':
        return None
    dims = row.get('sourceListDimensions') or {}
    spans = openings.opening_spans(row)
    values = [dims.get('openingWidth'),dims.get('openingHeight')]
    if (len(spans)!=1 or any(type(v) not in (int,float) or not 100<=v<=9900 or v%100
                             for v in values) or abs(spans[0].length-values[0])>.5):
        return None
    return openings.expected_prefix(kind,'interior')+''.join(f'{int(v/100):02d}' for v in values)


def exterior_swing(info,observed):
    if not observed or info.get('side')!='exterior' or info.get('kind')!='door':return
    normal=info.get('exteriorNormal')
    if not normal:return
    dot=sum(x*y for x,y in zip(normal,observed['normal']))
    if abs(dot)<.99:return
    return ('单扇' if len(observed['hingePoints'])==1 else '双扇')+('外开' if dot>0 else '内开')


def derive_facts(plan, basis, rows, evidence, report):
    mapped,conflicts = openings.build_wall_floor_map(basis.get('wallHeights'))
    by_handle = {r['handle']:r for r in rows}
    local = defaultdict(list)
    for row in rows:
        level = mapped.get(row['handle'])
        if level is not None:
            local[level].append(row)
    tagged = [dict(r,floor=mapped[r['handle']]) if r['handle'] in mapped else r for r in rows]
    source = openings.inventory(tagged, evidence.get('openings') or {})
    from daily_quality import scenarios
    inferred,trace=scenarios(rows,{} if conflicts else mapped,evidence.get('openings') or {},evidence.get('confirmedComponents'))
    report['openingScenarios']=trace
    for h,info in inferred.items():
        if h in source and source[h]['side']=='unknown' and source[h]['kind']==info['kind']:
            source[h]=dict(info,floor=source[h].get('floor'))
    doors = (evidence.get('openings') or {}).get('doors') or {}
    captions = {c['handle']:c for c in plan.get('captions',())}
    references = {c['handle']:c for c in basis.get('captions',())}
    facts = []
    for h,info in source.items():
        r = by_handle[h]
        observed = swing(r)
        entry = dict(handle=h, floor=info.get('floor'), kind=info['kind'], hostSide=info['side'])
        if info.get('interiorSpace'):
            entry.update(interiorSpace=info['interiorSpace'],spaceNormal=info['spaceNormal'])
            cap,ref = captions.get(h),references.get(h)
            number = _interior_number(r,info,doors)
            views = [i for i,v in enumerate(report.get('views',()),1)
                     if str(v['floor'])==str(info.get('floor'))]
            if (cap and ref and number and len(views)==1 and cap.get('kind')==ref.get('kind')==info['kind']
                    and not any((cap.get('number'),ref.get('number'),cap.get('sourceNumber')))
                    and all(not c.get('view') or c['view']==views[0] for c in (cap,ref))):
                for c in (cap,ref):
                    c.update(number=number,view=views[0])
                cap['newNumber'] = True
                entry.update(derivedNumber=number,sourceListDimensions=r['sourceListDimensions'])
        if info.get('exteriorNormal'):
            entry['exteriorNormal'] = info['exteriorNormal']
        if observed:
            entry.update(observed)
            direction=exterior_swing(info,observed)
            if direction:
                entry['exteriorSwing']=direction
                cap=captions.get(h) or {}
                if str(cap.get('number') or '').startswith('M') and doors.get(h,{}).get('basis')!='user-confirmed':
                    entry['trialNumber']=cap['number']
                    for target in (cap,references.get(h)):
                        if target:target['needsConfirmation']=True
        elif info['kind']=='door':
            entry['note'] = '无可唯一归属的开启弧，不推定开向'
        facts.append(entry)
    report['openingFacts'] = facts
    table = evidence.setdefault('offsetWallAxes', [])
    registry = {item['wallHandle']:item for item in table if item.get('wallHandle')}
    runs = list(_parallel_runs(plan, rows))
    envelopes = {}
    findings = []
    for hint in axes.intake_hints(rows):
        h = hint['wallHandle']
        r,level = by_handle[h],mapped.get(h)
        fact = registry.get(h,{})
        entry = dict(hint, floor=level)
        findings.append(entry)
        if fact.get('use') or any(fact.get(k) for k in ('axisLineHandles','labelHandles','stationRefs','control','commonAxis','sourceToModel')):
            entry.update(status='retained', use=fact.get('use'))
            continue
        left,right = hint['leftMM'],hint['rightMM']
        if conflicts or not level or hint['evidence']!='native' or not axes._ends(r):
            entry.update(status='pending', reason='缺少本层唯一原生基线和左右宽')
            continue
        if level not in envelopes:
            envelopes[level] = openings._external_boundaries(local[level],{})[1]
        grid = [g for g in report.get('axisSources',()) if str(g['floor'])==level]
        dims = [d for d in plan.get('dimensions',()) if str(d.get('floor'))==level and d.get('role')=='axes']
        ok,reason = _partition(r,axes._ends(r),left,right,runs,grid,dims,envelopes[level])
        entry.update(status='derived' if ok else 'pending', signedCentreMM=(left-right)/2, reason=reason)
        if not ok:
            continue
        entry.update(use='no-axis',axisRole='保留原生偏心基线的局部隔墙')
        if h not in registry:
            table.append(fact)
        fact.update(hint, floor=level, use='no-axis', axisRole=entry['axisRole'],
                    basis='source-dwg', source=f'天正墙 {h}，左 {left:g} 右 {right:g} mm。{reason}',
                    rootSourceSHA256=basis['sourceSHA256'])
    report['offsetWalls'] = findings
