"""Select indoor AC sites, prepare editable CAD geometry and assess a saved model."""
import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points

from ac_room_coverage import expected_kd_for_room, is_excluded_living_room, required_room
from plan_runtime_identity import digest, read

UNIT, PIPE, HOLE, NOTE = 'A-空调设备', 'A-空调连接管', 'A-空调套管', 'A-空调标注'
AC_LAYER_ACI = 210
OUTDOOR_LAYERS = (UNIT, 'A-空调机位', 'A-空调、燃气专业设备', 'J-空调机位', 'A-空调燃气专业设备')
SECTION2_AC_LAYER = 'J-空调机位'
SECTION2_AC_LAYER_ACI = 120
SECTION2_KD_CALLOUT_DONORS = {'KD1': '1AB9', 'KD2': '1AD3', 'KD3': '1AD8'}
SECTION2_KD_HOLE_BLOCK_DONOR = '1AB8'
SECTION2_INDOOR_DONORS = {'挂': '1AB0', '柜': '1AEC'}
SECTION2_OUTDOOR_DONORS = {'lowSingle': '1AB1', 'single': '1AB2', 'double': '1AB7'}
SECTION2_INDOOR_BLOCKS = ('空调挂机', '空调柜机')
SECTION2_HOLE_BLOCK_NAME = 'LH-A-留洞-常规模型-空调孔 - KT2-778785-A-CT-F03-三层平面图_XX_'
VALID_KD_LAYERS = (NOTE, SECTION2_AC_LAYER)
VALID_OUTDOOR_BLOCK_LAYERS = (UNIT, SECTION2_AC_LAYER)
SECTION2_NON_OUTDOOR_BLOCKS = (
    '空调柜机',
    '空调挂机',
    SECTION2_HOLE_BLOCK_NAME,
)


def _base_block_name(name):
    return re.sub(r'^\$\d+\$', '', str(name or ''))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def project_from_basis(basis):
    """Use the same planned drain positions in the AC and construction drawings."""
    project = basis.get('indoorAC')
    planned = (basis.get('constructionDepth') or {}).get('rainwaterPipes') or []
    if project is None or not planned:
        return project
    from plan_construction_depth import DEFAULT_RAINWATER_RADIUS_MM
    pipes = [dict(pipe, radiusMM=pipe.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM) for pipe in planned]
    for extra in project.get('rainwaterPipes') or ():
        if extra not in pipes:
            pipes.append(extra)
    return dict(project, rainwaterPipes=pipes)


def rectangle(points):
    poly = Polygon(points)
    require(len(points) == 4 and poly.is_valid and poly.area > 0 and
            all(abs(dot(direction(delta(points[(i+1)%4], points[i])),
                        direction(delta(points[(i+2)%4], points[(i+1)%4])))) < 1e-6 for i in range(4)),
            '需要四角闭合矩形')
    return poly


def direction(vector):
    length = math.hypot(*vector)
    require(math.isfinite(length) and length > 0, '方向向量无效')
    return tuple(v / length for v in vector)


def offset(point, vector, length):
    return tuple(a + b * length for a, b in zip(point, vector))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def delta(a, b):
    return (a[0]-b[0], a[1]-b[1])


def center(poly):
    return poly.centroid.coords[0]


def rotated_cabinet_rect(center_xy, air_vec, width=550.0, depth=400.0):
    """Build a 4-corner rectangle for a corner-angled (e.g. 45-deg) cabinet AC facing air_vec."""
    u = direction(air_vec)
    t = (-u[1], u[0])
    cx, cy = float(center_xy[0]), float(center_xy[1])
    hw, hd = float(width) * 0.5, float(depth) * 0.5
    return [
        [round(cx - hd * u[0] - hw * t[0], 4), round(cy - hd * u[1] - hw * t[1], 4)],
        [round(cx - hd * u[0] + hw * t[0], 4), round(cy - hd * u[1] + hw * t[1], 4)],
        [round(cx + hd * u[0] + hw * t[0], 4), round(cy + hd * u[1] + hw * t[1], 4)],
        [round(cx + hd * u[0] - hw * t[0], 4), round(cy + hd * u[1] - hw * t[1], 4)],
    ]


def connection(body, slot, hole, normal):
    span = 2 * max(math.dist(hole, pt) for poly in (slot, body) for pt in poly.exterior.coords)
    edges = []
    for poly, sign in ((body, -1), (slot, 1)):
        ray = LineString([hole, offset(hole, normal, sign*span)])
        hit = ray.intersection(poly.boundary)
        require(not hit.is_empty and not poly.covers(Point(hole)), '设备接管边无法就近直穿同孔')
        edges.append(nearest_points(Point(hole), hit)[1].coords[0])
    return LineString(edges)


def candidate(project, system, choice):
    slot = project['slots'][choice['slot']]
    require(not slot.get('reserved'), '备用槽位已保留')
    body, outdoor = rectangle(choice['body']), rectangle(slot['frame'])
    air, normal = direction(choice['air']), direction(choice['normal'])
    origin = center(body)
    require(dot(air, delta(system['target'], origin)) > 0, '出风背向本房服务区')
    edge = max(zip(choice['body'], choice['body'][1:]+choice['body'][:1]),
               key=lambda pair: dot(air, delta(center(LineString(pair)), origin)))
    require(abs(dot(direction(delta(*edge)), air)) < 1e-5, '出风方向须垂直于出风面')
    require(math.dist(*edge) >= body.area ** .5, '出风口须在机身长边')
    pipe = connection(body, outdoor, choice['hole'], normal)
    corner_angled = bool(choice.get('cornerAngled') or system.get('cornerAngled'))
    if corner_angled:
        require(system.get('kind') == '柜', '仅柜式空调支持靠角 45° 斜放')
        require(0.45 <= abs(dot(air, normal)) <= 0.90, '柜机斜放角度须相对外墙法向呈约 45° 角位布置')
    jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin,system['target'])))])
    for obstacle in system.get('noBlow', []):
        obs_poly = Polygon(obstacle)
        if corner_angled:
            require(not body.intersects(obs_poly), '斜放柜机机身与固定家具区域冲突')
        else:
            require(not jet.intersects(obs_poly), '出风正对固定座位或床位')
    for obstacle in project.get('obstacles', []):
        poly = Polygon(obstacle)
        require(not pipe.intersects(poly) and not body.intersects(poly), '管线或室内机遇到障碍')
    for forbidden in project.get('porchForbiddenZones', []):
        require(not outdoor.intersects(Polygon(forbidden)), '外机落入入户门廊或门扇开启禁放区')
    if 'roomBoundary' in system:
        interior = Polygon(system['roomBoundary'])
        require(interior.covers(body) and interior.covers(Point(system['target'])), '机身或服务区越出房间')
    scale = project.get('mmPerUnit', 1)
    require(math.isfinite(scale) and scale > 0, '绘图单位无效')
    legend = project['holes'][choice['kd']]
    require(legend['diameterMM'] > 0 and legend['heightMM'] >= 0 and legend['kind'] == system['kind'], '孔图例与机型不符')
    require(choice['sleeveLength'] > 0 and len(choice['leader']) >= 2 and
            math.dist(choice['leader'][0], choice['hole'])*scale < .05, '套管或 KD 引线未对应实际孔位')
    front = direction(project['frontNormal'])
    faces_front = dot(front, normal) > .70710678
    reuse = bool(slot.get('host') or slot.get('reuseBlock'))
    rank = 0 if reuse else 1 if dot(front, normal) < -.70710678 else 2
    if faces_front and not reuse:
        recess = slot.get('balconySide')
        require(recess and Polygon(recess['boundary']).covers(outdoor) and
                abs(dot(direction(recess['sideNormal']), front)) < .70710678 and recess['evidence'],
                '入口正面新增机位须改侧背面，或核实阳台侧端')
        rank = 3
    return rank, pipe, edge


