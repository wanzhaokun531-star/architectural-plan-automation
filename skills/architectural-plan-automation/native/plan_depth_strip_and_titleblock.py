"""Bottom-strip recognition, fixed-text anti-tamper, row-exact cell overflow, and titleblock DBText/Attribute extraction."""
import math
import re

BOTTOM_STRIP_BLOCKS = ('fg54455445', 'gf454543', 'A$C908d61bb')


def _norm(text):
    return re.sub(r'\s+', '', str(text or '')).strip()


def _valid_bounds(bounds):
    return (
        isinstance(bounds, (list, tuple))
        and len(bounds) == 2
        and all(isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p[:2]) for p in bounds)
    )


def _union_bounds(boxes):
    valid = [b for b in boxes if _valid_bounds(b)]
    if not valid:
        return None
    x0 = min(min(b[0][0], b[1][0]) for b in valid)
    y0 = min(min(b[0][1], b[1][1]) for b in valid)
    x1 = max(max(b[0][0], b[1][0]) for b in valid)
    y1 = max(max(b[0][1], b[1][1]) for b in valid)
    return [[x0, y0], [x1, y1]]


_TB_TOKENS = ('工程名称', '图纸名称', '图号', '设计单位', '审核', '校对', '建设单位', '项目名称')
_WIDE_PLAIN_DOOR_RE = re.compile(r'^M(?:1[5-9]|2[0-9])\d{2}')


BOTTOM_STRIP_FIXED_CLAUSES = (
    ('结构柱说明', '图中结构柱及定位详结施图，墙体构造柱设置详见结构说明。'),
    ('预留预埋说明', '家具及厨卫洁具布置仅为示意,应依据二次装修图或业主意见进行预留预埋。'),
    ('卫生间降板说明', '卫生间结构降板详楼面标高表。'),
)
_DOOR_JAMB_WHITELIST_RE = re.compile(r'^门垛除标注外[,，]?门垛均为(?:\d+|无)或无门垛[。.]?$')
_EXT_WALL_WHITELIST_RE = re.compile(r'^本工程采用的外墙砌体材料厚度为\d+[。.]?$')
_FIXED_ANCHOR_TOKENS = ('图中结构柱', '二次装修图', '卫生间结构降板', '门垛除标注外', '外墙砌体材料厚度为')


def _norm_clause(text):
    s = _norm(text)
    return s.replace('，', ',').replace('；', ';').replace('。', '。')


def validate_bottom_strip_replacements(replacements):
    """Write-time guard: reject bottomStripReplacements touching fixed template clauses outside the ACI 3 whitelist."""
    issues = []
    if not isinstance(replacements, dict):
        return issues
    for old_txt, new_txt in replacements.items():
        old_s = _norm_clause(old_txt)
        new_s = _norm_clause(new_txt)
        if not old_s:
            continue
        # Only door-jamb / outer-wall-thickness numeric values or elevation-table structural-level cells may be replaced
        allowed_old = (
            re.fullmatch(r'(?:100|120|200|240|H(?:-\d+(?:\.\d+)?)?)', old_s)
            or '门垛均为' in old_s
            or '外墙砌体材料厚度为' in old_s
        )
        if not allowed_old:
            issues.append(dict(
                check='bottom-strip-fixed-text-modified',
                object='bottomStripReplacements',
                detail=f'写前拦截：禁止改写底栏固定模板正文「{old_txt}」→「{new_txt}」（仅允许修改门垛、外墙厚与楼面标高表结构标高列）',
            ))
        elif '门垛均为' in old_s and not _DOOR_JAMB_WHITELIST_RE.match(new_s):
            issues.append(dict(
                check='bottom-strip-fixed-text-modified',
                object='bottomStripReplacements',
                detail=f'写前拦截：门垛说明改写超出白名单格式：「{new_txt}」',
            ))
        elif '外墙砌体材料厚度为' in old_s and not _EXT_WALL_WHITELIST_RE.match(new_s):
            issues.append(dict(
                check='bottom-strip-fixed-text-modified',
                object='bottomStripReplacements',
                detail=f'写前拦截：外墙厚说明改写超出白名单格式：「{new_txt}」',
            ))
    return issues


