"""Same-order clearance for automatic 1:100 plans. All coordinates are in model millimetres."""
from __future__ import annotations

import math
from itertools import product

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon, box

from plan_annotation_layout import _caption_box


def _bounds(r):
    a,b = r['bounds']
    return box(*a[:2],*b[:2])


def _strokes(g):
    if g.get('visibleForPlot') is False:
        return
    for child in g.get('children',()):
        yield from _strokes(child)
    if g.get('vertices') and len(g['vertices'])>=2:
        pts = [p[:2] for p in g['vertices']]
        yield LineString(pts+pts[:1] if g.get('closed') else pts)
    elif g.get('center') and g.get('radius'):
        c,r = g['center'],g['radius']
        if g.get('a') and g.get('sweep'):
            start = math.atan2(g['a'][1]-c[1],g['a'][0]-c[0])
            sweep = g['sweep']
            steps = max(6,math.ceil(abs(sweep)*10))
            yield LineString([(c[0]+r*math.cos(start+i*sweep/steps),c[1]+r*math.sin(start+i*sweep/steps))
                              for i in range(steps+1)])
        else:
            yield Point(c[:2]).buffer(r).boundary
    elif g.get('a') and g.get('b'):
        yield LineString([g['a'][:2],g['b'][:2]])


def _leader_geometry(points,code):
    p,e = points[:2]
    x,y = e[:2]
    hand = 1 if x>p[0]+30 else -1
    width = 755 if code.startswith('KD') else (570 if code.startswith('Y') else 680)
    return (LineString([p[:2],e[:2],[x+hand*160,y]]),
            box(x+hand*180,y-155,x+hand*width,y+155))


def _room_box(p,name,margin=0.):
    w = 140*len(name)+margin
    return box(p[0]-w,p[1]-200-margin,p[0]+w,p[1]+200+margin)


def _line_boxes(plan):
    for d in plan.get('dimensions',()):
        if d.get('role')=='local' and d.get('baseline') and d.get('scale')==75:
            k=int(d['orientation']=='vertical')
            base=d['baseline'][1-k]
            along=d.get('textAlongMM') or [0.]*(len(d['points'])-1)
            normal=d.get('textNormalMM') or [180.]*(len(d['points'])-1)
            for i,(p,q) in enumerate(zip(d['points'],d['points'][1:])):
                pos=[0.,0.]
                pos[k]=(p[k]+q[k])/2+along[i]
                pos[1-k]=base+(1-2*k)*normal[i]
                half=[105.,105.]
                half[k]=63*len(str(round(abs(q[k]-p[k]))))
                yield box(pos[0]-half[0],pos[1]-half[1],pos[0]+half[0],pos[1]+half[1])
                a,b=list(p[:2]),list(q[:2])
                a[1-k]=b[1-k]=base
                yield LineString([a,b])
        if d.get('tier') not in (1,2,3) or not d.get('baseline'):
            continue
        k = 1 if d['orientation']=='horizontal' else 0
        base = d['baseline'][k]
        sign = 1 if base>d['points'][0][k] else -1
        for pt in d['points']:
            a,b = list(pt[:2]),list(pt[:2])
            a[k],b[k] = pt[k]+sign*1800,base+sign*250
            yield LineString([a,b])
        a,b = list(d['points'][0][:2]),list(d['points'][-1][:2])
        a[k] = b[k] = base
        yield LineString([a,b])


def _scene(plan,rows,basis):
    retired = {x['h'] for x in plan.get('retire',())}
    # Include layer-zero geometry that will be printed after the source assignments.
    assigned = {x['h']:x['layer'] for x in plan.get('layers',())}
    stroke_layers = {'FURNITURE','DETAIL','ROOF','STEP','RAILING','STAIR','LANDSCAPE',
                     'A-家具','A-洁具、厨具','A-屋面','A-室外构件','A-楼梯','A-栏杆'}
    ink,objects = [],[]
    offsets={h:t['displacement'] for t in plan.get('referenceGroupMoves',()) for h in t['handles']}
    from shapely.affinity import translate
    for row in rows:
        if (not row.get('bounds') or row['handle'] in retired
                or (row.get('geometry') or {}).get('visibleForPlot') is False):
            continue
        typ = row['type']
        layer = assigned.get(row['handle'],row.get('layer'))
        if layer=='参考-原图框':
            continue
        if typ in ('TDbWall','TDbOpening','TDbColumn','TDbSymbElevation'):
            objects.append(_bounds(row))
        elif layer in stroke_layers:
            strokes = list(_strokes(row.get('geometry') or {}))
            if not strokes and typ=='AcDbBlockReference':
                strokes.append(_bounds(row))
            if row['handle'] in offsets:
                strokes=[translate(g,*offsets[row['handle']][:2]) for g in strokes]
            ink.extend(strokes)
    ac = basis.get('indoorAC') or {}
    for system in ac.get('systems',()):
        for c in system.get('candidates',()):
            if len(c.get('body') or ())>=3:
                objects.append(Polygon(c['body']))
    for slot in ac.get('slots',{}).values():
        if len(slot.get('frame') or ())>=3:
            objects.append(Polygon(slot['frame']))
    for h in basis['constructionDepth'].get('waterHeaters',()):
        if h.get('center') and h.get('boxSizeMM'):
            objects.append(Point(h['center'][:2]).buffer(max(h['boxSizeMM'])/2))
    # Reserve the printed triangle, text and slope annotation before searching for room names.
    for level in plan.get('datums',()):
        if level.get('point'):
            x,y=level['point'][:2]
            objects.append(box(x-310,y-15,x+1260,y+725))
    for zone in basis['constructionDepth'].get('drainageZones',()):
        if zone.get('arrowStart') and zone.get('arrowEnd'):
            start,end=zone['arrowStart'][:2],zone['arrowEnd'][:2]
            objects.append(LineString([start,end]).buffer(75))
            x,y=start
            sign=1 if start[0]>end[0] else -1
            objects.append(box(x-sign*25,y-220,x+sign*485,y+220))
    return STRtree(ink+objects)


