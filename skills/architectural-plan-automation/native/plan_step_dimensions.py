"""Local 1:75 dimension chains for measurable straight entrance steps."""
import math
from copy import deepcopy

from shapely import STRtree
from shapely.geometry import LineString, box

from plan_annotation_layout import _caption_box
from plan_label_clearance import _scene, _line_boxes, _room_box
from plan_local_stations import _local_component


def _point(axis, along, across):
    return [along, across] if axis==0 else [across, along]


def _measure(step, rows, assigned, openings, *, probing=False):
    """Require matching tread ends, both straight returns, and a single entrance wall face."""
    start, end = step.get('point'),step.get('endPoint')
    if not start or not end or step.get('isRamp') or math.dist(start[:2],end[:2])<1:
        return
    j = int(abs(end[1]-start[1])>abs(end[0]-start[0]))
    k = 1-j
    if abs(end[k]-start[k])>.05:
        return
    sign = 1 if end[j]>start[j] else -1
    def station(p):
        return (p[j]-start[j])*sign
    edges, returns = [], []
    for r in rows:
        h,g = r.get('handle'),r.get('geometry') or {}
        if (assigned.get(h,r.get('layer'))!='A-室外构件' or g.get('visibleForPlot') is False
                or any(g.get('bulges') or ())):
            continue
        if r.get('type')=='AcDbLine' and g.get('a') and g.get('b'):
            a,b = g['a'],g['b']
            if abs(a[j]-b[j])<.05 and abs(a[k]+b[k]-2*start[k])<.1:
                edges.append((station(a),abs(a[k]-b[k]),h))
        if r.get('type')=='AcDbPolyline' and len(g.get('vertices',[]))==2:
            a,b=g['vertices']
            if abs(a[j]-b[j])<.05 and abs(a[k]+b[k]-2*start[k])<.1:
                edges.append((station(a),abs(a[k]-b[k]),h))
        if r.get('type')=='AcDbPolyline' and g.get('closed'):
            pts = g.get('vertices') or []
            footprint = {(round(p[k],3),round(station(p),3)) for p in pts}
            xs,ys = ({xy[i] for xy in footprint} for i in range(2))
            if (len(footprint)==4 and len(xs)==len(ys)==2 and abs(min(ys))<.05 and
                    all(abs(a[0]-b[0])<.05 or abs(a[1]-b[1])<.05 for a,b in zip(pts,pts[1:]+pts[:1]))):
                returns.append((min(xs),max(xs),max(ys),h))
    foot = [(w,h) for s,w,h in edges if abs(s)<.05 and w>1]
    if len(foot)!=1:
        return
    width, origin = foot[0]
    left,right = start[k]-width/2,start[k]+width/2
    ends = [(v[2],v[3]) for v in returns if abs(v[1]-left)<.05]
    others = [(v[2],v[3]) for v in returns if abs(v[0]-right)<.05]
    outlines=[r for r in returns if abs(r[0]-left)<.05 and abs(r[1]-right)<.05]
    # Two mirrored U-returns around paired entry columns. Require the complete
    # equal-pitch run, both source faces and the actual doorway, never just a box.
    if not ends and not others and not probing and step.get('measuredSideReturns'):
        wanted=step['measuredSideReturns']
        if len(wanted)!=2 or len(set(wanted))!=2:return
        pieces=[]
        for handle in wanted:
            obj=next((r for r in rows if r['handle']==handle),{})
            g=obj.get('geometry') or {}
            pts=g.get('vertices',[])
            if (len(pts)!=4 or g.get('closed') or any(g.get('bulges',[]))
                    or assigned.get(handle,obj.get('layer'))!='A-室外构件'
                    or abs(station(pts[1]))>.05 or abs(station(pts[2]))>.05
                    or abs(pts[0][k]-pts[1][k])>.05 or abs(pts[2][k]-pts[3][k])>.05
                    or station(pts[0])<=0 or abs(station(pts[0])-station(pts[3]))>.05):return
            pieces.append((min(p[k] for p in pts),max(p[k] for p in pts),station(pts[0])))
        (u,l,a),(r,v,b)=sorted(pieces)
        if abs(l-left)>.05 or abs(r-right)>.05 or abs(a-b)>.05 or abs(u+v-2*start[k])>.05:return
        run=sorted((s,h) for s,w,h in edges if abs(width-w)<.05 and -.05<=s<=abs(end[j]-start[j]))
        if len(run)<3 or abs(run[0][0])>.05:return
        pitch=run[1][0]-run[0][0]
        if pitch<=0 or any(abs(s-i*pitch)>.05 for i,(s,h) in enumerate(run)):return
        if not any(abs(s-a)<.05 for s,h in run):return
        hosts=[]
        for door in openings:
            if door.get('kind')!='door':continue
            wall=next((w for w in rows if w['handle']==step.get('entranceWall') and w['type']=='TDbWall'),None)
            obj=next((o for o in rows if o['handle']==door['handle']),None)
            if not wall or not obj or len(obj.get('grips',[]))<3:continue
            p,q=obj['grips'][1:3]
            x,y=wall['wallStart'],wall['wallEnd']
            if (max(abs(p[j]-x[j]),abs(q[j]-x[j]),abs(y[j]-x[j]))<.05
                    and max(min(x[k],y[k]),left)<=min(p[k],q[k])<max(p[k],q[k])<=min(max(x[k],y[k]),right)):
                hosts.append((min(station(t) for t in wall['bounds']),door['handle']))
        if len(hosts)!=1 or hosts[0][0]<=abs(end[j]-start[j]):return
        return j,sign,dict(widthMM=v-u,treadWidthMM=pitch,landingDepthMM=hosts[0][0]-run[-1][0],
                           treadLines=len(run)-1,risers=len(run)),dict(outerEdge=origin,
                           treadEdges=[h for s,h in run[1:]],sideReturns=wanted,
                           landingWall=step['entranceWall'],entrance=hosts[0][1])
    if not ends and not others and len(outlines)==1:
        ends=others=[(outlines[0][2],outlines[0][3])]
    if len(ends)!=1 or len(others)!=1 or abs(ends[0][0]-others[0][0])>.05:
        return
    run = ends[0][0]
    treads = sorted((s,h) for s,w,h in edges if abs(w-width)<.05 and .05<s<run-.05)
    if not treads or run<=0 or (not probing and run>abs(end[j]-start[j])+.05):
        return
    count = len(treads)+1
    pitch = run/count
    if pitch<=0 or any(abs(s-n*pitch)>.05 for n,(s,h) in enumerate(treads,1)):
        return
    # A separate U-shaped landing can stop short of the entrance wall.
    if step.get('landingOutline') and len(outlines)==1 and outlines[0][3]==step.get('treadOutline'):
        for r in rows:
            if r.get('handle')!=step['landingOutline'] or assigned.get(r['handle'])!='A-室外构件':
                continue
            g=r.get('geometry',{})
            pts=g.get('vertices',[])
            if len(pts)!=4 or any(g.get('bulges',())) or g.get('visibleForPlot') is False:
                continue
            far=max(map(station,pts))
            actual=sorted((p[k],station(p)) for p in pts)
            corners=sorted((x,y) for x in (left,right) for y in (run,far))
            doors=[c['handle'] for c in openings if c['kind']=='door' and
                   len(c.get('endpoints',()))==2 and all(left<=p[k]<=right and
                   far<=station(p)<=far+width for p in c['endpoints']) and
                   abs(c['endpoints'][0][j]-c['endpoints'][1][j])<.05]
            if (len(doors)==1 and far>run and all(math.dist(a,b)<.05 for a,b in zip(actual,corners))
                    and all(abs(a[k]-b[k])<.05 or abs(a[j]-b[j])<.05 for a,b in zip(pts,pts[1:]))):
                return j,sign,dict(widthMM=width,treadWidthMM=pitch,landingDepthMM=far-run,
                                   treadLines=count,risers=count+1),dict(outerEdge=origin,
                                   treadEdges=[h for _,h in treads],landing=r['handle'],entrance=doors[0])
    # A guide at the origin is insufficient. Identify the actual host and doorway.
    hosts = []
    for r in rows:
        if r.get('type')!='TDbWall' or not r.get('bounds'):
            continue
        a,b = r.get('wallStart'),r.get('wallEnd')
        if not a or not b or abs(a[j]-b[j])>.05 or min(a[k],b[k])>left+.05 or max(a[k],b[k])<right-.05:
            continue
        d = min(station(p) for p in r['bounds'])
        if d>run+.05:
            hosts.append((d,r['handle'],a[j]))
    if not hosts:
        return
    hosts.sort()
    dist,wall,axis = hosts[0]
    if len(hosts)>1 and abs(hosts[1][0]-dist)<.05:
        return
    doors = []
    for c in openings:
        if c.get('kind')!='door' or len(c.get('endpoints') or ())!=2:
            continue
        a,b = c['endpoints']
        if (max(abs(p[j]-axis) for p in (a,b))<.05 and
                min(a[k],b[k])<=start[k]<=max(a[k],b[k]) and
                min(a[k],b[k])>=left-.05 and max(a[k],b[k])<=right+.05):
            doors.append(c['handle'])
    if len(doors)!=1 or (not probing and abs(end[j]-start[j])>=dist):
        return
    measures = dict(widthMM=width,treadWidthMM=pitch,landingDepthMM=round(dist-run,4),
                    treadLines=count,risers=count+1)
    refs = dict(outerEdge=origin,treadEdges=[h for _,h in treads],sideReturns=[ends[0][1],others[0][1]],
                landingWall=wall,entrance=doors[0])
    return j,sign,measures,refs


