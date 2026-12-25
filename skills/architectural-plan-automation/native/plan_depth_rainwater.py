"""Cross-floor rainwater pipe sequence alignment and outdoor step geometry measurements."""
from collections import defaultdict
import math
import re

CROSS_FLOOR_TOLERANCE_MM = 20.0

DEFAULT_RAINWATER_RADIUS_MM = 55.0

_PIPE_RE = re.compile(r'^Y([1-9][0-9]*)$')

def _norm(text):
    return re.sub(r'\s+', '', str(text or '')).strip()

def _valid_bounds(bounds):
    return (
        isinstance(bounds, (list, tuple))
        and len(bounds) == 2
        and all(isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p[:2]) for p in bounds)
    )

def _center(bounds):
    if not _valid_bounds(bounds):
        return None
    return [(bounds[0][0] + bounds[1][0]) * 0.5, (bounds[0][1] + bounds[1][1]) * 0.5]

def _union_bounds(boxes):
    valid = [b for b in boxes if _valid_bounds(b)]
    if not valid:
        return None
    x0 = min(min(b[0][0], b[1][0]) for b in valid)
    y0 = min(min(b[0][1], b[1][1]) for b in valid)
    x1 = max(max(b[0][0], b[1][0]) for b in valid)
    y1 = max(max(b[0][1], b[1][1]) for b in valid)
    return [[x0, y0], [x1, y1]]

def _iter_model_texts(model_rows):
    """Yield (row, value, bounds, center) for all text leaves in model rows (including joined multi-part text)."""
    for row in model_rows or ():
        parts = row.get('parts')
        if parts:
            text_parts = []
            for part in parts:
                if part.get('kind', 'text') != 'text':
                    continue
                val = str(part.get('value') or '').strip()
                if not val:
                    continue
                b = part.get('bounds') if _valid_bounds(part.get('bounds')) else row.get('bounds')
                nb = b if _valid_bounds(b) else None
                text_parts.append((val, nb))
                yield row, val, nb, _center(nb)
            if len(text_parts) >= 2:
                joined = ''.join(v for v, _ in text_parts).strip()
                if joined and joined not in {v for v, _ in text_parts}:
                    ub = _union_bounds([b for _, b in text_parts]) or (row.get('bounds') if _valid_bounds(row.get('bounds')) else None)
                    yield row, joined, ub, _center(ub)
        for val in row.get('blockTexts') or ():
            s = str(val or '').strip()
            if s:
                b = row.get('bounds')
                yield row, s, b if _valid_bounds(b) else None, _center(b)


def _pipe_annotation(pipe):
    x, y = pipe['point'][:2]
    leader = pipe.get('leader') or [[x, y], [x + 500, y + 400], [x + 850, y + 400]]
    label = pipe.get('labelAt') or [leader[-1][0] + 20, leader[-1][1] - 120]
    return leader, label


def extract_rainwater_pipes(model_rows):
    """Extract all Y1..Yn rainwater standpipe annotations from reopened model rows."""
    pipes = []
    for row, val, bounds, ctr in _iter_model_texts(model_rows):
        if (row.get('visibleForPlot') is False or str(row.get('space','')).lower() in ('paper','paperspace')
                or (row.get('type')=='AcDbBlockReference' and row.get('layer') in ('A-表格','A-图框','A-图例'))):
            continue
        m = _PIPE_RE.match(_norm(val).upper())
        if not m:
            continue
        pipes.append({
            'handle': row.get('handle', ''),
            'type': row.get('type', ''),
            'tag': f'Y{int(m.group(1))}',
            'number': int(m.group(1)),
            'layer': row.get('layer', ''),
            'bounds': bounds,
            'center': ctr,
            'insertion': row.get('textInsertion'),
            'anchor': next(iter(row.get('grips') or []), None),
        })
    return pipes


