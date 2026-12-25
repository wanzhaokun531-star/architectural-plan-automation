"""Source room decisions and furniture checks shared by candidate selection and reopening."""
import json
import math
from functools import lru_cache
from pathlib import Path
from shapely.geometry import Polygon, box
from shapely import affinity
from p0_lineage import index,nonempty

@lru_cache(maxsize=1)
def policy():
    p=Path(__file__).resolve().parents[1]/'assets/plan-policy/furniture-policy.json'
    return json.loads(p.read_text('utf-8-sig'))['acHeight']

def floor_of(row,floors):
    from plan_spec_assembler import _in_floor_spec
    match=[str(f['floor']) for f in floors if _in_floor_spec(row,f,single_floor=len(floors)==1)]
    if len(match)!=1:
        raise ValueError('楼层范围缺失或重复 '+row['handle'])
    return match[0]

def room_inventory(rows,floors,excluded=()):
    from plan_source_intake import _collect_ac_required_rooms,_collect_construction_depth_candidates
    regular=_collect_ac_required_rooms(rows)
    depth=_collect_construction_depth_candidates(rows)
    living=depth['ambiguousLivingHalls']+depth['excludedLivingRooms']
    src=index(rows)
    from plan_spec_assembler import _in_floor_spec
    def keep(r):
        return not any(nonempty(x.get('evidence')) and x.get('bounds') and
                       _in_floor_spec(src[r['handle']],x,single_floor=False) and
                       not any(_in_floor_spec(src[r['handle']],f,single_floor=False) for f in floors) for x in excluded)
    regular=list(filter(keep,regular))
    living=list(filter(keep,living))
    for r in regular+living:
        r['floor']=floor_of(src[r['handle']],floors)
    for r in living:
        r['decisionRequired']=True
        r['recommendInstall']=not any(t['floor']==r['floor'] and ('客厅' in t['name'] or '会客厅' in t['name']) for t in regular)
    return regular+living

def bind_rooms(rows,dec,basis):
    src=index(rows)
    floors=dec['floors']
    rooms=room_inventory(rows,floors,dec.get('referenceAreas',[]))
    decisions=index(dec.get('livingRoomDecisions',[]))
    overrides={}
    for item in dec.get('furnitureHeightOverrides',[]):
        for h in item.get('handles') or [item.get('handle')]:
            h=str(h).upper()
            if (h in overrides or h not in src or item.get('rootSourceSHA256')!=dec['rootSourceSHA256']
                or str(item.get('floor'))!=floor_of(src[h],floors) or item.get('heightClass') not in ('low','tall')
                or not nonempty(item.get('reason')) or not nonempty(item.get('evidence'))):
                raise ValueError('家具覆写无效或过期 '+h)
            overrides[h]=item
    if basis.get('indoorAC'):
        basis['indoorAC']['requireLivingDecisions']=True
    systems=(basis.get('indoorAC') or {}).get('systems',[])
    for system in systems:
        if len(system['rooms'])>1 and not nonempty(system.get('serviceEvidence')):
            raise ValueError('共用机组缺服务范围依据')
        system['heightOverrides']=overrides
        system.pop('allowLivingRoomOverride',None)
    for r in rooms:
        h=r['handle']
        assigned=[s for s in systems for t in s['rooms'] if t.get('handle')==h
                  and str(t.get('floor'))==r['floor'] and t['name']==r['name']]
        r['install']=True
        if r.get('decisionRequired'):
            d=decisions.pop(h,{})
            if (type(d.get('install'))!=bool or str(d.get('floor'))!=r['floor'] or not nonempty(d.get('evidence'))
                or (d['install'] and (not nonempty(d.get('service')) or d.get('kind') not in ('挂','柜')))):
                raise ValueError('起居空间须按层、句柄和用途明确设机决定 '+h)
            r.update(decision=d,install=d['install'])
            for s in assigned:
                if not d['install'] or s['kind']!=d['kind']:
                    raise ValueError('起居机型与签认不符 '+h)
                s['allowLivingRoomOverride']=True
        if len(assigned)!=int(r['install']):
            raise ValueError('应设房间缺失、重复或与决定不符 '+h+' '+r['name'])
    if decisions:
        raise ValueError('无效起居空间决定 '+str(list(decisions)))
    return rooms