def _strip_table_geometry(strip):
    """Extract actual table outer bounds and full-height section dividers from a bottom strip block."""
    raw_lines = list(strip.get('tableLines') or ())
    if not raw_lines:
        raw_lines = [p for p in (strip.get('parts') or ()) if isinstance(p, dict) and p.get('kind') == 'line']
    segs = []
    for ln in raw_lines:
        if ln.get('visibleForPlot') is False:
            continue
        a, b = ln.get('a'), ln.get('b')
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) >= 2 and len(b) >= 2:
            segs.append((float(a[0]), float(a[1]), float(b[0]), float(b[1])))
    if not segs:
        return None
    all_xs = [x for ax, ay, bx, by in segs for x in (ax, bx)]
    all_ys = [y for ax, ay, bx, by in segs for y in (ay, by)]
    span_x = max(all_xs) - min(all_xs)
    span_y = max(all_ys) - min(all_ys)
    if span_x <= 1e-3 or span_y <= 1e-3:
        return None
    eps_axis = max(0.5, min(span_x, span_y) * 0.005)
    h_segs = [(min(ax, bx), max(ax, bx), (ay + by) * 0.5) for ax, ay, bx, by in segs if abs(ay - by) <= eps_axis and abs(bx - ax) >= span_x * 0.25]
    v_segs = [((ax + bx) * 0.5, min(ay, by), max(ay, by)) for ax, ay, bx, by in segs if abs(ax - bx) <= eps_axis and abs(by - ay) >= span_y * 0.15]
    if not h_segs:
        return None
    tx0 = min(s[0] for s in h_segs)
    tx1 = max(s[1] for s in h_segs)
    ty0 = min([s[2] for s in h_segs] + [s[1] for s in v_segs])
    ty1 = max([s[2] for s in h_segs] + [s[2] for s in v_segs])
    full_v = sorted({round(x, 2) for x, y0, y1 in v_segs if (y1 - y0) >= (ty1 - ty0) * 0.6})
    dividers = []
    for x in [round(tx0, 2), *full_v, round(tx1, 2)]:
        if not dividers or abs(x - dividers[-1]) > max(1.0, span_x * 0.01):
            dividers.append(x)
    return {
        'xMin': tx0, 'xMax': tx1, 'yMin': ty0, 'yMax': ty1,
        'dividers': dividers,
        'vSegs': v_segs,
        'spanX': tx1 - tx0, 'spanY': ty1 - ty0,
    }


def _strip_text_leaves(strip):
    leaves = []
    for part in strip.get('parts') or ():
        if not isinstance(part, dict) or part.get('kind') != 'text' or part.get('visibleForPlot') is False:
            continue
        val = str(part.get('value') or '').strip()
        if not val:
            continue
        corners = part.get('corners')
        bounds = part.get('bounds')
        if isinstance(corners, (list, tuple)) and len(corners) >= 3:
            xs = [float(c[0]) for c in corners]
            ys = [float(c[1]) for c in corners]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        elif _valid_bounds(bounds):
            x0, x1 = min(bounds[0][0], bounds[1][0]), max(bounds[0][0], bounds[1][0])
            y0, y1 = min(bounds[0][1], bounds[1][1]), max(bounds[0][1], bounds[1][1])
        else:
            continue
        leaves.append({'value': val, 'x0': x0, 'x1': x1, 'y0': y0, 'y1': y1, 'cy': (y0 + y1) * 0.5})
    return leaves


