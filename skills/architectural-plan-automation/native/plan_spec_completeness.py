"""Full construction-plan depth completeness checks for strict spec assembly."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from p0_openings import with_native_kinds


def _row_center(row: dict[str, Any]) -> tuple[float, float] | None:
    bounds = row.get("bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        p0, p1 = bounds[0], bounds[1]
        if isinstance(p0, (list, tuple)) and isinstance(p1, (list, tuple)) and len(p0) >= 2 and len(p1) >= 2:
            return ((float(p0[0]) + float(p1[0])) * 0.5, (float(p0[1]) + float(p1[1])) * 0.5)
    grips = row.get("grips")
    if isinstance(grips, (list, tuple)) and grips:
        pts = [g for g in grips if isinstance(g, (list, tuple)) and len(g) >= 2]
        if pts:
            return (sum(float(p[0]) for p in pts) / len(pts), sum(float(p[1]) for p in pts) / len(pts))
    return None


def _walk_survey_geom_texts(node: Any, out: list[str], *, visible_only: bool = True) -> None:
    if not isinstance(node, dict):
        return
    if visible_only and node.get("visibleForPlot") is False:
        return
    val = node.get("value")
    if isinstance(val, str) and val.strip():
        out.append(val.strip())
    for ch in node.get("children") or ():
        _walk_survey_geom_texts(ch, out, visible_only=visible_only)


def _survey_row_visible(row: dict[str, Any]) -> bool:
    if row.get("visibleForPlot") is False:
        return False
    geom = row.get("geometry")
    if isinstance(geom, dict) and geom.get("visibleForPlot") is False:
        return False
    return True


def _collect_plan_texts(
    plan: dict[str, Any],
    survey_rows: list[dict[str, Any]] | None,
) -> list[tuple[str, str, list[float] | None, Any, str]]:
    """Collect visible (layer, text, center, floor, identity) tuples from survey rows, room-tag blocks, and planned rooms."""
    items: list[tuple[str, str, list[float] | None, Any, str]] = []
    replaced_handles: set[str] = set()
    for idx, rm in enumerate(plan.get("rooms") or ()):
        if isinstance(rm, dict):
            rh = str(rm.get("h") or rm.get("sourceHandle") or rm.get("handle") or "").strip().upper()
            if rh:
                replaced_handles.add(rh)
            name = str(rm.get("text") or rm.get("name") or "").strip()
            if name:
                pt = rm.get("center") or rm.get("point") or rm.get("position")
                ctr = [float(pt[0]), float(pt[1])] if isinstance(pt, (list, tuple)) and len(pt) >= 2 else None
                items.append(("A-房间名称", name, ctr, rm.get("floor"), f"plan:{rh or idx}"))
    for row in survey_rows or ():
        if not isinstance(row, dict) or not _survey_row_visible(row):
            continue
        h = str(row.get("handle") or "").strip().upper()
        lyr = str(row.get("layer") or "")
        if h and h in replaced_handles:
            continue
        is_room_lyr = lyr == "A-房间名称" or "房间" in lyr
        rtype = row.get("type")
        if rtype in ("AcDbText", "AcDbMText", "TDbText") or (rtype == "AcDbBlockReference" and is_room_lyr):
            vals: list[str] = []
            _walk_survey_geom_texts(row.get("geometry"), vals, visible_only=True)
            for bt in row.get("blockTexts") or ():
                s = str(bt or "").strip()
                if s and s not in vals:
                    vals.append(s)
            rc = _row_center(row)
            ctr = [rc[0], rc[1]] if rc is not None else None
            for v in vals:
                items.append((lyr, v, ctr, row.get("floor"), f"src:{h or v}"))
    return items


def _retained_source_finish_datum_rows(
    survey_rows: list[dict[str, Any]] | None,
    p0_evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return visible, readable finish-level TDbSymbElevation rows not retired or excluded."""
    if not survey_rows:
        return []
    from p0_datums import _near as datum_near, _value as datum_value
    retired = {
        str(item.get("handle") or "").strip().upper()
        for item in (p0_evidence.get("retiredDatums") or ())
        if isinstance(item, dict) and item.get("handle")
    }
    non_finish_items = [item for item in (p0_evidence.get("nonFinishDatums") or ()) if isinstance(item, dict)]
    non_finish_handles = {
        str(item.get("handle") or item.get("sourceHandle") or "").strip().upper()
        for item in non_finish_items
        if item.get("handle") or item.get("sourceHandle")
    }
    kept: list[dict[str, Any]] = []
    for row in survey_rows:
        if not isinstance(row, dict) or row.get("type") != "TDbSymbElevation" or not _survey_row_visible(row):
            continue
        h = str(row.get("handle") or "").strip().upper()
        if h in retired or h in non_finish_handles:
            continue
        point = next(iter(row.get("grips") or ()), None)
        if any(item.get("point") and datum_near(point, item.get("point")) for item in non_finish_items):
            continue
        vals: list[str] = []
        _walk_survey_geom_texts(row.get("geometry"), vals, visible_only=True)
        if any(datum_value(v) is not None for v in vals):
            kept.append(row)
    return kept