def coverage(rooms,ac):
    bound=ac.get('roomSourceBindings') or {}
    def source(h):
        return bound.get(h,{}).get('sourceHandle',h)
    table=[]
    for r in rooms:
        h=r['handle']
        diags=[d for d in ac.get('roomDiagnostics',[]) if any(source(x.get('handle'))==h for x in d['rooms'])]
        actual=[m for m in ac.get('rooms',[]) if any(source(k)==h for k in m['rooms'])]
        status='缺失'
        if not r.get('install',True):
            status='冲突' if actual or diags else '明确不设'
        elif len(diags)==1 and diags[0]['status']=='pending_non_through_wall' and not actual:
            status='待核'
        elif len(actual)==1 and len(diags)==1 and diags[0]['status']=='verified':
            status='已配齐' if all(actual[0].get(k) for k in ('indoor','block','sleeve')) else '冲突'
        elif actual or diags:
            status='冲突'
        table.append(dict(r,status=status,measured=actual,diagnostics=diags))
    return table

def label(row):
    g=row.get('geometry') or {}
    return ' '.join(str(obj.get(k) or '') for obj in (row,g)
        for k in ('effectiveName','blockName','layer','furnitureType','purpose'))

def named(row):
    for key in ('effectiveName','blockName','furnitureType','purpose','layer'):
        text=str(r' '.join(str(obj.get(key) or '') for obj in (row,row.get('geometry') or {})))
        if '矮' in text and '柜' in text:
            return 'low'
        for kind in ('tall','low'):
            if any(word in text for word in policy()[kind]):
                return kind
    return None

def shape(row):
    g=row.get('geometry') or {}
    vertices=row.get('blockFootprint') or (row.get('vertices') or g.get('vertices') if row.get('closed',g.get('closed')) else None)
    if vertices and len(vertices)>=3:
        p=Polygon([v[:2] for v in vertices])
        if p.is_valid and p.area>0:
            return p
    if row.get('type')=='AcDbBlockReference' and row.get('bounds'):
        a,b=row['bounds']
        return box(*a[:2],*b[:2])

def visible_parts(r):
    # Native Survey.Part uses Entity.Explode, returning instance-space world geometry.
    def visit(g,path):
        if g.get('visibleForPlot') is False:
            return
        pts=g.get('vertices') or ([g['a'],g['b']] if g.get('a') and g.get('b') else [])
        if pts:
            yield dict(g,handle=path,bounds=[[fn(v[i] for v in pts) for i in range(2)] for fn in (min,max)])
        for n,child in enumerate(g.get('children') or []):
            yield from visit(child,path+'/'+str(n))
    if r.get('type')=='AcDbBlockReference':
        yield from visit(r.get('lineworkProfile') or r.get('geometry') or {},r.get('handle',''))

