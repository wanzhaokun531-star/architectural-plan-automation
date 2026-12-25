"""Select indoor AC sites, prepare editable CAD geometry and assess a saved model."""
import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

from ac_unit_geometry import (
    _base_block_name,
    require,
    rectangle,
    direction,
    offset,
    dot,
    delta,
    center,
    extract_indoor_block_air_vector,
    _airflow_reaches_activity_zone,
    rotated_cabinet_rect,
)
from ac_room_coverage import (
    compute_cell_net_area_m2,
    evaluate_multifunction_ac_sizing,
    expected_kd_for_room,
    is_excluded_living_room,
    is_multifunction_ac_space,
    required_room,
)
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


def project_from_basis(basis):
    """Use the same planned drain positions in the AC and construction drawings."""
    project = basis.get('indoorAC')
    if project is not None:
        project = dict(project)
        depth = basis.get('constructionDepth') or {}
        if depth.get('floorOrigins'):
            project['floorOrigins'] = depth['floorOrigins']
        if 'outdoorAlignment' in basis:
            project['_outdoorAlignment'] = basis['outdoorAlignment']
        project['_roomReplacements'] = [
            c for c in (basis.get('sourceGuard') or {}).get('changes', [])
            if c.get('operation')=='room' and c.get('approved') is True and c.get('handle')
        ]
    planned = (basis.get('constructionDepth') or {}).get('rainwaterPipes') or []
    if project is None or not planned:
        return project
    from plan_construction_depth import DEFAULT_RAINWATER_RADIUS_MM
    pipes = [dict(pipe, radiusMM=pipe.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM) for pipe in planned]
    for extra in project.get('rainwaterPipes') or ():
        if extra not in pipes:
            pipes.append(extra)
    return dict(project, rainwaterPipes=pipes)


def connection(body, slot, hole, normal):
    span = 2 * max(math.dist(hole, pt) for poly in (slot, body) for pt in poly.exterior.coords)
    edges = []
    for poly, sign in ((body, -1), (slot, 1)):
        ray = LineString([hole, offset(hole, normal, sign*span)])
        hit = ray.intersection(poly.boundary)
        require(not hit.is_empty and not poly.covers(Point(hole)), '设备接管边无法就近直穿同孔')
        edges.append(nearest_points(Point(hole), hit)[1].coords[0])
    return LineString(edges)


def _system_target(system):
    return system.get('target') or (system.get('rooms') or [{}])[0].get('point')


def candidate(project, system, choice):
    slot = project['slots'][choice['slot']]
    require(not slot.get('reserved'), '备用槽位已保留')
    body, outdoor = rectangle(choice['body']), rectangle(slot['frame'])
    air, normal = direction(choice['air']), direction(choice['normal'])
    origin = center(body)
    target_pt = _system_target(system)
    require(target_pt is not None, '空调系统缺少服务目标参考点 target')
    target_vec = delta(target_pt, origin)
    target_dist = math.hypot(*target_vec)
    if target_dist > 1e-6:
        u_t = (target_vec[0] / target_dist, target_vec[1] / target_dist)
        require(dot(air, u_t) >= 0.25, '出风方向偏离或背向本房服务区')
    else:
        require(dot(air, target_vec) > 0, '出风背向本房服务区')
    edge = max(zip(choice['body'], choice['body'][1:]+choice['body'][:1]),
               key=lambda pair: dot(air, delta(center(LineString(pair)), origin)))
    require(abs(dot(direction(delta(*edge)), air)) < 1e-5, '出风方向须垂直于出风面')
    require(math.dist(*edge) >= body.area ** .5, '出风口须在机身长边')
    pipe = connection(body, outdoor, choice['hole'], normal)
    from ac_placement import check_bed
    check_bed(system, body, pipe)
    corner_angled = bool(choice.get('cornerAngled') or system.get('cornerAngled'))
    if corner_angled:
        require(system.get('kind') == '柜', '仅柜式空调支持靠角 45° 斜放')
        require(0.45 <= abs(dot(air, normal)) <= 0.90, '柜机斜放角度须相对外墙法向呈约 45° 角位布置')
    jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin, target_pt)))])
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
        require(interior.covers(body) and interior.covers(Point(target_pt)), '机身或服务区越出房间')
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
        trial=slot.get('frontTrialHandle')
        if trial and project.get('rootSourceSHA256') and any(
                r.get('handle')==trial and str(r.get('floor'))==str(slot.get('floor')) and
                any(t.get('handle')==trial and t.get('wall')==choice['wall'] and
                    str(t.get('floor'))==str(r['floor']) and t.get('kind')==system.get('kind') and
                    t.get('approved') is True and t.get('evidence') and
                    t.get('rootSourceSHA256')==project['rootSourceSHA256']
                    for t in project.get('frontTrials',[])) for r in system.get('rooms',[])):
            return 4,pipe,edge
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
    from p0_openings import opening_spans
    obstacles.extend(span for row in rows for span in opening_spans(row))
    return walls, obstacles


