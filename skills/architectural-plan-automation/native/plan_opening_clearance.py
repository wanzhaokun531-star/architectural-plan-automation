"""Derive caption sides and window clearance from the incoming drawing only."""
from __future__ import annotations

import math

from shapely.geometry import Point, box, LineString
from shapely.affinity import translate

from caption_clearance import face_offset
from plan_label_clearance import _scene, _strokes, _touches


def parts(geometry):
    if geometry.get('visibleForPlot') is False:
        return
    for child in geometry.get('children',()):
        yield from parts(child)
    if geometry.get('type')=='AcDbLine' and geometry.get('a') and geometry.get('b'):
        yield dict(kind='line',a=geometry['a'],b=geometry['b'])
    elif geometry.get('type')=='AcDbArc' and geometry.get('center') and geometry.get('a') and geometry.get('sweep'):
        c,a = geometry['center'],geometry['a']
        theta = math.atan2(a[1]-c[1],a[0]-c[0])+geometry['sweep']/2
        r = geometry['radius']
        yield dict(kind='arc',middle=[c[0]+r*math.cos(theta),c[1]+r*math.sin(theta)])


def _outside(cells,mid,k):
    # Both probes must identify the same enclosed side of the wall.
    sides = []
    for distance in (230,350):
        inside = []
        for sign in (-1,1):
            pt = list(mid)
            pt[k] += sign*distance
            if any(g.contains(Point(pt)) for g in cells):
                inside.append(sign)
        if len(inside)!=1:
            return None
        sides.append(-inside[0])
    return sides[0] if sides[0]==sides[1] else None


def _stroke_obstacles(rows,plan):
    assigned = {v['h']:v['layer'] for v in plan.get('layers',())}
    retired = {v['h'] for v in plan.get('retire',())}
    for r in rows:
        h = r['handle']
        if h in retired or r['type'] not in ('AcDbLine','AcDbPolyline'):
            continue
        if assigned.get(h,r.get('layer')) not in ('DETAIL','LANDSCAPE','ROOF','A-屋面','A-室外构件','STEP','A-栏杆','RAILING','A-建筑细线'):
            continue
        geom = r.get('geometry') or {}
        if any(geom.get('bulges') or ()) or geom.get('closed'):
            continue
        for stroke in _strokes(geom):
            yield h,stroke


def _shift(axis,extent,half,rect,strokes,occupied,scene):
    # Keep the full caption in the opening. If the number itself is wider,
    # the centre still has to lie within its host span.
    limit = math.floor(extent/2-(half if extent>=2*half else 1))
    if limit<=0:
        return None
    offsets = sorted({limit,*range(10,limit+1,10)})
    best = None
    for offset in offsets:
        for sign in (-1,1):
            delta = sign*offset
            region = translate(rect,xoff=delta if axis==0 else 0,yoff=delta if axis==1 else 0)
            clearance = min(geom.distance(region) for _,geom in strokes)
            if (clearance<15 or _touches(scene,region,12)
                    or any(region.distance(o)<100 for o in occupied)):
                continue
            score = min(100,clearance),-offset
            if best is None or score>best[0]:
                best = score,delta,clearance
            if clearance>=100:
                return delta,clearance
    return best[1:] if best else None


def _covered(intervals, limit):
    edge = -limit
    for lo,hi in sorted(intervals):
        if lo>edge+.01:
            return False
        edge = max(edge,hi)
        if edge>=limit:
            return True
    return False


def _trial_window(approval,c,span,axis,rect,intervals,roofs,scene,axes,occupied,basis):
    if not approval or approval.get('handle')!=c['handle']:
        return None
    shift = approval.get('approvedMM')
    if (not basis.get('sourceSHA256') or approval.get('sourceSHA256')!=basis['sourceSHA256']
            or approval.get('approved') is not True or not str(approval.get('authorization') or '').strip()
            or c['number']!=approval.get('number') or type(shift) not in (int,float) or not math.isfinite(shift)):
        raise ValueError('屋面线处窗号试排须绑定原图、窗号及明确批准的位移')
    blocked = [v for v in intervals if v['handle'] in roofs]
    if (not span/2 < abs(shift) <= .6*span or c.get('edgeClearanceMM')!=120
            or len({v['handle'] for v in blocked})<2 or not _covered([v['blocked'] for v in blocked],span/2)):
        return None
    actual = translate(rect,xoff=shift if axis==0 else 0,yoff=shift if axis==1 else 0)
    if (_touches(scene,actual,15) or any(actual.distance(a)<15 for a in axes)
            or any(actual.distance(o)<100 for o in occupied)):
        return None
    return dict(other=next(v['handle'] for v in blocked if v['blocked'][0]<=0<=v['blocked'][1]),
                roofHandles=sorted({v['handle'] for v in blocked}),modelUnits=shift,approvedMM=shift,
                exception='roof-overhang',basis='user-confirmed',rootSourceSHA256=basis['sourceSHA256'],
                forHandle=c['handle'],reason=approval['authorization'])


