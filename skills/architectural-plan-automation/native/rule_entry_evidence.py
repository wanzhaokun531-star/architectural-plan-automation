"""Review only source-bound single entrances and wet areas with missing drainage inputs."""
from collections import Counter
from math import dist, isfinite

from shapely.geometry import LineString, Point, Polygon

from p0_datums import _value
from p0_drainage import _is_slope_text
from plan_depth_titles import _center
from plan_drawing_scope import caption_span
from plan_local_stations import _measured_steps
from rule_axis_scope import in_view, report
from rule_observations import parts, values
from rule_plan_labels import layouts_for
from rule_sheet_evidence import measurement


def inputs(audit):
    return (getattr(audit, 'label_inputs', None) or {}).get('detailInputs') or {}


def level_inventory(model, floors, view):
    """A marker in the same view cannot by itself establish either finish level."""
    levels = {}
    for h, obj in model.items():
        if obj.get('type') != 'TDbSymbElevation' or not obj.get('visibleForPlot', True):
            continue
        grips = obj.get('grips') or []
        if not grips or str(in_view(grips[0], floors)) != str(view):
            continue
        readings = [_value(t) for t in values(obj)]
        levels[h] = dict(point=grips[0][:2], metres=[str(x) for x in readings if x is not None])
    return levels


def crossing_edges(model, step, excluded):
    """Only flag visible transverse geometry on the actual path. Do not classify or erase it."""
    start, end = step['point'][:2], step['endPoint'][:2]
    path = LineString([start, end])
    along = int(abs(start[1]-end[1]) > abs(start[0]-end[0]))
    result = {}
    for h, obj in model.items():
        if (h in excluded or not obj.get('visibleForPlot', True)
                or obj.get('type') not in ('AcDbLine','AcDbPolyline','AcDb2dPolyline')):
            continue
        pts = obj.get('vertices') or []
        if len(pts) < 2:
            continue
        if obj.get('closed'):
            pts = pts + pts[:1]
        for a, b in zip(pts, pts[1:]):
            if abs(a[along]-b[along]) > .05 or dist(a[:2], b[:2]) < .05:
                continue
            if path.intersects(LineString([a[:2], b[:2]])):
                result[h] = dict(layer=obj.get('layer'), segment=[a[:2], b[:2]])
                break
    return result


def entrance_levels(step):
    """Explicitly adopted finish levels only. A nearby elevation has no binding."""
    fields=('landingLevelMM','footLevelMM','totalRiseMM','riserHeightMM')
    result=dict(floor=step['floor'],location=step.get('location'),sourceBasis=step['basis'],
                risers=step['risers'],treadLines=step['treadLines'],totalRiseMM=None,riserHeightMM=None,
                declared={k:step[k] for k in fields if k in step},status='missing-finish-levels')
    values=result['declared']
    if not all(type(v) in (float,int) and isfinite(v) for v in values.values()):
        return dict(result,status='invalid-input')
    if 'landingLevelMM' in values and 'footLevelMM' in values:
        rise=values['landingLevelMM']-values['footLevelMM']
        if rise<=0 or any(abs(values[k]-v)>.01 for k,v in
              [('totalRiseMM',rise),('riserHeightMM',rise/step['risers'])] if k in values):
            return dict(result,status='conflicting-levels')
        result.update(totalRiseMM=rise,riserHeightMM=rise/step['risers'],status='bound-levels')
    return result


