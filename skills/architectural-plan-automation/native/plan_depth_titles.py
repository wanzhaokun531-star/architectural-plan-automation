"""View, title underline, area text, bounds, and model-text helpers for plan_construction_depth."""
import math
import re


_CN_NUM = {
    2: '二', 3: '三', 4: '四', 5: '五', 6: '六',
    7: '七', 8: '八', 9: '九', 10: '十', 11: '十一', 12: '十二',
}


_SLOPE_RATIO_RE = re.compile(r'^1:([1-9][0-9]*(?:\.[0-9]+)?)$')


_SLOPE_PCT_RE = re.compile(r'^(?:i=)?([0-9]+(?:\.[0-9]+)?)%$', re.I)


_HOLE_RE = re.compile(r'^(?:PD|KD)[1-3]$')


_AREA_UNIT_RE = re.compile(r'(?:㎡|m²|m\^2|平方米)', re.I)


_NON_SLOPE_LAYERS = ('图框', '图幅', '图签', 'TITLE')


def _is_slope_text(val, row=None):
    """Return True for valid roof/terrace/balcony slope labels, excluding drawing scales like 1:100."""
    if row is not None:
        if row.get('type') == 'TDbDrawingName':
            return False
        layer = str(row.get('layer') or '').upper()
        if any(tok in layer for tok in _NON_SLOPE_LAYERS):
            return False
    nv = _norm(val)
    if not nv:
        return False
    m_ratio = _SLOPE_RATIO_RE.match(nv)
    if m_ratio:
        denom = float(m_ratio.group(1))
        return 1.0 <= denom <= 12.0
    m_pct = _SLOPE_PCT_RE.match(nv)
    if m_pct:
        pct = float(m_pct.group(1))
        return 0.1 <= pct <= 30.0
    return False


def _norm(text):
    return re.sub(r'\s+', '', str(text or '')).strip()


def _area_text(value):
    return _norm(value).replace('m^U2^U', '㎡').replace('m2', '㎡')


def _area_measurement(value):
    area = _area_text(value)
    labeled = r'(?:建筑|计容|占地|楼层|总)面积(?:[（(](?:㎡|m²|平方米)[)）])?(?:约为|为|约)?[:：=]?[0-9]+(?:\.[0-9]+)?(?:㎡|m²|平方米|$)'
    return bool(re.search(labeled, area, re.I) or re.fullmatch(r'[0-9]+(?:\.[0-9]+)?(?:㎡|m²|平方米)', area, re.I))


def check_view_content(model_rows, spec, layout, active_views, page_height):
    """Read the model areas and model-only strips actually visible through this sheet's viewports."""
    from plan_depth_strip_and_titleblock import _is_bottom_strip
    from plotted_caption_heights import box_points, project_shape
    spec = spec or {}
    sheets = [item for item in (spec.get('titleAndArea') or {}).get('sheets', ()) if item.get('layout') == layout]
    if not sheets:
        return []
    issues = []
    if sheets[0].get('isRoof'):
        seen = set()
        for row, value, bounds, _ in _iter_model_texts(model_rows):
            if row.get('visibleForPlot') is False or not _area_measurement(value) or not _valid_bounds(bounds):
                continue
            if any(project_shape(box_points(bounds), view, page_height, (row.get('layer'),)).area > 1e-8
                   for view in active_views):
                key = row.get('handle'), value
                if key not in seen:
                    issues.append(f'{layout} 屋顶图幅的模型视口内可见面积标注 {value} ({key[0]})')
                    seen.add(key)
    bs = spec.get('bottomStrip') or {}
    if not (bs.get('required', True) and bs.get('singleSourceOnly') and bs.get('preferredSpace') == 'model'):
        return issues
    sections = [_norm(s) for s in bs.get('requiredSections') or ('平面图例','房间楼面标高表','图纸说明')]
    visible = []
    for row in model_rows:
        if (row.get('type') != 'AcDbBlockReference' or row.get('visibleForPlot') is False
                or not _is_bottom_strip(row.get('blockTexts') or (), row.get('blockName'), sections)):
            continue
        bounds = row.get('bounds')
        if not _valid_bounds(bounds):
            issues.append(f'{layout} 无法核实模型底栏 {row.get("handle")} 的打印范围')
            continue
        coords = box_points(bounds)
        model_area = abs((coords[2][0]-coords[0][0])*(coords[2][1]-coords[0][1]))
        for view in active_views:
            shape = project_shape(coords, view, page_height, (row.get('layer'),))
            area = model_area * view['scale']**2
            if not shape.is_empty and area > 0 and abs(shape.area-area) < max(1e-6,area*1e-7):
                frozen = {name.casefold() for name in view.get('frozenLayers', ())}
                child_layers = {name.casefold() for name in row.get('blockChildLayers') or ()} - {'0'}
                if frozen & child_layers:
                    issues.append(f'{layout} 模型底栏 {row.get("handle")} 有内容层在视口冻结，栏目完整性未核实')
                visible.append((row.get('handle'),view['handle']))
    if len(visible) != 1:
        issues.append(f'{layout} 完整可见的独立模型底栏共 {len(visible)} 个，应有一个')
    return issues


