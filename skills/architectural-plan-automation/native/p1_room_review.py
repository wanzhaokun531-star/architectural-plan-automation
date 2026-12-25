"""Audit bathroom names and PD1 installations against independently surveyed cells."""
from collections import defaultdict
import math
import unicodedata

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize

from p0_holes import (LAYER, PAIR_TOLERANCE_MM, TEXT_TYPES,
                      _box, _floor, _installed_symbols, _pending_basis, _xy)
from p0_openings import _kind as opening_kind, _linework, _positive_source, opening_spans


def _issue(code, obj, detail, **evidence):
    return dict(check='p1-'+code, object=str(obj), detail=detail, **evidence)


def _same_floor(a, b):
    return a is None or b is None or str(a) == str(b)


def _wall_line(row):
    if not row or row.get('type') != 'TDbWall':
        return None
    ends = [row.get('wallStart'), row.get('wallEnd')]
    if not all(_xy(p) for p in ends):
        ends = (row.get('grips') or [])[:2]
    if len(ends) == 2 and all(_xy(p) for p in ends) and _xy(ends[0]) != _xy(ends[1]):
        return LineString([_xy(p) for p in ends])
    return None


def _text(row):
    if (row.get('visibleForPlot') is False or str(row.get('space','model')).lower() in ('paper','paperspace')
            or any(k in str(row.get('layer','')).upper() for k in ('图框','图签','表格','图例','SHEET_TEMPLATE'))):
        return '', None
    if row.get('type')=='AcDbBlockReference':
        from p1_rooms import block_room_name
        value=block_room_name(row)
        if value:
            box=_box(row)
            position=_xy(row.get('blockPosition')) or (tuple((a+b)/2 for a,b in zip(*box)) if box else None)
            return value,position
    if row.get('type') not in TEXT_TYPES:
        return '', None
    parts = [p for p in row.get('parts', ()) if p.get('kind')=='text' and p.get('value')]
    words = ''.join(str(p['value']) for p in parts)
    value = ''.join(unicodedata.normalize('NFKC', words).split())
    box = _box(row)
    position = tuple((a+b)/2 for a,b in zip(*box)) if box else _xy(row.get('textInsertion'))
    from p0_holes import mtext_anchor
    return value, mtext_anchor(row,box,value) or position


def _owners(point, floor, rooms, shapes, tol=0.0):
    if point is None:
        return []
    p = Point(point)
    return [room['id'] for room in rooms if _same_floor(floor, room.get('floor'))
            and shapes[room['id']].distance(p) <= tol]


def _decision_map(rooms, evidence, issues):
    result = defaultdict(list)
    entries = evidence.get('bathroomExhaust', [])
    if not isinstance(entries, list):
        issues.append(_issue('vent-adoption', 'bathroomExhaust', '排风采用依据须逐室列项。'))
        return result
    for item in entries:
        if not isinstance(item, dict):
            issues.append(_issue('vent-adoption','bathroomExhaust','排风采用依据格式无效。'))
            continue
        door = str(item.get('doorHandle') or '').upper()
        room_id = item.get('roomId')
        matches = [r['id'] for r in rooms if door in r['doors'] and (not room_id or r['id']==room_id)]
        if len(matches)!=1:
            issues.append(_issue('vent-adoption',door or room_id,'排风采用记录未绑定到唯一原图卫生间。'))
        else:
            result[matches[0]].append(item)
    return result


def _opening_span(row, wall):
    """Return the jamb span and its projection onto the finite, possibly eccentric wall."""
    host = _wall_line(wall)
    if host is None:
        return None
    origin, end = host.coords
    nx,ny = (origin[1]-end[1])/host.length, (end[0]-origin[0])/host.length
    left, right = wall.get('wallLeft',0), wall.get('wallRight',0)
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (left,right)):
        return None
    matches = []
    for opening in opening_spans(row):
        projected = LineString([host.interpolate(host.project(Point(p))).coords[0] for p in opening.coords])
        shifts = [nx*(x-origin[0])+ny*(y-origin[1]) for x,y in opening.coords]
        if (min(shifts) >= -right-PAIR_TOLERANCE_MM and max(shifts) <= left+PAIR_TOLERANCE_MM
                and max(shifts)-min(shifts) <= PAIR_TOLERANCE_MM and opening.length > PAIR_TOLERANCE_MM
                and abs(opening.length-projected.length) <= PAIR_TOLERANCE_MM):
            matches.append((opening, projected))
    return matches[0] if len(matches) == 1 else None


