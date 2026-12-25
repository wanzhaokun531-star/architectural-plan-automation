"""Same-side placement for explicitly authorized groups, based on current opening grips."""
import math
import re
from itertools import combinations
from copy import deepcopy

from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import LineString

from plan_door_pair_trial import _estimate, _gap
from plan_label_clearance import _scene, _line_boxes, _room_box


def _distance(a, b):
    return math.hypot(max(0, b[0]-a[2], a[0]-b[2]), max(0, b[1]-a[3], a[1]-b[3]))


def _candidates(shape, axis, span, fixed, obstacles, minimum):
    # Search on the existing 5 mm grid, retaining the centre within its own opening.
    for offset in range(0, math.ceil(span/2), 5):
        for delta in ((-offset,offset) if offset else (0,)):
            area = translate(shape, xoff=delta if axis==0 else 0, yoff=delta if axis==1 else 0)
            if _gap(area, obstacles)<15 or _gap(area, fixed)<minimum:
                continue
            yield delta, area.bounds


def _solve(specs, fixed, obstacles, minimum):
    """For an orthogonal three-door cluster solve the middle position and both neighbours together."""
    axes = [s[1] for s in specs]
    if len(set(axes))!=2 or len(axes)!=3:
        return
    center = next(i for i,t in enumerate(axes) if axes.count(t)==1)
    edges = [i for i in range(3) if i!=center]
    # The two parallel captions move along their axes. Only decouple them
    # when their transverse intervals *always* remain at least one gap apart.
    b,c = (specs[i][0].bounds for i in edges)
    k = axes[center]
    if max(b[k]-c[k+2],c[k]-b[k+2])<minimum:
        return
    choices = [list(_candidates(*s,fixed,obstacles,minimum)) for s in specs]
    if not all(choices):
        return
    best = None
    for delta, rect in choices[center]:
        neighbours = []
        for i in edges:
            options = [(_distance(rect,r),v) for v,r in choices[i]]
            clean = [(gap,v) for gap,v in options if gap>=15]
            if not clean:
                break
            neighbours.append(clean)
        if len(neighbours)!=2:
            continue
        attainable = [max(g for g,_ in opts) for opts in neighbours]
        least = min(minimum,*attainable)
        offsets = [0]*3
        offsets[center] = delta
        gaps = []
        for i,opts,limit in zip(edges,neighbours,attainable):
            target = minimum if limit>=minimum else least
            gap,shift = min(((g,v) for g,v in opts if g>=target-.001),
                            key=lambda o:(abs(o[1]),-o[0],o[1]))
            offsets[i] = shift
            gaps.append(gap)
        rank = (sum(g>=minimum for g in gaps),round(least,2),
                -sum(bool(v) for v in offsets),-sum(map(abs,offsets)))
        if best is None or rank>best[0]:
            best = rank, offsets, center, edges, gaps
    return best


def place_groups(plan,basis,rows,approval,report):
    if not approval:
        return
    sha = basis.get('sourceSHA256')
    if (not sha or approval.get('sourceSHA256')!=sha or approval.get('approved') is not True
            or not str(approval.get('authorization') or '').strip()):
        raise ValueError('联合门号试排须绑定本单原图和明确授权')
    original = {r['handle']:r for r in rows}
    caps = {c['handle']:c for c in plan['captions']}
    target = {c['handle']:c for c in basis['captions']}
    facts = {r['handle']:r for r in report['openingFacts']}
    walls = [r for r in rows if r.get('type')=='TDbWall']
    estimates = {}
    for h,c in caps.items():
        if h in original and c.get('number') and len(c.get('endpoints') or ())==2:
            spec = _estimate(c,original[h],walls)
            if spec:
                estimates[h] = spec
    scene = _scene(plan,rows,basis)
    obstacles = STRtree([*scene.geometries,*_line_boxes(plan),
        *(LineString([v['a'],v['b']]) for v in plan.get('lines',())),
        *(_room_box(v['center'],v['name']) for v in plan.get('rooms',()))])
    minimum = 100*max(1.,float(basis['constructionDepth'].get('minClearanceMM',1)))
    groups = report.setdefault('doorGroupTrials',[])
    used = set()
    for ids in approval.get('groups',()):
        if (not isinstance(ids,list) or len(ids)!=3 or len(set(ids))!=3 or used.intersection(ids)
                or not all(h in caps and h in target for h in ids)):
            raise ValueError('联合门号只接受本单不重复的三樘授权')
        used.update(ids)
        record = dict(handles=ids,status='unchanged')
        groups.append(record)
        def skip(reason):
            record['reason']=reason
            report['pending'].append('三门联合排布待核 '+' / '.join(ids)+' '+reason)
        if len({caps[h].get('view') for h in ids})!=1 or not all(
            h in estimates and caps[h].get('kind')=='door' and re.fullmatch(r'M\d{4}',caps[h]['number'])
            and caps[h]['side']==facts.get(h,{}).get('captionSide')
            and caps[h].get('edgeClearanceMM')==120 and caps[h].get('modelHeight')==250
            and not any(caps[h].get(k) for k in ('approvedAlong','collisionReview','collision'))
            for h in ids):
            skip('楼层、原生开启弧或标准居中条件不完整')
            continue
        specs = [estimates[h] for h in ids]
        if not any(a[0].intersection(b[0]).area>0 for a,b in combinations(specs,2)):
            record['reason']='原位未见字框相叠'
            continue
        fixed = STRtree([v[0] for h,v in estimates.items() if h not in ids])
        result = _solve(specs,fixed,obstacles,minimum)
        if not result:
            skip('同侧无法安全分离，保留原位')
            continue
        _,offsets,center,edges,gaps = result
        peer = min(edges,key=lambda i:specs[i][0].distance(specs[center][0]))
        for i,(h,shift) in enumerate(zip(ids,offsets)):
            if not shift:
                continue
            shape,axis,span = specs[i]
            estimates[h] = (translate(shape,xoff=shift if axis==0 else 0,yoff=shift if axis==1 else 0),axis,span)
            move = dict(other=ids[peer if i==center else center],forHandle=h,modelUnits=shift,
                        rootSourceSHA256=sha,reason=approval['authorization'])
            caps[h]['approvedAlong']=move
            target[h]['approvedAlong']=deepcopy(move)
        record.update(status='trial' if min(gaps)>=minimum else 'pending-clearance',
                      modelUnits=dict(zip(ids,offsets)),minimumMM=minimum,
                      pairs=[dict(handles=[ids[center],ids[i]],estimatedGapMM=round(g,3))
                             for i,g in zip(edges,gaps)])
        for pair,gap in zip(record['pairs'],gaps):
            if gap<minimum:
                report['pending'].append('三门试排已分离，纸面净距待核 '+' / '.join(pair['handles']))