def _read_block_titles(block):
    if block.get('titleFields'):
        return block['titleFields']
    name = (block.get('blockName') or '').lower()
    layer = (block.get('layer') or '').lower()
    if any(token in name or token in layer for token in ('title', '图签', '图框')):
        return block.get('texts', ())
    return ()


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


def _point_in_bounds(pt, bounds, margin=0.0):
    if not pt or not _valid_bounds(bounds):
        return False
    x0, y0 = min(bounds[0][0], bounds[1][0]), min(bounds[0][1], bounds[1][1])
    x1, y1 = max(bounds[0][0], bounds[1][0]), max(bounds[0][1], bounds[1][1])
    return (x0 - margin) <= pt[0] <= (x1 + margin) and (y0 - margin) <= pt[1] <= (y1 + margin)


def _boxes_intersect(a, b, pad=0.0):
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def _cn_int(n):
    if n in _CN_NUM:
        return _CN_NUM[n]
    return str(n)


def _union_bounds(boxes):
    valid = [b for b in boxes if _valid_bounds(b)]
    if not valid:
        return None
    x0 = min(min(b[0][0], b[1][0]) for b in valid)
    y0 = min(min(b[0][1], b[1][1]) for b in valid)
    x1 = max(max(b[0][0], b[1][0]) for b in valid)
    y1 = max(max(b[0][1], b[1][1]) for b in valid)
    return [[x0, y0], [x1, y1]]


def _iter_model_texts(model_rows, *, visible_only=False):
    """Yield (row, value, bounds, center) for all text leaves in model rows (including joined multi-part text)."""
    for row in model_rows or ():
        if visible_only and row.get('visibleForPlot') is False:
            continue
        parts = row.get('parts')
        if parts:
            text_parts = []
            for part in parts:
                if part.get('kind', 'text') != 'text':
                    continue
                if visible_only and part.get('visibleForPlot') is False:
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


def _is_roof_title(text):
    s = str(text or '').strip()
    return bool(s) and not any(v in s for v in ('上空', '挑空')) and any(tok in s for tok in ('屋顶', '屋面'))


def _sheets_or_paper_has_roof(sheets_cfg, paper_data=None):
    """Detect roof sheets from isRoof flags, configured sheet titles/layouts, or visible paper-space drawing titles."""
    for s in sheets_cfg or ():
        if not isinstance(s, dict):
            continue
        if s.get('isRoof'):
            return True
        if any(_is_roof_title(s.get(k)) for k in ('drawingTitle', 'titleblockTitle', 'layout')):
            return True
    if isinstance(paper_data, dict):
        from plan_depth_strip_and_titleblock import extract_titleblock_fields
        for layout_name, info in paper_data.items():
            if _is_roof_title(layout_name):
                return True
            if not isinstance(info, dict):
                continue
            for item in info.get('texts') or ():
                if not isinstance(item, dict) or item.get('visibleForPlot') is False:
                    continue
                if item.get('type') != 'TDbDrawingName':
                    continue
                if _is_roof_title(item.get('value')) or any(_is_roof_title(t) for t in (item.get('texts') or ())):
                    return True
            for blk in info.get('blocks') or ():
                if not isinstance(blk, dict) or blk.get('visibleForPlot') is False:
                    continue
                fields = extract_titleblock_fields(blk)
                tb_title = (fields.get('图纸名称') or {}).get('value')
                if _is_roof_title(tb_title):
                    return True
    return False


def _is_roof_scoped_zone(z):
    """Return True if a drainage zone is explicitly scoped to a roof/eave rather than a balcony or terrace."""
    if not isinstance(z, dict):
        return False
    from ac_room_coverage import classify_wet_or_drainage_room
    z_name = str(z.get('name') or '')
    if classify_wet_or_drainage_room(z_name) in ('balcony', 'terrace'):
        return False
    if z.get('isRoof') or str(z.get('kind') or '').strip().lower() == 'roof':
        return True
    return any(tok in z_name for tok in ('屋面', '屋顶', '天沟', '檐口'))


def _nonblank_str(val):
    """Return stripped text only for real str values (rejects bool/int/etc.)."""
    return val.strip() if isinstance(val, str) and val.strip() else ''


def _norm_floor_id(val):
    if val is None:
        return None
    s = str(val).strip().upper().removeprefix('F').removesuffix('F')
    return s or None