def model_obstacles(rows):
    walls = {r['handle']: LineString([g[:2] for g in r['grips'][:2]]) for r in rows
             if r.get('type') == 'TDbWall' and len(r.get('grips', [])) >= 2}
    obstacles = [box(*r['bounds'][0][:2], *r['bounds'][1][:2]) for r in rows
                 if r.get('type') == 'TDbColumn' and len(r.get('bounds', [])) == 2]
    # Include decorative corner columns / facade moldings (A-室外构件 200..1500 mm closed footprints)
    for r in rows:
        if r.get('layer') == 'A-室外构件' and len(r.get('bounds', [])) == 2:
            b = r['bounds']
            w = abs(b[1][0] - b[0][0])
            h = abs(b[1][1] - b[0][1])
            if 200.0 <= w <= 1500.0 and 200.0 <= h <= 1500.0 and (r.get('closed', True) or r.get('type') in ('AcDbPolyline', 'AcDbBlockReference')):
                obstacles.append(box(*b[0][:2], *b[1][:2]))
    obstacles.extend(LineString([g[:2] for g in r['grips'][1:3]]) for r in rows
                     if r.get('type') == 'TDbOpening' and len(r.get('grips', [])) >= 3)
    return walls, obstacles


def _check_site_review_gates(project):
    if project.get('porchReviewRequired') and not project.get('porchForbiddenZones') and not project.get('porchClearanceConfirmed'):
        raise ValueError('模型检出入口门廊/玄关，须填写 porchForbiddenZones 禁放区坐标或显式确认 porchClearanceConfirmed')
    if project.get('furnitureReviewRequired'):
        for system in project.get('systems') or ():
            is_living_dining_cabinet = (
                system.get('kind') == '柜'
                or any(
                    any(k in str(r.get('name') or '') for k in ('客厅', '餐厅', '客餐厅'))
                    for r in (system.get('rooms') or ())
                )
            )
            if is_living_dining_cabinet and not system.get('noBlow') and not system.get('furnitureReview'):
                raise ValueError('模型检出家具块，客餐厅柜机须填写餐桌/沙发 noBlow 避让区或 furnitureReview 复核记录')


def select(project, rows=None, *, report=None):
    """Choose feasible outdoor positions jointly; preserve the original four-tuple API."""
    from itertools import combinations
    from ac_placement import (FACADES, EPS_MM, Option, allocate, check_wall, conflict, floor_model,
                              floor_of, outward_geometry, rear_offset, rear_wall_reviewed, service_cell, check_room_fit)
    from p2_ac_review import floor_id, minimum_clearance_mm, obstacle_intersects, outdoor_obstacles

    systems, slots = project['systems'], project['slots']
    scale = project.get('mmPerUnit', 1)
    require(math.isfinite(scale) and scale > 0, '绘图单位无效')
    threshold = minimum_clearance_mm(project)
    summary = report if report is not None else {}
    summary.update(clearanceMM=threshold, systems=[], warnings=[], pairs=[])
    if not systems:
        return []
    require(all(s.get('rooms') for s in systems), '缺少房间实例')
    require(all(len(s['rooms']) == 1 or s.get('sharedBasis') for s in systems), '共用设备缺少服务范围与容量依据')
    require(bool(project.get('entranceEvidence')), '缺少首层入口定位依据')
    _check_site_review_gates(project)
    require(len(slots) >= len(systems), '可用外机槽位不足')
    floors = [floor_of(s) for s in systems]
    source = list(rows) if rows is not None else None
    models = {floor:floor_model(source, floor, project) for floor in set(floors)} if source is not None else {}
    obstacles = outdoor_obstacles(source or [], project)
    reserved = []
    for name, slot in slots.items():
        if not slot.get('reserved'):
            continue
        level = floor_id(slot) or (floors[0] if len(set(floors)) == 1 else None)
        require(level is not None, '备用机位 ' + name + ' 缺少所属楼层')
        reserved.append((name, level, rectangle(slot['frame'])))

    feasible = []
    for index, (system, floor) in enumerate(zip(systems, floors)):
        options = []
        record = dict(rooms=system['rooms'], floor=floor, candidates=[])
        summary['systems'].append(record)
        location = f"{floor} 层 {', '.join(r['name'] for r in system['rooms'])}"
        if source is not None:
            cell, warning = service_cell(system,models[floor])
            if warning:
                summary['warnings'].append(location + ' ' + warning)
        for choice in system.get('candidates', []):
            name = choice['slot']
            detail = dict(slot=name, wall=choice['wall'], hole=choice['hole'], status='rejected')
            record['candidates'].append(detail)
            try:
                require(name in slots, '候选槽位未登记')
                slot = slots[name]
                require(floor_id(slot) in (None, floor), '候选槽位与服务房间楼层不符')
                rank, pipe, edge = candidate(project, system, choice)
                frame = rectangle(slot['frame'])
                outward_geometry(system, choice, frame)
                if source is not None:
                    check_wall(project, choice, pipe, frame, models[floor], rank)
                    check_room_fit(cell,choice,models[floor][1][choice['wall']],scale)
                depth = rear_offset(frame, system['target'], project['frontNormal'], scale)
                detail.update(facade=FACADES[rank], rearOffsetMM=depth, pipeLengthMM=pipe.length*scale)
                for obs in obstacles:
                    if obs['floor'] not in (None, floor):
                        continue
                    if obstacle_intersects(obs, frame):
                        problem = '待核实体外边界' if obs['source'] == 'unresolved-bounds' else '实体'
                        kind = '结构柱或装饰柱' if obs['kind']=='column' else obs['kind']
                        raise ValueError(f"室外机与 {kind} {obs['handle']} {problem}相交")
                    if obs['kind']=='column':
                        radius = project['holes'][choice['kd']]['diameterMM']/2
                        require(pipe.distance(obs['geometry'])*scale > radius, '连接管或套管遇柱 '+obs['handle'])
                for reserved_name, reserved_floor, shape in reserved:
                    if reserved_floor == floor:
                        gap = shape.distance(frame)*scale
                        require(gap + EPS_MM >= threshold,
                                f'外机与备用机位 {reserved_name} 的轮廓净距 {gap:g} mm 不足')
                option = Option(index, floor, choice, pipe, edge, frame, rank, depth, pipe.length*scale, detail)
                options.append(option)
                detail['status'] = 'feasible'
            except ValueError as exc:
                detail['reason'] = str(exc)
        require(options, location+'：无有效机位。'+' / '.join(d.get('reason','') for d in record['candidates']))
        feasible.append(options)
        active = {tuple(round(v*scale,3) for v in rectangle(slots[c['slot']]['frame']).centroid.coords[0])
                  for c in system.get('candidates',[]) if c['slot'] in slots}
        bedroom = any(required_room(r['name']) and any(word in r['name'] for word in
                      ('卧','套房','睡房','老人','长辈','父母','儿童','孩','女儿','儿子','婴儿','客房','保姆','佣人'))
                      for r in system['rooms'])
        if bedroom and len(active) <= 1:
            review = system.get('rearWallReview') or {}
            verified = source is not None and rear_wall_reviewed(system, review, models[floor],
                                                                project['frontNormal'], scale)
            if verified:
                record['rearWallReview'] = review
            else:
                summary['warnings'].append(f'{location} {options[0].slot} 仅有一个机位候选，后侧实墙段尚未核实。')
    chosen = allocate(feasible, scale, threshold)
    for c in chosen:
        summary['systems'][c.system]['selectedSlot'] = c.slot
        c.detail['status'] = 'selected'
        for alternative in feasible[c.system]:
            if alternative is c:
                continue
            reasons = [reason for other in chosen if other.system != c.system
                       if (reason := conflict(alternative, other, scale, threshold))]
            alternative.detail['reason'] = ' / '.join(reasons) or '按立面、侧墙靠后程度及管长综合比选'
    for a,b in combinations(chosen,2):
        if a.floor == b.floor:
            pts = nearest_points(a.frame, b.frame)
            summary['pairs'].append(dict(floor=a.floor, slots=[a.slot,b.slot],
                                        clearanceMM=a.frame.distance(b.frame)*scale,
                                        nearestPoints=[list(p.coords[0]) for p in pts]))
    return [(systems[c.system], c.choice, c.pipe, c.edge) for c in chosen]