def check_bottom_strip_fixed_text(strip, bs_spec=None):
    """Gate A (P0-4): verify frozen template fixed note clauses are not modified, truncated, or appended to."""
    issues = []
    loc = strip.get('layout') or strip.get('handle') or '底栏'
    bname = str(strip.get('blockName') or '')
    raw_texts = [str(t or '') for t in (strip.get('texts') or ())]
    leaves = _strip_text_leaves(strip)
    blob = ' '.join(raw_texts + [lf['value'] for lf in leaves])
    is_template_derived = (
        any(tok in blob for tok in _FIXED_ANCHOR_TOKENS)
        or bname in BOTTOM_STRIP_BLOCKS
        or bname.upper().startswith('PLAN_DEPTH_STRIP')
    )
    if not is_template_derived:
        return issues

    # Reconstruct notes-column rows when positioned leaves exist
    notes_rows = []
    if leaves:
        geom = _strip_table_geometry(strip)
        hdr = next((lf for lf in leaves if _norm(lf['value']) == '图纸说明'), None)
        notes_x_min = None
        if hdr is not None and geom is not None:
            left_divs = [d for d in geom['dividers'] if d <= hdr['x0'] + 2.0]
            if left_divs:
                notes_x_min = left_divs[-1]
        if notes_x_min is None and hdr is not None:
            notes_x_min = hdr['x0'] - 40.0
        note_leaves = [
            lf for lf in leaves
            if (notes_x_min is None or lf['x0'] >= notes_x_min - 1.0)
            and (hdr is None or geom is None or geom['spanY'] <= geom['spanX'] or lf['cy'] <= hdr['cy'] + 2.0)
        ]
        if note_leaves:
            leaf_hs = sorted(
                (lf['y1'] - lf['y0']) for lf in note_leaves if (lf['y1'] - lf['y0']) > 1.0
            )
            if leaf_hs:
                row_tol = max(1.8, leaf_hs[len(leaf_hs) // 2] * 0.65)
            else:
                row_tol = max(1.8, (min(geom['spanX'], geom['spanY']) * 0.045) if geom else 1.8)
            note_leaves.sort(key=lambda lf: (-lf['cy'], lf['x0']))
            groups = []
            for lf in note_leaves:
                placed = False
                for grp in groups:
                    avg_y = sum(item['cy'] for item in grp) / len(grp)
                    if abs(lf['cy'] - avg_y) <= row_tol:
                        grp.append(lf)
                        placed = True
                        break
                if not placed:
                    groups.append([lf])
            for grp in groups:
                grp.sort(key=lambda item: item['x0'])
                joined = ''.join(item['value'] for item in grp).strip()
                if _norm(joined) != '图纸说明':
                    notes_rows.append(joined)
    elif any(tok in blob for tok in _FIXED_ANCHOR_TOKENS):
        notes_rows = [t.strip() for t in raw_texts if t.strip() and _norm(t) != '图纸说明']

    if not notes_rows:
        return issues

    def _wrapped_chunks_cover_exact(target, rows_list):
        rem = target
        matched_any = False
        while rem:
            hit = None
            for nr in rows_list:
                cleaned = nr.replace(',', '')
                if cleaned and rem.startswith(cleaned):
                    if hit is None or len(cleaned) > len(hit):
                        hit = cleaned
            if not hit:
                return False
            matched_any = True
            rem = rem[len(hit):]
        return matched_any

    norm_rows = [_norm_clause(r) for r in notes_rows]
    joined_notes = ''.join(norm_rows)
    joined_no_comma = joined_notes.replace(',', '')
    for label, canonical in BOTTOM_STRIP_FIXED_CLAUSES:
        norm_can = _norm_clause(canonical)
        if any(nr == norm_can for nr in norm_rows):
            continue
        # Support narrow vertical side strips (e.g., gf454543) that wrap an unmodified canonical clause across 2-3 DBText lines
        can_no_comma = norm_can.replace(',', '')
        has_appended = any(
            (norm_can in nr or can_no_comma in nr.replace(',', '')) and len(nr) > len(norm_can) + 4
            for nr in norm_rows
        )
        if not has_appended and (
            norm_can in joined_notes
            or can_no_comma in joined_no_comma
            or (not leaves and _wrapped_chunks_cover_exact(can_no_comma, norm_rows))
        ):
            continue
        # Find closest damaged/rewritten row for crystal-clear error reporting
        key_frag = norm_can[:8]
        altered = next((raw for raw, nr in zip(notes_rows, norm_rows) if key_frag in nr), None)
        if altered is not None:
            issues.append(dict(
                check='bottom-strip-fixed-text-modified',
                object=loc,
                detail=(
                    f'底栏({loc})固定模板正文「{label}」被违规改写或追加内容：'
                    f'期望「{canonical}」，实际读回「{altered}」'
                ),
            ))
        else:
            issues.append(dict(
                check='bottom-strip-fixed-text-modified',
                object=loc,
                detail=f'底栏({loc})缺少必须原样保留的模板固定正文「{label}」：「{canonical}」',
            ))
    return issues


def check_bottom_strip_cell_overflow(strip, *, tol_mm=0.5):
    """Gate B (P0-4): measure every bottom-strip text leaf against actual table cell right/bottom border lines."""
    issues = []
    loc = strip.get('layout') or strip.get('handle') or '底栏'
    geom = _strip_table_geometry(strip)
    leaves = _strip_text_leaves(strip)
    if geom is None or not leaves:
        return issues

    # Auto-scale tolerance when strip is in model-space millimetres (e.g. ~34757 mm wide vs ~327 mm paper)
    is_model_scale = geom['spanX'] > 2000.0
    eff_tol = (tol_mm * 100.0) if is_model_scale else tol_mm
    row_tol = max(1.8, geom['spanY'] * 0.045)
    scale_div = 100.0 if is_model_scale else 1.0

    # Locate main section boundaries to name the overflowing cell accurately
    hdr_map = {}
    for lf in leaves:
        nv = _norm(lf['value'])
        if nv in ('平面图例', '房间楼面标高表', '图纸说明'):
            hdr_map[nv] = lf['x0']
    v_segs = geom.get('vSegs') or []

    def cell_info(lf):
        # Only vertical segments that actually span this text leaf's vertical band (prevents merged-cell false positives!)
        cy = lf['cy']
        y_pad = max(0.3, geom['spanY'] * 0.008)
        row_v_xs = sorted({
            round(vx, 2)
            for vx, vy0, vy1 in v_segs
            if (vy0 + y_pad) <= cy <= (vy1 - y_pad) and vx > lf['x0'] + eff_tol * 2.0
        })
        right_edge = row_v_xs[0] if row_v_xs else geom['xMax']
        if right_edge > geom['xMax']:
            right_edge = geom['xMax']
        # Determine section name by header proximity
        cell_name = '底栏单元格'
        if '图纸说明' in hdr_map and lf['x0'] >= hdr_map['图纸说明'] - (geom['spanX'] * 0.12):
            cell_name = '图纸说明'
        elif '房间楼面标高表' in hdr_map and lf['x0'] >= hdr_map['房间楼面标高表'] - (geom['spanX'] * 0.08):
            cell_name = '房间楼面标高表'
        elif '平面图例' in hdr_map:
            cell_name = '平面图例'
        return cell_name, right_edge

    # Group right-overflowing leaves by horizontal row so 1 overflowing sentence yields 1 crisp diagnostic with max overflow
    right_rows = []
    bottom_rows = []
    for lf in leaves:
        cell_name, right_edge = cell_info(lf)
        r_over = lf['x1'] - right_edge
        b_over = geom['yMin'] - lf['y0']
        if r_over > eff_tol:
            placed = False
            for grp in right_rows:
                if grp['cell'] == cell_name and abs(lf['cy'] - grp['cy']) <= row_tol:
                    grp['leaves'].append(lf)
                    grp['maxOver'] = max(grp['maxOver'], r_over)
                    placed = True
                    break
            if not placed:
                right_rows.append({'cell': cell_name, 'cy': lf['cy'], 'rightEdge': right_edge, 'maxOver': r_over, 'leaves': [lf]})
        if b_over > eff_tol:
            bottom_rows.append({'cell': cell_name, 'cy': lf['cy'], 'maxOver': b_over, 'leaf': lf})

    for grp in right_rows:
        grp['leaves'].sort(key=lambda item: item['x0'])
        snippet = ''.join(item['value'] for item in grp['leaves'])
        over_mm = round(grp['maxOver'] / scale_div, 2)
        issues.append(dict(
            check='bottom-strip-cell-overflow',
            object=f"{loc}:{grp['cell']}",
            detail=(
                f"底栏({loc}) {grp['cell']} 单元格右越界 {over_mm:.2f} mm"
                f"（边框 x={grp['rightEdge']:.2f}，文字末端越出至 {grp['rightEdge'] + grp['maxOver']:.2f}，片段「{snippet[:40]}」）"
            ),
        ))
    for item in bottom_rows:
        over_mm = round(item['maxOver'] / scale_div, 2)
        issues.append(dict(
            check='bottom-strip-cell-overflow',
            object=f"{loc}:{item['cell']}",
            detail=f"底栏({loc}) {item['cell']} 单元格下越界 {over_mm:.2f} mm（片段「{item['leaf']['value'][:40]}」）",
        ))
    return issues


def _is_bottom_strip(texts, block_name, sections_norm):
    joined = ' '.join(_norm(t) for t in texts)
    hits = sum(1 for sec in sections_norm if sec in joined)
    bname = str(block_name or '')
    return hits >= min(2, len(sections_norm)) or bname in BOTTOM_STRIP_BLOCKS or bname.upper().startswith('PLAN_DEPTH_STRIP')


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
                    'blockName': bname,
                    'layer': row.get('layer', ''),
                    'bounds': row.get('bounds'),
                    'childLayers': list(row.get('blockChildLayers') or ()),
                    'texts': list(texts),
                    'parts': list(row.get('blockParts') or row.get('parts') or ()),
                    'tableLines': list(row.get('tableLines') or ()),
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
                        'blockName': bname,
                        'layer': blk.get('layer', ''),
                        'bounds': blk.get('bounds'),
                        'childLayers': list(blk.get('childLayers') or ()),
                        'texts': list(texts),
                        'parts': list(blk.get('parts') or ()),
                        'tableLines': list(blk.get('tableLines') or ()),
                    })
    return model_strips, paper_strips