def _touches(tree,outline,mm):
    return tree.query(outline,predicate='dwithin',distance=mm).size>0


def _outward(point,fl,views):
    v = next((item for item in views if item['floor']==str(fl)),None)
    if not v:
        return None
    env = v['axisEnvelope']
    distances = sorted((abs(point[j%2]-edge),j) for j,edge in enumerate(env))
    if distances[1][0]-distances[0][0]<1:
        return None
    j = distances[0][1]
    return [(1 if j>=2 else -1) if i==j%2 else 0 for i in range(2)]


def _equipment(plan,basis,scene,grid,captions,report,reserved=None):
    ac = basis.get('indoorAC') or {}
    # The KD hole need not be centred on its outdoor block. Keep the actual
    # AC text zone clear even where the leader may cross the frame outline.
    ac_text = []
    for slot in ac.get('slots',{}).values():
        if len(slot.get('frame') or ()) != 4:
            continue
        centre = Polygon(slot['frame']).centroid
        dx,dy = (slot.get('outdoorLabelLayout') or {}).get('textCenterOffsetMM',(0,0))
        ac_text.append(Point(centre.x+dx,centre.y+dy).buffer(float(slot.get('textHeight') or 200)))
    letter_zones = STRtree(ac_text)
    depth = basis['constructionDepth']
    pending = []
    occupied = [_room_box(job['center'],job['name']) for job in plan.get('rooms',())]
    fixed = []
    for system in ac.get('systems',()):
        for c in system.get('candidates',()):
            if c.get('kd') and c.get('hole'):
                pending.append((c,c['kd'],c['hole'],c.get('normal')))
    for h in [*depth.get('kitchenBathHoles',()),*depth.get('rainwaterPipes',())]:
        p = h.get('point')
        code = h.get('tag') or h.get('code')
        if not p or h.get('pending') or h.get('freeDrainage') or not code:
            continue
        if code=='PD1' and not h.get('leader'):
            continue
        pending.append((h,code,p,h.get('labelNormal') or _outward(p,h.get('floor'),report['views'])))
    reroute={}
    for h,code,p,_ in pending:
        lead=h.get('leader') or []
        if len(lead)>=2 and code.startswith('PD') and not h.get('leaderLocked') and (
                not h.get('labelAt') or h['labelAt']==lead[-1]):
            stroke,label=_leader_geometry(lead,code)
            if _touches(captions,stroke,.01) or _touches(captions,label,.01):
                # A pre-drawn elbow is only a preference. Keep its host side and hole centre.
                angle=h.get('rotation',0)
                k=int(abs(math.cos(angle))>abs(math.sin(angle)))
                if abs(lead[1][k]-p[k])>30 and abs(math.sin(2*angle))<.01:
                    normal=[0,0]
                    normal[k]=1 if lead[1][k]>p[k] else -1
                    reroute[id(h)]=normal
                    continue
        if len(lead)>=2:
            stroke,label = _leader_geometry(h['leader'],code)
            occupied.append(label)
            fixed.append(stroke)
    jobs = []
    for h,code,p,normal in pending:
        if id(h) in reroute:
            normal=reroute[id(h)]
            if callable(reserved):
                frames,kd=reserved()
                reserved=STRtree([*frames,*kd])
        elif h.get('leader') or h.get('labelAt'):
            continue
        if (not normal or len(normal)<2 or max(abs(x) for x in normal[:2])<.99
                or min(abs(x) for x in normal[:2])>.01):
            report['pending'].append(f'{code} 无可靠正交外向依据，保留待核')
            continue
        axis = 0 if abs(normal[0])>abs(normal[1]) else 1
        direction = 1 if normal[axis]>0 else -1
        if code.startswith('KD'):
            lengths,offsets,shelf = (780,880,980,1180,1350,1540,620,480),(510,690,840,1050,1280,260,160),560
        elif code.startswith('Y'):
            lengths,offsets,shelf = (470,600,770,890,1050,1270),(400,520,680,900,1120,1440),550
        else:
            lengths,offsets,shelf = (650,800,910,1030,1180,440,380,320),(460,550,720,880,1050,1250,1450,1650,1850),610
        local = Point(p[:2]).buffer(3200)
        nearby = [o for o in occupied if local.intersects(o)]
        leaders = [o for o in fixed if local.intersects(o)]
        # For each unlocked KD, route around the actual outdoor corner where
        # possible. Letter clearance and other collision checks still win.
        frame = (ac.get('slots',{}).get(h.get('slot'),{}).get('frame',[])
                 if code.startswith('KD') else [])
        trial_frame = Polygon(frame) if len(frame)==4 else None
        options = []
        for n,t,sign in product(lengths,offsets,(1,-1)):
            e = list(p[:2])
            e[axis] += direction*n
            e[1-axis] += sign*t
            hand = 1 if e[0]>p[0]+30 else -1
            tail = [e[0]+hand*shelf,e[1]]
            stroke,label = _leader_geometry([p,e],code)
            risk = (_touches(scene,label,65) or _touches(grid,label,75) or _touches(captions,label,105)
                    or _touches(captions,stroke,45) or any(o.distance(label)<110 or o.distance(stroke)<50
                                                          for o in nearby)
                    or any(o.distance(label)<50 for o in leaders))
            if id(h) in reroute and (_touches(captions,stroke,75) or _touches(captions,label,105)
                    or reserved is not None and (_touches(reserved,stroke,45) or _touches(reserved,label,110))):
                continue
            penalty = 0
            penalty += 90*_touches(grid,stroke,20) + 400*_touches(grid,label,100)
            penalty += 60*abs(n-t)/max(n,t)
            penalty += abs(n-lengths[0])*.22+abs(t-offsets[0])*.12
            if trial_frame is not None:
                penalty += 500 * max(0., 40. - trial_frame.distance(stroke)) / 40.
            crosses_ac = _touches(letter_zones,stroke,10)
            if any(stroke.crosses(o) or stroke.overlaps(o) for o in leaders):
                continue
            options.append((crosses_ac, risk, penalty, e,tail,stroke,label))
        if not options and id(h) in reroute:
            report['pending'].append('同侧引线缺少净空，保留原位 '+code+' '+str(p))
            line,text=_leader_geometry(h['leader'],code)
            fixed.append(line)
            occupied.append(text)
            continue
        if not options:
            raise ValueError('引线均与已排引线相交，需调整 '+code+' '+str(p))
        crosses_ac,risk,_,elbow,end,line,text = min(options,key=lambda item:item[:3])
        risk = risk or crosses_ac
        h.update(leader=[list(p[:2]),elbow,end],labelAt=end)
        jobs.append(dict(code=code,point=p[:2],elbow=elbow,review=risk))
        if trial_frame is not None and line.intersects(trial_frame):
            jobs[-1].update(slot=h['slot'], frameCrossMM=round(line.intersection(trial_frame).length,2))
        occupied.append(text)
        fixed.append(line)
        if risk:
            report['pending'].append(f'{code} 周边拥挤，保留设备定位并复核引注 {p[:2]}')
    report['equipmentLabels'] = jobs
    return fixed,occupied[len(plan.get('rooms',())):]