def _check_site_review_gates(project):
    if project.get('porchReviewRequired') and not project.get('porchForbiddenZones') and not project.get('porchClearanceConfirmed'):
        raise ValueError('模型检出入口门廊/玄关，须填写 porchForbiddenZones 禁放区坐标或显式确认 porchClearanceConfirmed')
    if project.get('furnitureReviewRequired'):
        for system in project.get('systems') or ():
            if system.get('pendingNonThroughWall'):
                continue
            is_living_dining_cabinet = (
                system.get('kind') == '柜'
                or any(
                    any(k in str(r.get('name') or '') for k in ('客厅', '餐厅', '客餐厅'))
                    for r in (system.get('rooms') or ())
                )
            )
            if is_living_dining_cabinet and not system.get('noBlow') and not system.get('furnitureReview'):
                raise ValueError('模型检出家具块，客餐厅柜机须填写餐桌/沙发 noBlow 避让区或 furnitureReview 复核记录')


def _evaluate_system_candidates(project, system, index, floor, slots, source, model, obstacles, reserved, scale, threshold):
    """Evaluate all straight-through candidates for one system independently."""
    from ac_placement import (
        FACADES,
        EPS_MM,
        Option,
        check_room_fit,
        check_wall,
        collect_room_furniture_and_zones,
        outward_geometry,
        rear_offset,
        rear_wall_reviewed,
        service_cell,
        verify_body_furniture_and_door_clearances,
        verify_functional_service_zone,
        verify_pending_non_through_wall,
    )
    from p2_ac_review import floor_id, obstacle_intersects

    record = dict(rooms=system['rooms'], floor=floor, candidates=[])
    warnings = []
    options = []
    location = f"{floor} 层 {', '.join(r['name'] for r in system['rooms'])}"
    cell, zones_info = None, None
    if source is not None:
        cell, warning = service_cell(system, model)
        if warning:
            warnings.append(location + ' ' + warning)
        zones_info = collect_room_furniture_and_zones(source, floor, cell, system, scale=scale)

    if zones_info:
        record['heightChecks']=[d for _,d in zones_info.get('heightObjects',())]
    if system.get('pendingNonThroughWall'):
        if system.get('candidates'):
            raise ValueError(f"{location}：标记 pendingNonThroughWall 时不应再提供直穿外机 candidates")
        if source is not None:
            p_err = verify_pending_non_through_wall(project, system, cell, zones_info, model, scale=scale)
            if p_err:
                raise ValueError(f"{location}：{p_err}")
        elif not str(system.get('pendingReason') or '').strip():
            raise ValueError(f"{location}：标记 pendingNonThroughWall=true 时必须填写 pendingReason 说明受限原因")
        record['status'] = 'pending_non_through_wall'
        record['pendingReason'] = str(system.get('pendingReason') or '').strip()
        return record, options, warnings, cell, zones_info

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
            body_poly = rectangle(choice['body'])
            if source is not None and isinstance(model, (list, tuple)) and len(model) >= 5 and model[0] is not None:
                check_wall(project, choice, pipe, frame, model, rank)
                check_room_fit(cell, choice, model[1][choice['wall']], scale)
                zone_err = verify_functional_service_zone(system, body_poly, cell, zones_info, scale=scale)
                if zone_err:
                    detail['reasonCode'] = 'service-zone'
                    raise ValueError(zone_err)
                furn_err = verify_body_furniture_and_door_clearances(
                    body_poly, zones_info, scale=scale, hanging=(system.get('kind') != '柜'),
                    candidate_detail=detail,
                )
                if system.get('kind')=='挂' and system.get('noBlow'):
                    detail['occupiedMM2']=round(sum(body_poly.intersection(Polygon(p)).area
                        for p in system['noBlow'])*scale**2,2)
                if furn_err:
                    detail.setdefault('reasonCode', 'furniture-or-door')
                    raise ValueError(furn_err)
            target_pt = _system_target(system)
            depth = rear_offset(frame, target_pt, project['frontNormal'], scale) if target_pt is not None else 0.0
            detail.update(facade=FACADES[rank], rearOffsetMM=depth, pipeLengthMM=pipe.length * scale)
            for obs in obstacles:
                if obs['floor'] not in (None, floor):
                    continue
                if obstacle_intersects(obs, frame):
                    problem = '待核实体外边界' if obs['source'] == 'unresolved-bounds' else '实体'
                    kind = '结构柱或装饰柱' if obs['kind'] == 'column' else obs['kind']
                    raise ValueError(f"室外机与 {kind} {obs['handle']} {problem}相交")
                if obs['kind'] == 'column':
                    radius = project['holes'][choice['kd']]['diameterMM'] / 2
                    require(pipe.distance(obs['geometry']) * scale > radius, '连接管或套管遇柱 ' + obs['handle'])
            for reserved_name, reserved_floor, shape in reserved:
                if reserved_floor == floor:
                    gap = shape.distance(frame) * scale
                    require(gap + EPS_MM >= threshold, f'外机与备用机位 {reserved_name} 的轮廓净距 {gap:g} mm 不足')
            option = Option(index, floor, choice, pipe, edge, frame, rank, depth, pipe.length * scale, detail)
            options.append(option)
            detail['status'] = 'feasible'
        except ValueError as exc:
            detail['reason'] = str(exc)

    if options:
        active = {
            tuple(round(v * scale, 3) for v in rectangle(slots[c['slot']]['frame']).centroid.coords[0])
            for c in system.get('candidates', []) if c['slot'] in slots
        }
        bedroom = any(
            required_room(r['name']) and any(word in r['name'] for word in
                ('卧', '套房', '睡房', '老人', '长辈', '父母', '儿童', '孩', '女儿', '儿子', '婴儿', '客房', '保姆', '佣人'))
            for r in system['rooms']
        )
        if bedroom and len(active) <= 1:
            review = system.get('rearWallReview') or {}
            verified = source is not None and rear_wall_reviewed(system, review, model, project['frontNormal'], scale)
            if verified:
                record['rearWallReview'] = review
            else:
                warnings.append(f'{location} {options[0].slot} 仅有一个机位候选，后侧实墙段尚未核实。')
    return record, options, warnings, cell, zones_info