def _discover(rows,assigned,openings,report):
    """A real step edge may serve only one exterior entrance on its own sheet."""
    facts = {f['handle']:f for f in report.get('openingFacts',()) if f.get('hostSide')=='exterior'}
    candidates = {}
    for r in rows:
        g = r.get('geometry') or {}
        if (r.get('type')!='AcDbLine' or r.get('layer') not in ('STEP','A-室外构件')
                or assigned.get(r['handle'],r['layer'])!='A-室外构件'
                or not g.get('a') or not g.get('b') or g.get('visibleForPlot') is False):
            continue
        a,b = g['a'],g['b']
        axis = int(abs(b[0]-a[0])>abs(b[1]-a[1]))
        if abs(b[axis]-a[axis])>.05:
            continue
        mid = [(p+q)/2 for p,q in zip(a[:2],b[:2])]
        for sign in (-1,1):
            probe = list(mid)
            probe[axis] += sign*2
            edge = dict(point=mid,endPoint=probe)
            result = _measure(edge,rows,assigned,openings,probing=True)
            if not result:
                continue
            _,_,m,refs = result
            h = refs['entrance']
            fact = facts.get(h,{})
            floor = fact.get('floor')
            if not floor or refs['outerEdge']!=r['handle']:
                continue
            edge.update(floor=floor,location=f'{floor}层入口 {h}')
            edge['endPoint'][axis] = mid[axis]+sign*(m['treadLines']*m['treadWidthMM']+
                                                    min(2.8*75,m['landingDepthMM']/2))
            candidates.setdefault(h,[]).append(edge)
    found = []
    for h,options in candidates.items():
        if len(options)!=1:
            report.setdefault('pending',[]).append('入口对应台阶不唯一 '+h)
        else:
            found.append(options[0])
    return sorted(found,key=lambda s:(str(s['floor']),*s['point']))