def _terrace(job,rows,report):
    proofs = report['terracePlacement'].get(str(job['floor']),{})
    for edge in proofs.values():
        if edge.get('label')!=job['h']:
            continue
        outline = [edge['outer'],*edge['returns']]
        lines = [r for r in rows if r['handle'] in outline and r.get('bounds')]
        if len(lines)==3:
            coords = [v for r in lines for v in r['bounds']]
            return box(min(p[0] for p in coords),min(p[1] for p in coords),
                       max(p[0] for p in coords),max(p[1] for p in coords))
    return None


def _rooms(plan,basis,rows,obstacles,report):
    from ac_placement import floor_model
    cells_by_floor = {}
    jobs = plan['rooms']
    sources = {r['handle']:r for r in rows}
    # A short partition may not split a polygonized open space into two cells.
    # Reject a relocation across its actual axis, even in the same large cell.
    dividers = STRtree([LineString([r['wallStart'][:2],r['wallEnd'][:2]]) for r in rows
                        if r.get('type')=='TDbWall' and r.get('wallStart') and r.get('wallEnd')])
    anchors = [Point(j['center'][:2]) for j in jobs]
    labels = [_room_box(j['center'],j['name']) for j in jobs]
    moves = []
    for i,job in enumerate(jobs):
        source = sources.get(job.get('h'))
        if not source or job.get('locked') or not _touches(obstacles,labels[i],8):
            continue
        if source['layer']!='A-房间名称' and not (
                source['layer']=='PUB_TEXT' and source['type'] in ('AcDbText','AcDbMText')
                and source.get('geometry',{}).get('value')==job['name']):
            continue
        origin = anchors[i]
        floor = str(job['floor'])
        if floor not in cells_by_floor:
            cells_by_floor[floor] = floor_model(rows,floor,basis.get('indoorAC') or {})[-1]
        candidates = [g for g in cells_by_floor[floor] if g.contains(origin)]
        cell = candidates[0] if len(candidates)==1 else _terrace(job,rows,report)
        if cell is None and job['name'] in ('阳台','露台'):
            decks=[box(*z['bounds'][0][:2],*z['bounds'][1][:2])
                   for z in basis['constructionDepth'].get('drainageZones',())
                   if z.get('bounds') and str(z['floor'])==floor and z.get('kind')==job['name']]
            covering=[area for area in decks if area.contains(origin)]
            if len(covering)==1:
                cell=covering[0]
        if cell is None or not cell.contains(origin) or not cell.is_valid:
            report['pending'].append('房名缺少唯一的本层边界，保持原位 '+job['h'])
            continue
        siblings = [p for j,p in enumerate(anchors) if j!=i and cell.contains(p)]
        nearby = [label for j,label in enumerate(labels) if j!=i and origin.distance(label)<3800]
        target = cell.centroid if not siblings and cell.contains(cell.centroid) else origin
        # Prefer the room centre. A move may not cross a wall or switch activity zones.
        limit = min(2200,max(900,math.sqrt(cell.area)*.80))
        start = job['center'][:2]
        offsets = [(dx,dy) for dx in range(-2100,2101,100) for dy in range(-2100,2101,100)
                   if 0<dx*dx+dy*dy<=limit*limit]
        def rank(pair):
            dx,dy = pair
            return (math.hypot(dx,dy)+.68*math.hypot(start[0]+dx-target.x,start[1]+dy-target.y),
                    abs(dx),abs(dy))
        # A full-width caption between a door and a cabinet can have less than
        # 100 mm of lateral play. Include the centre of the actual room strip.
        for i_axis in (0,1):
            delta=cell.centroid.coords[0][i_axis]-start[i_axis]
            for shift in range(-2100,2101,50):
                if 0<delta**2+shift**2<=limit**2:
                    offsets.append((shift,delta) if i_axis else (delta,shift))
        options = sorted(offsets,key=rank)
        for dx,dy in options:
            pos = [start[0]+dx,start[1]+dy]
            label = _room_box(pos,job['name'],12)
            if not cell.covers(label) or _touches(obstacles,label,20):
                continue
            if any(label.distance(o)<100 for o in nearby):
                continue
            center = Point(pos)
            path=LineString([start,pos])
            if (not cell.covers(path) or dividers.query(path,predicate='intersects').size or
                    any(o.distance(center)<=origin.distance(center) for o in siblings)):
                continue
            job['center'] = pos
            labels[i] = label
            moves.append(dict(handle=job['h'],name=job['name'],floor=floor,source=start,
                              target=pos,cellBounds=list(cell.bounds)))
            break
        else:
            report['pending'].append('未找到同一房间内的空白区域，原位保留 '+job['h'])
    report['roomTextMoves'] = moves


