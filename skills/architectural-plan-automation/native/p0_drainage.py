"""Plan-view drainage evidence, separate from hydraulic design."""
import math
import re
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from p0_lineage import nonempty
def floor(value):
    from plan_depth_titles import _norm_floor_id
    return _norm_floor_id(value)

_SLOPE_RATIO_RE=re.compile(r'^1[:：∶]([0-9]+(?:\.[0-9]+)?)$')
_SLOPE_PCT_RE=re.compile(r'^(?:i=)?([0-9]+(?:\.[0-9]+)?)%$',re.I)
_NON_SLOPE_LAYERS=('图框','图幅','图签','TITLE')

def normalize(value):
    return re.sub(r'\s+','',str(value or '')).replace('：',':').replace('∶',':')

def _is_slope_text(val,row=None):
    row=row or {}
    if row.get('type')=='TDbDrawingName' or any(k in str(row.get('layer','')).upper() for k in _NON_SLOPE_LAYERS):
        return False
    text=normalize(val)
    m=_SLOPE_RATIO_RE.fullmatch(text)
    if m:
        return 0<float(m[1])<=12
    m=_SLOPE_PCT_RE.fullmatch(text)
    return bool(m and 0<float(m[1])<=100)

def part(z):
    name=z.get('part') or z.get('type') or z.get('name','')
    for word,key in [('天沟','gutter'),('阳台','balcony'),('露台','terrace'),('平屋面','flatRoof'),('坡屋面','slopeRoof'),('坡屋顶','slopeRoof')]:
        if word in name or name==key:
            return key

def slope(z):
    k=part(z)
    if not k:
        raise ValueError('须确认排水部位')
    t=normalize(z.get('slope'))
    if k=='slopeRoof' and z.get('angleDegrees') is not None:
        angle=float(z['angleDegrees'])
        if not 0<angle<90:
            raise ValueError('坡角无效')
        raw=1/math.tan(math.radians(angle))
        z['rawDenominator']=raw
        if not t:
            t='1:'+format(raw,'.3f').rstrip('0').rstrip('.')
        elif _SLOPE_RATIO_RE.fullmatch(t) and abs(float(t[2:])-raw)>.00050001:
            raise ValueError('坡比与角度不一致')
    if not _is_slope_text(t) or not (_SLOPE_RATIO_RE if k=='slopeRoof' else _SLOPE_PCT_RE).fullmatch(t):
        raise ValueError('坡屋面须采用坡比 1:n' if k=='slopeRoof' else '平屋面、阳台、露台、天沟须采用百分比')
    return t

def audit(spec):
    issues=[]
    def fail(code,obj,msg):
        issues.append(dict(check=code,object=obj,detail=msg))
    zones=spec.get('drainageZones') or []
    mapping={}
    pipes={(floor(p.get('floor')),p.get('tag')) for p in spec.get('rainwaterPipes') or []
           if p.get('point') and not p.get('pending') and re.fullmatch('Y[1-9][0-9]*',str(p.get('tag')))}
    for z in zones:
        key=(floor(z.get('floor')),z.get('id') or z.get('name'))
        if not all(key) or key in mapping:
            fail('zone-identity',str(key),'分区须有唯一楼层与编号')
        mapping[key]=z
    for key,z in mapping.items():
        name=str(key)
        if 'freeDrainage' in z and type(z['freeDrainage']) is not bool:
            fail('zone-free',name,'排水方式须为布尔值')
        if z.get('freeDrainage') is True:
            if not nonempty(z.get('freeDrainageBasis')) or z.get('outlet') or part(z)=='gutter':
                fail('zone-free',name,'自由排水须逐区有依据且不得替代天沟')
        if not z.get('pending'):
            try:
                slope(dict(z))
            except ValueError as e:
                fail('slope-format',name,str(e))
        if z.get('freeDrainage') is True:
            continue
        seen=set()
        node=key
        target=tag=None
        while node in mapping and node not in seen:
            seen.add(node)
            item=mapping[node]
            tag=item.get('outlet')
            if not tag or item.get('freeDrainage'):
                break
            target=(node[0],tag)
            # A pitched roof can drain directly into the stack at the wall one level below.
            if item.get('outletFloor') is not None:
                lower=floor(item['outletFloor'])
                if (part(item)!='slopeRoof' or not nonempty(item.get('outletBasis')) or
                    not lower.isdigit() or not node[0].isdigit() or int(node[0])-int(lower)!=1):
                    fail('zone-path',name,'跨层排水需紧邻下层立管和檐口接管依据')
                else:
                    target=(lower,tag)
            if target in pipes:
                break
            node=target
        if not tag or target not in pipes or item.get('freeDrainage'):
            fail('zone-path',name,'分区去向断路、循环或无同层立管')
    for cand in spec.get('drainageInventory',[]):
        ref=(floor(cand.get('floor')),cand.get('zone'))
        if (not nonempty(cand.get('evidence')) or
           (cand.get('action')!='exclude' and ref not in mapping)):
            fail('zone-coverage',cand.get('handle'),'原图排水候选缺采用、合并或排除依据')
    return issues