def _has_free_draining_roof_zone(drainage_zones):
    """Return True only if drainageZones has roof-scoped freeDrainage AND no non-free-draining roof/gutter zone."""
    roof_zones = [z for z in (drainage_zones or ()) if _is_roof_scoped_zone(z)]
    if not roof_zones:
        return False
    return all(bool(z.get('freeDrainage')) for z in roof_zones)


def _has_roof_drainage_zone(drainage_zones):
    """Return True if drainageZones contains a roof-scoped slope zone or roof-scoped free-eave exemption."""
    for z in drainage_zones or ():
        if not _is_roof_scoped_zone(z):
            continue
        if z.get('freeDrainage') or _nonblank_str(z.get('slope')) or z.get('pending'):
            return True
    return False


def _balcony_terrace_missing_zones(balcony_rooms, drainage_zones):
    """Return balcony/terrace descriptors lacking a distinct non-exempt zone via order-independent maximum matching."""
    if not balcony_rooms:
        return []
    from ac_room_coverage import classify_wet_or_drainage_room
    candidates = []
    for idx, z in enumerate(drainage_zones or ()):
        if not isinstance(z, dict) or z.get('freeDrainage'):
            continue
        if not (_nonblank_str(z.get('slope')) or z.get('pending')):
            continue
        z_name = str(z.get('name') or '')
        z_cls = classify_wet_or_drainage_room(z_name)
        is_roof_only = (
            z_cls not in ('balcony', 'terrace')
            and (z.get('isRoof') or str(z.get('kind') or '').strip().lower() == 'roof' or any(tok in z_name for tok in ('屋面', '屋顶', '天沟', '檐口')))
        )
        if is_roof_only:
            continue
        candidates.append((idx, z, z_cls))

    adj = []
    for label, ctr, fl in balcony_rooms:
        nf = _norm_floor_id(fl)
        edges = []
        for c_pos, (_, z, z_cls) in enumerate(candidates):
            nzf = _norm_floor_id(z.get('floor'))
            if nf is not None and nzf is not None and nf != nzf:
                continue
            zb = z.get('bounds')
            if ctr is not None and _valid_bounds(zb):
                if _point_in_bounds(ctr, zb, margin=800.0):
                    edges.append(c_pos)
            elif z_cls in ('balcony', 'terrace') or not str(z.get('name') or '').strip():
                edges.append(c_pos)
        adj.append(edges)

    match_zone = {}

    def _augment(r_idx, visited):
        for c_pos in adj[r_idx]:
            if c_pos in visited:
                continue
            visited.add(c_pos)
            if c_pos not in match_zone or _augment(match_zone[c_pos], visited):
                match_zone[c_pos] = r_idx
                return True
        return False

    matched_rooms = set()
    for r_idx in range(len(balcony_rooms)):
        if _augment(r_idx, set()):
            matched_rooms.add(r_idx)
    return [balcony_rooms[i][0] for i in range(len(balcony_rooms)) if i not in matched_rooms]


def _unmatched_slope_zones(drainage_zones, slope_texts, *, inventory=False):
    """Order-independent 1-to-1 matching of non-exempt slope zones against visible slope labels."""
    normalize_slope = _norm
    if inventory:
        from p0_drainage import normalize as normalize_slope
    req_zones = []
    for z in drainage_zones or ():
        if not isinstance(z, dict) or (z.get('freeDrainage') and (not inventory or not z.get('slope'))):
            continue
        exp = normalize_slope(z.get('slope', ''))
        if exp:
            req_zones.append((z, exp))
    if not req_zones:
        return []
    adj = []
    for z, exp in req_zones:
        zb = z.get('bounds')
        edges = [
            s_idx for s_idx, (s_val, ctr) in enumerate(slope_texts)
            if normalize_slope(s_val) == exp and (not _valid_bounds(zb) or _point_in_bounds(ctr, zb, margin=800.0))
        ]
        adj.append(edges)
    match_slope = {}

    def _augment(z_idx, visited):
        for s_idx in adj[z_idx]:
            if s_idx in visited:
                continue
            visited.add(s_idx)
            if s_idx not in match_slope or _augment(match_slope[s_idx], visited):
                match_slope[s_idx] = z_idx
                return True
        return False

    matched = set()
    for z_idx in range(len(req_zones)):
        if _augment(z_idx, set()):
            matched.add(z_idx)
    return [req_zones[i] for i in range(len(req_zones)) if i not in matched]