def select(project, rows=None, *, report=None, defer_cabinet_conflicts=False):
    """Choose feasible outdoor positions jointly; preserve the original four-tuple API."""
    from itertools import combinations
    from ac_placement import Option, allocate, conflict, floor_model, floor_of
    from p2_ac_review import floor_id, minimum_clearance_mm, outdoor_obstacles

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
    # A failed automatic search is an explicit room error. It never counts as a
    # pending exemption. Keep it in the required inventory and independent audit.
    def unplaced(s):
        err = s.get('automaticPlacementError') or {}
        return (defer_cabinet_conflicts and report is not None and rows is not None
                and not s.get('candidates') and not s.get('pendingNonThroughWall')
                and (s.get('kind')=='柜' or (s.get('kind')=='挂' and err.get('code')=='cabinet-and-opening'))
                and err.get('sourceSHA256')
                and err['sourceSHA256'] == project.get('rootSourceSHA256')
                and err.get('room') == s['rooms'][0].get('handle')
                and err.get('reason') and err.get('tried', 0) > 0)

    active_count = sum(1 for s in systems if not s.get('pendingNonThroughWall') and not unplaced(s))
    require(len(slots) >= active_count, '可用外机槽位不足')
    floors = [floor_of(s) for s in systems]
    source = list(rows) if rows is not None else None
    models = {floor: floor_model(source, floor, project) for floor in set(floors)} if source is not None else {}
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
        model = models.get(floor)
        record, options, sys_warnings, _, _ = _evaluate_system_candidates(
            project, system, index, floor, slots, source, model, obstacles, reserved, scale, threshold
        )
        summary['systems'].append(record)
        summary['warnings'].extend(sys_warnings)
        if system.get('pendingNonThroughWall'):
            continue
        location = f"{floor} 层 {', '.join(r['name'] for r in system['rooms'])}"
        if not options:
            rejected = record['candidates']
            reason = location + '：无有效机位。' + ' / '.join(d.get('reason', '') for d in rejected)
            if unplaced(system):
                reason += system['automaticPlacementError']['reason']
            # Whole-plan generation only. Keep the original room/system in the review basis.
            # Never treat malformed, missing or mixed rejections as a design deferral.
            if not unplaced(system) and not (defer_cabinet_conflicts and report is not None and rejected
                    and all(d.get('reasonCode') == 'hanging-unit-tall-cabinet' for d in rejected)):
                raise ValueError(reason)
            record.update(status='room_error', reason=reason)
            summary.setdefault('unplacedSystems', []).append(index)
            summary['warnings'].append(reason + '。本组未布置，须重新选位并复核。')
            continue
        feasible.append(options)

    if not feasible:
        return []
    by_sys = {opts[0].system: opts for opts in feasible}
    chosen = allocate(feasible, scale, threshold)
    if '_outdoorAlignment' not in project:
        from ac_vertical import align
        chosen = align(chosen, feasible, project, scale, threshold, summary)
    else:
        summary['verticalAlignment'] = project['_outdoorAlignment']
    for c in chosen:
        summary['systems'][c.system]['selectedSlot'] = c.slot
        c.detail['status'] = 'selected'
        for alternative in by_sys[c.system]:
            if alternative is c:
                continue
            reasons = [reason for other in chosen if other.system != c.system
                       if (reason := conflict(alternative, other, scale, threshold))]
            alternative.detail['reason'] = ' / '.join(reasons) or '按立面、跨层对齐、侧墙靠后程度及管长综合比选'
    for a, b in combinations(chosen, 2):
        if a.floor == b.floor:
            pts = nearest_points(a.frame, b.frame)
            summary['pairs'].append(dict(
                floor=a.floor, slots=[a.slot, b.slot],
                clearanceMM=a.frame.distance(b.frame) * scale,
                nearestPoints=[list(p.coords[0]) for p in pts],
            ))
    return [(systems[c.system], c.choice, c.pipe, c.edge) for c in chosen]