def _window_position(window, model, shape, floor):
    """Use reopened native jambs; symbol and caption bounds can be asymmetric."""
    row = model.get(window['handle'], {})
    wall = model.get(window['wall'])
    if not wall or not _same_floor(_floor(wall), floor) or not _same_floor(_floor(row), floor):
        return None
    span = _opening_span(row,wall)
    if not span or opening_kind(row) in ('door','opening'):
        return None
    opening, projected = span
    grip = _xy(row['grips'][0])
    middle = opening.interpolate(0.5, normalized=True)
    if row['type'] != 'TDbCornerWin' and (not grip or middle.distance(Point(grip))>PAIR_TOLERANCE_MM):
        return None
    if not shape.boundary.buffer(PAIR_TOLERANCE_MM).covers(projected):
        return None
    return list(middle.coords[0])


def trial_host(room, observed, model):
    # Rebuild the finite solid span from the independent source topology.
    # This is evidence for positioning only, never an adopted outlet.
    if len(observed)!=1 or any(w.get('usable') for w in room['windows']):
        return None
    point=Point(observed[0]['point'])
    hosts=[]
    for s in room.get('exteriorWalls',()):
        line=LineString(s['segment'])
        wall=model.get(s['handle'])
        axis=_wall_line(wall)
        if (axis is None or not _same_floor(_floor(wall),room.get('floor'))
                or line.distance(point)>.5 or not axis.buffer(.5).covers(line)
                or min(point.distance(Point(end)) for end in line.coords)<=150):
            continue
        for row in model.values():
            if row.get('type') in ('TDbOpening','TDbCornerWin') and _same_floor(_floor(row),room.get('floor')):
                span=_opening_span(row,wall)
                if span and span[1].distance(point)<=60+PAIR_TOLERANCE_MM:
                    break
        else:
            hosts.append(s['handle'])
    return hosts[0] if len(hosts)==1 else None


