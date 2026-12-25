"""Local paper-clearance decisions on automatic 1:100 sheets; never move a measured point."""
from __future__ import annotations

import math


def place_dimension_text(plan,basis,report):
    """Keep measured stations and the template side. Stagger only crowded short labels."""
    by_key = {r['key']:r for r in basis.get('dimensions',()) if r.get('key')}
    placed = []
    for d in plan['dimensions']:
        if ((d.get('tier'),d.get('role')) not in ((1,'opening'),(3,'total')) or d.get('key') not in by_key
                or any(k in d for k in ('textAlongMM','textNormalMM','fromSegmentCenter','oppositeText'))):
            continue
        k = 0 if d['orientation']=='horizontal' else 1
        stations = [p[k] for p in d['points']]
        prefix = f"{d['floor']}-{d['side']}-"
        axes = {a['anchor'][k] for a in plan['axes'] if a.get('key','').startswith(prefix)}
        axes.update(p[k] for c in plan['dimensions'] if c.get('tier')==2 and
                    c['side']==d['side'] and c['floor']==d['floor'] for p in c['points'])
        if len(stations)<2 or not all(a<b for a,b in zip(stations,stations[1:])):
            continue
        shifts = [0.]*(len(stations)-1)
        normal = [240.]*len(shifts)
        stagger = []
        halfs = [84*len(str(round(b-a)))+55 for a,b in zip(stations,stations[1:])]
        for i,(a,b) in enumerate(zip(stations,stations[1:])):
            span = abs(b-a)
            half = halfs[i]
            center = (a+b)/2
            if span>=half*2 and all(abs(center-x)>=half for x in axes):
                continue
            choices = sorted((x+sign*half for x in axes for sign in (-1,1)),
                             key=lambda z:(abs(z-center),z))
            target = next((v for v in choices if min(a,b)+half<=v<=max(a,b)-half and
                           all(abs(v-x)>=half-.01 for x in axes)),None)
            if target is None:
                # A three/four-digit template glyph fits with 0.35 mm side clearance.
                narrow = half-20
                breaks = [a,*sorted(x for x in axes if a<x<b),b]
                feasible = [(x+y)/2 for x,y in zip(breaks,breaks[1:]) if y-x>=2*narrow]
                if feasible:
                    target = min(feasible,key=lambda v:abs(v-center))
                else:
                    if span<=1500:
                        stagger.append(i)
                    continue
            if abs(target-center)<.01:
                continue
            shifts[i] = (target-center)*(1 if a<b else -1)
            placed.append(dict(key=d['key'],segment=i,source=center,target=target,axis=k))
        # At the outward side the witness stops 250 mm beyond the baseline.
        # On the inward side it runs the full 800 mm; keep clear of its station.
        outward = d.get('side') in ('west','north')
        for i in stagger:
            a,b = stations[i:i+2]
            center = (a+b)/2
            half = halfs[i]
            blocked = axes if outward else axes.union(stations)
            left = [(stations[j]+stations[j+1])/2+shifts[j] for j in range(len(shifts))]
            height = 460. if outward else 625.
            options = [center]+[x+v*half for x in sorted(blocked) for v in (-1,1)]
            def rank(v):
                neighbour = min((abs(v-t) for j,t in enumerate(left) if j!=i),default=1000)
                return abs(v-center)+max(0,260-neighbour),v
            # End segments can use the free end on the same text side. Keep
            # the grip within the authorized reach of its own witness.
            if report.get('sourceGridActive') and not outward and i in (0,len(shifts)-1) and half<500:
                options.append(a-half if i==0 else b+half)
            for candidate in sorted(options,key=rank):
                if (not a-500<candidate<b+500 or
                        (not stations[0]<candidate<stations[-1] and
                         (not report.get('sourceGridActive') or outward or i not in (0,len(shifts)-1))) or
                        any(abs(candidate-x)<half-.01 for x in blocked) or
                        any((candidate-v)*(i-j)<=0 or (abs(height-normal[j])<380 and
                            abs(candidate-v)<half+halfs[j]-40) for j,v in enumerate(left) if i!=j)):
                    continue
                shifts[i],normal[i] = candidate-center,height
                placed.append(dict(key=d['key'],segment=i,source=center,target=candidate,
                                   axis=k,normalMM=height))
                break
            else:
                report.setdefault('pending',[]).append(f"短段同侧文字空间待核 {d['key']}#{i}")
        for chain in (d,by_key[d['key']]):
            if any(shifts) or stagger:
                chain['textAlongMM'] = list(shifts)
            if stagger:
                chain.update(textNormalMM=list(normal),fromSegmentCenter=True,oppositeText=[])
    if report.get('sourceGridActive'):
        for d in plan['dimensions']:
            if d.get('tier') not in (1,2,3) or d['key'] not in by_key:
                continue
            n=len(d['points'])-1
            for chain in (d,by_key[d['key']]):
                chain.setdefault('textAlongMM',[0.]*n)
                chain.setdefault('textNormalMM',[240.]*n)
                chain.update(fromSegmentCenter=True,oppositeText=[])
    report['dimensionTextMoves'] = placed