_DEFAULT_SELECT = select


def outdoor_label_target(slot, mm_per_unit, section2):
    """Resolve presentation in the registered slot's coordinate system without changing its physical footprint."""
    if 'outdoorLabelLayout' not in slot:
        return None
    layout = slot['outdoorLabelLayout']
    require(section2 and not any(slot.get(k) for k in ('host', 'reuseBlock', 'reserved'))
            and slot.get('unitKind', 'lowSingle') == 'lowSingle'
            and str(slot.get('donor') or '1AB1').upper() == '1AB1',
            '框内图符排版仅适用于采用第二部分低位单机模板的新设机位')
    require(isinstance(layout, dict) and set(layout) == {'reverseDiagonal', 'textRotationDegWorld', 'textCenterOffsetMM'},
            '外机框内排版须明确对角线、文字世界角度与文字中心相对机框中心的毫米偏移')
    reverse = layout['reverseDiagonal']
    offset_mm = layout['textCenterOffsetMM']
    angle = layout['textRotationDegWorld']
    require(isinstance(reverse, bool) and isinstance(offset_mm, (list, tuple)) and len(offset_mm) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in (*offset_mm, angle, mm_per_unit))
            and mm_per_unit > 0, '外机图符偏移、角度及绘图单位必须有效')
    frame = slot['frame']
    footprint = rectangle(frame)
    mid = center(footprint)
    text_center = [mid[i] + offset_mm[i] / mm_per_unit for i in (0, 1)]
    require(footprint.contains(Point(text_center)), '空调字位中心越出原机框')
    first = 1 if reverse else 0
    return dict(frame=frame, diagonal=[frame[first], frame[first + 2]],
                textCenter=text_center, textRotationRad=math.radians(math.remainder(angle, 360)))


