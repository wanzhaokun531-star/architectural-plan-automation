"""Model-space indoor AC inspection and clearance verification extracted from indoor_ac."""
from collections import Counter
import json
import math
import re
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union


def check(rows, project, *, source_rows=None):
    import indoor_ac as _ac
    UNIT = _ac.UNIT
    PIPE = _ac.PIPE
    HOLE = _ac.HOLE
    NOTE = _ac.NOTE
    OUTDOOR_LAYERS = _ac.OUTDOOR_LAYERS
    SECTION2_AC_LAYER = _ac.SECTION2_AC_LAYER
    SECTION2_INDOOR_BLOCKS = _ac.SECTION2_INDOOR_BLOCKS
    SECTION2_HOLE_BLOCK_NAME = _ac.SECTION2_HOLE_BLOCK_NAME
    VALID_OUTDOOR_BLOCK_LAYERS = _ac.VALID_OUTDOOR_BLOCK_LAYERS
    SECTION2_NON_OUTDOOR_BLOCKS = _ac.SECTION2_NON_OUTDOOR_BLOCKS
    _base_block_name = _ac._base_block_name
    require = _ac.require
    rectangle = _ac.rectangle
    direction = _ac.direction
    offset = _ac.offset
    dot = _ac.dot
    delta = _ac.delta
    center = _ac.center
    extract_indoor_block_air_vector = _ac.extract_indoor_block_air_vector
    _airflow_reaches_activity_zone = _ac._airflow_reaches_activity_zone
    _system_target = _ac._system_target
    _check_site_review_gates = _ac._check_site_review_gates
    _evaluate_system_candidates = _ac._evaluate_system_candidates
    select = _ac.select
    _DEFAULT_SELECT = _ac._DEFAULT_SELECT
    outdoor_label_target = _ac.outdoor_label_target
    check_outdoor_label_target = _ac.check_outdoor_label_target
    _norm_room = _ac._norm_room
    room_names = _ac.room_names
    eligible = _ac.eligible
    native_kd_callouts = _ac.native_kd_callouts
    _wall_strip = _ac._wall_strip
    _block_polygon = _ac._block_polygon
    _wall_penetration_mm = _ac._wall_penetration_mm
    _cn_floor_hint = _ac._cn_floor_hint
    _format_room_label = _ac._format_room_label
    bind_ac_room_labels = _ac.bind_ac_room_labels
    _room_identity = _ac._room_identity
    compute_cell_net_area_m2 = _ac.compute_cell_net_area_m2
    evaluate_multifunction_ac_sizing = _ac.evaluate_multifunction_ac_sizing
    expected_kd_for_room = _ac.expected_kd_for_room
    is_excluded_living_room = _ac.is_excluded_living_room
    is_multifunction_ac_space = _ac.is_multifunction_ac_space
    """Read actual CAD geometry in WCS. The design input supplies room and site intent."""
    errors, measured = [], []
    if source_rows:
        from plan_physical_checks import bind_source_geometry
        rows = list(bind_source_geometry(rows, source_rows))
    bindings = bind_ac_room_labels(rows, project, source_rows) if source_rows and project else {}
    rows = [dict(r, _acSourceRoom=bindings.get(r['handle'])) for r in rows]
    required = eligible(rows)
    if project:
        for item in project.get('requiredRooms') or ():
            h = item.get('handle') if isinstance(item, dict) else item
            if h:
                required.add(str(h))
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
    pipes = [r for r in rows if r['layer']==PIPE or
             (project.get('pipeMode')=='physical_pipe_required' and r['layer']==SECTION2_AC_LAYER
              and r['type'] in ('AcDbPolyline','AcDbLine') and not r.get('closed'))]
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
    any_sec2 = bool(sec2_indoors)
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
        (r,p) for r in rows if r.get('type') in ('TDbOpening', 'TDbCornerWin')
        for p in r.get('parts', []) if p.get('kind', 'text') == 'text' and p.get('bounds')
    ]
    from p2_ac_review import _floor_panels, audit_outdoors, floor_id, outdoor_obstacles
    panels = _floor_panels(rows, project)
    title_hints = _cn_floor_hint(rows)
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
    from ac_placement import (
        _verified_recess,
        allocate,
        collect_room_furniture_and_zones,
        floor_model,
        floor_of,
        service_cell,
        verify_body_furniture_and_door_clearances,
        verify_functional_service_zone,
    )
    from p2_ac_review import compare_installed_slots, minimum_clearance_mm as _min_clr

    threshold = _min_clr(project)
    selection = {'clearanceMM': threshold, 'systems': [], 'warnings': [], 'pairs': []}
    outdoor['selection'] = selection
    if not rows and (project.get('systems') or ()):
        return dict(
            verified=False,
            issues=['重开模型为空，缺少墙体与空调实体'],
            rooms=[],
            roomDiagnostics=[],
            pendingItems=[],
            pipeSummary=dict(totalSystems=0, measuredEntityCount=0, configInferredCount=0),
            outdoorPlacement=outdoor,
        )
    seen_rooms, seen_required, seen_pipes, seen_blocks, seen_sleeves, seen_indoor = set(), set(), set(), set(), set(), set()
    seen_sec2_indoor, seen_dev_indoor, seen_sec2_sleeves, seen_leg_sleeves = set(), set(), set(), set()

    systems = project.get('systems') or ()
    slots = project.get('slots') or {}
    columns = [obs for obs in outdoor_obstacles(rows, project) if obs['kind'] == 'column']
    observed_floors = {f['block']: f['floor'] for f in outdoor['frames']}
    floor_geometry = {}
    models_by_floor = {}
    kd_callouts = native_kd_callouts(rows, tol, project.get('holes', {}))
    seen_callouts = set()
    wall_strips = [(r, _wall_strip(r)) for r in rows if r.get('type') == 'TDbWall']
    wall_strips = [(r, ws) for r, ws in wall_strips if ws is not None]
    all_obstacles = outdoor_obstacles(rows, project)
    reserved = []
    floors_list = [floor_of(s) for s in systems] if systems else []
    for name, slot in slots.items():
        if not slot.get('reserved'):
            continue
        if 'outdoorLabelLayout' in slot:
            errors.append(f'{name} 备用机位不接受在用外机框内图符排版')
        lvl = floor_id(slot) or (floors_list[0] if len(set(floors_list)) == 1 else None)
        if lvl is not None:
            reserved.append((name, lvl, rectangle(slot['frame'])))

    def _get_floor_pack(level):
        if level not in models_by_floor:
            fm = floor_model(rows, level, project)
            models_by_floor[level] = fm
            _, walls, openings, *_ = fm
            floor_geometry[level] = (walls, openings + [obs['geometry'] for obs in columns if obs['floor'] in (None, level)])
        return models_by_floor[level], floor_geometry[level]

    try:
        _check_site_review_gates(project)
    except (KeyError, ValueError, TypeError) as exc:
        errors.append(str(exc))

    # Phase A: independent per-system evaluation (never aborts healthy rooms on another room's failure)
    eval_records = []
    feasible_groups = []
    ac_pending_items = []
    room_diagnostics = [None] * len(systems)
    accounted_required = set()

    # Track all room handles belonging to ANY registered system so adjacent rooms sharing an open cell
    # (e.g. 茶室 + 客厅) don't falsely force multifunction cabinet onto the sub-room when the other has its own unit.
    all_registered_room_handles = set()
    all_registered_room_points = []
    for sys_entry in systems:
        for tr in sys_entry.get('rooms', ()):
            if tr.get('handle'):
                all_registered_room_handles.add(str(tr['handle']))
            if tr.get('point'):
                all_registered_room_points.append((_norm_room(tr.get('name')), tuple(tr['point'][:2])))

    chosen_by_idx = {}
    alloc_error = None
    if select is not _DEFAULT_SELECT and systems:
        from ac_placement import Option
        try:
            patched_picks = select(project, rows)
            for idx, system in enumerate(systems):
                level = floor_id(system['rooms'][0])
                fm, _ = _get_floor_pack(level)
                room_desc = '/'.join(
                    _format_room_label(
                        r.get('handle', ''), roots, project, rows, panels,
                        fallback_name=r.get('name'), fallback_floor=r.get('floor'), _title_hints=title_hints,
                    )
                    for r in system['rooms']
                )
                sys_reopened = {str(tr['handle']) for tr in system.get('rooms', ()) if tr.get('handle')}
                accounted_required.update(sys_reopened)
                pick = next((p for p in patched_picks if p[0] is system or p[0].get('rooms') == system.get('rooms')), None)
                opts = []
                if pick is not None:
                    _, choice, pipe, edge = pick
                    slot_frame = rectangle(slots[choice['slot']]['frame'])
                    c_opt = Option(idx, level, choice, pipe, edge, slot_frame, 0, 0.0, pipe.length * scale, {'slot': choice['slot'], 'status': 'selected'})
                    opts = [c_opt]
                    chosen_by_idx[idx] = c_opt
                    feasible_groups.append(opts)
                rec = dict(rooms=system.get('rooms', []), floor=level, candidates=[{'slot': pick[1]['slot'], 'status': 'selected'}] if pick else [])
                selection['systems'].append(rec)
                eval_records.append((idx, system, level, rec, opts, None, None, room_desc, sys_reopened, None))
        except (KeyError, ValueError, TypeError) as exc:
            alloc_error = str(exc)
    else:
        for idx, system in enumerate(systems):
            level = floor_id(system['rooms'][0])
            fm, _ = _get_floor_pack(level)
            room_desc = '/'.join(
                _format_room_label(
                    r.get('handle', ''), roots, project, rows, panels,
                    fallback_name=r.get('name'), fallback_floor=r.get('floor'), _title_hints=title_hints,
                )
                for r in system['rooms']
            )
            match_tol = max(tol, 200.0 / scale)
            sys_reopened_handles = set()
            for tr in system.get('rooms', ()):
                if tr.get('handle'):
                    accounted_required.add(str(tr['handle']))
                    sys_reopened_handles.add(str(tr['handle']))
                t_norm = _norm_room(tr.get('name'))
                for rr in rows:
                    if not on_floor(rr, level) or rr.get('handle') not in required:
                        continue
                    if t_norm in {_norm_room(n) for n in room_names(rr)} and (
                        _room_identity(rr, tr, match_tol)
                    ):
                        accounted_required.add(str(rr['handle']))
                        sys_reopened_handles.add(str(rr['handle']))
            try:
                rec, opts, sys_warnings, cell, zones_info = _evaluate_system_candidates(
                    project, system, idx, level, slots, rows, fm, all_obstacles, reserved, scale, threshold
                )
                selection['systems'].append(rec)
                selection['warnings'].extend(sys_warnings)
                eval_records.append((idx, system, level, rec, opts, cell, zones_info, room_desc, sys_reopened_handles, None))
                if not system.get('pendingNonThroughWall') and opts:
                    feasible_groups.append(opts)
            except (KeyError, ValueError, TypeError) as exc:
                rec = dict(rooms=system.get('rooms', []), floor=level, candidates=[])
                selection['systems'].append(rec)
                eval_records.append((idx, system, level, rec, [], None, None, room_desc, sys_reopened_handles, str(exc)))

    # Phase B: joint allocation across feasible systems only
    if feasible_groups and select is _DEFAULT_SELECT:
        try:
            chosen_opts = allocate(feasible_groups, scale, threshold)
            if '_outdoorAlignment' not in project:
                from ac_vertical import align
                chosen_opts = align(chosen_opts, feasible_groups, project, scale, threshold, selection)
            else:
                selection['verticalAlignment'] = project['_outdoorAlignment']
            by_sys_opts = {opts[0].system: opts for opts in feasible_groups}
            for c_opt in chosen_opts:
                chosen_by_idx[c_opt.system] = c_opt
                selection['systems'][c_opt.system]['selectedSlot'] = c_opt.slot
                c_opt.detail['status'] = 'selected'
                for alt in by_sys_opts[c_opt.system]:
                    if alt is c_opt:
                        continue
                    from ac_placement import conflict
                    reasons = [rsn for other in chosen_opts if other.system != c_opt.system
                               if (rsn := conflict(alt, other, scale, threshold))]
                    alt.detail['reason'] = ' / '.join(reasons) or '按立面、跨层对齐、侧墙靠后程度及管长综合比选'
            from itertools import combinations
            for a, b in combinations(chosen_opts, 2):
                if a.floor == b.floor:
                    pts = nearest_points(a.frame, b.frame)
                    selection['pairs'].append(dict(
                        floor=a.floor, slots=[a.slot, b.slot],
                        clearanceMM=a.frame.distance(b.frame) * scale,
                        nearestPoints=[list(p.coords[0]) for p in pts],
                    ))
        except (KeyError, ValueError, TypeError) as exc:
            alloc_error = str(exc)
            # Match each feasible system independently by reopened entities so unaffected rooms stay verified
            for opts in feasible_groups:
                sys_i = opts[0].system
                matched_opt = None
                for opt in opts:
                    want_ctr = Point(center(rectangle(opt.choice['body'])))
                    blk_tol = max(tol, 150.0 / scale)
                    if any(on_floor(r, opt.floor) and Point(center(bounds(r))).distance(want_ctr) <= blk_tol for r in sec2_indoors) or any(
                        on_floor(r, opt.floor) and r.get('closed') and polygon(r).hausdorff_distance(rectangle(opt.choice['body'])) < tol
                        for r in devices
                    ):
                        matched_opt = opt
                        break
                if matched_opt is not None:
                    chosen_by_idx[sys_i] = matched_opt

    chosen_tuples = [
        (systems[idx], c_opt.choice, c_opt.pipe, c_opt.edge)
        for idx, c_opt in sorted(chosen_by_idx.items())
    ]
    from p2_ac_review import compare_installed_slots
    if chosen_tuples:
        errors.extend(compare_installed_slots(outdoor, project, chosen_tuples, max(tol, 80 / scale) if any_sec2 else tol))

    def _unserved_or_own_labels(system, zones_info):
        if not zones_info:
            return [t.get('name') for t in system.get('rooms', ()) if t.get('name')]
        own_handles = {a.get('handle') for a in zones_info.get('ownAnchors', ())}
        own_names = {_norm_room(t.get('name')) for t in system.get('rooms', ()) if t.get('name')}
        kept = []
        for lbl in zones_info.get('roomLabels', ()):
            lh = lbl.get('handle')
            lname = lbl.get('name') or ''
            lpt = lbl.get('point')
            if lh in own_handles or _norm_room(lname) in own_names:
                kept.append(lname)
                continue
            # Check if this sibling label already has its own registered AC system
            served_elsewhere = lh in all_registered_room_handles or any(
                _norm_room(lname) == rname and lpt and math.dist(lpt, rpt) * scale <= 250.0
                for rname, rpt in all_registered_room_points
            )
            if not served_elsewhere:
                kept.append(lname)
        return kept or [t.get('name') for t in system.get('rooms', ()) if t.get('name')]

    def _effective_cell_for_sizing(cell, system, zones_info, level):
        """When an open cell contains other independently served rooms (e.g. 茶室 + 客厅), scope net area to own sub-zone."""
        if cell is None or not zones_info:
            return cell
        own_pts = [Point(a['point']) for a in zones_info.get('ownAnchors', ()) if a.get('point')]
        served_sibs = []
        for lbl in zones_info.get('siblingAnchors', ()):
            lh, lname, lpt = lbl.get('handle'), _norm_room(lbl.get('name')), lbl.get('point')
            if lpt and (lh in all_registered_room_handles or any(
                lname == rname and math.dist(lpt, rpt) * scale <= 250.0
                for rname, rpt in all_registered_room_points
            )):
                served_sibs.append(Point(lpt))
        if not served_sibs or not own_pts:
            return cell
        # Partition cell via Voronoi half-planes between own anchor and served sibling anchors
        sub = cell
        minx, miny, maxx, maxy = cell.bounds
        span = max(maxx - minx, maxy - miny) * 2.0 + 1000.0
        o_pt = own_pts[0]
        for s_pt in served_sibs:
            mx, my = (o_pt.x + s_pt.x) * 0.5, (o_pt.y + s_pt.y) * 0.5
            dx, dy = s_pt.x - o_pt.x, s_pt.y - o_pt.y
            dlen = math.hypot(dx, dy)
            if dlen <= 1e-6:
                continue
            ux, uy = dx / dlen, dy / dlen
            vx, vy = -uy, ux
            half = Polygon([
                (mx + vx * span, my + vy * span),
                (mx - vx * span, my - vy * span),
                (mx - vx * span - ux * span, my - vy * span - uy * span),
                (mx + vx * span - ux * span, my + vy * span - uy * span),
            ])
            sub = sub.intersection(half)
        return sub if not sub.is_empty else cell

    def _audit_room_entities(system, c, expected, edge, level, cell, zones_info, diag):
        walls, obstacles = floor_geometry[level]
        from ac_room_coverage import ambiguous_living_hall
        if any((ambiguous_living_hall if project.get('requireLivingDecisions') else is_excluded_living_room)(t['name']) for t in system['rooms']) and not system.get('allowLivingRoomOverride'):
            raise ValueError('起居空间须先登记设机决定')

        # Multifunction space net area >= 20m2 check (only counts own + unserved co-located room labels)
        room_lbls_in_cell = _unserved_or_own_labels(system, zones_info)
        eff_cell = _effective_cell_for_sizing(cell, system, zones_info, level)
        furn_clusters_cnt = len((zones_info or {}).get('furnitureClusters', ()))
        cell_net_m2 = compute_cell_net_area_m2(eff_cell, [r for r, _ in wall_strips if on_floor(r, level)], scale=scale) if eff_cell is not None else 0.0
        is_multi_ok = is_multifunction_ac_space(room_lbls_in_cell, furniture_cluster_count=furn_clusters_cnt, net_area_m2=cell_net_m2)
        mf_issues = evaluate_multifunction_ac_sizing(
            room_lbls_in_cell,
            furn_clusters_cnt,
            cell_net_m2,
            system.get('kind'),
            c.get('kd'),
            override_basis=system.get('kindOverrideBasis') or system.get('kdOverrideBasis') or '',
        )
        if mf_issues:
            for mf in mf_issues:
                errors.append(f"{mf['check']}　{mf['detail']}")
                diag['issues'].append(mf['detail'])

        if c['kd'] in ('KD1', 'KD2', 'KD3') and not system.get('kdOverrideBasis'):
            expected_kds = {expected_kd_for_room(t['name']) for t in system['rooms'] if expected_kd_for_room(t['name'])}
            if 'KD2' in expected_kds:
                require(c['kd'] == 'KD2', '客厅/餐厅空调孔须标 KD2，禁止误标 ' + c['kd'])
            elif is_multi_ok and system.get('kind') == '柜':
                require(c['kd'] == 'KD2', '合用大空间设柜机时空调孔须标 KD2，禁止误标 ' + c['kd'])
            elif 'KD1' in expected_kds:
                require(c['kd'] in ('KD1', 'KD3'), '卧室/书房等非客餐厅房间空调孔须标 KD1 或 KD3，禁止误标 ' + c['kd'])

        handles = []
        for target in system['rooms']:
            target_norm = _norm_room(target['name'])
            row = one(
                (r for r in rows if on_floor(r, level) and target_norm in {_norm_room(n) for n in room_names(r)} and
                 _room_identity(r, target, tol)),
                '房名与位置',
            )
            h = row['handle']
            require(h not in seen_rooms, '房间重复配对')
            seen_rooms.add(h)
            seen_required.add(h)
            if target.get('handle'):
                seen_required.add(str(target['handle']))
            handles.append(h)
        require(len(handles) == 1 or system.get('sharedBasis') or (len(room_lbls_in_cell) >= 2 and system.get('kind') == '柜'), '共用设备缺服务范围与容量依据')

        hole = Point(c['hole'])
        blk_tol = max(tol, 150.0 / scale)
        want_ctr = Point(center(rectangle(c['body'])))
        sec2_ind_hits = [
            r for r in sec2_indoors
            if on_floor(r, level) and Point(center(bounds(r))).distance(want_ctr) <= blk_tol
        ]
        dev_ind_hits = [
            r for r in devices
            if on_floor(r, level) and r.get('closed') and polygon(r).hausdorff_distance(rectangle(c['body'])) < tol
        ]
        unit_pipe_mode = str(system.get('pipeMode') or project.get('pipeMode') or '').strip()
        unit_pipe_basis = str(
            system.get('pureSymbolBasis') or system.get('pipeModeBasis')
            or project.get('pureSymbolBasis') or project.get('pipeModeBasis') or ''
        ).strip()
        unit_is_sec2 = bool(sec2_ind_hits and not dev_ind_hits)
        unit_pipe_hits = [
            r for r in pipes
            if on_floor(r, level) and len(r.get('vertices', [])) >= 2
            and LineString(r['vertices']).distance(hole) < tol
        ]

        if unit_is_sec2:
            ind = one(sec2_ind_hits, '第二部分室内机块')
            expected_block = {'挂': '空调挂机', '柜': '空调柜机'}[system['kind']]
            require(_base_block_name(ind.get('blockName')) == expected_block,
                    f"{ind['handle']} 室内机型与房间冻结依据不符，应为 {expected_block}")
            require(ind['handle'] not in seen_indoor, '重复占用室内机')
            seen_indoor.add(ind['handle'])
            seen_sec2_indoor.add(ind['handle'])
            diag['indoorHandle'] = ind['handle']
            body = _block_polygon(ind)
            if c.get('compactWallMount'):
                cfg=system.get('compactWallUnit') or {}
                edges=list(body.exterior.coords)
                lengths=[math.dist(a,b) for a,b in zip(edges,edges[1:])]
                require(cfg.get('basis') and (c.get('mountWall') or c.get('directMount')==c.get('wall') and c.get('wall')) and system.get('noBlow')
                        and max(lengths)-.1<=cfg['widthMM']<=max(lengths)+.1
                        and min(lengths)-.1<=cfg['depthMM']<=min(lengths)+.1
                        and body.hausdorff_distance(Polygon(c['body']))<.1,
                        '紧凑挂机独立重开实测位置或尺寸偏离冻结机位')
                diag['compactEnvelopeMM']=[max(lengths),min(lengths)]
            if c.get('mountWall') or c.get('directMount') or c.get('oppositeMount'):
                from ac_placement import check_mount, floor_model
                records,_,spans,_,_=floor_model(rows, level, project)
                check_mount(c,body,records,spans,scale)
            origin = center(body)
            for wrow, ws in wall_strips:
                if not on_floor(wrow, level):
                    continue
                pen_mm = _wall_penetration_mm(body, ws, scale)
                if pen_mm > 15.0:
                    raise ValueError(f"室内机({ind['handle']}) 机身侵墙约 {pen_mm:.0f} mm（墙 {wrow['handle']}），非贴墙安装")
            zone_err = verify_functional_service_zone(system, body, cell, zones_info, scale=scale)
            if zone_err:
                raise ValueError(zone_err)
            furn_err = verify_body_furniture_and_door_clearances(
                body, zones_info, scale=scale, hanging=(system.get('kind') != '柜')
            )
            if furn_err:
                raise ValueError(furn_err)

            measured_air = extract_indoor_block_air_vector(ind, expected_kind=system['kind'])
            cfg_air = direction(c['air'])
            if measured_air is not None:
                require(dot(measured_air, cfg_air) >= 0.90, f"室内机({ind['handle']}) 实测出风方向与配置反向或偏转过大")
                air = measured_air
            else:
                air = cfg_air
            reach_ok, reach_msg = _airflow_reaches_activity_zone(origin, air, system, zones_info, scale=scale)
            require(reach_ok, f"室内机({ind['handle']}) {reach_msg}")

            corner_angled = bool(c.get('cornerAngled') or system.get('cornerAngled'))
            _target_pt = _system_target(system) or origin
            jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin, _target_pt)))])
            for no_blow in system.get('noBlow', []):
                obs_poly = Polygon(no_blow)
                if corner_angled:
                    require(not body.intersects(obs_poly), '斜放柜机机身与固定家具区域冲突')
                else:
                    require(not jet.intersects(obs_poly), '实际出风方向直吹固定座位/餐桌/床位')

            sec2_slv_hits = [
                r for r in sec2_sleeves
                if on_floor(r, level) and Point(center(bounds(r))).distance(hole) <= blk_tol
            ]
            sleeve = one(sec2_slv_hits, '第二部分穿墙留洞块')
            require(sleeve['handle'] not in seen_sleeves, '重复占用墙孔留洞块')
            seen_sleeves.add(sleeve['handle'])
            seen_sec2_sleeves.add(sleeve['handle'])
            sleeve_handle = sleeve['handle']
            if unit_pipe_hits:
                pipe = one(unit_pipe_hits, '穿孔管线')
                line = LineString(pipe['vertices'])
                require(len(pipe['vertices']) == 2 and not pipe.get('closed') and line.hausdorff_distance(expected) < tol, '连接管折转或两端脱离设备')
                require(pipe['handle'] not in seen_pipes, '重复占用管线')
                seen_pipes.add(pipe['handle'])
                pipe_handle = pipe['handle']
                pipe_verification = 'measured_entity'
                resolved_pipe_mode = unit_pipe_mode or 'physical_pipe_required'
                measured_parts = ['indoor', 'outdoor', 'sleeve', 'kd_callout', 'pipe']
                unverified_parts = []
            else:
                if unit_pipe_mode == 'physical_pipe_required':
                    raise ValueError('模型缺穿孔冷媒管实体 (missing_entity)')
                if unit_pipe_mode == 'pure_symbol_allowed' and not unit_pipe_basis:
                    raise ValueError('pure_symbol_allowed 纯符号模式缺少书面授权依据 pureSymbolBasis')
                line = expected
                pipe_handle = None
                pipe_verification = 'config_inferred_only'
                resolved_pipe_mode = unit_pipe_mode or 'pure_symbol_inferred'
                measured_parts = ['indoor', 'outdoor', 'sleeve', 'kd_callout']
                unverified_parts = ['pipe']
            walls_hit = [h for h, w in walls.items() if line.intersects(w)]
            require(walls_hit == [c['wall']] and walls[c['wall']].distance(hole) < tol, '未从孔中心单穿指定墙')
            require(not any(bounds(sleeve).intersects(g) or line.intersects(g) for g in obstacles), '穿门窗洞、柱或装饰线脚')
        else:
            ind = one(dev_ind_hits, '室内机轮廓')
            require(ind['handle'] not in seen_indoor, '重复占用室内机')
            seen_indoor.add(ind['handle'])
            seen_dev_indoor.add(ind['handle'])
            diag['indoorHandle'] = ind['handle']
            body = polygon(ind)
            origin = center(body)
            zone_err = verify_functional_service_zone(system, body, cell, zones_info, scale=scale)
            if zone_err:
                raise ValueError(zone_err)
            furn_err = verify_body_furniture_and_door_clearances(
                body, zones_info, scale=scale, hanging=(system.get('kind') != '柜')
            )
            if furn_err:
                raise ValueError(furn_err)
            face = one((LineString(r['vertices']) for r in devices if on_floor(r, level) and len(r.get('vertices', [])) == 2 and body.contains(LineString(r['vertices']))), '机身出风口')
            arrow = one((r['vertices'] for r in devices if on_floor(r, level) and len(r.get('vertices', [])) == 3 and
                         LineString(edge).distance(Point(r['vertices'][1])) <= 150 / scale), '出风箭头')
            a, tip, b = arrow
            air = direction(delta(tip, center(LineString([a, b]))))
            _target_pt = _system_target(system) or origin
            require(dot(air, direction(c['air'])) > .99 and dot(air, delta(center(face), origin)) > 0 and
                    dot(air, delta(_target_pt, origin)) > 0, '出风面或箭头反向')
            corner_angled = bool(c.get('cornerAngled') or system.get('cornerAngled'))
            jet = LineString([origin, offset(origin, air, system.get('jetLength', math.dist(origin, _target_pt)))])
            for no_blow in system.get('noBlow', []):
                obs_poly = Polygon(no_blow)
                if corner_angled:
                    require(not body.intersects(obs_poly), '斜放柜机机身与固定家具区域冲突')
                else:
                    require(not jet.intersects(obs_poly), '实际出风方向直吹固定座位/餐桌/床位')
            pipe = one(unit_pipe_hits, '穿孔管线 (missing_entity)')
            line = LineString(pipe['vertices'])
            require(len(pipe['vertices']) == 2 and not pipe.get('closed') and line.hausdorff_distance(expected) < tol, '连接管折转或两端脱离设备')
            require(pipe['handle'] not in seen_pipes, '重复占用管线')
            seen_pipes.add(pipe['handle'])
            pipe_handle = pipe['handle']
            pipe_verification = 'measured_entity'
            resolved_pipe_mode = unit_pipe_mode or 'physical_pipe_required'
            measured_parts = ['indoor', 'outdoor', 'sleeve', 'kd_callout', 'pipe']
            unverified_parts = []
            sleeve = one((r for r in sleeves if on_floor(r, level) and polygon(r).centroid.distance(hole) < tol), '墙孔套管')
            seen_sleeves.add(sleeve['handle'])
            seen_leg_sleeves.add(sleeve['handle'])
            sleeve_handle = sleeve['handle']
            sleeve_frame = rectangle(sleeve['vertices'])
            normal = direction(c['normal'])
            projections = [dot(delta(pt, c['hole']), normal) for pt in sleeve_frame.exterior.coords]
            thickness = max(projections) - min(projections)
            require(abs(thickness - c['sleeveLength']) < tol and
                    abs(sleeve_frame.area / thickness * scale - project['holes'][c['kd']]['diameterMM']) < .05, '套管长度或孔径与项目图例不符')
            walls_hit = [h for h, w in walls.items() if line.intersects(w)]
            require(walls_hit == [c['wall']] and walls[c['wall']].distance(hole) < tol, '未从孔中心单穿指定墙')
            require(not any(polygon(sleeve).intersects(g) or line.intersects(g) for g in obstacles), '穿门窗洞或柱')

        slot = project['slots'][c['slot']]
        frame = rectangle(slot['frame'])
        out_tol = max(tol, 80.0 / scale) if unit_is_sec2 else tol
        bh = one((h for h, g in frames.items() if observed_floors.get(h) in (None, level) and g.hausdorff_distance(frame) < out_tol), '配对的室外机块')
        layout = outdoor_label_target(slot, scale, unit_is_sec2)
        if layout is not None:
            require(roots[bh].get('layer') == SECTION2_AC_LAYER, '外机图符不在第二部分空调图层')
            check_outdoor_label_target(roots[bh], layout, tol)
        require(bh not in seen_blocks, '重复占用外机')
        seen_blocks.add(bh)
        diag['outdoorHandle'] = bh
        from ac_placement import check_bed, bed_zones
        from p0_equipment import reviewed_role
        for key, proof in system.get('reviewedRoles', {}).items():
            if proof.get('role') == '床':
                require(any(reviewed_role(r,system,level)==proof for r in rows),
                        '床位凭据与重开实物不符 '+key)
        check_bed(system, body, line if pipe_handle else None)
        if zones := bed_zones(system):
            diag['bedClearanceMM'] = round(min(body.distance(g) for g in zones)*scale, 2)
        for forbidden in project.get('porchForbiddenZones', []):
            require(not frames[bh].intersects(Polygon(forbidden)), '外机落入入户门廊或门扇开启禁放区')
        out_poly = _block_polygon(roots[bh]) if roots.get(bh, {}).get('blockFootprint') else frames[bh]
        for wrow, ws in wall_strips:
            if not on_floor(wrow, level):
                continue
            pen_mm = _wall_penetration_mm(out_poly, ws, scale)
            if pen_mm > 15.0:
                raise ValueError(f"室外机({bh}) 机身侵墙约 {pen_mm:.0f} mm（墙 {wrow['handle']}）")
        if slot.get('reuseBlock'):
            require(bh == slot['reuseBlock'], '既有外机引用被错配')
        wallvector = direction(delta(*walls[c['wall']].coords))
        require(abs(dot(wallvector, direction(c['normal']))) < .001, '管线斜穿墙面')
        if slot.get('balconySide'):
            reach = max(math.dist(a, b) for a, b in zip(slot['frame'], slot['frame'][1:] + slot['frame'][:1]))
            floor_roots = {h:r for h,r in roots.items() if on_floor(r, level)}
            require(_verified_recess(floor_roots, slot['balconySide'], frame, tol, max_side_distance=reach),
                    '阳台侧端与已取栏板不符')
        if slot.get('host'):
            require(bounds(roots[slot['host']]).buffer(tol).covers(frame), '设备越出采用的原机位')
        actual_hole = Point(center(bounds(sleeve))) if unit_is_sec2 else polygon(sleeve).centroid
        native_hits = [(row, texts) for row, texts, anchor in kd_callouts if on_floor(row, level)
                       and anchor is not None and anchor.distance(actual_hole) <= tol]
        if native_hits or unit_is_sec2:
            lead_row, texts = one(native_hits, 'KD 原生标孔引注')
            kd_part = one(texts, 'KD 原生引注孔号')
            require(str(kd_part.get('value', '')).strip() == c['kd'] and kd_part.get('bounds'), 'KD 原生引注孔号不符或字框缺失')
            kd_root = lead_row
            lead_handle = lead_row['handle']
            require(lead_handle not in seen_callouts, '重复占用 KD 原生标孔引注')
            seen_callouts.add(lead_handle)
        else:
            lead = one((r for r in rows if on_floor(r, level) and r['layer'] == NOTE and r.get('vertices') and
                        Point(r['vertices'][0]).distance(hole) < tol), 'KD 标孔引线')
            kd_root, kd_part = one(((r, p) for r in rows if on_floor(r, level) and r['layer'] == NOTE for p in r.get('parts', []) if p.get('value') == c['kd'] and
                                    bounds(p).distance(Point(lead['vertices'][-1])) < project['kdTextHeight']), 'KD 孔号')
            lead_handle = lead['handle']
        port = min((Point(p) for p in line.coords), key=lambda p: p.distance(body))
        measured.append(dict(
            rooms=handles, block=bh, pipe=pipe_handle, sleeve=sleeve_handle, indoor=ind['handle'],
            leader=lead_handle, kdBounds=kd_part['bounds'], kdCorners=kd_part.get('corners'),
            kdLayers=[kd_root['layer'], *kd_part.get('layerPath', [kd_part.get('layer') or kd_root['layer']])],
            kdVisible=kd_root.get('visibleForPlot') is not False and kd_part.get('visibleForPlot') is not False,
            section2Native=unit_is_sec2,
            pipeMode=resolved_pipe_mode,
            pipeVerification=pipe_verification,
            pipeModeBasis=unit_pipe_basis or None,
            measuredParts=measured_parts,
            unverifiedParts=unverified_parts,
            wall=c['wall'], slot=c['slot'], air=air,
            hole=c['kd'], crossings=1, bends=0, gapMM=port.distance(hole) * scale,
            wallGapMM=port.distance(bounds(roots[c['wall']])) * scale,
            location=slot.get('host') or '拟设', roomList=system['rooms'],
            furnitureReview=system.get('furnitureReview'), installationNotes=system.get('installationNotes', []),
            cellNetAreaM2=cell_net_m2,
        ))
        if layout is not None:
            measured[-1]['outdoorLabelLayout'] = layout
        return True

    # Wait: if another room shares the same physical wall-cell (e.g. 烤火房 in 烤火房+棋牌室), account for sibling labels whose system used its cell
    for idx, system, level, rec, opts, cell, zones_info, room_desc, sys_reopened_handles, phase_a_err in eval_records:
        if cell is not None and zones_info:
            for lbl in zones_info.get('roomLabels', ()):
                lh = lbl.get('handle')
                if lh and lh in required and not zones_info.get('isOpenMultiZone'):
                    accounted_required.add(lh)
        diag = {
            'rooms': system.get('rooms', []),
            'floor': level,
            'status': 'verified',
            'indoorHandle': None,
            'outdoorHandle': None,
            'reopenedHandles': sorted(sys_reopened_handles),
            'issues': [],
        }
        room_diagnostics[idx] = diag
        if system.get('pendingNonThroughWall'):
            if phase_a_err:
                diag['status'] = 'room_error'
                diag['issues'].append(phase_a_err)
                errors.append(phase_a_err)
                continue
            # Also verify no straight-through indoor AC block sits inside this room's functional zone or anchor
            act_zone = (zones_info or {}).get('activityZone')
            err_ind = []
            for r in sec2_indoors + [d for d in devices if d.get('closed')]:
                if not on_floor(r, level) or not r.get('bounds'):
                    continue
                rc = Point(center(bounds(r)))
                if act_zone is not None and not act_zone.is_empty and act_zone.covers(rc):
                    err_ind.append(r['handle'])
                elif any(r2.get('point') and rc.distance(Point(r2['point'])) * scale <= 2500.0 for r2 in system.get('rooms', ())):
                    err_ind.append(r['handle'])
            if err_ind:
                msg = f"{room_desc} 声明 pendingNonThroughWall，但重开图中仍存在室内机实体 {','.join(err_ind)}"
                diag['status'] = 'room_error'
                diag['issues'].append(msg)
                errors.append(msg)
                continue
            for tr in system.get('rooms', ()):
                if tr.get('handle'):
                    seen_required.add(str(tr['handle']))
            diag['status'] = 'pending_non_through_wall'
            diag['pendingReason'] = str(system.get('pendingReason') or '').strip()
            ac_pending_items.append({
                'floor': level,
                'room': '/'.join(r.get('name', '') for r in system.get('rooms', ())),
                'code': '空调外机/穿管待定',
                'reason': diag['pendingReason'],
            })
            continue

        if phase_a_err:
            has_floor_indoor = any(on_floor(r, level) for r in (sec2_indoors + [d for d in devices if d.get('closed')]))
            if not has_floor_indoor:
                diag['status'] = 'missing'
                msg = f"房间漏设 {room_desc}"
            else:
                diag['status'] = 'room_error'
                msg = phase_a_err if room_desc in phase_a_err else f"{room_desc}：{phase_a_err}"
            diag['issues'].append(msg)
            errors.append(msg)
            continue

        c_opt = chosen_by_idx.get(idx)
        if not opts:
            # Room itself had 0 feasible candidates: extract exact per-room cause AND check reopened indoor block!
            rej_reasons = list(dict.fromkeys(d.get('reason', '') for d in rec.get('candidates', ()) if d.get('reason')))
            msg = f"{room_desc}：无有效机位。" + ' / '.join(rej_reasons[:4])
            diag['status'] = 'room_error'
            diag['issues'].append(msg)
            errors.append(msg)
            # Probe reopened indoor block closest to any candidate of this system so entity errors (e.g. rotated 180 deg, cabinet overlap) still appear
            cands = system.get('candidates') or ()
            if cands:
                probe_c = cands[0]
                blk_tol = max(tol, 150.0 / scale)
                for cand in cands:
                    want_ctr = Point(center(rectangle(cand['body'])))
                    hits = [r for r in sec2_indoors if on_floor(r, level) and Point(center(bounds(r))).distance(want_ctr) <= blk_tol]
                    if hits:
                        probe_c = cand
                        ind = hits[0]
                        seen_sec2_indoor.add(ind['handle'])
                        seen_indoor.add(ind['handle'])
                        diag['indoorHandle'] = ind['handle']
                        ind_poly = _block_polygon(ind)
                        furn_err = verify_body_furniture_and_door_clearances(
                            ind_poly, zones_info, scale=scale, hanging=(system.get('kind') != '柜')
                        )
                        if furn_err:
                            f_msg = f"{room_desc} {furn_err}"
                            diag['issues'].append(f_msg)
                            errors.append(f_msg)
                        measured_air = extract_indoor_block_air_vector(ind, expected_kind=system['kind'])
                        if measured_air is not None:
                            if dot(measured_air, direction(cand['air'])) < 0.90:
                                e_msg = f"{room_desc} 室内机({ind['handle']}) 实测出风方向与配置反向或偏转过大"
                                diag['issues'].append(e_msg)
                                errors.append(e_msg)
                            else:
                                reach_ok, reach_msg = _airflow_reaches_activity_zone(
                                    center(ind_poly), measured_air, system, zones_info, scale=scale
                                )
                                if not reach_ok and reach_msg:
                                    e_msg = f"{room_desc} 室内机({ind['handle']}) {reach_msg}"
                                    if e_msg not in diag['issues']:
                                        diag['issues'].append(e_msg)
                                        errors.append(e_msg)
                        slot_f = slots.get(cand['slot'])
                        if slot_f and slot_f.get('frame'):
                            rf = rectangle(slot_f['frame'])
                            out_tol = max(tol, 80.0 / scale)
                            for bh, fg in frames.items():
                                if observed_floors.get(bh) in (None, level) and fg.hausdorff_distance(rf) < out_tol:
                                    seen_blocks.add(bh)
                                    diag['outdoorHandle'] = bh
                        try:
                            ah = Point(cand['hole'])
                            for r in sec2_sleeves:
                                if on_floor(r, level) and Point(center(bounds(r))).distance(ah) <= blk_tol:
                                    seen_sec2_sleeves.add(r['handle'])
                            for row_k, _, anchor in kd_callouts:
                                if on_floor(row_k, level) and anchor is not None and anchor.distance(ah) <= tol:
                                    seen_callouts.add(row_k['handle'])
                        except Exception:
                            pass
                        break
                for tr in system.get('rooms', ()):
                    if tr.get('handle'):
                        seen_required.add(str(tr['handle']))
                # Check multifunction sizing on failed room too
                if cell is not None:
                    r_lbls = _unserved_or_own_labels(system, zones_info)
                    eff_cell = _effective_cell_for_sizing(cell, system, zones_info, level)
                    f_cnt = len((zones_info or {}).get('furnitureClusters', ()))
                    nm2 = compute_cell_net_area_m2(eff_cell, [r for r, _ in wall_strips if on_floor(r, level)], scale=scale)
                    for mf in evaluate_multifunction_ac_sizing(
                        r_lbls, f_cnt, nm2, system.get('kind'), probe_c.get('kd'),
                        override_basis=system.get('kindOverrideBasis') or system.get('kdOverrideBasis') or '',
                    ):
                        diag['issues'].append(mf['detail'])
                        errors.append(f"{mf['check']}　{mf['detail']}")
            continue

        if c_opt is None:
            # Feasible individually, but blocked during joint outdoor allocation!
            diag['status'] = 'blocked_by_other_room'
            msg = f"{room_desc} 受其他房间冲突或外机槽位争用影响未能完成联合分配" + (f"（{alloc_error}）" if alloc_error else '')
            diag['issues'].append(msg)
            errors.append(msg)
            for tr in system.get('rooms', ()):
                if tr.get('handle'):
                    seen_required.add(str(tr['handle']))
            continue

        try:
            if zones_info:
                zones_info['unknownFurniture']=set()
            _audit_room_entities(system, c_opt.choice, c_opt.pipe, c_opt.edge, level, cell, zones_info, diag)
            if zones_info and system.get('reviewedRoles'):
                diag['furnitureUses']=[d for _,d in zones_info['heightObjects']
                                       if isinstance(d.get('evidence'),dict) and d['evidence'].get('role')]
            for h in sorted((zones_info or {}).get('unknownFurniture',())):
                if not any(p.get('object')==h for p in ac_pending_items):
                    ac_pending_items.append(dict(floor=level,room=room_desc,object=h,code='家具高度',reason='挂机相交家具高度待核 '+h))
            if diag['issues']:
                diag['status'] = 'room_error'
            elif alloc_error:
                # Reopened entities verified cleanly despite another room blocking global select()
                diag['status'] = 'verified'
        except (ValueError, KeyError, IndexError) as exc:
            msg = f"{room_desc} {exc}"
            diag['status'] = 'room_error'
            diag['issues'].append(msg)
            errors.append(msg)

    if alloc_error and not any(d and d['status'] in ('room_error', 'blocked_by_other_room') for d in room_diagnostics):
        errors.append(alloc_error)

    for slot in project['slots'].values():
        if slot.get('reserved'):
            r_tol = max(tol, 80.0 / scale) if any_sec2 else tol
            seen_blocks.update(h for h, g in frames.items() if g.hausdorff_distance(rectangle(slot['frame'])) < r_tol)
            if not any(g.hausdorff_distance(rectangle(slot['frame'])) < r_tol for g in frames.values()):
                errors.append('备用机位缺少合规块')
    orphan_callouts = {row['handle'] for row, _, _ in kd_callouts} - seen_callouts
    if orphan_callouts:
        errors.append('存在未配对 KD 原生标孔引注 ' + ', '.join(sorted(orphan_callouts)))
    missing_final = required - (seen_required | accounted_required)
    if missing_final:
        errors.append('房间漏设 ' + ', '.join(
            _format_room_label(h, roots, project, rows, panels, _title_hints=title_hints)
            for h in sorted(missing_final)
        ))
    # For registered rooms that were accounted for ONLY in eval_records with missing entity handles (not pending/verified):
    truly_missing_registered = (required & accounted_required) - seen_required
    for h in sorted(truly_missing_registered):
        # Only complain if its diagnostic wasn't already flagged as room_error or blocked_by_other_room
        flagged = any(
            d and d['status'] in ('room_error', 'blocked_by_other_room', 'pending_non_through_wall')
            and (h in d.get('reopenedHandles', ()) or any(r.get('handle') == h for r in d.get('rooms', ())))
            for d in room_diagnostics
        )
        if not flagged:
            errors.append('房间漏设 ' + _format_room_label(h, roots, project, rows, panels, _title_hints=title_hints))
    if seen_sec2_indoor != {r['handle'] for r in sec2_indoors}:
        unmatched = sorted({r['handle'] for r in sec2_indoors} - seen_sec2_indoor)
        if unmatched:
            errors.append('存在未配对第二部分室内机块 ' + ', '.join(unmatched))
    if seen_sec2_sleeves != {r['handle'] for r in sec2_sleeves}:
        unmatched_s = sorted({r['handle'] for r in sec2_sleeves} - seen_sec2_sleeves)
        if unmatched_s:
            errors.append('存在未配对第二部分空调留洞块 ' + ', '.join(unmatched_s))
    if seen_dev_indoor != {r['handle'] for r in devices if r.get('closed')}:
        errors.append('存在未配对室内机或散置的外机框')
    if seen_pipes != {r['handle'] for r in pipes} or seen_leg_sleeves != {r['handle'] for r in sleeves}:
        errors.append('存在未配对管线或套管')
    if seen_blocks != {r['handle'] for r in blocks}:
        unmatched_b = sorted({r['handle'] for r in blocks} - seen_blocks)
        if unmatched_b:
            errors.append('存在未登记外机 ' + ', '.join(unmatched_b))
    if 'verticalAlignment' in selection:
        from ac_vertical import readback
        outdoor['verticalAlignment'] = readback(selection['verticalAlignment'], measured, frames,
                                                project, scale, errors)
    pipe_summary = {
        'totalSystems': len(measured),
        'measuredEntityCount': sum(1 for m in measured if m.get('pipeVerification') == 'measured_entity'),
        'configInferredCount': sum(1 for m in measured if m.get('pipeVerification') == 'config_inferred_only'),
    }
    return dict(
        verified=not errors,
        issues=errors,
        rooms=measured,
        roomDiagnostics=room_diagnostics,
        roomSourceBindings=bindings,
        pendingItems=ac_pending_items,
        pipeSummary=pipe_summary,
        outdoorPlacement=outdoor,
    )
