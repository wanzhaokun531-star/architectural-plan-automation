"""Paper-space interference checking (Schema v2 TDbDimension2 segments, axis lines, PDF ink) and calibrated KD 3-metric audit."""
from collections import defaultdict
import math
from pathlib import Path
import re

from plan_depth_strip_and_titleblock import BOTTOM_STRIP_BLOCKS, _norm, _union_bounds, _valid_bounds
from plan_runtime_identity import digest, read

_PIPE_RE = re.compile(r'^Y([1-9][0-9]*)$')
_SLOPE_RATIO_RE = re.compile(r'^1:([1-9][0-9]*(?:\.[0-9]+)?)$')
_SLOPE_PCT_RE = re.compile(r'^(?:i=)?([0-9]+(?:\.[0-9]+)?)%$', re.I)
_HOLE_RE = re.compile(r'^(?:PD|KD)[1-3]$')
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


def audit_kd_outdoor_interactions(model_rows, *, min_ac_text_clearance_mm=40.0):
    """Calibrated 3-metric audit of KD leaders vs real outdoor AC unit frames (excluding 26+ wall sleeves)."""
    from shapely.geometry import LineString, Polygon

    outdoors = []
    for row in model_rows or ():
        ac_parts = row.get('acParts') or ()
        if not any(p.get('value') == 'AC' for p in ac_parts):
            continue
        frame_part = next((p for p in ac_parts if p.get('kind') == 'frame' and p.get('closed') and p.get('points')), None)
        ac_text_part = next((p for p in ac_parts if p.get('value') == 'AC' and p.get('corners')), None)
        if not frame_part:
            continue
        fpoly = Polygon(frame_part['points'])
        tpoly = Polygon(ac_text_part['corners']) if ac_text_part else None
        outdoors.append({
            'handle': str(row.get('handle') or ''),
            'frame': fpoly,
            'acText': tpoly,
        })

    kd_callouts = []
    for row in model_rows or ():
        if row.get('type') not in ('TDbSymbComposing', 'TDbSymbMultiLeader'):
            continue
        txt_vals = [
            str(p.get('value') or '').strip().upper()
            for p in (row.get('parts') or ())
            if p.get('kind') == 'text' and str(p.get('value') or '').strip()
        ]
        kd_code = next((v for v in txt_vals if v in ('KD1', 'KD2', 'KD3')), None)
        if not kd_code:
            continue
        segs = []
        for p in row.get('parts') or ():
            if p.get('visibleForPlot') is False:
                continue
            if p.get('kind') == 'line' and p.get('a') and p.get('b'):
                ax, ay = float(p['a'][0]), float(p['a'][1])
                bx, by = float(p['b'][0]), float(p['b'][1])
                if math.hypot(bx - ax, by - ay) > 1e-6:
                    segs.append(LineString([(ax, ay), (bx, by)]))
        kd_callouts.append({'handle': str(row.get('handle') or ''), 'code': kd_code, 'segs': segs})

    enters_frame = []
    crosses_ac_text = []
    impairs_readability = []

    for kd in kd_callouts:
        hit_frames = []
        hit_texts = []
        readability_hits = []
        for od in outdoors:
            fpoly, tpoly = od['frame'], od['acText']
            entered = any(
                s.intersects(fpoly) and getattr(s.intersection(fpoly), 'length', 0.0) > 1.0
                for s in kd['segs']
            )
            crossed_txt = bool(tpoly is not None and any(s.intersects(tpoly) for s in kd['segs']))
            min_txt_dist = min((s.distance(tpoly) for s in kd['segs']), default=float('inf')) if tpoly is not None else float('inf')
            if entered:
                hit_frames.append(od['handle'])
            if crossed_txt:
                hit_texts.append(od['handle'])
            # Independent readability criterion: NEVER inferred solely from entering outdoor frame!
            if crossed_txt or min_txt_dist < float(min_ac_text_clearance_mm):
                readability_hits.append({'outdoor': od['handle'], 'crossesText': crossed_txt, 'minTextClearanceMM': round(min_txt_dist, 2)})
        if hit_frames:
            enters_frame.append({'kdHandle': kd['handle'], 'code': kd['code'], 'outdoorHandles': hit_frames})
        if hit_texts:
            crosses_ac_text.append({'kdHandle': kd['handle'], 'code': kd['code'], 'outdoorHandles': hit_texts})
        if readability_hits:
            impairs_readability.append({'kdHandle': kd['handle'], 'code': kd['code'], 'hits': readability_hits})

    total_kd = len(kd_callouts)
    return {
        'realOutdoorUnitCount': len(outdoors),
        'kdCalloutCount': total_kd,
        'kdEntersOutdoorFrame': {
            'count': len(enters_frame),
            'total': total_kd,
            'handles': [e['kdHandle'] for e in enters_frame],
            'details': enters_frame,
        },
        'kdCrossesAcText': {
            'count': len(crosses_ac_text),
            'total': total_kd,
            'handles': [e['kdHandle'] for e in crosses_ac_text],
            'details': crosses_ac_text,
        },
        'kdImpairsReadability': {
            'count': len(impairs_readability),
            'total': total_kd,
            'handles': [e['kdHandle'] for e in impairs_readability],
            'details': impairs_readability,
        },
    }


def _paper_category(value, row, slope_test=_is_slope_text):
    name = _norm(value).upper()
    if _PIPE_RE.fullmatch(name):
        return 'rainwater'
    if _HOLE_RE.fullmatch(name):
        return 'hole_label'
    if slope_test(value,row):
        return 'slope'
    if '砖砌踏步' in name:
        return 'step_note'
    if row.get('type') == 'TDbSymbElevation':
        return 'elevation'
    if row.get('type') == 'TDbSymbArrow':
        return 'step_arrow_text'
    if row.get('type') in ('TDbRectStair', 'TDbMultiStair', 'TDbArcStair') and name in ('上', '下'):
        return 'stair_direction'
    if row.get('layer') == 'A-房间名称' and row.get('type') in ('TDbText', 'AcDbText', 'AcDbMText', 'TDbRoomName'):
        return 'room_name'
    if row.get('type') in ('TDbOpening','TDbCornerWin') and value == row.get('openingLabel'):
        return 'opening'
    return None


