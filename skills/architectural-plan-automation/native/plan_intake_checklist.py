"""Per-floor elevation audit, unified 11-category checklist, compact 2,000-char summary, and Markdown rendering."""
from __future__ import annotations

import math
from typing import Any

CHECKLIST_CONTRACT = 'plan.confirmation-checklist.v1'
WEBSITE_SUMMARY_CONTRACT = 'plan.website-confirmation-summary.v1'
WEBSITE_CHANNEL_LIMIT_CHARS = 2000

CHECKLIST_CATEGORY_DEFS = (
    ('opening_conflicts', '门窗编号与属性冲突（含入户 FMD / 外推拉门 LM / 室内推拉门 M）', 1),
    ('blank_openings', '空白原编号洞口', 1),
    ('composite_openings', '邻接组合门窗与组合门高差', 2),
    ('offset_wall_axes', '偏心墙轴位与控制依据', 2),
    ('per_floor_datums', '逐层标高缺省与测点核实（含结构降板、层高与室外标高）', 1),
    ('sheet_frame_bottom_strip', '原图框升幅、独立图签复用与底栏绿色说明', 4),
    ('indoor_ac', '室内空调设位（应设房间/起居室/起居厅/门廊/防直吹）', 3),
    ('kitchen_bath_holes', '厨卫留洞 PD1~PD3（逐层湿区/热水器 PD2/外窗与暗卫排风）', 2),
    ('stairs_outdoor_steps', '楼梯原生对象、顶层是否上屋面与室外台阶局部尺寸', 2),
    ('drainage_roof_rainwater', '阳台/露台/屋面排水、SU 顶视四类叠加与雨水立管 Y1~Yn', 3),
    ('layer0_and_nonnative_residuals', '0 层 ACI 250 残留、潜在家具块、非原生柱及墙缺口二维块门', 4),
)


def _row_bbox(row: dict[str, Any]) -> list[float] | None:
    b = row.get('bounds')
    if isinstance(b, (list, tuple)) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2:
        try:
            x0, y0 = float(b[0][0]), float(b[0][1])
            x1, y1 = float(b[1][0]), float(b[1][1])
            return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        except (TypeError, ValueError):
            pass
    return None


def _row_center_xy(row: dict[str, Any]) -> tuple[float, float] | None:
    bb = _row_bbox(row)
    if bb is not None:
        return ((bb[0] + bb[2]) * 0.5, (bb[1] + bb[3]) * 0.5)
    grips = row.get('grips') or ()
    if grips and isinstance(grips[0], (list, tuple)) and len(grips[0]) >= 2:
        try:
            return (float(grips[0][0]), float(grips[0][1]))
        except (TypeError, ValueError):
            pass
    return None


def _point_bbox_distance(pt: tuple[float, float], bb: list[float]) -> float:
    dx = max(bb[0] - pt[0], 0.0, pt[0] - bb[2])
    dy = max(bb[1] - pt[1], 0.0, pt[1] - bb[3])
    return math.hypot(dx, dy)


def _extract_sheet_frame_bboxes(objects: list[dict[str, Any]]) -> list[tuple[str, list[float]]]:
    import re
    frames: list[tuple[str, list[float]]] = []
    for row in objects or []:
        if row.get('type') != 'AcDbPolyline':
            continue
        layer = str(row.get('layer') or '')
        if not re.search(r'图框|图纸框|PUB_TITLE|BORDER', layer, re.I):
            continue
        geom = row.get('geometry') or {}
        verts = geom.get('vertices') or row.get('vertices') or []
        if len(verts) < 4:
            continue
        xs = [float(v[0]) for v in verts]
        ys = [float(v[1]) for v in verts]
        w, d = max(xs) - min(xs), max(ys) - min(ys)
        if w >= 15000.0 and d >= 10000.0:
            frames.append((str(row.get('handle') or '').upper(), [min(xs), min(ys), max(xs), max(ys)]))
    frames.sort(key=lambda item: (round(item[1][0], 1), round(item[1][1], 1), item[0]))
    return frames


def _extract_floor_titles(objects: list[dict[str, Any]]) -> list[tuple[str, tuple[float, float] | None]]:
    """Extract independent floor plan titles (e.g. 一层平面图 / 二层平面图 / F2平面图) for per-floor scope separation (F5)."""
    import re
    title_re = re.compile(
        r'((?:负[一二三四五六七八九十\d]+|地下[一二三四五六七八九十\d]*|地上[一二三四五六七八九十\d]*|[一二三四五六七八九十\d]+|首|底|夹|屋顶|屋面|阁楼|闷顶|[Bb]\d+[Ff]?|\d+[Ff]|[Ff]-?\d+)层?(?:建筑)?平面图)'
    )
    seen: dict[str, tuple[float, float] | None] = {}
    for row in objects or []:
        if row.get('type') not in ('TDbText', 'AcDbText', 'AcDbMText'):
            continue
        geom = row.get('geometry') or {}
        val = str(geom.get('value') or '').strip()
        if not val:
            continue
        m = title_re.search(val)
        if not m:
            continue
        label = m.group(1).strip()
        if label not in seen:
            seen[label] = _row_center_xy(row)
    return sorted(seen.items(), key=lambda kv: (round(kv[1][0], 1), round(kv[1][1], 1)) if kv[1] else (float('inf'), float('inf')))


_CN_FLOOR_DIGITS = {'一': '1', '首': '1', '底': '1', '二': '2', '三': '3', '四': '4', '五': '5', '六': '6', '七': '7', '八': '8', '九': '9', '十': '10'}


def _cn_to_int(raw: str) -> str | None:
    if raw.isdigit():
        return str(int(raw))
    if raw in _CN_FLOOR_DIGITS:
        return _CN_FLOOR_DIGITS[raw]
    if '十' in raw:
        left, _, right = raw.partition('十')
        tens = int(_CN_FLOOR_DIGITS.get(left, '1')) if left else 1
        ones = int(_CN_FLOOR_DIGITS[right]) if right in _CN_FLOOR_DIGITS else (0 if not right else -1)
        if ones >= 0:
            return str(tens * 10 + ones)
    return None