def place_opening_numbers(plan,basis,rows,overrides,report,*,roof_trial=None):
    from ac_placement import floor_model
    from plan_annotation_layout import _caption_box
    by_id = {r['handle']:r for r in rows}
    expected = {c['handle']:c for c in basis.get('captions',())}
    walls = [r for r in rows if r['type']=='TDbWall']
    cells = {}
    facts = {v['handle']:v for v in report.get('openingFacts',())}
    directions,moves = [],[]
    items = []
    strokes = list(_stroke_obstacles(rows,plan))
    # Bind finite centre lines to this view's real axis endpoints. Handles change on save.
    grid = []
    anchors = {(a.get('view'),*(round(x,2) for x in a['anchor'][:2])):a['key']
               for a in basis.get('axes',()) if a.get('anchor') and a.get('key')}
    for line in plan.get('lines',()):
        pts=[line['a'][:2],line['b'][:2]]
        grid.append((LineString(pts),[tuple(round(v,2) for v in p) for p in pts]))
    layers = {e['h']:e['layer'] for e in plan.get('layers',())}
    retired = {e['h'] for e in plan.get('retire',())}
    furniture = [(r['handle'],box(*r['bounds'][0][:2],*r['bounds'][1][:2])) for r in rows
                 if r.get('type')=='AcDbBlockReference' and r.get('bounds') and r['handle'] not in retired
                 and layers.get(r['handle'],r.get('layer')) in ('A-家具','A-洁具、厨具')
                 and (r.get('geometry') or {}).get('visibleForPlot',True)]
    ac = basis.get('indoorAC') or {}
    for sys in ac.get('systems',[]):
        opts = sys.get('candidates') or []
        if len(opts)==1 and isinstance(ac.get('slots'),dict):
            slot = opts[0].get('slot')
            frame = ac['slots'].get(slot,{}).get('frame')
            if frame:
                strokes.append(('AC-'+slot,LineString([*frame,frame[0]])))
    for c in plan.get('captions',()):
        h = c['handle']
        row = by_id.get(h)
        if (h not in expected or not row or row['type']!='TDbOpening' or not c.get('number')
                or len(c.get('endpoints') or ())!=2 or c.get('approvedAlong')
                or c.get('collisionReview') or c.get('collision')):
            continue
        a,b = c['endpoints']
        axis = int(abs(a[1]-b[1])>abs(a[0]-b[0]))
        k = 1-axis
        if abs(a[k]-b[k])>.02 or abs(a[axis]-b[axis])<1:
            continue
        mid = [(a[j]+b[j])/2 for j in (0,1)]
        geometry = list(parts(row.get('geometry') or {}))
        arcs = [p['middle'][k]-mid[k] for p in geometry if p['kind']=='arc']
        fact = facts.get(h,{})
        if 'side' not in overrides.get(h,{}):
            side = None
            if fact.get('captionSide') in (-1,1) and c['kind']=='door':
                side,source = fact['captionSide'],'opening-arc'
            elif c['kind']=='door' and not fact and arcs and min(arcs)*max(arcs)>0:
                side = -1 if arcs[0]>0 else 1
                source = 'opening-arc'
            elif c['kind']=='door' and not arcs and fact.get('hostSide')=='interior':
                side,source = c.get('side'),'interior-default-no-swing'
            elif (c['kind']=='window' and not arcs and fact.get('hostSide')=='interior'
                  and fact.get('interiorSpace') and abs(fact['spaceNormal'][k])>.999):
                # Both sides are indoors. Use the confirmed space as the
                # reference side, without declaring an exterior normal.
                side = 1 if fact['spaceNormal'][k]>0 else -1
                source = 'confirmed-interior-space'
            elif not arcs and (not fact or fact.get('hostSide')=='exterior'):
                normal=fact.get('exteriorNormal')
                if (normal and abs(normal[k])>.999 and
                        (report.get('openingScenarios') or {}).get('stable',{}).get(h)=='exterior'):
                    side,source=(1 if normal[k]>0 else -1),'source-scenario-normal'
                view = next((v for v in report['views'] if v.get('layout')==basis['layouts'][c['view']-1]),None) if (
                    type(c.get('view')) is int and 0<c['view']<=len(basis['layouts'])) else None
                if view:
                    floor = view['floor']
                    if floor not in cells:
                        cells[floor] = floor_model(rows,str(floor),basis.get('indoorAC') or {})[-1]
                    candidate = _outside(cells[floor],mid,k)
                    normal = fact.get('exteriorNormal')
                    if candidate and (not normal or abs(candidate-normal[k])<.001):
                        side = candidate
                        source = 'wall-enclosure' if c['kind']=='window' else 'exterior-no-swing'
            if side not in (-1,1):
                side = None
            if side is None:
                report['pending'].append('门窗编号侧别缺少唯一依据，保留原排位待核 '+h)
                continue
            c['side'] = expected[h]['side'] = side
            directions.append(dict(handle=h,side=side,source=source))
        sliding=c['kind']=='door' and c['number'].startswith('LM')
        if (c['kind']!='window' and not sliding) or arcs or c.get('side') not in (-1,1):
            continue
        side = c['side']
        try:
            face = face_offset(dict(parts=geometry),walls,mid,axis,side)
        except ValueError:
            report['pending'].append('窗号未能确定唯一框边或墙面，保持原位 '+h)
            continue
        height = c.get('modelHeight',250)
        half = (.32 if sliding else .30)*height*len(c['number'])
        center = list(mid)
        center[k] += side*(face+120+height/2)
        w,d = (half,height/2) if axis==0 else (height/2,half)
        rect = box(center[0]-w,center[1]-d,center[0]+w,center[1]+d)
        relevant = [(key,g) for key,g in strokes if g.distance(rect)<abs(a[axis]-b[axis])+110]
        if sliding:
            relevant=[(key,g) for key,g in furniture if g.intersects(rect)]
        else:
            for path,ends in grid:
                if abs(ends[0][axis]-ends[1][axis])>.02 or not path.intersects(rect):
                    continue
                station=next((anchors[(c.get('view'),*pt)] for pt in ends if (c.get('view'),*pt) in anchors),None)
                if station and abs(mid[axis]-ends[0][axis])<=height*.24*len(c['number']):
                    relevant.append(('axis:'+station,path))
        if relevant and min(g.distance(rect) for _,g in relevant)<.01:
            items.append((c,axis,mid,abs(a[axis]-b[axis]),half,rect,relevant))
    boxes = {c['handle']:_caption_box(c,box) for c in plan.get('captions',())
             if c.get('number') and len(c.get('endpoints') or ())==2}
    scene = _scene(plan,rows,basis) if items else None
    axes = [LineString([line['a'][:2],line['b'][:2]]) for line in plan.get('lines',())]
    for c,axis,mid,span,half,rect,relevant in items:
        h = c['handle']
        blockers = sorted({key for key,g in relevant if g.distance(rect)<.01})
        occupied = [v for key,v in boxes.items() if key!=h]
        change = _shift(axis,span,half,rect,relevant,occupied+axes,scene)
        if not change and sliding:
            report['pending'].append('推拉门编号与家具相邻，洞口范围内无法安全移字 '+h)
            continue
        if not change:
            # Show why even the least restrictive legal same-side shift fails.
            # Roof lines cannot be erased or hidden just to clear the number.
            legal = max(0.,span/2-(half if span>=2*half else 0))
            intervals = []
            for key,g in relevant:
                if (g.bounds[axis+2]-g.bounds[axis]<.01 and
                        g.bounds[1-axis]<=rect.bounds[3-axis] and g.bounds[3-axis]>=rect.bounds[1-axis]):
                    distance = g.bounds[axis]-mid[axis]
                    intervals.append(dict(handle=key,blocked=[round(distance-half,3),round(distance+half,3)]))
            roofs = {r['handle'] for r in rows if r.get('type')=='AcDbLine' and r.get('layer') in ('ROOF','A-屋面')}
            adopted = None
            if facts.get(h,{}).get('hostSide')=='exterior' and (
                    facts[h].get('exteriorNormal') or [0,0])[1-axis]*c['side']>.99:
                adopted = _trial_window(roof_trial,c,span,axis,rect,intervals,roofs,scene,axes,occupied,basis)
            if adopted:
                c['approvedAlong'] = expected[h]['approvedAlong'] = adopted
                basis['windowRoofTrial'] = dict(roof_trial,side=c['side'])
                boxes[h] = _caption_box(c,box)
                report['windowRoofTrial'] = dict(handle=h,obstacles=intervals,legalCenterShift=[-legal,legal],
                    modelUnits=adopted['modelUnits'],overhangMM=abs(adopted['modelUnits'])-span/2)
                moves.append(dict(handle=h,side=c['side'],blocking=blockers,modelUnits=adopted['modelUnits'],
                                  exception='roof-overhang',checkPrintedGap=True))
                continue
            report.setdefault('windowClearancePending',[]).append(
                dict(handle=h,side=c['side'],legalCenterShift=[-legal,legal],obstacles=intervals))
            report['pending'].append('窗号外侧在洞口范围内无安全移字空间 '+h+' / '+','.join(blockers))
            continue
        delta,gap = change
        evidence = dict(other=blockers[0],modelUnits=delta,reason='本单原生框边外侧居中与同图线段相交，沿洞口移字')
        if blockers[0].startswith('axis:'):
            evidence.update(station=blockers[0][5:],reason='编号居中与本幅定位轴线相交，沿原窗移字')
        c['approvedAlong'] = expected[h]['approvedAlong'] = evidence
        boxes[h] = _caption_box(c,box)
        moves.append(dict(handle=h,side=c['side'],blocking=blockers,modelUnits=delta,
                          estimatedGapMM=round(gap,2),checkPrintedGap=gap<100))
    report.update(openingSides=directions,windowTextMoves=moves)