def prepare(spec):
    for z in spec.get('drainageZones') or []:
        if not z.get('pending'):
            z['slope']=slope(z)
            if not nonempty(z.get('slopeEvidence')):
                raise ValueError('缺坡度来源 '+str(z.get('name')))
    problems=audit(spec)
    if problems:
        raise ValueError(str(problems))

def distance_result(d,r,supported=False,uncertainty=0):
    if d is None or not math.isfinite(d) or not math.isfinite(uncertainty) or uncertainty<0:
        return 'pending'
    if r is not None and (not math.isfinite(r) or r<=0):
        return 'pending'
    if d<0 or (r and d<r):
        return 'error'
    if uncertainty>0 and any(abs(d-t)<=uncertainty for t in (200,350)):
        return 'pending'
    if d>350 and not supported:
        return 'error'
    if r is None or (d>200 and not supported):
        return 'pending'
    return 'pass'

def faces(rows,level,scale):
    from ac_placement import floor_model
    from indoor_ac import _wall_strip
    records,walls,openings,enclosed,_=floor_model(rows,level,dict(mmPerUnit=scale))
    segments=[]
    solids=[]
    for h,row in records.items():
        if row.get('visibleForPlot') is False:
            continue
        if row['type']=='TDbColumn' and len(row.get('vertices',[]))>=3:
            col=Polygon([p[:2] for p in row['vertices']])
            if col.is_valid:
                solids.append(col)
                segments.append((h,'柱',col.boundary))
        if h not in walls:
            continue
        poly=_wall_strip(row)
        if poly is None:
            continue
        solids.append(poly[0])
        if enclosed.is_empty:
            continue
        axis=walls[h]
        span=axis.intersection(enclosed.boundary.buffer(1/scale))
        if span.length<10/scale:
            continue
        mask=unary_union([o.buffer(1/scale) for o in openings if o.distance(axis)<1/scale])
        usable=span.difference(mask)
        for side,sign in [('Left',1),('Right',-1)]:
            width=row['wall'+side]
            face=axis.offset_curve(sign*width)
            for seg in getattr(usable,'geoms',[usable]):
                if seg.length<10/scale:
                    continue
                from shapely.ops import substring
                start,end=Point(seg.coords[0]),Point(seg.coords[-1])
                f=substring(face,face.project(start),face.project(end))
                if f.length<10/scale or enclosed.contains(f.interpolate(.5,normalized=True)):
                    continue
                segments.append((h,side,f))
    return segments,solids,enclosed