def features(p,rows,scale):
    # Project onto the long axis. Reflection reverses station order only.
    xy=list(p.minimum_rotated_rectangle.exterior.coords)
    a,b=max(zip(xy,xy[1:]),key=lambda z:math.dist(*z))
    theta=-math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))
    def local(poly):
        return affinity.rotate(poly,theta,origin=a)
    x,y,u,v=local(p).bounds
    width=u-x
    depth=(v-y)*scale
    if not policy()['minDepthMM']-1e-6<=depth<=policy()['maxDepthMM']+1e-6:
        return None
    rails=[]
    hangers=[]
    for r in rows:
        if r.get('type') not in ('AcDbLine','AcDbBlockReference','AcDbPolyline') or not r.get('bounds'):
            continue
        lo,hi=r['bounds']
        if not p.buffer(2/scale).covers(box(*lo[:2],*hi[:2]).centroid):
            continue
        g=r.get('geometry') or {}
        pts=r.get('vertices') or g.get('vertices') or [g.get('a'),g.get('b')]
        if r['type']=='AcDbLine' and all(pts):
            from shapely.geometry import LineString
            bb=local(LineString([t[:2] for t in pts])).bounds
        else:
            bb=local(box(*lo[:2],*hi[:2])).bounds
        dx,dy=(bb[2]-bb[0])*scale,(bb[3]-bb[1])*scale
        if dx>=width*scale*.65 and dy<5 and .25<(bb[1]-y)/(v-y)<.75:
            rails.append(r.get('handle'))
        if 10<dx<=190 and .55*depth<dy<.95*depth:
            hangers.append(r.get('handle'))
    if rails and len(hangers)>=3:
        return dict(rails=rails,hangers=hangers,depthMM=depth)

def cabinet_sections(row,cell,scale=1):
    """Find wall-side rectangular X-panel runs in exploded world-space instance paths."""
    if row.get('type')!='AcDbBlockReference':
        return []
    parts=list(visible_parts(row))
    lines=[]
    for child in parts:
        pts=child.get('vertices') or [child.get('a'),child.get('b')]
        if len(pts)==2 and all(pts) and not any(child.get('bulges',())):
            lines.append((pts[0][:2],pts[1][:2],child['handle']))
    result=[]
    for child in parts:
        pts=[p[:2] for p in child.get('vertices',())]
        if len(pts)==5 and math.dist(pts[0],pts[-1])*scale<.01:
            pts.pop()
        if len(pts)!=4 or not child.get('closed') or any(child.get('bulges',())):
            continue
        poly=Polygon(pts)
        if not poly.is_valid or not cell.covers(poly.centroid) or not poly.area:
            continue
        lengths=[math.dist(a,b)*scale for a,b in zip(pts,pts[1:]+pts[:1])]
        depth=min(lengths)
        if not policy()['minDepthMM']-.01<=depth<=policy()['maxDepthMM']+.01 or max(lengths)<950:
            continue
        if poly.minimum_rotated_rectangle.area-poly.area>1/scale**2:
            continue
        if poly.distance(cell.boundary)*scale>policy()['wallSearchMM']:
            continue
        diagonals=[]
        for i in (0,1):
            for a,b,key in lines:
                if min(max(math.dist(a,p),math.dist(b,q)) for p,q in
                       [(pts[i],pts[i+2]),(pts[i+2],pts[i])])*scale<=1:
                    diagonals.append(key)
                    break
        if len(set(diagonals))!=2:
            continue
        result.append((poly,dict(handle=row['handle'],member=child['handle'],
             heightClass='tall',outline=list(poly.exterior.coords),
             evidence=dict(diagonals=diagonals,depthMM=round(depth,3),
                           heightKnown=False,reason='贴墙交叉柜段，未核柜顶时按占用避让'))))
    return result