def _share_deck(plan,basis,rows,d,z,grid,captions,symbol,report):
    # Only the original, unique terrace name, its slope and a provisional datum.
    jobs=[r for r in plan.get('rooms',()) if z.contains(Point(r['center']))]
    if len(jobs)!=1 or jobs[0].get('locked') or not any(n in jobs[0]['name'] for n in ('休闲','阳台','露台','室外')):return False
    room=jobs[0]
    depth=basis['constructionDepth']
    areas=[r for r in depth['drainageZones'] if r.get('bounds') and
           box(*r['bounds'][0][:2],*r['bounds'][1][:2]).equals(z)]
    if len(areas)!=1:return False
    zone=areas[0]
    if zone.get('locked') or not zone.get('arrowStart') or not zone.get('arrowEnd'):return False
    a,b=zone['arrowStart'],zone['arrowEnd']
    if abs(a[1]-b[1])>.01:return False
    stripped=dict(basis,constructionDepth=dict(depth,drainageZones=[r for r in depth['drainageZones'] if r is not zone]))
    fixed=STRtree([*_scene(dict(plan,datums=[v for v in plan['datums'] if v is not d]),rows,stripped).geometries,
                   *captions,*(_room_box(v['center'],v['name']) for v in plan['rooms'] if v is not room)])
    lines=STRtree(grid)
    x,y=d['point'];rx,ry=room['center'];sign=1 if a[0]>b[0] else -1
    pinned=d.get('basis')=='provisional-offset'
    def fit(u,v,cx,cy,mark,caption,shifts,clearance):
        if pinned and (u!=x or v!=y):return False
        for shift,lift in shifts:
            arrow=box(min(b[0],a[0]+sign*500)+shift,a[1]+lift-155,
                      max(b[0],a[0]+sign*500)+shift,a[1]+lift+155)
            if (not z.contains(arrow) or _touches(fixed,arrow,55) or _touches(lines,arrow,55)
                    or min(arrow.distance(mark),arrow.distance(caption))<clearance):continue
            room['center']=[cx,cy]
            d['point']=[u,v]
            zone.update(arrowStart=[a[0]+shift,a[1]+lift],arrowEnd=[b[0]+shift,b[1]+lift])
            report.setdefault('datumMoves',[]).append(dict(floor=d['floor'],before=[x,y],after=d['point'],
                room=room['h'],labelDelta=[cx-rx,cy-ry],slopeDelta=[shift,lift]))
            return True
        return False
    for dx,dy in sorted(product(range(-200,201,25),range(-75,76,15)),key=lambda s:math.hypot(*s)):
        if pinned and (dx or dy):continue
        u,v=x+dx,y+dy
        mark=symbol(u,v)
        text=box(u+100,v+395,u+1260,v+725)
        if (not z.covers(mark) or _touches(fixed,mark,40) or _touches(lines,text,80) or
            any(mark.distance(Polygon(s['frame']))<105 for s in (basis.get('indoorAC') or {}).get('slots',{}).values() if s.get('frame'))):continue
        for slide,lift in product((0,60,-60,120,-120),range(50,301,25)):
            caption=_room_box([rx+slide,ry+lift],room['name'])
            if (not z.contains(caption) or _touches(fixed,caption,30)
                or caption.distance(mark)<50 or _touches(lines,caption,28)):continue
            if fit(u,v,rx+slide,ry+lift,text,caption,product((0,),range(0,251,20)),102):return True
    # Narrow deck: put the shorter name underneath the condenser and the
    # taller datum in the adjoining bay. Translate the entire slope arrow.
    half=140*len(room['name'])
    for side in (1,-1):
        for gap in (140,110,90,80):
            cx=(z.bounds[0]+120+gap+half if side>0 else z.bounds[2]-120-gap-half)
            u=cx+side*(half+gap)+(310 if side>0 else -1260)
            v=z.centroid.y-365
            mark=symbol(u,v)
            if (not z.contains(mark) or _touches(fixed,mark,65) or _touches(lines,mark,70)
                or any(mark.distance(Polygon(s['frame']))<155 for s in (basis.get('indoorAC') or {}).get('slots',{}).values() if s.get('frame'))):continue
            for cy in ((y+200,y+150,y+250,y+350,y+400) if pinned else (y+400,y+450,y+350)):
                caption=_room_box([cx,cy],room['name'])
                if not z.contains(caption) or _touches(fixed,caption,60) or _touches(lines,caption,50):continue
                if fit(u,v,cx,cy,mark,caption,product((0,80,-80,140,-140),(-200,0,-100,100)),80):return True
    return False