def _title_floor_token(label: str) -> str | None:
    """Map a floor plan title like 一层平面图 / 地上二层平面图 / 2F平面图 / 屋顶平面图 to its canonical floor token."""
    import re
    s = str(label or '').strip()
    if not s:
        return None
    if re.search(r'屋顶|屋面|^RF$', s, re.I):
        return 'roof'
    if re.search(r'阁楼|闷顶', s):
        return 'attic'
    if '夹层' in s:
        return 'mezzanine'
    m_neg = re.search(r'(?:负|地下|B)([一二三四五六七八九十\d]+)', s, re.I)
    if m_neg:
        tok = _cn_to_int(m_neg.group(1))
        return f'-{tok}' if tok else None
    m_num = re.search(r'(?:^|[^\d])(\d+)[Ff层]', s)
    if m_num:
        return str(int(m_num.group(1)))
    m_f = re.search(r'[Ff](-?\d+)', s)
    if m_f:
        return str(int(m_f.group(1)))
    m_cn = re.search(r'(?:^|地上)([一二三四五六七八九十首底]+)[层楼]', s)
    if m_cn:
        return _cn_to_int(m_cn.group(1))
    if re.fullmatch(r'-?\d+', s):
        return str(int(s))
    return None


def _bboxes_within_margin(a: list[float], b: list[float], margin: float) -> bool:
    return not (a[2] + margin < b[0] or b[2] + margin < a[0] or a[3] + margin < b[1] or b[3] + margin < a[1])


def _cluster_unlabeled_walls(
    walls: list[dict[str, Any]],
    frames: list[tuple[str, list[float]]],
    floor_titles: list[tuple[str, tuple[float, float] | None]],
    *,
    labeled_token_bboxes: dict[str, list[float] | None] | None = None,
) -> list[tuple[str, list[float] | None]]:
    """Group unlabeled walls by sheet frames, independent floor plan titles, or disconnected wall clusters (F5)."""
    if not walls:
        return []
    by_frame: dict[str, list[float] | None] = {}
    if frames:
        leftover: list[dict[str, Any]] = []
        for w in walls:
            center = _row_center_xy(w)
            bb = _row_bbox(w)
            assigned = None
            if center is not None:
                hits = [idx for idx, (_, fbb) in enumerate(frames, 1) if _point_bbox_distance(center, fbb) <= 1.0]
                if len(hits) == 1:
                    assigned = f'图幅-{hits[0]}'
            if assigned is not None and bb is not None:
                cur = by_frame.get(assigned)
                by_frame[assigned] = list(bb) if cur is None else [min(cur[0], bb[0]), min(cur[1], bb[1]), max(cur[2], bb[2]), max(cur[3], bb[3])]
            else:
                leftover.append(w)
        if by_frame and not leftover:
            return list(by_frame.items())
        if by_frame and leftover:
            walls = leftover
        else:
            by_frame = {}

    # F5: Cluster unlabeled walls FIRST, then bind each independent cluster to nearby floor titles (<=6000mm).
    # Unmatched clusters NEVER merge into a far-away floor title, and unmatched titles NEVER use title point as bbox!
    wall_entries = [(w, bb) for w in walls if (bb := _row_bbox(w)) is not None]
    if not wall_entries:
        if len(floor_titles) >= 2:
            for lbl, _ in floor_titles:
                by_frame[lbl] = None
        else:
            by_frame.setdefault('未标层模型区', None)
        return list(by_frame.items())

    n = len(wall_entries)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    margin = 800.0
    for i in range(n):
        a = wall_entries[i][1]
        for j in range(i + 1, n):
            b = wall_entries[j][1]
            if not (a[2] + margin < b[0] or b[2] + margin < a[0] or a[3] + margin < b[1] or b[3] + margin < a[1]):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    cluster_members: dict[int, list[tuple[dict[str, Any], list[float]]]] = {}
    cluster_boxes: dict[int, list[float]] = {}
    for i, (w, bb) in enumerate(wall_entries):
        r = find(i)
        cluster_members.setdefault(r, []).append((w, bb))
        cur = cluster_boxes.get(r)
        cluster_boxes[r] = list(bb) if cur is None else [min(cur[0], bb[0]), min(cur[1], bb[1]), max(cur[2], bb[2]), max(cur[3], bb[3])]

    ordered_clusters = sorted(
        [(r, cluster_boxes[r], cluster_members[r]) for r in cluster_boxes],
        key=lambda item: (round(item[1][0], 1), round(item[1][1], 1)),
    )

    if len(floor_titles) >= 2:
        anchored = labeled_token_bboxes or {}
        titles_per_cluster: dict[int, list[tuple[str, tuple[float, float]]]] = {idx: [] for idx in range(len(ordered_clusters))}
        anchored_titles: list[tuple[str, tuple[float, float], list[float]]] = []
        # Pass 1: Bind unanchored (unlabeled-floor) titles first so mixed clusters are known before anchored titles run.
        for lbl, pt in floor_titles:
            if pt is None:
                continue
            tok = _title_floor_token(lbl)
            anchor_bb = anchored.get(tok) if (tok and tok in anchored) else None
            if anchor_bb is not None:
                anchored_titles.append((lbl, pt, anchor_bb))
                continue
            dists = [(idx, _point_bbox_distance(pt, bb)) for idx, (_, bb, _) in enumerate(ordered_clusters)]
            best_idx, best_dist = min(dists, key=lambda x: x[1])
            if best_dist <= 6000.0:
                titles_per_cluster[best_idx].append((lbl, pt))

        # Pass 2: Bind anchored titles to continuous clusters AND preserve participation in closer mixed clusters!
        for lbl, pt, anchor_bb in anchored_titles:
            d_anchor = _point_bbox_distance(pt, anchor_bb)
            cont = [
                (idx, _point_bbox_distance(pt, bb))
                for idx, (_, bb, _) in enumerate(ordered_clusters)
                if _bboxes_within_margin(anchor_bb, bb, margin) and _point_bbox_distance(pt, bb) <= 6000.0
            ]
            chosen_indices: set[int] = set()
            if cont:
                c_idx, _ = min(cont, key=lambda x: x[1])
                titles_per_cluster[c_idx].append((lbl, pt))
                chosen_indices.add(c_idx)
            dists = [(idx, _point_bbox_distance(pt, bb)) for idx, (_, bb, _) in enumerate(ordered_clusters)]
            near_idx, near_dist = min(dists, key=lambda x: x[1])
            if near_idx not in chosen_indices and near_dist <= 6000.0 and near_dist < d_anchor:
                if (not cont) or titles_per_cluster[near_idx]:
                    titles_per_cluster[near_idx].append((lbl, pt))

        emitted: list[tuple[str, list[float] | None]] = list(by_frame.items())
        unlabeled_idx = 0
        for idx, (_, cbb, members) in enumerate(ordered_clusters):
            local_titles = titles_per_cluster[idx]
            if len(local_titles) == 1:
                emitted.append((local_titles[0][0], cbb))
            elif len(local_titles) >= 2:
                local_boxes: dict[str, list[float] | None] = {}
                for w, wbb in members:
                    center = _row_center_xy(w)
                    if center is None:
                        continue
                    nlbl = min(local_titles, key=lambda kv: math.hypot(center[0] - kv[1][0], center[1] - kv[1][1]))[0]
                    cur = local_boxes.get(nlbl)
                    local_boxes[nlbl] = list(wbb) if cur is None else [min(cur[0], wbb[0]), min(cur[1], wbb[1]), max(cur[2], wbb[2]), max(cur[3], wbb[3])]
                for lbl, _ in local_titles:
                    emitted.append((lbl, local_boxes.get(lbl)))
            else:
                unlabeled_idx += 1
                emitted.append((f'独立平面区-{unlabeled_idx}', cbb))

        # Leave unmatched titles to _audit_per_floor_elevations so labeled floors are deduplicated first
        return emitted

    if len(ordered_clusters) == 1 and not by_frame:
        return [('未标层模型区', ordered_clusters[0][1])]
    emitted_fallback: list[tuple[str, list[float] | None]] = list(by_frame.items())
    for idx, (_, bb, _) in enumerate(ordered_clusters, 1):
        emitted_fallback.append((f'独立平面区-{idx}', bb))
    return emitted_fallback


