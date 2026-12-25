"""Stair-side comparison. Coordinates are drawing units, elevations are millimetres."""
from collections import defaultdict
from math import cos, radians, isfinite


def box(r):
    b = r.get('bounds') if isinstance(r, dict) else r
    if not b or len(b) != 2:
        return None
    a, c = b
    return min(a[0], c[0]), min(a[1], c[1]), max(a[0], c[0]), max(a[1], c[1])


def overlap(a, b):
    if a and b:
        x, y = max(a[0], b[0]), max(a[1], b[1])
        u, v = min(a[2], b[2]), min(a[3], b[3])
        if x < u and y < v:
            return [[x, y], [u, v]]


def candidates(rows, rooms):
    """Repeated horizontal or vertical tread groups near stair labels, no name whitelist."""
    groups = defaultdict(list)
    blocks = []
    for r in rows:
        b = box(r)
        if not b or r.get('geometry', {}).get('visibleForPlot') is False:
            continue
        x, y, u, v = b
        if r.get('type') == 'AcDbBlockReference' and 150 <= min(u-x, v-y) and max(u-x, v-y) <= 2200:
            blocks.append(r)
        if r.get('type') not in ('AcDbLine', 'AcDbPolyline'):
            continue
        for axis, lo, hi, pos, end in ((0,x,u,y,v),(1,y,v,x,u)):
            if 600 <= hi-lo <= 2400 and abs(pos-end) < .5:
                groups[axis, round(lo), round(hi)].append((pos, r['handle']))
    flights = []
    for (axis, lo, hi), group in groups.items():
        run = []
        for point in sorted(group)+[(float('inf'), '')]:
            if run and not 160 <= point[0]-run[-1][0] <= 450:
                if len(run) >= 4:
                    b = [[lo,run[0][0]],[hi,run[-1][0]]]
                    if axis:
                        b = [pt[::-1] for pt in b]
                    flights.append(dict(axis=axis, bounds=b, lines=[p[1] for p in run]))
                run = []
            run.append(point)
    result = []
    for room in rooms:
        c = room.get('center')
        if not c:
            continue
        near = [f for f in flights if all(a-2400 <= z <= b+2400 for z,a,b in zip(c,*f['bounds']))]
        for f in near:
            f = dict(f)
            f['objects'] = [r['handle'] for r in blocks if overlap(box(r), box(f))]
            if f['objects']:
                result.append(dict(room=room['handle'], affected=f, alternatives=[
                    g for g in near if g['axis']==f['axis'] and not overlap(box(f),box(g))]))
    return result


def number(v):
    return type(v) in (int,float) and isfinite(v)