def check_outdoor_label_target(row, target, tol):
    """Check the three actual reopened template leaves against the requested world geometry."""
    parts = row.get('acParts') or []
    require(len(parts) == 3 and row.get('visibleForPlot') is not False
            and all(p.get('visibleForPlot') is not False for p in parts), '外机图符缺少可打印的机框、对角线或文字')
    frame, = (p for p in parts if p.get('closed'))
    diagonal, = (p for p in parts if p.get('kind') == 'line')
    text, = (p for p in parts if p.get('kind') == 'text' and p.get('value') == 'AC')
    require(max(min(math.dist(a, b) for b in frame['points']) for a in target['frame']) <= tol,
            '外机图符排版改变了原始机框')
    ends = diagonal['points']
    require(len(ends) == 2 and min(max(math.dist(a, b) for a, b in zip(order, target['diagonal']))
                                   for order in (ends, ends[::-1])) <= tol, '外机对角线与目标角点不符')
    corners = text.get('corners') or []
    require(len(corners) == 4 and math.dist(center(Polygon(corners)), target['textCenter']) <= tol,
            '外机 AC 的独立读回字框中心与目标不符')
    dx, dy = delta(corners[1], corners[0])
    require(text.get('mirroredX') is False and text.get('mirroredY') is False
            and abs(math.remainder(math.atan2(dy, dx) - target['textRotationRad'], 2 * math.pi)) <= 1e-5,
            '外机 AC 正向字形或世界角度不符')


