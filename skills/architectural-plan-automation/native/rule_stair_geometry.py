"""Source-bound stair geometry. Never infer a door change or a datum convention."""
from math import dist, hypot, cos, sin, pi, isclose
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge, unary_union
from rule_geometry import strokes


def leaf_set(door):
    """Match the native arc midpoint, opening jamb and all four open leaf edges."""
    grips=door.get('grips',[])
    if len(grips)<3 or door.get('type')!='TDbOpening':
        return []
    parts=[p for p in door.get('parts',[]) if p.get('visibleForPlot',True)]
    arcs=[p.get('middle') for p in parts if p.get('kind')=='arc']
    lines=[(p['a'][:2],p['b'][:2]) for p in parts if p.get('kind')=='line' and p.get('a') and p.get('b')]
    a,b=[p[:2] for p in grips[1:3]]
    w=dist(a,b)
    if len(arcs) not in (1,2) or not all(arcs) or w<1:
        return []
    leaves=[]
    for hinge,other in ((a,b),(b,a)):
        u=[(other[i]-hinge[i])/w for i in range(2)]
        for pair in lines:
            start,end=sorted(pair,key=lambda p:dist(p,hinge))
            length=dist(hinge,end)
            if dist(start,hinge)>.1 or not .8*w/len(arcs)<=length<=w/len(arcs)+.1:
                continue
            v=[(end[i]-hinge[i])/length for i in range(2)]
            if abs(sum(x*y for x,y in zip(u,v)))>.0001:
                continue
            def point(x,y):
                return [hinge[i]+x*u[i]+y*v[i] for i in range(2)]
            for edge in lines:
                near,far=sorted(edge,key=lambda p:dist(p,hinge))
                t=dist(near,hinge)
                if (not 0<t<.2*length or dist(near,point(t,0))>.1 or dist(far,point(t,length))>.1
                        or not all(any(min(dist(p,r)+dist(q,s),dist(q,r)+dist(p,s))<.2
                                       for p,q in lines) for r,s in [(start,near),(end,far)])):
                    continue
                matches=[i for i,z in enumerate(arcs) if dist(z[:2],point(length/2**.5,length/2**.5))<=t]
                if len(matches)!=1:
                    continue
                # Circumscribed sector bounds the sweep of the far corner.
                radius=hypot(length,t)/cos(pi/360)
                sweep=Polygon([hinge]+[point(radius*cos(i*pi/180),radius*sin(i*pi/180)) for i in range(91)])
                leaves.append((matches[0],hinge,length,t,Polygon([start,end,far,near]),sweep))
    if (sorted(x[0] for x in leaves)!=list(range(len(arcs))) or
            len({tuple(x[1]) for x in leaves})!=len(arcs)):
        return []
    return leaves


def check_swing(rails,connections,model):
    by_door={}
    barriers=[LineString(pair) for pair in rails['segments']]
    for entry in connections:
        h=entry['door']
        leaves=leaf_set(model.get(h,{}))
        row=by_door[h]=dict(leafCount=len(leaves),openingMM=entry['widthMM'],verified=False)
        if not leaves or not barriers:
            row['reason']='缺门扇闭合边、弧线或扶手'
            continue
        clear=entry['widthMM']-sum(x[3] for x in leaves)
        if abs(sum(x[2]+x[3]/2 for x in leaves)-entry['widthMM'])>.5:
            row['reason']='门扇与洞口不闭合'
            continue
        opened=unary_union([x[4] for x in leaves])
        swept=unary_union([x[5] for x in leaves])
        row.update(openLeafGapMM=round(clear,3),leaves=[dict(hinge=x[1],lengthMM=x[2],thicknessMM=x[3])
                   for x in leaves],railSweepHits=[i for i,line in enumerate(barriers) if swept.intersects(line)],
                   railDistanceMM=round(min(swept.distance(line) for line in barriers),3))
        row['openToRailMM']=round(min(opened.distance(line) for line in barriers),3)
        for trace in entry['traces']:
            path=LineString(trace['points'])
            item=next(t for t in rails['traces'] if t['door']==h and t['direction']==trace['direction'])
            if path.intersects(opened):
                item['bypass']=probe_bypass(trace['points'],opened,barriers,model)
            item.update(sweepCrossesPath=path.intersects(swept),openLeafHitsPath=path.intersects(opened),
                        openLeafDistanceMM=round(path.distance(opened),3))
        # A screening gap is not a verified clear passage or an adopted minimum.
        row['reason']='仅核全开扇间距及扫掠区，缺实际通行净宽依据'
    rails['doors']=by_door