def single_entries(rows, audit, source, linked, widths, emit):
    doc = inputs(audit)
    approved = (doc.get('constructionDepth') or {}).get('outdoorSteps') or doc.get('outdoorSteps')
    steps = (audit.b.get('constructionDepth') or {}).get('outdoorSteps') or []
    if not isinstance(approved, list) or not approved or not steps:
        return
    arrows = measurement(rows, 'C03', 'entrance-step')
    chains = measurement(rows, 'D01', 'chain-stations')
    heights, checks, errors, unclear = {}, {}, [], []
    floors = audit.guard.get('floors') or []
    refs = set(audit.guard.get('referenceHandles') or [])
    measured = list(_measured_steps(audit.model.values()))
    counts = Counter(linked.values())
    entries = measurement(rows, 'C01', 'entrance-opening-link')
    views = audit.label_inputs.get('views')
    for idx, h in linked.items():
        step = steps[int(idx)]
        if (step.get('isRamp') or step.get('risers') != 1 or step.get('treadLines') != 0
                or step.get('allowNoLocalDims') is not True or not step.get('basis')
                or counts[h] != 1 or approved.count(step) != 1):
            continue
        view = step['floor']
        if not all(str(in_view(step[k], floors)) == str(view) for k in ('point','endPoint')):
            continue
        # Carry the declared source and each independent reading. Never subtract nearby
        # markers or use a threshold, landing depth or indoor stair rise as a total rise.
        heights[h] = entrance_levels(step)
        heights[h].update(sourceMarkers=level_inventory(source, floors, view),
                          reopenedMarkers=level_inventory(audit.model, floors, view))
        hits = arrows.get(idx, {}).get('arrows', [])
        up = [t for t in hits if '上' in values(audit.model.get(t, {}))]
        src = source[h].get('grips') or []
        obj = audit.model.get(h, {})
        dst = obj.get('grips') or []
        kept = (source[h].get('type') == obj.get('type') == 'TDbOpening'
                and len(src) >= 3 and len(dst) >= 3
                and all(dist(a[:2], b[:2]) < .1 for a,b in zip(src[:3], dst[:3])))
        if kept:
            try:
                caption_span(obj, entries[h]['ends'], {})
            except (KeyError, ValueError):
                kept = False
        projections = {t: layouts_for(audit.model[t], views) for t in up}
        expected = [f.get('layout') for f in floors if str(f.get('view')) == str(view)]
        detail = widths.get(h, {})
        valid = [d for d in detail.get('chains', []) if chains.get(d, {}).get('stationMatch')
                 and not chains[d].get('styleError') and chains[d].get('role') == 'opening']
        treads = [x for x in measured if dist(x['point'][:2], step['point'][:2]) < .1]
        original = crossing_edges(source, step, refs)
        reopened = crossing_edges(audit.model, step, refs)
        checks[h] = dict(floor=view, location=step.get('location'), positionAndSpanKept=kept,
                         openingWidthMM=detail.get('width'), openingChains=valid,
                         arrowHandles=hits, visibleUp=up, layouts=projections, sourceEdges=original,
                         reopenedEdges=reopened, treadCandidates=treads)
        duplicates = any(sum(layout in (p or []) for p in projections.values()) > 1
                         for layout in expected)
        if duplicates:
            errors.append(h)
        elif (len(hits) != 1 or not up or not kept or len(valid) != 1
              or len(expected) != 1 or not projections[up[0]] or expected[0] not in projections[up[0]]
              or treads or original or reopened):
            unclear.append(h)
    if not checks:
        return
    if heights:
        pending=[]
        for h,x in heights.items():
            basis=x['sourceBasis']
            if (not x['declared'] and '单级门槛' in basis and '无独立室外踏面或台阶构件' in basis
                    and entries.get(h,{}).get('oneRise')==1 and h not in errors+unclear):
                x['status']='threshold-only'
            if x['status'] not in ('threshold-only','bound-levels') or h in errors+unclear:
                pending.append(h)
            x['needs']=('仅单级门槛，门槛节点另核' if x['status']=='threshold-only' else
                        '核查室外台阶采用完成面、级数和高差' if h in pending else '已核绑定高差')
        report(rows, emit, 'C02', 'entrance-level-sources', heights, heights, [], pending,
           '核单级入口的适用范围。仅门槛且无独立室外台阶时不提取台阶高差，未用同幅标高代入。')
    report(rows, emit, 'C20', 'retained-single-entrances', checks, checks, errors, unclear,
           '核单级入口原位、洞宽整链、同位上行箭头和箭头范围横线。重复上行箭头报错，疑线保留待核。未验多级默认尺寸、平台和门扇扫掠。')
    from rule_entry_joints import check_joints
    check_joints(rows,audit,source,checks,entries,emit)


def inside(polygon, point):
    return bool(point and polygon.covers(Point(point[:2])))


def room_marks(model, polygon, name, excluded):
    labels, slopes, arrows = [], [], []
    for h, obj in model.items():
        if h in excluded or not obj.get('visibleForPlot', True):
            continue
        for p in parts(obj):
            value = p.get('value')
            if not inside(polygon, _center(p.get('bounds'))):
                continue
            if value == name:
                labels.append(h)
            if _is_slope_text(value, obj):
                slopes.append(dict(handle=h, value=value))
        if obj.get('type') == 'TDbSymbArrow':
            pts = obj.get('grips') or []
            if len(pts) >= 2 and polygon.intersects(LineString([p[:2] for p in pts[:2]])):
                arrows.append(h)
    return dict(roomLabels=labels, slopeCandidates=slopes, arrowCandidates=arrows)