def _resolve_floor_origin(floor_origins, floor):
    if not isinstance(floor_origins, dict) or floor is None:
        return None
    for key in (floor, str(floor)):
        val = floor_origins.get(key)
        if isinstance(val, (list, tuple)) and len(val) >= 2:
            return [float(val[0]), float(val[1])]
    return None


def _floor_sort_key(floor):
    if floor is None:
        return (9, 0.0, '')
    s = str(floor).strip().upper()
    if not s:
        return (9, 0.0, '')
    if any(tok in s for tok in ('屋面', '屋顶', '顶层', 'ROOF', 'RF')):
        return (2, 0.0, s)
    cn_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
    m_neg = re.search(r'(?:B|地下|负)\s*([0-9]+|[一二三四五六七八九十])', s)
    if m_neg:
        raw_n = m_neg.group(1)
        val = float(cn_map.get(raw_n) or int(raw_n))
        return (0, -val, s)
    m_num = re.search(r'(-?\d+(?:\.\d+)?)', s)
    if m_num:
        val = float(m_num.group(1))
        if '夹' in s:
            val += 0.5
        return (0 if val < 0 else 1, val, s)
    for ch, val in cn_map.items():
        if ch in s:
            return (1, float(val) + (0.5 if '夹' in s else 0.0), s)
    return (3, 0.0, s)


def _norm_floor_token(floor):
    return None if floor is None else str(floor).strip()


def _transition_authorized(prev_item, curr_item):
    pf = _norm_floor_token(prev_item.get('floor'))
    cf = _norm_floor_token(curr_item.get('floor'))

    def _matches_explicit(item, allow_implicit_into_curr):
        if not item.get('offsetBasis'):
            return False
        explicit_from = _norm_floor_token(item.get('offsetFromFloor') or item.get('transitionFromFloor'))
        explicit_to = _norm_floor_token(item.get('offsetToFloor') or item.get('transitionToFloor'))
        explicit_pair = item.get('offsetFloors')
        if isinstance(explicit_pair, (list, tuple)) and len(explicit_pair) >= 2:
            return (_norm_floor_token(explicit_pair[0]), _norm_floor_token(explicit_pair[1])) == (pf, cf)
        if explicit_from is not None or explicit_to is not None:
            from_ok = (explicit_from is None) or (explicit_from == pf)
            to_ok = (explicit_to is None) or (explicit_to == cf)
            return from_ok and to_ok
        return allow_implicit_into_curr

    return _matches_explicit(curr_item, True) or _matches_explicit(prev_item, False)


