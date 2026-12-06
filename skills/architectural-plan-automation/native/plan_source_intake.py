"""One-shot read-only source intake: surface all opening conflicts, wall heights, datums, and stairs upfront."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import uuid

from plan_runtime_identity import digest, read, write_new
from p0_openings import expected_prefix, inventory as opening_inventory
from p0_axes import intake_hints as offset_wall_hints


_CODE_RE = re.compile(r'^([A-Za-z\u4e00-\u9fff]+?)(\d{2})(\d{2})([a-z]?)$')


def parse_opening_code_dimensions(code):
    """Return (prefix, width_mm, height_mm, suffix) for standard 4-digit opening codes, else None."""
    if not isinstance(code, str):
        return None
    m = _CODE_RE.match(code.strip())
    if not m:
        return None
    prefix, w_dm, h_dm, suffix = m.groups()
    w_mm, h_mm = int(w_dm) * 100, int(h_dm) * 100
    if w_mm <= 0 or h_mm <= 0:
        return None
    return prefix, w_mm, h_mm, suffix


def parse_list_opening(text):
    """Parse AutoCAD `_.LIST` output exclusively for a `TCH_OPENING` object."""
    def pick(pattern):
        m = re.search(pattern, text, re.MULTILINE)
        return m.group(1).strip() if m else None

    dxf_name = pick(r'DXF名称[ \t]*[:：][ \t]*(\S+)')
    if dxf_name:
        if dxf_name.upper() != 'TCH_OPENING':
            return None
    else:
        if '楼梯高' in text or '踏步高' in text:
            return None
        if not re.search(r'(?:门窗类型|^[ \t]*门窗编号)[ \t]*[:：]', text, re.MULTILINE):
            return None

    handle = pick(r'(?:对象句柄|Handle)[ \t]*[:：][ \t]*([0-9A-Fa-f]+)')
    layer = pick(r'(?:图层|Layer)[ \t]*[:：][ \t]*(\S+)')
    kind = pick(r'门窗类型[ \t]*[:：][ \t]*([^\r\n]*)')
    code = pick(r'^[ \t]*门窗编号[ \t]*[:：][ \t]*([^\r\n]*)')
    w_str = pick(r'(?:宽度|Width)[ \t]*[:：][ \t]*([0-9]+(?:\.[0-9]+)?)')
    h_str = pick(r'(?:高度|Height)[ \t]*[:：][ \t]*([0-9]+(?:\.[0-9]+)?)')
    sill_str = pick(r'离地高度[ \t]*[:：][ \t]*([0-9]+(?:\.[0-9]+)?)')
    rot_str = pick(r'(?:转角|Rotation)[ \t]*[:：][ \t]*(-?[0-9]+(?:\.[0-9]+)?)')
    return {
        'handle': handle.upper() if handle else None,
        'layer': layer or '',
        'kind': kind or '',
        'code': code or '',
        'widthMM': float(w_str) if w_str is not None else None,
        'heightMM': float(h_str) if h_str is not None else None,
        'sillMM': float(sill_str) if sill_str is not None else None,
        'rotation': float(rot_str) if rot_str is not None else None,
    }


def _min_endpoint_distance(g1, g2):
    if len(g1) < 3 or len(g2) < 3:
        return float('inf')
    pts1 = [g1[1][:2], g1[2][:2]]
    pts2 = [g2[1][:2], g2[2][:2]]
    return min(math.dist(a, b) for a in pts1 for b in pts2)


def detect_opening_conflicts(openings, survey_objects=None):
    """Detect code-vs-native dimension mismatches and adjacent composite openings."""
    conflicts = []
    for row in openings:
        code = row.get('code') or ''
        w_mm = row.get('widthMM')
        h_mm = row.get('heightMM')
        parsed = parse_opening_code_dimensions(code)
        if not parsed or w_mm is None or h_mm is None:
            continue
        prefix, code_w, code_h, suffix = parsed
        if abs(w_mm - code_w) > 5.0 or abs(h_mm - code_h) > 5.0:
            w_round = int(round(w_mm))
            h_round = int(round(h_mm))
            if w_round % 100 == 0 and h_round % 100 == 0:
                suggested = f'{prefix}{w_round // 100:02d}{h_round // 100:02d}{suffix}'
            else:
                suggested = f'需人工确认（实测 {w_round}×{h_round} mm）'
            conflicts.append({
                'handle': row.get('handle'),
                'kind': row.get('kind'),
                'sourceCode': code,
                'codeImpliedMM': [code_w, code_h],
                'nativeSizeMM': [w_mm, h_mm],
                'suggestedCode': suggested,
            })

    by_handle = {}
    if survey_objects:
        for obj in survey_objects:
            if obj.get('type') == 'TDbOpening' and obj.get('handle'):
                by_handle[obj['handle'].upper()] = obj
    composite_notes = []
    indexed = [r for r in openings if r.get('handle') and r['handle'].upper() in by_handle]
    visited_pairs = set()
    for i, a in enumerate(indexed):
        ga = by_handle[a['handle'].upper()].get('grips', [])
        for b in indexed[i + 1:]:
            gb = by_handle[b['handle'].upper()].get('grips', [])
            if _min_endpoint_distance(ga, gb) <= 50.0 and a.get('kind') == b.get('kind'):
                pair_key = tuple(sorted((a['handle'], b['handle'])))
                if pair_key in visited_pairs:
                    continue
                visited_pairs.add(pair_key)
                composite_notes.append({
                    'handles': [a['handle'], b['handle']],
                    'kind': a.get('kind'),
                    'codes': [a.get('code'), b.get('code')],
                    'sizesMM': [[a.get('widthMM'), a.get('heightMM')], [b.get('widthMM'), b.get('heightMM')]],
                    'heightDiffMM': (
                        abs(a['heightMM'] - b['heightMM'])
                        if a.get('heightMM') is not None and b.get('heightMM') is not None
                        else None
                    ),
                })
    return {'conflicts': conflicts, 'compositeAdjacencies': composite_notes}


def detect_layer0_and_color_overrides(objects):
    """Flag objects remaining on layer '0' or carrying explicit non-ByLayer ACI color overrides."""
    layer0_objs = []
    color_overrides = []
    layer0_250_handles = []
    for obj in objects or []:
        h = str(obj.get('handle') or '').upper()
        layer = obj.get('layer', '')
        aci = obj.get('aci')
        row = {
            'handle': h,
            'type': obj.get('type', ''),
            'layer': layer,
            'aci': aci,
            'blockName': obj.get('blockName'),
            'bounds': obj.get('bounds'),
        }
        if layer == '0':
            layer0_objs.append(row)
            if aci == 250 and h:
                layer0_250_handles.append(h)
        if aci not in (None, 256, 0):
            color_overrides.append(row)
    return {
        'layer0Count': len(layer0_objs),
        'layer0Override250Handles': layer0_250_handles,
        'layer0Objects': layer0_objs,
        'colorOverrideCount': len(color_overrides),
        'colorOverrideObjects': color_overrides,
    }


def _collect_text_children(geom, depth=0):
    out = []
    if not isinstance(geom, dict) or depth > 4:
        return out
    val = (geom.get('value') or '').strip()
    if val:
        out.append(val)
    for child in geom.get('children', []) or []:
        out.extend(_collect_text_children(child, depth + 1))
    return out


def _dynamic_room_text(obj):
    geom = obj.get('geometry') or {}
    dyn = geom.get('dynamicProperties') or obj.get('dynamicProperties') or {}
    if not isinstance(dyn, dict) or not dyn:
        return None
    child_texts = {t.replace(' ', ''): t.strip() for t in _collect_text_children(geom) if t.strip()}
    for val in dyn.values():
        if not isinstance(val, str):
            continue
        cleaned = val.replace(' ', '').strip()
        if cleaned and any('\u3400' <= ch <= '\u9fff' for ch in cleaned):
            if not child_texts or cleaned in child_texts:
                return val.strip()
    return None


def detect_furniture_block_candidates(objects):
    """Detect BlockReference candidates likely representing furniture/sanitary/kitchen blocks across all layers."""
    furn_tokens = ('家具', '洁具', '厨具', 'FURN', 'SANIT', 'KITCH', 'SOFA', 'BED', 'TABLE', 'WC', 'HJ-')
    candidates = []
    for obj in objects or []:
        if obj.get('type') != 'AcDbBlockReference':
            continue
        if _dynamic_room_text(obj):
            continue
        layer = obj.get('layer', '')
        bname = str(obj.get('effectiveBlockName') or obj.get('blockName') or '')
        upper_info = (layer + ' ' + bname).upper()
        bounds = obj.get('bounds')
        if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
            span = max(abs(bounds[1][0] - bounds[0][0]), abs(bounds[1][1] - bounds[0][1]))
            if span >= 15000.0 or span < 120.0:
                continue
        if layer == '0' or any(tok in upper_info for tok in furn_tokens):
            candidates.append({
                'handle': str(obj.get('handle') or '').upper(),
                'layer': layer,
                'aci': obj.get('aci'),
                'blockName': obj.get('blockName', ''),
                'effectiveBlockName': obj.get('effectiveBlockName', ''),
                'isDynamicBlock': bool(obj.get('isDynamicBlock')),
                'bounds': bounds,
            })
    return candidates


def detect_column_outline_candidates(objects):
    """Detect closed rectangular polylines sized like structural columns not yet converted to TDbColumn."""
    native_centers = []
    for obj in objects or []:
        if obj.get('type') == 'TDbColumn':
            b = obj.get('bounds')
            if isinstance(b, list) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2:
                native_centers.append(((b[0][0] + b[1][0]) * 0.5, (b[0][1] + b[1][1]) * 0.5))

    candidates = []
    skip_layers = {'DEFPOINTS', '参考-原图框', 'A-AXIS'}
    for obj in objects or []:
        if obj.get('type') != 'AcDbPolyline':
            continue
        layer = obj.get('layer', '')
        if layer.upper() in skip_layers:
            continue
        geom = obj.get('geometry') or {}
        closed = geom.get('closed') if 'closed' in geom else obj.get('closed')
        verts = geom.get('vertices') or obj.get('vertices') or []
        if len(verts) == 5 and math.dist(verts[0][:2], verts[-1][:2]) <= 0.05:
            verts = verts[:-1]
            closed = True
        if not closed or len(verts) != 4:
            continue
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        w = max(xs) - min(xs)
        d = max(ys) - min(ys)
        if not (200.0 <= w <= 1500.0 and 200.0 <= d <= 1500.0):
            continue
        if max(w, d) / max(1.0, min(w, d)) > 3.0:
            continue
        cx, cy = (min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5
        if any(math.hypot(cx - nx, cy - ny) <= 50.0 for nx, ny in native_centers):
            continue
        candidates.append({
            'handle': str(obj.get('handle') or '').upper(),
            'layer': layer,
            'aci': obj.get('aci'),
            'center': [round(cx, 3), round(cy, 3)],
            'width': round(w, 3),
            'deep': round(d, 3),
            'vertices': [[round(v[0], 3), round(v[1], 3)] for v in verts],
        })
    return candidates


def detect_wall_gap_door_candidates(objects):
    """Detect non-native 2D BlockReference doors sitting in gaps between two aligned TDbWall segments."""
    walls = []
    opening_centers = []
    blocks = []
    for obj in objects or []:
        rx = obj.get('type', '')
        b = obj.get('bounds')
        if not (isinstance(b, list) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2):
            continue
        x0, y0 = min(b[0][0], b[1][0]), min(b[0][1], b[1][1])
        x1, y1 = max(b[0][0], b[1][0]), max(b[0][1], b[1][1])
        if rx == 'TDbWall':
            walls.append((str(obj.get('handle') or '').upper(), x0, y0, x1, y1))
        elif rx == 'TDbOpening':
            opening_centers.append(((x0 + x1) * 0.5, (y0 + y1) * 0.5))
        elif rx == 'AcDbBlockReference':
            span = max(x1 - x0, y1 - y0)
            if 450.0 <= span <= 2800.0:
                blocks.append((obj, (x0 + x1) * 0.5, (y0 + y1) * 0.5, span))
    if len(walls) < 2 or not blocks:
        return []

    gaps = []
    for i, (h1, ax0, ay0, ax1, ay1) in enumerate(walls):
        for h2, bx0, by0, bx1, by1 in walls[i + 1:]:
            y_ov = min(ay1, by1) - max(ay0, by0)
            x_gap = max(bx0 - ax1, ax0 - bx1)
            if y_ov >= 40.0 and 500.0 <= x_gap <= 2800.0:
                gx = (ax1 + bx0) * 0.5 if bx0 >= ax1 else (bx1 + ax0) * 0.5
                gy = (max(ay0, by0) + min(ay1, by1)) * 0.5
                gaps.append((h1, h2, gx, gy, x_gap))
                continue
            x_ov = min(ax1, bx1) - max(ax0, bx0)
            y_gap = max(by0 - ay1, ay0 - by1)
            if x_ov >= 40.0 and 500.0 <= y_gap <= 2800.0:
                gx = (max(ax0, bx0) + min(ax1, bx1)) * 0.5
                gy = (ay1 + by0) * 0.5 if by0 >= ay1 else (by1 + ay0) * 0.5
                gaps.append((h1, h2, gx, gy, y_gap))

    found = []
    seen = set()
    for obj, bx, by, span in blocks:
        h = str(obj.get('handle') or '').upper()
        if not h or h in seen:
            continue
        for h1, h2, gx, gy, gap_mm in gaps:
            if math.hypot(bx - gx, by - gy) <= 350.0 and not any(math.hypot(ox - gx, oy - gy) <= 250.0 for ox, oy in opening_centers):
                seen.add(h)
                found.append({
                    'handle': h,
                    'layer': obj.get('layer', ''),
                    'aci': obj.get('aci'),
                    'blockName': obj.get('blockName', ''),
                    'gapMM': round(gap_mm, 1),
                    'gapCenter': [round(gx, 3), round(gy, 3)],
                    'walls': [h1, h2],
                    'bounds': obj.get('bounds'),
                })
                break
    return found


def detect_ac_platform_candidates(objects):
    """Detect existing AC platforms or AC equipment blocks in the source survey."""
    candidates = []
    seen = set()
    for obj in objects or []:
        h = str(obj.get('handle') or '').upper()
        if not h or h in seen:
            continue
        layer = str(obj.get('layer') or '')
        rx = str(obj.get('type') or '')
        bname = str(obj.get('effectiveBlockName') or obj.get('blockName') or '')
        has_ac_layer = '空调' in layer
        has_ac_block = rx == 'AcDbBlockReference' and (
            '空调' in bname or bool(re.search(r'(^|[^A-Z])AC([^A-Z]|$)', bname.upper()))
        )
        if has_ac_layer or has_ac_block:
            seen.add(h)
            candidates.append({
                'handle': h,
                'type': rx,
                'layer': layer,
                'blockName': bname,
                'bounds': obj.get('bounds'),
            })
    return candidates


def _text_leaves(part):
    if part.get('value'):
        yield part['value']
    else:
        for child in part.get('children', []) or []:
            yield from _text_leaves(child)


def _collect_ac_required_rooms(objects, room_candidates=None):
    from ac_room_coverage import expected_kd_for_room, required_room

    candidates = {
        str(item['handle']).upper(): dict(item)
        for item in (room_candidates or [])
        if item.get('handle')
    }
    for obj in objects or []:
        h = str(obj.get('handle') or '').upper()
        rx = obj.get('type', '')
        if not h or h in candidates or not obj.get('bounds'):
            continue
        if rx == 'AcDbBlockReference' and obj.get('isDynamicBlock'):
            text = _dynamic_room_text(obj)
        elif rx in ('TDbText', 'AcDbText', 'AcDbMText'):
            text = ''.join(_text_leaves(obj.get('geometry', {}))).strip()
        else:
            continue
        if not text:
            continue
        a, b = obj['bounds']
        candidates[h] = {
            'handle': h,
            'layer': obj.get('layer', ''),
            'text': text,
            'center': [round((a[0] + b[0]) * 0.5, 3), round((a[1] + b[1]) * 0.5, 3)],
        }
    rooms = []
    for item in candidates.values():
        if required_room(item.get('text', '')):
            rooms.append({
                'handle': item['handle'],
                'name': item['text'],
                'layer': item.get('layer', ''),
                'center': item.get('center'),
                'recommendedKD': expected_kd_for_room(item['text']),
            })
    return rooms


def _collect_construction_depth_candidates(objects, room_candidates=None, openings=None):
    """Collect bathrooms/kitchens/balconies/terraces/living exclusions, stair/entry risks, and sheet frame sizes."""
    from ac_room_coverage import (
        ambiguous_living_hall,
        classify_wet_or_drainage_room,
        is_excluded_living_room,
    )

    rooms_by_handle = {
        str(item['handle']).upper(): dict(item)
        for item in (room_candidates or [])
        if item.get('handle')
    }
    sheet_frames = []
    rect_stair = 0
    multi_stair = 0
    furniture_block_count = 0
    for obj in objects or []:
        h = str(obj.get('handle') or '').upper()
        rx = obj.get('type', '')
        layer = str(obj.get('layer') or '')
        if rx == 'TDbRectStair':
            rect_stair += 1
        elif rx == 'TDbMultiStair':
            multi_stair += 1
        elif rx == 'AcDbBlockReference' and '家具' in layer:
            furniture_block_count += 1
        if rx == 'AcDbPolyline' and re.search(r'图框|图纸框|PUB_TITLE|BORDER', layer, re.I):
            geom = obj.get('geometry') or {}
            verts = geom.get('vertices') or obj.get('vertices') or []
            if len(verts) >= 4:
                xs = [v[0] for v in verts]
                ys = [v[1] for v in verts]
                w = round(max(xs) - min(xs), 1)
                d = round(max(ys) - min(ys), 1)
                if w >= 15000.0 and d >= 10000.0:
                    sheet_frames.append({
                        'handle': h,
                        'layer': layer,
                        'widthMM': w,
                        'heightMM': d,
                        'undersizedFor1To100A3': w < 41500.0 or d < 29200.0,
                    })
        if not h or h in rooms_by_handle or not obj.get('bounds'):
            continue
        if rx == 'AcDbBlockReference' and obj.get('isDynamicBlock'):
            text = _dynamic_room_text(obj)
        elif rx in ('TDbText', 'AcDbText', 'AcDbMText'):
            text = ''.join(_text_leaves(obj.get('geometry', {}))).strip()
        else:
            continue
        if text:
            a, b = obj['bounds']
            rooms_by_handle[h] = {
                'handle': h,
                'layer': layer,
                'text': text,
                'center': [round((a[0] + b[0]) * 0.5, 3), round((a[1] + b[1]) * 0.5, 3)],
            }

    typed = {str(op.get('handle', '')).upper(): op.get('kind') for op in openings or () if op.get('kind')}
    typed_rows = [
        dict(row, openingKind=typed[row['handle'].upper()])
        if row.get('type') == 'TDbOpening' and str(row.get('handle', '')).upper() in typed else row
        for row in objects
    ]
    topology = opening_inventory(typed_rows)
    from p1_rooms import analyze as analyze_bathrooms
    baths = analyze_bathrooms(typed_rows)
    external_doors = []
    entry_door_fmd_candidates = []
    for op in openings or ():
        h = str(op.get('handle') or '').upper()
        info = topology.get(h, {})
        if _opening_kind(op.get('kind'), op.get('layer', '')) != 'door' or info.get('side') == 'interior':
            continue
        door = dict(handle=h, code=op.get('code', ''), widthMM=op.get('widthMM'),
                    heightMM=op.get('heightMM'), side=info.get('side', 'unknown'))
        external_doors.append(door)
        if info.get('side') == 'exterior' and info.get('doorType') == 'security':
            entry_door_fmd_candidates.append(door)

    buckets = {
        'excludedLivingRooms': [],
        'ambiguousLivingHalls': [],
        'bathrooms': baths['rooms'],
        'bathroomTopologyIssues': baths['issues'],
        'kitchens': [],
        'laundries': [],
        'balconies': [],
        'terraces': [],
        'entranceAreas': [],
        'stairRooms': [],
        'plainLineStairRisk': False,
        'furnitureBlockCount': furniture_block_count,
        'entryDoorFMDCandidates': entry_door_fmd_candidates,
        'exteriorDoorCandidates': external_doors,
        'openingSideInventory': topology,
        'sheetFrames': sheet_frames,
    }
    cls_map = {
        'kitchen': 'kitchens',
        'laundry': 'laundries',
        'balcony': 'balconies',
        'terrace': 'terraces',
    }
    for item in rooms_by_handle.values():
        name = item.get('text', '')
        entry = {'handle': item['handle'], 'name': name, 'layer': item.get('layer', ''), 'center': item.get('center')}
        if is_excluded_living_room(name):
            buckets['excludedLivingRooms'].append(entry)
        elif ambiguous_living_hall(name):
            buckets['ambiguousLivingHalls'].append(entry)
        if any(tok in name for tok in ('门廊', '入户', '玄关', '门厅')):
            buckets['entranceAreas'].append(entry)
        if '楼梯' in name:
            buckets['stairRooms'].append(entry)
        wet_cls = classify_wet_or_drainage_room(name)
        if wet_cls and wet_cls != 'bath':
            buckets[cls_map[wet_cls]].append(entry)
    buckets['plainLineStairRisk'] = bool(buckets['stairRooms']) and (rect_stair + multi_stair == 0)
    return buckets


def build_intake_report(source_sha, survey_data, opening_lists):
    """Build machine summary + consolidated Markdown checklist from a single survey step."""
    objects = survey_data.get('objects', [])
    type_counts = Counter(obj.get('type', '') for obj in objects)

    wall_heights = Counter()
    for obj in objects:
        if obj.get('type') == 'TDbWall':
            b = obj.get('bounds')
            if isinstance(b, list) and len(b) == 2 and len(b[0]) >= 3 and len(b[1]) >= 3:
                wall_heights[round(abs(b[1][2] - b[0][2]), 1)] += 1

    text_hints = []
    for obj in objects:
        geom = obj.get('geometry') or {}
        val = (geom.get('value') or '').strip()
        if not val:
            continue
        if any(tok in val for tok in ('层高', '建筑平面', '平面图', '屋顶', '标高')):
            text_hints.append({'handle': obj.get('handle'), 'type': obj.get('type'), 'layer': obj.get('layer'), 'text': val})

    openings = [o for o in (parse_list_opening(raw) for raw in opening_lists) if o and (o.get('handle') or o.get('code'))]
    conflict_info = detect_opening_conflicts(openings, objects)
    blank_openings = [o for o in openings if not (o.get('code') or '').strip()]
    rect_count = type_counts.get('TDbRectStair', 0)
    multi_count = type_counts.get('TDbMultiStair', 0)
    stair_total = max(len(survey_data.get('stairs', {})), rect_count + multi_count)

    layer0_info = detect_layer0_and_color_overrides(objects)
    furniture_blocks = detect_furniture_block_candidates(objects)
    column_outlines = detect_column_outline_candidates(objects)
    wall_gap_doors = detect_wall_gap_door_candidates(objects)
    ac_rooms = _collect_ac_required_rooms(objects)
    ac_platforms = detect_ac_platform_candidates(objects)
    depth_candidates = _collect_construction_depth_candidates(objects, openings=openings)

    eccentric_walls = offset_wall_hints(objects)
    summary = {
        'offsetWallHints': eccentric_walls,
        'contract': 'plan.source-intake.v1',
        'sourceSHA256': source_sha,
        'entityCounts': dict(sorted(type_counts.items())),
        'wallCount': type_counts.get('TDbWall', 0),
        'wallZHeightDistributionMM': {str(k): v for k, v in sorted(wall_heights.items())},
        'elevationSymbolCount': type_counts.get('TDbSymbElevation', 0),
        'axisLabelSetCount': type_counts.get('TDbAxisLabelSet', 0),
        'openingCount': type_counts.get('TDbOpening', 0),
        'parsedOpeningCount': len(openings),
        'blankOpeningCount': len(blank_openings),
        'blankOpenings': blank_openings,
        'openings': openings,
        'openingConflicts': conflict_info['conflicts'],
        'compositeOpeningAdjacencies': conflict_info['compositeAdjacencies'],
        'rectStairCount': rect_count,
        'multiStairCount': multi_count,
        'stairCount': stair_total,
        'stairs': survey_data.get('stairs', {}),
        'layer0Count': layer0_info['layer0Count'],
        'layer0Override250Handles': layer0_info['layer0Override250Handles'],
        'colorOverrideCount': layer0_info['colorOverrideCount'],
        'layer0AndColorOverrides': layer0_info,
        'furnitureBlockCandidates': furniture_blocks,
        'columnOutlineCandidates': column_outlines,
        'wallGapDoorCandidates': wall_gap_doors,
        'indoorACRooms': ac_rooms,
        'indoorACPlatformCandidates': ac_platforms,
        'constructionDepthCandidates': depth_candidates,
        'textHints': text_hints[:60],
    }

    lines = [
        '# 原图一次性体检与确认清单',
        '',
        f'- **原图 SHA-256**: `{source_sha}`',
        f"- **墙体 (`TDbWall`)**: `{summary['wallCount']}` 段，原生 Z 高分布(mm)：`{summary['wallZHeightDistributionMM']}`",
        f"- **原生标高符号 (`TDbSymbElevation`)**: `{summary['elevationSymbolCount']}` 个"
        + ('（原图缺失主体楼面标高符号，请集中确认各层完成面标高）' if summary['elevationSymbolCount'] == 0 else ''),
        f"- **原生轴号 (`TDbAxisLabelSet`)**: `{summary['axisLabelSetCount']}` 个；**门窗 (`TDbOpening`)**: `{summary['openingCount']}` 樘（空编号 `{summary['blankOpeningCount']}` 樘）；**楼梯**: `{stair_total}` 部（矩形双跑 `{rect_count}` / 多跑 `{multi_count}`）",
        f"- **非标残留初筛**: 0 层对象 `{summary['layer0Count']}` 个（其中 ACI 250 `{len(summary['layer0Override250Handles'])}` 个）、非 ByLayer 显式色 `{summary['colorOverrideCount']}` 个、疑似 0 层/家具块 `{len(furniture_blocks)}` 个、闭合柱轮廓 `{len(column_outlines)}` 个、墙缺口疑似二维门块 `{len(wall_gap_doors)}` 个",
        '',
        '## 一、门窗原编号与天正实际宽高核对',
        '',
    ]
    lines.append('- 门廊、平台标高及结构降板、空间边界与用途、门的用途与开启形式，缺少原图或项目依据时一并列为待确认。“按默认”不能作为上述各项的采用依据。')
    if eccentric_walls:
        lines.append('- 偏墙及定位轴需逐件核对。请确认相应墙的基线、偏厚方向及该轴承担的定位用途。源墙句柄 ' +
                     '、'.join(str(w['wallHandle']) for w in eccentric_walls) + '。')
    if conflict_info['conflicts']:
        lines.append(f"共检出 **{len(conflict_info['conflicts'])} 樘**门窗编号与天正宽高不一致，请在生成前一次性确认改号策略：")
        lines.append('')
        lines.append('| 句柄 | 类别 | 原编号 | 编号含意 (mm) | 天正实测 (mm) | 建议新编号 |')
        lines.append('|---|---|---|---|---|---|')
        for c in conflict_info['conflicts']:
            lines.append(
                f"| `{c['handle']}` | {c['kind']} | `{c['sourceCode']}` | "
                f"{c['codeImpliedMM'][0]}×{c['codeImpliedMM'][1]} | "
                f"{int(round(c['nativeSizeMM'][0]))}×{int(round(c['nativeSizeMM'][1]))} | `{c['suggestedCode']}` |"
            )
    else:
        lines.append('- 未发现门窗编号与天正实测宽高冲突。')

    if blank_openings:
        lines.extend(['', '### 空白原编号门窗/墙洞明细（需集中确认编号）', ''])
        for bo in blank_openings:
            w_mm = int(round(bo['widthMM'])) if bo.get('widthMM') is not None else '?'
            h_mm = int(round(bo['heightMM'])) if bo.get('heightMM') is not None else '?'
            lines.append(f"- `{bo.get('handle')}` ({bo.get('kind') or '门窗/洞'}) [{bo.get('layer')}]: 实测 {w_mm}×{h_mm} mm，原编号为空")

    if conflict_info['compositeAdjacencies']:
        lines.extend(['', '## 二、邻接组合门窗明细（请确认是否合樘标注及高差处理）', ''])
        for comp in conflict_info['compositeAdjacencies']:
            lines.append(
                f"- 句柄 `{'` + `'.join(comp['handles'])}`（{comp['kind']}，编号 `{comp['codes']}`，"
                f"实测宽高 `{comp['sizesMM']}`，高差 `{comp['heightDiffMM']}` mm）"
            )

    if text_hints:
        lines.extend(['', '## 三、图名、层高及关键文字提示', ''])
        for hint in text_hints[:25]:
            lines.append(f"- `{hint['handle']}` [{hint['layer']}]: {hint['text']}")

    if any((layer0_info['layer0Count'], furniture_blocks, column_outlines, wall_gap_doors)):
        lines.extend(['', '## 四、原图 0 层残留、家具块、非原生柱及疑似二维门块提醒', ''])
        if layer0_info['layer0Override250Handles']:
            lines.append(f"- **0 层 ACI 250 散线/对象 ({len(layer0_info['layer0Override250Handles'])} 个)**: `{'`, `'.join(layer0_info['layer0Override250Handles'][:20])}`")
        if furniture_blocks:
            handles = ', '.join(f"`{row['handle']}`({row['layer']}/{row['blockName']})" for row in furniture_blocks[:15])
            lines.append(f"- **潜在家具/洁具块 ({len(furniture_blocks)} 个)**: {handles}")
        if column_outlines:
            cols = ', '.join(f"`{c['handle']}`({int(round(c['width']))}×{int(round(c['deep']))})" for c in column_outlines[:15])
            lines.append(f"- **非原生闭合柱轮廓候选 ({len(column_outlines)} 个，应写入 columnReplacements 转 TDbColumn)**: {cols}")
        if wall_gap_doors:
            doors = ', '.join(f"`{d['handle']}`(墙 `{'/'.join(d['walls'])}` 缺口 {d['gapMM']} mm)" for d in wall_gap_doors[:15])
            lines.append(f"- **墙缺口处疑似二维块门 ({len(wall_gap_doors)} 处，请确认洞高并转为 TDbOpening)**: {doors}")

    if ac_rooms or ac_platforms:
        lines.extend(['', '## 五、室内空调强制规则初筛与待确认项', ''])
        if ac_rooms:
            room_desc = ', '.join(f"`{r['handle']}`({r['name']}/{r.get('recommendedKD') or 'KD?'})" for r in ac_rooms[:25])
            lines.append(f"- **初筛应设空调房间 ({len(ac_rooms)} 间；客厅/餐厅默认 KD2、其余房间默认 KD1/KD3)**: {room_desc}")
        if depth_candidates['excludedLivingRooms']:
            ex_desc = ', '.join(f"`{r['handle']}`({r['name']})" for r in depth_candidates['excludedLivingRooms'][:10])
            lines.append(f"- **起居室默认不设空调 ({len(depth_candidates['excludedLivingRooms'])} 间，不放机位不标 KD)**: {ex_desc}")
        if depth_candidates['ambiguousLivingHalls']:
            amb_desc = ', '.join(f"`{r['handle']}`({r['name']})" for r in depth_candidates['ambiguousLivingHalls'][:10])
            lines.append(f"- **起居厅确认项**: {amb_desc}（若所在楼层无“客厅”且其充当唯一主客厅，请确认是否按 KD2 设空调）")
        if ac_platforms:
            plat_desc = ', '.join(
                f"`{p['handle']}`({p['layer']}{('/' + p['blockName']) if p['blockName'] else ''})"
                for p in ac_platforms[:20]
            )
            lines.append(f"- **原图既有空调机位/设备候选 ({len(ac_platforms)} 个)**: {plat_desc}")
        lines.append('- 请核首层入口朝向、各房间机型和避直吹约束。逐间比较既有机位、背墙和侧墙靠后实墙段，记录雨水管、装饰柱及洞口限制。同层机身外轮廓最小净距 300 mm；设备有更高要求时记录项目取值。客餐厅用 KD2，卧室、书房等采用 KD1 或 KD3。')

    lines.extend(['', '## 六、施工图深度扩展规则一次确认清单（底栏/留洞/楼梯台阶/排水立管）', ''])
    undersized = [f for f in depth_candidates['sheetFrames'] if f['undersizedFor1To100A3']]
    if undersized:
        u_desc = ', '.join(f"`{f['handle']}`({int(round(f['widthMM']))}×{int(round(f['heightMM']))})" for f in undersized[:10])
        lines.append(f"- **原图框偏小提醒**: 检测到以下图框小于标准 1:100 A3（42000×29700），加底栏时须保持 1:100 升大一号标准图幅（A3/A2）并复用原图签：{u_desc}")
    lines.append('- **模板底栏与图签分离（模型与布局均可见）**: 按随包 `平面标注.dwg` 第一部分复用横排底栏 `fg54455445`(`1648`) 或竖排侧栏 `gf454543`(`17E3`)（表格线 `A-表格` / ACI 50，图例固定不改，ACI 25 尺寸不动、ACI 6 洋红区可随图幅伸缩）；图框图签（可替换）与底栏说明图例必须各自独立可选、严禁打包成单一总块；请确认房间楼面标高表各区**结构标高**降板值与绿色（ACI 3）图纸说明中的**门垛**及**外墙砌体厚度**（默认 240/120）。')
    if depth_candidates['exteriorDoorCandidates']:
        details = '、'.join(
            f"{d['handle']}（{d['widthMM'] or '?'} mm，{'外墙' if d['side'] == 'exterior' else '墙体边界待核'}）"
            for d in depth_candidates['exteriorDoorCandidates'])
        lines.append(f'- **逐樘外门用途**　{details}。请在同一轮确认防盗门、外推拉门或其他具体门型及依据，再定编号。')
    if depth_candidates['entranceAreas'] or depth_candidates['furnitureBlockCount']:
        e_desc = ', '.join(f"`{e['name']}`" for e in depth_candidates['entranceAreas'][:8]) or '首层入口门廊'
        lines.append(f"- **门廊外机避让与家具/餐桌送风方向**: 检出入口空间 {e_desc}、家具块 {depth_candidates['furnitureBlockCount']} 个；请确认首层外机避开门廊及门扇开启范围，餐厅柜机（`KD2`）与卧室挂机（`KD1`）出风避开餐桌/沙发/床头直吹（写入 `porchForbiddenZones` 与 `noBlow`）。")
    if depth_candidates['bathrooms'] or depth_candidates['kitchens'] or depth_candidates['laundries']:
        b_cnt, k_cnt, l_cnt = len(depth_candidates['bathrooms']), len(depth_candidates['kitchens']), len(depth_candidates['laundries'])
        lines.append(f"- **厨卫留洞 (`PD1~PD3`) 与模板原生符号**: 识别卫生间 `{b_cnt}` 间（`PD1` 排风）、厨房 `{k_cnt}` 间（`PD3` 油烟 + `PD2` 燃气热水器）、洗衣房 `{l_cnt}` 间；请一次确认明卫直排与暗卫接井道方案、是否设置燃气热水器 `PD2` 及具体位置，有模板 DWG 时优先采用模板 `TDbSymbComposing`/`TDbSymbMultiLeader`。")
    else:
        lines.append('- **厨卫留洞 (`PD1~PD3`) 与模板原生符号**: 请确认各层卫生间 `PD1`、油烟机 `PD3` 及是否设燃气热水器 `PD2` 与穿墙侧（优先采用模板原生标注对象）。')
    for room in depth_candidates['bathrooms']:
        lines.append(f"- {room['floor'] or '未分层'}层卫生间 {room['id']}，归属 {len(room['doors'])} 扇门；每个独立卫生间核一个房名和一个排风点。")
    for issue in depth_candidates['bathroomTopologyIssues']:
        lines.append(f"- 卫生间围合待核　{issue.get('object', '')}　{issue.get('detail', '')}")
    plain_risk_note = ' **【风险提示：检出楼梯间但原图无天正楼梯对象，须先改为可编辑天正双跑楼梯】**' if depth_candidates['plainLineStairRisk'] else ''
    lines.append(f"- **楼梯原生对象、顶层去向与室外台阶局部尺寸**:{plain_risk_note} 请确认**顶层楼梯是否继续上屋面**（不上屋面顶层仅标“下”），以及各室外入口实际踢面抬高次数（`N≥2` 写“砖砌踏步，×等分高”，`N=1` 仅标“上”，平台外踏面数通常为 `N-1`）并确认**台阶宽、踏面宽、平台进深**三项局部尺寸。")
    if depth_candidates['balconies'] or depth_candidates['terraces']:
        lines.append(f"- **阳台、露台、SU 屋顶正投影与雨水立管 (`Y1~Yn`)**: 识别阳台 `{len(depth_candidates['balconies'])}` 处（试排 1%）、露台 `{len(depth_candidates['terraces'])}` 处（试排 2%）；有 SU 模型时请确认顶视正投影四类要素（主屋面、偏屋低屋面、栏顶/女儿墙、下层可见投影）全覆盖，以及天沟纵坡（1%）、自由排水檐口和雨水立管连续顺号 `Y1~Yn`（未定项将写入待核 CSV 与核对单）。")
    else:
        lines.append('- **阳台、露台、SU 屋顶正投影与雨水立管 (`Y1~Yn`)**: 请确认各排水区坡度、有 SU 模型时的四类顶视正投影核对（主屋面/偏屋低屋面/栏顶/下层投影）、天沟与自由落水檐口位置，以及雨水立管连续顺号 `Y1~Yn`（未定项将写入待核 CSV 与核对单）。')

    return summary, '\n'.join(lines) + '\n'

_EXTRA_LAYER_SPECS = [
    {'name': 'Defpoints', 'aci': 8, 'weight': 0},
    {'name': 'PUB_DIM', 'aci': 25, 'weight': 10},
    {'name': 'DIM_ELEV', 'aci': 7, 'weight': 13},
    {'name': 'DIM_SYMB', 'aci': 7, 'weight': 13},
    {'name': 'PUB_TEXT', 'aci': 7, 'weight': 13},
    {'name': '参考-原图框', 'aci': 8, 'weight': 0},
    {'name': 'A-表格', 'aci': 50, 'weight': 13},
    {'name': 'J-PM-厨卫', 'aci': 33, 'weight': 13},
    {'name': 'J-空调机位', 'aci': 120, 'weight': 13},
    {'name': 'A-屋面', 'aci': 4, 'weight': 25},
    {'name': 'A-楼梯', 'aci': 2, 'weight': 18},
    {'name': 'A-室外构件', 'aci': 7, 'weight': 18},
    {'name': 'A-屋面分水线', 'aci': 7, 'weight': 18},
    {'name': 'A-栏杆', 'aci': 7, 'weight': 18},
]


def _default_layer_specs(skill_root=None):
    root = Path(skill_root) if skill_root else Path(__file__).resolve().parents[1]
    standard_path = root / 'assets/annotation-template/standard.json'
    specs = []
    seen = set()
    if standard_path.is_file():
        standard = read(standard_path)
        for row in standard.get('layers', []):
            name = row.get('name')
            if not name or name in seen:
                continue
            lw = row.get('lineweightA3A4MM')
            weight = int(round(float(lw) * 100)) if isinstance(lw, (int, float)) else 18
            specs.append({'name': name, 'aci': int(row.get('aci', 7)), 'weight': weight})
            seen.add(name)
    for row in _EXTRA_LAYER_SPECS:
        if row['name'] not in seen:
            specs.append(dict(row))
            seen.add(row['name'])
    return specs


def _opening_kind(raw_kind, layer=''):
    txt = str(raw_kind or '')
    if '门联窗' in txt or '组合' in txt:
        return 'unknown'
    if '洞' in txt or 'HOLE' in str(layer or '').upper():
        return 'opening'
    if '门' in txt:
        return 'door'
    if '窗' in txt:
        return 'window'
    return 'unknown'


def _suggest_blank_code(kind, width_mm, height_mm, side='unknown', door_type=''):
    if width_mm is None or height_mm is None:
        return ''
    w_r, h_r = int(round(width_mm)), int(round(height_mm))
    if w_r <= 0 or h_r <= 0 or w_r % 100 != 0 or h_r % 100 != 0:
        return ''
    prefix = expected_prefix(kind, side, door_type)
    if not prefix:
        return ''
    return f'{prefix}{w_r // 100:02d}{h_r // 100:02d}'


def build_plan_draft(source_sha, survey_data, summary, skill_root=None):
    """Build a ready-to-fill SourcePlan `plan-draft.json` skeleton from intake survey output."""
    objects = survey_data.get('objects', [])
    obj_by_handle = {str(o.get('handle', '')).upper(): o for o in objects if o.get('handle')}
    conflicts = {str(c.get('handle', '')).upper(): c for c in summary.get('openingConflicts', []) if c.get('handle')}

    walls_by_z = {}
    room_candidates = []
    column_handles = []
    stair_candidates = []
    for obj in objects:
        rx = obj.get('type', '')
        h = str(obj.get('handle', '')).upper()
        if rx == 'TDbWall':
            b = obj.get('bounds') or []
            z_mm = round(abs(b[1][2] - b[0][2]), 1) if len(b) == 2 and len(b[0]) >= 3 and len(b[1]) >= 3 else 0.0
            walls_by_z.setdefault(z_mm, []).append(h)
        elif rx in ('TDbText', 'AcDbText', 'AcDbMText') or (rx == 'AcDbBlockReference' and obj.get('isDynamicBlock')):
            geom = obj.get('geometry') or {}
            text = _dynamic_room_text(obj) if rx == 'AcDbBlockReference' else ''.join(_text_leaves(geom)).strip()
            if re.search(r'(?:卫生间|[主公客]卫|洗手间).*(?:门高|门宽|门高度|门宽度|做法|详见|[：:])', text or ''):
                continue
            if text:
                bounds = obj.get('bounds')
                center = None
                if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
                    center = [
                        round((bounds[0][0] + bounds[1][0]) * 0.5, 3),
                        round((bounds[0][1] + bounds[1][1]) * 0.5, 3),
                    ]
                entry = {
                    'handle': h,
                    'type': rx,
                    'layer': obj.get('layer', ''),
                    'text': text,
                    'center': center,
                }
                if rx == 'AcDbBlockReference':
                    entry['isDynamicBlock'] = True
                room_candidates.append(entry)
        elif rx == 'TDbColumn':
            column_handles.append(h)
        elif rx in ('TDbRectStair', 'TDbMultiStair'):
            stair_candidates.append({
                'handle': h,
                'type': rx,
                'layer': obj.get('layer', ''),
                'bounds': obj.get('bounds'),
                'formFields': (survey_data.get('stairs') or {}).get(h, {}),
            })

    wall_groups = [
        {'height': z_mm, 'handles': handles}
        for z_mm, handles in sorted(walls_by_z.items())
    ]

    topology = (summary.get('constructionDepthCandidates') or {}).get('openingSideInventory')
    if topology is None:
        topology = opening_inventory(objects)
    captions = []
    for row in summary.get('openings', []):
        h = str(row.get('handle') or '').upper()
        if not h:
            continue
        kind = _opening_kind(row.get('kind'), row.get('layer', ''))
        src_code = (row.get('code') or '').strip()
        conflict = conflicts.get(h)
        suggested = ''
        needs_confirm = False
        info = topology.get(h, {})
        side = info.get('side', 'unknown')
        door_type = info.get('doorType', '')
        if conflict:
            cand = str(conflict.get('suggestedCode') or '')
            if cand and not cand.startswith('需人工确认'):
                suggested = cand
            else:
                suggested = src_code
                needs_confirm = True
        elif not src_code:
            suggested = _suggest_blank_code(kind, row.get('widthMM'), row.get('heightMM'), side, door_type)
            if not suggested:
                needs_confirm = True
        else:
            suggested = src_code

        prefix = expected_prefix(kind, side, door_type)
        if not prefix:
            needs_confirm = True
        elif suggested:
            match = _CODE_RE.fullmatch(suggested)
            if match and match.group(1).upper() != prefix:
                suggested = prefix + ''.join(match.groups()[1:])
        src_obj = obj_by_handle.get(h, {})
        grips = src_obj.get('grips') or []
        endpoints = [grips[1][:2], grips[2][:2]] if len(grips) >= 3 else None
        cap = {
            'handle': h,
            'number': suggested,
            'kind': kind,
            'side': 1,
            'edgeClearanceMM': 120,
            'newNumber': (not src_code) or bool(conflict) or suggested != src_code,
            'sourceNumber': src_code,
            'modelHeight': 250,
        }
        if endpoints is not None:
            cap['endpoints'] = endpoints
        if needs_confirm:
            cap['needsConfirmation'] = True
        captions.append(cap)

    return {
        'contract': 'plan.source-plan-draft.v1',
        'project': '',
        'sourceSHA256': source_sha,
        'autoShortDimensionAvoidance': True,
        'shortDimensionThresholdMM': 600.0,
        'layerSpecs': _default_layer_specs(skill_root),
        'donors': {'1': '359', '4': '375', '5': '8C0', '8': '364', '12': '357'},
        'walls': wall_groups,
        'excludedWalls': [],
        'verifyAllWalls': False,
        'layers': [],
        'retire': [],
        'captions': captions,
        'rooms': [],
        'axes': [],
        'dimensions': [],
        'lines': [],
        'architecturalLines': [],
        'arrows': [],
        'frames': [],
        'texts': [],
        'datums': [],
        'stairJobs': [],
        'multiFlights': [],
        'columnReplacements': [],
        'panels': [],
        'pageDetails': [],
        '_draftHints': {
            'wallHandlesByZHeight': {str(k): v for k, v in sorted(walls_by_z.items())},
            'roomCandidates': room_candidates,
            'columnHandles': column_handles,
            'stairCandidates': stair_candidates,
            'layer0AndColorOverrides': summary.get('layer0AndColorOverrides', {}),
            'furnitureBlockCandidates': summary.get('furnitureBlockCandidates', []),
            'columnOutlineCandidates': summary.get('columnOutlineCandidates', []),
            'wallGapDoorCandidates': summary.get('wallGapDoorCandidates', []),
            'acPlatformCandidates': summary.get('indoorACPlatformCandidates', []),
        },
    }


def build_review_basis_draft(source_sha, survey_data, summary, plan_draft):
    """Build a ready-to-fill `review-basis-draft.json` skeleton matching `plan-draft.json`."""
    obj_by_handle = {str(o.get('handle', '')).upper(): o for o in survey_data.get('objects', []) if o.get('handle')}
    columns = []
    for h in (plan_draft.get('_draftHints') or {}).get('columnHandles', []):
        col = obj_by_handle.get(h, {})
        geom = col.get('geometry') or {}
        verts = geom.get('vertices') or col.get('vertices') or []
        if len(verts) >= 3:
            pts2d = [v[:2] for v in verts]
            center = [
                round(sum(p[0] for p in pts2d) / len(pts2d), 3),
                round(sum(p[1] for p in pts2d) / len(pts2d), 3),
            ]
            columns.append({'view': '', 'handle': h, 'center': center, 'vertices': pts2d})
    captions = []
    for cap in plan_draft.get('captions', []):
        entry = {
            'view': '',
            'handle': cap['handle'],
            'number': cap['number'],
            'kind': cap['kind'],
            'side': cap['side'],
            'edgeClearanceMM': 120,
            'modelHeight': cap.get('modelHeight', 250),
        }
        if 'endpoints' in cap:
            entry['endpoints'] = cap['endpoints']
        captions.append(entry)
    depth_candidates = (summary or {}).get('constructionDepthCandidates') or {}
    entry_door_fmd = [
        {
            'handle': d['handle'],
            'expectedCode': '',
            'currentCode': d.get('code') or '',
            'widthMM': d.get('widthMM'),
            'heightMM': d.get('heightMM'),
            'location': '入户门候选',
        }
        for d in (depth_candidates.get('entryDoorFMDCandidates') or ())
        if d.get('handle')
    ]
    ac_rooms = []
    for item in _collect_ac_required_rooms(
        survey_data.get('objects', []),
        room_candidates=plan_draft.get('_draftHints', {}).get('roomCandidates', []),
    ):
        ac_rooms.append(
            dict(
                rooms=[dict(name=item['name'], handle=item['handle'], point=item['center'], floor=None)],
                target=item['center'],
                kind='柜' if item.get('recommendedKD') == 'KD2' else '挂',
                recommendedKD=item.get('recommendedKD'),
                noBlow=[],
                candidates=[],
            )
        )
    default_holes = {
        'KD1': {'kind': '挂', 'diameterMM': 80, 'heightMM': 2600, 'wallEdgeOffsetMM': 200},
        'KD2': {'kind': '柜', 'diameterMM': 120, 'heightMM': 200, 'wallEdgeOffsetMM': 200},
        'KD3': {'kind': '挂', 'diameterMM': 80, 'topBelowSlabMM': 100, 'wallEdgeOffsetMM': 200},
    }
    depth_draft = {
        'contract': 'plan.construction-depth.v1',
        'constructionTemplateDwg': '平面标注.dwg',
        'floorOrigins': {},
        'templateClones': [],
        'acSymbols': [],
        'requireTemplateNativeSymbols': True,
        'requireNativeStepSymbols': True,
        'requireSection2Layers': True,
        'requireNativeStair': True,
        'minClearanceMM': 1.0,
        'bottomStrip': {
            'required': True,
            'singleSourceOnly': False,
            'requireModelVisibility': True,
            'requireModelTitleblock': True,
            'requirePerSheetModelVisibility': True,
            'requireSeparateFromTitleblock': True,
            'orientation': 'horizontal',
            'donorHandle': '1648',
            'verticalDonorHandle': '17E3',
            'verticalPaperBox': [18.0, 7.6, 80.0, 412.0],
            'gridLayer': 'A-表格',
            'gridACI': 50,
            'requiredSections': ['平面图例', '房间楼面标高表', '图纸说明'],
            'doorJambText': None,
            'exteriorWallThicknessText': None,
            'requireLegendCodes': ['KD1', 'KD2', 'PD1', 'PD2', 'PD3'],
        },
        'titleAndArea': {
            'requireTitleblockMatch': True,
            'sheets': [],
        },
        'entryDoorFMD': entry_door_fmd,
        'topFloorStairToRoof': None,
        'kitchenBathHoles': [],
        'waterHeaters': [],
        'stairs': [],
        'outdoorSteps': [],
        'drainageZones': [],
        'rainwaterPipes': [],
        'roofSuOverlay': {
            'hasSuModel': None,
            'checkedCategories': [],
            'notApplicable': [],
        },
        'pendingItems': [],
        'paperCollisionCheck': True,
    }
    return {
        'contract': 'plan.review-basis-draft.v1',
        **({'indoorAC': dict(systems=ac_rooms, slots={}, holes=default_holes, frontNormal=None,
                             entranceEvidence='', kdTextHeight=None, outdoorClearanceMM=300,
                             porchForbiddenZones=[],
                             porchReviewRequired=bool(depth_candidates.get('entranceAreas')),
                             furnitureReviewRequired=bool(depth_candidates.get('furnitureBlockCount')))} if ac_rooms else {}),
        'constructionDepth': depth_draft,
        'sourceSHA256': source_sha,
        'openingTextHeightMM': 2.5,
        'requireZeroLayerAccounting': True,
        'allowedLayer0Handles': [],
        'allowedColumnNonNativeHandles': [],
        'layouts': [],
        'layers': [],
        'dimensions': [],
        'axes': [],
        'captions': captions,
        'columns': columns,
        'roofs': [],
        'wallHeights': {
            'floors': [],
            'excludedWalls': [],
        },
        'notes': [],
    }


def build_p0_draft(source_sha, survey_data, summary):
    from p0_holes import _floor
    from p1_kitchens import kitchen_clue
    objects = survey_data['objects']
    depth = summary['constructionDepthCandidates']
    clues = []
    for row in objects:
        clue = kitchen_clue(row)
        if clue:
            kind, point = clue
            clues.append(dict(handle=row['handle'], floor=_floor(row), kind=kind, point=point))
    floors = sorted({_floor(row) or '未标层模型区' for row in objects if row.get('type') == 'TDbWall'})
    unresolved = {
        'openings': {'question':'核对门窗用途、外门类别与逐樘来源。',
                     'handles':[r['handle'] for r in objects if r.get('type') in ('TDbOpening','TDbCornerWin')]},
        'holeRegions': {'question':'逐层确认厨房与卫生间边界、用途、孔型和数量；无厨房或无湿区须有来源。',
                        'floors':floors, 'kitchenClues':clues},
        'datums': {'question':'核实标高测点、楼层及来源。',
                   'handles':[r['handle'] for r in objects if r.get('type')=='TDbSymbElevation']},
        'offsetWallAxes': {'question':'逐墙核定偏心、轴位及控制依据。', 'wallHints':summary['offsetWallHints']},
        'bathroomExhaust': {'question':'逐室核定可用外窗、暗卫或实墙排放。',
                           'rooms':[dict(id=r['id'],floor=r.get('floor'),doors=r.get('doors',[]))
                                    for r in depth['bathrooms']]},
    }
    return dict(draft=True, sourceSHA256=source_sha, openings={'doors':{}}, holeRegions=[],
                datums=[], offsetWallAxes=[], bathroomExhaust=[], pendingDecisions=[], toConfirm=unresolved)


def run_intake(source, output_dir, workspace=None):
    from source_plan_host import SourcePlanSession

    source = Path(source).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    skill = Path(__file__).resolve().parents[1]
    ws = Path(workspace).resolve() if workspace else skill

    step_out = output_dir / ('survey-' + uuid.uuid4().hex[:8])
    handles_txt = output_dir / 'survey-handles.txt'
    handles_txt.write_text('*\n', encoding='utf-8')
    try:
        with SourcePlanSession(ws) as cad:
            cad.execute('survey', source, step_out, extra=[handles_txt])
    finally:
        handles_txt.unlink(missing_ok=True)

    survey_data = read(step_out / 'survey.json')
    opening_lists = [p.read_text('utf-8-sig', errors='ignore') for p in sorted(step_out.glob('list-*.txt'))]
    source_sha = digest(source)
    summary, markdown = build_intake_report(source_sha, survey_data, opening_lists)
    summary['surveyDirectory'] = str(step_out)
    plan_draft = build_plan_draft(source_sha, survey_data, summary, skill_root=skill)
    basis_draft = build_review_basis_draft(source_sha, survey_data, summary, plan_draft)
    basis_draft['sourceSurvey'] = str((step_out / 'survey.json').resolve())
    p0_draft = build_p0_draft(source_sha, survey_data, summary)
    write_new(output_dir / 'p0-evidence-draft.json', p0_draft)
    markdown += '\n## P0 独立依据草稿\n\n逐项核实 p0-evidence-draft.json 的原图句柄与楼层，' \
        '定案后另存正式依据并登记路径、SHA-256。\n\n'
    markdown += '\n'.join('- ' + item['question'] for item in p0_draft['toConfirm'].values()) + '\n'
    write_new(output_dir / 'intake-summary.json', summary)
    write_new(output_dir / 'plan-draft.json', plan_draft)
    write_new(output_dir / 'review-basis-draft.json', basis_draft)
    (output_dir / 'intake-confirmation.md').write_text(markdown, encoding='utf-8')
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--workspace-root', type=Path)
    args = parser.parse_args(argv)
    summary = run_intake(args.source, args.output_dir, args.workspace_root)
    out_dir = args.output_dir.resolve()
    print(json.dumps({
        'sourceSHA256': summary['sourceSHA256'],
        'wallCount': summary['wallCount'],
        'openingCount': summary['openingCount'],
        'blankOpeningCount': summary['blankOpeningCount'],
        'openingConflictCount': len(summary['openingConflicts']),
        'compositeAdjacencyCount': len(summary['compositeOpeningAdjacencies']),
        'elevationSymbolCount': summary['elevationSymbolCount'],
        'stairCount': summary['stairCount'],
        'summaryJson': str(out_dir / 'intake-summary.json'),
        'confirmationMd': str(out_dir / 'intake-confirmation.md'),
        'planDraftJson': str(out_dir / 'plan-draft.json'),
        'reviewBasisDraftJson': str(out_dir / 'review-basis-draft.json'),
        'p0EvidenceDraftJson': str(out_dir / 'p0-evidence-draft.json'),
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
