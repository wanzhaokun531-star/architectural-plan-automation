"""Pair neighbouring storeys on registered facades, using only feasible AC assemblies."""
import math
from collections import defaultdict
from itertools import pairwise

from ac_placement import conflict
from p2_ac_review import floor_id


def _origins(raw):
    result = {}
    if not isinstance(raw,dict):
        return result
    for key, xy in raw.items():
        floor = floor_id({'floor': key})
        if (floor and floor.isdecimal() and isinstance(xy, (list, tuple)) and len(xy) == 2
                and all(type(n) in (int, float) and math.isfinite(n) for n in xy)):
            result[floor] = xy
    return result


def local(center, origin, scale):
    return [(center.x-origin[0])*scale, (center.y-origin[1])*scale]


def _normal(opt):
    x,y = opt.choice['normal']
    length = math.hypot(x,y)
    return (x/length,y/length)


def _face(opt, origins, scale, spans):
    """Use wall plane and along-wall extent, never room strings or sheet proximity."""
    n = _normal(opt)
    tangent = (-n[1],n[0])
    origin = origins[opt.floor]
    def project(p, direction):
        return sum((u-v)*d for u,v,d in zip(p, origin, direction))*scale
    hole = opt.choice['hole']
    limits = [project(p,tangent) for p in opt.frame.exterior.coords]
    for segment in spans:
        if segment.get('excluded') or segment['wall'] != opt.choice['wall']:
            continue
        if math.dist(segment['normal'],n) > 1e-6:
            continue
        axis = 1 if abs(n[0]) > .999999 else 0
        lo,hi = segment['interval']
        if lo <= hole[axis] <= hi:
            limits = [(a-origin[axis])*tangent[axis]*scale for a in (lo,hi)]
            break
    return n,project(hole,n),min(limits),max(limits)


def _pair(low, high, faces, candidates, center):
    if not low or not high:
        return []
    from scipy.optimize import linear_sum_assignment
    scores = []
    for i in low:
        row = []
        n,plane,left,right = faces[i]
        for j in high:
            m,offset,lo,hi = faces[j]
            overlap = min(right,hi)-max(left,lo)
            if math.dist(n,m)>1e-6 or abs(plane-offset)>.05 or overlap<=.05:
                row.append(0.)
                continue
            gap = min(math.dist(center(a),center(b)) for a in candidates[i] for b in candidates[j])
            # First seek a one-to-one match, then prefer common centers and longer overlaps.
            size = min(len(low),len(high))+1
            row.append(size**2 + size*int(gap<=.05) + overlap/(max(right,hi)-min(left,lo)))
        scores.append(row)
    a,b = linear_sum_assignment(scores, maximize=True)
    return [(low[i],high[j]) for i,j in zip(a,b) if scores[i][j]>0]


def _chain_best(chain, candidates, baseline, center):
    # Adjacent links form a path. Allow both levels to move, but never two
    # units on one floor. Ties preserve the already validated placement.
    states = [(None,(0,0.,0),[])]
    for i in chain:
        next_states = []
        for value in candidates[i]:
            def advance(state):
                last,score,path = state
                gap = math.dist(center(last),center(value)) if last else 0.
                cost = (score[0]+int(gap>.05),score[1]+round(gap,4),
                        score[2]+int(value is not baseline[i]))
                return value,cost,path+[value]
            next_states.append(min(map(advance,states),key=lambda row:row[1]))
        states = next_states
    return min(states,key=lambda row:row[1])[2]


