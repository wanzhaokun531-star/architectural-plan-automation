"""Project-scoped native door label trials. The final paper audit remains authoritative."""
import math
import re

from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import LineString, box

from caption_clearance import face_offset
from plan_label_clearance import _scene, _line_boxes, _room_box
from plan_opening_clearance import parts


def _estimate(c, row, walls):
    a,b = c['endpoints']
    axis = int(abs(a[1]-b[1])>abs(a[0]-b[0]))
    cross = 1-axis
    if abs(a[cross]-b[cross])>.02 or c.get('side') not in (-1,1):
        return None
    mid = [(x+y)/2 for x,y in zip(a,b)]
    try:
        face = face_offset(dict(parts=list(parts(row.get('geometry') or {}))), walls,mid,axis,c['side'])
    except ValueError:
        return None
    height = c.get('modelHeight') or 250
    # Reserve extra space for the wide M. Readback supplies final SHX bounds.
    half = [height/2,height/2]
    half[axis] = .316*height*len(c['number'])
    mid[axis] += (c.get('approvedAlong') or {}).get('modelUnits',0)
    mid[cross] += c['side']*(face+120+height/2)
    rect = box(mid[0]-half[0],mid[1]-half[1],mid[0]+half[0],mid[1]+half[1])
    return rect,axis,abs(b[axis]-a[axis])


def _gap(rect, tree):
    nearest = tree.nearest(rect)
    return math.inf if nearest is None else rect.distance(tree.geometries[nearest])


def _trial(rect, axis, extent, objects, obstacles, clearance):
    # Centre must remain in its own opening. Search both directions in 5 mm increments.
    # A trial below paper clearance can be reported only as unresolved.
    best = None
    for offset in range(5, math.ceil(extent/2), 5):
        for sign in (-1,1):
            delta = sign*offset
            area = translate(rect,xoff=delta if axis==0 else 0,yoff=delta if axis==1 else 0)
            obstacle_gap = _gap(area, obstacles)
            text_gap = _gap(area, objects)
            if min(obstacle_gap,text_gap)<12:
                continue
            rank = (text_gap>=clearance, min(text_gap,obstacle_gap,clearance), -offset)
            if best is None or rank>best[0]:
                best = rank,delta,area,text_gap,obstacle_gap
        if best and best[0][0]:
            break
    return best


def trial_door_numbers(plan, basis, rows, decision, report):
    if not decision:
        return
    source = basis.get('sourceSHA256')
    if (not source or decision.get('sourceSHA256')!=source or decision.get('approved') is not True
            or not str(decision.get('authorization') or '').strip()):
        raise ValueError('门号局部试排须绑定本单原图和明确授权')
    walls = [r for r in rows if r.get('type')=='TDbWall']
    original = {r['handle']:r for r in rows}
    captions = {c['handle']:c for c in plan['captions']}
    target = {c['handle']:c for c in basis['captions']}
    facts = {r['handle']:r for r in report['openingFacts']}
    estimates = {}
    for h,c in captions.items():
        if h in original and c.get('number') and len(c.get('endpoints') or ())==2:
            spec = _estimate(c,original[h],walls)
            if spec:
                estimates[h] = spec
    scene = _scene(plan, rows, basis)
    obstacles = STRtree([*scene.geometries,*_line_boxes(plan),
                         *(LineString([line['a'],line['b']]) for line in plan.get('lines',())),
                         *(_room_box(r['center'],r['name']) for r in plan.get('rooms',()))])
    clearance = max(100.,100.*float(basis['constructionDepth'].get('minClearanceMM',1)))
    records = []
    used = set()
    for keys in decision.get('pairs',()):
        if (not isinstance(keys,list) or len(keys)!=2 or len(set(keys))!=2 or used.intersection(keys)
                or not all(h in captions and h in target for h in keys)):
            raise ValueError('门号试排必须逐对引用本单两个不同门扇，不能重复授权')
        used.update(keys)
        h,peer = keys
        record = dict(handles=keys, status='unchanged')
        records.append(record)
        if (captions[h].get('view')!=captions[peer].get('view')
                or not all(k in estimates and captions[k].get('kind')=='door'
                           and re.fullmatch(r'M\d{4}',captions[k]['number'])
                           and captions[k].get('side')==facts.get(k,{}).get('captionSide')
                           and captions[k].get('edgeClearanceMM')==120 and captions[k].get('modelHeight')==250
                           and not any(captions[k].get(key) for key in ('approvedAlong','collisionReview','collision'))
                           for k in keys)):
            record['reason']='缺少同图幅标准门号、原生弧线或居中基准'
            continue
        if estimates[h][0].intersection(estimates[peer][0]).area<=0:
            record['reason']='本单无估算重叠'
            continue
        candidates = []
        # Only one number in a pair may move; every other opening remains an obstacle.
        for key,other in (keys,keys[::-1]):
            objects = STRtree([v[0] for j,v in estimates.items() if j!=key])
            trial = _trial(*estimates[key],objects,obstacles,clearance)
            if trial:
                rank,delta,area,text_gap,obstacle_gap = trial
                candidates.append((rank,key,other,delta,area,text_gap,obstacle_gap))
        if not candidates:
            record['reason']='同侧沿墙未找到与障碍及相邻文字分离的位置'
            report['pending'].append('门号原位待核 '+'/'.join(keys))
            continue
        rank,key,other,delta,area,txt,geo = max(candidates,key=lambda v:v[0])
        record.update(selected=key, modelUnits=delta, status='trial' if rank[0] else 'pending-clearance',
                      projectedTextGapMM=round(txt,3), projectedSolidGapMM=round(geo,3),
                      minimumTextMM=clearance)
        if not rank[0]:
            report['pending'].append('门号已按本单授权同侧试排，纸面净距待核 '+key+' / '+other)
        move = dict(other=other, modelUnits=delta, forHandle=key, rootSourceSHA256=source,
                    reason='仅本项目相邻普通门号同侧试排。'+decision['authorization'])
        captions[key]['approvedAlong'] = target[key]['approvedAlong'] = move
        estimates[key] = (area,*estimates[key][1:])
    report['doorPairTrials'] = records