def _audit_per_floor_elevations(objects: list[dict[str, Any]]) -> dict[str, Any]:
    """Count TDbSymbElevation independently per floor/frame/title without overriding explicit floor tags (F5)."""
    from p0_holes import _floor

    bboxes: dict[str, list[float] | None] = {}
    unlabeled_walls: list[dict[str, Any]] = []
    for row in objects or []:
        if row.get('type') != 'TDbWall':
            continue
        fl = _floor(row)
        bb = _row_bbox(row)
        if fl:
            cur = bboxes.get(fl)
            if bb is not None:
                bboxes[fl] = list(bb) if cur is None else [min(cur[0], bb[0]), min(cur[1], bb[1]), max(cur[2], bb[2]), max(cur[3], bb[3])]
            else:
                bboxes.setdefault(fl, None)
        else:
            unlabeled_walls.append(row)

    frames = _extract_sheet_frame_bboxes(objects)
    floor_titles = _extract_floor_titles(objects)
    # F1: Anchor already-labeled titles to continuous clusters first (falling back only when closer to an unlabeled cluster
    # than to their own labeled walls); merge into labeled floor only within 800mm, else keep as independent pending scope!
    if unlabeled_walls:
        labeled_token_owner: dict[str, str] = {}
        labeled_token_bboxes: dict[str, list[float] | None] = {}
        for k, kbb in list(bboxes.items()):
            tok = _title_floor_token(k)
            if tok and tok not in labeled_token_owner:
                labeled_token_owner[tok] = k
                labeled_token_bboxes[tok] = kbb
        unconfirmed_idx = 0
        for ckey, cbb in _cluster_unlabeled_walls(
            unlabeled_walls, frames, floor_titles, labeled_token_bboxes=labeled_token_bboxes
        ):
            ctok = _title_floor_token(ckey)
            owner = labeled_token_owner.get(ctok) if ctok else None
            if owner is not None:
                anchor_ref = labeled_token_bboxes.get(ctok)
                if cbb is not None and anchor_ref is not None and _bboxes_within_margin(anchor_ref, cbb, 800.0):
                    cur = bboxes.get(owner)
                    bboxes[owner] = list(cbb) if cur is None else [min(cur[0], cbb[0]), min(cur[1], cbb[1]), max(cur[2], cbb[2]), max(cur[3], cbb[3])]
                elif cbb is not None:
                    unconfirmed_idx += 1
                    bboxes[f'未确认归属区-{unconfirmed_idx}'] = cbb
            else:
                cur = bboxes.get(ckey)
                if cbb is not None and cur is not None:
                    bboxes[ckey] = [min(cur[0], cbb[0]), min(cur[1], cbb[1]), max(cur[2], cbb[2]), max(cur[3], cbb[3])]
                else:
                    bboxes[ckey] = cbb if cbb is not None else cur

    # F5: Reconcile floor titles with existing unlabeled/frame scopes first, then register any uncovered floors!
    def _is_generic_scope(name: str) -> bool:
        return name == '未标层模型区' or name.startswith('图幅-') or name.startswith('独立平面区-')

    frame_scope_boxes = {f'图幅-{idx}': fbb for idx, (_, fbb) in enumerate(frames, 1)}
    existing_tokens = set(bboxes)
    for k in list(bboxes):
        tok = _title_floor_token(k)
        if tok:
            existing_tokens.add(tok)

    # Bind single/unmatched floor titles cleanly to a unique containing frame scope (when no competing wall scope) or nearby generic scope
    pending_titles: list[tuple[str, tuple[float, float] | None]] = []
    for lbl, pt in floor_titles:
        if lbl in bboxes:
            continue
        tok = _title_floor_token(lbl)
        if tok and tok in existing_tokens:
            continue
        pending_titles.append((lbl, pt))

    generic_title_hits: dict[str, list[tuple[str, tuple[float, float] | None]]] = {}
    still_unmatched_titles: list[tuple[str, tuple[float, float] | None]] = []
    for lbl, pt in pending_titles:
        if pt is not None:
            frame_hits = [
                fk for fk, fbb in frame_scope_boxes.items()
                if fk in bboxes and _point_bbox_distance(pt, fbb) <= 1.0
            ]
            generic_cands = [
                (k, _point_bbox_distance(pt, bb))
                for k, bb in bboxes.items()
                if _is_generic_scope(k) and bb is not None and _point_bbox_distance(pt, bb) <= 6000.0
            ]
            # F3: Frame containment binds fk unless an outside wall scope is closer or within 500mm tie margin!
            if len(frame_hits) == 1:
                fk = frame_hits[0]
                competing = [(k, d) for k, d in generic_cands if k != fk]
                if not competing:
                    generic_title_hits.setdefault(fk, []).append((lbl, pt))
                    continue
                fk_bb = bboxes.get(fk)
                d_in = _point_bbox_distance(pt, fk_bb) if fk_bb is not None else float('inf')
                d_out = min(d for _, d in competing)
                if d_in + 500.0 < d_out:
                    generic_title_hits.setdefault(fk, []).append((lbl, pt))
                    continue
                still_unmatched_titles.append((lbl, pt))
                continue
            if generic_cands:
                generic_cands.sort(key=lambda x: x[1])
                if len(generic_cands) == 1 or abs(generic_cands[0][1] - generic_cands[1][1]) > 500.0:
                    generic_title_hits.setdefault(generic_cands[0][0], []).append((lbl, pt))
                    continue
        still_unmatched_titles.append((lbl, pt))

    for gkey, matched_list in generic_title_hits.items():
        if len(matched_list) == 1:
            lbl, _ = matched_list[0]
            bboxes[lbl] = bboxes.pop(gkey)
            tok = _title_floor_token(lbl)
            if tok:
                existing_tokens.add(tok)
        else:
            still_unmatched_titles.extend(matched_list)

    for lbl, pt in still_unmatched_titles:
        if lbl in bboxes:
            continue
        tok = _title_floor_token(lbl)
        if tok and tok in existing_tokens:
            continue
        frame_bb = None
        if pt is not None and frames:
            hits = [fbb for _, fbb in frames if _point_bbox_distance(pt, fbb) <= 1.0]
            if len(hits) == 1:
                fbb = hits[0]
                overlaps_existing = any(
                    eb is not None and not (eb[2] < fbb[0] or fbb[2] < eb[0] or eb[3] < fbb[1] or fbb[3] < eb[1])
                    for eb in bboxes.values()
                )
                if not overlaps_existing:
                    frame_bb = fbb
        bboxes[lbl] = frame_bb
        if tok:
            existing_tokens.add(tok)

    for idx, (_, fbb) in enumerate(frames, 1):
        overlaps_existing = any(
            eb is not None and not (eb[2] < fbb[0] or fbb[2] < eb[0] or eb[3] < fbb[1] or fbb[3] < eb[1])
            for eb in bboxes.values()
        )
        if not overlaps_existing:
            bboxes.setdefault(f'图幅-{idx}', fbb)

    floors = sorted(bboxes) or ['未标层模型区']
    counts: dict[str, int] = {fl: 0 for fl in floors}
    handles_by_floor: dict[str, list[str]] = {fl: [] for fl in floors}
    # F2: Token fallback may ONLY match floor scopes backed by a valid non-None plan bbox (never title-only None scopes!)
    token_to_floors: dict[str, list[str]] = {}
    for fl in floors:
        if bboxes.get(fl) is None:
            continue
        tok = _title_floor_token(fl)
        if tok:
            token_to_floors.setdefault(tok, []).append(fl)
    unmatched: list[dict[str, Any]] = []
    total_elev = 0

    for row in objects or []:
        if row.get('type') != 'TDbSymbElevation':
            continue
        total_elev += 1
        h, fl = str(row.get('handle') or '').upper(), _floor(row)
        if fl is not None:
            target_fl: str | None = fl if fl in counts else None
            if target_fl is None:
                etok = _title_floor_token(fl)
                matched_toks = token_to_floors.get(etok, []) if etok else []
                if len(matched_toks) == 1:
                    target_fl = matched_toks[0]
            if target_fl is not None:
                counts[target_fl] += 1
                if h:
                    handles_by_floor[target_fl].append(h)
            else:
                unmatched.append(dict(handle=h, floor=fl, reason=f'标高显式属于 {fl} 层，但未匹配到同层墙体范围'))
            continue

        center = _row_center_xy(row)
        if center is None:
            unmatched.append(dict(handle=h, floor=None, reason='标高无楼层标记且缺少坐标，无法唯一归属'))
            continue
        candidates: list[tuple[float, str]] = []
        for c_fl, bb in bboxes.items():
            if bb is None:
                continue
            dist = _point_bbox_distance(center, bb)
            if dist <= 5000.0:
                candidates.append((dist, c_fl))
        if not candidates:
            unmatched.append(dict(handle=h, floor=None, reason='标高位于全部有效平面范围 5000mm 之外，无法唯一归属'))
            continue
        candidates.sort(key=lambda x: x[0])
        if len(candidates) >= 2 and abs(candidates[0][0] - candidates[1][0]) <= 500.0:
            unmatched.append(dict(handle=h, floor=None, reason=f'标高距 {candidates[0][1]} 与 {candidates[1][1]} 范围相近，无法唯一归属'))
            continue
        assigned = candidates[0][1]
        counts[assigned] += 1
        if h:
            handles_by_floor[assigned].append(h)

    return dict(
        floors=floors,
        totalElevationSymbols=total_elev,
        elevationCountByFloor=counts,
        elevationHandlesByFloor=handles_by_floor,
        floorsMissingElevations=[fl for fl in floors if counts.get(fl, 0) == 0],
        unmatchedElevations=unmatched,
    )