def _has_retained_source_finish_datum(
    survey_rows: list[dict[str, Any]] | None,
    p0_evidence: dict[str, Any],
) -> bool:
    return bool(_retained_source_finish_datum_rows(survey_rows, p0_evidence))


def _has_survey_rainwater_callout(survey_rows: list[dict[str, Any]] | None) -> bool:
    """Detect visible native Y1..Yn rainwater standpipe callouts in survey rows."""
    if not survey_rows:
        return False
    from plan_construction_depth import _PIPE_RE, _norm as _depth_norm
    callout_types = ("TDbSymbMultiLeader", "TDbSymbComposing", "TDbSymbArrow", "AcDbText", "AcDbMText", "TDbText", "AcDbLeader")
    for row in survey_rows:
        if not isinstance(row, dict) or not _survey_row_visible(row) or row.get("type") not in callout_types:
            continue
        vals: list[str] = []
        _walk_survey_geom_texts(row.get("geometry"), vals, visible_only=True)
        for v in vals:
            if _PIPE_RE.match(_depth_norm(v).upper()):
                return True
    return False


def _normalized_kb_holes(
    plan: dict[str, Any],
    depth: dict[str, Any],
    p0_evidence: dict[str, Any],
    *,
    survey_rows: list[dict[str, Any]] | None = None,
    survey_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return kitchenBathHoles after bathroom PD1 auto-derivation when survey topology is available."""
    raw_holes = list(depth.get("kitchenBathHoles") or ())
    if not survey_rows:
        return raw_holes
    try:
        from p1_rooms import analyze_from_evidence
        from p1_room_writer import normalize as normalize_room_depth
        typed_rows = with_native_kinds(survey_rows, survey_path) if survey_path is not None else survey_rows
        topology = analyze_from_evidence(typed_rows, p0_evidence)
        adoptions = p0_evidence.get("bathroomExhaust") or ()
        if topology.get("rooms") or adoptions:
            _, norm_depth = normalize_room_depth(plan, depth, topology, adoptions)
            return list(norm_depth.get("kitchenBathHoles") or ())
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        pass
    return raw_holes


def _validate_full_depth_completeness(
    plan: dict[str, Any],
    basis: dict[str, Any],
    p0_evidence: dict[str, Any],
    *,
    survey_rows: list[dict[str, Any]] | None = None,
    survey_path: Path | str | None = None,
    evidence_dir: Path | str | None = None,
) -> None:
    """Block strict assembly of shallow plans missing mandatory construction-plan depth sections."""
    has_walls = bool(plan.get("walls"))
    if not has_walls:
        return
    from p0_datums import valid_no_datums_basis
    from plan_depth_titles import (
        _balcony_terrace_missing_zones,
        _has_free_draining_roof_zone,
        _has_roof_drainage_zone,
        _nonblank_str,
        _norm_floor_id,
        _sheets_or_paper_has_roof,
    )
    retained_datums = _retained_source_finish_datum_rows(survey_rows, p0_evidence)
    # Deduplicate plan.datums vs p0_evidence.datums (assembler copies decisions.datums into both)
    raw_planned = list(plan.get("datums") or ())
    if not raw_planned:
        raw_planned = list(p0_evidence.get("datums") or ())
    else:
        seen_d = {(str(d.get("floor")), str(d.get("value")), tuple(d.get("point")[:2]) if isinstance(d.get("point"), (list, tuple)) and len(d.get("point")) >= 2 else None) for d in raw_planned if isinstance(d, dict)}
        for d in (p0_evidence.get("datums") or ()):
            if not isinstance(d, dict):
                continue
            key = (str(d.get("floor")), str(d.get("value")), tuple(d.get("point")[:2]) if isinstance(d.get("point"), (list, tuple)) and len(d.get("point")) >= 2 else None)
            if key not in seen_d:
                seen_d.add(key)
                raw_planned.append(d)
    planned_datums = raw_planned
    waiver_ok = valid_no_datums_basis(p0_evidence, base_dir=evidence_dir)
    if not (planned_datums or retained_datums) and not waiver_ok:
        raise ValueError("strict 装配禁止全图零标高：请填写各层完成面标高 datums、保留原图可打印原生标高，或提供经核验的结构化专项图 noDatumsBasis")
    wall_floor_entries = [
        f for f in ((basis.get("wallHeights") or {}).get("floors") or ())
        if isinstance(f, dict) and (f.get("floor") or f.get("name")) and (f.get("walls") or ())
    ]
    wall_floors = [_norm_floor_id(f.get("floor") or f.get("name")) for f in wall_floor_entries]
    wall_floors = [fl for fl in wall_floors if fl]
    if len(wall_floors) >= 2 and not waiver_ok:
        if len(planned_datums) + len(retained_datums) < len(wall_floors):
            raise ValueError(
                f"strict 装配存在 {len(wall_floors)} 个主体楼层（{', '.join(wall_floors)}），"
                f"但完成面标高总数仅 {len(planned_datums) + len(retained_datums)} 个，至少有一层缺标高"
            )
        # Build per-floor wall bboxes from survey_rows to spatially resolve untagged datums
        survey_by_h = {str(r.get("handle") or "").strip().upper(): r for r in (survey_rows or ()) if isinstance(r, dict) and r.get("handle")}
        floor_boxes: dict[str, list[float]] = {}
        for f_ent in wall_floor_entries:
            fl_id = _norm_floor_id(f_ent.get("floor") or f_ent.get("name"))
            if not fl_id:
                continue
            for w in f_ent.get("walls") or ():
                wh = str(w.get("handle") if isinstance(w, dict) else w or "").strip().upper()
                sr = survey_by_h.get(wh)
                b = sr.get("bounds") if isinstance(sr, dict) else None
                if isinstance(b, (list, tuple)) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2:
                    x0, y0, x1, y1 = float(b[0][0]), float(b[0][1]), float(b[1][0]), float(b[1][1])
                    if fl_id not in floor_boxes:
                        floor_boxes[fl_id] = [x0, y0, x1, y1]
                    else:
                        fb = floor_boxes[fl_id]
                        fb[0], fb[1], fb[2], fb[3] = min(fb[0], x0), min(fb[1], y0), max(fb[2], x1), max(fb[3], y1)

        def _resolve_datum_floor(fl_raw: Any, pt: Any) -> str | None:
            nf = _norm_floor_id(fl_raw)
            if nf:
                return nf
            if isinstance(pt, (list, tuple)) and len(pt) >= 2 and floor_boxes:
                px, py = float(pt[0]), float(pt[1])
                best_fl, best_d = None, 5000.0
                for fl_id, (x0, y0, x1, y1) in floor_boxes.items():
                    d = ((max(x0 - px, 0.0, px - x1)) ** 2 + (max(y0 - py, 0.0, py - y1)) ** 2) ** 0.5
                    if d <= best_d:
                        best_d, best_fl = d, fl_id
                return best_fl
            return None

        covered_floors: set[str] = set()
        unresolved = 0
        for d in planned_datums:
            if not isinstance(d, dict):
                continue
            fl_id = _resolve_datum_floor(d.get("floor"), d.get("point") or d.get("position"))
            if fl_id:
                covered_floors.add(fl_id)
            else:
                unresolved += 1
        for r in retained_datums:
            pt = next(iter(r.get("grips") or ()), None) or _row_center(r)
            fl_id = _resolve_datum_floor(r.get("floor"), pt)
            if fl_id:
                covered_floors.add(fl_id)
            else:
                unresolved += 1
        missing_fls = [fl for fl in wall_floors if fl not in covered_floors]
        if missing_fls:
            hint = f"（另有 {unresolved} 个未绑定楼层标高，请补充 floor 或有效坐标）" if unresolved else ""
            raise ValueError(f"strict 装配存在多楼层墙体，但以下楼层缺少完成面标高：{', '.join(missing_fls)}{hint}")

    depth = basis.get("constructionDepth") or {}
    bs = depth.get("bottomStrip") or {}
    if bs.get("required", True):
        if not _nonblank_str(bs.get("doorJambText")) or not _nonblank_str(bs.get("exteriorWallThicknessText")):
            raise ValueError("strict 装配缺少 constructionDepth.bottomStrip 门垛（doorJambText）或外墙厚（exteriorWallThicknessText）")
    sheets_cfg = (depth.get("titleAndArea") or {}).get("sheets") or ()
    if not sheets_cfg:
        raise ValueError("strict 装配缺少 constructionDepth.titleAndArea.sheets 图名与面积核验清单")

    from ac_room_coverage import classify_wet_or_drainage_room, required_room as ac_required_room
    reference=set((basis.get('sourceGuard') or {}).get('referenceHandles',[]))
    items = _collect_plan_texts(plan, [r for r in survey_rows or [] if r.get('handle') not in reference])
    kitchen_rooms: list[tuple[str, str | None]] = []
    seen_kitchen_ids: set[str] = set()
    has_bath = False
    balcony_terrace_rooms: list[tuple[str, list[float] | None, Any]] = []
    seen_balc_ids: set[str] = set()
    has_roof_drain = _sheets_or_paper_has_roof(sheets_cfg)
    has_gutter = False
    has_steps = False
    has_stair_text = False
    has_ac_room = False
    roof_layers = ("A-房间名称", "PUB_TEXT", "PUB_TITLE", "A-屋面", "A-排水", "A-雨水立管", "TEXT", "0")
    for lyr, val, ctr, fl, ident in items:
        is_void = any(tok in val for tok in ("上空", "挑空"))
        if not is_void and (any(tok in val for tok in ("砖砌踏步", "台阶")) or any(tok in lyr for tok in ("踏步", "台阶"))):
            has_steps = True
        if not is_void and lyr in roof_layers and any(tok in val for tok in ("屋面", "屋顶", "天沟")):
            has_roof_drain = True
            if "天沟" in val:
                has_gutter = True
        is_room_lyr = lyr == "A-房间名称" or "房间" in lyr
        if not is_room_lyr and lyr not in ("PUB_TEXT", "TEXT"):
            continue
        cls = classify_wet_or_drainage_room(val)
        if cls in ("balcony", "terrace"):
            if ident not in seen_balc_ids:
                seen_balc_ids.add(ident)
                balcony_terrace_rooms.append((val, ctr, fl))
        if not is_room_lyr:
            continue
        if not is_void and any(tok in val for tok in ("门厅", "街檐")):
            has_steps = True
        if "楼梯" in val:
            has_stair_text = True
        if cls == "kitchen":
            if ident not in seen_kitchen_ids:
                seen_kitchen_ids.add(ident)
                kitchen_rooms.append((ident, _norm_floor_id(fl)))
        elif cls == "bath":
            has_bath = True
        if ac_required_room(val):
            has_ac_room = True

    has_kitchen = bool(kitchen_rooms)
    has_balcony_terrace = bool(balcony_terrace_rooms)
    no_stairs_basis = _nonblank_str(depth.get("noStairsBasis"))
    no_steps_basis = _nonblank_str(depth.get("noOutdoorStepsBasis"))
    no_drain_basis = _nonblank_str(depth.get("noDrainageBasis"))
    no_pipes_basis = _nonblank_str(depth.get("noRainwaterPipesBasis"))

    if has_kitchen or has_bath:
        norm_holes = _normalized_kb_holes(plan, depth, p0_evidence, survey_rows=survey_rows, survey_path=survey_path)
        pd3_holes = [h for h in norm_holes if isinstance(h, dict) and str(h.get("code") or "").strip().upper() == "PD3"]
        pd2_holes = [h for h in norm_holes if isinstance(h, dict) and str(h.get("code") or "").strip().upper() == "PD2"]
        has_bath_hole = any(isinstance(h, dict) and str(h.get("code") or "").strip().upper() == "PD1" for h in norm_holes) or bool(p0_evidence.get("bathroomExhaust"))
        if has_kitchen and not p0_evidence.get("noKitchens"):
            if len(pd3_holes) < len(kitchen_rooms):
                raise ValueError(f"strict 装配检测到 {len(kitchen_rooms)} 间厨房，但仅登记 {len(pd3_holes)} 个油烟孔 PD3（每间厨房须配置对应 PD3，PD2 不可替代 PD3）")
            k_floors = [fl for _, fl in kitchen_rooms if fl]
            if k_floors and all(isinstance(h, dict) and _norm_floor_id(h.get("floor")) for h in pd3_holes):
                for fl in sorted(set(k_floors)):
                    need_k = sum(1 for _, kf in kitchen_rooms if kf == fl)
                    have_pd3 = sum(1 for h in pd3_holes if _norm_floor_id(h.get("floor")) == fl)
                    if have_pd3 < need_k:
                        raise ValueError(f"strict 装配第 {fl} 层有 {need_k} 间厨房，但仅配置 {have_pd3} 个 PD3 油烟孔")
            water_heaters = list(depth.get("waterHeaters") or ())
            if len(water_heaters) > len(pd2_holes):
                raise ValueError(f"strict 装配配置了 {len(water_heaters)} 台厨房燃气热水器，但仅登记 {len(pd2_holes)} 个燃气排气孔 PD2")
        if has_bath and not has_bath_hole and not p0_evidence.get("noWetAreas"):
            raise ValueError("strict 装配检测到卫生间房间，但规范化后仍缺少 PD1 留洞（请填 kitchenBathHoles 或 bathroomExhaust，或确保原图卫生间具备可派生单外窗）")

    has_stair_obj = any(
        isinstance(r, dict) and _survey_row_visible(r) and r.get("type") in ("TDbRectStair", "TDbMultiStair", "TDbArcStair", "TDbSpiralStair")
        for r in (survey_rows or ())
    )
    if (has_stair_obj or has_stair_text) and not depth.get("stairs") and not no_stairs_basis and not depth.get("allowLineworkStair"):
        raise ValueError("strict 装配检测到楼梯/楼梯间，但 constructionDepth.stairs 为空且缺少非空文本 noStairsBasis")
    stairs_in_scope = bool(depth.get("stairs")) or ((has_stair_obj or has_stair_text) and not no_stairs_basis)
    if stairs_in_scope and type(depth.get("topFloorStairToRoof")) is not bool:
        raise ValueError("strict 装配缺少顶层楼梯去向 constructionDepth.topFloorStairToRoof（true/false）")
    if has_steps and not depth.get("outdoorSteps") and not no_steps_basis:
        raise ValueError("strict 装配检测到门厅/街檐/室外台阶线索，但 constructionDepth.outdoorSteps 为空且缺少非空文本 noOutdoorStepsBasis")
    missing_balc = _balcony_terrace_missing_zones(balcony_terrace_rooms, depth.get("drainageZones") or ())
    if missing_balc:
        raise ValueError(f"strict 装配检测到实际阳台/露台（{', '.join(missing_balc[:6])}）缺少非豁免的阳台/露台坡向区（屋面 freeDrainage 或 noDrainageBasis 不可豁免阳台/露台坡向）")
    has_collected_gutter = any(
        isinstance(z, dict) and not z.get("freeDrainage") and _nonblank_str(z.get("slope"))
        and ("天沟" in str(z.get("name") or "") or "屋面" in str(z.get("name") or ""))
        for z in (depth.get("drainageZones") or ())
    )
    if has_gutter and not has_collected_gutter and not no_drain_basis:
        raise ValueError("strict 装配检测到天沟，但 constructionDepth.drainageZones 缺少非自由排水的天沟/屋面坡向区")
    if has_roof_drain and not _has_roof_drainage_zone(depth.get("drainageZones") or ()) and not no_drain_basis:
        raise ValueError("strict 装配检测到屋面/屋顶/天沟，但 constructionDepth.drainageZones 缺少屋面坡向区/自由排水声明且缺少非空文本 noDrainageBasis")
    has_pipe_callout = _has_survey_rainwater_callout(survey_rows)
    free_roof_only = _has_free_draining_roof_zone(depth.get("drainageZones") or ()) and not (has_balcony_terrace or has_gutter or has_pipe_callout)
    if (has_balcony_terrace or has_gutter or has_pipe_callout or (has_roof_drain and not free_roof_only)) and not depth.get("rainwaterPipes") and not no_pipes_basis:
        raise ValueError("strict 装配检测到屋面/天沟/露台/阳台或原图雨水立管，但 constructionDepth.rainwaterPipes 为空且缺少非空文本 noRainwaterPipesBasis")
    ac_systems = ((basis.get("indoorAC") or {}).get("systems") or ())
    if has_ac_room and not ac_systems and not _nonblank_str(p0_evidence.get("noIndoorACBasis")):
        raise ValueError("strict 装配检测到应设空调房间，但 indoorAC.systems 为空（严禁跳过室内外空调深化）")