def _clear_datums(plan,basis,rows,grid,captions,report):
    # Only provisional, level areas with a unique containing drainage zone.
    frames=[Polygon(slot['frame']) for slot in (basis.get('indoorAC') or {}).get('slots',{}).values()
            if len(slot.get('frame',()))==4]
    def symbol(x,y):
        return Polygon([(x,y),(x-310,y+310),(x+100,y+310),(x+100,y+725),
                        (x+1260,y+725),(x+1260,y+290),(x+310,y+290)])
    for d in plan.get('datums',()):
        pinned=d.get('basis')=='provisional-offset'
        if (not pinned and d.get('basis')!='derived') or d.get('locked') or not d.get('point') or not d.get('offsetMM'):
            continue
        x,y=d['point'][:2]
        rect=symbol(x,y)
        overlap=pinned and any(_room_box(r['center'],r['name']).distance(rect)<50 for r in plan.get('rooms',()))
        if not overlap and all(rect.distance(frame)>=110 for frame in frames):
            continue
        zones=[box(*r['bounds'][0][:2],*r['bounds'][1][:2]) for r in basis['constructionDepth'].get('drainageZones',())
               if str(r.get('floor'))==str(d.get('floor')) and r.get('bounds')]
        zones=[z for z in zones if z.covers(rect)]
        if len(zones)!=1:
            continue
        if pinned:
            if not _share_deck(plan,basis,rows,d,zones[0],grid,captions,symbol,report):
                report['pending'].append('试排表测点固定，未能避开房名、坡向或外机 '+str(d['point']))
            continue
        other=dict(plan,datums=[r for r in plan['datums'] if r is not d])
        lines=STRtree(grid)
        obstacles=STRtree([*_scene(other,rows,basis).geometries,*captions,
                           *(_room_box(r['center'],r['name']) for r in plan.get('rooms',()))])
        steps=range(-300,301,25)
        for dx,dy in sorted(product(steps,repeat=2),key=lambda v:math.hypot(*v)):
            target=symbol(x+dx,y+dy)
            text=box(x+dx+100,y+dy+395,x+dx+1260,y+dy+725)
            if (zones[0].covers(target) and not _touches(obstacles,target,50)
                    and all(target.distance(frame)>=105 for frame in frames)
                    and not _touches(lines,text,80) and all(g.intersects(rect) for g in lines.geometries.take(
                        lines.query(target,predicate='intersects')))):
                d['point']=[x+dx,y+dy]
                report.setdefault('datumMoves',[]).append(dict(floor=d['floor'],before=[x,y],after=d['point']))
                break
        else:
            if not _share_deck(plan,basis,rows,d,zones[0],grid,captions,symbol,report):
                report['pending'].append('标高与外机净距偏小，同一区域未找到安全位置 '+str(d['point']))


