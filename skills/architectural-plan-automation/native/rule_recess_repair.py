"""D07. Supplement an unambiguous exterior return only on a bound plan."""
from copy import deepcopy
from math import dist

from shapely import STRtree
from shapely.geometry import Point, LineString, box

import plan_step_dimensions as layout
from rule_axis_scope import wall_sets, in_view
from rule_sheet_evidence import contour, recesses, straight, span_walls, TOL_MM


def outside(shape,p,q,j):
    mid=[(x+y)/2 for x,y in zip(p,q)]
    mid[1-j]+=1
    return -1 if shape['axis'].contains(Point(mid)) else 1


def matches_return(d,model,handles):
    """Reconstruct the *whole* shell, never from just the two tagged wall ends."""
    if (not handles or sorted(handles)!=d.get('recessWalls') or len(d.get('points',[]))!=2
            or d.get('role')!='local' or d.get('scale')!=75 or d.get('fixedExtLen')!=500
            or d.get('layer')!='PUB_DIM' or not d.get('baseline')):
        return False
    shape=contour(model,handles)
    if not shape:
        return False
    for p,adjacent in recesses(shape['axis']):
        for q in adjacent:
            j=straight(p,q)[0]
            ends=sorted([p,q],key=lambda a:a[j])
            if any(dist(a,b[:2])>TOL_MM for a,b in zip(ends,d['points'])):
                continue
            value=abs(d.get('offset') or 0)
            if not 500<=value<=725 or not d.get('recessHosts') or span_walls(shape,p,q)!=d['recessHosts']:
                return False
            ref=layout._chain('',d['floor'],d['view'],ends,j,outside(shape,p,q,j),value)
            return (d.get('orientation')==ref['orientation'] and ref['offset']==d['offset']
                    and dist(d['baseline'][:2],ref['baseline'])<=TOL_MM)
    return False


def obstacles(plan,basis,rows):
    depth=basis.get('constructionDepth') or {}
    ink,protected=layout._obstacles(plan,rows,basis,depth.get('outdoorSteps') or [])
    named=[(c['handle']+'/'+c['number'],layout._caption_box(c,box))
           for c in plan['captions'] if c.get('number') and c.get('endpoints') and c.get('handle')]
    for hole in depth.get('kitchenBathHoles') or []:
        path=hole.get('leader') or []
        if len(path)>1:
            line=LineString([v[:2] for v in path])
            named.append((str(hole.get('code'))+'/'+str(hole.get('wallHandle')),line))
            protected.append(line)
            ink.append(line)
    for d in plan.get('dimensions',[]):
        if d.get('role')=='local' and d.get('baseline') and len(d.get('points',[]))>=2:
            axis=int(d.get('orientation')=='vertical')
            protected.extend(layout._wires(d,axis))
    retired={v['h'] for v in plan.get('retire',[])}
    for obj in rows:
        if ('Dimension' in obj.get('type','') and obj.get('handle') not in retired and obj.get('bounds')):
            lo,hi=obj['bounds']
            protected.append(box(*lo[:2],*hi[:2]))
    return ink,protected,named


def choose_return(options,axis,ink,protected):
    """Retry a free intermediate baseline only if coarse offsets missed a gap."""
    index=STRtree(protected)
    chosen=layout._choose(options,axis,ink,index)
    if chosen:
        return chosen,'standard',0
    if not options:
        return None,'no-exterior-baseline',0
    # A continuous protected object spanning the full offset band cannot be
    # avoided by a finer baseline search. Keep both witnesses fixed.
    d=options[0]
    k=1-axis
    offsets=[abs(v['offset']) for v in options]
    coords=[v['baseline'][k] for v in options]
    lo,hi=sorted(p[axis] for p in d['points'])
    for obj in protected:
        if obj.geom_type not in ('LineString','Polygon'):
            continue
        limits=obj.bounds
        if (limits[axis]>=lo-115 and limits[axis+2]<=hi+115 and
                limits[k]<=min(coords) and limits[k+2]>=max(coords)):
            return None,'continuous-barrier',0
    direction=1 if d['baseline'][k]>d['points'][0][k] else -1
    # Same native template, 500 mm extension, same side, unchanged endpoints.
    extra=[layout._chain(d['key'],d['floor'],d['view'],d['points'],axis,direction,v)
           for v in range(max(offsets)-5,min(offsets),-5) if v not in offsets]
    return layout._choose(extra,axis,ink,index),'intermediate-offset',len(extra)


