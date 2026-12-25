"""Source-only orthogonal plan grid. All distances in model mm at 1:100."""
from collections import defaultdict
from itertools import combinations
from math import dist
from plan_outer_dims_profile import (_derive_side_profile, _extract_orthogonal_walls,
    _facade_opening_records_for_side, _structural_columns)

SIDES = (('south', 'north'), ('west','east'))
EPS = .01


def position(k,x,y):
    return [x,y] if k == 0 else [y,x]


def register(levels):
    """Use actual orthogonal junctions, independently of column candidates and dimension data."""
    reports = []
    for (a,first),(b,second) in combinations(levels.items(),2):
        pairs = []
        for p in first['junctions']:
            candidates = [q for q in second['junctions'] if dist(p['local'],q['local']) <= 1]
            if len(candidates) == 1:
                q = candidates[0]
                pairs.append(dict(source=p,target=q,residual=dist(p['local'],q['local'])))
        ok = any(abs((v[0]-u[0])*(w[1]-u[1])-(v[1]-u[1])*(w[0]-u[0]))>1
                 for u,v,w in combinations([p['source']['local'] for p in pairs],3))
        reports.append(dict(floors=[a,b],points=pairs,verified=ok,
                            maxResidual=max((p['residual'] for p in pairs),default=None)))
    return reports


def pack(stations, diameter=800):
    """Joint placement in axis order. A shifted leader needs a visible radial beyond its circle."""
    gap = diameter * 1.125
    # Only crowded groups move. Dynamic programming minimizes squared displacement.
    shifts = {0}
    for a,b in zip(stations,stations[1:]):
        delta = gap - (b-a)
        if delta>0:
            for v in (delta,delta/2):
                if diameter*.4375 <= v <= diameter:
                    shifts.update((v,-v))
    shifts.update(sign*d*diameter/800 for sign in (-1,1) for d in range(350,801,10))
    paths = [(0, -float('inf'), [])]
    for x in stations:
        options = []
        best = None
        i = 0
        for shift in sorted(shifts):
            while i<len(paths) and paths[i][1] <= x+shift-gap+.00001:
                if best is None or paths[i][0] < best[0]:
                    best=paths[i]
                i+=1
            if best is not None:
                options.append((best[0]+shift**2,x+shift,best[2]+[shift]))
        if not options:
            raise ValueError('A14 轴圈净距与最大侧移不能同时满足')
        paths = options
    return min(paths)[2]


def opening_stations(axes, openings):
    if not openings:
        return []
    spans = [sorted(o['coords']) for o in openings]
    lo,hi = min(a for a,b in spans),max(b for a,b in spans)
    left = max((x for x in axes if x<=lo+EPS),default=None)
    right = min((x for x in axes if x>=hi-EPS),default=None)
    if left is None or right is None:
        raise ValueError('D24 洞口未被有效轴包围')
    return sorted({round(x,3) for pair in spans for x in pair} |
                  {x for x in axes if left<=x<=right and not any(a-EPS<x<b+EPS for a,b in spans)})