def _chain(key, floor, view, points, axis, direction, distance):
    points = sorted(points,key=lambda v:v[axis])
    base = list(points[0])
    base[1-axis] += direction*distance
    return dict(key=key,role='local',floor=str(floor),view=view,
                orientation='horizontal' if axis==0 else 'vertical',layer='PUB_DIM',
                points=points,offset=direction*distance*(1 if axis==0 else -1),
                baseline=base,scale=75,fixedExtLen=500)


def _wires(d,axis):
    k = 1-axis
    base = d['baseline'][k]
    sense = 1 if d['points'][0][k]>base else -1
    coords = [p[axis] for p in d['points']]
    yield LineString([_point(axis,coords[0]-115,base),_point(axis,coords[-1]+115,base)])
    for pos in coords:
        yield LineString([_point(axis,pos,base-sense*187.5),_point(axis,pos,base+sense*500)])


def _proposals(axis,sign,step,key,view):
    start = step['point']
    ends = [start[1-axis]+s*step['widthMM']/2 for s in (-1,1)]
    stations = [start[axis]+sign*i*step['treadWidthMM'] for i in range(step['treadLines']+1)]
    stations.append(stations[-1]+sign*step['landingDepthMM'])
    width = [_point(axis,start[axis],v) for v in ends]
    widths = [_chain(key+'-width',step['floor'],view,width,1-axis,-sign,v) for v in (725,700,675,650,625,600)]
    depths = [_chain(key+'-depth',step['floor'],view,[_point(axis,v,x) for v in stations],axis,side,dist)
              for dist in (725,700,675,650,625,600,575,550,525,500)
              for x in ends for side in (-1,1)]
    return widths,depths

