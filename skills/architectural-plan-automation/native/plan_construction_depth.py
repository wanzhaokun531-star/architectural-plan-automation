"""Verify construction-plan depth rules: template bottom strip, titles/areas, PD1~PD3, stairs/steps, drainage, and paper collisions."""
from collections import Counter, defaultdict
import math
from pathlib import Path
import re

from plan_runtime_identity import digest, read

CONTRACT = 'plan.construction-depth.v1'
CROSS_FLOOR_TOLERANCE_MM = 20.0
DEFAULT_RAINWATER_RADIUS_MM = 55.0
TEMPLATE_DWG = '平面标注.dwg'
AC_LAYER = 'J-空调机位'
AC_LAYER_ACI = 120
KB_LAYER = 'J-PM-厨卫'
KB_LAYER_ACI = 33
WATER_HEATER_LAYER = 'A-电气专业设备'
WATER_HEATER_LAYER_ACI = 33
SECTION2_WATER_HEATER_BOX_DONOR = '1AD6'
SECTION2_WATER_HEATER_TEXT_DONOR = '1AD5'
BOTTOM_STRIP_BLOCKS = ('fg54455445', 'gf454543', 'A$C908d61bb')
BOTTOM_STRIP_DONORS = {'horizontal': '1648', 'vertical': '17E3'}
SECTION2_HOLE_BLOCK_DONORS = {
    'KD1': '1AB8', 'KD2': '1AB8', 'KD3': '1AB8',
    'PD1': '1ABA', 'PD2': '1ABA', 'PD3': '1ABA',
}
SECTION2_CALLOUT_DONORS = {
    'KD1': '1AB9', 'KD2': '1AD3', 'KD3': '1AD8',
    'PD1': '1ABC', 'PD2': '1ABD', 'PD3': '1ACC',
}
SECTION2_AC_UNIT_DONORS = {
    'cabinet': '1AEC',
    'wallMount': '1AB0',
    'outdoorLowSingle': '1AB1',
    'outdoorSingle': '1AB2',
    'outdoorDouble': '1AB7',
}
SECTION2_RAINWATER_CALLOUT_DONOR = '1ABC'
BOTTOM_STRIP_DEFAULT_BOXES = {
    'horizontal': [18.0, 7.6, 523.5],
    'vertical': [18.0, 7.6, 80.0, 412.0],
}
SECTION2_AC_BLOCKS = (
    '空调柜机', '空调挂机', '低位空调机', '高位空调机', 'FGGG',
    'LH-A-留洞-常规模型-空调孔 - KT2-778785-A-CT-F03-三层平面图_XX_',
)
SECTION2_KB_BLOCKS = ('A$C17957AA0',)

_CN_NUM = {
    2: '二', 3: '三', 4: '四', 5: '五', 6: '六',
    7: '七', 8: '八', 9: '九', 10: '十', 11: '十一', 12: '十二',
}
_PIPE_RE = re.compile(r'^Y([1-9][0-9]*)$')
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
            by_tag[tag].append(item)
            if pipes is not None and not item.get('freeDrainage'):
                label = _pipe_annotation(item)[1] if pt else None
                matched = any(
                    p['tag'] == tag and (
                        not pt or
                        (p.get('insertion') and math.dist(p['insertion'], label[:2]) <= tol_mm) or
                        (p['center'] and math.dist(p['center'], pt[:2]) <= 800.0)
                    )
                    for p in pipes
                )
                if not matched:
                    add_issue('rainwater-pipe-missing', tag, f'第 {floor} 层缺雨水立管标注 {tag}')
            if pt and obstacles:
                from shapely.geometry import Point
                pipe_disk = Point(pt[0], pt[1]).buffer(25.0)
                for obs in obstacles:
                    if pipe_disk.intersects(obs['geom']):
                        add_issue('rainwater-pipe-conflict', tag, f'第 {floor} 层雨水立管 {tag} 与 {obs["label"]} 冲突')
        for tag, items in sorted(by_tag.items()):
            active_items = [i for i in items if not i.get('offsetBasis')]
            if len(items) >= 2 and len(active_items) == len(items):
                local_pts = []
                missing_origin = False
                for i in items:
                    lp = i.get('localPoint')
                    if isinstance(lp, (list, tuple)) and len(lp) >= 2:
                        local_pts.append([float(lp[0]), float(lp[1])])
                        continue
                    pt = i.get('point')
                    if not (isinstance(pt, (list, tuple)) and len(pt) >= 2):
                        continue
                    if has_floor_origins:
                        org = _resolve_floor_origin(floor_origins, i.get('floor'))
                        if org is None:
                            add_issue('rainwater-pipe-misaligned', tag, f'第 {i.get("floor")} 层缺少 floorOrigins 基准坐标，无法验证 {tag} 跨层对齐')
                            missing_origin = True
                            break
                        local_pts.append([float(pt[0]) - org[0], float(pt[1]) - org[1]])
                    else:
                        local_pts.append([float(pt[0]), float(pt[1])])
                if not missing_origin and len(local_pts) >= 2:
                    dx = max(p[0] for p in local_pts) - min(p[0] for p in local_pts)
                    dy = max(p[1] for p in local_pts) - min(p[1] for p in local_pts)
                    if math.hypot(dx, dy) > tol_mm:
                        add_issue(
                            'rainwater-pipe-misaligned',
                            tag,
                            f'雨水立管 {tag} 跨层局部坐标偏移 {round(math.hypot(dx, dy), 1)} mm 超过 {tol_mm} mm，缺转折依据',
                        )
    return issues


_TB_TOKENS = ('工程名称', '图纸名称', '图号', '设计单位', '审核', '校对', '建设单位', '项目名称')
_WIDE_PLAIN_DOOR_RE = re.compile(r'^M(?:1[5-9]|2[0-9])\d{2}')


def _is_bottom_strip(texts, block_name, sections_norm):
    joined = ' '.join(_norm(t) for t in texts)
    hits = sum(1 for sec in sections_norm if sec in joined)
    return hits >= min(2, len(sections_norm)) or block_name in BOTTOM_STRIP_BLOCKS


def _collect_bottom_strips(model_rows, paper_data, required_sections):
    """Find template bottom-strip block instances in Model Space and Paper Space separately."""
    sections_norm = [_norm(s) for s in required_sections if _norm(s)]

    model_strips = []
    for row in model_rows or ():
        if row.get('type') == 'AcDbBlockReference':
            texts = row.get('blockTexts') or []
            bname = row.get('blockName', '')
            if _is_bottom_strip(texts, bname, sections_norm):
                model_strips.append({
                    'handle': row.get('handle', ''),
                    'layer': row.get('layer', ''),
                    'childLayers': list(row.get('blockChildLayers') or ()),
                    'texts': list(texts),
                })

    paper_strips = []
    if isinstance(paper_data, dict):
        for layout, info in paper_data.items():
            for blk in (info or {}).get('blocks', ()):
                texts = blk.get('texts') or []
                bname = blk.get('blockName', '')
                if _is_bottom_strip(texts, bname, sections_norm):
                    paper_strips.append({
                        'layout': layout,
                        'handle': blk.get('handle', ''),
                        'layer': blk.get('layer', ''),
                        'childLayers': list(blk.get('childLayers') or ()),
                        'texts': list(texts),
                    })
    return model_strips, paper_strips


def _collect_model_titleblocks(model_rows, required_sections):
    """Find independent frame/titleblock block instances in Model Space (excluding bottom strips)."""
    sections_norm = [_norm(s) for s in required_sections if _norm(s)]
    titleblocks = []
    for row in model_rows or ():
        if row.get('type') != 'AcDbBlockReference':
            continue
        texts = row.get('blockTexts') or ()
        bname = str(row.get('blockName') or '')
        layer = str(row.get('layer') or '')
        if _is_bottom_strip(texts, bname, sections_norm):
            continue
        joined_texts = ' '.join(_norm(t) for t in texts)
        tb_hits = sum(1 for tok in _TB_TOKENS if tok in joined_texts)
        name_or_layer_hit = any(
            tok in bname.lower() or tok in layer.lower()
            for tok in ('title', '图签', '图框', 'pub_title', 'a-模型图幅')
        )
        if name_or_layer_hit or bool(row.get('titleFields')) or tb_hits >= 2:
            titleblocks.append({
                'handle': row.get('handle', ''),
                'layer': layer,
                'blockName': bname,
                'texts': list(texts),
            })
    return titleblocks