def generate(project, model=None, *, native_section2=False, defer_cabinet_conflicts=False):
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
    for system, c, pipe, edge in select(project, model, report=selection,
                                        defer_cabinet_conflicts=defer_cabinet_conflicts):
        used.add(c['slot'])
        air, normal = direction(c['air']), direction(c['normal'])
        scale = project.get('mmPerUnit', 1)
        if use_sec2:
            indoor_donor = c.get('indoorDonor') or SECTION2_INDOOR_DONORS.get(system['kind'], '1AB0')
            if project.get('pipeMode')=='physical_pipe_required':
                stroke(SECTION2_AC_LAYER,pipe.coords)
            indoor_rot = (
                (math.atan2(air[1], air[0]) - math.pi)
                if system['kind'] == '挂'
                else (math.atan2(air[1], air[0]) - math.pi / 2.0)
            )
            unit_scale=1.0
            if c.get('compactWallMount'):
                cfg=system.get('compactWallUnit') or {}
                require(system['kind']=='挂' and (c.get('mountWall') or c.get('directMount')==c.get('wall') and c.get('wall')) and cfg.get('basis')
                        and indoor_donor==SECTION2_INDOOR_DONORS['挂'] and cfg.get('seatHandles')
                        and system.get('noBlow'), '紧凑挂机缺机型、安装或避让依据')
                unit_scale=cfg['widthMM']/900
                require(0<unit_scale<1 and abs(350*unit_scale-cfg['depthMM'])<.01 and
                        abs(math.dist(*edge)-cfg['widthMM'])<.01 and
                        abs(rectangle(c['body']).area/math.dist(*edge)-cfg['depthMM'])<.01,
                        '紧凑挂机外廓与采用尺寸不符')
            body_ctr = center(rectangle(c['body']))
            result['templateClones'].append(dict(
                handle=indoor_donor,
                layer=SECTION2_AC_LAYER,
                anchor=[float(body_ctr[0]), float(body_ctr[1])],
                rotation=float(indoor_rot),
                scale=unit_scale,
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
        layout = outdoor_label_target(slot, project.get('mmPerUnit', 1), use_sec2)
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
            if layout is not None:
                result['templateClones'][-1]['outdoorLabelLayout'] = layout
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


def _wall_strip(row):
    """Build physical wall polygon from TDbWall endpoints and wallLeft/wallRight widths."""
    if not row or row.get('type') != 'TDbWall':
        return None
    start = row.get('wallStart') or ((row.get('grips') or [None])[0])
    end = row.get('wallEnd') or ((row.get('grips') or [None, None])[1])
    left, right = row.get('wallLeft'), row.get('wallRight')
    if not (start and end and len(start) >= 2 and len(end) >= 2):
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 for v in (left, right)):
        return None
    if left + right <= 1e-6:
        return None
    dx, dy = float(end[0]) - float(start[0]), float(end[1]) - float(start[1])
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return None
    nx, ny = -dy / length, dx / length
    sx, sy = float(start[0]), float(start[1])
    ex, ey = float(end[0]), float(end[1])
    poly = Polygon([
        (sx - right * nx, sy - right * ny),
        (ex - right * nx, ey - right * ny),
        (ex + left * nx, ey + left * ny),
        (sx + left * nx, sy + left * ny),
    ])
    if not poly.is_valid or poly.area <= 0:
        return None
    return (poly, (sx, sy), (nx, ny))


def _block_polygon(row):
    fp = row.get('blockFootprint')
    if isinstance(fp, list) and len(fp) >= 3:
        poly = Polygon([pt[:2] for pt in fp])
        if poly.is_valid and poly.area > 0:
            return poly
    b = row.get('bounds') or []
    return box(*b[0][:2], *b[1][:2])


def _wall_penetration_mm(unit_poly, wall_geom, scale):
    """Return physical penetration depth into wall in mm if overlapping beyond flush tolerance."""
    wpoly, origin, normal = wall_geom
    if not unit_poly.intersects(wpoly):
        return 0.0
    inter = unit_poly.intersection(wpoly)
    area_mm2 = inter.area * (scale ** 2)
    if area_mm2 <= 5000.0:
        return 0.0
    ox, oy = origin
    nx, ny = normal
    polys = [inter] if inter.geom_type == 'Polygon' else [g for g in getattr(inter, 'geoms', ()) if g.geom_type == 'Polygon']
    max_depth = 0.0
    for pg in polys:
        projs = [(x - ox) * nx + (y - oy) * ny for x, y in pg.exterior.coords]
        if projs:
            max_depth = max(max_depth, (max(projs) - min(projs)) * scale)
    return max_depth if max_depth > 15.0 else 0.0


def _cn_floor_hint(rows):
    """Build (bounds_box, floor_str) anchors from native drawing titles and room-free labels."""
    cn_map = {'一': '1', '二': '2', '三': '3', '四': '4', '五': '5', '六': '6'}
    hints = []
    for row in rows or ():
        texts = [
            str(p.get('value') or '').strip()
            for p in row.get('parts', ())
            if p.get('kind', 'text') == 'text' and p.get('value')
        ]
        joined = ''.join(texts)
        m = re.search(r'([一二三四五六\d]+)\s*层\s*平面|([1-9])F\b', joined, re.I)
        if not m or len(row.get('bounds') or ()) != 2:
            continue
        raw = m.group(1) or m.group(2)
        fl = cn_map.get(raw, raw)
        b = row['bounds']
        hints.append((box(*b[0][:2], *b[1][:2]), fl))
    return hints


def _format_room_label(handle, roots, project, rows, panels=None, fallback_name=None, fallback_floor=None, _title_hints=None):
    """Format an AC room diagnostic label as '<floor>层 <roomName>(<handle>)'."""
    from p2_ac_review import _panel_floor, floor_id

    row = roots.get(handle)
    name = fallback_name
    if not name and row:
        names = room_names(row)
        if names:
            name = names[0]
    req_entry = None
    for item in (project or {}).get('requiredRooms') or ():
        if isinstance(item, dict) and item.get('handle') == handle:
            req_entry = item
            if not name and item.get('name'):
                name = item['name']
            break
    sys_entry = None
    for sys_item in (project or {}).get('systems') or ():
        for r in sys_item.get('rooms') or ():
            if r.get('handle') == handle:
                sys_entry = r
                if not name and r.get('name'):
                    name = r['name']
                break
        if sys_entry:
            break
    name = name or '未命名房间'

    fl = None
    for src in (row, req_entry, sys_entry, {'floor': fallback_floor} if fallback_floor is not None else None):
        if src:
            fl = floor_id(src)
            if fl:
                break
    if not fl and row and len(row.get('bounds') or ()) == 2:
        rbox = box(*row['bounds'][0][:2], *row['bounds'][1][:2])
        if panels:
            fl = _panel_floor(rbox, panels)
        if not fl and _title_hints:
            cx, cy = rbox.centroid.coords[0]
            # Prefer a title positioned horizontally aligned with the room box.
            aligned = [(abs(h[0].centroid.x - cx) + abs(h[0].centroid.y - cy), h[1])
                       for h in _title_hints if h[0].bounds[0] - 8000 <= cx <= h[0].bounds[2] + 8000]
            pool = aligned or [(h[0].centroid.distance(Point(cx, cy)), h[1]) for h in _title_hints]
            if pool:
                fl = min(pool, key=lambda x: x[0])[1]

    fl_label = f'{fl}层' if fl and not str(fl).endswith('层') else (str(fl) if fl else '未知层')
    return f'{fl_label} {name}({handle})' if handle else f'{fl_label} {name}'


def _room_bounds(row):
    return box(*row['bounds'][0][:2], *row['bounds'][1][:2])


def _source_label_text(row):
    if (row.get('visibleForPlot') is False or str(row.get('space','')).casefold() in ('paper','paperspace')
            or row.get('type') not in ('TDbText','AcDbText','AcDbMText','TDbRoomName')):
        return ''
    parts = [p['value'] for p in row.get('parts', ()) if p.get('kind') == 'text' and p.get('value')]
    if parts:
        return _norm_room(''.join(parts))
    def leaves(node):
        if node.get('value'):
            yield str(node['value'])
        else:
            for child in node.get('children', ()):
                yield from leaves(child)
    return _norm_room(''.join(leaves(row.get('geometry') or {})))


def bind_ac_room_labels(rows, project, source_rows):
    """Match a moved presentation label to original geometry without moving any measured object."""
    from ac_placement import floor_model
    from p2_ac_review import floor_id
    source_by_id = {r['handle']:r for r in source_rows}
    registered = {r['handle']:r for system in project.get('systems', ())
                  for r in system.get('rooms', ()) if r.get('handle') and r.get('point')}
    cells_by_floor = {}
    bindings = {}
    for handle, target in registered.items():
        name, floor = _norm_room(target.get('name')), floor_id(target)
        src = source_by_id.get(handle, {})
        if not name or floor is None or _source_label_text(src) != name or not src.get('bounds'):
            continue
        origin = Point(target['point'][:2])
        if floor_id(src) not in (None, floor) or not _room_bounds(src).buffer(.05).covers(origin):
            continue
        if floor not in cells_by_floor:
            cells_by_floor[floor] = (floor_model(source_rows,floor,project)[-1], floor_model(rows,floor,project)[-1])
        cells = [[c for c in collection if c.contains(origin)] for collection in cells_by_floor[floor]]
        if any(len(matches) != 1 for matches in cells):
            continue
        cell = cells[0][0].intersection(cells[1][0])
        # Resolve both sides independently. Duplicate labels in an open-plan cell,
        # ambiguous floor attribution or a move through a wall supplies no identity.
        peers = [s for s in source_rows if s.get('bounds') and floor_id(s) in (None,floor)
                 and _source_label_text(s)==name and cell.contains(_room_bounds(s).centroid)]
        if not any(s['handle']==handle for s in peers):
            continue
        matches = [s for s in rows if s.get('bounds') and floor_id(s) in (None,floor)
                   and name in {_norm_room(v) for v in room_names(s)} and cell.covers(_room_bounds(s))]
        if len(peers)>1:
            # Same-name zones require a complete one-to-one match. A moved label also
            # needs a frozen replacement centre, with no crossing to another zone.
            if len(matches)!=len(peers) or any(s['handle'] not in registered for s in peers):
                continue
            from ac_room_coverage import match_same_name_labels
            mapped = match_same_name_labels(peers, matches, project, cell, name, floor,
                                            _room_bounds, _norm_room)
            if handle not in mapped:
                continue
            matches=mapped[handle]
        if len(matches) != 1:
            continue
        display = matches[0]
        visual = _room_bounds(display).centroid
        if not cell.covers(LineString([origin,visual])):
            continue
        # An open room cell can contain several distinct activity zones. Do not
        # adopt a label that has crossed into another measured source room's zone.
        siblings = [Point(peer['point'][:2]) for other,peer in registered.items()
                    if other != handle and floor_id(peer) == floor and cell.contains(Point(peer['point'][:2]))
                    and _source_label_text(source_by_id.get(other, {})) == _norm_room(peer.get('name'))
                    and source_by_id[other].get('bounds') and _room_bounds(source_by_id[other]).buffer(.05).covers(Point(peer['point'][:2]))]
        if any(visual.distance(point) <= visual.distance(origin) + .05 for point in siblings):
            continue
        bindings[display['handle']] = dict(sourceHandle=handle, name=name, floor=floor,
                                           point=list(origin.coords[0]), actualCenter=list(visual.coords[0]))
    return bindings


def _room_identity(row, target, tolerance):
    bound = row.get('_acSourceRoom')
    if bound:
        return bound['sourceHandle'] == target.get('handle')
    return (row.get('handle') == target.get('handle')
            or ('point' in target and row.get('bounds') and _room_bounds(row).buffer(tolerance).covers(Point(target['point']))))


from indoor_ac_check import check  # noqa: E402
from indoor_ac_print import (  # noqa: E402
    _NOTES_PIPE_CLAIM_RE,
    _NOTES_PIPE_NEGATION_RE,
    _same_native_state,
    apply_to_copy,
    check_notes_contradiction,
    check_print,
    model_from_survey,
    reopened_model,
    source_room_survey,
)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['prepare','apply','check'])
    parser.add_argument('basis',type=Path)
    parser.add_argument('--model',type=Path)
    parser.add_argument('--drawing',type=Path)
    parser.add_argument('--work',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--workspace', type=Path)
    args=parser.parse_args()
    basis=json.loads(args.basis.read_text('utf-8-sig'))
    project = project_from_basis(basis)
    if args.command=='apply':
        if not args.drawing or not args.work:parser.error('apply requires --drawing and --work')
        require(basis.get('sourceSHA256','').upper()==digest(args.drawing),'空调专项依据与输入 DWG 指纹不符')
        apply_to_copy(project,args.drawing,args.output,args.work.resolve(),workspace=args.workspace,
                      expected_layouts=basis.get('layouts'))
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
