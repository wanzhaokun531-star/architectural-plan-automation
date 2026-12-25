"""Bind surveyed walls to floors and freeze measured wall geometry and heights."""
from __future__ import annotations

import math
from typing import Any

from wall_height_pipeline import (
    TOLERANCE_MM as _WALL_TOLERANCE_MM,
    _finite as _wall_finite,
    _readable as _wall_readable,
    _wall_from_model_row,
)


def _row_center(row: dict[str, Any]) -> tuple[float, float] | None:
    bounds = row.get("bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        try:
            x0, y0 = float(bounds[0][0]), float(bounds[0][1])
            x1, y1 = float(bounds[1][0]), float(bounds[1][1])
            return ((x0 + x1) * 0.5, (y0 + y1) * 0.5)
        except (TypeError, ValueError, IndexError):
            pass
    grips = row.get("grips") or ()
    if grips and isinstance(grips[0], (list, tuple)) and len(grips[0]) >= 2:
        return (float(grips[0][0]), float(grips[0][1]))
    ws = row.get("wallStart")
    we = row.get("wallEnd")
    if isinstance(ws, (list, tuple)) and isinstance(we, (list, tuple)) and len(ws) >= 2 and len(we) >= 2:
        return ((float(ws[0]) + float(we[0])) * 0.5, (float(ws[1]) + float(we[1])) * 0.5)
    return None


def _in_floor_spec(
    row: dict[str, Any],
    floor_cfg: dict[str, Any],
    *,
    single_floor: bool,
    wall_bbox: tuple[float, float, float, float] | None = None,
) -> bool:
    handle = str(row.get("handle") or "").upper()
    explicit = {str(h).upper() for h in (floor_cfg.get("handles") or ())}
    if explicit:
        if row.get("type") == "TDbWall":
            return handle in explicit
        if handle in explicit:
            return True
    row_floor = row.get("floor")
    cfg_floor = str(floor_cfg.get("floor") or "").strip()
    if row_floor is not None and cfg_floor:
        return str(row_floor).strip() == cfg_floor
    center = _row_center(row)
    b = floor_cfg.get("bounds")
    if center and isinstance(b, (list, tuple)) and len(b) == 2:
        return b[0][0] <= center[0] <= b[1][0] and b[0][1] <= center[1] <= b[1][1]
    yr = floor_cfg.get("yRange")
    if center and isinstance(yr, (list, tuple)) and len(yr) == 2:
        return float(yr[0]) <= center[1] <= float(yr[1])
    if center and wall_bbox is not None:
        return (wall_bbox[0] - 2500.0 <= center[0] <= wall_bbox[2] + 2500.0
                and wall_bbox[1] - 2500.0 <= center[1] <= wall_bbox[3] + 2500.0)
    return single_floor


def _freeze_survey_wall(
    row: dict[str, Any],
    target_mm: float,
    *,
    low_wall_override: bool | None = None,
) -> dict[str, Any]:
    """Freeze a survey TDbWall row into the full record schema required by wall_height_pipeline.compare_walls()."""
    handle = str(row.get("handle") or "").upper()
    wall = _wall_from_model_row(row)
    bounds = row.get("bounds")
    has_bounds_3d = (
        isinstance(bounds, (list, tuple))
        and len(bounds) == 2
        and isinstance(bounds[0], (list, tuple))
        and isinstance(bounds[1], (list, tuple))
        and len(bounds[0]) >= 3
        and len(bounds[1]) >= 3
        and _wall_finite(bounds[0][2])
        and _wall_finite(bounds[1][2])
    )
    grips = row.get("grips") or ()

    base = wall.get("base")
    if base is None:
        if has_bounds_3d:
            base = float(bounds[0][2])
        elif grips and isinstance(grips[0], (list, tuple)) and len(grips[0]) >= 3 and _wall_finite(grips[0][2]):
            base = float(grips[0][2])

    height = wall.get("height")
    if height is None and has_bounds_3d:
        z_span = float(bounds[1][2]) - float(bounds[0][2])
        if z_span > _WALL_TOLERANCE_MM:
            height = z_span

    left = wall.get("left")
    right = wall.get("right")

    start = wall.get("start")
    end = wall.get("end")
    is_degenerate = bool(
        start is not None
        and end is not None
        and math.hypot(end[0] - start[0], end[1] - start[1]) <= 1e-6
    )

    if low_wall_override is not None:
        low_wall = bool(low_wall_override)
    elif type(wall.get("nativeLowWall")) is bool:
        low_wall = wall["nativeLowWall"]
    else:
        hints = [
            str(row.get("layer") or ""),
            str((row.get("geometry") or {}).get("value") or "") if isinstance(row.get("geometry"), dict) else "",
        ]
        low_wall = any("矮墙" in t or "lowwall" in t.lower() for t in hints)

    if height is None and not low_wall:
        height = float(target_mm)

    return {
        "handle": handle,
        "nativeLowWall": low_wall,
        "heightOnlyDegenerate": is_degenerate,
        "height": height,
        "base": base,
        "left": left,
        "right": right,
        "start": start,
        "end": end,
    }


def _assemble_walls_and_heights(
    survey_rows: list[dict[str, Any]],
    floors_cfg: list[dict[str, Any]],
    excluded_cfg: list[Any],
    *,
    strict: bool,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any], dict[str, list[dict[str, Any]]]]:
    excluded_rows: list[dict[str, Any]] = []
    excluded_handles: set[str] = set()
    for item in excluded_cfg:
        if isinstance(item, dict):
            h = str(item.get("handle") or "").upper()
            if h:
                usage = str(item.get("usage") or "围墙")
                role = str(item.get("role") or ("roof" if "屋" in usage else "confirmed-non-floor"))
                excluded_handles.add(h)
                excluded_rows.append({
                    "handle": h,
                    "role": role,
                    "usage": usage,
                    "reason": str(item.get("reason") or "project-decisions"),
                })
        elif item:
            h = str(item).upper()
            excluded_handles.add(h)
            excluded_rows.append({
                "handle": h,
                "role": "confirmed-non-floor",
                "usage": "围墙",
                "reason": "project-decisions",
            })

    walls = [r for r in survey_rows if r.get("type") == "TDbWall" and str(r.get("handle") or "").upper() not in excluded_handles]
    if strict and not floors_cfg:
        raise ValueError("decisions.floors 不能为空，须按楼层提供层高 heightMM / targetMM。")

    single = len(floors_cfg) == 1
    assigned_handles: dict[str, str] = {}
    plan_walls: list[dict[str, Any]] = []
    basis_floors: list[dict[str, Any]] = []
    floor_objects_map: dict[str, list[dict[str, Any]]] = {}
    floor_bboxes: dict[str, tuple[float, float, float, float] | None] = {}

    for fcfg in floors_cfg:
        flabel = str(fcfg.get("floor") or "").strip()
        if not flabel:
            raise ValueError("decisions.floors 存在缺少 floor 标识的条目。")
        h_mm = fcfg.get("targetMM") if fcfg.get("targetMM") is not None else fcfg.get("heightMM")
        if strict and (type(h_mm) not in (int, float) or float(h_mm) <= 0):
            raise ValueError(f"楼层 {flabel} 缺少正数层高 heightMM / targetMM。")
        target_mm = float(h_mm or 3300.0)
        low_wall_set = {str(h).upper() for h in (fcfg.get("lowWallHandles") or ())}
        matched_frozen_walls: list[dict[str, Any]] = []
        regular_handles: list[str] = []
        low_groups: dict[float, list[str]] = {}
        for w in walls:
            if _in_floor_spec(w, fcfg, single_floor=single):
                wh = str(w.get("handle") or "").upper()
                if wh in assigned_handles:
                    raise ValueError(f"墙体 {wh} 同时落入楼层 {assigned_handles[wh]} 与 {flabel}，请拆分边界或显式 handles。")
                assigned_handles[wh] = flabel
                frozen_wall = _freeze_survey_wall(
                    w,
                    target_mm,
                    low_wall_override=(True if wh in low_wall_set else None),
                )
                if strict:
                    missing_fields = [
                        k for k in ("base", "left", "right", "start", "end")
                        if not _wall_readable(k, frozen_wall.get(k))
                    ]
                    if missing_fields:
                        raise ValueError(f"墙体 {wh} 缺少终核所需冻结保护字段：{', '.join(missing_fields)}")
                    if frozen_wall["nativeLowWall"] and not _wall_readable("height", frozen_wall.get("height")):
                        raise ValueError(f"矮墙 {wh} 缺少可读的原生冻结高度 height。")
                matched_frozen_walls.append(frozen_wall)
                if frozen_wall["nativeLowWall"] and _wall_readable("height", frozen_wall.get("height")):
                    low_groups.setdefault(float(frozen_wall["height"]), []).append(wh)
                else:
                    regular_handles.append(wh)
        if regular_handles:
            plan_walls.append({"height": target_mm, "handles": regular_handles})
        for low_h, low_handles in sorted(low_groups.items()):
            plan_walls.append({"height": low_h, "handles": low_handles})
        basis_floors.append({
            "floor": flabel,
            "targetMM": target_mm,
            "heightMM": target_mm,
            "basis": str(fcfg.get("basis") or "project-decisions"),
            "walls": matched_frozen_walls,
        })
        w_xs: list[float] = []
        w_ys: list[float] = []
        for fw in matched_frozen_walls:
            for pt in (fw.get("start"), fw.get("end")):
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    w_xs.append(float(pt[0]))
                    w_ys.append(float(pt[1]))
        wall_bbox = (min(w_xs), min(w_ys), max(w_xs), max(w_ys)) if (w_xs and w_ys) else None
        floor_bboxes[flabel] = wall_bbox
        floor_objects_map[flabel] = []

    # Assign non-wall objects cleanly (avoiding cross-floor contamination in adjacent multi-storey layouts)
    for obj in survey_rows:
        if str(obj.get("handle") or "").upper() in excluded_handles:
            continue
        if obj.get("type") == "TDbWall":
            owner_fl = assigned_handles.get(str(obj.get("handle") or "").upper())
            if owner_fl in floor_objects_map:
                floor_objects_map[owner_fl].append(obj)
            continue
        explicit_matches = [
            str(fcfg.get("floor") or "").strip()
            for fcfg in floors_cfg
            if _in_floor_spec(obj, fcfg, single_floor=single, wall_bbox=None)
        ]
        if explicit_matches:
            for fl in explicit_matches:
                floor_objects_map[fl].append(obj)
            continue
        center = _row_center(obj)
        if center is None:
            continue
        best_fl = None
        best_dist = float("inf")
        for fcfg in floors_cfg:
            fl = str(fcfg.get("floor") or "").strip()
            bb = floor_bboxes.get(fl)
            if bb is None:
                continue
            dx = max(bb[0] - center[0], 0.0, center[0] - bb[2])
            dy = max(bb[1] - center[1], 0.0, center[1] - bb[3])
            dist = math.hypot(dx, dy)
            if dist <= 2500.0 and dist < best_dist:
                best_dist = dist
                best_fl = fl
        if best_fl is not None:
            floor_objects_map[best_fl].append(obj)

    if strict:
        unassigned = [str(w.get("handle") or "").upper() for w in walls if str(w.get("handle") or "").upper() not in assigned_handles]
        if unassigned:
            raise ValueError(f"存在未分配楼层的非排除墙体（前10个）：{unassigned[:10]}")

    wall_heights = {"floors": basis_floors, "excludedWalls": excluded_rows}
    return plan_walls, sorted(excluded_handles), wall_heights, floor_objects_map