def generate(project, model=None, *, native_section2=False):
    use_sec2 = bool(native_section2 or project.get('useSection2NativeSymbols'))
    if use_sec2:
        result = {
            'architecturalLines': [],
            'texts': [],
            'acBlocks': [],
            'templateClones': [],
            'kitchenBathHoles': [],
            'constructionTemplateDwg': '平面标注.dwg',
            'layerSpecs': [dict(name=SECTION2_AC_LAYER, aci=SECTION2_AC_LAYER_ACI, weight=18)],
        }
    else:
        result = {
            'architecturalLines': [],
            'texts': [],
            'acBlocks': [],
            'layerSpecs': [dict(name=n, aci=AC_LAYER_ACI, weight=v) for n, v in ((UNIT, 13), (PIPE, 9), (HOLE, 18), (NOTE, 13))],
        }
    def stroke(layer, pts, closed=False):
        result['architecturalLines'].append(dict(layer=layer, points=list(pts), closed=closed))
    used = set()
    represented = [tuple((r['floor'],r['name'],tuple(r.get('point',[])),r.get('handle',''))) for system in project['systems'] for r in system['rooms']]
    require(len(set(represented))==len(represented),'同一房间重复登记')
    selection = {}
    result['outdoorPlacement'] = selection
    for system, c, pipe, edge in select(project, model, report=selection):
        used.add(c['slot'])
        air, normal = direction(c['air']), direction(c['normal'])
        scale = project.get('mmPerUnit', 1)
        if use_sec2:
            indoor_donor = c.get('indoorDonor') or SECTION2_INDOOR_DONORS.get(system['kind'], '1AB0')
            indoor_rot = (
                (math.atan2(air[1], air[0]) - math.pi)
                if system['kind'] == '挂'
                else (math.atan2(air[1], air[0]) - math.pi / 2.0)
            )
            body_ctr = center(rectangle(c['body']))
            result['templateClones'].append(dict(
                handle=indoor_donor,
                layer=SECTION2_AC_LAYER,
                anchor=[float(body_ctr[0]), float(body_ctr[1])],
                rotation=float(indoor_rot),
                scale=1.0,
                normalizeBlockScale=True,
                centerOnAnchor=True,
            ))
            hole_rot = float(c.get('holeBlockRotation', math.atan2(normal[1], normal[0]) - math.pi / 2.0))
            hole_block_donor = c.get('holeBlockDonor') or SECTION2_KD_HOLE_BLOCK_DONOR
            result['kitchenBathHoles'].append(dict(
                code=c['kd'],
                layer=SECTION2_AC_LAYER,
                point=[float(c['hole'][0]), float(c['hole'][1])],
                diameterMM=float(project['holes'][c['kd']]['diameterMM']),
                leader=[[float(p[0]), float(p[1])] for p in c['leader']],
                labelAt=[float(c['labelAt'][0]), float(c['labelAt'][1])],
                textHeight=float(project['kdTextHeight']),
                donor=SECTION2_KD_CALLOUT_DONORS.get(c['kd'], ''),
                holeBlockDonor=hole_block_donor,
                rotation=hole_rot,
                scale=1.0,
            ))
        else:
            lateral = (-air[1], air[0])
            middle = center(LineString(edge))
            depth = rectangle(c['body']).area / math.dist(*edge)
            stroke(UNIT, c['body'], True)
            stroke(UNIT, [offset(offset(middle, lateral, s*.42*math.dist(*edge)), air, -.2*depth) for s in (-1,1)])
            stroke(UNIT, [offset(offset(middle,lateral,-75/scale),air,25/scale),offset(middle,air,90/scale),
                          offset(offset(middle,lateral,75/scale),air,25/scale)])
            tangent = (-normal[1],normal[0])
            radius = project['holes'][c['kd']]['diameterMM']/(2*scale)
            stroke(HOLE,[offset(offset(c['hole'], normal, i*c['sleeveLength']/2), tangent, j*radius)
                         for i,j in ((-1,-1),(1,-1),(1,1),(-1,1))],True)
            stroke(HOLE,[offset(c['hole'],normal,s*(c['sleeveLength']/2+40/scale)) for s in (-1,1)])
            stroke(PIPE,pipe.coords)
            stroke(NOTE,c['leader'])
            result['texts'].append(dict(value=c['kd'], layer=NOTE,p=c['labelAt'],height=project['kdTextHeight']))
    for key,slot in project['slots'].items():
        if key not in used and not slot.get('reserved'):
            continue
        if slot.get('reuseBlock'):
            continue
        if use_sec2 and not slot.get('host'):
            fpoly = rectangle(slot['frame'])
            fminx, fminy, fmaxx, fmaxy = fpoly.bounds
            fctr = center(fpoly)
            out_rot = float(slot.get('rotation', 0.0 if (fmaxx - fminx) >= (fmaxy - fminy) else math.pi / 2.0))
            out_donor = slot.get('donor') or SECTION2_OUTDOOR_DONORS.get(slot.get('unitKind', 'lowSingle'), '1AB1')
            result['templateClones'].append(dict(
                handle=out_donor,
                layer=SECTION2_AC_LAYER,
                anchor=[float(fctr[0]), float(fctr[1])],
                rotation=out_rot,
                scale=1.0,
                normalizeBlockScale=True,
                centerOnAnchor=True,
            ))
            continue
        block_spec = dict(host=slot.get('host'),frame=slot['frame'], textAt=slot.get('textAt',center(rectangle(slot['frame']))),
                          angle=slot.get('angle',0),height=slot['textHeight'])
        if use_sec2:
            block_spec['layer'] = SECTION2_AC_LAYER
        result['acBlocks'].append(block_spec)
    if project.get('legendLayouts'):
        result['paperNoteAdditions'] = [dict(layout=layout,position=pt,lines=[
            f"{key} {entry['kind']}机孔 Φ{entry['diameterMM']:g}，孔中心距楼面 {entry['heightMM']:g} mm。"
            for key,entry in project['holes'].items()]) for layout,pt in project['legendLayouts'].items()]
    return result