def bind_furniture_roles(rows,dec,ac,sha):
    """Bind reviewed uses to original blocks or the exact members of one new set."""
    from plan_precheck import furniture_set
    sem=dec.get('semanticObjects') or {}
    by={r['handle']:r for r in rows}
    systems={r['handle']:s for s in ac.get('systems',()) for r in s.get('rooms',()) if r.get('handle')}
    for s in ac.get('systems',()):
        s.pop('reviewedRoles',None)
    used=set()
    for item in sem.get('acFurniture',[]):
        hs=item['handles']
        room=item['room']
        role=item['role']
        level=floor_of(by[room],dec['floors'])
        if (not sha or item.get('sourceSHA256')!=sha or not nonempty(item.get('evidence'))
                or room not in systems or role not in policy()['low']+policy()['tall']
                or not hs or used.intersection(hs) or any(floor_of(by[h],dec['floors'])!=level for h in hs)):
            raise ValueError('空调家具用途依据未核符 '+room)
        used.update(hs)
        if len(hs)==1:
            r=by[hs[0]]
            if r['type']!='AcDbBlockReference' or not r.get('blockName'):
                raise ValueError('须指定原家具块或完整家具组')
            name=r['blockName']
            bounds=[x for pt in r['bounds'] for x in pt[:2]]
        else:
            kind,=[g['kind'] for g in sem.get('furnitureSets',[]) if g['handles']==hs and g['kind']!='APPLIANCE']
            group=furniture_set([by[h] for h in hs],kind)
            name,bounds=group['name'],group['bounds']
        systems[room].setdefault('reviewedRoles',{})[hs[0] if len(hs)==1 else name]=dict(item,block=name,bounds=bounds,floor=level)


def reviewed_role(r,system,floor):
    roles=system.get('reviewedRoles',{})
    proof=roles.get(r['handle']) or roles.get(r.get('blockName'))
    if proof and proof['block']!=r.get('blockName'):return
    if not proof or proof['floor']!=str(floor) or not r.get('bounds'):return
    hs=proof['handles']
    if len(hs)==1 and r['handle']!=hs[0]:return
    if len(hs)>1 and r['layer']!='A-家具':return
    actual=[x for pt in r['bounds'] for x in pt[:2]]
    if len(actual)==4 and max(abs(a-b) for a,b in zip(actual,proof['bounds']))<.1:
        return proof


def classify(rows,cell,floor,system,scale=1):
    from p2_ac_review import floor_id
    overrides=system.get('heightOverrides',{})
    local=[r for r in rows if floor_id(r) in (None,str(floor)) and r.get('visibleForPlot') is not False]
    result=[]
    for r in local:
        h=r.get('handle','')
        t=label(r)
        if any(token in t for token in policy()['exclude']) and not overrides.get(h):
            continue
        if not overrides.get(h) and named(r)!='low':
            runs=cabinet_sections(r,cell,scale)
            if runs:
                result.extend(runs)
                continue
        p=shape(r)
        if p is None or p.area*scale**2<40000 or not cell.covers(p.representative_point()):
            continue
        override=overrides.get(h)
        kind=named(r)
        evidence='名称'
        if override and str(override['floor'])==str(floor):
            kind,evidence=override['heightClass'],override
        if not kind:
            if p.distance(cell.boundary)*scale>policy()['wallSearchMM']:
                continue
            edges=list(p.minimum_rotated_rectangle.exterior.coords)
            lengths=[math.dist(a,b)*scale for a,b in zip(edges,edges[1:])]
            if min(lengths)<400 or min(lengths)>950 or max(lengths)>6500:
                continue
            proof=features(p,local+list(visible_parts(r)),scale)
            kind='tall' if proof else 'unknown'
            evidence=proof or '贴墙轮廓缺高度特征'
        role=reviewed_role(r,system,floor)
        if role and not override and kind!='tall':
            kind='low' if role['role'] in policy()['low'] else 'tall'
            evidence=role
        result.append((p,dict(handle=h,heightClass=kind,evidence=evidence,outline=list(p.exterior.coords))))
    # Nested trim lines and symbols inherit the outer object's decision.
    return [(p,d) for p,d in result if not any(q.area>p.area and q.covers(p)
        and (d['heightClass']=='unknown' or d['heightClass']==e['heightClass'] or e['handle'] in overrides)
        for q,e in result)]

def interference(body,results,scale=1):
    unknown=[]
    for p,d in results:
        if d['heightClass']=='low' or body.intersection(p).area*scale**2<=1e-4:
            continue
        if d['heightClass']=='tall':
            return '挂机与通高柜冲突 '+d['handle'],[]
        unknown.append(d['handle'])
    return None,sorted(set(unknown))