def wet_rooms(rows, audit, source, emit):
    doc = inputs(audit)
    depth = audit.b.get('constructionDepth') or {}
    # This path can establish only an input gap. A supplied scheme needs separate
    # matching of zones, slopes, high/low points and outlets.
    if not doc:
        return
    supplied = [z for owner in (doc,doc.get('constructionDepth') or {},depth)
                for z in owner.get('drainageZones') or [] if isinstance(z,dict)]
    bound = {(str(z.get('floor')),z.get('id')) for z in supplied if z.get('id') and not z.get('pending')}
    refs = set(audit.guard.get('referenceHandles') or [])
    regions = doc.get('holeRegions') or []
    ids = Counter((str(x.get('floor')), x.get('id')) for x in regions)
    checks = {}
    for region in regions:
        kind = region.get('kind')
        floor, ident = str(region.get('floor')), region.get('id')
        if (floor,ident) in bound:
            continue  # Leave this zone to the existing drainage checks, without dropping its neighbours.
        outline = region.get('polygon') or []
        if (kind not in ('bathroom','kitchen') or not ident or ids[floor, ident] != 1
                or len(outline) < 3):
            continue
        area = Polygon(outline)
        walls = region.get('sourceHandles') or []
        if (area.is_empty or not area.is_valid or not walls or
                any(h in refs or h not in source or h not in audit.model for h in walls)):
            continue
        candidates = [r for r in doc.get('rooms') or [] if str(r.get('floor')) == floor
                      and inside(area, r.get('center')) and r.get('name') and r.get('h') in source
                      and r['name'] in values(source[r['h']])]
        if len(candidates) != 1:
            continue
        room = candidates[0]
        before = room_marks(source, area, room['name'], refs)
        after = room_marks(audit.model, area, room['name'], refs)
        labels = after['roomLabels']
        sheets = {h: layouts_for(audit.model[h], audit.label_inputs.get('views')) for h in labels}
        key = floor + '/' + str(ident)
        checks[key] = dict(floor=floor, kind=kind, name=room['name'], sourceLabel=room['h'],
                           evidence='room-retained' if len(labels)==1 and len(before['roomLabels'])==1
                                    and sheets.get(labels[0]) else 'label-or-view-review',
                           otherDrainageInputs=bool(supplied or depth.get('drainageInventory')),
                           sourceHandles=walls, source=before, reopened=after, layouts=sheets,
                           needs='确认本区是否要求坡向。如需表达，须提供坡度、排向及终点。')
    for region in regions:
        floor,ident=str(region.get('floor')),region.get('id')
        if region.get('kind') not in ('bathroom','kitchen') or not ident or (floor,ident) in bound:
            continue
        checks.setdefault(floor+'/'+str(ident),dict(floor=floor,kind=region['kind'],
            evidence='region-unresolved',needs='先核分区、墙体、房名及重开位置，未判断排水参数是否缺失'))
    registered={item.get('sourceLabel') for item in checks.values()}
    for room in doc.get('rooms') or []:
        if (not room.get('h') or room['h'] in registered
                or room.get('name') not in ('厨房','公卫','主卫','卫生间','庭院','门廊')):
            continue
        floor=str(room.get('floor'))
        if any(str(z.get('floor'))==floor and (z.get('name')==room['name']
                or any(str(r.get('floor'))==floor and r.get('id')==z.get('id')
                       and r.get('polygon') and len(r['polygon'])>=3
                       and inside(Polygon(r['polygon']),room.get('center')) for r in regions))
               for z in supplied if not z.get('pending')):
            continue
        checks[floor+'/'+room['h']]=dict(floor=floor,name=room['name'],sourceLabel=room['h'],
            evidence='region-unresolved',needs='核房名对应的排水区范围及是否要求坡向')
    if checks:
        report(rows, emit, 'B05', 'wet-room-slope-inputs', checks, checks, [], list(checks),
               '逐区核厨卫范围、源图和重开房名、坡度及箭头。已供分区交原排水流程，未绑定区单列。')