def check_rainwater_sequence(
    pipes,
    *,
    floor_assignments=None,
    floor_origins=None,
    tol_mm=CROSS_FLOOR_TOLERANCE_MM,
    obstacles=(),
):
    """Verify contiguous Y1..Yn numbering, per-floor uniqueness, and cross-floor XY alignment."""
    issues = []

    def add_issue(kind, obj, reason):
        issues.append({'check': kind, 'object': str(obj), 'detail': reason})

    nums = {p['number'] for p in pipes} if pipes else set()
    if floor_assignments:
        for item in floor_assignments:
            m = _PIPE_RE.match(_norm(item.get('tag', '')).upper())
            if m:
                nums.add(int(m.group(1)))
            else:
                add_issue('rainwater-pipe-tag', item.get('tag', ''), f'雨水管编号格式不规范：{item.get("tag")}')
    if nums:
        expected_range = set(range(1, max(nums) + 1))
        missing = sorted(expected_range - nums)
        for k in missing:
            add_issue('rainwater-pipe-gap', f'Y{k}', f'雨水立管编号不连续（缺 Y{k}），现存编号：{[f"Y{n}" for n in sorted(nums)]}')

    if floor_assignments:
        seen_per_floor = set()
        by_tag = defaultdict(list)
        has_floor_origins = isinstance(floor_origins, dict) and bool(floor_origins)
        for item in floor_assignments:
            tag = _norm(item.get('tag', '')).upper()
            floor = item.get('floor')
            pt = item.get('point')
            if (floor, tag) in seen_per_floor:
                add_issue('rainwater-pipe-duplicate', tag, f'第 {floor} 层存在重复雨水立管编号 {tag}')
            seen_per_floor.add((floor, tag))
            matched_mark = None
            if pipes is not None and not item.get('freeDrainage'):
                label = _pipe_annotation(item)[1] if pt else None
                def same_pipe(mark):
                    if mark['tag'] != tag or not pt:
                        return mark['tag'] == tag
                    if mark.get('anchor') and mark.get('type') in ('TDbSymbComposing','TDbSymbMultiLeader','TDbSymbArrow'):
                        return math.dist(mark['anchor'][:2], pt[:2]) <= 1
                    return ((mark.get('insertion') and math.dist(mark['insertion'][:2], label[:2]) <= tol_mm)
                            or (mark['center'] and math.dist(mark['center'][:2], pt[:2]) <= 800))
                matched_mark = next((mark for mark in pipes if same_pipe(mark)), None)
                if matched_mark is None:
                    add_issue('rainwater-pipe-missing', tag, f'第 {floor} 层缺雨水立管标注 {tag}')
            by_tag[tag].append((item, matched_mark))
            if pt and obstacles:
                from shapely.geometry import Point
                point = Point(pt[0], pt[1])
                radius = float(item.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM)
                for obs in obstacles:
                    if obs.get('floor') is not None and floor is not None and str(obs['floor']) != str(floor):
                        continue
                    if point.distance(obs['geom']) <= radius:
                        add_issue('rainwater-pipe-conflict', tag, f'第 {floor} 层雨水立管 {tag} 与 {obs["label"]} 冲突')
        for tag, entries in sorted(by_tag.items()):
            if len(entries) < 2:
                continue
            ordered = sorted(entries, key=lambda pair: _floor_sort_key(pair[0].get('floor')))
            resolved_pts = []
            missing_origin = False
            for item, mark in ordered:
                lp = item.get('localPoint')
                reopened_anchor = mark.get('anchor') if (mark and mark.get('anchor')) else None
                if reopened_anchor is not None:
                    if has_floor_origins:
                        org = _resolve_floor_origin(floor_origins, item.get('floor'))
                        if org is None:
                            add_issue('rainwater-pipe-misaligned', tag, f'第 {item.get("floor")} 层缺少 floorOrigins 基准坐标，无法验证 {tag} 跨层对齐')
                            missing_origin = True
                            break
                        resolved_pts.append((item, [float(reopened_anchor[0]) - org[0], float(reopened_anchor[1]) - org[1]]))
                    elif isinstance(lp, (list, tuple)) and len(lp) >= 2:
                        resolved_pts.append((item, [float(lp[0]), float(lp[1])]))
                    else:
                        resolved_pts.append((item, [float(reopened_anchor[0]), float(reopened_anchor[1])]))
                    continue
                if isinstance(lp, (list, tuple)) and len(lp) >= 2:
                    resolved_pts.append((item, [float(lp[0]), float(lp[1])]))
                    continue
                pt = item.get('point')
                if not (isinstance(pt, (list, tuple)) and len(pt) >= 2):
                    continue
                if has_floor_origins:
                    org = _resolve_floor_origin(floor_origins, item.get('floor'))
                    if org is None:
                        add_issue('rainwater-pipe-misaligned', tag, f'第 {item.get("floor")} 层缺少 floorOrigins 基准坐标，无法验证 {tag} 跨层对齐')
                        missing_origin = True
                        break
                    resolved_pts.append((item, [float(pt[0]) - org[0], float(pt[1]) - org[1]]))
                else:
                    resolved_pts.append((item, [float(pt[0]), float(pt[1])]))
            if missing_origin or len(resolved_pts) < 2:
                continue
            for (prev_item, prev_pt), (curr_item, curr_pt) in zip(resolved_pts, resolved_pts[1:]):
                shift = math.hypot(curr_pt[0] - prev_pt[0], curr_pt[1] - prev_pt[1])
                if shift <= tol_mm:
                    continue
                if _transition_authorized(prev_item, curr_item):
                    continue
                add_issue(
                    'rainwater-pipe-misaligned',
                    tag,
                    f'雨水立管 {tag} 在第 {prev_item.get("floor")} 层→第 {curr_item.get("floor")} 层局部坐标偏移 {round(shift, 1)} mm 超过 {tol_mm} mm，缺该楼层对转折依据',
                )
    return issues