def _native_title_underline(row, title):
    """Measure only descendants of this title, below its main text in paper coordinates."""
    if row.get('type') != 'TDbDrawingName' or row.get('visibleForPlot') is False:
        return False
    leaves = [p for p in row.get('parts') or () if p.get('visibleForPlot') is not False]
    text = next((p for p in leaves if p.get('kind') == 'text' and _norm(p.get('value', '')) == title), None)
    if not text or not _valid_bounds(text.get('bounds')):
        return False
    (left, base), (right, top) = [point[:2] for point in text['bounds']]
    height, width = top - base, right - left
    if min(height, width) <= 0:
        return False
    spans = []
    for part in leaves:
        kind = part.get('kind')
        if kind in ('line', 'titleStroke') and _valid_bounds([part.get('a'), part.get('b')]):
            (x0, y0), (x1, y1) = part['a'][:2], part['b'][:2]
            if abs(y1-y0) > 0.08 or abs(x1-x0) <= 0.1:
                continue
            thickness = max(part.get('startWidth', 0), part.get('endWidth', 0))
            low, high = min(y0, y1) - thickness / 2, max(y0, y1) + thickness / 2
        elif kind == 'titleFace':
            vertices = part.get('corners') or ()
            if len(vertices) < 3 or not all(_valid_bounds([v, v]) for v in vertices):
                continue
            x0, x1 = min(v[0] for v in vertices), max(v[0] for v in vertices)
            low, high = min(v[1] for v in vertices), max(v[1] for v in vertices)
            if high <= low or x1 - x0 < 6 * (high-low):
                continue
        else:
            continue
        if 0 <= high-low <= height * 0.35 and base-height*0.6 <= low and high <= base+0.12:
            spans.append((min(x0,x1), max(x0,x1), (low+high)/2))
    # A thick band may be exported as adjacent solid faces. Bridge only plot-precision seams.
    for start, end, level in sorted(spans):
        if start > left + width * 0.1 or end < left:
            continue
        for other_start, other_end, other_y in sorted(spans):
            if abs(other_y-level) <= 0.08 and other_start <= end + 0.08:
                end = max(end, other_end)
        if end >= right - width * 0.1:
            return True
    return False


def clipped_project_frames(model_rows, spec, layout, views, page_height, ink, visible):
    """Flag a printed fragment only. No source edit or viewport resize is authorized here."""
    from shapely.geometry import Polygon, box
    from plotted_caption_heights import project_shape
    sheets = ((spec or {}).get('titleAndArea') or {}).get('sheets') or []
    projects = {str((s.get('titleblockAttributes') or {}).get('工程名称') or '').strip()
                for s in sheets if s.get('layout') == layout}
    if len(projects) != 1 or not next(iter(projects)):
        return []
    project = next(iter(projects))
    names = []
    for r in model_rows:
        if (r.get('type') not in ('AcDbText', 'AcDbMText') or r.get('visibleForPlot') is not False
                or '项目名称' not in (r.get('layer') or '') or not _valid_bounds(r.get('bounds'))):
            continue
        text = ''.join(str(p.get('value') or '') for p in r.get('parts', []) if p.get('kind') == 'text').strip()
        if len(text) >= 2 and text in project:
            a, b = r['bounds']
            names.append((r['handle'], box(*a[:2], *b[:2])))
    if not names:
        return []
    findings = []
    # Printed PDF and view coordinates may differ slightly at the clipping edge.
    tolerance = .15  # paper mm
    for r in model_rows:
        points = r.get('vertices') or []
        if (r.get('type') != 'AcDbPolyline' or not r.get('closed') or len(points) != 4
                or any(r.get('bulges') or []) or not r.get('visibleForPlot') or not r.get('layer')):
            continue
        frame = Polygon([p[:2] for p in points])
        if not frame.is_valid or not frame.area or not frame.equals(frame.envelope):
            continue
        owners = [h for h, bounds in names if frame.contains(bounds)]
        if len(owners) != 1:
            continue
        for view in views:
            layers = [r['layer']]
            region = project_shape(points, view, page_height, layers)
            if region.is_empty or region.area >= frame.area * view['scale']**2 - 1e-7:
                continue
            edge = project_shape(points + [points[0]], view, page_height, layers, closed=False)
            if edge.is_empty or edge.length <= tolerance:
                continue
            # Do not infer a plotted line from an extent, viewport clip, or a different layer.
            matches = [p for p in ink.near(edge,tolerance) if p.layer == r['layer'] and
                       getattr(p,'stroke',False) and not p.shape.is_empty and
                       p.shape.hausdorff_distance(edge) <= tolerance]
            if not matches or not visible.visible(edge.buffer(tolerance),r['layer']):
                continue
            findings.append(dict(layout=layout, check='clipped-project-frame', objects=[r['handle']],
                                 pair=['project_name_frame'], viewports=[view['handle']],
                                 nameHandle=owners[0], visibleLengthMM=round(edge.length,3),
                                 detail='视口截入不打印项目名称的外框，已核对同层实打线段。保留原件，复核视口范围。'))
    return findings
