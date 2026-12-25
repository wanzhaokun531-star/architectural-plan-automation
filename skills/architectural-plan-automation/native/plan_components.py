"""Source-bound interior door changes and paired porch-column stations."""
import math
from copy import deepcopy
from shapely.geometry import Polygon, box
from plan_runtime_identity import digest


def _parts(g):
    yield g
    for c in g.get('children', []):
        yield from _parts(c)


def _project(row, delta, mirror, reverse_hinge=False):
    r = deepcopy(row)
    a, b = r['grips'][1:3]
    j = int(abs(a[1]-b[1]) > abs(a[0]-b[0]))
    k = 1-j
    x = a[k]
    twice_center = a[j]+b[j]
    if abs(b[k]-x) > .01 or len(delta)!=2 or delta[k] or not math.isfinite(delta[j]):
        raise ValueError('门只允许沿正交宿主移动 '+r['handle'])

    def move(p):
        if mirror:
            p[k] = 2*x-p[k]
        if reverse_hinge:
            p[j] = twice_center-p[j]
        p[j] += delta[j]

    for p in r['grips']+r['bounds']:
        move(p)
    if mirror:
        lo, hi = r['bounds']
        lo[k],hi[k] = hi[k],lo[k]
    if reverse_hinge:
        lo, hi = r['bounds']
        lo[j],hi[j] = hi[j],lo[j]
    for g in _parts(r['geometry']):
        for key in ('a','b','center','middle','point'):
            if key in g:
                move(g[key])
        for p in g.get('vertices',[]):
            move(p)
        if mirror != reverse_hinge and g['type']=='AcDbArc':
            g['a'],g['b'] = g['b'],g['a']
    return r


def door_check(row, rows, *, host_handle=None):
    a,b = row['grips'][1:3]
    j = int(abs(a[1]-b[1])>abs(a[0]-b[0]))
    k = 1-j
    lo,hi = sorted([a[j],b[j]])
    x = a[k]
    if host_handle is not None:
        wall=next(t for t in rows if t['handle']==host_handle)
        if not wall['bounds'][0][k]-.01<=x<=wall['bounds'][1][k]+.01:
            raise ValueError('门洞超出宿主实体')
        # T20 allows eccentric reference lines. Only the intersection test uses
        # the host axis. The swing and its handedness use the actual opening.
        reference=wall['wallStart'][k]
    else:
        reference=x
    arcs = [g for g in _parts(row['geometry']) if g['type']=='AcDbArc']
    if len(arcs)!=1 or abs(a[k]-b[k])>.01:
        raise ValueError('需核单扇正交门 '+row['handle'])
    arc = arcs[0]
    sign = 1 if arc['a'][k]+arc['b'][k]>2*x else -1
    hinge = arc['center']
    along = 1 if hinge[j]<(lo+hi)/2 else -1
    poly = [hinge[:2]]
    for i in range(91):
        t = math.radians(i)
        pt = list(hinge[:2])
        pt[j] += along*arc['radius']*math.cos(t)
        pt[k] += sign*arc['radius']*math.sin(t)
        poly.append(pt)
    swept = Polygon(poly).buffer(1+max(0,min(abs(lo-hinge[j]),abs(hi-hinge[j]))))
    faces, hosts, hits = [],[],[]
    for r in rows:
        h = r['handle']
        if r['type']=='TDbWall':
            u,v = r['wallStart'],r['wallEnd']
            if abs(u[k]-reference)<.01 and abs(v[k]-reference)<.01 and min(u[j],v[j])<=lo+.01 and max(u[j],v[j])>=hi-.01:
                hosts.append(r)
                continue
            if abs(u[j]-v[j])<.01 and min(u[k],v[k])-.01<=reference<=max(u[k],v[k])+.01:
                d = 1 if u[j] < (lo+hi)/2 else -1
                left = (v[k]-u[k])*(1 if j else -1)*d > 0
                face = u[j]+d*r['wallLeft' if left else 'wallRight']
                gap = d*((lo if d>0 else hi)-face)
                faces.append((abs(gap),h,face,gap))
            if not r.get('bounds'):
                continue
        elif r['type'] not in ('AcDbBlockReference','TDbRectStair','TDbOpening','TDbColumn') or h==row['handle']:
            continue
        u,v = r['bounds']
        if r['type']=='AcDbBlockReference' and r.get('layer')=='A-NOTE':
            continue
        shape = box(*u[:2],*v[:2])
        if swept.intersection(shape).area>1:
            hits.append(h)
    if len(hosts)!=1 or not faces:
        raise ValueError('门宿主或相邻墙不明确 '+row['handle'])
    _,wall,face,gap = min(faces)
    host = hosts[0]
    return dict(host=host['handle'],wall=wall,face=face,jambMM=round(gap,3),
                standardMM=host['wallTotalWidth']/2,hinge=hinge[:2],side=sign,
                openTo=(('west','east') if j else ('south','north'))[int(sign>0)],
                obstacles=hits,endpoints=[a[:2],b[:2]])