def build_unified_confirmation_checklist(
    survey_data: dict[str, Any],
    summary: dict[str, Any],
    p0_draft: dict[str, Any],
    round_binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge survey findings and p0_draft['toConfirm'] into a single 11-category checklist (F4, F5, F10, F11)."""
    from p0_holes import _floor

    objects = survey_data.get('objects', [])
    obj_by_h = {str(o.get('handle') or '').upper(): o for o in objects if o.get('handle')}
    depth = summary.get('constructionDepthCandidates') or {}
    to_confirm = (p0_draft or {}).get('toConfirm') or {}
    elev = _audit_per_floor_elevations(objects)
    floors_label = '、'.join(elev['floors'])
    buckets: dict[str, list[dict[str, Any]]] = {k: [] for k, _, _ in CHECKLIST_CATEGORY_DEFS}
    meta = {k: (i + 1, t, p) for i, (k, t, p) in enumerate(CHECKLIST_CATEGORY_DEFS)}

    def h_floor(h: str | None) -> str:
        row = obj_by_h.get(str(h or '').upper())
        return (_floor(row) if row else None) or '未标层模型区'

    def add(cat: str, floor: str, target: str, basis: str, reason: str, *, p0: str | None = None, prio: int | None = None) -> None:
        cnum, ctitle, dprio = meta[cat]
        buckets[cat].append(dict(
            id=f'C{cnum:02d}-{len(buckets[cat]) + 1:02d}', category=cat, categoryTitle=ctitle,
            floor=floor or '全楼', target=target, materialBasis=basis, reason=reason,
            priority=dprio if prio is None else prio, p0Domain=p0,
        ))

    # 1. opening_conflicts + full exterior door list + uncovered p0 openings (F10)
    covered_opening_handles: set[str] = set()
    for c in summary.get('openingConflicts') or []:
        h = str(c.get('handle') or '?').upper()
        covered_opening_handles.add(h)
        add('opening_conflicts', h_floor(h), f"门窗 {h}（原号 {c.get('sourceCode')}）",
            f"原号含义 {c['codeImpliedMM'][0]}×{c['codeImpliedMM'][1]} mm vs 天正实测 {int(round(c['nativeSizeMM'][0]))}×{int(round(c['nativeSizeMM'][1]))} mm",
            f"请确认改号或改尺寸（建议 {c.get('suggestedCode')}）", p0='openings', prio=1)

    ext_doors = depth.get('exteriorDoorCandidates') or []
    if ext_doors:
        for d in ext_doors:
            if d.get('handle'):
                covered_opening_handles.add(str(d['handle']).upper())
        full_ext_detail = '、'.join(
            f"{d['handle']}({int(round(d['widthMM'])) if d.get('widthMM') else '?'}mm/{'外墙' if d.get('side') == 'exterior' else '边界待核'})"
            for d in ext_doors
        )
        add('opening_conflicts', '各外门所在层', f'外门/入户门用途与门型（共 {len(ext_doors)} 樘）',
            f'原图检出全部外门候选：{full_ext_detail}',
            '请确认主/次入户防盗门（FMD）、外推拉门（LM）、室内推拉门（M）及逐樘采用依据', p0='openings', prio=1)

    # 2. blank_openings & 3. composite_openings (track handles for F10 deduction)
    for bo in summary.get('blankOpenings') or []:
        h = str(bo.get('handle') or '?').upper()
        covered_opening_handles.add(h)
        w = int(round(bo['widthMM'])) if bo.get('widthMM') is not None else '?'
        ht = int(round(bo['heightMM'])) if bo.get('heightMM') is not None else '?'
        add('blank_openings', h_floor(h), f"空白编号洞口 {h}（{bo.get('kind') or '门窗/洞'}）",
            f'原图实测 {w}×{ht} mm，原编号为空', '请一次性确认该洞口正式编号及门窗属性', p0='openings', prio=1)

    for comp in summary.get('compositeOpeningAdjacencies') or []:
        hs_list = [str(h).upper() for h in (comp.get('handles') or ()) if h]
        # F10: Do NOT deduct composite handles from per-opening use/source confirmation!
        add('composite_openings', h_floor(hs_list[0] if hs_list else None), f"邻接组合门窗 {'+'.join(hs_list)}",
            f"编号 {comp.get('codes')}，实测 {comp.get('sizesMM')}，高差 {comp.get('heightDiffMM')} mm",
            '请确认是否合樘标注及组合门高差处理方式', p0='openings', prio=2)

    # Retain remaining p0_draft.openings handles not already covered by conflicts/ext-doors/blanks/composites (F10)
    p0_open = to_confirm.get('openings') or {}
    remaining_openings = [
        str(h).upper() for h in (p0_open.get('handles') or ())
        if str(h).upper() not in covered_opening_handles
    ]
    if remaining_openings:
        add('opening_conflicts', floors_label, f'其余门窗逐樘用途与来源核对（共 {len(remaining_openings)} 樘）',
            f"待核句柄：{'、'.join(remaining_openings)}",
            str(p0_open.get('question') or '核对门窗用途、外门类别（FMD/LM/M）与逐樘来源。'), p0='openings', prio=2)

    # 4. offset_wall_axes
    ecc = summary.get('offsetWallHints') or (to_confirm.get('offsetWallAxes') or {}).get('wallHints') or []
    if ecc:
        whs = '、'.join(str(w.get('wallHandle')) for w in ecc)
        add('offset_wall_axes', '偏心墙所在层', f'偏心墙与定位轴（{len(ecc)} 段：{whs}）',
            f'原图检出偏心墙/定位轴候选 {len(ecc)} 段',
            str((to_confirm.get('offsetWallAxes') or {}).get('question') or '逐墙核定偏心、基线、偏厚方向、轴位及控制依据'),
            p0='offsetWallAxes', prio=2)

    # 5. per_floor_datums (F5: independent floor/frame scopes + unmatched elevations)
    tot_elev, miss_fls = elev['totalElevationSymbols'], elev['floorsMissingElevations']
    for fl in miss_fls:
        basis = f'全图共 {tot_elev} 个 TDbSymbElevation，但 {fl} 为 0 个' if tot_elev > 0 else f'{fl} 的 TDbSymbElevation 为 0 个（全图缺失楼面标高符号）'
        rsn = (f'全图虽有标高符号，但 {fl} 缺标高测点，请补齐本层/本幅完成面标高、层高及结构降板值' if tot_elev > 0
               else '请确认本层/本幅完成面标高、层高、结构降板及室外标高（如 -0.450）')
        add('per_floor_datums', fl, f'{fl}完成面标高与层高缺省', basis, rsn, p0='datums', prio=1)
    for um in elev.get('unmatchedElevations') or []:
        add('per_floor_datums', str(um.get('floor') or '未归属标高'), f"待归属标高测点 {um.get('handle') or '?'}",
            str(um.get('reason') or '标高未能唯一归属楼层'),
            '请核实该标高测点所属楼层及对应完成面高程（未归属标高不抵消缺标高层）', p0='datums', prio=1)
    p0_dat = to_confirm.get('datums') or {}
    if not miss_fls and not elev.get('unmatchedElevations') and (tot_elev > 0 or p0_dat):
        add('per_floor_datums', floors_label, f'逐层标高测点与结构降板核实（共 {tot_elev} 个测点）',
            f"各层/各区测点分布：{elev['elevationCountByFloor']}",
            str(p0_dat.get('question') or '核实各层完成面标高、结构降板、层高与室外标高来源'), p0='datums', prio=2)

    # 6. sheet_frame_bottom_strip
    undersized = [f for f in (depth.get('sheetFrames') or [])
                  if f.get('undersizedFor1To100A3') or float(f.get('widthMM') or 0) < 42000.0 or float(f.get('heightMM') or 0) < 29700.0]
    if undersized:
        u_desc = '、'.join(f"{f['handle']}({int(round(f['widthMM']))}×{int(round(f['heightMM']))})" for f in undersized)
        add('sheet_frame_bottom_strip', '全楼', f'原图框小于 42000×29700（{len(undersized)} 幅）', f'偏小图框：{u_desc}',
            '请确认保持 1:100 升大一号标准图幅并复用原独立图签', prio=3)
    add('sheet_frame_bottom_strip', '全楼', '独立图签与底栏绿色说明参数（门垛/外墙厚/标高表结构降板）',
        '模板底栏 fg54455445(1648)/gf454543(17E3) 绿字项须与项目定案一致',
        '请确认门垛构造、外墙砌体厚度（如 240/120）及房间楼面标高表各区结构降板值', prio=4)

    # 7. indoor_ac
    ac_rooms, ac_plats = summary.get('indoorACRooms') or [], summary.get('indoorACPlatformCandidates') or []
    amb_halls, excl_liv = depth.get('ambiguousLivingHalls') or [], depth.get('excludedLivingRooms') or []
    entrances, furn_cnt = depth.get('entranceAreas') or [], int(depth.get('furnitureBlockCount') or 0)
    if ac_rooms or amb_halls or entrances or ac_plats or furn_cnt:
        rnames = '、'.join(f"{r['name']}({r.get('recommendedKD') or 'KD?'})" for r in ac_rooms) or '待核房间'
        notes = ([f'起居室 {len(excl_liv)} 间默认不设'] if excl_liv else []) + (
            ['起居厅 ' + '、'.join(r['name'] for r in amb_halls) + ' 需确认是否唯一主客厅(KD2)'] if amb_halls else []) + (
            ['门廊/入口外机避让'] if entrances else []) + ([f'家具块 {furn_cnt} 个需防餐桌/床头直吹'] if furn_cnt else [])
        add('indoor_ac', floors_label, f'室内空调设位（初筛 {len(ac_rooms)} 间，既有机位 {len(ac_plats)} 个）',
            f'应设房间：{rnames}' + (f"；{'；'.join(notes)}" if notes else ''),
            '请确认首层入口朝向、各房间 KD1/KD2/KD3 机型、外机位及门廊/餐桌/床头防直吹约束', prio=3)

    # 8. kitchen_bath_holes (F11: itemize every bathroomTopologyIssues individually!)
    baths, kitchens, laundries = depth.get('bathrooms') or [], depth.get('kitchens') or [], depth.get('laundries') or []
    topo_issues = depth.get('bathroomTopologyIssues') or []
    hr_q, be_q = to_confirm.get('holeRegions') or {}, to_confirm.get('bathroomExhaust') or {}
    add('kitchen_bath_holes', '、'.join(hr_q.get('floors') or elev['floors']),
        f'厨卫留洞 PD1~PD3（已围合卫 {len(baths)} / 未围合待核 {len(topo_issues)} / 厨 {len(kitchens)} / 洗 {len(laundries)}）',
        f"厨房线索 {len(hr_q.get('kitchenClues') or [])} 处；卫生间围合待核 {len(topo_issues)} 处",
        '请逐层确认厨卫边界、厨房 PD3 油烟及是否设燃气热水器 PD2 与位置、以及每间卫生间明卫外窗直排或暗卫接井道 PD1 方案',
        p0='holeRegions', prio=2)
    for b_room in sorted(baths, key=lambda r: (str(r.get('floor') or 'ZZ'), str(r.get('id') or ''))):
        add('kitchen_bath_holes', str(b_room.get('floor') or '未标层'), f"卫生间 {b_room.get('id')} 排风 PD1",
            f"门句柄：{'、'.join(b_room.get('doors') or ()) or '待核'}",
            str(be_q.get('question') or '核定可用外窗中心直排、暗卫接井道或实墙排放方案'), p0='bathroomExhaust', prio=2)
    for issue in topo_issues:
        obj_ref = str(issue.get('object') or issue.get('handle') or '未具名对象').strip()
        issue_floor = str(issue.get('floor') or '') or (h_floor(obj_ref) if obj_ref.upper() in obj_by_h else '未标层模型区')
        detail = str(issue.get('detail') or '卫生间墙体未闭合或归属不唯一').strip()
        add('kitchen_bath_holes', issue_floor, f'卫生间围合待核 {obj_ref}', detail,
            '该对象未能落入唯一闭合卫生间房间，请核定围合边界、房名与排风点 PD1（不可计为已识别卫生间）',
            p0='bathroomExhaust', prio=2)

    # 9. stairs_outdoor_steps & 10. drainage_roof_rainwater
    if depth.get('plainLineStairRisk'):
        add('stairs_outdoor_steps', floors_label, '非原生天正楼梯替换', '检出楼梯间但原图 TDbRectStair/TDbMultiStair 数量为 0',
            '请确认楼梯跑型、踏步数与层高，须改为可编辑天正原生楼梯对象', prio=1)
    add('stairs_outdoor_steps', '顶层及首层入口', '顶层楼梯是否上屋面与室外台阶局部尺寸',
        f"原图原生楼梯 {summary.get('stairCount', 0)} 部（矩形 {summary.get('rectStairCount', 0)} / 多跑 {summary.get('multiStairCount', 0)}）",
        '请确认顶层楼梯是否继续上屋面（不上屋面仅标“下”），及各室外入口台阶踢面数 N、台阶宽、踏面宽、平台进深', prio=2)
    add('drainage_roof_rainwater', '阳台/露台/屋顶层',
        f"排水坡向、SU 屋顶四类顶视叠加与雨水管 Y1~Yn（阳台 {len(depth.get('balconies') or [])} / 露台 {len(depth.get('terraces') or [])}）",
        '屋顶及露台/阳台排水与雨水管定位需一次核定',
        '请确认阳台(1%)/露台(2%)/屋面坡度、有 SU 时的四类顶视叠加（主屋面/偏屋低屋面/栏顶/下层投影）、天沟檐口及连续顺号雨水管 Y1~Yn 位置', prio=3)

    # 11. layer0_and_nonnative_residuals
    res_parts = [
        lbl for cnt, lbl in (
            (len(summary.get('layer0Override250Handles') or []), f"0层ACI250 {len(summary.get('layer0Override250Handles') or [])} 个"),
            (len(summary.get('furnitureBlockCandidates') or []), f"疑似家具块 {len(summary.get('furnitureBlockCandidates') or [])} 个"),
            (len(summary.get('columnOutlineCandidates') or []), f"非原生柱轮廓 {len(summary.get('columnOutlineCandidates') or [])} 个"),
            (len(summary.get('wallGapDoorCandidates') or []), f"墙缺口二维块门 {len(summary.get('wallGapDoorCandidates') or [])} 处"),
        ) if cnt
    ]
    if res_parts:
        add('layer0_and_nonnative_residuals', floors_label, '原图 0 层残留与非原生构件处置', '、'.join(res_parts),
            '请确认 0 层 ACI 250 清理/归层、家具块保留、非原生柱转 TDbColumn 及墙缺口二维块门洞高转 TDbOpening', prio=4)

    cats_out, flat_items = [], []
    for idx, (key, title, _) in enumerate(CHECKLIST_CATEGORY_DEFS, 1):
        items = buckets[key]
        cats_out.append(dict(index=idx, key=key, title=title, status='needs_confirmation' if items else 'resolved_or_clear',
                             itemCount=len(items), items=items))
        flat_items.extend(items)
    return dict(contract=CHECKLIST_CONTRACT, totalItems=len(flat_items), categoryCount=len(cats_out),
                categories=cats_out, items=flat_items, perFloorElevationAudit=elev)


def _clip(text: str, limit: int) -> str:
    s = str(text or '').strip()
    return s if len(s) <= limit else (s[: max(1, limit - 1)] + '…')


def build_website_confirmation_summary(
    checklist: dict[str, Any], round_binding: dict[str, Any], *, channel_limit: int = WEBSITE_CHANNEL_LIMIT_CHARS,
) -> dict[str, Any]:
    """Build a priority-packed compact confirmation summary reserving space for high-priority items (F13)."""
    scope = round_binding.get('confirmationScope') or {}
    cov = scope.get('roundInputCoverageStatus') or 'unverified_no_manifest'
    bound, unread, extra_u = scope.get('boundReviewedScopes') or [], scope.get('unreadOrUnavailableScope') or [], scope.get('extraUnreadNotes') or []

    header = ['【建筑平面一次性确认清单】']
    if cov == 'unverified_no_manifest':
        header.append('【覆盖度提示】未提供可核对的当轮收件总账，当轮收件覆盖度未验证，不得宣称本轮资料已审齐。')
    elif cov == 'incomplete_missing_manifest_files':
        omitted = [u['displayName'] for u in unread if u.get('omittedFromCall') or u.get('reviewStatus') == 'unreadable']
        header.append(f"【覆盖度提示】当轮 job.json 存在 {len(omitted)} 份漏传或不可用附件（{'、'.join(omitted[:5])}），不得宣称本轮资料已审齐。")

    def scope_lines(*, compact: bool = False) -> list[str]:
        b_lim, u_lim, note_cap = (3, 3, 60) if compact else (None, None, None)
        b_parts = [f"{b['displayName']}[{b['shortSHA256']}:{b['reviewStatus']}]" for b in (bound if b_lim is None else bound[:b_lim])]
        if b_lim is not None and len(bound) > b_lim:
            b_parts.append(f'...共{len(bound)}份')
        out = ['已审快照：' + ('；'.join(b_parts) if b_parts else '无')]
        u_parts = []
        for u in (unread if u_lim is None else unread[:u_lim]):
            desc = u.get('unreviewedScope') or u.get('reason') or ''
            if note_cap:
                desc = _clip(desc, note_cap)
            u_parts.append(f"{u['displayName']}({u['reviewStatus']}{'/漏传' if u.get('omittedFromCall') else ''}:{desc})")
        if u_lim is not None and len(unread) > u_lim:
            u_parts.append(f'...共{len(unread)}项')
        if extra_u:
            for note in (extra_u if not compact else extra_u[:4]):
                u_parts.append(_clip(note, note_cap) if note_cap else note)
            if compact and len(extra_u) > 4:
                u_parts.append(f'...另{len(extra_u) - 4}条未读备注见明细')
        if u_parts:
            out.append('未读/不可用边界：' + '；'.join(u_parts))
        out.append('补件边界：本清单仅绑定上述已审快照指纹，后续新增或替换文件须按新指纹重新体检。')
        return out

    prioritized = sorted(checklist.get('items') or [], key=lambda x: (int(x.get('priority', 9)), str(x.get('id', ''))))
    item_lines = [f"{i}. [{it['id']}][{it['floor']}] {it['target']}：{it['reason']}" for i, it in enumerate(prioritized, 1)]
    full_text = '\n'.join([*header, *scope_lines(compact=False), '待确认事项：', *item_lines])
    full_len = len(full_text)
    if full_len <= channel_limit:
        return dict(contract=WEBSITE_SUMMARY_CONTRACT, channelLimitChars=channel_limit, text=full_text,
                    fullTextCharLength=full_len, charLength=full_len, fitsWithinChannelLimit=True,
                    includedItemIds=[it['id'] for it in prioritized], overflowDroppedItems=[], truncationWarning=None)

    footer_tpl = '\n【超限提示】另有 {n} 项未装入 {lim} 字上限（详见 intake-confirmation.md / intake-summary.json，勿宣称已完整发出）。'
    footer_max = len(footer_tpl.format(n=max(1, len(prioritized)), lim=channel_limit))
    # Cap scope prefix strictly so high-priority confirmation items always get substantial room (F13)
    prefix_budget = max(240, min(int(channel_limit * 0.45), channel_limit - footer_max - len('\n待确认事项：') - 260))
    prefix = '\n'.join([*header, *scope_lines(compact=False)])
    if len(prefix) > prefix_budget:
        prefix = '\n'.join([*header, *scope_lines(compact=True)])
    if len(prefix) > prefix_budget:
        prefix = prefix[: max(1, prefix_budget - 14)] + '…（完整范围见明细）'

    kept, used_len = [prefix, '待确认事项：'], len(prefix) + len('\n待确认事项：')
    included_ids, dropped = [], []
    for idx, (it, line) in enumerate(zip(prioritized, item_lines)):
        rem = len(prioritized) - idx - 1
        f_len = len(footer_tpl.format(n=max(1, rem + len(dropped)), lim=channel_limit))
        cand_line = line if len(line) <= 220 else _clip(line, 220)
        if not dropped and used_len + 1 + len(cand_line) + f_len <= channel_limit:
            kept.append(cand_line)
            used_len += 1 + len(cand_line)
            included_ids.append(it['id'])
        else:
            dropped.append({k: it[k] for k in ('id', 'category', 'floor', 'target', 'reason')})

    if not dropped:
        compact_footer = f'【精简提示】全部 {len(included_ids)} 项已装入 {channel_limit} 字上限（范围或部分长条目已精简，完整原文见 intake-confirmation.md）。'
        body = '\n'.join(kept)
        if len(body) + 1 + len(compact_footer) <= channel_limit:
            packed = body + '\n' + compact_footer
        else:
            packed = body[:channel_limit]
        warn = f'完整确认摘要 {full_len} 字超过网站通道上限 {channel_limit} 字，已精简范围/过长条目，全部 {len(included_ids)} 项均已装入（未丢弃条目）。'
    else:
        footer = footer_tpl.format(n=len(dropped), lim=channel_limit).lstrip('\n')
        body = '\n'.join(kept)
        if len(body) + 1 + len(footer) > channel_limit:
            avail = max(0, channel_limit - 1 - len(footer))
            body = body[:avail].rstrip('\n')
        packed = (body + '\n' + footer) if body else footer[:channel_limit]
        warn = f'完整确认摘要 {full_len} 字超过网站通道上限 {channel_limit} 字，已按优先级保留 {len(included_ids)} 项，溢出 {len(dropped)} 项。'
    return dict(contract=WEBSITE_SUMMARY_CONTRACT, channelLimitChars=channel_limit, text=packed,
                fullTextCharLength=full_len, charLength=len(packed), fitsWithinChannelLimit=False,
                includedItemIds=included_ids, overflowDroppedItems=dropped, truncationWarning=warn)


def render_unified_confirmation_markdown(
    summary: dict[str, Any], checklist: dict[str, Any], round_binding: dict[str, Any],
    website_summary: dict[str, Any], p0_draft: dict[str, Any] | None = None,
) -> str:
    """Render intake-confirmation.md strictly from the single-source checklist, scope, and compact summary (F12)."""
    scope, elev = round_binding.get('confirmationScope') or {}, checklist.get('perFloorElevationAudit') or {}
    lines = [
        '# 原图一次性体检与全量确认清单', '',
        '## 零、网站紧凑确认摘要（≤2000 字符通道同源块）', '', '```text', website_summary['text'], '```', '',
        f"- **字符占用**: `{website_summary['charLength']}` / `{website_summary['channelLimitChars']}`（完整 `{website_summary['fullTextCharLength']}`，可一次装入通道：`{website_summary['fitsWithinChannelLimit']}`）",
    ]
    if website_summary.get('truncationWarning'):
        lines.append(f"- **超限警告**: {website_summary['truncationWarning']}")
    lines.extend([
        '', '## 一、当轮收件总账、冻结快照指纹绑定与未读边界', '',
        f"- **收件覆盖状态 (`roundInputCoverageStatus`)**: `{scope.get('roundInputCoverageStatus')}`（完整覆盖：`{scope.get('roundInputCoverageComplete')}`）",
    ])
    if scope.get('roundInputCoverageStatus') == 'unverified_no_manifest':
        lines.append('- **明确声明**: 未提供可核对的当轮收件总账，当轮收件覆盖度未验证，不得宣称本轮资料已审齐。')
    elif scope.get('roundInputCoverageStatus') == 'incomplete_missing_manifest_files':
        lines.append('- **明确声明**: 当轮 `job.json` 存在未被调用方传入的漏传或不可用附件，当轮收件覆盖不完整，不得宣称本轮资料已审齐。')
    lines.extend(['', '### 已审阅冻结快照范围 (`boundReviewedScopes`)', ''])
    for item in scope.get('boundReviewedScopes') or []:
        lines.append(f"- `{item['inputId']}` ({item['role']} / {item['displayName']}) | SHA-256: `{item['snapshotSHA256']}` | 状态: `{item['reviewStatus']}` | 已审范围: {item['reviewedScope']} | 依据: {item['reviewEvidence']}")
    lines.extend(['', '### 未读、不可用或漏传边界 (`unreadOrUnavailableScope`)', ''])
    unread = scope.get('unreadOrUnavailableScope') or []
    extra_notes = scope.get('extraUnreadNotes') or []
    if unread:
        for item in unread:
            sha_txt = f"`{item['snapshotSHA256']}`" if item.get('snapshotSHA256') else '`null`'
            omit_txt = '（总账漏传 omittedFromCall）' if item.get('omittedFromCall') else ''
            lines.append(f"- `{item['inputId']}` ({item['displayName']}){omit_txt} | SHA-256: {sha_txt} | 状态: `{item['reviewStatus']}` | 未审范围: {item.get('unreviewedScope')} | 说明: {item.get('reason')}")
    elif extra_notes:
        lines.append('- 已登记收件快照均已审阅，但存在以下补充未读边界，不得宣称全范围已审齐：')
    else:
        lines.append('- 当轮全部已登记收件快照均已完成全量审阅，且无额外未读范围说明。')
    lines.extend(f'- 补充未读边界: {note}' for note in extra_notes)
    lines.append(f"- **后续补件边界**: {scope.get('futureSupplementBoundary')}")

    lines.extend([
        '', '## 二、原图基础体检概览', '',
        f"- **原图 SHA-256**: `{summary.get('sourceSHA256')}`",
        f"- **墙体 (`TDbWall`)**: `{summary.get('wallCount', 0)}` 段，原生 Z 高分布(mm)：`{summary.get('wallZHeightDistributionMM')}`",
        f"- **逐层标高符号 (`TDbSymbElevation`)**: 总计 `{summary.get('elevationSymbolCount', 0)}` 个，分楼层/分区：`{elev.get('elevationCountByFloor')}`，缺标高层/区：`{elev.get('floorsMissingElevations')}`",
        f"- **轴号 (`TDbAxisLabelSet`)**: `{summary.get('axisLabelSetCount', 0)}` 个；**门窗 (`TDbOpening`)**: `{summary.get('openingCount', 0)}` 樘（冲突 `{len(summary.get('openingConflicts') or [])}` / 空编号 `{summary.get('blankOpeningCount', 0)}`）；**楼梯**: `{summary.get('stairCount', 0)}` 部",
        f"- **非标残留初筛**: 0 层 `{summary.get('layer0Count', 0)}`（ACI 250 `{len(summary.get('layer0Override250Handles') or [])}`）、非 ByLayer 色 `{summary.get('colorOverrideCount', 0)}`、家具块 `{len(summary.get('furnitureBlockCandidates') or [])}`、柱轮廓 `{len(summary.get('columnOutlineCandidates') or [])}`、墙缺口门块 `{len(summary.get('wallGapDoorCandidates') or [])}`",
        '', f"## 三、11 类一次性全量确认清单（总计 `{checklist['totalItems']}` 项，与 `intake-summary.json` 严格同源）", '',
    ])
    for cat in checklist.get('categories') or []:
        lines.extend([f"### {cat['index']}. {cat['title']}（`{cat['key']}`，共 {cat['itemCount']} 项）", ''])
        if cat['items']:
            lines.extend(f"- **[{it['id']}]**（楼层：`{it['floor']}`｜对象：{it['target']}）｜依据：{it['materialBasis']}｜确认项：{it['reason']}" for it in cat['items'])
        else:
            lines.append('- 当前无未决确认项（`resolved_or_clear`）。')
        lines.append('')
    if summary.get('textHints'):
        lines.extend(['## 四、图名、层高及关键文字提示', ''])
        lines.extend(f"- `{h.get('handle')}` [{h.get('layer')}]: {h.get('text')}" for h in (summary.get('textHints') or [])[:25])
        lines.append('')
    if p0_draft is not None:
        lines.extend([
            '## 五、P0 独立依据草稿衔接', '',
            '- 上述 11 类清单已完整合入 `p0-evidence-draft.json` 的 `toConfirm` 全部 5 域（`openings` / `holeRegions` / `datums` / `offsetWallAxes` / `bathroomExhaust`）。定案后请另存正式 `p0-evidence.json` 并冻结路径与 SHA-256。',
            '- **重要门禁声明**：本确认清单及绑定范围仅用于一次性向用户确认项目参数，**绝不构成** P04/P06 正式签发或 `pendingAuthorization` 授权依据。',
        ])
    return '\n'.join(lines) + '\n'