def _placements(room, adopted, model, shape, issues):
    rid=room['id']
    if len(adopted)>1:
        issues.append(_issue('vent-adoption',rid,'同一卫生间有多条排风采用记录。'))
        return []
    if adopted:
        item=adopted[0]
        basis=item.get('basis')
        wall=str(item.get('wall') or '').upper()
        mode=item.get('mode')
        reference=item.get('reference')
        if basis!='user-confirmed' or not _positive_source(reference) or _pending_basis(reference):
            issues.append(_issue('vent-adoption',rid,'该室特殊排风定位缺明确采用依据。'))
            return []
        host_row = model.get(wall, {})
        if not _same_floor(_floor(host_row), room.get('floor')):
            issues.append(_issue('vent-adoption',rid,'采用的原墙在成图中属于另一楼层。',wall=wall))
            return []
        if mode == 'window-center':
            window_handle = str(item.get('windowHandle') or '').upper()
            windows = [w for w in room['windows'] if w['usable'] and w['wall']==wall and w['handle']==window_handle]
            point = _window_position(windows[0], model, shape, room.get('floor')) if len(windows)==1 else None
            if point:
                return [dict(mode=mode,window=window_handle,wall=wall,point=point,basis=basis,reference=reference,
                             confirmedOpeningSide='exterior')]
            issues.append(_issue('vent-adoption',rid,'采用的整窗中心未能在本室完整外窗和原位宿主墙上核回。',wall=wall))
            return []
        if mode=='partial-window':
            windows=[w for w in room['windows'] if not w['usable'] and w['wall']==wall
                     and w['handle']==item.get('windowHandle')]
            if len(windows)==1:
                win=windows[0]
                row=model.get(win['handle'],{})
                span=_opening_span(row,host_row)
                segment=LineString(win['segment'])
                if (span and opening_kind(row) not in ('door','opening')
                        and _same_floor(_floor(row),room.get('floor'))
                        and span[1].buffer(PAIR_TOLERANCE_MM).covers(segment)
                        and span[1].intersection(shape.buffer(PAIR_TOLERANCE_MM)).length <= segment.length + 4*PAIR_TOLERANCE_MM
                        and shape.boundary.buffer(PAIR_TOLERANCE_MM).covers(segment)):
                    middle = segment.interpolate(0.5, normalized=True)
                    point=list(span[0].interpolate(span[0].project(middle)).coords[0])
                    return [dict(mode=mode,window=win['handle'],wall=wall,point=point,basis=basis,reference=reference)]
        if mode=='exterior-wall':
            point=_xy(item.get('point'))
            host=_wall_line(model.get(wall))
            solid=[LineString(s['segment']) for s in room['exteriorWalls'] if s['handle']==wall]
            if item.get('location')=='segment-midpoint':
                point=None
                if (host is not None and len(solid)==1 and solid[0].length>120 and
                        host.buffer(PAIR_TOLERANCE_MM).covers(solid[0])):
                    point=list(solid[0].interpolate(.5,normalized=True).coords[0])
            if (not point or host is None or host.distance(Point(point))>PAIR_TOLERANCE_MM
                    or not any(segment.distance(Point(point))<=PAIR_TOLERANCE_MM for segment in solid)):
                issues.append(_issue('vent-adoption',rid,'指定孔中心不在本室原图实际外墙实墙段或成图宿主墙上。',wall=wall))
                return []
            for row in model.values():
                if row.get('type') not in ('TDbOpening','TDbCornerWin') or not _same_floor(_floor(row), room.get('floor')):
                    continue
                span=_opening_span(row,model.get(wall))
                if span and span[1].distance(Point(point))<=60+PAIR_TOLERANCE_MM:
                    issues.append(_issue('vent-adoption',rid,'采用的实墙孔与成图实际洞口重叠。',wall=wall,opening=row['handle']))
                    return []
            return [dict(mode=mode,wall=wall,point=list(point),basis=basis,reference=reference)]
        issues.append(_issue('vent-adoption',rid,'指定做法或窗段与该室源墙洞口及成图不符。'))
        return []
    options=[]
    for w in room['windows']:
        if w['usable']:
            point=_window_position(w,model,shape,room.get('floor'))
            if point:
                target = dict(mode='window-center',window=w['handle'],wall=w['wall'],point=point)
                if w.get('confirmedOpeningSide') == 'exterior':
                    target['confirmedOpeningSide'] = 'exterior'
                options.append(target)
    if not options:
        interior = '、'.join(w['handle'] for w in room.get('interiorWindows',()))
        note = '已登记内窗 '+interior+' 不能按外窗直排，排风去向待核。' if interior else ''
        partial=[w['handle'] for w in room.get('windows',[]) if not w.get('usable')]
        if partial:note+='本室仅占部分窗段或窗中心不可用 '+ '、'.join(partial)+'，不得以试排替代采用。'
        elif not room.get('windows'):note+='本室未检出可用外窗。'
        issues.append(_issue('pd1-host-unresolved',rid,note+'该室缺可独立核实的本室外窗中心或已确认的特殊排气位置。',
                             floor=room.get('floor'),exteriorWalls=room.get('exteriorWalls',[])))
    return options