_TITLEBLOCK_FIELD_ALIASES = {
    '工程名称': '工程名称',
    '项目名称': '工程名称',
    '项目编号': '项目编号',
    '工程编号': '项目编号',
    '图纸名称': '图纸名称',
    '图名': '图纸名称',
    '比例': '比例',
    '图号': '图号',
    '日期': '日期',
    '设计阶段': '设计阶段',
    '专业': '专业',
}


def _canonical_tb_label(raw):
    clean = re.sub(r'[\s:：]+', '', str(raw or ''))
    return _TITLEBLOCK_FIELD_ALIASES.get(clean)


def extract_titleblock_fields(block):
    """Extract visible titleblock fields via BOTH AttributeReference (allAttributes/titleFields) and DBText/MText parts."""
    fields = {}
    if not isinstance(block, dict):
        return fields

    # Track 1: Block AttributeReference (Schema v2 allAttributes + Schema v1 titleFields fallback)
    for att in block.get('allAttributes') or ():
        if not isinstance(att, dict):
            continue
        canon = _canonical_tb_label(att.get('tag'))
        val = str(att.get('value') or '').strip()
        if canon and val:
            fields[canon] = {'value': val, 'source': 'attribute', 'bounds': att.get('bounds')}

    if '图纸名称' not in fields:
        for tf in block.get('titleFields') or ():
            val = str(tf or '').strip()
            if val:
                fields['图纸名称'] = {'value': val, 'source': 'attribute', 'bounds': None}
                break

    # Track 2: Block DBText / MText spatial pairing (works on both Schema v1 and Schema v2 paper.json!)
    text_items = []
    for part in block.get('parts') or block.get('blockParts') or ():
        if not isinstance(part, dict) or part.get('kind') != 'text':
            continue
        if part.get('visibleForPlot') is False:
            continue
        val = str(part.get('value') or '').strip()
        b = part.get('bounds')
        if not val or not _valid_bounds(b):
            continue
        x0, x1 = min(b[0][0], b[1][0]), max(b[0][0], b[1][0])
        y0, y1 = min(b[0][1], b[1][1]), max(b[0][1], b[1][1])
        text_items.append({
            'value': val,
            'x0': x0, 'x1': x1, 'y0': y0, 'y1': y1,
            'cx': (x0 + x1) * 0.5, 'cy': (y0 + y1) * 0.5,
            'h': max(1.0, y1 - y0),
            'bounds': [[x0, y0], [x1, y1]],
            'label': _canonical_tb_label(val),
        })

    if not text_items:
        return fields

    # Also collect label items (including non-canonical section headers like 设计单位/设计/校对/审核) as spatial barriers
    barrier_ys = []
    for it in text_items:
        is_header = it['label'] is not None or it['value'].endswith((':', '：')) or _norm(it['value']) in ('设计/校对', '审核', '校对', '设计', '设计号', '设计编号')
        if is_header:
            barrier_ys.append(it)

    from shapely.geometry import LineString, Point
    separators = []
    for edge in block.get('tableLines') or block.get('parts') or ():
        if edge.get('visibleForPlot') is False or edge.get('kind', 'line') != 'line':
            continue
        pair = [edge.get('a'), edge.get('b')]
        if _valid_bounds(pair) and pair[0][:2] != pair[1][:2]:
            separators.append(LineString([p[:2] for p in pair]))

    def same_project_code_cell(label, item):
        if label['label'] != '项目编号':
            return True
        if item in barrier_ys or _norm(item['value']) in {'设计号', '设计编号', 'DATE', 'CHANGEDNO.'}:
            return False
        path = LineString([(label['cx'], label['cy']), (item['cx'], item['cy'])])
        if any(path.crosses(edge) for edge in separators):
            return False
        return not any(header is not label and header is not item and
                       path.distance(Point(header['cx'], header['cy'])) <= header['h'] * 0.5 for header in barrier_ys)

    for lbl in text_items:
        canon = lbl['label']
        if not canon or canon in fields:
            continue
        # Inline "项目编号：XXX" single text leaf
        stripped = re.sub(r'^[^:：]+[:：]\s*', '', lbl['value']).strip()
        if stripped and stripped != lbl['value']:
            fields[canon] = {'value': stripped, 'source': 'dbtext', 'bounds': lbl['bounds']}
            continue

        # 2a. Look immediately RIGHT on same horizontal band (horizontal titleblock layout)
        right_cands = [
            it for it in text_items
            if it is not lbl and it['label'] is None and same_project_code_cell(lbl, it)
            and not it['value'].endswith((':', '：'))
            and abs(it['cy'] - lbl['cy']) <= max(5.0, lbl['h'] * 1.8)
            and 0.0 <= (it['x0'] - lbl['x1']) <= 80.0
        ]
        if right_cands:
            right_cands.sort(key=lambda it: it['x0'])
            chosen = right_cands[0]
            fields[canon] = {'value': chosen['value'], 'source': 'dbtext', 'bounds': chosen['bounds']}
            continue

        # 2b. Look immediately BELOW in the same vertical column strip (standard A3 vertical right-side titleblock)
        next_barrier_y = max(
            (b['y1'] for b in barrier_ys if b is not lbl and b['y1'] < lbl['y0'] - 1.0 and abs(b['x0'] - lbl['x0']) <= 20.0),
            default=lbl['y0'] - 35.0,
        )
        below_cands = [
            it for it in text_items
            if it is not lbl and it['label'] is None and same_project_code_cell(lbl, it)
            and not it['value'].endswith((':', '：'))
            and it['value'] not in ('设计/校对', '审核', '校对', '设计')
            and (next_barrier_y - 1.0) <= it['y0'] < lbl['y0']
            and (lbl['y0'] - it['y1']) <= 26.0
            and (lbl['x0'] - 10.0) <= it['x0'] <= (lbl['x1'] + 30.0)
        ]
        if below_cands:
            below_cands.sort(key=lambda it: -it['cy'])
            joined = ' '.join(it['value'] for it in below_cands)
            fields[canon] = {'value': joined, 'source': 'dbtext', 'bounds': below_cands[0]['bounds']}

    return fields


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
                'bounds': row.get('bounds'),
            })
    return titleblocks