def _paper_objects(rows, paper_space=False, slope_test=_is_slope_text):
    from plotted_caption_heights import box_points
    for row in rows:
        if row.get('visibleForPlot') is False:
            continue
        handle, layer = row.get('handle',''), row.get('layer','')
        bname = str(row.get('blockName') or '')
        if paper_space and (bname in BOTTOM_STRIP_BLOCKS or bname.upper().startswith('PLAN_DEPTH_STRIP')):
            continue
        # Native Schema v2 TDbDimension2 per-segment text boxes & segment lines (P0-5)
        if not paper_space and row.get('type') == 'TDbDimension2' and row.get('dimensionSegments'):
            for seg in row.get('dimensionSegments') or ():
                sidx = seg.get('segIndex', 0)
                seg_id = f'{handle}#{sidx}'
                for tp in seg.get('textParts') or ():
                    if tp.get('visibleForPlot') is False:
                        continue
                    val = str(tp.get('value') or '').strip()
                    if not val:
                        continue
                    corners = tp.get('corners') or (box_points(tp['bounds']) if _valid_bounds(tp.get('bounds')) else None)
                    if not corners:
                        continue
                    t_layers = (layer, *tp.get('layerPath', [tp.get('layer') or layer]))
                    yield ('dim_segment_text', seg_id, val, t_layers, corners, True)
                for lp in seg.get('lineParts') or ():
                    if lp.get('visibleForPlot') is False or not lp.get('a') or not lp.get('b'):
                        continue
                    ax, ay = float(lp['a'][0]), float(lp['a'][1])
                    bx, by = float(lp['b'][0]), float(lp['b'][1])
                    if math.hypot(bx - ax, by - ay) > 1e-6:
                        l_layers = (layer, *lp.get('layerPath', [lp.get('layer') or layer]))
                        yield ('dim_segment_line', seg_id, f'{handle}尺寸线', l_layers, [[ax, ay], [bx, by]], False)
        # Native axis lines (A-DOTE) for detecting foreign axis lines cutting across dimension numbers (e.g. Roof 3700 / axis 8)
        if not paper_space and layer == 'A-DOTE' and row.get('type') in ('AcDbLine', 'AcDbPolyline'):
            verts = row.get('vertices') or ()
            if len(verts) >= 2:
                for p0, p1 in zip(verts, verts[1:]):
                    if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 1e-6:
                        yield ('axis_line', handle, '轴线', (layer,), [[p0[0], p0[1]], [p1[0], p1[1]]], False)
        leaves = [p for p in row.get('parts',()) if p.get('kind')=='text' and p.get('visibleForPlot') is not False and p.get('value')]
        native_area = False
        if paper_space and row.get('type')=='TDbText' and any('面积' in str(p['value']) for p in leaves):
            from native_title import area_ok
            native_area = area_ok(row)
        classified = False
        callout_labels = []
        for leaf in leaves:
            val = leaf['value']
            cat = _paper_category(val,row,slope_test)
            if cat:
                callout_labels.append(str(val).strip())
            if cat or (paper_space and row.get('type') in ('AcDbText','AcDbMText','TDbText','TDbDrawingName')):
                corners = leaf.get('corners')
                kind = 'native_area_text' if native_area else (cat or 'paper_text')
                if not corners and leaf.get('sourceKind')=='mtext':
                    if not _valid_bounds(leaf.get('bounds')):
                        raise ValueError(f'多行文字 {handle} {val} 缺少可定位的实际边界')
                    kind = 'unverified_mtext'
                if not corners and not _valid_bounds(leaf.get('bounds')):
                    continue
                yield (kind,handle,val,(layer,*leaf.get('layerPath',[leaf.get('layer','')])),
                       corners or box_points(leaf['bounds']),True)
                classified = True
        # Elevation symbol triangle lines (excluded against own elevation text, checked against foreign dim/text!)
        if not paper_space and row.get('type') == 'TDbSymbElevation':
            for part in row.get('parts', ()):
                if part.get('visibleForPlot') is False:
                    continue
                if part.get('kind') == 'line' and part.get('a') and part.get('b'):
                    ax, ay = float(part['a'][0]), float(part['a'][1])
                    bx, by = float(part['b'][0]), float(part['b'][1])
                    if math.hypot(bx - ax, by - ay) > 1e-6:
                        part_layers = (layer, *part.get('layerPath', [part.get('layer', '')]))
                        yield ('elevation_line', handle, '标高三角线', part_layers, [[ax, ay], [bx, by]], False)
        # Some TCH callouts store the prefix and number as separate text leaves.
        if not classified and len(leaves)>1:
            val = ''.join(t['value'] for t in leaves)
            cat = _paper_category(val,row,slope_test)
            if cat:
                callout_labels.append(str(val).strip())
                bounds = _union_bounds([t['bounds'] for t in leaves])
                yield (cat,handle,val,(layer,),box_points(bounds),True)
                classified = True
        if row.get('type') in ('TDbRectStair', 'TDbMultiStair', 'TDbArcStair'):
            # Flights and railings are not annotation leaders.
            continue
        if row.get('type') in ('TDbSymbComposing', 'TDbSymbMultiLeader') or (classified and callout_labels):
            callout_name = callout_labels[0] if callout_labels else ''.join(
                str(t.get('value') or '').strip() for t in leaves
            ) or row.get('type', '引注')
            for part in row.get('parts', ()):
                if part.get('visibleForPlot') is False:
                    continue
                part_layers = (layer, *part.get('layerPath', [part.get('layer', '')]))
                if part.get('kind') == 'line' and part.get('a') and part.get('b'):
                    ax, ay = part['a'][0], part['a'][1]
                    bx, by = part['b'][0], part['b'][1]
                    if math.hypot(bx - ax, by - ay) > 1e-6:
                        yield ('callout_leader', handle, f'{callout_name}引线', part_layers,
                               [[ax, ay], [bx, by]], False)
                elif part.get('kind') in ('polyline', 'leader') and len(part.get('points') or ()) >= 2:
                    pts = [[pt[0], pt[1]] for pt in part['points']]
                    yield ('callout_leader', handle, f'{callout_name}引线', part_layers, pts, False)
        if row.get('type')=='TDbColumn' and _valid_bounds(row.get('bounds')):
            coords = row.get('vertices') or box_points(row['bounds'])
            yield ('column',handle,'柱',(layer,),coords,True)
        ac_parts=row.get('acParts',())
        name=re.sub(r'^(?:\$\d+\$)+','',row.get('blockName',''))
        if not any(p.get('value')=='AC' for p in ac_parts) and name not in ('低位空调机','高位空调机','FGGG'):
            continue
        for part in ac_parts:
            if part.get('visibleForPlot') is False:
                continue
            layers = (layer,*part.get('layerPath',[part.get('layer','')]))
            if part.get('kind')=='frame' and part.get('closed') and part.get('points'):
                pts = part['points']
                yield ('outdoor_frame',handle,'外机框',layers,pts,True)
            if part.get('value')=='AC' and part.get('corners'):
                yield ('ac_label',handle,'AC',layers,part['corners'],True)