def _check_partitions(rooms, shapes, originals, model, issues):
    from p1_rooms import _closing_portal, _survey_wall, noded_wall_network
    # Tiled drawings often use one common wall layer in the final DWG. Retained
    # native handles identify their source storey even when that layer no longer does.
    walls = [(row, _floor(row) or _floor(originals.get(row['handle'], {})))
             for row in model.values() if row.get('type') == 'TDbWall']
    for room in rooms:
        floor = room.get('floor')
        shape = shapes[room['id']]
        for handle in room.get('wallHandles', ()):
            source = _wall_line(originals.get(handle))
            if source is None:
                continue
            shared = source.intersection(shape.boundary.buffer(0.05))
            if shared.length <= PAIR_TOLERANCE_MM:
                continue
            actual = model.get(handle, {})
            line = _wall_line(actual)
            if (line is None or not _same_floor(_floor(actual), floor)
                    or not line.buffer(PAIR_TOLERANCE_MM).covers(shared)):
                if not any(i['check']=='p1-missing-separator' and i['object']==handle for i in issues):
                    issues.append(_issue('missing-separator',handle,'成图原生墙未在同层原位覆盖卫生间的原墙边界。',
                                         room=room['id']))

        vicinity = shape.buffer(0.2)
        merged_parts = set(room.get('mergedPartitions') or ())
        local = [_survey_wall(row) for row, level in walls if _same_floor(level, floor)
                 and str(row.get('handle') or '').upper() not in merged_parts
                 and (line := _wall_line(row)) is not None and line.intersects(vicinity)]
        network = _linework(local)
        interior = shape.buffer(-PAIR_TOLERANCE_MM)
        if not any(line.intersects(interior) for line,*_ in network):
            continue
        columns = [row for row in model.values() if row.get('type')=='TDbColumn'
                   and _same_floor(_floor(row), floor)]
        ends = [(line, p) for line,*_ in network for p in line.coords]
        portals = []
        for row in model.values():
            if row.get('type') in ('TDbOpening','TDbCornerWin') and _same_floor(_floor(row),floor):
                # For partition continuity the precise door/window subtype is
                # immaterial. Both finite jambs must still meet physical wall ends.
                for span in opening_spans(row):
                    portal = _closing_portal(span, ends)
                    if portal:
                        portals.append(portal)
        boundary = [dict(type='TDbWall',grips=[a,b]) for ring in (shape.exterior,*shape.interiors)
                    for a,b in zip(ring.coords,list(ring.coords)[1:])]
        net = noded_wall_network(network+_linework(portals+boundary),columns)
        cells = [cell for cell in polygonize(net)
                 if shape.contains(cell.representative_point()) and not cell.buffer(-PAIR_TOLERANCE_MM).is_empty]
        if len(cells)>1:
            issues.append(_issue('room-partition-changed',room['id'],'成图墙网将原图的一间卫生间隔为多个独立空间。',
                                 actual=len(cells)))