def _norm_box2d(box_val):
    if not isinstance(box_val, (list, tuple)):
        return None
    if len(box_val) == 4 and all(isinstance(v, (int, float)) for v in box_val):
        x0, y0, x1, y1 = float(box_val[0]), float(box_val[1]), float(box_val[2]), float(box_val[3])
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    if len(box_val) == 2 and all(isinstance(pt, (list, tuple)) and len(pt) >= 2 for pt in box_val):
        x0, y0 = float(box_val[0][0]), float(box_val[0][1])
        x1, y1 = float(box_val[1][0]), float(box_val[1][1])
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    return None


def check_bottom_strip_placement(strip_bounds, viewport_bounds=None, *, sheet_bounds=None, layout='', block_name=''):
    """Verify horizontal legend/notes strips sit below main viewport and vertical strips sit right of main viewport."""
    sb = _norm_box2d(strip_bounds)
    if sb is None:
        return []
    sx0, sy0, sx1, sy1 = sb
    sw, sh = sx1 - sx0, sy1 - sy0
    if sw <= 1.0 or sh <= 1.0:
        return []
    st_cx, st_cy = (sx0 + sx1) * 0.5, (sy0 + sy1) * 0.5
    loc = str(layout or block_name or '底栏')
    if sw >= sh * 1.15:
        orient = 'horizontal'
    elif sh >= sw * 1.15:
        orient = 'vertical'
    else:
        orient = 'square'

    vp = _norm_box2d(viewport_bounds)
    if vp is not None:
        vx0, vy0, vx1, vy1 = vp
        vp_cx, vp_cy = (vx0 + vx1) * 0.5, (vy0 + vy1) * 0.5
        if orient == 'horizontal' and (st_cy >= vp_cy or sy0 >= vy1 - 20.0):
            return [{
                'check': 'bottom-strip-placement-invalid',
                'object': loc,
                'detail': (
                    f'{loc} 横排图例/标高表/说明({block_name or "strip"})位于纸面 Y={sy0:.1f}~{sy1:.1f} mm，'
                    f'未按“横表下排”规则放在主视口(Y={vy0:.1f}~{vy1:.1f} mm)下方'
                ),
            }]
        if orient == 'vertical' and (st_cx <= vp_cx or sx1 <= vx1 - 20.0):
            return [{
                'check': 'bottom-strip-placement-invalid',
                'object': loc,
                'detail': (
                    f'{loc} 竖排图例/标高表/说明({block_name or "strip"})位于纸面 X={sx0:.1f}~{sx1:.1f} mm，'
                    f'未按“竖表右排”规则放在主视口(X={vx0:.1f}~{vx1:.1f} mm)右侧'
                ),
            }]
        if orient == 'square' and not (sy1 <= vy0 + 15.0 or sx0 >= vx1 - 15.0):
            return [{
                'check': 'bottom-strip-placement-invalid',
                'object': loc,
                'detail': f'{loc} 图例/标高表/说明({block_name or "strip"})未放置在主视口下方或右侧',
            }]
        return []

    shb = _norm_box2d(sheet_bounds)
    if shb is not None:
        fx0, fy0, fx1, fy1 = shb
        fw, fh = fx1 - fx0, fy1 - fy0
        if fw > 1.0 and fh > 1.0:
            if orient == 'horizontal' and st_cy > fy0 + 0.55 * fh:
                return [{
                    'check': 'bottom-strip-placement-invalid',
                    'object': loc,
                    'detail': (
                        f'{loc} 横排图例/标高表/说明({block_name or "strip"})位于图幅上半区 Y={sy0:.1f}~{sy1:.1f} mm，'
                        f'不符合“横表下排”要求'
                    ),
                }]
            if orient == 'vertical' and st_cx < fx0 + 0.45 * fw:
                return [{
                    'check': 'bottom-strip-placement-invalid',
                    'object': loc,
                    'detail': (
                        f'{loc} 竖排图例/标高表/说明({block_name or "strip"})位于图幅左半区 X={sx0:.1f}~{sx1:.1f} mm，'
                        f'不符合“竖表右排”要求'
                    ),
                }]
    return []