def _sheet_clearance(layout, projected, clearance, ink, visible_ink, dimension_ink=None):
    from shapely.strtree import STRtree
    from shapely.ops import unary_union
    collisions = []
    shapes = [s for _,_,s in projected]
    tree = STRtree(shapes)
    solid = {'outdoor_frame','column'}
    line_kinds = {'callout_leader', 'dim_segment_line', 'axis_line', 'elevation_line'}
    non_text = solid | line_kinds
    # Auxiliary text kinds checked for collisions & foreign-layer ink without requiring synthetic PDF SHX glyphs
    aux_text_kinds = {'dim_segment_text', 'room_name', 'step_arrow_text'}
    seen_leader_hits = set()
    # Map each dim_segment_text (handle#segIndex, view) to its own projected segment lines so own dim line/ticks never false-positive
    own_dim_lines = defaultdict(list)
    for it, vw, shp in projected:
        if it[0] == 'dim_segment_line':
            own_dim_lines[(it[1], vw)].append(shp)

    def record(a,b,description,views,bounds_shape=None):
        ref = bounds_shape if bounds_shape is not None else shape
        collisions.append(dict(layout=layout,pair=[a[0],b[0]],objects=[a[1],b[1]],
                               values=[a[2],b[2]],viewports=views,
                               paperBoundsMM=[round(v,4) for v in ref.bounds],detail=description))
    for i,(item,view,shape) in enumerate(projected):
        for j in tree.query(shape.buffer(max(clearance,.001)).envelope):
            if j <= i:
                continue
            other, other_view, other_shape = projected[j]
            same_object=(item[1],view)==(other[1],other_view)
            same_symbol=same_object and ({item[0],other[0]}=={'outdoor_frame','ac_label'} or
                                         (item[0]==other[0] and item[0] in ('elevation','outdoor_frame','native_area_text')))
            if same_symbol or item[0]==other[0]=='column':
                continue
            # Line-vs-line or line-vs-solid: skip (only line-vs-text is a text interference)
            if item[0] in line_kinds and other[0] in line_kinds:
                continue
            if item[0] in line_kinds or other[0] in line_kinds:
                line_item, line_view, line_shape = (item, view, shape) if item[0] in line_kinds else (other, other_view, other_shape)
                text_item, text_view, text_shape = (other, other_view, other_shape) if item[0] in line_kinds else (item, view, shape)
                if text_item[0] in solid:
                    continue
                # Exclude an object's OWN lines: own callout leader, own dim segment line/tick, own elevation triangle!
                if same_object:
                    continue
                # dim_segment_line is retained in own_dim_lines to whitelist own dimension strokes during PDF ink checks,
                # not as a synthetic geometric obstacle (TArch shortens/suppresses outer extension lines when plotting;
                # real plotted foreign PUB_DIM / A-AXIS lines are already caught directly by PDF printed_ink).
                if line_item[0] == 'dim_segment_line':
                    continue
                if line_item[0] in ('axis_line', 'elevation_line'):
                    if line_item[0] == 'axis_line' and text_item[0] not in ('dim_segment_text', 'opening', 'elevation', 'step_arrow_text', 'stair_direction'):
                        continue
                    inner = text_shape.buffer(-0.08)
                    inter = line_shape.intersection(inner) if not inner.is_empty else line_shape.intersection(text_shape)
                    if not inter.is_empty and getattr(inter, 'length', 0.0) > 0.25:
                        hit_key = (line_item[0], line_item[1], line_view, text_item[1], text_view, text_item[0])
                        if hit_key not in seen_leader_hits:
                            seen_leader_hits.add(hit_key)
                            record(line_item, text_item,
                                   f'{layout} 线穿文字：{line_item[2]}({line_item[1]}) 穿过 {text_item[2]}({text_item[1]})',
                                   [line_view, text_view], bounds_shape=text_shape)
                            if line_item[0]=='axis_line' and text_item[0]=='opening':
                                collisions[-1]['axisXMM']=line_shape.bounds[0]
                    continue
                # callout_leader vs text
                hit_key = (line_item[1], line_view, text_item[1], text_view, text_item[0])
                if hit_key in seen_leader_hits:
                    continue
                inter = line_shape.intersection(text_shape)
                inner = text_shape.buffer(-0.02)
                if not inter.is_empty and (getattr(inter, 'length', 0.0) > 0.05 or (not inner.is_empty and line_shape.intersects(inner))):
                    seen_leader_hits.add(hit_key)
                    tag = '门窗编号' if text_item[0] == 'opening' else '文字标注'
                    record(line_item, text_item,
                           f'{layout} 引线穿过{tag}：{line_item[2]}({line_item[1]}) 穿过 {text_item[2]}({text_item[1]})',
                           [line_view, text_view], bounds_shape=text_shape)
                continue
            # Text/solid vs text/solid: dim_segment_text uses strict intersection (0 mm overlap) so clean adjacent multi-tier Roof chains don't false-positive on 1 mm margin
            eff_clearance = 0.0 if ('dim_segment_text' in (item[0], other[0]) and 'dim_segment_text' in (item[0], other[0])) else (0.0 if (aux_text_kinds & {item[0], other[0]}) else clearance)
            if eff_clearance <= 0.0:
                hit = shape.intersects(other_shape) and shape.intersection(other_shape).area > 0.02
            else:
                hit = shape.intersects(other_shape) or shape.distance(other_shape) < eff_clearance - 1e-7
            if hit:
                record(item,other,f'{layout} 纸面标注碰撞或净距不足 {eff_clearance:g} mm：'
                       f'{item[2]}({item[1]}) 与 {other[2]}({other[1]})',[view,other_view])
        if item[0] in non_text or item[0] == 'step_arrow_text':
            continue
        inside = shape.buffer(-.06)
        if inside.is_empty:
            continue
        own = {re.sub(r'^(?:\$\d+\$)+','',s).casefold() for s in item[3] if s}
        if item[0] == 'room_name':
            # The space between two characters, including furniture passing through it,
            # is not a glyph collision. Require local strokes from the room-name layer.
            candidates = list(ink.near(shape, .65))
            search = shape.buffer(.65)
            own_strokes = [s for s in candidates if re.sub(r'^(?:\$\d+\$)+','',s.layer).casefold() in own
                           and getattr(s, 'drawing', {}).get('type') == 's' and search.covers(s.shape)]
            if not own_strokes:
                record(item,('unverified_ink','PDF','房名字形归属待核'),
                       f'{layout} {item[2]}({item[1]}) 未识别到原生房名图层的实打字形',[view])
                continue
            # Form the visible width of the actual plotted glyphs (plotter widths are points).
            from plan_pdf_ink import MM_PER_POINT
            letter_ink = unary_union([s.shape.buffer(max(.012, float(s.drawing.get('width') or 0)
                                                         * MM_PER_POINT / 2)) for s in own_strokes])
            if not visible_ink.has_ink(letter_ink.buffer(.04)):
                record(item,('unverified_ink','PDF','房名未显墨'),f'{layout} {item[2]}({item[1]}) 房名未显墨',[view])
            seen_layers = set()
            for stroke in candidates:
                if stroke in own_strokes or stroke.layer in seen_layers:
                    continue
                drawing = getattr(stroke, 'drawing', {})
                width = max(.012, float(drawing.get('width') or 0) * MM_PER_POINT / 2)
                if stroke.shape.distance(letter_ink) > width:
                    continue
                overlap = stroke.shape.buffer(width + .09).intersection(letter_ink.buffer(.09))
                if not stroke.layer:
                    if visible_ink.unassigned_ink(overlap):
                        record(item,('unverified_ink','PDF','未知层'),f'{layout} {item[2]} 房名字形附近有未归层墨迹',[view])
                        seen_layers.add(stroke.layer)
                    continue
                if visible_ink.visible(overlap, stroke.layer):
                    seen_layers.add(stroke.layer)
                    record(item,('printed_ink',stroke.layer,stroke.layer),
                           f'{layout} {item[2]}({item[1]}) 房名实打字形与 {stroke.layer} 墨迹相交',[view])
                    collisions[-1]['pdfPaintSequence'] = drawing.get('seqno',getattr(stroke,'seqno',None))
            for mark in candidates:
                if visible_ink.covered_strokes(mark,own_strokes,shape):
                    record(item,('occluded_ink','PDF','遮挡'),f'{layout} {item[2]} 的房名被后绘填充遮挡',[view])
                    break
            for xref, overlap in ink.images_near(letter_ink):
                if visible_ink.image_ink(overlap, xref):
                    record(item,('printed_image','PDF',str(xref)),f'{layout} {item[2]} 房名字形与可见图像重叠',[view])
                    break
            continue
        numeric = item[0] == 'dim_segment_text'
        candidates = list(ink.near(shape, .65)) if numeric else list(ink.near(inside))
        matched = dimension_ink.identify(item[2], shape, candidates, own) if numeric and dimension_ink is not None else ()
        actual_digits = None
        if numeric:
            if matched:
                actual_digits = unary_union([s.shape for s in matched])
                inside = inside.union(actual_digits.buffer(.045))
            else:
                record(item,('unverified_ink','PDF','数字字形归属待核'),
                       f'{layout} {item[2]}({item[1]}) 原生字框与实打数字字形未能唯一对应',[view])
        def matches_ink(stroke):
            group = re.sub(r'^(?:\$\d+\$)+','',stroke.layer).casefold()
            return ((group in own or (not group and view=='PaperSpace'
                                      and getattr(stroke,'character', '') and stroke.character in item[2]))
                    and stroke.shape.intersects(inside))
        glyphs = matched if numeric else [stroke for stroke in candidates if matches_ink(stroke)]
        if not glyphs and view == 'PaperSpace':
            glyphs = visible_ink.paper_shx_strokes(shape, item[2], item[3], candidates)
        if numeric and matched and not visible_ink.has_ink(actual_digits.buffer(.07)):
            record(item,('unverified_ink','PDF','数字未显墨'),
                   f'{layout} {item[2]}({item[1]}) 对应数字未在实打合成图辨识',[view])
        if item[0] not in aux_text_kinds and (not glyphs or not visible_ink.has_ink(inside)):
            record(item,('unverified_ink','PDF','文字墨迹'),
                   f'{layout} {item[2]}({item[1]}) 无法在对应图层的 PDF 笔画中辨识',[view])
        foreign = {}
        unresolved = False
        my_seg_lines = own_dim_lines.get((item[1], view), ()) if item[0] == 'dim_segment_text' else ()
        for stroke in candidates:
            if stroke in matched:
                continue
            normalized = re.sub(r'^(?:\$\d+\$)+','',stroke.layer).casefold()
            if item[0]=='ac_label' and normalized in own:
                # The unit's own diagonal is part of its symbol. Other units are
                # compared above using their independently projected frame and label.
                continue
            # Exclude a dim_segment_text's own dimension line and short tick strokes
            if (my_seg_lines and any(sl.buffer(0.15).covers(stroke.shape) for sl in my_seg_lines)
                    and (actual_digits is None or actual_digits.distance(stroke.shape) > .045)):
                continue
            if not normalized:
                if (view == 'PaperSpace' and getattr(stroke,'character', '') and stroke.character in item[2]
                        and shape.buffer(.2).covers(stroke.shape)):
                    continue
                overlap = inside.intersection(stroke.shape.buffer(.04))
                if not overlap.is_empty and visible_ink.unassigned_ink(overlap):
                    unresolved = True
                continue
            if numeric and not matched and normalized in own and shape.buffer(.65).covers(stroke.shape):
                # Its numeric ownership is already explicitly unverified. A compact
                # same-layer stroke alone does not prove an additional obstruction.
                continue
            if normalized in own and not numeric:
                # A native glyph may use the same plotted layer as its parent.
                if shape.buffer(.2).covers(stroke.shape) or stroke.shape.intersection(inside).length < .25:
                    continue
            if stroke.layer in foreign or not stroke.shape.intersects(inside):
                continue
            if visible_ink.visible(inside.intersection(stroke.shape.buffer(.04)),stroke.layer):
                foreign[stroke.layer] = getattr(stroke, 'drawing', {}).get('seqno', getattr(stroke, 'seqno', None))
        if any(visible_ink.covered_strokes(mark,glyphs,inside) for mark in candidates):
            record(item,('occluded_ink','PDF','遮挡'),f'{layout} {item[2]}({item[1]}) 的实打笔画被后绘填充遮住',[view])
        for xref, overlap in ink.images_near(inside):
            if visible_ink.image_ink(overlap, xref):
                caption = f'图像 {xref}' if xref else '内嵌图像（归属未核）'
                record(item,('printed_image','PDF',caption),
                       f'{layout} {item[2]}({item[1]}) 字框与实际打印的{caption}墨迹重合',[view])
                break
        if unresolved:
            record(item,('unverified_ink','PDF','未知层'),
                   f'{layout} {item[2]}({item[1]}) 字框内存在无法归属的 PDF 笔画',[view])
        for layer in sorted(foreign):
            record(item,('printed_ink',layer,layer),
                   f'{layout} {item[2]}({item[1]}) 字框内有实际打印的 {layer} 笔画',[view])
            collisions[-1]['pdfPaintSequence'] = foreign[layer]
    return collisions