def place_labels(plan,basis,rows,report,*,auto_rooms,reservations=None):
    grid = [LineString([s['a'][:2],s['b'][:2]]) for s in plan.get('lines',())]
    grid.extend(_line_boxes(plan))
    captions = [_caption_box(c,box) for c in plan.get('captions',())
                if c.get('number') and len(c.get('endpoints') or ())==2]
    _clear_datums(plan,basis,rows,grid,captions,report)
    scene = _scene(plan,rows,basis)
    leaders,labels = _equipment(plan,basis,scene,STRtree(grid),STRtree(captions),report,reservations)
    if auto_rooms:
        obstacles = STRtree([*scene.geometries,*grid,*captions,*leaders,*labels])
        _rooms(plan,basis,rows,obstacles,report)


# Secondary placement relies on the final door deltas, assigned layers and note viewports.
def _direction_marks(plan,rows,blocks,report):
    from shapely.affinity import translate
    from plan_door_pair_trial import _estimate
    walls=[v for v in rows.values() if v['type']=='TDbWall']
    marks={}
    for item in plan.get('layers',()):
        if item['layer']!='DIM_SYMB' or item['h'] not in rows:continue
        g=rows[item['h']].get('geometry') or {}
        if g.get('closed') or any(g.get('bulges',())):continue
        if g.get('type') in ('AcDbLine','AcDbPolyline'):
            for path in _strokes(g):
                if len(path.coords)==2:marks[item['h']]=path
    if not marks:return
    doors={c['handle']:_estimate(c,rows[c['handle']],walls) for c in plan['captions']
           if c.get('number') and c.get('endpoints') and c.get('handle') in rows}
    used={h for m in plan.get('referenceGroupMoves',()) for h in m['handles']}
    for h,stem in marks.items():
        if h in used or stem.length<1000:continue
        p,q=map(Point,stem.coords)
        axis=int(abs(q.x-p.x)>abs(q.y-p.y))
        if abs(p.coords[0][axis]-q.coords[0][axis])>.01:continue
        # Only a T-junction with two pointed arms. A survey line or a simple leader is fixed.
        cross=[v for v in marks.values() if v!=stem and p.distance(v)<.01 and
               abs(v.bounds[3-axis]-v.bounds[1-axis])<.01 and v.length>1000 and v.boundary.distance(p)>200]
        def heads(t):
            return [k for k,v in marks.items() if 100<v.length<500 and t.distance(v.boundary)<.01
                    and min(v.bounds[j+2]-v.bounds[j] for j in (0,1))>25]
        if len(cross)!=1 or len(heads(q))!=1 or not any(heads(Point(v)) for v in cross[0].coords):continue
        head=heads(q)[0]
        conflict=[k for k,v in doors.items() if v and v[1]==axis and v[0].intersects(stem)]
        if len(conflict)!=1 or head in used or len({k for k,v in marks.items() if v.distance(q)<.01})!=2:continue
        from shapely import union_all
        pair=union_all([stem,marks[head]])
        # Keep both tips in their original spaces, never introduce another wall crossing.
        free=STRtree([v[0] for v in doors.values() if v]+[o for o in blocks.geometries if not o.intersects(pair) or (o.geom_type!="Polygon" and o.bounds[3-axis]-o.bounds[1-axis]>.01)])
        for s in range(20,801,20):
            for sign in (1,-1):
                delta=[0,0];delta[axis]=s*sign
                if translate(p,*delta).distance(cross[0])>.01 or translate(p,*delta).distance(cross[0].boundary)<200:continue
                if _touches(free,translate(pair,*delta),30):continue
                if any(_bounds(r).intersects(LineString([q,translate(q,*delta)])) for r in walls):continue
                plan.setdefault('referenceGroupMoves',[]).append(dict(layer='DIM_SYMB',handles=[h,head],displacement=delta))
                report.setdefault('directionMoves',[]).append(dict(door=conflict[0],shaft=h,head=head,delta=delta))
                break
            else:continue
            break