def _norm_room(text):
    return ''.join(str(text or '').split())


def room_names(row):
    if row.get('layer') != 'A-房间名称':
        return []
    parts = [
        p['value'].strip()
        for p in row.get('parts', [])
        if p.get('kind', 'text') == 'text' and str(p.get('value', '')).strip()
    ]
    if not parts:
        return []
    joined = ''.join(parts)
    if len(parts) == 1:
        return [parts[0]]
    if row.get('type') == 'TDbText':
        return [joined]
    return list(dict.fromkeys([*parts, joined]))


def eligible(rows):
    return {r['handle'] for r in rows if any(required_room(n) for n in room_names(r))}


def native_kd_callouts(rows, tolerance, hole_codes):
    """Index callouts by their actual native leader origin, independently of label position."""
    callouts = []
    for row in rows:
        if row.get('type') not in ('TDbSymbComposing', 'TDbSymbMultiLeader') or row.get('layer') not in VALID_KD_LAYERS:
            continue
        parts = row.get('parts', ())
        texts = [part for part in parts if (str(part.get('value', '')).strip() in hole_codes
                 or re.fullmatch(r'KD[0-9]+', str(part.get('value', '')).strip()))]
        if not texts:
            continue
        first_line = next((p for p in parts if p.get('kind') == 'line' and p.get('a') and p.get('b')
                           and Point(p['a']).distance(Point(p['b'])) > tolerance), None)
        anchor = None
        if first_line:
            start = Point(first_line['a'])
            grips = row.get('grips') or []
            if not grips or start.distance(Point(grips[0])) <= tolerance:
                anchor = start
            elif Point(first_line['b']).distance(Point(grips[0])) <= tolerance:
                anchor = Point(grips[0])
        callouts.append((row, texts, anchor))
    return callouts


