"""Source geometry profile extraction and 3-tier exterior spec derivation."""
from __future__ import annotations

import math
from typing import Any


CLUSTER_TOL_MM = 35.0
FACADE_BAND_TOL_MM = 250.0
DEFAULT_OUTER_OFFSETS_MM = (2600.0, 3400.0, 4200.0)
DEFAULT_AXIS_CIRCLE_OFFSET_MM = 5400.0
DEFAULT_AXIS_CIRCLE_DIAMETER_MM = 800.0
DEFAULT_MIN_TIER1_TO_CIRCLE_GAP_MM = 800.0
_DEFAULT_BAND_TOL_TOL_MM = 85.0
_MIN_OUTER_SPAN_RATIO = 0.45


def _wall_endpoints(row: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    if row.get("type") != "TDbWall":
        return None
    ws, we = row.get("wallStart"), row.get("wallEnd")
    if isinstance(ws, (list, tuple)) and len(ws) >= 2 and isinstance(we, (list, tuple)) and len(we) >= 2:
        return (float(ws[0]), float(ws[1])), (float(we[0]), float(we[1]))
    grips = row.get("grips") or ()
    if len(grips) >= 2 and len(grips[0]) >= 2 and len(grips[1]) >= 2:
        return (float(grips[0][0]), float(grips[0][1])), (float(grips[1][0]), float(grips[1][1]))
    return None


def _cluster_coords(values: list[float], tol: float = CLUSTER_TOL_MM) -> list[float]:
    if not values:
        return []
    ordered = sorted(values)
    groups: list[list[float]] = [[ordered[0]]]
    for v in ordered[1:]:
        if abs(v - groups[-1][-1]) <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [round(sum(g) / len(g), 2) for g in groups]


def _extract_primary_axes(floor_objects: list[dict[str, Any]], *, min_wall_len_mm: float = 1200.0) -> dict[str, Any]:
    """Extract ordered orthogonal X/Y structural axis stations and building envelope from TDbWall segments."""
    x_candidates: list[float] = []
    y_candidates: list[float] = []
    all_xs: list[float] = []
    all_ys: list[float] = []

    for row in floor_objects or ():
        ends = _wall_endpoints(row)
        if ends is None:
            continue
        (x0, y0), (x1, y1) = ends
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        length = math.hypot(dx, dy)
        if length < 10.0:
            continue
        all_xs.extend([x0, x1])
        all_ys.extend([y0, y1])
        tw = row.get("wallTotalWidth")
        if isinstance(tw, (int, float)) and tw > 0 and tw < 180.0:
            continue
        if dx <= 20.0 and dy >= min_wall_len_mm:
            x_candidates.append((x0 + x1) * 0.5)
        elif dy <= 20.0 and dx >= min_wall_len_mm:
            y_candidates.append((y0 + y1) * 0.5)

    for _, cx, cy in _structural_columns(floor_objects):
        all_xs.append(cx)
        all_ys.append(cy)
        x_candidates.append(cx)
        y_candidates.append(cy)

    if not all_xs or not all_ys:
        return {"xAxes": [], "yAxes": [], "envelope": None}

    xmin, xmax = min(all_xs), max(all_xs)
    ymin, ymax = min(all_ys), max(all_ys)
    x_axes = _cluster_coords([xmin, *x_candidates, xmax])
    y_axes = _cluster_coords([ymin, *y_candidates, ymax])
    return {
        "xAxes": x_axes,
        "yAxes": y_axes,
        "envelope": {"xmin": round(xmin, 2), "xmax": round(xmax, 2), "ymin": round(ymin, 2), "ymax": round(ymax, 2)},
    }


def _facade_opening_records_for_side(
    floor_objects: list[dict[str, Any]],
    *,
    side: str,
    env: dict[str, float],
    facade_segments: list[dict[str, float]] | None = None,
    band_tol: float = FACADE_BAND_TOL_MM,
) -> list[dict[str, Any]]:
    """Collect exterior openings and their jamb stations along a facade (including recessed exterior facade walls)."""
    is_hn = side in ("south", "north")
    edge_coord = env["ymin"] if side == "south" else (env["ymax"] if side == "north" else (env["xmin"] if side == "west" else env["xmax"]))
    records: list[dict[str, Any]] = []
    for row in floor_objects or ():
        if row.get("type") not in ("TDbOpening", "TDbCornerWin"):
            continue
        grips = row.get("grips") or ()
        if len(grips) < 3:
            continue
        p1, p2 = (float(grips[1][0]), float(grips[1][1])), (float(grips[2][0]), float(grips[2][1]))
        mid_x, mid_y = (p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5
        if is_hn:
            if abs(p1[1] - p2[1]) > 40.0:
                continue
            on_edge = abs(mid_y - edge_coord) <= band_tol
            on_facade = bool(
                facade_segments
                and any(
                    abs(mid_y - seg["coord"]) <= band_tol and (seg["lo"] - band_tol) <= mid_x <= (seg["hi"] + band_tol)
                    for seg in facade_segments
                )
            )
            if on_edge or on_facade:
                records.append({"handle": str(row.get("handle") or ""), "coords": [p1[0], p2[0]]})
        else:
            if abs(p1[0] - p2[0]) > 40.0:
                continue
            on_edge = abs(mid_x - edge_coord) <= band_tol
            on_facade = bool(
                facade_segments
                and any(
                    abs(mid_x - seg["coord"]) <= band_tol and (seg["lo"] - band_tol) <= mid_y <= (seg["hi"] + band_tol)
                    for seg in facade_segments
                )
            )
            if on_edge or on_facade:
                records.append({"handle": str(row.get("handle") or ""), "coords": [p1[1], p2[1]]})
    return records


def _facade_opening_stations(
    floor_objects: list[dict[str, Any]],
    *,
    side: str,
    env: dict[str, float],
    band_tol: float = FACADE_BAND_TOL_MM,
    facade_segments: list[dict[str, float]] | None = None,
) -> list[float]:
    """Collect exterior opening jamb stations along a facade (south/north/west/east)."""
    records = _facade_opening_records_for_side(
        floor_objects,
        side=side,
        env=env,
        facade_segments=facade_segments,
        band_tol=band_tol,
    )
    return [c for rec in records for c in rec["coords"]]


def _structural_columns(floor_objects: list[dict[str, Any]]) -> list[tuple[str, float, float]]:
    cols: list[tuple[str, float, float]] = []
    for row in floor_objects or ():
        rtype = row.get("type")
        b = row.get("bounds")
        pts = row.get("grips") or ()
        if rtype == "TDbColumn":
            if isinstance(b, list) and len(b) == 2:
                cx = (float(b[0][0]) + float(b[1][0])) * 0.5
                cy = (float(b[0][1]) + float(b[1][1])) * 0.5
                cols.append((str(row.get("handle") or ""), cx, cy))
            elif pts and len(pts[0]) >= 2:
                cols.append((str(row.get("handle") or ""), float(pts[0][0]), float(pts[0][1])))
        elif rtype == "AcDbPolyline" and isinstance(b, list) and len(b) == 2:
            # A U-shaped step return can have the same bounding box as a pier.
            geometry=row.get('geometry') or {}
            points=row.get('vertices') or geometry.get('vertices') or []
            if (row.get('closed',geometry.get('closed')) is False and row.get('layer')!='A-COLUMN' and
                    (len(points)<4 or math.dist(points[0][:2],points[-1][:2])>.05)):
                continue
            dx = abs(float(b[1][0]) - float(b[0][0]))
            dy = abs(float(b[1][1]) - float(b[0][1]))
            if 250.0 <= dx <= 1200.0 and 250.0 <= dy <= 1200.0 and abs(dx - dy) <= 150.0:
                cx = (float(b[0][0]) + float(b[1][0])) * 0.5
                cy = (float(b[0][1]) + float(b[1][1])) * 0.5
                cols.append((str(row.get("handle") or ""), cx, cy))
    from plan_physical_checks import nested_column_centres
    cols.extend(nested_column_centres(floor_objects))
    return cols


def _extract_orthogonal_walls(floor_objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    walls: list[dict[str, Any]] = []
    for row in floor_objects or ():
        ends = _wall_endpoints(row)
        if ends is None:
            continue
        (x0, y0), (x1, y1) = ends
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        length = math.hypot(dx, dy)
        if length < 10.0:
            continue
        orient = "V" if dx <= 25.0 and dy > dx else ("H" if dy <= 25.0 and dx > dy else "S")
        tw = row.get("wallTotalWidth")
        if tw is None and isinstance(row.get("wallLeft"), (int, float)) and isinstance(row.get("wallRight"), (int, float)):
            tw = float(row["wallLeft"]) + float(row["wallRight"])
        walls.append({
            "handle": str(row.get("handle") or ""),
            "x0": min(x0, x1),
            "x1": max(x0, x1),
            "y0": min(y0, y1),
            "y1": max(y0, y1),
            "cx": (x0 + x1) * 0.5,
            "cy": (y0 + y1) * 0.5,
            "length": length,
            "orient": orient,
            "parapet": row.get("wallUsage")=="矮墙",
            "leftWidth": row.get("leftWidth"),
            "rightWidth": row.get("rightWidth"),
            "totalWidth": float(tw) if isinstance(tw, (int, float)) and tw > 0 else None,
        })
    return walls


def structural_extent(walls,cols,rows,dim):
    """Only a thinner parapet continuing a flush structural face shares its axis."""
    k,t=('x','y') if dim==0 else ('y','x')
    lo,hi=k+'0',k+'1'
    start,end=t+'0',t+'1'
    low={r.get('handle') for r in rows if r.get('wallUsage')=='矮墙'}
    pts=[p[1+dim] for p in cols]
    for w in walls:
        if w['handle'] not in low:
            pts.extend((w[lo],w[hi]))
    if not pts:return min(w[lo] for w in walls),max(w[hi] for w in walls)
    limits=[min(pts),max(pts)]
    for idx,sign in enumerate((-1,1)):
        outside=max((sign*w[key] for w in walls for key in (lo,hi)),default=-math.inf)*sign
        base=limits[idx]
        if sign*(outside-base)<=.1:continue
        def parallel(a,x):return abs(a[lo]-x)<.1 and abs(a[hi]-x)<.1 and (a.get('totalWidth') or 0)>0
        tails=[a for a in walls if a['handle'] in low and parallel(a,outside)]
        def flush(a):
            return any(b['handle'] not in low and parallel(b,base)
                       and abs(2*abs(outside-base)+a['totalWidth']-b['totalWidth'])<.1
                       and min(abs(a[end]-b[start]),abs(a[start]-b[end]))<.1 for b in walls)
        if not tails or not all(map(flush,tails)):limits[idx]=outside
    return tuple(limits)


def _derive_side_profile(
    walls: list[dict[str, Any]],
    cols: list[tuple[str, float, float]],
    *,
    env: dict[str, float],
    min_wall_len_mm: float = 1200.0,
) -> dict[str, dict[str, Any]]:
    """Derive independent per-side datum, valid facade/wing spans, and required Tier-2 axis stations."""
    xmin, xmax, ymin, ymax = env["xmin"], env["xmax"], env["ymin"], env["ymax"]
    x_total = round(xmax - xmin, 2)
    y_total = round(ymax - ymin, 2)
    v_walls = [w for w in walls if w["orient"] == "V"]
    h_walls = [w for w in walls if w["orient"] == "H"]

    blockers=[w for w in walls if not w.get('parapet')]
    def _facade_segments(side: str) -> list[dict[str, Any]]:
        # A parapet sets out the terrace, but never hides the openings behind it.
        if side in ("south", "north"):
            cands = [w for w in h_walls if w["length"] >= 400.0]
            out: list[dict[str, Any]] = []
            for w in cands:
                has_outer = False
                for other in blockers:
                    if other is w:
                        continue
                    if other["x1"] < w["x0"] + 150.0 or other["x0"] > w["x1"] - 150.0:
                        continue
                    if side == "north" and other["y1"] > w["cy"] + 150.0:
                        has_outer = True
                        break
                    if side == "south" and other["y0"] < w["cy"] - 150.0:
                        has_outer = True
                        break
                if not has_outer:
                    out.append(w)
            return out
        cands = [w for w in v_walls if w["length"] >= 400.0]
        out = []
        for w in cands:
            has_outer = False
            for other in blockers:
                if other is w:
                    continue
                if other["y1"] < w["y0"] + 150.0 or other["y0"] > w["y1"] - 150.0:
                    continue
                if side == "east" and other["x1"] > w["cx"] + 150.0:
                    has_outer = True
                    break
                if side == "west" and other["x0"] < w["cx"] - 150.0:
                    has_outer = True
                    break
            if not has_outer:
                out.append(w)
        return out

    profile: dict[str, dict[str, Any]] = {}
    for side in ("south", "north", "west", "east"):
        facades = _facade_segments(side)
        is_hn = side in ("south", "north")
        full_total = x_total if is_hn else y_total
        if side == "south":
            datum_cands = [ymin] + [w["cy"] for w in facades if w["cy"] - ymin <= 1200.0]
        elif side == "north":
            datum_cands = [ymax] + [w["cy"] for w in facades if ymax - w["cy"] <= 1200.0]
        elif side == "west":
            datum_cands = [xmin] + [w["cx"] for w in facades if w["cx"] - xmin <= 1200.0]
        else:
            datum_cands = [xmax] + [w["cx"] for w in facades if xmax - w["cx"] <= 1200.0]
        for _, cx, cy in cols:
            if side == "south" and cy - ymin <= 1200.0:
                datum_cands.append(cy)
            elif side == "north" and ymax - cy <= 1200.0:
                datum_cands.append(cy)
            elif side == "west" and cx - xmin <= 1200.0:
                datum_cands.append(cx)
            elif side == "east" and xmax - cx <= 1200.0:
                datum_cands.append(cx)
        datum_cands = _cluster_coords(datum_cands, tol=CLUSTER_TOL_MM)

        valid_totals = [full_total]
        b_lo, b_hi = (xmin, xmax) if is_hn else (ymin, ymax)
        span_intervals: list[tuple[float, float]] = [(round(b_lo, 2), round(b_hi, 2))]
        edge_tol = 350.0
        if side == "east":
            ew_ys = [y for w in v_walls if xmax - w["cx"] <= edge_tol for y in (w["y0"], w["y1"])]
            if ew_ys:
                ey0, ey1 = min(ew_ys), max(ew_ys)
                valid_totals.append(round(ey1 - ey0, 2))
                span_intervals.append((round(ey0, 2), round(ey1, 2)))
                for _, cx, cy in cols:
                    if cx >= xmax - 12500.0 and cy < ey0:
                        valid_totals.append(round(ey1 - cy, 2))
                        span_intervals.append((round(cy, 2), round(ey1, 2)))
                for fw in h_walls:
                    if fw["x1"] >= xmax - 5000.0:
                        s0, s1 = min(ey0, fw["cy"]), max(ey1, fw["cy"])
                        valid_totals.append(round(s1 - s0, 2))
                        span_intervals.append((round(s0, 2), round(s1, 2)))
        elif side == "west":
            ww_ys = [y for w in v_walls if w["cx"] - xmin <= edge_tol for y in (w["y0"], w["y1"])]
            if ww_ys:
                wy0, wy1 = min(ww_ys), max(ww_ys)
                valid_totals.append(round(wy1 - wy0, 2))
                span_intervals.append((round(wy0, 2), round(wy1, 2)))
        elif side == "north":
            nw_xs = [x for w in h_walls if ymax - w["cy"] <= edge_tol for x in (w["x0"], w["x1"])]
            if nw_xs and max(nw_xs) - min(nw_xs) >= 0.45 * x_total:
                nx0, nx1 = min(nw_xs), max(nw_xs)
                valid_totals.append(round(nx1 - nx0, 2))
                span_intervals.append((round(nx0, 2), round(nx1, 2)))
        elif side == "south":
            sw_xs = [x for w in h_walls if w["cy"] - ymin <= edge_tol for x in (w["x0"], w["x1"])]
            if sw_xs and max(sw_xs) - min(sw_xs) >= 0.45 * x_total:
                sx0, sx1 = min(sw_xs), max(sw_xs)
                valid_totals.append(round(sx1 - sx0, 2))
                span_intervals.append((round(sx0, 2), round(sx1, 2)))

        station_raw: list[tuple[float, str]] = []
        perp_walls = v_walls if is_hn else h_walls
        perp_depth = (ymax - ymin) if is_hn else (xmax - xmin)
        station_raw.append((b_lo, "envelope"))
        station_raw.append((b_hi, "envelope"))

        by_axis: dict[float, list[dict[str, Any]]] = {}
        for w in perp_walls:
            if w["length"] < min_wall_len_mm:
                continue
            if w.get("totalWidth") is not None and w["totalWidth"] < 180.0:
                continue
            coord = w["cx"] if is_hn else w["cy"]
            matched_k = next((k for k in by_axis if abs(k - coord) <= CLUSTER_TOL_MM), None)
            if matched_k is None:
                by_axis[coord] = [w]
            else:
                by_axis[matched_k].append(w)

        for coord, wlist in by_axis.items():
            touches_facade = False
            for w in wlist:
                for fw in facades:
                    if is_hn:
                        if (fw["x0"] - 150.0) <= coord <= (fw["x1"] + 150.0):
                            if abs(w["y1"] - fw["cy"]) <= 200.0 or abs(w["y0"] - fw["cy"]) <= 200.0:
                                if (side == "north" and w["y1"] >= fw["cy"] - 200.0) or (side == "south" and w["y0"] <= fw["cy"] + 200.0):
                                    touches_facade = True
                                    break
                    else:
                        if (fw["y0"] - 150.0) <= coord <= (fw["y1"] + 150.0):
                            if abs(w["x1"] - fw["cx"]) <= 200.0 or abs(w["x0"] - fw["cx"]) <= 200.0:
                                if (side == "east" and w["x1"] >= fw["cx"] - 200.0) or (side == "west" and w["x0"] <= fw["cx"] + 200.0):
                                    touches_facade = True
                                    break
                if touches_facade:
                    break
            cum_len = sum(w["length"] for w in wlist)
            reaches_side = False
            if perp_depth > 1.0:
                if side == "north":
                    reaches_side = max(w["y1"] for w in wlist) >= ymax - 0.25 * perp_depth
                elif side == "south":
                    reaches_side = min(w["y0"] for w in wlist) <= ymin + 0.25 * perp_depth
                elif side == "east":
                    reaches_side = max(w["x1"] for w in wlist) >= xmax - 0.25 * perp_depth
                else:
                    reaches_side = min(w["x0"] for w in wlist) <= xmin + 0.25 * perp_depth
            if touches_facade or (cum_len >= 0.55 * perp_depth and reaches_side):
                for w in wlist:
                    station_raw.append((coord, w["handle"]))

        req_coords = _cluster_coords([c for c, _ in station_raw], tol=CLUSTER_TOL_MM)
        req_stations: list[dict[str, Any]] = []
        side_min_s = xmin if is_hn else ymin
        for rc in req_coords:
            handles = sorted({h for c, h in station_raw if h != "envelope" and abs(c - rc) <= CLUSTER_TOL_MM})
            req_stations.append({"coord": rc, "handles": handles, "relMM": round(rc - side_min_s, 2)})

        all_struct_coords = _cluster_coords(
            [c for c in by_axis] + [cx if is_hn else cy for _, cx, cy in cols],
            tol=CLUSTER_TOL_MM,
        )
        facade_segments = [
            {
                "coord": round(fw["cy"] if is_hn else fw["cx"], 2),
                "lo": round(fw["x0"] if is_hn else fw["y0"], 2),
                "hi": round(fw["x1"] if is_hn else fw["y1"], 2),
            }
            for fw in facades
        ]
        profile[side] = {
            "primaryDatum": ymax if side == "north" else (ymin if side == "south" else (xmax if side == "east" else xmin)),
            "datumCandidates": datum_cands,
            "validTotals": sorted({round(v, 2) for v in valid_totals if v > 50.0}),
            "spanIntervals": [(lo, hi) for lo, hi in dict.fromkeys(span_intervals) if (hi - lo) > 50.0],
            "facadeSegments": facade_segments,
            "fullEnvelopeTotal": full_total,
            "requiredStations": req_stations,
            "allStructuralCoords": all_struct_coords,
        }
    return profile


def _collect_side_axis_circles(
    reopened_model_rows: list[dict[str, Any]],
    *,
    env: dict[str, float],
    search_margin_mm: float = 6500.0,
    edges=None,
) -> dict[str, list[dict[str, Any]]]:
    """Extract reopened TDbAxisLabelSet circles grouped by perimeter side."""
    by_side: dict[str, list[dict[str, Any]]] = {"south": [], "north": [], "west": [], "east": []}
    xmin, xmax, ymin, ymax = env["xmin"], env["xmax"], env["ymin"], env["ymax"]
    edges = edges or {}
    from plan_placement import folded_station
    def add(side, row, circle, entry):
        fold = folded_station(row, circle, side, reopened_model_rows)
        if fold:
            entry["fold"] = fold
        by_side[side].append(entry)

    for row in reopened_model_rows or ():
        if row.get("type") != "TDbAxisLabelSet":
            continue
        parts = row.get("parts") or ()
        circles = [p for p in parts if isinstance(p, dict) and p.get("kind") == "circle" and p.get("center")]
        if not circles:
            continue
        texts = [str(p.get("value") or p.get("text") or "").strip() for p in parts
                 if isinstance(p, dict) and (p.get("value") or p.get("text"))]
        label = texts[0] if texts else ""
        handle = str(row.get("handle") or "")
        for c in circles:
            cx, cy = float(c["center"][0]), float(c["center"][1])
            rad = float(c.get("radius") or 0.0)
            entry = {"handle": handle, "label": label, "cx": cx, "cy": cy, "radius": rad, "diameter": rad * 2.0}
            if (xmin - 800.0) <= cx <= (xmax + 800.0):
                if (edges.get("south",ymin) - search_margin_mm) <= cy < (ymin - 1000.0):
                    add("south", row, c, entry)
                    continue
                if (ymax + 1000.0) < cy <= (edges.get("north",ymax) + search_margin_mm):
                    add("north", row, c, entry)
                    continue
            if (ymin - 800.0) <= cy <= (ymax + 800.0):
                if (edges.get("west",xmin) - search_margin_mm) <= cx < (xmin - 1000.0):
                    add("west", row, c, entry)
                    continue
                if (xmax + 1000.0) < cx <= (edges.get("east",xmax) + search_margin_mm):
                    add("east", row, c, entry)
                    continue
    return by_side


def derive_outer_three_tier_spec(
    floor_objects: list[dict[str, Any]],
    *,
    floor_label: str = "",
    offsets_mm: tuple[float, float, float] = DEFAULT_OUTER_OFFSETS_MM,
    plot_scale: float = 100.0,
    layer: str = "PUB_DIM",
) -> dict[str, Any]:
    """Derive writer-only SourcePlan exterior 3-tier dimension chains from raw source floor geometry.

    Returns ONLY writer specifications (never review expectation payloads).
    """
    scale_factor = float(plot_scale) / 100.0 if plot_scale else 1.0
    if tuple(offsets_mm) == DEFAULT_OUTER_OFFSETS_MM and abs(scale_factor - 1.0) > 1e-6:
        offsets_mm = tuple(round(float(v) * scale_factor, 2) for v in DEFAULT_OUTER_OFFSETS_MM)
    geom = _extract_primary_axes(floor_objects)
    env = geom["envelope"]
    if env is None or len(geom["xAxes"]) < 2 or len(geom["yAxes"]) < 2:
        return {"floor": floor_label, "dimensions": [], "skippedReason": "insufficient_orthogonal_walls"}

    x_axes = geom["xAxes"]
    y_axes = geom["yAxes"]
    d1, d2, d3 = [float(v) for v in offsets_mm]
    specs: list[dict[str, Any]] = []
    sides = _derive_side_profile(_extract_orthogonal_walls(floor_objects),
                                 _structural_columns(floor_objects), env=env)

    def scoped_stations(side, axes, openings):
        # Independent of review. A projecting column alone cannot set the opposite facade.
        k = 0 if side in ("north","south") else 1
        sign = 1 if side in ("north","east") else -1
        walls = _extract_orthogonal_walls(floor_objects)
        normal = "yx"[k]
        boundary = [w[normal+str(i)] for w in walls for i in (0,1)]
        if not boundary:
            return axes, []
        cols = [(p[k],p[1-k]) for h,*p in _structural_columns(floor_objects)]
        def retain(x):
            if x in (axes[0],axes[-1]) or any(w['orient']=="VH"[k] and
                    abs(w["c"+"xy"[k]]-x)<=1 for w in walls):
                return True
            group = [b for a,b in cols if abs(a-x)<=1]
            return not group or not all(sign*b < min(sign*v for v in boundary) for b in group)
        stations = [x for x in axes if retain(x)]
        shared = []
        for row in sides[side]['requiredStations']:
            x=row['coord']
            if (row['handles'] and any(abs(x-a)<=.05 for a in stations) and
                    any(max(r['coords'])<x-.05 for r in openings) and
                    any(min(r['coords'])>x+.05 for r in openings) and
                    not any(min(r['coords'])-.05<=x<=max(r['coords'])+.05 for r in openings)):
                shared.append(x)
        return stations,shared

    def opening_edges(side, axes):
        # Recessed exterior segments can be well inside the maximum wall envelope.
        coords = _facade_opening_stations(floor_objects, side=side, env=env,
                                          facade_segments=sides[side]["facadeSegments"])
        return [coord for coord in coords if axes[0] <= coord <= axes[-1]]

    def add_horiz(side: str, base_y: float, sign: float) -> None:
        open_xs = opening_edges(side, x_axes)
        facade = _facade_opening_records_for_side(floor_objects,side=side,env=env,
                                                  facade_segments=sides[side]["facadeSegments"])
        tier2_xs, shared = scoped_stations(side,x_axes,facade)
        tier1_xs = _cluster_coords([x_axes[0], *open_xs, *shared, x_axes[-1]], tol=.05)
        tier3_xs = [x_axes[0], x_axes[-1]]
        for tier, off, xs in ((1, d1, tier1_xs), (2, d2, tier2_xs), (3, d3, tier3_xs)):
            if len(xs) >= 2:
                specs.append({
                    "floor": floor_label,
                    "side": side,
                    "tier": tier,
                    "orientation": "horizontal",
                    "layer": layer,
                    "visibleExtensionStartMM": round(1800.0 * scale_factor, 2),
                    "points": [[x, round(base_y, 2)] for x in xs],
                    "lineAt": [round((xs[0] + xs[-1]) * 0.5, 2), round(base_y + sign * off, 2)],
                })

    def add_vert(side: str, base_x: float, sign: float) -> None:
        open_ys = opening_edges(side, y_axes)
        facade = _facade_opening_records_for_side(floor_objects,side=side,env=env,
                                                  facade_segments=sides[side]["facadeSegments"])
        tier2_ys, shared = scoped_stations(side,y_axes,facade)
        tier1_ys = _cluster_coords([y_axes[0], *open_ys, *shared, y_axes[-1]], tol=.05)
        tier3_ys = [y_axes[0], y_axes[-1]]
        for tier, off, ys in ((1, d1, tier1_ys), (2, d2, tier2_ys), (3, d3, tier3_ys)):
            if len(ys) >= 2:
                specs.append({
                    "floor": floor_label,
                    "side": side,
                    "tier": tier,
                    "orientation": "vertical",
                    "layer": layer,
                    "visibleExtensionStartMM": round(1800.0 * scale_factor, 2),
                    "points": [[round(base_x, 2), y] for y in ys],
                    "lineAt": [round(base_x + sign * off, 2), round((ys[0] + ys[-1]) * 0.5, 2)],
                })

    add_horiz("south", env["ymin"], -1.0)
    add_horiz("north", env["ymax"], +1.0)
    add_vert("west", env["xmin"], -1.0)
    add_vert("east", env["xmax"], +1.0)
    return {
        "floor": floor_label,
        "offsetsMM": {"opening": d1, "axes": d2, "total": d3},
        "axisCircleCenterOffsetMM": round(DEFAULT_AXIS_CIRCLE_OFFSET_MM * scale_factor, 2),
        "axisCircleDiameterMM": round(DEFAULT_AXIS_CIRCLE_DIAMETER_MM * scale_factor, 2),
        "dimensions": specs,
    }