def shared_axis_labels(views, rows, sheets):
    """Report the same complete native grid bubble in two distinct floor layouts."""
    from plotted_caption_heights import project_shape
    from collections import defaultdict
    labels = defaultdict(list)
    for s in sheets:
        name = s.get('layout')
        if not name or not s.get('drawingTitle') or name not in views:
            continue
        active = [v for v in views[name] if not v.get('paperSpace') and v.get('on')]
        if len(active)!=1 or active[0].get('twist') or active[0].get('nonRectClip'):
            continue
        view=active[0]
        if view.get('scale')!=.01:
            continue
        for row in rows:
            if row.get('type')!='TDbAxisLabelSet' or row.get('visibleForPlot') is False:
                continue
            for part in row.get('parts',()):
                if part.get('kind')!='text' or not part.get('bounds') or part.get('visibleForPlot') is False:
                    continue
                (x,y),(xx,yy)=[p[:2] for p in part['bounds']]
                shape=project_shape([(x,y),(xx,y),(xx,yy),(x,yy)],view,420,
                                    part.get('layerPath') or [row['layer']],closed=True)
                if shape.area>0 and shape.area >= .99*abs((xx-x)*(yy-y))*.0001:
                    labels[row['handle']].append((name,s['drawingTitle']))
                    break
    groups=defaultdict(list)
    for h,owners in labels.items():
        if len({title for _,title in owners})>1:
            groups[tuple(sorted({layout for layout,_ in owners}))].append(h)
    return [dict(layout=names[0],objects=handles,pair=['shared_axis_labels'],
                 detail='、'.join(names)+' 重复显示同一组模型轴号，核查相邻楼层视口及底栏')
            for names,handles in groups.items()]