def _lettering(d,axis,obstacles):
    """Offset native digit grips only. Keep the original order and all station points."""
    from shapely import box as boxes
    import numpy as np
    base = d['baseline'][1-axis]
    sign = 1 if axis==0 else -1
    ends = [v[axis] for v in d['points']]
    pieces = []
    for a,b in zip(ends,ends[1:]):
        length = b-a
        along = (a+b)/2
        limit = length/2+(375 if length<=1125 else 0)
        # The native 1:75 template has 210 mm high digits. Reserve the full run.
        half = 71*len(f'{length:g}')
        ds,ns = np.meshgrid(np.arange(-min(900,int((limit-1)//25)*25),min(900,int((limit-1)//25)*25)+1,25),
                            np.array([180,*range(200,651,25)]))
        ds,ns = ds.flatten(),ns.flatten()
        u,v = along+ds,base+sign*ns
        candidates = (boxes(u-half,v-105,u+half,v+105) if axis==0 else boxes(v-105,u-half,v+105,u+half))
        blocked = set(obstacles.query(candidates,predicate='dwithin',distance=15)[0])
        choices = [(abs(int(ds[i]))+abs(int(ns[i])-180)*.6,int(ds[i]),int(ns[i]),candidates[i],float(u[i]))
                   for i in range(len(ds)) if i not in blocked]
        if not choices:
            return
        choices.sort(key=lambda q:q[:3])
        pieces.append(choices)
    # The possible neighbours of a short tread label are its adjacent segments.
    paths = [(0,[])]
    for choices in pieces:
        found = []
        for choice in choices:
            for score,path in paths:
                if path and (choice[4]-path[-1][4]<210 or any(t[3].distance(choice[3])<35 for t in path)):
                    continue
                found.append((score+choice[0],path+[choice]))
                break
        if not found:
            return
        paths = sorted(found,key=lambda p:p[0])[:48]
    score,labels = paths[0]
    d.update(fromSegmentCenter=True,textAlongMM=[row[1] for row in labels],
             textNormalMM=[row[2] for row in labels],oppositeText=[])
    return score,[row[3] for row in labels]


def _choose(options,axis,ink,protected):
    best = None
    for d in options:
        wires = list(_wires(d,axis))
        if any(protected.query(w,predicate='dwithin',distance=10).size for w in wires):
            continue
        # Work only with nearby segments for the layout search.
        area = wires[0].buffer(1250).envelope
        local = [g for g in ink if g.intersects(area)]
        solution = _lettering(d,axis,STRtree(local+wires))
        if not solution:
            continue
        score,text = solution
        score += .4*(725-abs(d['offset']))
        if not best or score<best[0]:
            best = score,d,wires,text
    return best


def _obstacles(plan,rows,basis,steps):
    footprints = [_caption_box(c,box) for c in plan['captions'] if c.get('number') and c.get('endpoints')]
    footprints.extend(_room_box(r['center'],r['name']) for r in plan.get('rooms',()))
    for r in rows:
        if r.get('type')=='TDbSymbElevation' and r.get('bounds'):
            a,b = r['bounds']
            footprints.append(box(*a[:2],*b[:2]))
    for step in steps:
        p,q = step.get('point'),step.get('endPoint')
        if not p or not q or step.get('isRamp'):
            continue
        axis = int(abs(q[1]-p[1])>abs(q[0]-p[0]))
        v = list(p[:2])
        v[axis] += -450 if q[axis]>p[axis] else 450
        footprints.append(LineString([v,q[:2]]).buffer(128,cap_style=2))
        if len(step.get('noteLeader') or [])>1:
            footprints.append(LineString([w[:2] for w in step['noteLeader']]))
    grid = [LineString([w['a'][:2],w['b'][:2]]) for w in plan.get('lines',())]
    return [*_scene(plan,rows,basis).geometries,*grid,*_line_boxes(plan),*footprints],footprints


def _auto_note(step,axis,sign,ink,labels):
    """Aim at a real tread. Preserve existing callouts and keep the shelf outside the returns."""
    if axis!=1 or step.get('materialOverride') or step.get('arrowShiftMM'):
        return
    x,y = step['point'][:2]
    width = step['widthMM']
    if width<1400:
        return
    for side in (-1,1):
        tip = [x+side*width*.375,y+sign*.2*step['treadWidthMM']]
        for drop in (335,385,285):
            elbow = [x+side*(width/2+1800),y-sign*drop]
            shelf = [elbow[0]+side*2450,elbow[1]]
            text = box(min(shelf[0],elbow[0]),elbow[1],max(shelf[0],elbow[0]),elbow[1]+470)
            if (not ink.query(text,predicate='dwithin',distance=65).size
                    and not labels.query(LineString([tip,elbow,shelf]),predicate='dwithin',distance=35).size):
                return [tip,elbow,shelf],text


def derive_step_dimensions(plan,basis,rows,report):
    depth = basis['constructionDepth']
    assigned = {v['h']:v['layer'] for v in plan.get('layers',())}
    steps = depth.get('outdoorSteps') or []
    if not steps and not depth.get('noOutdoorStepsBasis'):
        steps = _discover(rows,assigned,plan['captions'],report)
        if steps:
            depth['outdoorSteps'] = steps
            report['discoveredStepLocations'] = [s['location'] for s in steps]
    if not steps:
        return
    by_level = {str(v['floor']):basis['layouts'].index(v['layout'])+1 for v in report['views']}
    records = report.setdefault('stepDimensions',[])
    existing = [d for d in plan['dimensions'] if d.get('role')=='local']
    ink,footprints = _obstacles(plan,rows,basis,steps)
    reserved = []
    for n,step in enumerate(steps,1):
        if step.get('isRamp') or step.get('risers')==1:
            continue
        floor = str(step.get('floor'))
        name = step.get('location') or str(n)
        row = dict(location=name,floor=floor,status='pending')
        records.append(row)
        def pending(reason):
            row['reason'] = reason
            report.setdefault('pending',[]).append(str(name)+' '+reason)
        result = _measure(step,rows,assigned,plan['captions'])
        if not result or floor not in by_level:
            pending('台阶跨度、侧边收口、踏步间距或入口墙面依据不唯一')
            continue
        axis,sign,measures,sources = result
        row.update(measured=measures,sources=sources)
        if any(step.get(k) is not None and (type(step[k]) not in (int,float) or abs(step[k]-v)>.05)
               for k,v in measures.items()):
            pending('本单明确台阶参数与实测冲突，保留原值')
            continue
        step.update(measures)
        if not step.get('noteLeader'):
            note = _auto_note(step,axis,sign,STRtree(ink),STRtree(footprints))
            if note:
                leader,text = note
                step['noteLeader'] = leader
                row['generatedLeader'] = leader
                geometry = [LineString(leader),text]
                footprints.extend(geometry)
                ink.extend(geometry)
            else:
                pending('原图未给引注，未找到可用的踏步说明位置')
                row['notePending'] = True  # independent width/depth evidence remains valid
        if any(_local_component(d['points'],d.get('offset',0),[],[step]) for d in existing):
            row['status']='existing'
            continue
        key = f'{floor}-step-{n}'
        widths,depths = _proposals(axis,sign,step,key,by_level[floor])
        origin = step['point']
        zone = LineString([origin[:2],step['endPoint'][:2]]).buffer(
            measures['widthMM']+measures['landingDepthMM']+1200).envelope
        tree = STRtree(ink)
        local = [ink[i] for i in tree.query(zone)]
        wide = _choose(widths,1-axis,local,STRtree(footprints))
        if not wide:
            pending('台阶宽度未找到安全局部排位')
            continue
        deep = _choose(depths,axis,local+wide[2]+wide[3],STRtree(footprints+wide[3]))
        if not deep:
            pending('踏步和平台整链未找到安全局部排位')
            continue
        for _,dim,wires,text in (wide,deep):
            if not _local_component(dim['points'],dim['offset'],[],[step]):
                raise ValueError('原生台阶测站不一致 '+dim['key'])
            if any(old['key']==dim['key'] for old in plan['dimensions']):
                raise ValueError('重复局部尺寸键 '+dim['key'])
            plan['dimensions'].append(dim)
            basis['dimensions'].append(deepcopy(dim))
            existing.append(dim)
            ink.extend(wires+text)
            footprints.extend(text)
            reserved.append(dim['key'])
        row.update(status='derived',keys=reserved[-2:])
    report['added']['stepDimensions'] = len(reserved)