def _caption_box(caption,box):
    a,b = caption['endpoints']
    t = 0 if abs(a[0]-b[0])>abs(a[1]-b[1]) else 1
    k = 1-t
    p = [(a[i]+b[i])/2 for i in (0,1)]
    height = caption.get('modelHeight') or 250
    p[t] += (caption.get('approvedAlong') or {}).get('modelUnits',0)
    p[k] += (caption.get('side') or 1)*((caption.get('edgeClearanceMM') or 120)+120+height/2)
    half = [height/2,height/2]
    half[t] = max(1,len(str(caption.get('number') or '')))*height*.29
    return box(p[0]-half[0],p[1]-half[1],p[0]+half[0],p[1]+half[1])


def _ac_occupancy(basis,source,survey):
    """Reserve only equipment chosen from this order's survey by the native plan selector."""
    from indoor_ac import generate, model_from_survey, project_from_basis
    from shapely.geometry import box, Polygon
    ac = project_from_basis(basis)
    if not ac:
        return [],[]
    depth = basis.get('constructionDepth') or {}
    section2 = bool(depth.get('requireTemplateNativeSymbols') or depth.get('requireSection2Layers')
                    or ac.get('useSection2NativeSymbols'))
    fragment = generate(ac,model_from_survey(survey,source),native_section2=section2,
                        defer_cabinet_conflicts=True)
    selected = {s.get('selectedSlot') for s in fragment['outdoorPlacement'].get('systems',())}
    frames = [Polygon(slot['frame']) for k,slot in ac.get('slots',{}).items()
              if k in selected or slot.get('reserved')]
    lettering = []
    for item in fragment.get('kitchenBathHoles',()):
        lead = item.get('leader') or []
        if len(lead)<2:
            continue
        x,y = lead[1][:2]
        sign = 1 if x>lead[0][0]+30 else -1
        lettering.append(box(x+sign*210,y-132,x+sign*655,y+132))
        from plan_label_clearance import _leader_geometry
        lettering.append(_leader_geometry(lead,item['code'])[0])
    return frames,lettering