def level_grid(rows, spec, policy):
    origin = spec['origin']
    walls = _extract_orthogonal_walls(rows)
    by = {r['handle']:r for r in rows}
    columns = [(h,x,y) for h,x,y in _structural_columns(rows)
               if by[h]['type']=='TDbColumn' or h in policy['columnOutlines']]
    wall_box = {}
    for t in 'xy':
        wall_box[t+'min'] = min(r[t+'0'] for r in walls)
        wall_box[t+'max'] = max(r[t+'1'] for r in walls)
    env = dict(wall_box)
    for h,x,y in columns:
        for t,c in zip('xy',(x,y)):
            env[t+'min'] = min(env[t+'min'],c)
            env[t+'max'] = max(env[t+'max'],c)
    env={k:round(v,3) for k,v in env.items()}
    junctions={}
    for a in walls:
        for b in walls:
            if a['orient']!='V' or b['orient']!='H':
                continue
            x,y = a['cx'],b['cy']
            if a['y0']-EPS<=y<=a['y1']+EPS and b['x0']-EPS<=x<=b['x1']+EPS:
                junctions[x,y]=dict(local=[x-origin[0],y-origin[1]],xy=[x,y],walls=[a['handle'],b['handle']])
    profiles=_derive_side_profile(walls,columns,env=env)
    wet = {h for z in policy.get('wetRooms',[]) if str(z['floor'])==str(spec['floor'])
           and z['kind']=='bathroom' for h in z['walls']}
    axes=[]
    sides={}
    merges=[]
    for k,pair in enumerate(SIDES):
        t,n='xy'[k],'yx'[k]
        edges=[wall_box[n+s] for s in ('min','max')]
        slots=defaultdict(list)
        for w in walls:
            if w['orient']=='VH'[k] and w['length']>1:
                slots[round(w['c'+t],3)].append(w)
        controls=defaultdict(list)
        for h,x,y in columns:
            c,d=position(k,x,y)
            bounds=by[h]['bounds']
            j=0 if d<edges[0] else 1 if d>edges[1] else None
            # Only a projecting column whose section reaches a real wall return can share its axis.
            candidates=[u for u,ws in slots.items() if j is not None
                        and bounds[0][k]-1<=u<=bounds[1][k]+1
                        and any(abs(w[n+str(j)]-edges[j])<=1 or any(
                            abs(seg['coord']-w[n+str(j)])<=1 and seg['lo']-1<=u<=seg['hi']+1
                            for seg in profiles[pair[j]]['facadeSegments']) for w in ws)
                        and any(w['orient']=='HV'[k] and abs(w['c'+n]-edges[j])<=1
                                and min(abs(w[t+'0']-u),abs(w[t+'1']-u))<=1 for w in walls)]
            contact=[station for station,segments in slots.items()
                     if bounds[0][k]-EPS<=station<=bounds[1][k]+EPS
                     and any((w['totalWidth'] or 0)>=180 and
                             min(w[n+'1'],bounds[1][1-k])>=max(w[n+'0'],bounds[0][1-k])-1
                             and (by[w['handle']].get('wallHeight') or 2000)>500 for w in segments)]
            if contact:
                candidates=contact
                if j is None:j=int(d>sum(edges)/2)
            # Use the unique wall axis inside the column section, including a
            # recessed facade with its own return. An unrelated interior wall
            # behind the facade or a parapet is not a locating wall.
            if j is not None and not contact:
                front=profiles[pair[j]]['facadeSegments']
                for station,segments in slots.items():
                    if station in candidates or not bounds[0][k]-EPS<=station<=bounds[1][k]+EPS:continue
                    if any((w['totalWidth'] or 0)>=180 and
                           any(abs(seg['coord']-w[n+str(j)])<=1 and
                               seg['lo']-1<=station<=seg['hi']+1 for seg in front)
                           and any(r['orient']=='HV'[k] and
                               min(abs(r[t+'0']-station),abs(r[t+'1']-station))<=1 and
                               w[n+'0']-1<=r['c'+n]<=w[n+'1']+1 for r in walls)
                           for w in segments):
                        candidates.append(station)
            u=candidates[0] if len(candidates)==1 else round(c,3)
            if candidates and len(candidates)==1 and abs(c-u)>EPS:
                merges.append(dict(handle=h,dim=k,column=c,axis=u,offset=c-u,
                                   support=[w['handle'] for w in slots[u]],side=pair[j]))
            controls[u].append((h,d))
        for u in sorted(set(slots)|set(controls)):
            ws,cs=slots[u],controls[u]
            spans=[[w[n+'0'],w[n+'1']] for w in ws]+[[d,d] for h,d in cs]
            lo,hi=min(a for a,b in spans),max(b for a,b in spans)
            visible=[]
            projected=[]
            for j,side in enumerate(pair):
                edge=edges[j]
                direct=abs((lo,hi)[j]-edge)<1 or (lo<edge if not j else hi>edge)
                facade=any(abs(x['coord']-u)<EPS for x in profiles[side]['requiredStations'])
                if direct or facade:
                    visible.append(side)
                elif any((d<=sum(edges)/2 if not j else d>sum(edges)/2) for h,d in cs):
                    visible.append(side)
            if not ws and cs and (u<wall_box[t+'min'] or u>wall_box[t+'max']):
                visible=list(pair) if len(cs)>1 else visible
            # Exposed recessed wall controlling an entrance has a real local return.
            if not visible and ws and any(abs(seg['coord']-u)<EPS for side in SIDES[1-k]
                                           for seg in profiles[side]['facadeSegments']):
                j=int(edges[1]-hi < lo-edges[0])
                visible=[pair[j]]
                projected=[pair[j]]
            handles=[w['handle'] for w in ws]+[h for h,d in cs]
            role='column' if cs and not ws else 'wall' if visible else 'local'
            if not visible and set(handles)&wet:
                role='wet-partition'
            measure=list(visible)
            # Secondary wall: single-sided dimension witness only. Never run through another room.
            if role=='wet-partition':
                near=pair[int(edges[1]-hi < lo-edges[0])]
                blocked=any(min(op['coords'])<u<max(op['coords'])
                    for op in _facade_opening_records_for_side(rows,side=near,env=wall_box))
                measure=[] if blocked else [near]
                projected=list(measure)
            axes.append(dict(dim=k,station=u,local=round(u-origin[k],3),role=role,handles=handles,
                             spans=spans,service=[lo,hi],visible=visible,measured=measure,projected=projected))
        for j,side in enumerate(pair):
            opened=_facade_opening_records_for_side(rows,side=side,env=wall_box,
                                                   facade_segments=profiles[side]['facadeSegments'])
            # The outer parapet of a balcony can hide a recessed opening in an envelope-only search.
            for z in policy['construction'].get('drainageZones',[]):
                if str(z['floor'])!=str(spec['floor']) or z.get('kind') not in ('阳台','露台'):
                    continue
                corners=z['bounds']
                outside=corners[j][1-k]+origin[1-k]
                if (outside-edges[j])*(2*j-1)<-1:
                    continue
                face=corners[1-j][1-k]+origin[1-k]
                for r in rows:
                    if r['type']!='TDbOpening' or len(r.get('grips',[]))<3:
                        continue
                    ends=r['grips'][1:3]
                    if all(abs(p[1-k]-face)<1 and corners[0][k]-EPS<=p[k]-origin[k]<=corners[1][k]+EPS
                           for p in ends) and not any(o['handle']==r['handle'] for o in opened):
                        opened.append(dict(handle=r['handle'],coords=[p[k] for p in ends],recess=z['name']))
            group=[a for a in axes if a['dim']==k and side in a['measured']]
            stations=[a['station'] for a in group]
            support=[a['station'] for a in group if a['visible']]
            if len(support)<2:
                raise ValueError(f"{spec['floor']}层 {side} 缺少两端定位轴")
            sides[side]=dict(dim=k,edge=env[n+('max' if j else 'min')],sign=j*2-1,
                             openings=opened,axes=stations,total=[stations[0],stations[-1]],
                             opening=opening_stations(support,opened))
    for merge in merges:
        r=by[merge['handle']]
        merge['section']=[[v[i]-origin[i] for i in (0,1)] for v in r['bounds']]
    return dict(origin=origin,axes=axes,sides=sides,junctions=list(junctions.values()),
                merges=merges,layout=spec['layout'])