def distances(rows,spec):
    scale=spec.get('mmPerUnit',1)
    cache={}
    results=[]
    for p in spec.get('rainwaterPipes') or []:
        if p.get('pending') or not p.get('point'):
            continue
        level=floor(p['floor'])
        tag=p['tag']
        point=Point(p['point'][:2])
        if level not in cache:
            cache[level]=faces(rows,level,scale)
        segments,solids,enclosed=cache[level]
        circles=[]
        for c in rows:
            if c['type']!='AcDbCircle' or c.get('layer')!=p.get('layer','A-雨水立管') or not c.get('bounds') or c.get('visibleForPlot') is False:
                continue
            a,b=c['bounds']
            centre=Point((a[0]+b[0])/2,(a[1]+b[1])/2)
            if centre.distance(point)*scale<=1:
                circles.append((centre,abs(a[0]-b[0])*scale/2,c['handle']))
        radius,handle=None,None
        if len(circles)==1:
            point,radius,handle=circles[0]
        nearest=min(segments,key=lambda s:s[2].distance(point),default=None)
        d=nearest[2].distance(point)*scale if nearest else None
        support=p.get('support') or {}
        valid=(nonempty(support.get('detail')) and nonempty(support.get('evidence')) and
            support.get('tag')==tag and floor(support.get('floor'))==level and d is not None
            and type(support.get('maxDistanceMM')) in (int,float) and math.isfinite(support['maxDistanceMM']) and d<=support['maxDistanceMM'])
        status=distance_result(d,radius,valid,float(p.get('measurementUncertaintyMM',0)))
        if any(s.contains(point) or s.distance(point)*scale<(radius or 0) for s in solids):
            status='error'
        elif enclosed.contains(point):
            status='error'
        elif (not nearest or enclosed.is_empty) and status!='error':
            status='pending'
        results.append(dict(floor=level,tag=tag,handle=handle,face=nearest[:2] if nearest else None,
             distanceMM=d,radiusMM=radius,clearanceMM=d-radius if d is not None and radius else None,
             basis=support if valid else [200,350],status=status))
    return results


def candidates(rows):
    from plan_source_intake import _text_leaves,_dynamic_room_text
    result=[]
    for r in rows:
        g=r.get('geometry') or {}
        if g.get('visibleForPlot') is False:
            continue
        label=(''.join(_text_leaves(g)) if r['type']!='AcDbBlockReference' else
               (_dynamic_room_text(r) or '') if r.get('isDynamicBlock') else '')
        label=normalize(label)
        if not label or any(w in label for w in ('面积','m²','㎡','上空','挑空','。','，')):
            continue
        if any(w in label for w in ('阳台','露台','天沟','屋面','屋顶')) and len(label)<=32:
            result.append(dict(handle=r['handle'],label=label,bounds=r.get('bounds')))
    return result

def bind_inventory(rows,dec,depth):
    from p0_lineage import index
    entries=index(depth.get('drainageInventory',[]))
    for r in candidates(rows):
        a=entries.pop(r['handle'],{})
        if not nonempty(a.get('evidence')) or a.get('action') not in ('adopt','merge','exclude'):
            raise ValueError('未解释的排水候选 '+str(r))
        if a.get('action')!='exclude':
            matching=[z for z in depth.get('drainageZones',[]) if floor(z.get('floor'))==floor(a.get('floor'))
                      and (z.get('id') or z.get('name'))==a.get('zone')]
            if not matching:
                raise ValueError('排水清单未对应本层分区 '+r['handle'])
    if entries:
        raise ValueError('排水候选句柄不属本次源图 '+str(list(entries)))


def assess_installation(rows,spec,issues,pending_items):
    issues.extend(audit(spec))
    measurements=distances(rows,spec)
    for m in measurements:
        obj=m['floor']+'层 '+m['tag']
        detail='立管外皮依附核查 '+str(m)
        if m['status']=='error':
            issues.append(dict(check='rainwater-support',object=obj,detail=detail))
        elif m['status']=='pending':
            pending_items.append(dict(floor=m['floor'],room=obj,code='立管依附',reason=detail))
    return measurements


def collect_pending(spec,pipes,strict,add_issue,pending_items):
    from plan_depth_titles import _norm
    for zone in spec.get('drainageZones', ()):
        if zone.get('pending'):
            pending_items.append({'floor': zone.get('floor'), 'room': zone.get('name', ''), 'code': '排水/坡向', 'reason': str(zone.get('pendingReason') or '排水方案待核')})
            continue
        if zone.get('freeDrainage') or not zone.get('outlet'):
            continue
        outlet_tag = _norm(zone['outlet']).upper()
        if not strict and not any(p['tag'] == outlet_tag for p in pipes):
            add_issue('drainage-outlet-missing', zone.get('name', outlet_tag), f'排水区所指雨水立管 {outlet_tag} 未在图面落位')
    for pipe_item in spec.get('rainwaterPipes', ()):
        if pipe_item.get('pending'):
            pending_items.append({'floor': pipe_item.get('floor'), 'room': pipe_item.get('tag', ''), 'code': '雨水立管', 'reason': str(pipe_item.get('pendingReason') or '立管落点待核')})