def check_model(model_rows, paper_data, depth_spec, *, strict=False):
    """Run all 5 construction-depth model & paper-space rule gates."""
    issues = []
    pending_items = []
    spec = depth_spec or {}

    def add_issue(kind, obj, reason):
        issues.append({'check': kind, 'object': str(obj), 'detail': reason})

    all_texts = list(_iter_model_texts(model_rows))

    # 0. Strict anti-bypass completeness check (final=True)
    bs_check = spec.get('bottomStrip') or {}
    ta_check = spec.get('titleAndArea') or {}
    if strict:
        if bs_check.get('required', True):
            if not str(bs_check.get('doorJambText') or '').strip() or not str(bs_check.get('exteriorWallThicknessText') or '').strip():
                add_issue('depth-spec-incomplete', '底栏说明', '终版核验要求 bottomStrip 填写门垛（doorJambText）与外墙厚（exteriorWallThicknessText）说明')
        sheets_cfg = ta_check.get('sheets') or []
        if not sheets_cfg:
            add_issue('depth-spec-incomplete', '图名与面积', '终版核验缺少 titleAndArea.sheets 图名与面积核验清单')
        elif isinstance(paper_data, dict) and paper_data:
            covered = {s.get('layout') for s in sheets_cfg if s.get('layout')}
            for layout_name in paper_data:
                if layout_name not in covered:
                    add_issue('depth-spec-incomplete', layout_name, f'布局 {layout_name} 未纳入 titleAndArea.sheets 核验清单')
        from ac_room_coverage import classify_wet_or_drainage_room
        has_kb_room = False
        has_drain_room = False
        has_stair_room = False
        for row, val, _, _ in all_texts:
            if row.get('layer') != 'A-房间名称':
                continue
            if '楼梯' in val:
                has_stair_room = True
            cls = classify_wet_or_drainage_room(val)
            if cls in ('bath', 'kitchen'):
                has_kb_room = True
            elif cls in ('balcony', 'terrace'):
                has_drain_room = True
        native_stairs = [row for row in (model_rows or ()) if row.get('type') in ('TDbRectStair', 'TDbMultiStair')]
        has_stair_obj = bool(native_stairs)
        if has_kb_room and not spec.get('kitchenBathHoles'):
            add_issue('depth-spec-incomplete', '厨卫留洞', '模型存在卫生间/厨房房间，但 constructionDepth.kitchenBathHoles 为空')
        if has_drain_room and not spec.get('drainageZones'):
            add_issue('depth-spec-incomplete', '排水坡向', '模型存在阳台/露台，但 constructionDepth.drainageZones 为空')
        if (has_stair_obj or has_stair_room) and not spec.get('stairs'):
            add_issue('depth-spec-incomplete', '楼梯上下行', '模型存在楼梯对象或楼梯间，但 constructionDepth.stairs 为空')
        if spec.get('stairs') and 'topFloorStairToRoof' in spec and spec.get('topFloorStairToRoof') is None:
            add_issue('depth-spec-incomplete', '顶层楼梯去向', '终版核验须明确 topFloorStairToRoof（顶层楼梯是否继续上屋面 true/false），禁止留空')
        if has_stair_room and not spec.get('stairs') and not has_stair_obj and not spec.get('allowLineworkStair'):
            add_issue('stair-not-tianzheng-native', '楼梯', '检测到楼梯间，但模型无原生可编辑天正楼梯对象 TDbRectStair/TDbMultiStair，禁止沿用普通踏步线')
    else:
        native_stairs = [row for row in (model_rows or ()) if row.get('type') in ('TDbRectStair', 'TDbMultiStair')]
        if spec.get('requireNativeStair'):
            has_stair_room = any(row.get('layer') == 'A-房间名称' and '楼梯' in val for row, val, _, _ in all_texts)
            if has_stair_room and not spec.get('stairs') and not native_stairs and not spec.get('allowLineworkStair'):
                add_issue('stair-not-tianzheng-native', '楼梯', '检测到楼梯间，但模型无原生可编辑天正楼梯对象 TDbRectStair/TDbMultiStair，禁止沿用普通踏步线')

    # 1. Bottom strip (legend, elevation table, notes) visibility, separation from titleblock, & content
    bs = spec.get('bottomStrip') or {}
    if bs.get('required', True):
        req_secs = bs.get('requiredSections') or ['平面图例', '房间楼面标高表', '图纸说明']
        model_strips, paper_strips = _collect_bottom_strips(model_rows, paper_data, req_secs)
        single_source = bool(bs.get('singleSourceOnly', False))
        if single_source and model_strips and paper_strips:
            add_issue('bottom-strip-dual-source', '底栏', '模板底栏在模型空间与布局空间双源重复放置，须改单源放置（优先仅放布局空间）')
        elif not model_strips and not paper_strips:
            add_issue('bottom-strip-missing', '底栏', '未检出含平面图例/房间楼面标高表/图纸说明的模板底栏')
        else:
            active_strips = paper_strips or model_strips
            if bs.get('requireModelVisibility'):
                model_titleblocks = _collect_model_titleblocks(model_rows, req_secs)
                if not model_strips:
                    add_issue('bottom-strip-model-missing', '底栏', '模型空间未检出独立底栏块，打开 DWG 模型空间看不到图例/标高表/说明')
                if (bs.get('requireModelTitleblock', False) or (strict and bs.get('requireModelTitleblock', True))) and not model_titleblocks:
                    add_issue('titleblock-model-missing', '图框图签', '模型空间未检出独立图框/图签块，打开 DWG 模型空间看不到图幅与图签')
                if (strict or bs.get('requirePerSheetModelVisibility')) and not bs.get('allowSharedModelStrip'):
                    expected_sheets = len((spec.get('titleAndArea') or {}).get('sheets') or ())
                    if expected_sheets > 0 and len(model_strips) < expected_sheets:
                        add_issue('bottom-strip-model-count', '底栏', f'模型空间独立底栏块数量（{len(model_strips)}）少于图幅数（{expected_sheets}），部分楼层打开模型看不到底栏')
                    if expected_sheets > 0 and bs.get('requireModelTitleblock', strict) and len(model_titleblocks) < expected_sheets:
                        add_issue('titleblock-model-count', '图框图签', f'模型空间独立图框/图签块数量（{len(model_titleblocks)}）少于图幅数（{expected_sheets}），部分楼层打开模型看不到图框图签')
            if single_source and bs.get('preferredSpace') == 'paper' and paper_data is not None and not paper_strips:
                add_issue('bottom-strip-space', '底栏', '底栏未放置于布局纸空间')
            if bs.get('requireSeparateFromTitleblock', True):
                for st in model_strips + paper_strips:
                    st_blob = ' '.join(_norm(t) for t in st['texts'])
                    tb_hits = sum(1 for tok in _TB_TOKENS if tok in st_blob)
                    if tb_hits >= 2:
                        add_issue('bottom-strip-merged-with-titleblock', st.get('handle') or '底栏', '底栏说明图例与图框图签合并为同一总块，须拆分为各自独立可选块')
            combined_text = ' '.join(_norm(t) for st in active_strips for t in st['texts'])
            for sec in req_secs:
                if _norm(sec) not in combined_text:
                    add_issue('bottom-strip-section', sec, f'底栏缺少必要栏目：{sec}')
            grid_layer = bs.get('gridLayer')
            if grid_layer:
                reported_layers = [l for st in active_strips for l in st['childLayers']]
                if reported_layers and grid_layer not in reported_layers:
                    add_issue('bottom-strip-grid-layer', grid_layer, f'底栏表格线未使用规定图层 {grid_layer}')
            for key_label, val in (('门垛说明', bs.get('doorJambText')), ('外墙厚说明', bs.get('exteriorWallThicknessText'))):
                if val and _norm(val) not in combined_text:
                    add_issue('bottom-strip-notes', key_label, f'图纸说明缺少本项目 {key_label} 数值：{val}')
            used_codes = set(bs.get('requireLegendCodes') or ())
            for _, val, _, _ in all_texts:
                nv = _norm(val).upper()
                if _HOLE_RE.match(nv):
                    used_codes.add(nv)
                elif _PIPE_RE.match(nv):
                    used_codes.add('Y')
            for code in sorted(used_codes):
                if code == 'Y':
                    if not any(tok in combined_text for tok in ('雨水', '立管', '坡向')):
                        add_issue('bottom-strip-legend-coverage', '雨水/坡向', '图面含雨水立管/坡向标注，但底栏图例或说明中缺少雨水与坡向定义')
                elif _norm(code).upper() not in combined_text.upper():
                    add_issue('bottom-strip-legend-coverage', code, f'图面使用代号 {code}，但底栏图例中未检索到该条目')

    # 2. Title, S01 room-area ban, S06 sheet areas, and titleblock match
    for row in model_rows or ():
        if row.get('layer') == 'A-房间名称':
            for part in row.get('parts') or ():
                if _AREA_UNIT_RE.search(str(part.get('value') or '')):
                    add_issue('room-area-forbidden', row.get('handle', ''), f'房名标注内禁止出现面积：{part.get("value")}')
    ta = spec.get('titleAndArea') or {}
    for sheet in ta.get('sheets', ()):
        layout = sheet.get('layout', '')
        d_title = _norm(sheet.get('drawingTitle', ''))
        t_title = _norm(sheet.get('titleblockTitle', ''))
        if ta.get('requireTitleblockMatch', True) and d_title and t_title and d_title != t_title:
            add_issue('title-titleblock-mismatch', layout or d_title, f'图面图名「{sheet.get("drawingTitle")}」与图签图纸名称「{sheet.get("titleblockTitle")}」不一致')
        info = (paper_data or {}).get(layout) or {}
        paper_texts = info.get('texts', ())
        blocks = info.get('blocks', ())
        native_titles = [row for row in paper_texts if row.get('type') == 'TDbDrawingName']
        title_rows = native_titles or [row for row in paper_texts
                                       if row.get('type') in ('AcDbText', 'AcDbMText', 'TDbText')]
        titles = {_norm(value) for row in title_rows for value in row.get('texts', ())}
        if d_title and d_title not in titles:
            add_issue('title-titleblock-mismatch', layout, f'布局 {layout} 未读回图面图名「{d_title}」')
        block_titles = {_norm(value) for block in blocks for value in _read_block_titles(block)}
        if t_title and t_title not in block_titles:
            add_issue('title-titleblock-mismatch', layout, f'布局 {layout} 图签块中未读回预期图纸名称「{t_title}」')
        areas = {_area_text(line) for row in (*paper_texts, *blocks) for value in row.get('texts', ())
                 for line in value.splitlines()}
        areas.update(_area_text(value) for value in info.get('modelAreaTexts', ()))
        if sheet.get('isRoof'):
            if sheet.get('areaTexts'):
                add_issue('roof-area-forbidden', layout, '屋顶平面不应列写建筑面积指标')
        else:
            for area_val in sheet.get('areaTexts', ()):
                if _area_text(area_val) not in areas:
                    add_issue('sheet-area-mismatch', layout or area_val, f'布局 {layout} 缺少预期建筑面积文本：{area_val}')

    # 3. Kitchen & bath holes (PD1~PD3) and AC KD1~KD3 native symbol & Section 2 layer check
    hole_annots = []
    kd_annots = []
    for row, val, bounds, ctr in all_texts:
        nv = _norm(val).upper()
        if nv in ('PD1', 'PD2', 'PD3'):
            hole_annots.append({'handle': row.get('handle', ''), 'type': row.get('type', ''), 'layer': row.get('layer', ''), 'code': nv, 'center': ctr, 'bounds': bounds})
        elif row.get('type') != 'AcDbBlockReference' and nv in ('KD1', 'KD2', 'KD3'):
            kd_annots.append({'handle': row.get('handle', ''), 'type': row.get('type', ''), 'layer': row.get('layer', ''), 'code': nv, 'center': ctr, 'bounds': bounds})
    matched_by_wall = defaultdict(list)
    req_native_sym = bool(spec.get('requireTemplateNativeSymbols'))
    req_sec2_layers = bool(spec.get('requireSection2Layers'))
    if req_native_sym and not spec.get('allowGenericAcSymbols'):
        for ka in kd_annots:
            if ka['type'] not in ('TDbSymbComposing', 'TDbSymbMultiLeader'):
                add_issue('symbol-not-template-native', f'{ka["handle"]}:{ka["code"]}', f'{ka["code"]} 须采用模板原生天正标注对象（TDbSymbComposing/TDbSymbMultiLeader），禁止普通文字替身')
    if req_sec2_layers:
        for ka in kd_annots:
            if ka['layer'] != AC_LAYER:
                add_issue('symbol-layer-mismatch', f'{ka["handle"]}:{ka["code"]}', f'{ka["code"]} 须按第二部分归入 {AC_LAYER} 图层，当前为 {ka["layer"] or "空"}')
        for row in model_rows or ():
            if row.get('type') == 'AcDbBlockReference':
                bname = re.sub(r'^\$\d+\$', '', str(row.get('blockName') or ''))
                layer = str(row.get('layer') or '')
                if bname in SECTION2_AC_BLOCKS and layer != AC_LAYER:
                    add_issue('symbol-layer-mismatch', row.get('handle') or bname, f'空调块 {bname} 须归入 {AC_LAYER} 图层，当前为 {layer or "空"}')
                elif bname in SECTION2_KB_BLOCKS and layer != KB_LAYER:
                    add_issue('symbol-layer-mismatch', row.get('handle') or bname, f'厨卫留洞块 {bname} 须归入 {KB_LAYER} 图层，当前为 {layer or "空"}')
    for item in spec.get('kitchenBathHoles', ()):
        code = _norm(item.get('code', '')).upper()
        if item.get('pending'):
            reason = str(item.get('pendingReason') or '').strip()
            if not reason:
                add_issue('kb-hole-missing', f'{item.get("room", "")}:{code}', f'{code} 标记待核时须写明待确认原因')
            pending_items.append({'floor': item.get('floor'), 'room': item.get('room'), 'code': code, 'reason': reason})
            continue
        pt = item.get('point')
        matches = [
            a for a in hole_annots
            if a['code'] == code and (
                not pt or (a['center'] is not None and math.hypot(a['center'][0] - pt[0], a['center'][1] - pt[1]) <= 1500.0)
            )
        ]
        if not matches:
            add_issue('kb-hole-missing', f'{item.get("room", "")}:{code}', f'第 {item.get("floor")} 层 {item.get("room", "")} 缺少 {code} 留洞标注')
        else:
            if req_native_sym and not any(m['type'] in ('TDbSymbComposing', 'TDbSymbMultiLeader') for m in matches):
                add_issue('symbol-not-template-native', f'{item.get("room", "")}:{code}', f'{code} 须采用模板原生天正标注对象（TDbSymbComposing/TDbSymbMultiLeader），禁止普通文字替身')
            if req_sec2_layers and not any(m['layer'] == KB_LAYER for m in matches):
                add_issue('symbol-layer-mismatch', f'{item.get("room", "")}:{code}', f'{code} 须按第二部分归入 {KB_LAYER} 图层，当前为 {matches[0]["layer"] or "空"}')
            if item.get('wall'):
                matched_by_wall[(item.get('floor'), item.get('wall'))].append((code, matches[0]))
    for (fl, wall), entries in matched_by_wall.items():
        pd23 = [(c, m) for c, m in entries if c in ('PD2', 'PD3')]
        if len(pd23) >= 2:
            handles = {m['handle'] for _, m in pd23}
            pts = [m['center'] for _, m in pd23 if m['center'] is not None]
            if len(handles) < len(pd23) or (len(pts) >= 2 and math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]) < 50.0):
                add_issue('kb-hole-merged-leader', f'{fl}:{wall}', f'第 {fl} 层同墙 {wall} 上的 PD2 与 PD3 须分孔分别引注，不得合用同一点位')

    # 3a-2. Kitchen water heater placement & mandatory sync PD2 check + bathroom PD1 window-center check
    openings_by_handle = {str(r.get('handle') or '').upper(): r for r in (model_rows or ()) if r.get('type') == 'TDbOpening'}
    wh_list = spec.get('waterHeaters') or ()
    if spec.get('requireKitchenWaterHeater') and not wh_list:
        add_issue('water-heater-missing', '热水器', '厨房须靠墙角布置热水器位（waterHeaters）并同步补充燃气孔 PD2')
    non_pending_pd2_floors = {
        item.get('floor')
        for item in spec.get('kitchenBathHoles', ())
        if _norm(item.get('code', '')).upper() == 'PD2' and not item.get('pending')
    }
    wh_box_rows = [
        r for r in (model_rows or ())
        if r.get('layer') == WATER_HEATER_LAYER and _valid_bounds(r.get('bounds'))
    ]
    wh_r_texts = [
        (row, ctr) for row, val, _, ctr in all_texts
        if _norm(val).upper() == 'R' and ctr is not None
    ]
    for wh in wh_list:
        wpt = wh.get('center')
        wfl = wh.get('floor')
        if wpt and len(wpt) >= 2:
            found_box = any(
                _center(r['bounds']) is not None and math.hypot(_center(r['bounds'])[0] - wpt[0], _center(r['bounds'])[1] - wpt[1]) <= 800.0
                for r in wh_box_rows
            )
            found_r = any(
                math.hypot(ctr[0] - wpt[0], ctr[1] - wpt[1]) <= 800.0
                for _, ctr in wh_r_texts
            )
            if not (found_box or found_r):
                add_issue('water-heater-missing', f'第{wfl}层热水器', f'第 {wfl} 层厨房热水器（1AD6/R）未在预期墙角位置落图')
        if wfl not in non_pending_pd2_floors:
            add_issue('water-heater-missing-pd2', f'第{wfl}层PD2', f'第 {wfl} 层已布置厨房热水器，须同步补充非待核燃气排气孔 PD2')
    for item in spec.get('kitchenBathHoles', ()):
        if item.get('pending'):
            continue
        code = _norm(item.get('code', '')).upper()
        win_h = str(item.get('windowHandle') or '').upper()
        if code == 'PD1' and win_h:
            op_row = openings_by_handle.get(win_h)
            pt = item.get('point')
            if op_row is None:
                add_issue('kb-hole-not-on-window', f'{item.get("room", "")}:PD1', f'卫生间 PD1 指定的窗户对象 {win_h} 未找到')
            elif pt:
                # A caption can extend far beyond the jambs and shift the entity bounds.
                jambs = (op_row.get('grips') or [])[1:3]
                wctr = _center(jambs)
                if 'approvedWindowSegment' in item:
                    # The independent P1 check verifies ownership and the actual opening.
                    wctr = _center(item['approvedWindowSegment'])
                if wctr is None:
                    add_issue('kb-hole-not-on-window', f'{win_h}:PD1', '缺少可测的窗洞两端夹点或已确认窗段。')
                elif math.hypot(wctr[0] - pt[0], wctr[1] - pt[1]) > 250.0:
                    add_issue('kb-hole-not-on-window', f'{item.get("room", "")}:PD1', f'卫生间 PD1 未居中置于窗户 {win_h} 上（偏移 {round(math.hypot(wctr[0] - pt[0], wctr[1] - pt[1]), 1)} mm）')

    # 3b. Entry door FMD check
    for door_item in spec.get('entryDoorFMD', ()):
        if door_item.get('pending'):
            reason = str(door_item.get('pendingReason') or '').strip()
            if not reason:
                add_issue('entry-door-not-fmd', door_item.get('handle') or door_item.get('location', '入户门'), '入户防盗门标记待核时须写明待确认原因')
            pending_items.append({'floor': door_item.get('floor', 1), 'room': door_item.get('location', '入户门'), 'code': 'FMD', 'reason': reason})
            continue
        dh = str(door_item.get('handle') or '').upper()
        dpt = door_item.get('point')
        op_row = openings_by_handle.get(dh)
        if op_row is None and dpt:
            op_row = next(
                (r for r in openings_by_handle.values()
                 if _valid_bounds(r.get('bounds')) and _center(r.get('bounds')) is not None
                 and math.hypot(_center(r.get('bounds'))[0] - dpt[0], _center(r.get('bounds'))[1] - dpt[1]) <= 1200.0),
                None,
            )
        if op_row is None:
            add_issue('entry-door-not-fmd', dh or door_item.get('location', '入户门'), '未找到入户防盗门 TDbOpening 对象')
            continue
        cand_labels = []
        if op_row.get('openingLabel'):
            cand_labels.append(_norm(op_row['openingLabel']).upper())
        for part in op_row.get('parts') or ():
            if part.get('kind', 'text') == 'text' and part.get('value'):
                cand_labels.append(_norm(part['value']).upper())
        exp_code = _norm(door_item.get('expectedCode') or '').upper()
        if not any(lbl.startswith('FMD') for lbl in cand_labels):
            add_issue('entry-door-not-fmd', dh or ','.join(cand_labels), f'入户门未使用 FMD 防盗门编号（当前：{cand_labels or ["空"]}）')
        elif exp_code and exp_code not in cand_labels:
            add_issue('entry-door-not-fmd', dh or exp_code, f'入户防盗门编号与约定不符：期望 {exp_code}，当前 {cand_labels}')
    if strict and not spec.get('entryDoorFMD') and not spec.get('allowNoEntryDoorFMD'):
        for op_h, op_row in openings_by_handle.items():
            labels = []
            if op_row.get('openingLabel'):
                labels.append(_norm(op_row['openingLabel']).upper())
            for part in op_row.get('parts') or ():
                if part.get('kind', 'text') == 'text' and part.get('value'):
                    labels.append(_norm(part['value']).upper())
            if any(lbl.startswith('FMD') for lbl in labels):
                continue
            grips = op_row.get('grips') or ()
            wide_by_grips = (
                len(grips) >= 3
                and isinstance(grips[1], (list, tuple)) and len(grips[1]) >= 2
                and isinstance(grips[2], (list, tuple)) and len(grips[2]) >= 2
                and math.hypot(grips[2][0] - grips[1][0], grips[2][1] - grips[1][1]) >= 1500.0
                and any(lbl.startswith('M') for lbl in labels)
            )
            wide_by_code = any(_WIDE_PLAIN_DOOR_RE.match(lbl) for lbl in labels)
            if wide_by_code or wide_by_grips:
                add_issue('entry-door-not-fmd', op_h or ','.join(labels), f'终版检出大宽度普通门号 {labels}，疑似主/次入户门未改为 FMD 防盗门或未纳入 entryDoorFMD 核对')

    # 4. Indoor stairs up/down & outdoor brick steps
    outdoor_step_zones = [
        (step.get('point'), max(1800.0, float(step.get('widthMM') or 0.0) * 0.55 + 600.0))
        for step in spec.get('outdoorSteps', ())
        if isinstance(step.get('point'), (list, tuple)) and len(step['point']) >= 2
    ]
    dir_texts = [
        (val.strip(), ctr)
        for row, val, _, ctr in all_texts
        if val.strip() in ('上', '下')
        and not (
            row.get('type') == 'TDbSymbArrow'
            and row.get('layer') == 'DIM_SYMB'
            and ctr is not None
            and any(math.hypot(ctr[0] - pt[0], ctr[1] - pt[1]) <= rad for pt, rad in outdoor_step_zones)
        )
    ]
    stairs_cfg = spec.get('stairs') or ()
    floors_in_stairs = [s.get('floor') for s in stairs_cfg if isinstance(s.get('floor'), (int, float))]
    max_stair_floor = max(floors_in_stairs) if floors_in_stairs and len(floors_in_stairs) == len(stairs_cfg) else None
    has_explicit_top = any(s.get('isTopFloor') for s in stairs_cfg)
    for stair in stairs_cfg:
        s_bounds = stair.get('bounds')
        if (strict or spec.get('requireNativeStair')) and not spec.get('allowLineworkStair') and not stair.get('allowLineworkStair'):
            sh = str(stair.get('handle') or '').upper()
            matched_native = any(
                (sh and str(ns.get('handle') or '').upper() == sh)
                or (
                    _valid_bounds(s_bounds) and _valid_bounds(ns.get('bounds'))
                    and _boxes_intersect(
                        [min(ns['bounds'][0][0], ns['bounds'][1][0]), min(ns['bounds'][0][1], ns['bounds'][1][1]),
                         max(ns['bounds'][0][0], ns['bounds'][1][0]), max(ns['bounds'][0][1], ns['bounds'][1][1])],
                        [min(s_bounds[0][0], s_bounds[1][0]), min(s_bounds[0][1], s_bounds[1][1]),
                         max(s_bounds[0][0], s_bounds[1][0]), max(s_bounds[0][1], s_bounds[1][1])],
                        pad=800.0,
                    )
                )
                for ns in native_stairs
            )
            if not matched_native:
                add_issue(
                    'stair-not-tianzheng-native',
                    stair.get('handle') or f'第{stair.get("floor")}层楼梯',
                    f'第 {stair.get("floor")} 层楼梯缺少对应天正原生楼梯对象（TDbRectStair/TDbMultiStair），禁止沿用普通踏步线',
                )
        explicit_top = bool(stair.get('isTopFloor'))
        inferred_top = (
            spec.get('topFloorStairToRoof') is False
            and not has_explicit_top
            and max_stair_floor is not None
            and stair.get('floor') == max_stair_floor
        )
        forbid_up = (
            explicit_top and (stair.get('goesToRoof') is False or (stair.get('goesToRoof') is None and spec.get('topFloorStairToRoof') is False))
        ) or (inferred_top and stair.get('goesToRoof') is not True)
        if forbid_up:
            up_hits = [
                1 for v, c in dir_texts
                if v == '上' and (not _valid_bounds(s_bounds) or _point_in_bounds(c, s_bounds, margin=600.0))
            ]
            if '上' in (stair.get('expectedDirections') or ()) or up_hits:
                add_issue('stair-direction-unexpected', stair.get('handle', '顶层楼梯'), '顶层不上屋面楼梯禁止标“上”，仅标“下”')
        for direction in stair.get('expectedDirections', ()):
            hits = [
                1 for v, c in dir_texts
                if v == direction and (not _valid_bounds(s_bounds) or _point_in_bounds(c, s_bounds, margin=600.0))
            ]
            if not hits:
                add_issue('stair-direction-missing', stair.get('handle', '楼梯'), f'第 {stair.get("floor")} 层楼梯缺少“{direction}”方向标识')
            elif len(hits) > 1:
                add_issue('stair-direction-duplicate', stair.get('handle', '楼梯'), f'第 {stair.get("floor")} 层楼梯“{direction}”标识重复（{len(hits)} 处），疑似叠画')

    for step in spec.get('outdoorSteps', ()):
        pt = step.get('point')
        step_w = float(step.get('widthMM') or 0.0)
        note_radius = max(1800.0, step_w * 0.55 + 600.0)
        dim_radius = max(2500.0, step_w * 0.65 + 1000.0)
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
            dim_tokens = []
            for row, val, _, ctr in all_texts:
                if not pt or (ctr is not None and math.hypot(ctr[0] - pt[0], ctr[1] - pt[1]) <= dim_radius):
                    dim_tokens.append(_norm(val))
            for dim_row in model_rows or ():
                if dim_row.get('type') != 'TDbDimension2':
                    continue
                dbnd = dim_row.get('bounds')
                near_dim = False
                if not pt:
                    near_dim = True
                elif _valid_bounds(dbnd):
                    x0, y0 = min(dbnd[0][0], dbnd[1][0]), min(dbnd[0][1], dbnd[1][1])
                    x1, y1 = max(dbnd[0][0], dbnd[1][0]), max(dbnd[0][1], dbnd[1][1])
                    dx = 0.0 if x0 <= pt[0] <= x1 else min(abs(pt[0] - x0), abs(pt[0] - x1))
                    dy = 0.0 if y0 <= pt[1] <= y1 else min(abs(pt[1] - y0), abs(pt[1] - y1))
                    near_dim = (math.hypot(dx, dy) <= dim_radius)
                if near_dim:
                    for part in dim_row.get('parts') or ():
                        if part.get('value'):
                            dim_tokens.append(_norm(part['value']))
                    for mv in dim_row.get('dimensionValues') or ():
                        try:
                            dim_tokens.append(str(int(round(float(mv)))))
                        except (TypeError, ValueError):
                            pass
                    if not dim_row.get('dimensionValues') and not dim_row.get('parts'):
                        dg = dim_row.get('grips') or []
                        if len(dg) >= 5:
                            n_seg = (len(dg) - 3) // 2 if (len(dg) - 3) % 2 == 0 else (len(dg) - 6) // 2
                            if n_seg >= 1 and 2 + n_seg < len(dg):
                                for gi in range(n_seg):
                                    p_a, p_b = dg[2 + gi], dg[3 + gi]
                                    seg_len = math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1])
                                    if seg_len > 1.0:
                                        dim_tokens.append(str(int(round(seg_len))))
            blob = ' '.join(dim_tokens)
            for dim_key, label in (('widthMM', '台阶宽度'), ('treadWidthMM', '单级踏面宽'), ('landingDepthMM', '入口平台进深')):
                d_val = step.get(dim_key)
                if d_val is not None:
                    expected_str = str(int(round(float(d_val))))
                    if expected_str not in blob:
                        add_issue('outdoor-step-dims-missing', f'{step.get("location", "室外台阶")}:{label}', f'室外台阶缺少{label}局部尺寸：{expected_str} mm')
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
            elif req_native_step and not any(r.get('type') == 'TDbSymbArrow' for r, t in nearby_rows if t == '上'):
                add_issue('symbol-not-template-native', step.get('location', '室外台阶'), '室外台阶“上”方向箭头须采用天正原生 TDbSymbArrow 对象')
            if any('一等分高' in t for t in nearby_texts):
                add_issue('outdoor-step-single-riser', step.get('location', '室外台阶'), '单级踏步（N=1）禁止写“一等分高”')
        elif risers >= 2:
            expected_note = step.get('materialOverride') or f'砖砌踏步，{_cn_int(int(risers))}等分高'
            norm_exp = _norm(expected_note).replace(',', '，')
            note_hits = [r for r, t in nearby_rows if norm_exp in t.replace(',', '，')]
            if not note_hits:
                add_issue('outdoor-step-note', step.get('location', '室外台阶'), f'室外台阶缺少预期引注：{expected_note}')
            elif req_native_step and not any(r.get('type') in ('TDbSymbMultiLeader', 'TDbSymbComposing') for r in note_hits):
                add_issue('symbol-not-template-native', step.get('location', '室外台阶'), f'室外台阶“{expected_note}”引注须采用天正原生 TDbSymbMultiLeader/TDbSymbComposing 对象')
            if req_native_step:
                arrow_hits = [
                    r for r in (model_rows or ())
                    if r.get('type') == 'TDbSymbArrow' and (
                        not pt or (_valid_bounds(r.get('bounds')) and _center(r['bounds']) is not None and math.hypot(_center(r['bounds'])[0] - pt[0], _center(r['bounds'])[1] - pt[1]) <= note_radius)
                    )
                ]
                if not arrow_hits:
                    add_issue('symbol-not-template-native', step.get('location', '室外台阶'), '室外台阶方向箭头须采用天正原生 TDbSymbArrow 对象，禁止普通多段线与文字替身')

    # 5. Drainage slopes & rainwater standpipe sequence
    slope_texts = [(_norm(val), ctr) for row, val, _, ctr in all_texts if _is_slope_text(val, row)]
    for zone in spec.get('drainageZones', ()):
        z_name = zone.get('name', '排水区')
        s_el, e_el = zone.get('startElevation'), zone.get('endElevation')
        if isinstance(s_el, (int, float)) and isinstance(e_el, (int, float)) and s_el <= e_el:
            add_issue('drainage-reverse-slope', z_name, f'第 {zone.get("floor")} 层 {z_name} 起点标高 ({s_el}) 不高于终点 ({e_el})，存在反坡')
        if zone.get('freeDrainage'):
            continue
        exp_slope = _norm(zone.get('slope', ''))
        zb = zone.get('bounds')
        if exp_slope:
            if not any(
                s == exp_slope and (not _valid_bounds(zb) or _point_in_bounds(ctr, zb, margin=800.0))
                for s, ctr in slope_texts
            ):
                add_issue('drainage-slope-missing', z_name, f'第 {zone.get("floor")} 层 {z_name} 缺少坡度标注 {exp_slope}')

    obstacles = []
    from shapely.geometry import LineString, box as sbox
    for row in model_rows or ():
        if row.get('type') == 'TDbColumn' and _valid_bounds(row.get('bounds')):
            b = row['bounds']
            obstacles.append({'label': f'柱 {row.get("handle")}', 'geom': sbox(b[0][0], b[0][1], b[1][0], b[1][1])})
        elif row.get('type') == 'TDbOpening' and len(row.get('grips', ())) >= 3:
            g = row['grips']
            obstacles.append({'label': f'门窗 {row.get("handle")}', 'geom': LineString([g[1][:2], g[2][:2]])})

    pipes = extract_rainwater_pipes(model_rows)
    if req_native_sym and pipes:
        non_native_pipes = [p['tag'] for p in pipes if p.get('type') not in ('TDbSymbMultiLeader', 'TDbSymbComposing', 'TDbSymbArrow')]
        if non_native_pipes:
            add_issue('symbol-not-template-native', ','.join(sorted(set(non_native_pipes))), f'雨水立管 {sorted(set(non_native_pipes))} 未采用模板天正原生多引线/符号对象')
    pipe_issues = check_rainwater_sequence(
        pipes,
        floor_assignments=spec.get('rainwaterPipes'),
        floor_origins=spec.get('floorOrigins'),
        obstacles=obstacles,
    )
    issues.extend(pipe_issues)
    for zone in spec.get('drainageZones', ()):
        if zone.get('pending'):
            pending_items.append({'floor': zone.get('floor'), 'room': zone.get('name', ''), 'code': '排水/坡向', 'reason': str(zone.get('pendingReason') or '排水方案待核')})
            continue
        if zone.get('freeDrainage') or not zone.get('outlet'):
            continue
        outlet_tag = _norm(zone['outlet']).upper()
        if not any(p['tag'] == outlet_tag for p in pipes):
            add_issue('drainage-outlet-missing', zone.get('name', outlet_tag), f'排水区所指雨水立管 {outlet_tag} 未在图面落位')
    for pipe_item in spec.get('rainwaterPipes', ()):
        if pipe_item.get('pending'):
            pending_items.append({'floor': pipe_item.get('floor'), 'room': pipe_item.get('tag', ''), 'code': '雨水立管', 'reason': str(pipe_item.get('pendingReason') or '立管落点待核')})

    # 6. Roof SketchUp top-view overlay checklist & general pending items
    su_cfg = spec.get('roofSuOverlay') or {}
    if strict and 'roofSuOverlay' in spec and su_cfg.get('hasSuModel') is None:
        add_issue('depth-spec-incomplete', '屋顶SU核对', '终版核验须明确 roofSuOverlay.hasSuModel（true/false），禁止留空')
    if su_cfg.get('hasSuModel') is True:
        required_cats = ('主屋面', '偏屋低屋面', '栏顶/女儿墙', '下层可见投影')
        covered_cats = set(su_cfg.get('checkedCategories') or ()) | set(su_cfg.get('notApplicable') or ())
        for cat in required_cats:
            if cat not in covered_cats:
                add_issue('roof-su-overlay-incomplete', cat, f'存在 SU 模型时，屋顶正投影尚未核对“{cat}”分类（已核或标注不适用后方可放行）')

    for p_item in spec.get('pendingItems', ()):
        pending_items.append({
            'floor': p_item.get('floor'),
            'room': p_item.get('room') or p_item.get('object') or '',
            'code': p_item.get('code') or p_item.get('category') or '待核',
            'reason': str(p_item.get('reason') or p_item.get('pendingReason') or '').strip(),
        })

    return {
        'contract': CONTRACT,
        'verified': not issues,
        'issues': issues,
        'pendingItems': pending_items,
        'counts': dict(Counter(item['check'] for item in issues)),
        'rainwaterPipesFound': sorted({p['tag'] for p in pipes}),
    }