def check(rows, project):
    """Read actual CAD geometry in WCS. The design input supplies room and site intent."""
    errors, measured = [], []
    required = eligible(rows)
    any_ac = any(r['layer'] in (UNIT,PIPE,HOLE,NOTE,SECTION2_AC_LAYER) for r in rows)
    if project is None:
        return dict(verified=not(required or any_ac), issues=['缺少逐房空调依据'] if required or any_ac else [], rooms=[])
    scale = project.get('mmPerUnit',1)
    tol = .05/scale
    roots = {r['handle']:r for r in rows}
    def bounds(r):return box(*r['bounds'][0],*r['bounds'][1])
    def polygon(r):return Polygon(r['vertices'])
    def one(items, message):
        matches=list(items)
        require(len(matches)==1, message+'（匹配 '+str(len(matches))+'）')
        return matches[0]
    devices = [r for r in rows if r['layer']==UNIT]
    pipes = [r for r in rows if r['layer']==PIPE]
    sleeves = [r for r in rows if r['layer']==HOLE and r.get('closed')]
    sec2_indoors = [
        r for r in rows
        if r.get('type') == 'AcDbBlockReference'
        and r.get('layer') == SECTION2_AC_LAYER
        and _base_block_name(r.get('blockName')) in SECTION2_INDOOR_BLOCKS
        and len(r.get('bounds', [])) == 2
    ]
    sec2_sleeves = [
        r for r in rows
        if r.get('type') == 'AcDbBlockReference'
        and r.get('layer') == SECTION2_AC_LAYER
        and _base_block_name(r.get('blockName')) == SECTION2_HOLE_BLOCK_NAME
        and len(r.get('bounds', [])) == 2
    ]
    pure_sec2 = bool(sec2_indoors and not devices and not pipes)
    reused_blocks = {slot['reuseBlock'] for slot in project['slots'].values() if slot.get('reuseBlock')}
    blocks = [
        r for r in rows
        if r['type'] == 'AcDbBlockReference'
        and _base_block_name(r.get('blockName')) not in SECTION2_NON_OUTDOOR_BLOCKS
        and (r['layer'] in VALID_OUTDOOR_BLOCK_LAYERS or r['handle'] in reused_blocks
             or (r['layer'] in OUTDOOR_LAYERS and any(p.get('value')=='AC' for p in r.get('acParts', ()))))
    ]
    labels = [(r,p) for r in rows for p in r.get('parts',[]) if p.get('value') and p.get('bounds')]
    opening_labels = [
        (r,p) for r in rows if r.get('type') == 'TDbOpening'
        for p in r.get('parts', []) if p.get('kind', 'text') == 'text' and p.get('bounds')
    ]
    from p2_ac_review import audit_outdoors, floor_id, outdoor_obstacles
    def on_floor(row, level):
        return not level or floor_id(row) in (None, level)

    def block_shape(r):
        parts=r.get('acParts',[])
        require(len(parts)==3,'外机块应含框、单斜线、AC 三件')
        frame=one((p for p in parts if p.get('closed')), '外机闭合框')
        poly=rectangle(frame['points'])
        diagonal=one((p for p in parts if p['kind']=='line'), '外机对角线')['points']
        vertices=frame['points']
        require(any(max(math.dist(diagonal[0],v), math.dist(diagonal[1],vertices[(i+2)%4]))<tol
                    for i,v in enumerate(vertices)), '斜线未接对角')
        words=one((p for p in parts if p.get('value')=='AC'), '块内 AC')
        ink=Polygon(words['corners'])
        require(ink.is_valid and ink.area>0 and poly.contains(ink),'AC 字形超出机框')
        require(not any(ink.intersects(bounds(p)) for row,p in labels if on_floor(row, floor_id(r))),'AC 与原图标注重叠')
        require(not any(poly.intersects(bounds(p)) for row,p in opening_labels if on_floor(row, floor_id(r))),'外机框与门窗编号重叠')
        return poly
    frames={}
    for r in blocks:
        try: frames[r['handle']]=block_shape(r)
        except (ValueError,KeyError) as exc:errors.append(r['handle']+' '+str(exc))
    if any(r['type'] in ('AcDbText','AcDbMText') and any(p.get('value','').strip()=='AC' for p in r.get('parts',[])) for r in rows if r['layer'] in (UNIT,NOTE,SECTION2_AC_LAYER)):
        errors.append('机框外存在独立 AC 文字')
    try:
        outdoor = audit_outdoors(rows, project, blocks)
    except (KeyError, ValueError, TypeError) as exc:
        return dict(verified=False, issues=errors+[str(exc)], rooms=[])
    errors.extend(outdoor['issues'])
    selection = {}
    outdoor['selection'] = selection
    seen_rooms,seen_pipes,seen_blocks,seen_sleeves,seen_indoor=set(),set(),set(),set(),set()
    try:
        chosen = select(project, rows, report=selection)
    except (KeyError,ValueError,TypeError) as exc:
        return dict(verified=False,issues=errors+[str(exc)],rooms=[],outdoorPlacement=outdoor)
    from p2_ac_review import compare_installed_slots
    errors.extend(compare_installed_slots(outdoor, project, chosen, max(tol,80/scale) if pure_sec2 else tol))
    from ac_placement import floor_model
    columns = [obs for obs in outdoor_obstacles(rows, project) if obs['kind']=='column']
    observed_floors = {f['block']: f['floor'] for f in outdoor['frames']}
    floor_geometry = {}
    kd_callouts = native_kd_callouts(rows, tol, project['holes'])
    seen_callouts = set()
    for system,c,expected,edge in chosen:
        try:
            level = floor_id(system['rooms'][0])
            if level not in floor_geometry:
                _, walls, openings, *_ = floor_model(rows, level, project)
                floor_geometry[level] = walls, openings + [obs['geometry'] for obs in columns if obs['floor'] in (None, level)]
            walls, obstacles = floor_geometry[level]
            if any(is_excluded_living_room(t['name']) for t in system['rooms']) and not system.get('allowLivingRoomOverride'):
                raise ValueError('起居室按规则不设空调，禁止布置机位或 KD 孔')
            if c['kd'] in ('KD1', 'KD2', 'KD3') and not system.get('kdOverrideBasis'):
                expected_kds = {expected_kd_for_room(t['name']) for t in system['rooms'] if expected_kd_for_room(t['name'])}
                if 'KD2' in expected_kds:
                    require(c['kd'] == 'KD2', '客厅/餐厅空调孔须标 KD2，禁止误标 ' + c['kd'])
                elif 'KD1' in expected_kds:
                    require(c['kd'] in ('KD1', 'KD3'), '卧室/书房等非客餐厅房间空调孔须标 KD1 或 KD3，禁止误标 ' + c['kd'])
            handles=[]
            for target in system['rooms']:
                target_norm = _norm_room(target['name'])
                row=one((r for r in rows if on_floor(r,level) and target_norm in {_norm_room(n) for n in room_names(r)} and
                         (r['handle']==target.get('handle') or ('point' in target and bounds(r).buffer(tol).covers(Point(target['point']))))), '房名与位置')
                h=row['handle']
                require(h not in seen_rooms,'房间重复配对')
                seen_rooms.add(h);handles.append(h)
            require(len(handles)==1 or system.get('sharedBasis'),'共用设备缺服务范围与容量依据')
            hole=Point(c['hole'])
            if pure_sec2:
                blk_tol = max(tol, 150.0 / scale)
                want_ctr = Point(center(rectangle(c['body'])))
                ind = one((r for r in sec2_indoors if on_floor(r,level) and Point(center(bounds(r))).distance(want_ctr) <= blk_tol), '第二部分室内机块')
                require(ind['handle'] not in seen_indoor, '重复占用室内机')
                seen_indoor.add(ind['handle'])
                body = bounds(ind)
                origin = center(body)
                air = direction(c['air'])
                corner_angled = bool(c.get('cornerAngled') or system.get('cornerAngled'))
                jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin, system['target'])))])
                for no_blow in system.get('noBlow', []):
                    obs_poly = Polygon(no_blow)
                    if corner_angled:
                        require(not rectangle(c['body']).intersects(obs_poly), '斜放柜机机身与固定家具区域冲突')
                    else:
                        require(not jet.intersects(obs_poly), '实际出风方向直吹固定座位/餐桌/床位')
                sleeve = one((r for r in sec2_sleeves if on_floor(r,level) and Point(center(bounds(r))).distance(hole) <= blk_tol), '第二部分穿墙留洞块')
                require(sleeve['handle'] not in seen_sleeves, '重复占用墙孔留洞块')
                seen_sleeves.add(sleeve['handle'])
                line = expected
                pipe_handle = None
                sleeve_handle = sleeve['handle']
                walls_hit = [h for h, w in walls.items() if line.intersects(w)]
                require(walls_hit == [c['wall']] and walls[c['wall']].distance(hole) < tol, '未从孔中心单穿指定墙')
                require(not any(bounds(sleeve).intersects(g) or line.intersects(g) for g in obstacles), '穿门窗洞、柱或装饰线脚')
            else:
                ind=one((r for r in devices if on_floor(r,level) and r.get('closed') and polygon(r).hausdorff_distance(rectangle(c['body']))<tol),'室内机轮廓')
                require(ind['handle'] not in seen_indoor,'重复占用室内机')
                seen_indoor.add(ind['handle'])
                body=polygon(ind);origin=center(body)
                face=one((LineString(r['vertices']) for r in devices if on_floor(r,level) and len(r.get('vertices',[]))==2 and body.contains(LineString(r['vertices']))),'机身出风口')
                arrow=one((r['vertices'] for r in devices if on_floor(r,level) and len(r.get('vertices',[]))==3 and
                           LineString(edge).distance(Point(r['vertices'][1]))<=150/scale),'出风箭头')
                a,tip,b=arrow
                air=direction(delta(tip,center(LineString([a,b]))))
                require(dot(air,direction(c['air']))>.99 and dot(air,delta(center(face),origin))>0 and
                        dot(air,delta(system['target'],origin))>0,'出风面或箭头反向')
                corner_angled = bool(c.get('cornerAngled') or system.get('cornerAngled'))
                jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin, system['target'])))])
                for no_blow in system.get('noBlow', []):
                    obs_poly = Polygon(no_blow)
                    if corner_angled:
                        require(not body.intersects(obs_poly), '斜放柜机机身与固定家具区域冲突')
                    else:
                        require(not jet.intersects(obs_poly), '实际出风方向直吹固定座位/餐桌/床位')
                pipe=one((r for r in pipes if on_floor(r,level) and len(r.get('vertices',[]))>=2 and LineString(r['vertices']).distance(hole)<tol),'穿孔管线')
                line=LineString(pipe['vertices'])
                require(len(pipe['vertices'])==2 and not pipe.get('closed') and line.hausdorff_distance(expected)<tol,'连接管折转或两端脱离设备')
                require(pipe['handle'] not in seen_pipes,'重复占用管线')
                seen_pipes.add(pipe['handle'])
                pipe_handle = pipe['handle']
                sleeve=one((r for r in sleeves if on_floor(r,level) and polygon(r).centroid.distance(hole)<tol),'墙孔套管')
                seen_sleeves.add(sleeve['handle'])
                sleeve_handle = sleeve['handle']
                sleeve_frame=rectangle(sleeve['vertices'])
                normal=direction(c['normal'])
                projections=[dot(delta(pt,c['hole']), normal) for pt in sleeve_frame.exterior.coords]
                thickness=max(projections)-min(projections)
                require(abs(thickness-c['sleeveLength'])<tol and
                        abs(sleeve_frame.area/thickness*scale-project['holes'][c['kd']]['diameterMM'])<.05,'套管长度或孔径与项目图例不符')
                walls_hit=[h for h,w in walls.items() if line.intersects(w)]
                require(walls_hit==[c['wall']] and walls[c['wall']].distance(hole)<tol,'未从孔中心单穿指定墙')
                require(not any(polygon(sleeve).intersects(g) or line.intersects(g) for g in obstacles),'穿门窗洞或柱')
            slot=project['slots'][c['slot']]
            frame=rectangle(slot['frame'])
            out_tol = max(tol, 80.0 / scale) if pure_sec2 else tol
            bh=one((h for h,g in frames.items() if observed_floors.get(h) in (None, level) and g.hausdorff_distance(frame)<out_tol),'配对的室外机块')
            require(bh not in seen_blocks,'重复占用外机')
            seen_blocks.add(bh)
            for forbidden in project.get('porchForbiddenZones', []):
                require(not frames[bh].intersects(Polygon(forbidden)), '外机落入入户门廊或门扇开启禁放区')
            if slot.get('reuseBlock'):
                require(bh==slot['reuseBlock'], '既有外机引用被错配')
            wallvector=direction(delta(*walls[c['wall']].coords))
            require(abs(dot(wallvector,direction(c['normal'])))<.001,'管线斜穿墙面')
            if slot.get('balconySide'):
                railing=roots[slot['balconySide']['evidence']]
                rail=LineString(railing['vertices'])
                require(abs(dot(direction(delta(rail.coords[-1],rail.coords[0])),direction(slot['balconySide']['sideNormal'])))<.001
                        and rail.distance(frame) < max(math.dist(a,b) for a,b in zip(slot['frame'],slot['frame'][1:]+slot['frame'][:1])),
                        '阳台侧端与已取栏板不符')
            if slot.get('host'):
                require(bounds(roots[slot['host']]).buffer(tol).covers(frame),'设备越出采用的原机位')
            actual_hole = Point(center(bounds(sleeve))) if pure_sec2 else polygon(sleeve).centroid
            native_hits = [(row, texts) for row, texts, anchor in kd_callouts if on_floor(row, level)
                           and anchor is not None and anchor.distance(actual_hole) <= tol]
            if native_hits or pure_sec2:
                lead_row, texts = one(native_hits, 'KD 原生标孔引注')
                kd_part = one(texts, 'KD 原生引注孔号')
                require(str(kd_part.get('value', '')).strip() == c['kd'] and kd_part.get('bounds'), 'KD 原生引注孔号不符或字框缺失')
                lead_handle = lead_row['handle']
                require(lead_handle not in seen_callouts, '重复占用 KD 原生标孔引注')
                seen_callouts.add(lead_handle)
            else:
                lead=one((r for r in rows if on_floor(r,level) and r['layer']==NOTE and r.get('vertices') and
                          Point(r['vertices'][0]).distance(hole)<tol),'KD 标孔引线')
                kd_part=one((p for r in rows if on_floor(r,level) and r['layer']==NOTE for p in r.get('parts',[]) if p.get('value')==c['kd'] and
                     bounds(p).distance(Point(lead['vertices'][-1])) < project['kdTextHeight']), 'KD 孔号')
                lead_handle = lead['handle']
            port=min((Point(p) for p in line.coords),key=lambda p:p.distance(body))
            measured.append(dict(rooms=handles,block=bh,pipe=pipe_handle,sleeve=sleeve_handle,indoor=ind['handle'],
                                 leader=lead_handle,kdBounds=kd_part['bounds'],section2Native=pure_sec2,
                                 wall=c['wall'],slot=c['slot'],air=air,
                                 hole=c['kd'],crossings=1,bends=0,gapMM=port.distance(hole)*scale,
                                 wallGapMM=port.distance(bounds(roots[c['wall']]))*scale,
                                 location=slot.get('host') or '拟设',roomList=system['rooms'],
                                 furnitureReview=system.get('furnitureReview'),installationNotes=system.get('installationNotes',[])))
        except (ValueError,KeyError,IndexError) as exc:
            errors.append('/'.join(r['name'] for r in system['rooms'])+' '+str(exc))
    for slot in project['slots'].values():
        if slot.get('reserved'):
            r_tol = max(tol, 80.0 / scale) if pure_sec2 else tol
            seen_blocks.update(h for h,g in frames.items() if g.hausdorff_distance(rectangle(slot['frame']))<r_tol)
            if not any(g.hausdorff_distance(rectangle(slot['frame']))<r_tol for g in frames.values()):
                errors.append('备用机位缺少合规块')
    orphan_callouts = {row['handle'] for row, _, _ in kd_callouts} - seen_callouts
    if orphan_callouts:
        errors.append('存在未配对 KD 原生标孔引注 '+', '.join(sorted(orphan_callouts)))
    if required-seen_rooms:errors.append('房间漏设 '+', '.join(sorted(required-seen_rooms)))
    if pure_sec2:
        if seen_indoor != {r['handle'] for r in sec2_indoors}: errors.append('存在未配对第二部分室内机块')
        if seen_sleeves != {r['handle'] for r in sec2_sleeves}: errors.append('存在未配对第二部分空调留洞块')
    else:
        if seen_indoor!={r['handle'] for r in devices if r.get('closed')}: errors.append('存在未配对室内机或散置的外机框')
        if seen_pipes!={r['handle'] for r in pipes} or seen_sleeves!={r['handle'] for r in sleeves}:errors.append('存在未配对管线或套管')
    if seen_blocks!={r['handle'] for r in blocks}:errors.append('存在未登记外机')
    return dict(verified=not errors,issues=errors,rooms=measured,outdoorPlacement=outdoor)