def clearance(step, zone, data):
    """Screen only a confirmed intersection. Do not equate plan overlap with a clash."""
    hit = overlap(box(step), box(zone))
    if not hit:
        return None
    equipment = zone['kind']=='equipment'
    result = dict(handle=zone['handle'], kind=zone['kind'], position=hit,
                  step=step.get('handle'), status='unverified', missing=[])
    missing = result['missing']
    base = zone.get('finishedMM',data.get('finishedMM'))
    soffit = step.get('soffitMM')
    if not number(base):
        missing.append('完成面')
    if not number(soffit):
        missing.append('实测板底')
        top = step.get('levelMM')
        n=step.get('riserIndex')
        if top is None and type(n) is int and n>0 and number(data.get('fromLevelMM')) and number(data.get('riserMM')) and data['riserMM']>0:
            top=data['fromLevelMM']+n*data['riserMM']
            result['riserIndex']=n
        if not number(top):
            missing.append('踏步标高')
        else:
            thickness = data.get('verticalSlabMM',150)
            if 'normalSlabMM' in data:
                angle = data.get('pitchDeg')
                if not number(angle) or not 0<=angle<90:
                    missing.append('剖面坡角')
                    return result
                thickness = data['normalSlabMM']/cos(radians(angle))
            if not number(thickness) or thickness<=0:
                raise ValueError('梯板扣减值必须为正数')
            result['assumedVerticalMM'] = thickness
            soffit = top-thickness
    if data.get('structureComplete') is not True or not str(data.get('structureBasis') or '').strip():
        missing.append('完整梁底及结构依据')
    required = zone.get('clearanceMM')
    occupied = zone.get('heightMM') if equipment else 0
    if not number(required) or required<0 or (not equipment and not required) or not zone.get('requirementBasis'):
        missing.append('项目净距依据')
    if not number(occupied) or (equipment and occupied<=0):
        missing.append('设备高度')
    if not number(base) or not number(soffit):
        return result
    limits = [(soffit,step.get('handle'),hit)]
    for beam in data.get('beams',[]):
        clipped = overlap(box(hit),box(beam))
        if not box(beam) or (clipped and not number(beam.get('bottomMM'))):
            missing.append('梁范围或梁底')
        elif clipped:
            limits.append((beam['bottomMM'],beam.get('handle'),clipped))
    low, obj, pos = min(limits,key=lambda x:x[0])
    h = low-base
    result.update(headroomMM=h, limitingHandle=obj, position=pos)
    if number(occupied):
        result['availableMM'] = h-occupied
    exact_limit = obj!=step.get('handle') or number(step.get('soffitMM'))
    if exact_limit and number(occupied) and (h<occupied or (number(required) and zone.get('requirementBasis') and h-occupied<required)):
        result['status']='conflict'
    elif not missing:
        result['status']='verified'
    elif equipment:
        result['status'] = 'warning' if number(occupied) and h-occupied<0 else 'pending'
    else:
        result['status'] = 'warning' if h<1900 else ('pending' if h<=2200 else 'structure-pending')
    return result


def compare(data, rows):
    index = {r['handle']: r for r in rows}
    zones = []
    for item in data.get('zones',[]):
        z = dict(item)
        if z['kind'] not in ('equipment','operation','maintenance','door'):
            raise ValueError('未知梯下区域')
        if z['kind'] in ('equipment','door'):
            z['bounds'] = index[z['handle']]['bounds']
        if not box(z):
            raise ValueError('缺少梯下区域边界')
        zones.append(z)
    options = {}
    for hand in ('左','右'):
        steps = data.get('options',{}).get(hand,[])
        hits = []
        for z in zones:
            for step in steps:
                if not box(step):
                    raise ValueError('缺少踏步边界')
                rec = clearance(step,z,data)
                if rec:
                    hits.append(rec)
        missing = []
        if not steps or not data.get('geometryBasis') or not data.get('coverageBasis'):
            missing.append('踏步范围与依据')
        for z in zones:
            if z['kind']=='equipment' and not any(a['kind']=='operation' and a['handle']==z['handle'] for a in zones):
                missing.append(z['handle']+' 操作区')
        if any(z['kind']=='equipment' for z in zones) and not data.get('maintenanceBasis'):
            missing.append('检修区域依据')
        if not data.get('structureComplete') or not data.get('structureBasis'):
            missing.append('完整结构依据')
        if not data.get('arrivalBasis'):
            missing.append('上层到达口与平台')
        if not data.get('doorBasis'):
            missing.append('门扇开启范围')
        options[hand]=dict(hits=hits, missing=missing, worst=min(
            (x for x in hits if 'headroomMM' in x),key=lambda x:x['headroomMM'],default=None))
    def score(h):
        a = options[h]['hits']
        return tuple(sum(x['status']==status for x in a) for status in ('conflict','warning'))
    recommendation = None
    if all(data.get('options',{}).get(h) for h in options) and score('左')!=score('右'):
        recommendation = min(options,key=score)
    return dict(options=options,recommended=recommendation,confirmed=data.get('confirmedHand'),
                reason='比较已证实冲突及低净高预警数量' if recommendation else '证据不足或两侧同级，须结合流线判断')