def route_pd1(plan,basis,rows,evidence,report,*,source=None,survey=None,reservations=None):
    """Infer missing PD1s by the same wet-room ownership rules as the native writer."""
    from p0_openings import build_wall_floor_map
    from p1_rooms import analyze_from_evidence
    from p1_room_writer import normalize_depth

    floors,conflicts = build_wall_floor_map(basis.get('wallHeights'))
    topology = analyze_from_evidence(rows,dict(evidence,_wallFloorMap=floors,_wallFloorConflicts=conflicts))
    rooms = {room['id']:room for room in topology['rooms']}
    if not rooms:
        return
    # A survey search box is not a room boundary. Opt-in only, and retain
    # declared hosts, provenance and counts for the independent census.
    for reg in evidence.get('holeRegions',()):
        if not isinstance(reg,dict) or reg.get('followSourceWalls') is not True:continue
        hosts=set(reg.get('hostWallsByCode',{}).get('PD1',()))
        labels=set(reg.get('roomEvidenceHandles',()))
        matches=[r for r in rooms.values() if str(r['floor'])==str(reg.get('floor'))
                 and labels and labels==set(r['sourceLabels']) and hosts and
                 hosts<=set(r['wallHandles'])<=set(reg.get('sourceHandles',()))]
        if len(matches)!=1 or reg.get('locked') or reg.get('kind')!='bathroom':
            raise ValueError('原墙跟随缺少唯一卫生间、墙及宿主依据，或与锁定冲突 '+str(reg.get('id')))
        from shapely.geometry import Polygon
        actual=matches[0]
        if not Polygon(reg['polygon']).covers(Polygon(actual['polygon'])):
            raise ValueError('原墙超出卫生间检索范围 '+str(reg.get('id')))
        reg.update(polygon=actual['polygon'],interiors=actual.get('interiors',[]))
        report.setdefault('sourceWetRegions',{})[reg['id']]=actual['id']
    depth = normalize_depth(basis['constructionDepth'],topology,evidence.get('bathroomExhaust') or (),
                            regions=evidence.get('holeRegions',()))
    holes = depth['kitchenBathHoles']
    basis['constructionDepth'] = depth
    report['pd1Placement'] = []
    # A measured window centre outside a closed room can still need a callout.
    # Do not infer room ownership or an exhaust approval from this projection.
    hosts={}
    for hole in holes:
        if (hole.get('code')!='PD1' or hole.get('roomId') or not hole.get('point')
                or not hole.get('wallHandle') or hole.get('pending') or hole.get('leader') or hole.get('labelAt')):continue
        wins=[c for c in plan.get('captions',[]) if c.get('kind')=='window' and len(c.get('endpoints',[]))==2
              and math.dist(hole['point'][:2],[(u+v)/2 for u,v in zip(*c['endpoints'])][:2])<.5]
        if len(wins)!=1:continue
        win=wins[0]
        linked=[r for r in rows if r.get('handle')==hole['wallHandle'] and r.get('bounds')]
        if len(linked)!=1:continue
        a,b=linked[0]['bounds']
        if not all(a[j]-1<=hole['point'][j]<=b[j]+1 for j in (0,1)):continue
        boxes=[c for c in plan.get('frames',[]) if isinstance(c,list) and len(c)==4 and c[0]<hole['point'][0]<c[2] and c[1]<hole['point'][1]<c[3]]
        if not boxes:continue
        x,y,X,Y=min(boxes,key=lambda r:(r[2]-r[0])*(r[3]-r[1]))
        hosts[id(hole)]=(dict(center=[(x+X)/2,(y+Y)/2]),dict(handle=win['handle'],wall=hole['wallHandle'],segment=win['endpoints']))
    todo = [h for h in holes if h.get('code')=='PD1' and not h.get('pending')
            and (h.get('windowHandle') or h.get('solidHostSegment') or id(h) in hosts) and not h.get('leader') and not h.get('labelAt')]
    if not todo:
        return
    from shapely.geometry import box, LineString
    frames,kd = reservations() if reservations else _ac_occupancy(basis,source,survey)
    report['acReservations'] = dict(frames=len(frames),holeLabels=len(kd))
    captions = {c['handle']:_caption_box(c,box) for c in plan.get('captions',())
                if c.get('number') and len(c.get('endpoints') or ())==2}
    axes = [LineString([l['a'][:2],l['b'][:2]]) for l in plan.get('lines',())]
    obstacles = []
    for r in rows:
        b = r.get('bounds')
        if not b or not (r.get('geometry') or {}).get('visibleForPlot',True):
            continue
        if r.get('type') in ('TDbWall','TDbOpening','TDbColumn','TDbSymbElevation') or r.get('layer') in (
                'A-房间名称','FURNITURE','ROOF','STEP','LANDSCAPE','DETAIL','RAILING','STAIR'):
            g = r.get('geometry') or {}
            geo = (LineString([g['a'][:2],g['b'][:2]]) if g.get('a') and g.get('b')
                   else box(*b[0][:2],*b[1][:2]))
            obstacles.append((r.get('handle'),geo))
    occupied = [LineString([p[:2] for p in h['leader']]) for h in holes if len(h.get('leader') or ())>=2]
    for h in todo:
        room = rooms.get(h.get('roomId'))
        if id(h) in hosts:
            room,win=hosts[id(h)]
        elif h.get('windowHandle'):
            win = next(w for w in room['windows'] if w['handle']==h['windowHandle'] and w['wall']==h['wall'])
        else:
            win=dict(handle=h['wall'],wall=h['wall'],segment=h['solidHostSegment'])
        a,b = win['segment']
        p = h['point'][:2]
        k = 0 if abs(a[1]-b[1])>abs(a[0]-b[0]) else 1
        if abs(a[k]-b[k])>1 or abs(p[k]-room['center'][k])<1:
            report['pending'].append('PD1 外法线待核 '+win['handle'])
            continue
        direction = 1 if p[k]>room['center'][k] else -1
        near = box(p[0]-3400,p[1]-3400,p[0]+3400,p[1]+3400)
        local = [o for handle,o in obstacles if handle not in (win['handle'],win['wall']) and near.intersects(o)]
        grid = [o for o in axes if near.intersects(o)]
        equipment = [o for o in frames if near.intersects(o)]
        kd_labels = [o for o in kd if near.intersects(o)]
        text = [c for c in captions.values() if near.intersects(c)]
        candidates = []
        # If a grid line grazes the shelf, try the gap immediately beyond it.
        # Keep previously clear routes and the same host, side and endpoint rules.
        offsets=[1250,1450,1650,1850,1050,2000,2050,2250,2450,2650]
        base_count=len(offsets)
        for axis in grid:
            a0,a1=axis.coords[0],axis.coords[-1]
            if k==0 and abs(a0[1]-a1[1])<1:
                offset=round(abs(a0[1]-p[1])+250)
                if 1050<offset<1900 and offset not in offsets:offsets.append(offset)
        for index,tangent in enumerate(offsets):
            if index>=base_count and any(c[0]<10000 for c in candidates):break
            for normal in (320,380,440,500,600,775,850,950):
                if tangent>1900 and any(c[0]<10000 for c in candidates):
                    break
                for sign in (-1,1):
                    elbow = list(p)
                    elbow[k] += direction*normal
                    elbow[1-k] += sign*tangent
                    hand = 1 if elbow[0]>p[0]+30 else -1
                    end = [elbow[0]+hand*610,elbow[1]]
                    # Native composing symbol: short shelf followed by 2.5 mm PD1 text.
                    label = box(elbow[0]+hand*185,elbow[1]-155,elbow[0]+hand*680,elbow[1]+155)
                    line = LineString([p,elbow,[elbow[0]+hand*155,elbow[1]]])
                    clear = min((min(c.distance(line),c.distance(label)) for c in text),default=500.)
                    if clear<65 or any(o.distance(label)<50 or o.distance(line)<30 for o in occupied):
                        continue
                    if any(o.distance(label)<110 or o.distance(line)<40 for o in kd_labels):
                        continue
                    if any(o.distance(label)<110 or o.centroid.distance(line)<165 for o in equipment):
                        continue
                    cost = 10000*sum(o.distance(label)<55 for o in grid+local)
                    cost += 300*sum(o.distance(line)<20 for o in equipment)
                    cost += 600*sum(o.distance(line)<18 for o in local)
                    cost += 120*sum(o.distance(line)<18 for o in grid)
                    cost += .15*math.dist(p,elbow)-min(clear,120)
                    candidates.append((cost,elbow,end,line,label,clear))
        if not candidates:
            report['pending'].append('PD1 未找到可避开编号的引注位置 '+win['handle'])
            continue
        cost,elbow,end,line,label,clear = min(candidates,key=lambda c:c[0])
        h.update(leader=[p,elbow,end],labelAt=end)
        occupied.extend([label,line])
        report['pd1Placement'].append(dict(room=h.get('roomId'),window=h.get('windowHandle'),wall=win['wall'],floor=h['floor'],
            leader=h['leader'],estimatedCaptionGapMM=round(clear,2),labelRisk=cost>=10000))
        if cost>=10000:
            report['pending'].append('PD1 标注邻近构件，请复核实打 '+win['handle'])