def adopt(dec, approval, source, rows, folder):
    if not approval:
        return {}
    if not approval.get('reply') or not approval.get('items'):
        raise ValueError('缺逐樘采用依据')
    ops = dec['openings']
    caps = {c['handle']:c for c in ops['captions']}
    records = {}
    lines = ['# 室内门采用记录',source,approval['reply'],'原宽高保持，扫掠冲突保留原状。']
    for item in approval['items']:
        h = item['handle']
        if h in records or ops['doors'][h]['type']!='ordinary':
            raise ValueError('非唯一普通门 '+h)
        row = next(r for r in rows if r['handle']==h)
        before = door_check(row,rows)
        mirror = item['openTo']!=before['openTo']
        delta = item['delta']
        reverse = item.get('reverseHinge',False)
        if type(reverse) is not bool or (reverse and not mirror):
            raise ValueError('换铰链端须与反向开启一并采用 '+h)
        changed = _project(row,delta,mirror,reverse)
        after = door_check(changed,rows)
        host = next(r for r in rows if r['handle']==before['host'])
        if (host['wallUsage']!='内墙' or before['host']!=after['host'] or after['openTo']!=item['openTo']
                or abs(after['jambMM']-item['jambMM'])>.01 or after['standardMM']!=item['jambMM']):
            raise ValueError('宿主、开向或净垛复核失败 '+h)
        line = f"{h} 确认沿墙位移 {delta} mm，开向{item['room']} {after['openTo']}，净垛 {after['jambMM']} mm。"
        if reverse:
            if item.get('hingeEnd') not in ('min','max'):
                raise ValueError('未指定铰链端 '+h)
            j = int(after['openTo'] in ('west','east'))
            if ('min' if after['hinge'][j]<changed['grips'][0][j] else 'max')!=item['hingeEnd']:
                raise ValueError('铰链端不符 '+h)
            line += f" 换铰链端至 {after['hinge']}。"
        lines.extend(['## '+h,line])
        records[h] = dict(before=before,after=after,delta=delta,mirrorAcrossWall=mirror,quote=line,reverseHinge=reverse)
    path = folder/'door-adoptions.md'
    path.write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    for h,data in records.items():
        after = data['after']
        if after['obstacles']:
            dec.setdefault('pendingDecisions',[]).append(dict(object=h,question='扫掠冲突，保留原门 '+str(after['obstacles'])))
            continue
        move = dict(handle=h,delta=data['delta'],mirrorAcrossWall=data['mirrorAcrossWall'])
        if data['reverseHinge']:
            move['reverseHinge'] = True
        ops.setdefault('openingMoves',[]).append(move)
        ops.setdefault('dimensions',{})[h] = dict(**move,basis='user-confirmed',source=data['quote'],
            reference='door-adoptions.md#'+h,quote=data['quote'],recordFile=str(path.resolve()),
            recordSHA256=digest(path),endpoints=after['endpoints'],openTo=after['openTo'])
        caps[h].update(endpoints=after['endpoints'],side=-after['side'])
    if any(not r['after']['obstacles'] for r in records.values()):
        dec.setdefault('confirmationRecords',[]).append(dict(recordFile=str(path.resolve()),recordSHA256=digest(path)))
    return records