def _physical_pipes(rows, labels, spec):
    """Bind each adopted Y callout to one distinct pipe circle in the reopened model."""
    from p0_holes import _xy
    registered = [p for p in spec.get('rainwaterPipes') or () if not p.get('freeDrainage') and not p.get('pending')]
    layers = {'A-雨水立管'} | {p.get('layer') or 'A-雨水立管' for p in registered}
    circles = {}
    for row in rows:
        if row.get('layer') in layers and row.get('type') == 'AcDbCircle' and row.get('visibleForPlot') is not False:
            circles[row['handle']] = row
    issues, used_circles, used_labels = [], set(), set()
    by_handle = {r.get('handle'): r for r in rows}
    for pipe in registered:
        origin = _xy(pipe.get('point'))
        if not origin:
            issues.append(dict(check='rainwater-pipe-location', object=pipe.get('tag'), detail='立管缺冻结定位点'))
            continue
        tag, layer = _norm(pipe['tag']).upper(), pipe.get('layer') or 'A-雨水立管'
        radius = float(pipe.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM)
        matched = set()
        for handle, row in circles.items():
            bounds = row.get('bounds')
            if row.get('layer') != layer or not _valid_bounds(bounds):
                continue
            centre = _center(bounds)
            if (math.dist(origin, centre) <= 1 and
                    all(abs(abs(bounds[1][i]-bounds[0][i])/2-radius) <= 0.5 for i in (0, 1))):
                matched.add(handle)
        refs = set()
        for label in labels:
            if label['tag'] != tag or label['layer'] != layer or by_handle.get(label['handle'], {}).get('visibleForPlot') is False:
                continue
            native = label.get('type') in ('TDbSymbComposing', 'TDbSymbMultiLeader', 'TDbSymbArrow')
            anchor = _xy(label.get('anchor'))
            if native and anchor and math.dist(origin, anchor) <= 1:
                refs.add(label['handle'])
            elif not native and not spec.get('requireTemplateNativeSymbols'):
                leader, target = _pipe_annotation(pipe)
                position = _xy(label.get('insertion'))
                if (position and math.dist(position, target[:2]) <= 1 and
                        all(any(_read_line_segment(row, layer, a, b) for row in rows)
                            for a, b in zip(leader, leader[1:]))):
                    refs.add(label['handle'])
        if len(matched) != 1 or used_circles & matched or len(refs) != 1 or used_labels & refs:
            issues.append(dict(check='rainwater-pipe-physical', object=f'{pipe.get("floor")}层 {tag}',
                               detail=f'登记点匹配 {len(matched)} 个实物管圆和 {len(refs)} 个同点引注，须逐一对应'))
        used_circles.update(matched)
        used_labels.update(refs)
    orphaned = (set(circles) - used_circles) | {p['handle'] for p in labels if p['layer'] in layers
                                                and p['handle'] not in used_labels}
    for handle in sorted(orphaned):
        issues.append(dict(check='rainwater-pipe-unassigned', object=handle, detail='成图立管圆或引注未逐项对应冻结立管'))
    return issues


def _read_line_segment(row, layer, a, b):
    if row.get('layer') != layer or row.get('type') != 'AcDbLine' or row.get('visibleForPlot') is False:
        return False
    points = (row.get('grips') or [])[:2]
    return len(points) == 2 and any(math.dist(p[:2], a[:2]) <= 1 and math.dist(q[:2], b[:2]) <= 1
                                    for p, q in (points, points[::-1]))