def source_grid(by_floor,decisions):
    levels={str(f['floor']):level_grid(by_floor[str(f['floor'])],f,decisions['sourcePolicy'])
            for f in decisions['floors']}
    pairs=register(levels)
    pending=[p['floors'] for p in pairs if not p['verified']]
    # A30. Resolve only uniquely matched columns whose entire sections and layer
    # registration agree. Preserve actual section offsets at each individual floor.
    groups=[]
    for pair in pairs:
        if not pair['verified']:
            continue
        lower,upper=pair['floors']
        for source in levels[lower]['merges']:
            candidates=[other for other in levels[upper]['merges']
                        if other['dim']==source['dim'] and other['side']==source['side']
                        and max(dist(a,b) for a,b in zip(source['section'],other['section']))<=1]
            if len(candidates)!=1:
                continue
            target=candidates[0]
            k=source['dim']
            control=source['axis']-levels[lower]['origin'][k]
            other=target['axis']-levels[upper]['origin'][k]
            groups.append(dict(floors=[lower,upper],columns=[source['handle'],target['handle']],
                               axis=control,wallDelta=other-control))
            if abs(other-control)>EPS:
                pending.append([lower,upper,'共柱墙轴错位待核'])

    for k in (0,1):
        slots=sorted({a['local'] for f in levels.values() for a in f['axes'] if a['dim']==k and a['visible']})
        for f in levels.values():
            for a in f['axes']:
                if a['dim']==k and a['visible']:
                    i=slots.index(a['local'])
                    a['number']=str(i+1) if not k else 'ABCDEFGHJKLMNPQRSTUVWXY'[i]
    return dict(levels=levels,registration=pairs,columnPairs=groups,pending=pending)


def move_opening_stations(plan,basis,door,normal):
    """Retarget an exact pair on the same projection. Never move an axis station."""
    if not normal:return
    k=door['axis']
    side=SIDES[k][int(normal[1-k]>0)]
    before,after=[sorted(round(p[k],3) for p in door[key]) for key in ('ends','finalEnds')]
    for chain in plan.get('dimensions',[]):
        if chain.get('role')!='opening' or chain.get('side')!=side or chain.get('view')!=door.get('view'):continue
        xs=[round(p[k],3) for p in chain['points']]
        if not all(x in xs for x in before):continue
        i=xs.index(before[0])
        if (chain.get('locked') or chain.get('textAlongMM') or xs[i:i+2]!=before or
                i and xs[i-1]>=after[0] or i+2<len(xs) and xs[i+2]<=after[1]):
            raise ValueError('移门后洞口测站冲突 '+chain['key'])
        for t in (chain,next(c for c in basis['dimensions'] if c['key']==chain['key'])):
            for pt,x in zip(t['points'][i:i+2],after):pt[k]=x
            if not i:t['baseline'][k]=after[0]