def check_print_collisions(plots_dir, drawing, model_rows, depth_spec=None):
    """Verify projected paper-space non-overlap for rainwater pipes, slopes, KD/PD, steps, and elevations."""
    import pymupdf
    from plotted_caption_heights import MM_PER_POINT, project

    plots = Path(plots_dir)
    receipt = read(plots / 'result.json')
    drawing_sha = digest(drawing)
    if receipt.get('sourceSHA256') != drawing_sha:
        raise ValueError('施工图深度实打检查与最终 DWG 指纹不符')
    layouts = receipt.get('layouts')
    if not isinstance(layouts, list) or not layouts or len(set(layouts)) != len(layouts):
        raise ValueError('纸面防撞实打图幅缺失或重复')
    products = receipt.get('products', {})
    if digest(plots / 'viewports.json') != products.get('viewports.json'):
        raise ValueError('纸面防撞实打视口指纹不符')
    views = read(plots / 'viewports.json')

    items = []
    for row, val, bounds, _ in _iter_model_texts(model_rows):
        if not _valid_bounds(bounds):
            continue
        nv = _norm(val)
        cat = None
        if _PIPE_RE.match(nv.upper()):
            cat = 'rainwater'
        elif _is_slope_text(val, row):
            cat = 'slope'
        elif _HOLE_RE.match(nv.upper()):
            cat = 'hole_label'
        elif '砖砌踏步' in nv:
            cat = 'step_note'
        elif row.get('type') == 'TDbSymbElevation':
            cat = 'elevation'
        elif row.get('type') == 'TDbOpening':
            cat = 'opening'
        if cat:
            items.append({'cat': cat, 'handle': row.get('handle', ''), 'value': val, 'bounds': bounds})
    for row in model_rows or ():
        if row.get('type') == 'TDbColumn' and _valid_bounds(row.get('bounds')):
            items.append({'cat': 'column', 'handle': row.get('handle', ''), 'value': 'TDbColumn', 'bounds': row['bounds']})

    conflict_pairs = {
        frozenset(('rainwater', 'slope')),
        frozenset(('hole_label', 'opening')),
        frozenset(('step_note', 'opening')),
        frozenset(('step_note', 'column')),
        frozenset(('elevation', 'opening')),
        frozenset(('elevation', 'step_note')),
        frozenset(('elevation', 'hole_label')),
    }

    clearance_mm = float((depth_spec or {}).get('minClearanceMM', 1.0))
    collisions = []
    for index, layout in enumerate(layouts, 1):
        pdf_path = plots / f'sheet-{index}.pdf'
        if not views.get(layout):
            raise ValueError(f'{layout} 缺少可用于纸面防撞的视口')
        if digest(pdf_path) != products.get(pdf_path.name):
            raise ValueError(f'{layout} 纸面防撞 PDF 指纹不符')
        with pymupdf.open(pdf_path) as doc:
            page_h = doc[0].rect.height * MM_PER_POINT
        for view in views.get(layout, ()):
            projected = []
            for it in items:
                pbox = project(it['bounds'], view, page_h)
                if pbox is None:
                    continue
                projected.append((it, (min(pbox[0], pbox[2]), min(pbox[1], pbox[3]), max(pbox[0], pbox[2]), max(pbox[1], pbox[3]))))
            for i, (a, ab) in enumerate(projected):
                for b, bb in projected[i + 1:]:
                    if frozenset((a['cat'], b['cat'])) not in conflict_pairs:
                        continue
                    if _boxes_intersect(ab, bb, pad=clearance_mm):
                        collisions.append({
                            'layout': layout,
                            'pair': [a['cat'], b['cat']],
                            'objects': [a['handle'], b['handle']],
                            'values': [a['value'], b['value']],
                            'detail': f'{layout} 纸面标注碰撞或净距不足 {clearance_mm:g} mm：{a["value"]}({a["handle"]}) 与 {b["value"]}({b["handle"]})',
                        })
    return {
        'verified': not collisions,
        'collisions': collisions,
        'drawingSHA256': drawing_sha,
        'checkedLayouts': layouts,
    }