def _projected_step_chain(rows,width,tread,landing,count,across,along):
    """Require a single complete chain on a continuous outside cheek/column edge."""
    if min(width,tread,landing,count)<=0:
        return None
    run=count*tread
    stops=[n*tread for n in range(count+1)]+[run+landing]
    visible=[r for r in rows if r.get('visibleForPlot') is not False]
    edges=[]
    cols=[]
    for row in visible:
        pts=row.get('vertices') or []
        if not pts or any(len(p)<2 for p in pts):continue
        xy=[(across(p),along(p)) for p in pts]
        if row.get('type')=='TDbColumn' and row.get('columnSection')=='矩形' and len(xy)==4:
            cols.append(xy)
        elif row.get('type') in ('AcDbLine','AcDbPolyline') and row.get('layer') in ('STAIR','A-室外构件') and not any(row.get('bulges') or []):
            edges.extend(zip(xy,xy[1:]))
    def near(a,b):return abs(a-b)<=.5
    # There must be a real span on every tread station across the net width.
    for y in stops[:-1]:
        if not any(near(ay,y) and near(by,y) and near(min(ax,bx),-width/2)
                   and near(max(ax,bx),width/2) for (ax,ay),(bx,by) in edges):
            return None
    valid=[]
    for r in visible:
        if (r.get('type')!='TDbDimension2' or r.get('layer')!='PUB_DIM' or r.get('dimensionScale')!=75
            or not r.get('dimensionFixedExtOn') or r.get('dimensionFixedExtLen')!=500):
            continue
        vals=r.get('dimensionValues') or []
        pts=(r.get('grips') or [])[2:2+len(stops)]
        parts=r.get('dimensionSegments') or []
        if len(vals)!=count+1 or len(pts)!=len(stops) or len(parts)!=len(vals) or any(
                str(seg.get('textOverride') or '').strip() for seg in parts):continue
        if along(pts[0])>along(pts[-1]):pts=pts[::-1];vals=vals[::-1]
        x=across(pts[0])
        if abs(x)<=width/2+.5 or any(not near(across(pt),x) or not near(along(pt),stop)
                                       for pt,stop in zip(pts,stops)):continue
        if any(type(v) not in (int,float) or not near(v,b-a)
               for v,a,b in zip(vals,stops,stops[1:])):continue
        inner=math.copysign(width/2,x)
        def side(a,b,overrun=False):
            return any(near(ax,x) and near(bx,x) and near(max(ay,by),b) and
                       (min(ay,by)<=a+.5 if overrun else near(min(ay,by),a))
                       for (ax,ay),(bx,by) in edges)
        if not side(0,run,True):continue
        for col in cols:
            far=max(py for px,py in col)
            if not run+.5<far<run+landing-.5:continue
            if not all(any(near(px,cx) and near(py,cy) for px,py in col)
                       for cx in (x,inner) for cy in (run,far)):continue
            if side(far,run+landing):
                valid.append(vals)
                break
    return valid[0] if len(valid)==1 else None