def reopened_model(model, drawing):
    receipt=read(model.parent/'result.json')
    require(receipt['sourceSHA256']==digest(drawing) and receipt['products']['model.jsonl']==digest(model),
            '重开数据与指定 DWG 指纹不符')
    return list(map(json.loads,model.read_text('utf-8-sig').splitlines()))


def model_from_survey(survey_path, drawing):
    survey_path = Path(survey_path)
    receipt = read(survey_path.parent / 'receipt.json')
    require(receipt.get('sourceSHA256') == digest(drawing)
            and receipt.get('products', {}).get(survey_path.name) == digest(survey_path),
            '体检数据与指定 DWG 指纹不符')
    rows = []
    for obj in read(survey_path).get('objects', []):
        row = dict(obj, handle=obj['handle'], type=obj.get('type', ''), layer=obj.get('layer', ''))
        for field in ('vertices', 'closed', 'center', 'radius'):
            if field not in row and field in (obj.get('geometry') or {}):
                row[field] = obj['geometry'][field]
        bounds = obj.get('bounds')
        if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
            row['bounds'] = [list(bounds[0][:2]), list(bounds[1][:2])]
        grips = obj.get('grips')
        if isinstance(grips, list):
            row['grips'] = [list(g[:2]) for g in grips if isinstance(g, (list, tuple)) and len(g) >= 2]
        rows.append(row)
    return rows