def bind(depth, rows, plan):
    for stair in depth.get('stairs',[]):
        cfg = stair.get('clearanceReview')
        if not cfg:
            continue
        hand = cfg.get('confirmedHand')
        if hand not in ('左','右') or not cfg.get('decisionBasis'):
            raise ValueError('楼梯起步侧须在项目决策中明确确认')
        report = compare(cfg, rows)
        stair['sideComparison'] = report
        chosen = report['options'][hand]
        if any(r['status']=='conflict' for r in chosen['hits']):
            raise ValueError('楼梯已证实净距冲突 '+str(stair.get('key')))
        for flight in plan.get('multiFlights',[]):
            if flight.get('key')==stair.get('key'):
                check_side(stair, flight['path'][0], hand)
        for job in plan.get('stairJobs',[]):
            if job['handle']==stair.get('handle') and job['hand']!=hand+'边':
                raise ValueError('楼梯执行方向与确认方向不一致')


def check_side(stair, point, hand):
    cfg = stair['clearanceReview']
    axis = cfg.get('sideAxis')
    a,b = stair['bounds']
    if hand not in ('左','右'):
        raise ValueError('缺少已确认的到达侧')
    if axis not in ('x','-x','y','-y'):
        raise ValueError('须指定由左向右的楼梯横轴')
    i = int(axis.endswith('y'))
    offset = (point[i]-(a[i]+b[i])/2)*(-1 if axis[0]=='-' else 1)
    if (offset if hand=='右' else -offset)<=0:
        raise ValueError('楼梯起步或到达侧与确认不一致')


def audit(stair, rows, issue, pending):
    cfg = stair.get('clearanceReview')
    if not cfg:
        return
    hand = cfg.get('confirmedHand')
    key = stair.get('key') or stair.get('handle')
    ids = {r['handle'] for r in rows if r.get('visibleForPlot') is not False and r.get('handle')}
    if hand not in ('左','右') or not cfg.get('decisionBasis'):
        issue('stair-side-unconfirmed',key,'未确认楼梯起步方向')
        return
    for z in cfg.get('zones',[]):
        if z['kind'] in ('equipment','door') and z['handle'] not in ids:
            issue('stair-device-missing',z['handle'],'梯下设备或门缺失')
            return
    chosen = compare(cfg,rows)['options'][hand]
    for h in chosen['hits']:
        if h['status']=='conflict':
            issue('stair-clearance-conflict',h['handle'],'已证实净距冲突 '+str(h['position']))
        elif h['status']!='verified':
            pending.append(dict(floor=stair.get('floor'),room=key,handle=h['handle'],code='stair-clearance',
                                reason=h['status']+' '+str(h.get('headroomMM','未验证'))+' '+ '、'.join(h['missing'])))
    if chosen['missing']:
        pending.append(dict(floor=stair.get('floor'),room=key,code='stair-basis',reason='、'.join(chosen['missing'])))
    for direction in stair.get('expectedDirections',[]):
        labels = [p for r in rows if r.get('type') in ('TDbRectStair','TDbMultiStair') and r.get('handle') in ids
                  and overlap(box(r),box(stair)) for p in r.get('parts',[]) if p.get('value')==direction and box(p)]
        if len(labels)!=1:
            issue('stair-side-unreadable',key,'无法唯一读取本梯上下方向')
            continue
        x,y,u,v = box(labels[0])
        try:
            check_side(stair,[(x+u)/2,(y+v)/2],hand if direction=='上' else cfg.get('arrivalHand'))
        except ValueError as ex:
            issue('stair-side-mismatch',key,str(ex))


def require_decisions(depth, dec, rows):
    active = depth.get('stairs',[])
    from plan_source_intake import _collect_construction_depth_candidates
    risks=_collect_construction_depth_candidates(rows)['stairSideRisks'] if active else []
    for risk in risks:
        affected = risk['affected']
        for stair in active:
            if not overlap(box(stair),box(affected)):
                continue
            cfg=stair.get('clearanceReview') or {}
            included={z['handle'] for z in cfg.get('zones',[]) if z['kind']=='equipment'}
            for h in affected['objects']:
                if h not in included and not str((cfg.get('excludedObjects') or {}).get(h) or '').strip():
                    raise ValueError('楼梯范围内的设备须核定用途、操作区与起步方向 '+h)
    for flight in dec.get('multiFlights',[]):
        if not any(s.get('key')==flight.get('key') and s.get('clearanceReview') for s in active):
            raise ValueError('改建楼梯前须确认起步方向并登记净空核查 '+str(flight.get('key')))