def _step_measurements(step, rows):
    """Measure native dimension segments whose stations lie on this step."""
    from p0_holes import _xy
    result = {key: [] for key in ('widthMM', 'treadWidthMM', 'landingDepthMM')}
    origin = _xy(step.get('point'))
    if not origin:
        return result
    width = float(step.get('widthMM') or 0)
    end = _xy(step.get('endPoint'))
    depth = None
    if end and math.dist(end, origin) > 0:
        depth = tuple((v-o)/math.dist(end, origin) for v, o in zip(end, origin))
    segments = []
    for row in rows or ():
        if row.get('type') != 'TDbDimension2' or row.get('visibleForPlot') is False:
            continue
        values, grips = row.get('dimensionValues') or [], row.get('grips') or []
        for index, value in enumerate(values):
            ends = [_xy(p) for p in grips[index+2:index+4]]
            if len(ends) != 2 or None in ends or type(value) not in (float, int):
                continue
            a, b = ends
            if value > 0 and math.isclose(math.dist(a, b), value, abs_tol=0.5, rel_tol=0):
                segments.append((a, b, value))
    for a, b, value in segments:
        mid = tuple((x+y)*0.5 for x, y in zip(a, b))
        if math.dist(mid, origin) <= 1 and (not width or abs(width - value) <= 0.5):
            if depth is None:
                # A width measurement centred on the entry supplies the cross-step direction.
                depth = (-(b[1]-a[1])/value, (b[0]-a[0])/value)
            if abs((b[0]-a[0])*depth[0]+(b[1]-a[1])*depth[1]) <= 1:
                result['widthMM'].append(value)
    if not width and len(set(result['widthMM'])) == 1:
        width = result['widthMM'][0]
    if depth is None:
        return result
    tread = float(step.get('treadWidthMM') or 0)
    landing = float(step.get('landingDepthMM') or 0)
    run = max(1, int(step.get('risers') or 1))*tread + landing
    def across(p):
        return (p[0]-origin[0])*depth[1] - (p[1]-origin[1])*depth[0]

    def along(p):
        return (p[0]-origin[0])*depth[0] + (p[1]-origin[1])*depth[1]

    for a, b, value in segments:
        if abs(across(a)-across(b)) > 1 or abs(abs(across(a)) - width/2) > 1:
            continue
        stations = [along(a), along(b)]
        if max(map(abs, stations)) > run + 1 or end and min(stations) < -1:
            continue
        near = min(map(abs, stations))
        if tread <= 0 or near < max(1, int(step.get('risers') or 1))*tread - 0.5:
            result['treadWidthMM'].append(value)
        # A landing begins after the tread run; intermediate treads cannot certify its depth.
        if tread <= 0 or near >= max(0, int(step.get('risers') or 1)-1)*tread - 0.5:
            result['landingDepthMM'].append(value)
    if end and result['widthMM'] and (not any(abs(v-tread)<=.5 for v in result['treadWidthMM']) or
                                     not any(abs(v-landing)<=.5 for v in result['landingDepthMM'])):
        projection=_projected_step_chain(rows,width,tread,landing,int(step.get('risers') or 1)-1,across,along)
        if projection:
            result['treadWidthMM'].extend(projection[:-1])
            result['landingDepthMM'].append(projection[-1])
    return result


_CN_NUM_LOCAL = {
    2: '二', 3: '三', 4: '四', 5: '五', 6: '六',
    7: '七', 8: '八', 9: '九', 10: '十', 11: '十一', 12: '十二',
}