def check_print(plots, drawing, report):
    """Match each straight pipe, indoor unit, KD leader/text and AC lettering to the appropriate native PDF."""
    import pymupdf
    from plotted_caption_heights import project, caption_layout, MM_PER_POINT
    from ac_plot_clearance import ACPrintInk, leader_crossings
    records = {r['handle']:r for r in reopened_model(plots/'model.jsonl',drawing)}
    receipt = read(plots/'result.json')
    require(digest(plots/'viewports.json')==receipt['products']['viewports.json'],'出图视口指纹不一致')
    views = read(plots/'viewports.json')
    overlaps = leader_crossings(report['rooms'], records, receipt['layouts'])
    print_issues = [f"{hit['layout']} KD 实物引线 {hit['leader']} 正穿外机 {hit['block']} 的 AC 字框，"
                    f"穿入长度 {hit['lengthDrawingUnits']:.3f} 绘图单位" for hit in overlaps]

    opening_caption_boxes = [
        p['bounds']
        for r in records.values()
        if r.get('type') == 'TDbOpening'
        for p in r.get('parts', [])
        if p.get('kind', 'text') == 'text' and p.get('bounds')
    ]
    found = []
    for index, layout in enumerate(receipt['layouts'],1):
        pdf=plots/f'sheet-{index}.pdf'
        require(digest(pdf)==receipt['products'][pdf.name],'同版 PDF 指纹不一致')
        with pymupdf.open(pdf) as doc, ACPrintInk(pdf, (*OUTDOOR_LAYERS, NOTE, PIPE, HOLE)) as layer_ink:
            page=doc[0]
            height=page.rect.height*MM_PER_POINT
            paths=page.get_drawings()
            strokes=[LineString([list(cmd[1]),list(cmd[2])]) for path in paths if path.get('layer')==PIPE
                     for cmd in path['items'] if cmd[0]=='l']
            note_paths = [p for p in paths if p.get('layer') in (NOTE, SECTION2_AC_LAYER, '0')]
            unit_paths = [p for p in paths if p.get('layer') in (UNIT, SECTION2_AC_LAYER, '0')]
            for item in report['rooms']:
                room=item['roomList'][0]
                if caption_layout(room.get('view',room['floor']),receipt['layouts'])!=layout:
                    continue
                pipe_handle = item.get('pipe')
                vertices = records[pipe_handle]['vertices'] if pipe_handle and pipe_handle in records else None
                block_row = records[item['block']]
                block_layer = block_row.get('layer', UNIT)
                glyph=next(p for p in block_row['acParts'] if p.get('value')=='AC')
                x,y,z,t=Polygon(glyph['corners']).bounds
                frame_part = next((p for p in block_row['acParts'] if p.get('closed') and p.get('points')), None)
                frame_box = Polygon(frame_part['points']).bounds if frame_part else None
                leader_row = records.get(item['leader']) if item.get('leader') else None
                leader_vertices = None
                if leader_row:
                    if leader_row.get('vertices'):
                        leader_vertices = leader_row['vertices']
                    else:
                        line_pts = [
                            pt
                            for part in leader_row.get('parts', ())
                            if part.get('kind') == 'line'
                            for pt in (part.get('a'), part.get('b'))
                            if isinstance(pt, (list, tuple)) and len(pt) >= 2
                        ]
                        if len(line_pts) >= 2:
                            leader_vertices = line_pts
                indoor_row = records.get(item['indoor']) if item.get('indoor') else None
                indoor_bounds = None
                if indoor_row:
                    if indoor_row.get('vertices'):
                        indoor_bounds = Polygon(indoor_row['vertices']).bounds
                    elif indoor_row.get('bounds'):
                        ib = indoor_row['bounds']
                        indoor_bounds = (min(ib[0][0], ib[1][0]), min(ib[0][1], ib[1][1]), max(ib[0][0], ib[1][0]), max(ib[0][1], ib[1][1]))
                sleeve_row = records.get(item['sleeve']) if item.get('sleeve') else None
                sleeve_bounds = None
                if sleeve_row and sleeve_row.get('bounds'):
                    sb = sleeve_row['bounds']
                    sleeve_bounds = (min(sb[0][0], sb[1][0]), min(sb[0][1], sb[1][1]), max(sb[0][0], sb[1][0]), max(sb[0][1], sb[1][1]))
                kd_bounds = item.get('kdBounds')
                overlap_msg = None
                for view in views[layout]:
                    ink=project([(x,y),(z,t)],view,height)
                    if not ink:
                        continue
                    if vertices is not None:
                        points=[project([v,v],view,height) for v in vertices]
                        if not all(points):
                            continue
                        pipe=LineString([(p[0]/MM_PER_POINT,p[1]/MM_PER_POINT) for p in points])
                        if not any(pipe.hausdorff_distance(s)*MM_PER_POINT<.09 for s in strokes):
                            continue
                    gx,gy,gz,gt=ink
                    enclosure=pymupdf.Rect(gx-.10,gy-.10,gz+.10,gt+.10)
                    allowed_layers = (UNIT, '0', block_layer)
                    letters=[p for p in paths if p.get('layer') in allowed_layers and
                             enclosure.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) and
                             max(p['rect'].width,p['rect'].height)*MM_PER_POINT>.2]
                    if not letters:
                        continue
                    if indoor_bounds is not None:
                        ibox = project([(indoor_bounds[0], indoor_bounds[1]), (indoor_bounds[2], indoor_bounds[3])], view, height)
                        if not ibox:
                            continue
                        irect = pymupdf.Rect(ibox[0]-.20, ibox[1]-.20, ibox[2]+.20, ibox[3]+.20)
                        if not any(irect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in unit_paths):
                            continue
                    if sleeve_bounds is not None and vertices is None:
                        sbox_p = project([(sleeve_bounds[0], sleeve_bounds[1]), (sleeve_bounds[2], sleeve_bounds[3])], view, height)
                        if not sbox_p:
                            continue
                        srect = pymupdf.Rect(sbox_p[0]-.20, sbox_p[1]-.20, sbox_p[2]+.20, sbox_p[3]+.20)
                        if not any(srect.intersects(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in note_paths):
                            continue
                    if leader_vertices:
                        lpts = [project([v, v], view, height) for v in leader_vertices]
                        if not all(lpts):
                            continue
                        lrect = pymupdf.Rect(min(p[0] for p in lpts)-.15, min(p[1] for p in lpts)-.15,
                                             max(p[2] for p in lpts)+.15, max(p[3] for p in lpts)+.15)
                        if not any(lrect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in note_paths):
                            continue
                    kbox = None
                    if kd_bounds:
                        kbox = project(kd_bounds, view, height)
                        if not kbox:
                            continue
                        krect = pymupdf.Rect(kbox[0]-.15, kbox[1]-.15, kbox[2]+.15, kbox[3]+.15)
                        if not any(krect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) and
                                   max(p['rect'].width, p['rect'].height)*MM_PER_POINT > .15 for p in note_paths):
                            continue
                    fbox = project([(frame_box[0], frame_box[1]), (frame_box[2], frame_box[3])], view, height) if frame_box else None
                    raw_ink = pymupdf.Rect(gx, gy, gz, gt)
                    frame_rect = pymupdf.Rect(*fbox) if fbox else None
                    kd_clearance_mm = float(report.get('kdOpeningClearanceMM', 1.0))
                    kd_rect = pymupdf.Rect(
                        kbox[0] - kd_clearance_mm, kbox[1] - kd_clearance_mm,
                        kbox[2] + kd_clearance_mm, kbox[3] + kd_clearance_mm,
                    ) if kbox else None
                    collides = False
                    for ob in opening_caption_boxes:
                        o_proj = project(ob, view, height)
                        if o_proj is None:
                            continue
                        o_rect = pymupdf.Rect(*o_proj)
                        if raw_ink.intersects(o_rect):
                            overlap_msg = layout + ' 框内 AC 字形与实打门窗编号重叠 ' + item['block']
                            collides = True
                            break
                        if frame_rect is not None and frame_rect.intersects(o_rect):
                            overlap_msg = layout + ' 外机框与实打门窗编号重叠 ' + item['block']
                            collides = True
                            break
                        if kd_rect is not None and kd_rect.intersects(o_rect):
                            overlap_msg = layout + ' KD 孔号与实打门窗编号重叠或净距不足 ' + item['block']
                            collides = True
                            break
                    if collides:
                        continue
                    projected = [project([corner,corner],view,height) for corner in glyph['corners']]
                    if not all(projected):
                        continue
                    labels = {'AC': [(p[0]/MM_PER_POINT,p[1]/MM_PER_POINT) for p in projected]}
                    if kbox:
                        kx,ky,kz,kt = [v/MM_PER_POINT for v in kbox]
                        labels['KD'] = [(kx,ky),(kz,ky),(kz,kt),(kx,kt)]
                    ink_check = {name: layer_ink.measure(page, corners) for name,corners in labels.items()}
                    clashes = [name for name,v in ink_check.items() if v.get('visibleOtherLayerPixels',0)]
                    if clashes:
                        overlap_msg = f"{layout} 外机 {item['block']} " + '、'.join(
                            f"{name} 字框有 {ink_check[name]['visibleOtherLayerPixels']} 个其他图层可见墨迹像素" for name in clashes)
                        continue
                    found.append(dict(pipe=item['pipe'], block=item['block'], indoor=item.get('indoor'), letterInk=ink_check,
                                      leader=item.get('leader'), kdVerified=bool(kd_bounds),
                                      layout=layout, pdfSHA256=receipt['products'][pdf.name]))
                    break
                else:
                    print_issues.append(overlap_msg or (layout + ' 出图未匹配直管、室内机、KD 标注或框内 AC 字形 ' + item['block']))
    if print_issues:
        raise ValueError(' / '.join(dict.fromkeys(print_issues)))
    require(len(found)==len(report['rooms']),'空调实打覆盖不全')
    return found