def verify_axis_ink(hits, paths):
    """Match a single model axis to one physical stroke. Keep any unproven hit."""
    import re
    mm=25.4/72
    for a in hits:
        if a.get('pair')!=['axis_line','opening'] or len(set(a['viewports']))!=1:
            continue
        h=a['objects'][1]
        value=a['values'][1]
        if not re.fullmatch(r'[A-Z]+[0-9]{4}',value):
            continue
        group=[v for v in hits if h in v['objects'] and v['paperBoundsMM']==a['paperBoundsMM']
               and v.get('layout')==a['layout'] and set(v['viewports'])==set(a['viewports'])]
        peers=[v for v in group if v['pair']==['opening','printed_ink'] and
               v['objects']==[h,'A-DOTE'] and v['values'][0]==value]
        if len(group)!=2 or len(peers)!=1:
            continue
        peer=peers[0]
        x,y,X,Y=a['paperBoundsMM']
        if not 2.4<Y-y<2.6:
            continue
        def rect(o):
            return tuple(p*mm for p in o['rect'])
        def nearby(o):
            l,b,r,t=rect(o)
            return l<=X and r>=x and b<=Y and t>=y
        marks=[o for o in paths if nearby(o) and o.get('layer') in ('A-DOTE','A-WINDOW')]
        axes=[o for o in marks if o['layer']=='A-DOTE']
        if len(axes)!=1 or axes[0].get('seqno')!=peer.get('pdfPaintSequence'):
            continue
        axis=axes[0]
        if (any(o.get('type')!='s' or not o.get('width') or o['width']*mm>.13 or
                o.get('stroke_opacity')!=1 for o in marks) or len(axis['items'])!=1
                or axis['items'][0][0]!='l'):
            continue
        z,lo,Z,hi=rect(axis)
        if abs(z-Z)>.001 or not lo<y<Y<hi or not x<z<X or abs(z-a['axisXMM'])>.08:
            continue
        glyphs=sorted([o for o in marks if o['layer']=='A-WINDOW'],key=lambda o:rect(o)[0])
        if len(glyphs)!=len(value):
            continue
        edges=[rect(o) for o in glyphs]
        if (abs(edges[0][0]-x)>.1 or abs(edges[-1][2]-X)>.1
                or any(abs(b-y)>.1 or abs(t-Y)>.1 or r<=l for l,b,r,t in edges)
                or any(b[0]<=a0[2] for a0,b in zip(edges,edges[1:]))):
            continue
        gaps=[max(l-z,z-r)-mm*(o['width']+axis['width'])/2 for o,(l,_,r,_) in zip(glyphs,edges)]
        # Link repeated observations even when actual ink touches. Keep that failure.
        a['sameStroke']=peer['pdfPaintSequence']
        peer['sameStroke']=peer['pdfPaintSequence']
        if min(gaps)>.1:
            a['inkGapMM']=[round(v,4) for v in gaps]
            a['glyphPaintSequences']=[o['seqno'] for o in glyphs]