def projected(rows, moves, records):
    out = list(rows)
    for mv in moves:
        h = mv['handle']
        rec = records[h]
        if rec['after']['obstacles'] or mv.get('reverseHinge',False)!=rec.get('reverseHinge',False) or any(mv[k]!=rec[k] for k in ('delta','mirrorAcrossWall')):
            raise ValueError('未采用的门位 '+h)
        i, = [i for i,r in enumerate(out) if r['handle']==h]
        out[i] = _project(out[i],mv['delta'],mv['mirrorAcrossWall'],mv.get('reverseHinge',False))
    for mv in moves:
        row = next(r for r in out if r['handle']==mv['handle'])
        if door_check(row,[r for r in out if r['geometry'].get('blockName') not in records[mv['handle']]['borders']])!=records[mv['handle']]['after']:
            raise ValueError('移洞后重新检出干涉 '+mv['handle'])
    return out


def column_sections(plan,basis,by_floor,floors):
    from plan_step_dimensions import _chain
    from plan_local_stations import _local_component
    columns = {c['handle']:c for c in plan.get('columnReplacements',[])}
    for f in floors:
        local = [r for r in by_floor[str(f['floor'])] if r['handle'] in columns]
        for r in local:
            h = r['handle']
            c = columns[h]
            a,b = r['bounds']
            shape = box(*a[:2],*b[:2])
            g = r['geometry']
            if (not g['closed'] or any(g['bulges']) or len(g['vertices'])!=4 or
                    not Polygon([v[:2] for v in g['vertices']]).equals(shape) or
                    abs(c['width']-(b[0]-a[0]))>.01 or abs(c['deep']-(b[1]-a[1]))>.01):
                raise ValueError('非正交矩形柱 '+h)
            direction = 1 if c['center'][0]<sum(columns[t['handle']]['center'][0] for t in local)/len(local) else -1
            x = b[0] if direction>0 else a[0]
            for axis,pts,d in [(0,[a[:2],[b[0],a[1]]],-1),(1,[[x,a[1]],[x,b[1]]],direction)]:
                # Below the two treads the width label must clear both step edges.
                steps = basis.get('constructionDepth',{}).get('outdoorSteps',[])
                porch = any(str(t.get('floor'))==str(f['floor']) and
                            abs(t['point'][0]-c['center'][0])<=t['widthMM']/2+.01
                            and min(t['point'][1],t['endPoint'][1])<=c['center'][1]<=max(t['point'][1],t['endPoint'][1])
                            for t in steps if t.get('point') and t.get('endPoint'))
                dist = 1000 if porch and axis==0 else 500
                if porch and axis:
                    # On a short vertical section the 1:75 text grip is 180 mm
                    # left of the baseline and 510 mm above the segment centre.
                    # Reserve the actual triangle/text band, keeping both faces fixed.
                    levels=[box(p[0]-310,p[1]-15,p[0]+1260,p[1]+725)
                            for mark in plan.get('datums',[])
                            if str(mark['floor'])==str(f['floor']) and mark.get('point')
                            for p in [mark['point']]]
                    ty=(a[1]+b[1])/2+510
                    # The plotted 1:75 prototype trims 3 mm (225 model mm)
                    # from the wall end. Leave at least 50 mm of target-side ink.
                    for spacing in (500,400,350,300,275):
                        line_x=x+direction*spacing
                        # _TCH_DIM height 2.8 x 75 gives a 105 mm half-height.
                        envelope=box(line_x-285,ty-275,line_x-75,ty+275)
                        if not any(envelope.distance(level)<25 for level in levels):
                            dist=spacing
                            break
                dim = _chain(f'column-{h}-{axis}',f['floor'],f['view'],pts,axis,d,dist)
                if not _local_component(pts,dim['offset'],[shape],[]):
                    raise ValueError('柱边测站无效 '+h)
                shift = (510 if porch else -510) if axis else (direction*545 if porch else 0)
                dim.update(fromSegmentCenter=True,textAlongMM=[shift],
                           textNormalMM=[180],oppositeText=[])
                plan['dimensions'].append(dim)
                basis['dimensions'].append(deepcopy(dim))