def apply_to_copy(project, drawing, destination, work):
    """AC-only revision of an existing furnished architectural plan."""
    import os
    import shutil
    import tempfile
    from drawing_review_host import ReviewSession
    from source_plan_host import SourcePlanSession
    from plan_runtime_identity import write_new

    root=Path(__file__).resolve().parents[1]
    source=drawing.resolve(strict=True)
    destination=destination.resolve()
    require(destination.suffix.lower()=='.dwg' and not destination.exists(),'请指定尚不存在的输出 DWG')
    work.mkdir(parents=True,exist_ok=False)
    before=digest(source)
    with ReviewSession(root) as reader:
        reader.execute(source,work/'source')
    rows=reopened_model(work/'source/model.jsonl',source)
    spec=generate(project,rows)
    placement = spec.pop('outdoorPlacement', None)
    if placement is not None:
        write_new(work/'p2-outdoor-placement.json', dict(sourceSHA256=before, **placement))
    use_sec2 = bool(project.get('useSection2NativeSymbols'))
    ac_layers = {UNIT, PIPE, HOLE, NOTE} | ({SECTION2_AC_LAYER} if use_sec2 else set())
    # Only retire explicitly identified AC-owned geometry on this working copy.
    retire=set(project.get('retireAC',[]))
    by_id={row['handle']:row for row in rows}
    for h in sorted(retire):
        require(h in by_id and by_id[h]['layer'] in ac_layers,'退役清单含未知或非空调对象 '+h)
    keep={slot.get('reuseBlock') for slot in project['slots'].values()}
    require(not retire.intersection(keep),'采用的既有外机不能同时退役')
    for row in rows:
        if row['layer'] in ac_layers:
            require(row['handle'] in keep or row['handle'] in retire,'原图空调对象未落实复用或退役 '+row['handle'])
    spec['retire']=[dict(h=h,type=by_id[h]['type']) for h in sorted(retire)]
    spec['acOnly']=True
    write_new(work/'plan.json',spec)
    extra_assets = [(work/'plan.json','plan.json'),(root/'assets/ACAD.LIN','ACAD.LIN')]
    if use_sec2:
        tpl_dwg = root / 'assets/annotation-template/平面标注.dwg'
        if tpl_dwg.is_file():
            extra_assets.append((tpl_dwg, '平面标注.dwg'))
    with SourcePlanSession(root) as writer:
        writer.execute('write',source,work/'writer',extra=extra_assets)
    lock_env = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    if lock_env:
        expected_dll = read(lock_env)['files']['tools/SourcePlan.dll']
        if (work/'writer/module-readback.sha256').read_text('utf-8-sig').strip().upper() != expected_dll:
            raise ValueError('空调修订实际托管写图模块与发行指纹不符')
    candidate=work/'writer/candidate.dwg'
    layouts=read(work/'source/layouts.json')
    require(layouts,'未找到可实打的建筑平面布局')
    with ReviewSession(root) as reader:
        reader.execute(candidate,work/'final',layouts=layouts)
    final_rows = reopened_model(work/'final/model.jsonl', candidate)
    result=check(final_rows, project)
    adopted_hosts = {slot['host'] for slot in project['slots'].values() if slot.get('host')}
    reused_set = {slot['reuseBlock'] for slot in project['slots'].values() if slot.get('reuseBlock')}
    src_non_ac = {
        r['handle']: (r['type'], r['layer'])
        for r in rows
        if r['layer'] not in ac_layers and r['handle'] not in adopted_hosts and r['handle'] not in reused_set
    }
    dst_non_ac = {
        r['handle']: (r['type'], r['layer'])
        for r in final_rows
        if r['layer'] not in ac_layers and r['handle'] not in adopted_hosts and r['handle'] not in reused_set
    }
    non_ac_preserved = (src_non_ac == dst_non_ac)
    if not non_ac_preserved:
        result['verified'] = False
        result['issues'].append('非空调建筑对象发生非预期变化')
    result.update(sourceSHA256=before, drawingSHA256=digest(candidate), nonAcPreserved=non_ac_preserved)
    if result['verified']:
        try:
            result['print']=check_print(work/'final',candidate,result)
        except ValueError as exc:
            result['verified']=False
            result['issues'].append(str(exc))
    write_new(work/'ac-review.json',result)
    require(result['verified'],' / '.join(result['issues']))
    require(digest(source)==before,'作业期间源文件变化')
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(suffix='.dwg',dir=destination.parent)
    os.close(fd)
    try:
        shutil.copyfile(candidate,name)
        require(digest(name)==result['drawingSHA256'],'交付副本指纹不符')
        os.link(name,destination)
    finally:
        Path(name).unlink(missing_ok=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['prepare','apply','check'])
    parser.add_argument('basis',type=Path)
    parser.add_argument('--model',type=Path)
    parser.add_argument('--drawing',type=Path)
    parser.add_argument('--work',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    basis=json.loads(args.basis.read_text('utf-8-sig'))
    project = project_from_basis(basis)
    if args.command=='apply':
        if not args.drawing or not args.work:parser.error('apply requires --drawing and --work')
        require(basis.get('sourceSHA256','').upper()==digest(args.drawing),'空调专项依据与输入 DWG 指纹不符')
        apply_to_copy(project,args.drawing,args.output,args.work.resolve())
        sys.exit(0)
    if args.command=='check':
        if not args.model or not args.drawing:parser.error('check requires --model and --drawing')
        rows=reopened_model(args.model,args.drawing)
        result=check(rows,project)
        result['drawingSHA256']=digest(args.drawing)
    else:
        if bool(args.model)!=bool(args.drawing):parser.error('supply --model and --drawing together')
        result=generate(project,reopened_model(args.model,args.drawing) if args.model else None)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    sys.exit(0 if result.get('verified',True) else 2)