def audit_outdoor_steps_and_columns(model_rows, spec, all_texts, add_issue, pending_items, *, strict=False):
    """Audit outdoor steps/ramps (risers, notes, native arrows, 1:75 dims) and porch column 1:75 local dims."""
    for step in spec.get('outdoorSteps', ()):
        pt = step.get('point')
        step_w = float(step.get('widthMM') or 0.0)
        note_radius = max(1800.0, step_w * 0.55 + 600.0)
        nearby_rows = []
        for row, val, bnd, ctr in all_texts:
            near_note = False
            if not pt:
                near_note = True
            elif ctr is not None and math.hypot(ctr[0] - pt[0], ctr[1] - pt[1]) <= note_radius:
                near_note = True
            else:
                rb = row.get('bounds') if _valid_bounds(row.get('bounds')) else bnd
                if _valid_bounds(rb):
                    nx = min(max(pt[0], min(rb[0][0], rb[1][0])), max(rb[0][0], rb[1][0]))
                    ny = min(max(pt[1], min(rb[0][1], rb[1][1])), max(rb[0][1], rb[1][1]))
                    if math.hypot(nx - pt[0], ny - pt[1]) <= note_radius:
                        near_note = True
            if near_note:
                nearby_rows.append((row, _norm(val)))
        nearby_texts = [val for _, val in nearby_rows]
        req_native_step = bool(step.get('requireNativeSymbols') or spec.get('requireNativeStepSymbols')) and not spec.get('allowFallbackPrimitiveDraw')
        has_any_dim = any(step.get(k) is not None for k in ('widthMM', 'treadWidthMM', 'landingDepthMM'))
        must_have_dims = bool(step.get('requireLocalDims')) or (
            strict and not step.get('isRamp') and step.get('risers') is not None and not step.get('allowNoLocalDims')
        )
        if must_have_dims and not has_any_dim:
            add_issue(
                'outdoor-step-dims-missing',
                step.get('location', '室外台阶'),
                '室外台阶须填写台阶宽(widthMM)、踏面宽(treadWidthMM)或平台进深(landingDepthMM)局部尺寸',
            )
        elif step.get('requireLocalDims') or has_any_dim:
            measurements = _step_measurements(step, model_rows)
            for key, label in (('widthMM', '台阶宽度'), ('treadWidthMM', '单级踏面宽'), ('landingDepthMM', '入口平台进深')):
                value = step.get(key)
                if value is not None and not any(math.isclose(float(value), n, abs_tol=0.5, rel_tol=0)
                                                 for n in measurements[key]):
                    add_issue('outdoor-step-dims-missing', f'{step.get("location", "室外台阶")}:{label}',
                              f'本台阶对应测站未读到{label}局部尺寸 {value} mm')
        if step.get('isRamp'):
            if not any('坡道' in t or t == '上' for t in nearby_texts):
                add_issue('outdoor-step-note', step.get('location', '坡道'), '室外坡道缺少“坡道”或“上”方向标识')
            continue
        risers = step.get('risers')
        if risers is None:
            continue
        if step.get('treadLines') is not None and risers >= 2 and int(step['treadLines']) != int(risers) - 1:
            add_issue(
                'outdoor-step-tread-count',
                step.get('location', '室外台阶'),
                f'按 C03 规则平台外踏面数应为 踢面数-1（{int(risers) - 1}），当前为 {step["treadLines"]}，与 {risers} 等分高矛盾',
            )
        if risers == 1:
            if not any(t == '上' for t in nearby_texts):
                add_issue('outdoor-step-single-riser', step.get('location', '室外台阶'), '单级室外台阶缺少“上”箭头/文字')
            elif req_native_step:
                step_arrows = [r for r, t in nearby_rows if t == '上' and r.get('type') == 'TDbSymbArrow']
                if not step_arrows:
                    add_issue('symbol-not-template-native', step.get('location', '室外台阶'), '室外台阶“上”方向箭头须采用天正原生 TDbSymbArrow 对象')
                else:
                    for sr in step_arrows:
                        raw_aci = sr.get('aci')
                        eff_aci = sr.get('layerACI') if raw_aci == 256 else raw_aci
                        if eff_aci is not None and eff_aci != 3:
                            add_issue('outdoor-step-color', step.get('location', '室外台阶'),
                                      f'室外台阶箭头({sr.get("handle", "")})实际色号为 ACI {eff_aci}，须使用绿色（ACI 3）')
            if any('一等分高' in t for t in nearby_texts):
                add_issue('outdoor-step-single-riser', step.get('location', '室外台阶'), '单级踏步（N=1）禁止写“一等分高”')
        elif risers >= 2:
            expected_note = step.get('materialOverride') or f'砖砌踏步，{_CN_NUM_LOCAL.get(int(risers), str(int(risers)))}等分高'
            norm_exp = _norm(expected_note).replace(',', '，')
            note_hits = [r for r, t in nearby_rows if norm_exp in t.replace(',', '，')]
            if not note_hits:
                add_issue('outdoor-step-note', step.get('location', '室外台阶'), f'室外台阶缺少预期引注：{expected_note}')
            elif req_native_step and not any(r.get('type') in ('TDbSymbMultiLeader', 'TDbSymbComposing') for r in note_hits):
                add_issue('symbol-not-template-native', step.get('location', '室外台阶'), f'室外台阶“{expected_note}”引注须采用天正原生 TDbSymbMultiLeader/TDbSymbComposing 对象')
            elif req_native_step:
                for nh in note_hits:
                    raw_aci = nh.get('aci')
                    eff_aci = nh.get('layerACI') if raw_aci == 256 else raw_aci
                    if eff_aci is not None and eff_aci != 3:
                        add_issue('outdoor-step-color', step.get('location', '室外台阶'),
                                  f'室外台阶引注({nh.get("handle", "")})实际色号为 ACI {eff_aci}，须使用绿色（ACI 3）')
            if req_native_step:
                arrow_hits = [
                    r for r in (model_rows or ())
                    if r.get('type') == 'TDbSymbArrow' and (
                        not pt or (_valid_bounds(r.get('bounds')) and _center(r['bounds']) is not None and math.hypot(_center(r['bounds'])[0] - pt[0], _center(r['bounds'])[1] - pt[1]) <= note_radius)
                    )
                ]
                if not arrow_hits:
                    add_issue('symbol-not-template-native', step.get('location', '室外台阶'), '室外台阶方向箭头须采用天正原生 TDbSymbArrow 对象，禁止普通多段线与文字替身')
                else:
                    for sr in arrow_hits:
                        raw_aci = sr.get('aci')
                        eff_aci = sr.get('layerACI') if raw_aci == 256 else raw_aci
                        if eff_aci is not None and eff_aci != 3:
                            add_issue('outdoor-step-color', step.get('location', '室外台阶'),
                                      f'室外台阶箭头({sr.get("handle", "")})实际色号为 ACI {eff_aci}，须使用绿色（ACI 3）')

    dim_rows = [r for r in (model_rows or ()) if r.get('type') == 'TDbDimension2']
    for col_spec in spec.get('columnLocalDims', ()):
        if col_spec.get('pending'):
            pending_items.append({
                'floor': col_spec.get('floor'),
                'room': col_spec.get('location', '门廊柱'),
                'code': '柱截面尺寸',
                'reason': str(col_spec.get('pendingReason') or '门廊柱截面尺寸待核'),
            })
            continue
        cpt = col_spec.get('point')
        loc = col_spec.get('location') or f"第{col_spec.get('floor')}层柱"
        rad = float(col_spec.get('searchRadiusMM') or 1800.0)
        nearby_vals = []
        for d in dim_rows:
            dvals = [float(v) for v in (d.get('dimensionValues') or ()) if isinstance(v, (int, float))]
            if not dvals:
                continue
            if not cpt:
                nearby_vals.extend(dvals)
                continue
            grips = [g for g in (d.get('grips') or ()) if isinstance(g, (list, tuple)) and len(g) >= 2]
            if any(math.hypot(g[0] - cpt[0], g[1] - cpt[1]) <= rad for g in grips):
                nearby_vals.extend(dvals)
            elif _valid_bounds(d.get('bounds')):
                dc = _center(d['bounds'])
                if dc is not None and math.hypot(dc[0] - cpt[0], dc[1] - cpt[1]) <= rad + 500.0:
                    nearby_vals.extend(dvals)
        for key, label in (('widthMM', '截面宽'), ('depthMM', '截面深')):
            val = col_spec.get(key)
            if val is not None and not any(math.isclose(float(val), mv, abs_tol=0.5, rel_tol=0) for mv in nearby_vals):
                add_issue('column-local-dim-missing', f'{loc}:{label}',
                          f'门廊/室外柱({loc}) 缺少 {label} {float(val):g} mm 局部尺寸')