def cut_trace(children,grips):
    """A cropped prefix alone does not establish a native break line."""
    if len(grips)<13:
        return False
    ends=[p[:2] for p in grips[11:13]]
    for c in children:
        if c.get('type')!='TDbLineStair' or not c.get('visibleForPlot',True):
            continue
        diagonals=[LineString([a[:2],b[:2]]) for _,_,a,b in strokes(c,'flight')
                   if min(abs(a[i]-b[i]) for i in range(2))>.1]
        if len(diagonals)<3:
            continue
        merged=linemerge(diagonals)
        if merged.geom_type!='LineString' or not merged.is_simple:
            continue
        points=list(merged.coords)
        if any(all(dist(a,b)<.1 for a,b in zip(order,ends)) for order in
               ([points[0],points[-1]],[points[-1],points[0]])):
            return True
    return False


def datum_targets(audit,st,rec):
    from rule_axis_scope import in_view
    from return_stairs import midpoint
    from rule_observations import values
    floors=audit.guard.get('floors',[])
    low=int(st['floor'])-int(rec['expression']=='顶层')
    result=[]
    for floor,mm in zip((low,low+1),rec['levelsMM']):
        views=[f['view'] for f in floors if str(f['floor'])==str(floor)]
        hits=[]
        for h,obj in audit.model.items():
            if (obj.get('type')!='TDbSymbElevation' or not obj.get('bounds') or not obj.get('visibleForPlot',True)
                    or len(views)!=1 or in_view(midpoint(obj['bounds']),floors)!=views[0]):
                continue
            shown=values(obj)
            if len(shown)==1:
                try:
                    value=float(next(iter(shown)).replace('%%P','').replace('±',''))*1000
                except ValueError:
                    continue
                if isclose(value,mm,abs_tol=.01):
                    hits.append(h)
        result.append(dict(floor=floor,levelMM=mm,handles=hits))
    return result


def landing_mouth(rails,route,bounds,width,connections,model):
    """Report unblocked intervals at each flight edge, without inferring route approval."""
    from shapely.geometry import box
    lo,hi=bounds
    edge=(hi if route['accessNorth'] else lo)[1]
    result=[]
    leaves={c['door']:leaf_set(model.get(c['door'],{})) for c in connections}
    opened=[leaf[4] for group in leaves.values() for leaf in group]
    obstacles=[LineString(pair) for pair in rails['segments']]
    solid=[box(*r['bounds'][0][:2],*r['bounds'][1][:2]) for r in model.values()
           if r.get('type') in ('TDbWall','TDbColumn') and r.get('bounds') and r.get('visibleForPlot',True)]
    footprint=unary_union(obstacles+opened+solid)
    for arrow in route['arrows']:
        cx=arrow['path'][0][0]
        left,right=cx-width/2,cx+width/2
        gate=LineString([(left,edge),(right,edge)])
        # Only the open part of the leaf projecting in front of this flight.
        front=edge+route.get('frontDepthMM',0)*(1 if route['accessNorth'] else -1)
        approach=box(left,min(edge,front),right,max(edge,front))
        leaf_front=[]
        for h,group in leaves.items():
            overlap=unary_union([leaf[4] for leaf in group]).intersection(approach)
            if overlap.area>.01:
                leaf_front.append(dict(door=h,edgeDistanceMM=round(overlap.distance(gate),3),
                    projectedSpanMM=round(overlap.bounds[2]-overlap.bounds[0],3)))
        hits=[i for i,line in enumerate(obstacles) if gate.intersection(line).length>.1]
        free=gate.difference(footprint)
        spans=[part.length for part in getattr(free,'geoms',[free])]
        result.append(dict(direction=arrow['label'],gate=list(gate.coords),
            railAcross=hits,largestIntervalMM=round(max(spans,default=0),3),
            doorsRead=bool(leaves) and all(leaves.values()),openLeafInFront=leaf_front,
            railCrossesCenter=any(line.distance(gate.interpolate(.5,normalized=True))<.1 for line in obstacles),
            scope='仅楼层端横截面及可见轮廓，不据此确认整条通道净宽'))
    return result