def audit(source_rows, model_rows, evidence, *, topology=None):
    """Compare original wall cells to visible annotations and actual reopened symbols."""
    from p1_rooms import is_bathroom_name, is_other_room_name
    if topology is None:
        from p1_rooms import analyze_from_evidence
        topology = analyze_from_evidence(source_rows, evidence or {})
    rooms=topology['rooms']
    issues=list(topology['issues'])
    model={str(row['handle']).upper():row for row in model_rows if row.get('handle')}
    originals={str(row['handle']).upper():row for row in source_rows if row.get('handle')}
    shapes={r['id']:Polygon(r['polygon'],r.get('interiors',[])) for r in rooms}
    adopted=_decision_map(rooms,evidence or {},issues)
    _check_partitions(rooms,shapes,originals,model,issues)
    placements={room['id']:_placements(room,adopted[room['id']],model,shapes[room['id']],issues) for room in rooms}
    names=defaultdict(list)
    holes=defaultdict(list)
    for room in rooms:
        for handle in room.get('sourceLabels', ()):
            row = model.get(handle, {})
            if row.get('type')=='AcDbBlockReference' and row.get('visibleForPlot') is not False and not _text(row)[0]:
                issues.append(_issue('room-name-unreadable',handle,'原图房名块仍在，终图无法核回其可见文字。',room=room['id']))
    for row in model_rows:
        value,point=_text(row)
        bath_name=is_bathroom_name(value)
        if not bath_name and not is_other_room_name(value):
            continue
        rid=_owners(point,_floor(row),rooms,shapes)
        if len(rid)==1:
            names[rid[0]].append(dict(handle=row['handle'],text=value,point=point))
            if not bath_name:
                issues.append(_issue('room-name-use',row['handle'],'实测卫生间内出现其他功能的房名。',room=rid[0],text=value))
        elif bath_name and (rid or row.get('type') in ('TDbRoomName','TDbRoom') or '房间名' in row.get('layer','')):
            issues.append(_issue('room-name-owner',row['handle'],'成图卫生间房名未落在唯一原图卫生间内。',rooms=rid))
    malformed=[]
    blocks,labels=_installed_symbols(model_rows,malformed)
    for defect in malformed:
        row=model[defect['object'].upper()]
        if defect['check']=='pd-label-type' and any(
            ''.join(unicodedata.normalize('NFKC',str(p.get('value',''))).upper().split())=='PD1'
            for p in row.get('parts',())
        ):
            issues.append(_issue('pd1-pair',row['handle'],defect['detail']))
    matches={}
    uses=defaultdict(list)
    for label in labels:
        matches[label['handle']]=[b for b in blocks if _same_floor(_floor(model[b['handle']]),_floor(model[label['handle']]))
                                 and b['p'] and label['p'] and math.dist(b['p'],label['p'])<=PAIR_TOLERANCE_MM]
        for b in matches[label['handle']]:
            uses[b['handle']].append(label['handle'])
    for label in labels:
        if label['code']!='PD1':
            continue
        handle=label['handle']
        candidates=matches[handle]
        if len(candidates)!=1 or len(uses[candidates[0]['handle']])!=1:
            issues.append(_issue('pd1-pair',handle,'PD1 原生引注和模板留洞块未逐一配对。'))
            continue
        block=candidates[0]
        if model[block['handle']].get('layer')!=LAYER or model[handle].get('layer')!=LAYER:
            issues.append(_issue('pd1-layer',handle,'留洞块及原生引注均须位于 J-PM-厨卫。'))
        if any(model[h].get('visibleForPlot') is False for h in (block['handle'],handle)):
            issues.append(_issue('pd1-hidden',handle,'PD1 实物或原生引注在成图中不可打印。',block=block['handle']))
        floor=_floor(model[handle])
        if floor is None:
            floor=_floor(model[block['handle']])
        rid=_owners(block['p'],floor,rooms,shapes,PAIR_TOLERANCE_MM)
        if not rid:
            rid=[r['id'] for r in rooms if _same_floor(floor,r.get('floor')) and any(
                math.dist(opt['point'],block['p'])<=PAIR_TOLERANCE_MM for opt in placements[r['id']])]
        if len(rid)==1:
            holes[rid[0]].append(dict(block=block['handle'],leader=handle,point=block['p']))
        else:
            issues.append(_issue('pd1-owner',handle,'PD1 的实物中心未定位到唯一卫生间。',rooms=rid))
    for block in blocks:
        if not uses[block['handle']] and _owners(block['p'],_floor(model[block['handle']]),rooms,shapes,PAIR_TOLERANCE_MM):
            issues.append(_issue('bath-hole-unpaired',block['handle'],'卫生间内的实物留洞缺少配对的原生引注。'))
    results=[]
    for room in rooms:
        rid=room['id']
        observed=holes[rid]
        options=placements[rid]
        if len(names[rid])!=1:
            issues.append(_issue('room-name-count',rid,'一个连通卫生间应有一个房名。',expected=1,
                                 actual=len(names[rid]),handles=[n['handle'] for n in names[rid]]))
        if (options or observed) and len(observed)!=1:
            issues.append(_issue('pd1-count',rid,'该卫生间应有一组 PD1 留洞实物与引注。',expected=1,
                                 actual=len(observed),pairs=[[h['block'],h['leader']] for h in observed]))
        for hole in observed:
            if options and not any(math.dist(hole['point'],o['point'])<=PAIR_TOLERANCE_MM for o in options):
                issues.append(_issue('pd1-position',hole['block'],'PD1 实物偏离本室外窗中心或已确认排风位置。',
                                     room=rid,point=hole['point'],expectedPoints=[o['point'] for o in options]))
        results.append(dict(**room,observedNames=names[rid],observedPD1=observed,expectedPlacements=options,
                            measuredSolidHost=trial_host(room,observed,model) if not options and not adopted[rid] else None))
    return dict(contract='plan.bathroom-topology-review.v1',verified=not issues,rooms=results,issues=issues)