def align(chosen, groups, project, scale, threshold, report, traces=(), *, freeze=False):
    """Keep the established facade rank. Do not create substitute holes or device geometry."""
    origins = _origins(project.get('floorOrigins'))
    levels = defaultdict(list)
    selected = {o.system:o for o in chosen}
    spans = {r['index']:r.get('walls',[]) for r in traces}
    rejected = {r['index']:r.get('rejected',{}) for r in traces}
    fixed = set()
    faces, candidates = {}, {}
    info = dict(pairs=[],unpaired=[])
    report['verticalAlignment'] = info
    if len({o.floor for o in chosen}) < 2:
        info['status']='单层可用机位'
        return chosen
    for opts in groups:
        i = opts[0].system
        opt = selected[i]
        if opt.floor not in origins:
            info['unpaired'].append(dict(slot=opt.slot,reason='缺少可核对的楼层共同原点或层序'))
            continue
        system = project['systems'][i]
        slot = project['slots'][opt.slot]
        locked = (freeze or opt.rank==0 or system.get('confirmed') or system.get('locked')
                  or system.get('autoPlace') is False or any(slot.get(k) for k in
                  ('confirmed','locked','host','reuseBlock')))
        candidates[i] = [opt]
        if locked:
            fixed.add(i)
        else:
            for other in opts:
                if (other is opt or other.rank!=opt.rank or other.floor!=opt.floor
                        or other.choice['wall']!=opt.choice['wall']
                        or math.dist(_normal(other),_normal(opt))>1e-6):
                    continue
                if not any(conflict(other,x,scale,threshold) for j,x in selected.items() if j!=i):
                    candidates[i].append(other)
        levels[int(opt.floor)].append(i)
        face = _face(opt,origins,scale,spans.get(i,[]))
        if not spans.get(i):
            # Explicit candidate lists can describe both ends of a room wall.
            extents = [_face(c,origins,scale,[]) for c in candidates[i]]
            face = (*face[:2],min(x[2] for x in extents),max(x[3] for x in extents))
        faces[i] = face
    def center(opt):
        return local(opt.frame.centroid,origins[opt.floor],scale)
    links = {}
    for k in sorted(levels):
        links.update(_pair(levels[k],levels.get(k+1),faces,candidates,center))
    heads = set(links)-set(links.values())
    for head in sorted(heads):
        chain = [head]
        while chain[-1] in links:
            chain.append(links[chain[-1]])
        safe = {i:[c for c in candidates[i] if not any(
            conflict(c,other,scale,threshold) for j,other in selected.items() if j!=i)]
            for i in chain}
        best = _chain_best(chain,safe,selected,center)
        for idx,(i,j) in enumerate(pairwise(chain)):
            old_gap = math.dist(center(selected[i]),center(selected[j]))
            lo,hi = best[idx:idx+2]
            gap = math.dist(center(lo),center(hi))
            info['pairs'].append(dict(lower=lo.slot,upper=hi.slot,
                floors=[lo.floor,hi.floor],beforeMM=round(old_gap,4),offsetMM=round(gap,4),
                centersMM=[center(lo),center(hi)],aligned=gap<=.05,
                reason='中心同位' if gap<=.05 else '在同墙可行候选和锁定条件下仍有偏差',
                candidateCounts=[len(safe[i]),len(safe[j])],
                rooms=[[r.get('name') for r in project['systems'][t].get('rooms',())] for t in (i,j)],
                walls=[lo.choice['wall'],hi.choice['wall']],fixed=[t in fixed for t in (i,j)],
                rejected=[rejected.get(t,{}) for t in (i,j)] if gap>.05 else []))
        selected.update(zip(chain,best))
    for i in sorted(faces.keys()-set(links)-set(links.values())):
        info['unpaired'].append(dict(slot=selected[i].slot,reason='相邻层无唯一可配的同向同墙面机位'))
    info['status']='已比选' if links else '缺少可配对机位'
    return [selected[o.system] for o in chosen]


def readback(plan, measured, frames, project, scale, errors):
    """Check against actual closed AC frames in the independently reopened drawing."""
    actual = {r['slot']:frames[r['block']] for r in measured
              if r.get('slot') and r.get('block') in frames}
    origins = _origins(project.get('floorOrigins'))
    rows = []
    for pair in plan.get('pairs',[]):
        try:
            keys = [pair['lower'],pair['upper']]
            centers = [local(actual[k].centroid,origins[level],scale)
                       for k,level in zip(keys,pair['floors'],strict=True)]
            delta = math.dist(*centers)
            if (not math.isfinite(delta) or
                    any(math.dist(a,b)>.05 for a,b in zip(centers,pair['centersMM'],strict=True))
                    or abs(delta-pair['offsetMM'])>.05 or (pair['aligned'] and delta>.05)):
                errors.append('跨层外机中心与已选位置不符 '+str(keys))
            rows.append(dict(pair,measuredCentersMM=centers,measuredOffsetMM=round(delta,4)))
        except (KeyError,ValueError,TypeError) as exc:
            errors.append('跨层外机缺少重开对应对象或基准 '+str(exc))
    return dict(plan,pairs=rows)