def resolve_axis_hits(collisions,review):
    keep=set(range(len(collisions)))
    for g in review['locations']:
        ids=g['collisionIndices']
        if len(ids)!=2:
            continue
        a,b=sorted(ids,key=lambda i:collisions[i]['pair']!=['axis_line','opening'])
        first,second=collisions[a],collisions[b]
        if first.get('sameStroke') is None or first['sameStroke']!=second.get('sameStroke'):
            continue
        keep.remove(b)
        g['disposition']='同一轴线的模型与印迹记录合并，保留核查'
        if first.get('inkGapMM') and g['sheetSHA256']:
            keep.remove(a)
            g.update(grade=3,disposition='允许保留，细轴线位于相邻字符之间，扣除双侧半线宽后无墨迹接触',
                     evidence=dict(axis=first['sameStroke'],glyphs=first['glyphPaintSequences'],
                                   gapMM=first['inkGapMM'],minMM=min(first['inkGapMM'])))
    review['activeIndices']=sorted(keep)
    return [collisions[i] for i in sorted(keep)]


def readability_review(collisions, drawing_sha, layouts, products, views):
    """Index original text alerts for an at-scale review. Never infer readability
    from layer names or bounding boxes, or change the automated print decision.
    """
    master = Path(__file__).resolve().parents[1]/'assets/plan-policy/all-plan-rules.json'
    policy = read(master)['paperReadabilityPolicy']
    groups = {}
    ungrouped = []
    order = ('elevation','dim_segment_text','opening','room_name','stair_direction',
             'ac_label','hole_label','rainwater','paper_text','native_area_text',
             'step_note','step_arrow_text','slope')
    pages = {name: products.get(f'sheet-{index}.pdf') for index,name in enumerate(layouts,1)}
    for index, alarm in enumerate(collisions):
        pair = alarm.get('pair') or []
        objects = alarm.get('objects') or []
        kind = next((name for name in order if name in pair), None)
        bounds = alarm.get('paperBoundsMM')
        layout = alarm.get('layout')
        if (not kind or layout not in pages or len(objects)!=len(pair) or
                not bounds or len(bounds)!=4 or not objects[pair.index(kind)]):
            ungrouped.append(index)
            continue
        slot = pair.index(kind)
        handle = objects[slot]
        value = (alarm.get('values') or [])[slot] if len(alarm.get('values') or [])>slot else None
        # The same handle can be visible through multiple viewports. Different
        # occurrences of the same block or text on the sheet remain distinct.
        key = (layout, handle, kind, value, tuple(bounds))
        if key not in groups:
            viewport_ids = list(dict.fromkeys(alarm.get('viewports',[])))
            scales = {vp['handle']:vp['scale'] for vp in views.get(layout,[])
                      if vp.get('handle') in viewport_ids and not vp.get('paperSpace')}
            groups[key] = dict(layout=layout, object=handle, kind=kind, value=value,
                               paperBoundsMM=bounds, scaleByViewport=scales,
                               sheetSHA256=pages[layout], collisionIndices=[],
                               grade=None, evidence=None, disposition=None)
        groups[key]['collisionIndices'].append(index)
    return dict(rule='L06', masterSHA256=digest(master), drawingSHA256=drawing_sha,
                policy=policy, rawCount=len(collisions), locations=list(groups.values()),
                otherCollisionIndices=ungrouped, scope='construction-depth-print',
                instruction='按实际比例逐处核同版实打，合看空调等专项。未分级的记录保留待核，原始结论不变。')