def _numbered(job,tree):
    # Mixed FY_HZ runs at 4 mm. Fit one line first. Only a parenthesized ordinal
    # may be raised, and the native writer must group it with its room name.
    import re
    m=re.fullmatch(r'([一-龥]{2,5})\([0-9]\)',job['name'])
    if not m:return
    x,y=job['center']
    w=140*len(m[1])-30
    def shape(a,b,half):return box(a-half,b-200,a+half,b+200)
    def safe(area,margin):return not _touches(tree,area,margin)
    def clear(a,b):
        return safe(shape(a,b,w+300),28) or (
            safe(shape(a,b,w+300),0) and safe(shape(a,b,w+280),12))
    if safe(shape(x,y,w+300),0):return
    # A thin diagonal may enter the blank margin of an end character. Keep
    # the ink core clear and require the actual glyph check on the printed page.
    offsets=sorted(product(range(-300,301,20),range(-200,201,20)),key=lambda p:math.hypot(*p))
    for dx,dy in offsets:
        if clear(x+dx,y+dy):
            job['center']=[x+dx,y+dy]
            return
    if m[1].startswith('卫'):
        # The FY_HZ first glyph is open above its left shoulder.
        for dx,dy in sorted(product(range(-72,73,12),repeat=2),key=lambda q:math.hypot(*q)):
            a,b=x+dx,y+dy
            left=a-w-300
            if (safe(box(left+60,b-200,a+w+300,b+200-50),22) and safe(box(left+55,b-195,left+160,b+145),24)
                and safe(box(left+205,b-200,a+w+300,b+200),30)):
                job['center']=[a,b]
                return
    for dx,dy in offsets:
        a,b=x-w*.8+dx,y+dy
        if not safe(box(a-w,b-189,a+w,b+189),20):continue
        for up,gap in product(range(80,221,10),(55,45,75)):
            c=a+w+250+gap
            if safe(shape(c,b+up,250),24):
                job.update(center=[a,b],indexAt=[c,b+up])
                return
    # Last fit for 卫: keep the FY_HZ stem and both caps clear, let only
    # a single horizontal thin line end in its open left space. Keep the
    # ordinal on the same baseline as a grouped native text, then check PDF.
    if not m[1].startswith('卫'):return
    w-=5
    for dx in sorted(range(-340,-109,4),key=lambda d:abs(d+220)):
        a=x+dx
        left=a-w
        hits=tree.query(box(left-32,y-175,left+65,y+175))
        for j in hits:
            line=tree.geometries[j]
            if line.geom_type!='LineString' or line.bounds[3]-line.bounds[1]>.1:continue
            b=line.bounds[1]
            c=a+w+32+250
            if (left-35<=line.bounds[2]<=left+58 and safe(box(left+90,b-190,a+w,b+190),30)
                and safe(box(left,b+84,left+100,b+190),30)
                and safe(box(left,b-190,left+100,b-84),30)
                and safe(shape(c,b,250),26)
                and len(tree.query(box(left-28,b-84,left+90,b+84),predicate='intersects'))==1):
                job.update(center=[a,b],indexAt=[c,b])
                return


def _note_index(plan,basis,rows,ink,report):
    import re
    occupied=[_room_box(j['center'],j['name']) for j in plan.get('nativeLabels',())]
    steps=sorted(product(range(-1000,1001,25),repeat=2),key=lambda p:math.hypot(*p))
    skip={r.get('h') for k in ('layers','retire','rooms','nativeLabels') for r in plan.get(k,())}
    skip.update(h for t in plan.get('referenceGroupMoves',()) for h in t['handles'])
    skip.update(r['handle'] for r in basis['dailyDetails'].get('originalNotes',()))
    walls=STRtree([_bounds(r) for r in rows.values() if r['type']=='TDbWall' and r.get('bounds')])
    labels=[]
    codes={}
    for panel in plan.get('panels',()):
        if not all(panel.get(k) for k in ('center','width','height','sourceNoteViews')):continue
        cx,cy=panel['center'][:2]
        views=[v for v in panel.get('sourceNoteViews',()) if v['width']>=92 and v['height']>=100]
        if len(views)!=1:continue
        # Use the blank column in the existing notes viewport. Keep every original table entity.
        view=views[0];sx,sy=view['center']
        right=sx+view['width']*50-250
        top=sy+view['height']*50-4500
        offsets={h:j['displacement'] for j in plan.get('referenceGroupMoves',()) for h in j['handles']}
        from shapely.affinity import translate
        page=STRtree([translate(_bounds(r),*offsets.get(h,(0,0))) for h,r in rows.items() if r.get('bounds')
                      and (h in offsets or (r.get('layer') in ('PUB_TEXT','A-表格') and h not in skip))])
        for h,r in rows.items():
            g=r.get('geometry') or {};name=(g.get('value') or '').strip()
            if (h in skip or r.get('layer')!='PUB_TEXT' or r['type'] not in ('AcDbMText','AcDbText')
                or g.get('visibleForPlot') is False or not 0<g.get('height',0)<400 or not g.get('position')
                or not re.fullmatch(r'冰箱|蒸箱烤箱|洗衣机|扫地机器人|[定订]制铝合金门及门套',name)):continue
            x,y=g['position'][:2]
            if abs(x-cx)>panel['width']*50-300 or abs(y-cy)>panel['height']*50-300:continue
            n=1+sum(v['layout']==panel['name'] for v in labels)
            key=codes.setdefault(name,'Z'+str(len(codes)+1))
            if len(key)>2 or any(t['layout']==panel['name'] and t['code']==key for t in labels):continue
            if n>9 or any((v.get('geometry') or {}).get('value')==key for v in rows.values()):continue
            yy=top-(n-1)*700;left=right-3600
            strip=box(left-100,yy-280,right,yy+280)
            if n==1:strip=box(left-100,yy-280,right,yy+980)
            if left<sx-view['width']*50+120 or yy-280<sy-view['height']*50+120 or _touches(page,strip,40):continue
            if r['type']=='AcDbMText' and len(r.get('grips',()))>=3:
                a,b,c=r['grips'][:3]
                z=min(.5,.52*len(name)*g['height']/max(math.dist(a,b),1))
                x,y=[b[i]+z*(a[i]-b[i])+.5*(c[i]-a[i]) for i in (0,1)]
            for margin,(dx,dy) in product((75,18),steps):
                pt=[round(x+dx),round(y+dy)]
                rect=box(pt[0]-180,pt[1]-200,pt[0]+180,pt[1]+200)
                if _touches(ink,rect,margin) or any(rect.distance(v)<100 for v in occupied):continue
                if _touches(walls,LineString([(x,y),pt]),0):continue
                break
            else:
                report['pending'].append('旧注无就近索引净空，保留原文 '+h)
                continue
            occupied.append(rect)
            entries=[(key,pt,None),(key,[left+200,yy],None),(name,[left+680+140*len(name),yy],h)]
            if n==1:entries.append(('原图注记',[left+600,yy+700],None))
            for text,pos,source in entries:
                label=dict(name=text,center=pos,targetLayer='PUB_TEXT')
                if source:label.update(h=source)
                plan.setdefault('nativeLabels',[]).append(label)
                basis['dailyDetails']['labels'].append(dict(label))
            labels.append(dict(handle=h,name=name,layout=panel['name'],code=key,anchor=[x,y],tag=pt,legend=[left,yy]))
            skip.add(h)
    if labels:report['noteIndex']=labels