def complete_exterior_stations(plan,basis,inventory,facade,rows):
    """Extend only an incomplete outer end verified by enclosure AND source facade."""
    changes=[]
    doors={r['handle']:r['view'] for r in plan['captions'] if r.get('kind')=='door' and r.get('view')}
    fixed={m['handle'] for key in ('openingMoves','openingUpdates','openingDeletes') for m in plan.get(key,[])}
    for r in rows:
        h=r['handle']
        info=inventory.get(h,{})
        normal=info.get('exteriorNormal')
        if h not in doors or h in fixed or not normal or info.get('side')!='exterior' or len(r.get('grips',[]))<3:continue
        k=int(abs(normal[0])>.99)
        side=SIDES[k][int(normal[1-k]>0)]
        group={c['role']:c for c in plan['dimensions'] if c.get('side')==side and c.get('view')==doors[h]}
        c=group.get('opening')
        if not c or 'axes' not in group or c.get('locked'):continue
        ends=sorted(round(p[k],3) for p in r['grips'][1:3])
        observed=[p[k] for p in facade.get(c['key'],[])]
        if not any(abs(a-ends[0])<.05 and abs(b-ends[1])<.05 for a,b in zip(observed,observed[1:])):continue
        xs=[p[k] for p in c['points']]
        axes=[p[k] for p in group['axes']['points']]
        if not (ends[1]<min(xs) or ends[0]>max(xs)) or not min(axes)<=ends[0]<ends[1]<=max(axes):continue
        coords=sorted(set(xs+opening_stations(axes,[dict(coords=ends)])))
        for item in (c,next(r for r in basis['dimensions'] if r['key']==c['key'])):
            item['points']=[position(k,x,c['points'][0][1-k]) for x in coords]
            item['baseline']=position(k,coords[0],c['baseline'][1-k])
        changes.append(dict(door=h,chain=c['key'],ends=ends))
    return changes


def apply_dimensions(grid, chains):
    result=[]
    for d in chains:
        info=grid['levels'][d['floor']]['sides'][d['side']]
        k=info['dim']
        xs=info[d['role']]
        if not xs:
            continue
        d['points']=[position(k,x,info['edge']) for x in xs]
        d['baseline']=position(k,xs[0],info['edge']+info['sign']*(1800+800*d['tier']))
        result.append(d)
    return result


def layout(grid, floors, plan, basis, donors, report, diameter):
    for f in floors:
        level=grid['levels'][f['fl']]
        for side,info in level['sides'].items():
            group=[a for a in level['axes'] if side in a['visible']]
            try:
                from daily_fit import symmetric_offsets
                side_offsets=symmetric_offsets([a['station'] for a in group],diameter)
                shifts=[side_offsets[a['station']] for a in group]
            except ValueError as error:
                report['pending'].append(f['name']+side+str(error))
                continue
            for a,shift in zip(group,shifts):
                k=a['dim']
                j=int(info['sign']>0)
                edge=f['placement'][1-k+2*j]
                anchor=edge+info['sign']*1800
                center=edge+info['sign']*5400
                x=a['station']
                number=a['number']
                donor=donors.get((side,number))
                if not donor:
                    report['pending'].append(f['name']+side+' 缺模板轴号 '+number)
                    continue
                axis=dict(key=f"{f['fl']}-{side}-{number}",number=number,donor=donor,
                          anchor=position(k,x,anchor),centre=position(k,x+shift,center))
                if shift:
                    axis['nativeCircleOffset']=shift
                plan['axes'].append(axis)
                basis['axes'].append(dict(axis,view=f['view'],diameter=diameter))
        for a in level['axes']:
            k,x=a['dim'],a['station']
            ends=list(a['service'])
            for j,side in enumerate(SIDES[k]):
                if side in a['visible']:
                    ends[j]=f['placement'][1-k+2*j]+(2*j-1)*1800
            if ends[1]-ends[0]>.01:
                plan['lines'].append(dict(a=position(k,x,ends[0]),b=position(k,x,ends[1])))
            report['axisSources'].append(dict(floor=f['fl'],direction='xy'[k],station=x,
                number=a.get('number'),handles=a['handles'],ends=ends,sides=a['visible'],role=a['role']))