def check_print_collisions(plots_dir, drawing, model_rows, depth_spec=None, *, heater_evidence=None, local_layouts=None, earlier=None):
    """Compare visible objects from the entire sheet with each other and with printed ink."""
    import pymupdf
    from shapely.geometry import Polygon, LineString, box
    from plotted_caption_heights import MM_PER_POINT, active_views, project_shape
    from plan_pdf_ink import PaperInk, VisibleObstacleInk
    slope_test = _is_slope_text
    if 'drainageInventory' in (depth_spec or {}):
        from p0_drainage import _is_slope_text as slope_test

    plots = Path(plots_dir)
    receipt = read(plots / 'result.json')
    drawing_sha = digest(drawing)
    if receipt.get('sourceSHA256') != drawing_sha:
        raise ValueError('施工图深度实打检查与最终 DWG 指纹不符')
    layouts = receipt.get('layouts')
    if not isinstance(layouts, list) or not layouts or len(set(layouts)) != len(layouts):
        raise ValueError('纸面防撞实打图幅缺失或重复')
    products = receipt.get('products', {})
    for name in ('model.jsonl','viewports.json','paper.json'):
        if not products.get(name) or digest(plots/name)!=products[name]:
            raise ValueError('纸面防撞实打读回指纹不符 '+name)
    views, paper = read(plots/'viewports.json'),read(plots/'paper.json')
    import json
    measured_model = [json.loads(line) for line in (plots/'model.jsonl').read_text('utf-8-sig').splitlines()]
    if measured_model != list(model_rows):
        raise ValueError("纸面防撞模型对象与本次实打读回不符")
    items = None
    clearance = float((depth_spec or {}).get('minClearanceMM',1.0))
    if not math.isfinite(clearance) or clearance<0:
        raise ValueError('纸面净距无效')
    from plan_dimension_ink import DimensionInk
    dimension_ink = DimensionInk((receipt.get('resources') or {}).get('simplex.shx'))
    from plan_physical_paper import print_heaters, heater_ink
    collisions, counts = [], {}
    if not local_layouts:
        collisions.extend(shared_axis_labels(views, measured_model,
            ((depth_spec or {}).get('titleAndArea') or {}).get('sheets') or []))
    stair_letters = []
    from dimension_readback import print_gaps
    gaps = print_gaps(measured_model, earlier)
    unverified = bool(gaps)
    try:
        heaters, heater_scope = print_heaters(measured_model, depth_spec, heater_evidence, views, layouts, local_layouts)
    except ValueError as exc:
        heater_scope = 'failed'
        heaters = []
        unverified = True
        collisions.append(dict(layout=layouts[0], objects=[], pair=[], detail=str(exc)))
    unseen_heaters = {frame["handle"] for frame, _, _ in heaters}
    for index,layout in enumerate(layouts,1):
        for gap in gaps:
            collisions.append(dict(layout=layout, objects=[gap['object']], pair=['dimension-readback'],
                                   check=gap['check'], detail=gap['detail']))
        pdf = plots/f'sheet-{index}.pdf'
        if digest(pdf) != products.get(pdf.name):
            raise ValueError(f'{layout} 纸面防撞 PDF 指纹不符')
        with pymupdf.open(pdf) as doc:
            try:
                if len(doc)!=1 or layout not in paper:
                    raise ValueError(f'{layout} 实打页数或布局读回不符')
                if items is None:
                    items = list(_paper_objects(measured_model,slope_test=slope_test))
                page = doc[0]
                page_h = page.rect.height*MM_PER_POINT
                enabled = active_views(views,layout,page.rect.width*MM_PER_POINT)
                from plan_detail_checks import printed_extensions
                for h,measured in printed_extensions(page,enabled,measured_model):
                    if measured is None or measured>515:
                        detail="未定位实打界线" if measured is None else f"实打界线 {measured:.0f} mm 超过 500 mm"
                        collisions.append(dict(layout=layout,objects=[h],pair=['local_extension'],detail=detail))
                from plan_construction_depth import check_view_content
                from plan_depth_strip_and_titleblock import _is_bottom_strip, _norm, check_bottom_strip_placement
                for detail in check_view_content(measured_model,depth_spec or {},layout,enabled,page_h):
                    collisions.append(dict(layout=layout,objects=[],pair=['layout_content'],detail=detail))
                req_secs_norm = [_norm(s) for s in ((depth_spec or {}).get('bottomStrip') or {}).get('requiredSections') or ('平面图例', '房间楼面标高表', '图纸说明') if _norm(s)]
                main_vp_box = None
                for vp in enabled:
                    if isinstance(vp, dict) and vp.get('paper') and vp.get('width') and vp.get('height'):
                        cx, cy = float(vp['paper'][0]), float(vp['paper'][1])
                        vw, vh = float(vp['width']), float(vp['height'])
                        main_vp_box = [cx - vw * 0.5, cy - vh * 0.5, cx + vw * 0.5, cy + vh * 0.5]
                        break
                tb_sheet_box = None
                for blk in paper[layout].get('blocks', ()):
                    bn = str(blk.get('blockName') or '').upper()
                    if 'TITLEBLOCK' in bn or '图框' in bn or '图签' in bn:
                        tb_sheet_box = blk.get('bounds')
                        if tb_sheet_box:
                            break
                for blk in paper[layout].get('blocks', ()):
                    btexts = blk.get('texts') or blk.get('blockTexts') or ()
                    if _is_bottom_strip(btexts, blk.get('blockName', ''), req_secs_norm):
                        for p_iss in check_bottom_strip_placement(
                            blk.get('bounds'),
                            main_vp_box,
                            sheet_bounds=tb_sheet_box,
                            layout=layout,
                            block_name=blk.get('blockName') or blk.get('handle') or '底栏',
                        ):
                            collisions.append(dict(
                                layout=layout,
                                objects=[blk.get('blockName') or blk.get('handle') or '底栏'],
                                pair=['strip_placement'],
                                check=p_iss['check'],
                                detail=p_iss['detail'],
                            ))
                ink = PaperInk(page)
                if not ink.paths:
                    raise ValueError('PDF 未提供可核实的实打矢量墨迹')
                projected = []
                for view in enabled:
                    for item in items:
                        _,_,_,layers,coords,closed = item
                        shape = project_shape(coords,view,page_h,layers,closed=closed)
                        if shape.area>1e-9 or (not closed and shape.length>1e-9):
                            projected.append((item,view['handle'],shape))
                for item in _paper_objects(paper[layout]['texts']+paper[layout]['blocks'],True,slope_test):
                    pts = [(x,page_h-y) for x,y in item[4]]
                    shape = Polygon(pts) if item[5] else LineString(pts)
                    shape = shape.intersection(box(0,0,page.rect.width*MM_PER_POINT,page_h))
                    if not shape.is_empty:
                        projected.append((item,'PaperSpace',shape))
                for item,view,_ in projected:
                    if item[0]=='unverified_mtext':
                        raise ValueError(f'{layout} {view} 多行文字 {item[1]} {item[2]} 实际四角未核')
                visible = VisibleObstacleInk(pdf,page)
                try:
                    hits = _sheet_clearance(layout,projected,clearance,ink,visible,dimension_ink)
                    if any('axisXMM' in v for v in hits):
                        verify_axis_ink(hits,page.get_drawings())
                    for item, view, _shape in projected:
                        if item[0] != 'stair_direction':
                            continue
                        related = []
                        for index_in_report, hit in enumerate(hits, len(collisions)):
                            if view not in hit['viewports']:
                                continue
                            if any(kind == item[0] and obj == item[1] and value == item[2]
                                   for kind,obj,value in zip(hit['pair'], hit['objects'], hit['values'])):
                                related.append(index_in_report)
                        stair_letters.append(dict(layout=layout,view=view,handle=item[1],
                                                  direction=item[2],collisionIndices=related,
                                                  conflicts=[hits[i-len(collisions)]['objects'] for i in related]))
                    collisions.extend(hits)
                    from plan_depth_titles import clipped_project_frames
                    collisions.extend(clipped_project_frames(
                        measured_model, depth_spec, layout, enabled, page_h, ink, visible))
                    unseen_heaters.difference_update(heater_ink(heaters, enabled, page_h, ink, visible))
                finally:
                    visible.close()
                ta_cfg = (depth_spec or {}).get('titleAndArea') or {}
                exp_title_h = float(ta_cfg.get('titleHeightMM', 5.0))
                exp_scale_h = float(ta_cfg.get('scaleHeightMM', 3.5))
                from native_title import heights,uses_native_group
                native_group=any(sh.get('layout')==layout and uses_native_group(sh) for sh in ta_cfg.get('sheets',()))
                if native_group:
                    exp_title_h,exp_scale_h,_=heights()
                for t_row in paper[layout]['texts']:
                    if t_row.get('type') != 'TDbDrawingName' or not t_row.get('parts'):
                        continue
                    t_leaves = [p for p in t_row.get('parts', ()) if p.get('kind') == 'text' and p.get('visibleForPlot') is not False and str(p.get('value') or '').strip()]
                    if not t_leaves:
                        continue
                    h_tol = 0.35
                    scale_leaves = [p for p in t_leaves if re.search(r'\b1\s*[:：]\s*\d+\b', str(p.get('value', '')))]
                    title_leaves = [p for p in t_leaves if p not in scale_leaves]
                    def _leaf_height(lf):
                        from native_title import nominal_title_height
                        if lf.get('style')=='-宋体':
                            return nominal_title_height(t_row,lf) or 0.0
                        if isinstance(lf.get('height'), (int, float)) and lf['height'] > 0:
                            return float(lf['height'])
                        if _valid_bounds(lf.get('bounds')):
                            b = lf['bounds']
                            return abs(float(b[1][1]) - float(b[0][1]))
                        return None
                    if not title_leaves or (native_group and (len(title_leaves)!=1 or len(scale_leaves)!=1)) or (scale_leaves and any(t_row_s.get('value') and re.search(r'平面|层|屋顶', str(t_row_s.get('value', ''))) for t_row_s in scale_leaves)):
                        collisions.append(dict(
                            layout=layout, pair=['title', 'title-paper-height'],
                            objects=[t_row.get('handle', 'TDbDrawingName')],
                            values=[t_leaves[0].get('value', '')],
                            viewports=['PaperSpace'],
                            detail=f'{layout} 图名与比例合并成单条文字或缺少独立比例字高（要求图名 {exp_title_h:g} mm / 比例 {exp_scale_h:g} mm）',
                        ))
                        continue
                    for lf in title_leaves:
                        lh = _leaf_height(lf)
                        if lh is not None and abs(lh - exp_title_h) > h_tol:
                            collisions.append(dict(
                                layout=layout, pair=['title', 'title-paper-height'],
                                objects=[t_row.get('handle', 'TDbDrawingName')],
                                values=[lf.get('value', '')],
                                viewports=['PaperSpace'],
                                detail=f'{layout} 图名字高实测 {lh:g} mm，偏离统一方案A要求 {exp_title_h:g} mm（容差 ±{h_tol:g} mm）',
                            ))
                    for lf in scale_leaves:
                        lh = _leaf_height(lf)
                        if lh is not None and abs(lh - exp_scale_h) > h_tol:
                            collisions.append(dict(
                                layout=layout, pair=['title', 'title-paper-height'],
                                objects=[t_row.get('handle', 'TDbDrawingName')],
                                values=[lf.get('value', '')],
                                viewports=['PaperSpace'],
                                detail=f'{layout} 图名比例字高实测 {lh:g} mm，偏离统一方案A要求 {exp_scale_h:g} mm（容差 ±{h_tol:g} mm）',
                            ))
                counts[layout] = dict(viewports=len(enabled),objects=len(projected),pdfPaths=len(ink.paths))
            except ValueError as exc:
                unverified = True
                collisions.append(dict(layout=layout,objects=[],pair=[],detail=str(exc)))
    for stair in (depth_spec or {}).get('stairs', ()):
        if not stair.get('execution'):
            continue
        h = stair['handle']
        sheets = stair.get('layout')
        seen = [x['direction'] for x in stair_letters if x['handle']==h and
                (not sheets or x['layout']==sheets)]
        if sorted(seen)!=sorted(stair.get('expectedDirections') or []):
            unverified = True
            collisions.append(dict(layout=sheets or layouts[0], objects=[h], pair=[],
                                   detail='该层楼梯方向字未在同版打印视口中逐个对应'))
    if unseen_heaters:
        unverified = True
        collisions.append(dict(layout=layouts[0], objects=sorted(unseen_heaters), pair=[],
                               detail='热水器及 R 字缺少完整实打凭据'))
    review=readability_review(collisions,drawing_sha,layouts,products,views)
    active=resolve_axis_hits(collisions,review)
    return dict(verified=not active,collisions=active,drawingSHA256=drawing_sha,
                rawCollisions=collisions,readabilityReview=review,
                stairDirectionAudit=stair_letters,
                checkedLayouts=layouts,viewportCoverage='unverified' if unverified else 'measured',
                heaterScope=heater_scope, measuredSheets=counts)