_DEFAULT_HOLE_DIAM = {'PD1': 120.0, 'PD2': 80.0, 'PD3': 160.0}


def build_plan_fragment(depth_spec, plan_spec=None):
    """Validate constructionDepth rules before CAD write and build the SourcePlan job fragment."""
    spec = depth_spec or {}
    plan = plan_spec or {}
    bs = spec.get('bottomStrip') or {}
    ta = spec.get('titleAndArea') or {}

    if bs.get('required', True) and (bs.get('enforceNotesOnBuild') or not spec.get('isDraft')):
        if not str(bs.get('doorJambText') or '').strip():
            raise ValueError('bottomStrip.doorJambText 门垛说明未填写，禁止写图')
        if not str(bs.get('exteriorWallThicknessText') or '').strip():
            raise ValueError('bottomStrip.exteriorWallThicknessText 外墙厚说明未填写，禁止写图')

    for sheet in ta.get('sheets', ()):
        d_title = _norm(sheet.get('drawingTitle', ''))
        t_title = _norm(sheet.get('titleblockTitle', ''))
        if ta.get('requireTitleblockMatch', True) and d_title and t_title and d_title != t_title:
            raise ValueError(f'图名「{sheet.get("drawingTitle")}」与图签「{sheet.get("titleblockTitle")}」不一致')
        if sheet.get('isRoof') and sheet.get('areaTexts'):
            raise ValueError(f'屋顶平面 {sheet.get("layout", "")} 禁止列写建筑面积指标')

    for zone in spec.get('drainageZones', ()):
        s_el, e_el = zone.get('startElevation'), zone.get('endElevation')
        if isinstance(s_el, (int, float)) and isinstance(e_el, (int, float)) and s_el <= e_el:
            raise ValueError(f'排水区 {zone.get("name", "")} 存在反坡（{s_el} <= {e_el}）')

    for step in spec.get('outdoorSteps', ()):
        if step.get('isRamp'):
            continue
        risers = step.get('risers')
        if risers is None:
            continue
        if step.get('treadLines') is not None and int(risers) >= 2 and int(step['treadLines']) != int(risers) - 1:
            raise ValueError(f'室外台阶 {step.get("location", "")} 踏面数 {step["treadLines"]} 与踢面数 {risers}-1 不符（C03）')
        if int(risers) == 1 and '一等分高' in str(step.get('materialOverride') or ''):
            raise ValueError(f'单级踏步 {step.get("location", "")} 禁止出现“一等分高”')

    pipe_issues = check_rainwater_sequence(
        None,
        floor_assignments=spec.get('rainwaterPipes'),
        floor_origins=spec.get('floorOrigins'),
    )
    if pipe_issues:
        raise ValueError(' / '.join(i['detail'] for i in pipe_issues))

    layer_specs = [
        {'name': 'A-表格', 'aci': int(bs.get('gridACI', 50)), 'weight': 18},
        {'name': KB_LAYER, 'aci': KB_LAYER_ACI, 'weight': 18},
        {'name': WATER_HEATER_LAYER, 'aci': WATER_HEATER_LAYER_ACI, 'weight': 18},
        {'name': AC_LAYER, 'aci': AC_LAYER_ACI, 'weight': 18},
        {'name': 'A-楼梯标识', 'aci': 7, 'weight': 18},
        {'name': 'A-排水坡向', 'aci': 7, 'weight': 18},
        {'name': 'A-雨水立管', 'aci': 4, 'weight': 25},
    ]

    explicit_template = spec.get('constructionTemplateDwg') or plan.get('constructionTemplateDwg') or ''
    template_dwg = explicit_template or TEMPLATE_DWG
    is_std_template = (Path(template_dwg).name == TEMPLATE_DWG)
    req_hole_donor = (
        bool(spec.get('requireTemplateNativeSymbols'))
        and bool(explicit_template)
        and not spec.get('allowFallbackPrimitiveDraw')
    )
    req_pipe_donor = req_hole_donor
    holes = []
    for item in spec.get('kitchenBathHoles', ()):
        if item.get('pending') or not item.get('point'):
            continue
        code = _norm(item.get('code', '')).upper()
        donor = item.get('donor') or (SECTION2_CALLOUT_DONORS.get(code, '') if is_std_template else '')
        hole_block_donor = item.get('holeBlockDonor') or (SECTION2_HOLE_BLOCK_DONORS.get(code, '') if is_std_template else '')
        if req_hole_donor and not donor:
            raise ValueError(f'启用 requireTemplateNativeSymbols 且提供模板 DWG 时，厨卫留洞 {item.get("code", "")} 须填写模板对象句柄 donor')
        pt = [float(item['point'][0]), float(item['point'][1])]
        leader = item.get('leader') or [pt, [pt[0] + 600.0, pt[1] + 600.0], [pt[0] + 1000.0, pt[1] + 600.0]]
        label_at = item.get('labelAt') or [leader[-1][0] + 20.0, leader[-1][1] - 120.0]
        holes.append({
            'code': code,
            'layer': item.get('layer') or (AC_LAYER if code.startswith('KD') else KB_LAYER),
            'point': pt,
            'diameterMM': float(item.get('diameterMM') or _DEFAULT_HOLE_DIAM.get(code, 100.0)),
            'leader': leader,
            'labelAt': label_at,
            'textHeight': float(item.get('textHeight') or 250.0),
            'donor': donor,
            'holeBlockDonor': hole_block_donor,
            'rotation': float(item.get('rotation') or 0.0),
            'scale': float(item.get('scale') or 1.0),
        })

    arrows = []
    for stair in spec.get('stairs', ()):
        if stair.get('directionArrows'):
            for arr in stair['directionArrows']:
                arrows.append({
                    'kind': 'stair',
                    'value': arr.get('value', ''),
                    'layer': arr.get('layer') or 'A-楼梯标识',
                    'start': arr['start'],
                    'end': arr['end'],
                    'labelAt': arr.get('labelAt') or arr['end'],
                    'textHeight': float(arr.get('textHeight') or 250.0),
                    'donor': arr.get('donor') or '',
                })
        elif stair.get('arrowStart') and stair.get('arrowEnd'):
            dirs = stair.get('expectedDirections') or ['上']
            arrows.append({
                'kind': 'stair',
                'value': str(dirs[0]),
                'layer': stair.get('layer') or 'A-楼梯标识',
                'start': stair['arrowStart'],
                'end': stair['arrowEnd'],
                'labelAt': stair.get('labelAt') or stair['arrowEnd'],
                'textHeight': float(stair.get('textHeight') or 250.0),
                'donor': stair.get('donor') or '',
            })

    for step in spec.get('outdoorSteps', ()):
        if not step.get('point'):
            continue
        risers = step.get('risers')
        if step.get('isRamp'):
            note = step.get('materialOverride') or '坡道'
        elif risers == 1:
            note = '上'
        elif risers is not None and int(risers) >= 2:
            note = step.get('materialOverride') or f'砖砌踏步，{_cn_int(int(risers))}等分高'
        else:
            continue
        pt = [float(step['point'][0]), float(step['point'][1])]
        step_arrow = {
            'kind': 'step',
            'value': note,
            'arrowLabel': step.get('arrowLabel') or '上',
            'layer': step.get('layer') or 'DIM_SYMB',
            'start': pt,
            'end': step.get('endPoint') or [pt[0], pt[1] + 600.0],
            'labelAt': step.get('labelAt') or [pt[0] + 650.0, pt[1]],
            'textHeight': float(step.get('textHeight') or 250.0),
            'donor': step.get('donor') or '',
        }
        if step.get('noteLeader'):
            step_arrow['noteLeader'] = step['noteLeader']
        if step.get('noteDonor'):
            step_arrow['noteDonor'] = step['noteDonor']
        arrows.append(step_arrow)

    for zone in spec.get('drainageZones', ()):
        if zone.get('freeDrainage') or not (zone.get('arrowStart') and zone.get('arrowEnd')):
            continue
        arrows.append({
            'kind': 'slope',
            'value': str(zone.get('slope') or ''),
            'layer': zone.get('layer') or 'A-排水坡向',
            'start': zone['arrowStart'],
            'end': zone['arrowEnd'],
            'labelAt': zone.get('labelAt') or [
                (zone['arrowStart'][0] + zone['arrowEnd'][0]) * 0.5,
                (zone['arrowStart'][1] + zone['arrowEnd'][1]) * 0.5,
            ],
            'textHeight': float(zone.get('textHeight') or 250.0),
            'donor': zone.get('donor') or '',
        })

    pipes = []
    for pipe in spec.get('rainwaterPipes', ()):
        if pipe.get('freeDrainage') or not pipe.get('point'):
            continue
        pipe_donor = pipe.get('donor') or (SECTION2_RAINWATER_CALLOUT_DONOR if is_std_template else '')
        if req_pipe_donor and not pipe_donor:
            raise ValueError(f'启用 requireTemplateNativeSymbols 且提供模板 DWG 时，雨水立管 {pipe.get("tag", "")} 须填写模板对象句柄 donor')
        pt = [float(pipe['point'][0]), float(pipe['point'][1])]
        leader, label_at = _pipe_annotation(pipe)
        pipes.append({
            'tag': _norm(pipe.get('tag', '')).upper(),
            'layer': pipe.get('layer') or 'A-雨水立管',
            'point': pt,
            'radiusMM': float(pipe.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM),
            'leader': leader,
            'labelAt': label_at,
            'textHeight': float(pipe.get('textHeight') or 250.0),
            'donor': pipe_donor,
        })

    template_clones = list(spec.get('templateClones') or ())
    for ac_sym in spec.get('acSymbols', ()):
        pt = ac_sym.get('point')
        if not pt or len(pt) < 2:
            continue
        kind = ac_sym.get('kind') or ''
        ac_donor = ac_sym.get('donor') or (SECTION2_AC_UNIT_DONORS.get(kind, '') if is_std_template else '')
        if not ac_donor:
            raise ValueError(f'未知空调符号类型或缺少模板对象句柄 donor：{kind}')
        template_clones.append({
            'handle': ac_donor,
            'layer': ac_sym.get('layer') or AC_LAYER,
            'anchor': [float(pt[0]), float(pt[1])],
            'rotation': float(ac_sym.get('rotation') or 0.0),
            'scale': float(ac_sym.get('scale') or 1.0),
            'normalizeBlockScale': True,
        })

    paper_sheets = []
    default_table = bs.get('bottomStripTable')
    for sheet in ta.get('sheets', ()):
        model_origin = sheet.get('modelOrigin')
        default_mirror = bool(bs.get('requireModelVisibility', False) and model_origin)
        mirror = bool(sheet.get('mirrorToModelSpace', default_mirror))
        if mirror and not (isinstance(model_origin, (list, tuple)) and len(model_origin) >= 2):
            raise ValueError(f'图幅 {sheet.get("layout", "")} 开启 mirrorToModelSpace 时须提供 modelOrigin 坐标')
        orient = str(sheet.get('bottomStripOrientation') or bs.get('orientation') or 'horizontal').lower()
        has_table_override = bool(sheet.get('bottomStripTable') or default_table)
        if sheet.get('bottomStripDonor'):
            strip_donor = sheet['bottomStripDonor']
        elif has_table_override:
            strip_donor = ''
        elif orient == 'vertical':
            strip_donor = bs.get('verticalDonorHandle') or (BOTTOM_STRIP_DONORS['vertical'] if is_std_template else '')
        else:
            strip_donor = bs.get('donorHandle') or (BOTTOM_STRIP_DONORS.get(orient, '1648') if is_std_template else '')
        default_box = list(BOTTOM_STRIP_DEFAULT_BOXES.get(orient, BOTTOM_STRIP_DEFAULT_BOXES['horizontal']))
        strip_box = (
            sheet.get('bottomStripBox')
            or (bs.get('verticalPaperBox') if orient == 'vertical' else bs.get('paperBox'))
            or default_box
        )
        paper_sheets.append({
            'layout': sheet.get('layout') or '',
            'paperSize': sheet.get('paperSize') or '',
            'titleblockDwg': sheet.get('titleblockDwg') or '',
            'replaceDefaultBorder': bool(sheet.get('replaceDefaultBorder', bool(sheet.get('titleblockDwg')))),
            'titleblockAttributes': dict(sheet.get('titleblockAttributes') or {}),
            'drawingTitle': sheet.get('drawingTitle') or '',
            'drawingScale': sheet.get('drawingScale') or '1:100',
            'titleAt': sheet.get('titleAt') or [395.0, 101.0],
            'areaLines': [] if sheet.get('isRoof') else list(sheet.get('areaTexts') or ()),
            'bottomStripDonor': strip_donor,
            'bottomStripBox': strip_box,
            'bottomStripReplacements': dict(sheet.get('bottomStripReplacements') or {}),
            'bottomStripTable': sheet.get('bottomStripTable') or default_table,
            'mirrorToModelSpace': mirror,
            'modelOrigin': model_origin,
        })

    water_heaters = []
    non_pending_pd2_floors = {
        item.get('floor')
        for item in spec.get('kitchenBathHoles', ())
        if _norm(item.get('code', '')).upper() == 'PD2' and not item.get('pending')
    }
    for wh in spec.get('waterHeaters', ()):
        ctr = wh.get('center')
        if not ctr or len(ctr) < 2:
            continue
        wfl = wh.get('floor')
        if wfl is not None and wfl not in non_pending_pd2_floors:
            raise ValueError(f'第 {wfl} 层厨房已布置热水器，须同步补充非待核燃气孔 PD2')
        water_heaters.append({
            'layer': wh.get('layer') or WATER_HEATER_LAYER,
            'textLayer': wh.get('textLayer') or KB_LAYER,
            'center': [float(ctr[0]), float(ctr[1])],
            'rotation': float(wh.get('rotation') or 0.0),
            'scale': float(wh.get('scale') or 1.0),
            'boxDonor': wh.get('boxDonor') or (SECTION2_WATER_HEATER_BOX_DONOR if is_std_template else ''),
            'textDonor': wh.get('textDonor') or (SECTION2_WATER_HEATER_TEXT_DONOR if is_std_template else ''),
        })

    return {
        'layerSpecs': layer_specs,
        'constructionTemplateDwg': template_dwg,
        'templateClones': template_clones,
        'kitchenBathHoles': holes,
        'waterHeaters': water_heaters,
        'slopeArrows': arrows,
        'rainwaterPipes': pipes,
        'depthPaperSheets': paper_sheets,
    }