def sync_datum_positions(plan,evidence,moves):
    # Coordinates may follow an unambiguous layout move. A level or its provenance never may.
    for m in moves:
        targets=[r for r in plan.get('datums',()) if r.get('basis')=='derived' and not r.get('locked')
                 and not r.get('sourceHandle') and r.get('floor')==m['floor'] and r.get('point')==m['after']]
        if len(targets)!=1:continue
        original=dict(targets[0],point=m['before'])
        matches=[r for r in evidence.get('datums',()) if r==original]
        if len(matches)==1:
            matches[0]['point']=list(m['after'])


def finish_clearance(plan,basis,rows,report):
    if not report or not plan.get('panels') or plan.get('sourceGuard'):return
    from shapely.affinity import translate
    by={v['handle']:v for v in rows}
    retired={v['h'] for v in plan.get('retire',())}
    # Model the real leaf, including its arc after a jamb move, instead of its whole rectangle.
    offsets={v['handle']:v['delta'] for v in plan.get('openingMoves',())}
    pieces=list(_scene(plan,[r for r in rows if r['type']!='TDbOpening'],basis).geometries)
    for r in rows:
        if r['type']=='TDbOpening' and r['handle'] not in retired and r.get('bounds'):
            parts=list(_strokes(r.get('geometry') or {})) or [_bounds(r)]
            pieces.extend(translate(g,*offsets.get(r['handle'],(0,0))) for g in parts)
    pieces.extend(LineString([g['a'][:2],g['b'][:2]]) for g in plan.get('lines',()))
    for hole in basis['constructionDepth'].get('kitchenBathHoles',()):
        if hole.get('leader') and hole.get('code'):
            pieces.extend(_leader_geometry(hole['leader'],hole['code']))
            pieces.append(Point(hole['point'][:2]).buffer(210))
    pieces.extend(_room_box(j['center'],j['name']) for j in plan.get('nativeLabels',()))
    _direction_marks(plan,by,STRtree(pieces),report)
    pieces.extend(_caption_box(c,box).buffer(28) for c in plan.get('captions',()) if c.get('number') and c.get('endpoints'))
    shifts={h:item['displacement'] for item in plan.get('referenceGroupMoves',()) for h in item['handles']}
    hatches={}
    for item in plan.get('layers',()):
        h=item['h']
        if h not in by or not by[h].get('bounds') or h in retired:continue
        if item['layer']=='DIM_SYMB':
            pieces.extend(translate(g,*shifts.get(h,(0,0))) for g in _strokes(by[h].get('geometry') or {}))
        if item['layer']=='A-PUB-HATCH' and by[h]['type']=='AcDbHatch':hatches[h]=_bounds(by[h])
    jobs=plan.get('rooms',())
    labels=[_room_box(r['center'],r['name']) for r in jobs]
    for i,job in enumerate(jobs):
        if job.get('locked') or job.get('rotation') or job.get('h') not in by:continue
        source=by[job['h']]
        if (source.get('geometry') or {}).get('value')!=job['name']:continue
        covers=[h for h,v in hatches.items() if v.contains(labels[i].buffer(110))]
        if len(covers)==1:job['hatchGap']=covers[0]
        if not job['name'].endswith(')'):continue
        before=job['center']
        _numbered(job,STRtree(pieces+labels[:i]+labels[i+1:]))
        if before!=job['center']:
            report.setdefault('tightRooms',[]).append(dict(handle=job['h'],before=before,after=job['center'],indexAt=job.get('indexAt')))
            labels[i]=_room_box(job['center'],job['name'])
            if job.get('indexAt'):pieces.append(_room_box(job['indexAt'],'(n)'))
    from copy import deepcopy
    basis['dailyDetails']['rooms']=deepcopy(jobs)
    _note_index(plan,basis,by,STRtree(pieces+labels),report)