def derive_returns(plan,basis,rows):
    guard=basis.get('sourceGuard') or {}
    floors=guard.get('floors',[])
    if (guard.get('mmPerUnit')!=1 or not floors or not plan.get('dimensions')
            or not basis.get('dimensions') or 'captions' not in plan):
        return []
    model={r['handle']:r for r in rows if r.get('handle')}
    log=[]
    scene=None
    for floor,handles in wall_sets(basis)[0].items():
        matches=[f for f in floors if str(f.get('floor'))==floor]
        if len(matches)!=1 or not matches[0].get('view'):
            continue
        view=matches[0]['view']
        shell=contour(model,handles)
        if not shell:
            continue
        for p,adjacent in recesses(shell['axis']):
            for q in adjacent:
                hosts=span_walls(shell,p,q)
                item=dict(floor=floor,view=view,corner=p,end=q,lengthMM=dist(p,q),hosts=hosts)
                log.append(item)
                if not hosts or any(in_view(x,floors)!=view for x in (p,q)):
                    item.update(status='ambiguous-view-or-host')
                    continue
                span=LineString([p,q])
                if any(d.get('role')=='local' and str(d.get('floor'))==floor and
                       (not d.get('points') or any(span.intersection(LineString([a[:2],b[:2]])).length>TOL_MM
                        for a,b in zip(d['points'],d['points'][1:]))) for d in plan['dimensions']+basis['dimensions']):
                    item.update(status='existing-local')
                    continue
                if scene is None:
                    scene=obstacles(plan,basis,rows)
                ink,protected,named=scene
                j=straight(p,q)[0]
                sign=outside(shell,p,q,j)
                key=f'{floor}-recess-{len(log)}'
                if any(d.get('key')==key for d in plan['dimensions']+basis['dimensions']):
                    item.update(status='key-conflict')
                    continue
                options=[layout._chain(key,floor,view,[list(p),list(q)],j,sign,offset)
                         for offset in range(725,499,-25)]
                # Keep the centre of the baseline on the exterior side of this return.
                options=[d for d in options if not shell['face'].covers(
                    next(layout._wires(d,j)).interpolate(.5,normalized=True))]
                chosen,method,extra=choose_return(options,j,ink,protected)
                item.update(method=method,additionalCandidates=extra)
                if not chosen:
                    item.update(status='no-safe-position',candidates=len(options),
                        contacts={label:count for label,g in named if
                                  (count:=sum(any(w.distance(g)<=10 for w in layout._wires(d,j)) for d in options))})
                    continue
                _,d,wires,text=chosen
                if any(in_view(x,floors)!=view for g in wires+text for x in g.envelope.exterior.coords):
                    item.update(status='outside-view')
                    continue
                d.update(recessWalls=sorted(handles),recessHosts=hosts,recessPlacement=method)
                if not matches_return(d,model,handles):
                    item.update(status='unbound-stations')
                    continue
                plan['dimensions'].append(d)
                basis['dimensions'].append(deepcopy(d))
                ink.extend(wires+text)
                protected.extend(wires+text)
                item.update(status='prepared',key=key,baseline=d['baseline'])
    return log

def reopened_contacts(model,options,j):
    """Use actual plotting footprints, including the native shelf after routing."""
    from ac_plot_clearance import leader_segments
    from shapely.geometry import Polygon
    wires=[list(layout._wires(d,j)) for d in options]
    hits={}
    for h,obj in model.items():
        kind=obj.get('type')
        if kind not in ('TDbOpening','TDbCornerWin','TDbSymbComposing') or not obj.get('visibleForPlot',True):
            continue
        ink=[]
        if kind=='TDbSymbComposing':
            ink.extend(LineString([a[:2],b[:2]]) for a,b,_ in leader_segments(obj))
        for part in obj.get('parts',[]):
            if part.get('kind')!='text' or not part.get('visibleForPlot',True):
                continue
            if len(part.get('corners') or [])==4:
                ink.append(Polygon([p[:2] for p in part['corners']]))
            elif part.get('bounds'):
                a,b=part['bounds']
                ink.append(box(*a[:2],*b[:2]))
        count=sum(any(line.distance(o)<=10 for line in group for o in ink) for group in wires)
        if count:
            hits[h]=count
    return hits


def verify_band(model,shape,p,q,j):
    sign=outside(shape,p,q,j)
    options=[layout._chain('',0,0,[list(p),list(q)],j,sign,i) for i in range(725,499,-25)]
    return dict(sampleCount=len(options),contacts=reopened_contacts(model,options,j))