def control_evidence(controls,runs):
    """Enabled public fields do not establish that a flight edit was committed."""
    for run,ident in zip(runs,(5107,6034)):
        items=[r for r in controls if r.get('id')==ident and r.get('cn')=='Edit']
        field=items[0] if len(items)==1 else {}
        run.update(controlId=ident,controlEnabled=bool(field.get('vis') and field.get('enable')),
                   countMatched=str(field.get('txt','')).strip()==str(run['risers']))


def flight_evidence(audit,st,rec,children,native,flights,proof):
    props=native['precise']
    result=[]
    for i,number in enumerate(('一','二'),1):
        visible=[x for x in flights if x['run']==i]
        count=int(props[number+'跑步数'])
        result.append(dict(run=i,risers=count,widthMM=float(props[number+'跑梯段宽']),
            goingMM=float(props['踏步宽']),riserMM=float(props['踏步高']),riseMM=count*float(props['踏步高']),
            visibleIntervals=len(visible[0]['intervalsMM']) if len(visible)==1 else None,
            geometryRead=len(visible)==1 and visible[0]['matched'],editVerified=None))
    datums=datum_targets(audit,st,rec)
    return dict(runs=result,datumTargets=datums,levelPairMatched=all(len(x['handles'])==1 for x in datums),
        baseReferenceVerified=None,cutTraceVerified=(
            cut_trace(children,native['grips']) if rec['expression']=='首层' else None),
        riseDeltaMM=round(sum(x['riseMM'] for x in result)-(rec['levelsMM'][1]-rec['levelsMM'][0]),8),
        landingMM=float(props['平台宽']),wellGapMM=float(props['梯间宽'])-sum(x['widthMM'] for x in result),
        command=proof.get('command'),targetClass=proof.get('targetClass'),writeSHA256=proof.get('writeSHA256'),
        drawingSHA256=audit.sha,listingSHA256=native.get('listingSHA256'))

def probe_bypass(points,leaf,rails,model):
    """Check a second centreline within the same landing. No change to a door or rail."""
    if len(points)!=4:
        return None
    start,elbow,corner,stop=points
    axis=int(abs(corner[1]-stop[1])>abs(corner[0]-stop[0]))
    k=1-axis
    if abs(corner[k]-stop[k])>.1:
        return None
    low,high=leaf.bounds[k],leaf.bounds[k+2]
    candidates=[]
    from shapely.geometry import box
    walls=[box(*r['bounds'][0][:2],*r['bounds'][1][:2]) for r in model.values()
           if r.get('type') in ('TDbWall','TDbColumn') and r.get('visibleForPlot',True) and r.get('bounds')]
    for sign,edge in ((1,high),(-1,low)):
        # Restrict the detour to the nearest rail end at the entry to the run.
        ends=[p[k] for line in rails for p in line.coords
              if abs(p[axis]-stop[axis])<2 and sign*(p[k]-edge)>0]
        if not ends:
            continue
        along=(min(ends,key=lambda x:abs(x-edge))+edge)/2
        cross=(stop[axis]+leaf.bounds[axis if stop[axis]<leaf.bounds[axis] else axis+2])/2
        if not min(stop[axis],corner[axis])<cross<max(stop[axis],corner[axis]):
            continue
        a,b,c=list(corner),list(corner),list(stop)
        a[k]=b[k]=along
        b[axis]=c[axis]=cross
        path=LineString([start,elbow,a,b,c,stop])
        if not any(path.intersects(o) for o in [leaf,*rails,*walls]):
            candidates.append(dict(points=list(path.coords),leafAndRailGapMM=round(
                min(path.distance(o) for o in [leaf,*rails]),3),passageWidthVerified=None))
    return max(candidates,key=lambda x:x['leafAndRailGapMM'],default=None)
