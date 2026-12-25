"""Single-point general geometry derivation: exterior 3-tier dimension chains with strictly independent verification (P2-3).

Design invariant:
  - `derive_outer_three_tier_spec(...)` produces writer-side `SourcePlan` dimension specs only.
  - `verify_outer_dims_independently(...)` re-derives expected spans directly from source walls/axes
    and compares against reopened `TDbDimension2` chains — NEVER consuming compiler-emitted expected values.
"""
from __future__ import annotations

import math
from plan_outer_dims_controls import (
    _local_opening_chain,
    _verify_wall_axis_circle,
    _control_span,
)
from typing import Any


from plan_outer_dims_profile import (  # noqa: E402
    CLUSTER_TOL_MM,
    FACADE_BAND_TOL_MM,
    DEFAULT_OUTER_OFFSETS_MM,
    DEFAULT_AXIS_CIRCLE_OFFSET_MM,
    DEFAULT_AXIS_CIRCLE_DIAMETER_MM,
    DEFAULT_MIN_TIER1_TO_CIRCLE_GAP_MM,
    _DEFAULT_BAND_TOL_TOL_MM,
    _MIN_OUTER_SPAN_RATIO,
    _wall_endpoints,
    _cluster_coords,
    _extract_primary_axes,
    _facade_opening_records_for_side,
    _facade_opening_stations,
    _structural_columns, structural_extent,
    _extract_orthogonal_walls,
    _derive_side_profile,
    _collect_side_axis_circles,
    derive_outer_three_tier_spec,
)


from plan_placement import terrace_edges
from plan_project_objects import support_edges, support_groups


from plan_local_stations import _local_component, _local_dimension, _measured_steps, _sections

def verify_outer_dims_independently(
    source_floor_objects: list[dict[str, Any]],
    reopened_model_rows: list[dict[str, Any]],
    *,
    tol_mm: float = 10.0,
    search_margin_mm: float = 6500.0,
    plot_scale: float = 100.0,
    axis_role_overrides: dict[str, Any] | list[dict[str, Any]] | None = None,
    strict_a14: bool = True,
    projections=(),
    support_profiles=(),
    declared_dimensions=None,
    outdoor_steps=(),
) -> dict[str, Any]:
    """Independently re-derive exterior envelope, wing datums, A14 offsets, circles & Tier-2 stations.

    Never reads writer-side derived specs — computes expected truth purely from source DWG objects.
    """
    issues: list[dict[str, Any]] = []
    scale_factor = float(plot_scale) / 100.0 if plot_scale else 1.0
    walls = _extract_orthogonal_walls(source_floor_objects)
    cols = _structural_columns(source_floor_objects)

    src_xs = [x for w in walls for x in (w["x0"], w["x1"])] + [cx for _, cx, _ in cols]
    src_ys = [y for w in walls for y in (w["y0"], w["y1"])] + [cy for _, _, cy in cols]
    if not src_xs or not src_ys:
        return {"verified": False, "issues": [{"check": "outer-dim-source-empty", "object": "walls", "detail": "原图缺少墙体无法独立推导外包络"}], "sides": {}}

    xmin, xmax = structural_extent(walls,cols,source_floor_objects,0)
    ymin, ymax = structural_extent(walls,cols,source_floor_objects,1)
    if isinstance(axis_role_overrides, dict):
        ov_env = axis_role_overrides.get("envelope")
        if isinstance(ov_env, (list, tuple)) and len(ov_env) == 4 and all(isinstance(v, (int, float)) for v in ov_env):
            xmin = min(xmin, float(ov_env[0]))
            ymin = min(ymin, float(ov_env[1]))
            xmax = max(xmax, float(ov_env[2]))
            ymax = max(ymax, float(ov_env[3]))
    env = {"xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax}
    expected_x_total = round(xmax - xmin, 2)
    expected_y_total = round(ymax - ymin, 2)
    side_profiles = _derive_side_profile(walls, cols, env=env)
    # Reconstruct placement from the independently reopened original, keeping all structural spans.
    edge_proof = {}
    if isinstance(axis_role_overrides,dict) and axis_role_overrides.get("sourceTerracePlacement") is True:
        edge_proof = terrace_edges(source_floor_objects,[xmin,ymin,xmax,ymax])
        source_edges = {r['handle']:r for r in source_floor_objects if r.get('type')=='AcDbLine'}
        final_edges = {r['handle']:r for r in reopened_model_rows
                       if r.get('type')=='AcDbLine' and r.get('visibleForPlot') is True}
        for h in sorted({h for e in edge_proof.values() for h in (e['outer'],e['inner'],*e['returns'])}):
            before = source_edges[h].get('vertices') or []
            after = final_edges.get(h,{}).get('vertices') or []
            if (len(before)!=2 or len(after)!=2 or not any(
                    all(math.dist(p[:2],q[:2])<.1 for p,q in zip(before, candidate))
                    for candidate in (after,after[::-1]))):
                issues.append(dict(check="terrace-edge-changed", object=h, detail="露台排布依据的原生边线发生变化 "+h))
    edges = {side:item["coord"] for side,item in edge_proof.items()}
    source = {r['handle']:r for r in source_floor_objects if r.get('handle')}
    final = {r['handle']:r for r in reopened_model_rows if r.get('handle')}
    groups = [g for g in support_profiles if all(h in source for h in g['handles'])]
    supports = support_edges(groups,edge_proof,[xmin,ymin,xmax,ymax])
    for side,group in supports.items():
        edges[side] = group['coord']
        for h in group['handles']+group['links']+group['returns']:
            old,new = source.get(h,{}),final.get(h,{})
            a,b = old.get('vertices') or [],new.get('vertices') or []
            if (not a or new.get('visibleForPlot') is not True or new.get('type')!=old.get('type')
                    or new.get('closed')!=old.get('closed') or new.get('bulges')!=old.get('bulges')
                    or len(a)!=len(b) or any(math.dist(p[:2],q[:2])>.1 for p,q in zip(a,b))):
                issues.append(dict(check="support-profile-changed",object=h,detail="外挑柱轮廓或连接边改变 "+h))
    circles_by_side = _collect_side_axis_circles(reopened_model_rows, env=env, search_margin_mm=search_margin_mm, edges=edges)

    role_entries: list[dict[str, Any]] = []
    side_overrides: dict[str, dict[str, Any]] = {}
    if isinstance(axis_role_overrides, list):
        for r in axis_role_overrides:
            if not isinstance(r, dict):
                continue
            if r.get("coord") is None and r.get("side") in ("south", "north", "west", "east"):
                side_overrides[r["side"]] = r
            else:
                role_entries.append(r)
    elif isinstance(axis_role_overrides, dict):
        for r in (axis_role_overrides.get("axes") or []):
            if not isinstance(r, dict):
                continue
            if r.get("coord") is None and r.get("side") in ("south", "north", "west", "east"):
                side_overrides[r["side"]] = r
            else:
                role_entries.append(r)
        raw_sides = axis_role_overrides.get("sides")
        if isinstance(raw_sides, dict):
            for sname, cfg in raw_sides.items():
                if sname in ("south", "north", "west", "east") and isinstance(cfg, dict):
                    side_overrides[sname] = cfg

    columns = list(_sections(source_floor_objects))
    # Count converted column faces only if a unique, closed section in the original
    # matches the new native section in WCS. The original outline must have retired.
    from shapely.geometry import Polygon
    for column in final.values():
        if column.get("type")!="TDbColumn" or column.get("visibleForPlot") is False:
            continue
        for face in _sections([column]):
            originals=[]
            for handle,candidate in source.items():
                pts=candidate.get("vertices") or []
                if (handle in final or candidate.get("type")!="AcDbPolyline" or not candidate.get("closed")
                    or len(pts)!=4 or any(candidate.get("bulges") or []) or candidate.get("visibleForPlot") is False):
                    continue
                section=Polygon([p[:2] for p in pts])
                if section.is_valid and section.boundary.hausdorff_distance(face.boundary)<.05:
                    originals.append(section)
            if len(originals)==1:
                columns.extend(originals)
    measured = list(_measured_steps(reopened_model_rows))
    steps = measured if declared_dimensions is None else [
        s for s in outdoor_steps if s.get("point") and s.get("endPoint") and any(
            math.dist(s["point"][:2],m["point"][:2]) <= .05 and
            math.dist(s["endPoint"][:2],m["endPoint"][:2]) <= .05 and
            abs((s.get("widthMM") or 0)-m["widthMM"]) <= .05 for m in measured)]
    by_side: dict[str, list[dict[str, Any]]] = {"south": [], "north": [], "west": [], "east": []}
    for row in reopened_model_rows or ():
        if row.get("type") != "TDbDimension2":
            continue
        if _local_dimension(row, columns, steps, declared_dimensions, final):
            continue
        b = row.get("bounds")
        vals = [float(v) for v in (row.get("dimensionValues") or ()) if isinstance(v, (int, float))]
        if not vals:
            continue
        grips = row.get("grips") or []
        has_grips = isinstance(grips, list) and len(grips) >= 2 and len(grips[0]) >= 2 and len(grips[1]) >= 2
        if has_grips:
            gx0, gy0 = float(grips[0][0]), float(grips[0][1])
            gx1, gy1 = float(grips[1][0]), float(grips[1][1])
            is_horiz = abs(gy1 - gy0) <= 25.0 and abs(gx1 - gx0) >= abs(gy1 - gy0)
            cx = (gx0 + gx1) * 0.5
            cy = (gy0 + gy1) * 0.5
            line_coord = (gy0 + gy1) * 0.5 if is_horiz else (gx0 + gx1) * 0.5
            stations = [
                float(pt[0] if is_horiz else pt[1])
                for pt in grips[2 : 2 + len(vals) + 1]
                if isinstance(pt, (list, tuple)) and len(pt) >= 2
            ]
        elif isinstance(b, list) and len(b) == 2:
            bx0, by0 = min(b[0][0], b[1][0]), min(b[0][1], b[1][1])
            bx1, by1 = max(b[0][0], b[1][0]), max(b[0][1], b[1][1])
            cx, cy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
            is_horiz = (bx1 - bx0) >= (by1 - by0)
            line_coord = cy if is_horiz else cx
            stations = []
        else:
            continue

        sum_mm = round(sum(vals), 2)
        entry = {
            "handle": row.get("handle", ""),
            "layer": row.get("layer", ""),
            "values": vals,
            "sumMM": sum_mm,
            "segments": len(vals),
            "hasGrips": has_grips,
            "lineCoord": line_coord,
            "stations": stations,
        }
        if is_horiz and (xmin - search_margin_mm) <= cx <= (xmax + search_margin_mm):
            if (edges.get("south",ymin) - search_margin_mm) <= cy <= (ymin + 500.0):
                if (not has_grips) or (ymin - cy) >= 1200.0 * scale_factor or sum_mm >= _MIN_OUTER_SPAN_RATIO * expected_x_total:
                    by_side["south"].append(entry)
            elif (ymax - 500.0) <= cy <= (edges.get("north",ymax) + search_margin_mm):
                if (not has_grips) or (cy - ymax) >= 1200.0 * scale_factor or sum_mm >= _MIN_OUTER_SPAN_RATIO * expected_x_total:
                    by_side["north"].append(entry)
        elif (not is_horiz) and (ymin - search_margin_mm) <= cy <= (ymax + search_margin_mm):
            if (edges.get("west",xmin) - search_margin_mm) <= cx <= (xmin + 500.0):
                if (not has_grips) or (xmin - cx) >= 1200.0 * scale_factor or sum_mm >= _MIN_OUTER_SPAN_RATIO * expected_y_total:
                    by_side["west"].append(entry)
            elif (xmax - 500.0) <= cx <= (edges.get("east",xmax) + search_margin_mm):
                if (not has_grips) or (cx - xmax) >= 1200.0 * scale_factor or sum_mm >= _MIN_OUTER_SPAN_RATIO * expected_y_total:
                    by_side["east"].append(entry)

    exp_tier3 = DEFAULT_OUTER_OFFSETS_MM[0] * scale_factor
    exp_tier2 = DEFAULT_OUTER_OFFSETS_MM[1] * scale_factor
    exp_tier1 = DEFAULT_OUTER_OFFSETS_MM[2] * scale_factor
    exp_circle = DEFAULT_AXIS_CIRCLE_OFFSET_MM * scale_factor
    exp_diam = DEFAULT_AXIS_CIRCLE_DIAMETER_MM * scale_factor
    exp_gap = DEFAULT_MIN_TIER1_TO_CIRCLE_GAP_MM * scale_factor

    source_index = {r["handle"]: r for r in source_floor_objects or [] if r.get("handle")}
    model_index = {r["handle"]: r for r in reopened_model_rows or [] if r.get("handle")}
    side_summary: dict[str, Any] = {}
    for side in ("south", "north", "west", "east"):
        prof = side_profiles[side]
        proven_circles = []
        side_ov = side_overrides.get(side) or {}
        valid_totals = prof["validTotals"]
        measured_control = None
        controls = (axis_role_overrides.get("sourceControlSpans") or []) if isinstance(axis_role_overrides, dict) else []
        for reg in controls:
            if side not in reg.get("sides", []) or reg.get("axes", [None])[0] not in source_index:
                continue
            try:
                measured_control = _control_span(reg, source_index, model_index, env, by_side[side], side)
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                issues.append(dict(check="outer-control-span", object=side, detail=f"原轴偏距核验失败 {exc}"))
                continue
            valid_totals = [*valid_totals, measured_control["totalMM"]]
            prof = dict(prof, spanIntervals=[measured_control["ends"], *prof["spanIntervals"]])
        expected_total = prof["fullEnvelopeTotal"]
        allowed_split = bool(
            side_ov.get("justifiedSplit")
            or side_ov.get("role") in ("justified-split", "split")
            or side_ov.get("allowedSpans")
        )
        split_spans = [float(v) for v in (side_ov.get("allowedSpans") or ()) if isinstance(v, (int, float))]
        op_span_ov = side_ov.get("openingSpan")
        if isinstance(op_span_ov, (list, tuple)) and len(op_span_ov) == 2 and all(isinstance(v, (int, float)) for v in op_span_ov):
            split_spans.append(round(abs(float(op_span_ov[1]) - float(op_span_ov[0])), 2))
        effective_totals = sorted({*valid_totals, *split_spans})
        chains = by_side[side]
        matching_total = [c for c in chains if any(abs(c["sumMM"] - vt) <= tol_mm for vt in effective_totals)]
        unmatched_chains = [c for c in chains if c not in matching_total]

        sign = 1.0 if side in ("north", "east") else -1.0
        datums = prof["datumCandidates"] or [prof["primaryDatum"]]
        grip_chains = [c for c in matching_total if c["hasGrips"]]
        best_datum = prof["primaryDatum"]
        if len(datums) > 1 and grip_chains:
            def _datum_score(d: float) -> float:
                offs = sorted(sign * (c["lineCoord"] - d) for c in grip_chains)
                targets = (exp_tier3, exp_tier2, exp_tier1)[: len(offs)]
                return sum(abs(o - t) for o, t in zip(offs, targets))
            best_datum = min(datums, key=_datum_score)
        if side in edges:
            best_datum = edges[side]

        side_circles = circles_by_side[side]
        tier1_chains = sorted(
            [c for c in matching_total if c["segments"] == 1],
            key=lambda c: sign * (c["lineCoord"] - best_datum) if c["hasGrips"] else 0.0,
        )
        sub_chains = sorted(
            [c for c in matching_total if c["segments"] >= 2],
            key=lambda c: sign * (c["lineCoord"] - best_datum) if c["hasGrips"] else 0.0,
        )

        # Compute independent required roles from source geometry + explicit side/axis overrides
        active_required_stations: list[dict[str, Any]] = []
        for req in prof["requiredStations"]:
            rc = req["coord"]
            ov = next(
                (
                    r for r in role_entries
                    if r.get("side") in (None, side)
                    and isinstance(r.get("coord"), (int, float))
                    and abs(float(r["coord"]) - rc) <= CLUSTER_TOL_MM
                ),
                None,
            )
            if ov and ov.get("role") in ("exited", "A21-reference", "minor-partition-no-circle"):
                continue
            active_required_stations.append(req)

        excl_op_handles = {str(h).strip().upper() for h in (side_ov.get("excludeOpeningHandles") or ()) if h}
        side_openings = [
            rec for rec in _facade_opening_records_for_side(
                source_floor_objects,
                side=side,
                env=env,
                facade_segments=prof["facadeSegments"],
            )
            if str(rec.get("handle") or "").strip().upper() not in excl_op_handles
        ]
        opening_station_coords = _cluster_coords(
            [c for rec in side_openings for c in rec["coords"]],
            tol=10.0,
        )
        opening_exempt = bool(
            side_ov.get("omitOpenings")
            or side_ov.get("noOpeningChain")
            or side_ov.get("windowless")
            or side_ov.get("role") in ("no-opening-chain", "windowless")
        )
        require_overall = True
        require_axes = len(active_required_stations) >= 3
        require_openings = bool(side_openings) and not opening_exempt
        # A third tier can stop at the structural stations enclosing the last opening.
        # Do not extend the set of valid totals, nor alter how the first two tiers are selected.
        if require_openings and not allowed_split and tier1_chains and unmatched_chains:
            principal = [c for c in sub_chains if c['hasGrips'] and c['stations']
                         and abs(sign*(c['lineCoord']-best_datum)-exp_tier2) <= tol_mm
                         and any(t['hasGrips'] and t['stations'] and
                                 abs(sign*(t['lineCoord']-best_datum)-exp_tier1) <= tol_mm and
                                 abs(t['sumMM']-c['sumMM']) <= tol_mm and
                                 abs(min(t['stations'])-min(c['stations'])) <= tol_mm and
                                 abs(max(t['stations'])-max(c['stations'])) <= tol_mm
                                 for t in tier1_chains)]
            candidates = [c for c in unmatched_chains if _local_opening_chain(
                c,side_openings,principal,sign,best_datum,exp_tier3,tol_mm)]
            if (len(candidates)==1 and len(principal)==1 and len(sub_chains)==1):
                partial=candidates[0]
                sub_chains=[partial,*sub_chains]
                grip_chains=[partial,*grip_chains]
                unmatched_chains=[c for c in unmatched_chains if c is not partial]
        required_roles = ["overall"]
        if require_axes:
            required_roles.append("axes")
        if require_openings:
            required_roles.append("openings")

        # Match observed chains cleanly to roles
        overall_chain = tier1_chains[-1] if tier1_chains else None
        axes_chain: dict[str, Any] | None = None
        opening_chain: dict[str, Any] | None = None

        def _station_cov(chain: dict[str, Any], targets: list[float]) -> int:
            sts = chain.get("stations") or []
            return sum(1 for t in targets if any(abs(s - t) <= CLUSTER_TOL_MM for s in sts))

        req_coords_list = [r["coord"] for r in active_required_stations]
        if sub_chains:
            all_have_grips = all(c["hasGrips"] for c in sub_chains)
            if not all_have_grips:
                # Bounds-only mock readbacks: assign by required role count and offset ordering
                if require_openings and require_axes:
                    if len(sub_chains) >= 2:
                        opening_chain = sub_chains[0]
                        axes_chain = sub_chains[-1]
                    elif len(sub_chains) == 1:
                        only = sub_chains[0]
                        # Heuristic on segment count when no grips exist
                        if len(opening_station_coords) > 0 and only["segments"] >= len(req_coords_list):
                            opening_chain = only
                        else:
                            axes_chain = only
                elif require_axes:
                    axes_chain = sub_chains[-1]
                elif require_openings:
                    opening_chain = sub_chains[0]
            else:
                if require_openings and require_axes:
                    if len(sub_chains) >= 2:
                        opening_chain = max(
                            sub_chains,
                            key=lambda c: (
                                _station_cov(c, opening_station_coords),
                                -abs(sign * (c["lineCoord"] - best_datum) - exp_tier3),
                            ),
                        )
                        remaining_sub = [c for c in sub_chains if c is not opening_chain]
                        axes_chain = max(
                            remaining_sub,
                            key=lambda c: (
                                _station_cov(c, req_coords_list),
                                -abs(sign * (c["lineCoord"] - best_datum) - exp_tier2),
                            ),
                        )
                    else:
                        only = sub_chains[0]
                        off_only = sign * (only["lineCoord"] - best_datum)
                        o_cov = _station_cov(only, opening_station_coords)
                        a_cov = _station_cov(only, req_coords_list)
                        o_full = bool(opening_station_coords) and o_cov == len(opening_station_coords)
                        a_full = bool(req_coords_list) and a_cov == len(req_coords_list)
                        if o_full and not a_full:
                            opening_chain = only
                        elif a_full and not o_full:
                            axes_chain = only
                        elif abs(off_only - exp_tier3) < abs(off_only - exp_tier2):
                            opening_chain = only
                        else:
                            axes_chain = only
                elif require_axes:
                    axes_chain = max(
                        sub_chains,
                        key=lambda c: (
                            _station_cov(c, req_coords_list),
                            -abs(sign * (c["lineCoord"] - best_datum) - exp_tier2),
                        ),
                    )
                elif require_openings:
                    opening_chain = max(
                        sub_chains,
                        key=lambda c: (
                            _station_cov(c, opening_station_coords),
                            -abs(sign * (c["lineCoord"] - best_datum) - exp_tier3),
                        ),
                    )

        has_overall = overall_chain is not None
        has_axes = (axes_chain is not None) if require_axes else has_overall
        has_openings = (opening_chain is not None) if require_openings else False
        has_multi_tier = bool(sub_chains)

        observed_roles = []
        if has_overall:
            observed_roles.append("overall")
        if require_axes and axes_chain is not None:
            observed_roles.append("axes")
        if require_openings and opening_chain is not None:
            observed_roles.append("openings")
        missing_roles = [r for r in required_roles if r not in observed_roles]

        observed_offsets = [round(sign * (c["lineCoord"] - best_datum), 1) for c in grip_chains]
        if strict_a14 and grip_chains:
            role_checks: list[tuple[str, float, float]] = []
            if opening_chain is not None and opening_chain["hasGrips"]:
                role_checks.append(("第三道(洞口)", round(sign * (opening_chain["lineCoord"] - best_datum), 1), exp_tier3))
            if axes_chain is not None and axes_chain["hasGrips"]:
                role_checks.append(("第二道(轴间)", round(sign * (axes_chain["lineCoord"] - best_datum), 1), exp_tier2))
            if overall_chain is not None and overall_chain["hasGrips"]:
                role_checks.append(("第一道(总尺寸)", round(sign * (overall_chain["lineCoord"] - best_datum), 1), exp_tier1))
            if not role_checks and len(grip_chains) >= 3:
                obs3 = sorted(observed_offsets)[-3:]
                role_checks = [
                    ("第三道(洞口)", obs3[0], exp_tier3),
                    ("第二道(轴间)", obs3[1], exp_tier2),
                    ("第一道(总尺寸)", obs3[2], exp_tier1),
                ]
            for tier_name, obs_val, exp_val in role_checks:
                if abs(obs_val - exp_val) > _DEFAULT_BAND_TOL_TOL_MM * scale_factor:
                    issues.append({
                        "check": "outer-dim-offset-mismatch",
                        "object": side,
                        "detail": f"{side} 侧 {tier_name} 基线距基准轴 {obs_val:g} mm，不符合 A14 规则 {exp_val:g} mm",
                    })

        if side_circles:
            outermost_tier1_off = max((sign * (c["lineCoord"] - best_datum) for c in tier1_chains if c["hasGrips"]), default=None)
            if strict_a14:
                coord='cx' if side in ('south','north') else 'cy'
                def true_station(c):
                    return (c.get('fold') or {}).get('station',c[coord])
                previous=None
                for ac in sorted(side_circles,key=true_station):
                    shift=abs(ac[coord]-true_station(ac))
                    if shift>800*scale_factor+.01:
                        issues.append(dict(check='A14-shift',object=ac['handle'],
                            detail=f"{side} 轴号 {ac['label']} 侧移 {shift:g} 超过纸面 8 mm"))
                    if previous is not None and ac[coord]-previous<900*scale_factor-.01:
                        issues.append(dict(check='A14-spacing',object=ac['handle'],
                            detail=f"{side} 轴号 {ac['label']} 圈心距不足纸面 9 mm 或错序"))
                    previous=ac[coord]
            bad_off_circles = []
            bad_gap_circles = []
            bad_diam_circles = []
            for ac in side_circles:
                c_coord = ac["cy"] if side in ("south", "north") else ac["cx"]
                c_off = round(sign * (c_coord - best_datum), 1)
                if strict_a14 and abs(c_off - exp_circle) > _DEFAULT_BAND_TOL_TOL_MM * scale_factor:
                    bad_off_circles.append(f"{ac['handle']}({c_off:g}mm)")
                if abs(ac["diameter"] - exp_diam) > 25.0 * scale_factor:
                    bad_diam_circles.append(f"{ac['handle']}({ac['diameter']:g}mm)")
                if outermost_tier1_off is not None:
                    gap = (c_off - ac["radius"]) - outermost_tier1_off
                    if gap < (exp_gap - 25.0 * scale_factor):
                        bad_gap_circles.append(f"{ac['handle']}(净距{gap:g}mm)")
            if bad_off_circles or bad_gap_circles or bad_diam_circles:
                parts_msg = []
                if bad_off_circles:
                    parts_msg.append(f"圆心距基准 {','.join(bad_off_circles)}≠{exp_circle:g}mm")
                if bad_gap_circles:
                    parts_msg.append(f"总尺寸线至圈近边净距不足 {','.join(bad_gap_circles)}<{exp_gap:g}mm")
                if bad_diam_circles:
                    parts_msg.append(f"圈径异常 {','.join(bad_diam_circles)}≠{exp_diam:g}mm")
                issues.append({
                    "check": "outer-axis-circle-offset",
                    "object": side,
                    "detail": f"{side} 侧轴圈不符合 A14 排布规范：{'；'.join(parts_msg)}",
                })

            is_hn = side in ("south", "north")
            for ac in side_circles:
                pos = (ac.get("fold") or {}).get("station", ac["cx"] if is_hn else ac["cy"])
                override = next(
                    (
                        r for r in role_entries
                        if r.get("side") in (None, side)
                        and isinstance(r.get("coord"), (int, float))
                        and abs(float(r["coord"]) - pos) <= CLUSTER_TOL_MM
                    ),
                    None,
                )
                if override and override.get("role") in ("minor-partition-no-circle", "spurious", "no-circle"):
                    issues.append({
                        "check": "outer-axis-circle-spurious",
                        "object": ac["handle"] or side,
                        "detail": f"{side} 侧轴圈 {ac['handle']}(坐标 {pos:g}) 属不应出圈的次要隔墙，不得绘制多余轴圈",
                    })
                elif override and override.get("role") in ("A21-reference", "reference", "structural"):
                    continue
                elif not any(abs(sc - pos) <= CLUSTER_TOL_MM for sc in prof["allStructuralCoords"]):
                    # An optional tier 2 still counts as evidence if its physical offset,
                    # overall span and all measured grips are independently verified.
                    second = [c for c in sub_chains if c.get("hasGrips") and
                              abs(sign*(c["lineCoord"]-best_datum)-exp_tier2) <= .1 and
                              any(abs(c["sumMM"]-t) <= .1 for t in valid_totals) and
                              c is not opening_chain]
                    proof = (_verify_wall_axis_circle(source_index, model_index, ac, side, second[0])
                             if len(second) == 1 else None)
                    if not proof and len(second)==1:
                        for entry in projections:
                            proof = _verify_wall_axis_circle(source_index,model_index,ac,side,second[0],entry)
                            if proof:
                                break
                    if not proof and len(second)==1:
                        from plan_source_graphics import rail_circle_proof
                        proof=rail_circle_proof(source_index,model_index,side,pos,second[0]['stations'])
                    if proof:
                        proven_circles.append(proof)
                        continue
                    issues.append({
                        "check": "outer-axis-circle-spurious",
                        "object": ac["handle"] or side,
                        "detail": f"{side} 侧轴圈 {ac['handle']}(坐标 {pos:g}) 未对应结构墙/柱定位轴，属多余轴圈",
                    })

        # Verify required stations on axes_chain WITHOUT truncating to observed s_min..s_max!
        missing_stations: list[dict[str, Any]] = []
        if axes_chain and axes_chain.get("stations"):
            if allowed_split:
                obs_stations = [
                    pt for c in sub_chains for pt in (c.get("stations") or ())
                ]
            else:
                obs_stations = list(axes_chain["stations"])
            # Select source anchor interval matching the chain's validated span (preferring full envelope)
            span_lo, span_hi = prof["spanIntervals"][0]
            if not allowed_split:
                for cand_lo, cand_hi in prof["spanIntervals"]:
                    if abs((cand_hi - cand_lo) - axes_chain["sumMM"]) <= tol_mm:
                        span_lo, span_hi = cand_lo, cand_hi
                        break
            expected_axis_targets = list(active_required_stations)
            # Ensure span_lo and span_hi anchors are always included in required targets
            for anchor_val in (span_lo, span_hi):
                if not any(abs(r["coord"] - anchor_val) <= CLUSTER_TOL_MM for r in expected_axis_targets):
                    side_min_coord = env["xmin"] if side in ("south", "north") else env["ymin"]
                    expected_axis_targets.append({"coord": anchor_val, "handles": [], "relMM": round(anchor_val - side_min_coord, 2)})
            for req in expected_axis_targets:
                rc = req["coord"]
                if not allowed_split and (rc < span_lo - CLUSTER_TOL_MM or rc > span_hi + CLUSTER_TOL_MM):
                    continue
                if not any(abs(os_pt - rc) <= CLUSTER_TOL_MM for os_pt in obs_stations):
                    missing_stations.append(req)
            if missing_stations:
                desc = ", ".join(
                    f"相对 {m['relMM']:g}mm(墙 {'/'.join(m['handles']) or 'envelope'})"
                    for m in missing_stations
                )
                issues.append({
                    "check": "outer-dim-station-missing",
                    "object": side,
                    "detail": f"{side} 侧第二道轴间尺寸({axes_chain['handle']})缺少有效定位墙/柱测站：{desc}",
                })

        # Verify opening stations on opening_chain when grips are present
        missing_opening_stations: list[str] = []
        if require_openings and opening_chain is not None and opening_chain.get("stations"):
            if allowed_split:
                obs_op_stations = [pt for c in sub_chains for pt in (c.get("stations") or ())]
            else:
                obs_op_stations = list(opening_chain["stations"])
            op_span_lo, op_span_hi = prof["spanIntervals"][0]
            if isinstance(op_span_ov, (list, tuple)) and len(op_span_ov) == 2 and all(isinstance(v, (int, float)) for v in op_span_ov):
                op_span_lo, op_span_hi = min(float(op_span_ov[0]), float(op_span_ov[1])), max(float(op_span_ov[0]), float(op_span_ov[1]))
            for cand_lo, cand_hi in prof["spanIntervals"]:
                if abs((cand_hi - cand_lo) - opening_chain["sumMM"]) <= tol_mm:
                    op_span_lo, op_span_hi = cand_lo, cand_hi
                    break
            for rec in side_openings:
                for coord in rec["coords"]:
                    if not allowed_split and (coord < op_span_lo - CLUSTER_TOL_MM or coord > op_span_hi + CLUSTER_TOL_MM):
                        continue
                    if not any(abs(os_pt - coord) <= CLUSTER_TOL_MM for os_pt in obs_op_stations):
                        missing_opening_stations.append(rec["handle"] or f"{coord:g}")
                        break
            if missing_opening_stations:
                issues.append({
                    "check": "outer-dim-station-missing",
                    "object": side,
                    "detail": f"{side} 侧第三道洞口尺寸({opening_chain['handle']})遗漏外立面洞口测站：{', '.join(missing_opening_stations)}",
                })

        from source_requirements import side_inventory, compare_side
        facts = side_inventory(source_floor_objects, side)
        projected = [r['coord'] for r in role_entries if r.get("side") == side and
                     r.get("role") == "projected" and r.get("evidenceRef") and isinstance(r.get("coord"),(float,int))]
        findings = compare_side(facts, side, axes_chain, opening_chain, projected)
        issues.extend(findings)
        side_summary[side] = {
            "independentSource": facts, "stationConflicts": findings,
            "terraceEdge": edge_proof.get(side),
            "projectedSupport": supports.get(side),
            "foldedAxes": [dict(handle=c["handle"], **c["fold"]) for c in side_circles if c.get("fold")],
            "expectedTotalMM": expected_total,
            "validTotalsMM": valid_totals,
            "observedChainCount": len(chains),
            # Keep all perimeter chains, including optional and justified split chains.
            "paperChains": [
                {"handle": c["handle"], "stations": c["segments"] + 1,
                 "role": ("total" if c is overall_chain else "axes" if c is axes_chain
                          else "opening" if c is opening_chain else
                          min(("opening", "axes", "total"), key=lambda role: abs(
                              sign * (c["lineCoord"] - best_datum)
                              - {"opening": exp_tier3, "axes": exp_tier2, "total": exp_tier1}[role])))}
                for c in chains
            ],
            "matchingTotalChains": len(matching_total),
            "requiredRoles": required_roles,
            "observedRoles": observed_roles,
            "missingRoles": missing_roles,
            "hasOverallChain": has_overall,
            "hasAxesChain": require_axes and axes_chain is not None,
            "hasOpeningChain": require_openings and opening_chain is not None,
            "hasSubdividedChain": has_multi_tier,
            "observedOffsetsMM": observed_offsets,
            "axisCircleCount": len(side_circles),
            "verifiedSourceWallAxes": proven_circles,
            "measuredControlSpan": measured_control,
            "exteriorOpeningCount": len(side_openings),
            "missingTier2Stations": missing_stations,
            "missingOpeningStations": missing_opening_stations,
        }
        if not chains:
            issues.append({
                "check": "outer-dim-side-missing",
                "object": side,
                "detail": f"{side} 侧未读到任何外围 TDbDimension2 尺寸链（独立源图总长期望 {expected_total:g} mm）",
            })
        elif not matching_total:
            obs_sums = [c["sumMM"] for c in chains]
            issues.append({
                "check": "outer-dim-total-mismatch",
                "object": side,
                "detail": f"{side} 侧实测尺寸链总和 {obs_sums} 与独立源图外包络总长 {effective_totals} mm 偏差超过 ±{tol_mm:g} mm",
            })
        else:
            if unmatched_chains and not allowed_split:
                bad_sums = [c["sumMM"] for c in unmatched_chains]
                issues.append({
                    "check": "outer-dim-total-mismatch",
                    "object": side,
                    "detail": f"{side} 侧存在首末截断或总长不闭合尺寸链 {bad_sums}（期望有效总长 {effective_totals} mm）",
                })
            if not has_overall:
                issues.append({
                    "check": "outer-dim-overall-missing",
                    "object": side,
                    "detail": f"{side} 侧缺少外围总尺寸单段链（期望 {expected_total:g} mm）",
                })
            if require_axes and axes_chain is None:
                req_rels = [f"{r['relMM']:g}mm" for r in active_required_stations]
                issues.append({
                    "check": "outer-dim-axes-missing",
                    "object": side,
                    "detail": f"{side} 侧缺少第二道轴间连续尺寸链（期望测站：{', '.join(req_rels)}）",
                })
            if require_openings and opening_chain is None:
                op_handles = [r["handle"] for r in side_openings if r.get("handle")]
                issues.append({
                    "check": "outer-dim-opening-chain-missing",
                    "object": side,
                    "detail": f"{side} 侧存在外立面洞口（{', '.join(op_handles) or len(side_openings)}），缺少第三道洞口连续尺寸链",
                })

    if strict_a14:
        defpoints_boxes = 0
        for row in reopened_model_rows or ():
            if row.get("layer") != "Defpoints" or row.get("type") not in ("AcDbPolyline", "AcDb2dPolyline"):
                continue
            b = row.get("bounds")
            if isinstance(b, list) and len(b) == 2:
                bx0, by0 = min(b[0][0], b[1][0]), min(b[0][1], b[1][1])
                bx1, by1 = max(b[0][0], b[1][0]), max(b[0][1], b[1][1])
                if bx0 <= xmin - 1000.0 * scale_factor and bx1 >= xmax + 1000.0 * scale_factor and by0 <= ymin - 1000.0 * scale_factor and by1 >= ymax + 1000.0 * scale_factor:
                    defpoints_boxes += 1
        if defpoints_boxes < 4:
            issues.append({
                "check": "outer-dim-defpoints-frames-missing",
                "object": "Defpoints",
                "detail": f"Y07 实体辅助框不足：实测 {defpoints_boxes} 道，期望 ≥ 4 道 Defpoints 外围闭合框",
            })

    return {
        "verified": not issues,
        "expectedEnvelopeMM": {"xTotal": expected_x_total, "yTotal": expected_y_total},
        "sides": side_summary,
        "issues": issues,
    }


def verify_drawing_outer_dims_independently(
    source_rows: list[dict[str, Any]],
    reopened_model_rows: list[dict[str, Any]],
    *,
    tol_mm: float = 10.0,
    search_margin_mm: float = 6500.0,
    plot_scale: float = 100.0,
    axis_role_overrides: dict[str, Any] | list[dict[str, Any]] | None = None,
    strict_a14: bool = True,
    declared_dimensions=None,
    outdoor_steps=(),
) -> dict[str, Any]:
    """Verify outer dimensions and A14/axis roles across single-panel or multi-panel DWG rows."""
    walls = _extract_orthogonal_walls(source_rows)
    if not walls:
        return verify_outer_dims_independently(
            source_rows,
            reopened_model_rows,
            tol_mm=tol_mm,
            search_margin_mm=search_margin_mm,
            plot_scale=plot_scale,
            axis_role_overrides=axis_role_overrides,
            strict_a14=strict_a14, declared_dimensions=declared_dimensions, outdoor_steps=outdoor_steps,
        )

    def _split_gap_clusters(items: list[dict[str, Any]], k0: str, k1: str, gap_mm: float = 12000.0) -> list[tuple[float, float, list[dict[str, Any]]]]:
        ordered = sorted(items, key=lambda w: w[k0])
        out: list[tuple[float, float, list[dict[str, Any]]]] = []
        c0, c1, grp = ordered[0][k0], ordered[0][k1], [ordered[0]]
        for w in ordered[1:]:
            if w[k0] > c1 + gap_mm:
                out.append((c0, c1, grp))
                c0, c1, grp = w[k0], w[k1], [w]
            else:
                c1 = max(c1, w[k1])
                grp.append(w)
        out.append((c0, c1, grp))
        return out

    panel_boxes: list[tuple[float, float, float, float]] = []
    for px0, px1, xgrp in _split_gap_clusters(walls, "x0", "x1"):
        for py0, py1, _ in _split_gap_clusters(xgrp, "y0", "y1"):
            panel_boxes.append((px0, px1, py0, py1))

    if len(panel_boxes) <= 1:
        return verify_outer_dims_independently(
            source_rows,
            reopened_model_rows,
            tol_mm=tol_mm,
            search_margin_mm=search_margin_mm,
            plot_scale=plot_scale,
            axis_role_overrides=axis_role_overrides,
            strict_a14=strict_a14, declared_dimensions=declared_dimensions, outdoor_steps=outdoor_steps,
        )

    def _row_xy(row: dict[str, Any]) -> tuple[float, float] | None:
        ends = _wall_endpoints(row)
        if ends is not None:
            return ((ends[0][0] + ends[1][0]) * 0.5, (ends[0][1] + ends[1][1]) * 0.5)
        b = row.get("bounds")
        if isinstance(b, list) and len(b) == 2:
            return ((float(b[0][0]) + float(b[1][0])) * 0.5, (float(b[0][1]) + float(b[1][1])) * 0.5)
        g = row.get("grips") or ()
        if g and len(g[0]) >= 2:
            return (float(g[0][0]), float(g[0][1]))
        parts = row.get("parts") or ()
        for p in parts:
            if isinstance(p, dict) and p.get("center"):
                return (float(p["center"][0]), float(p["center"][1]))
        return None

    panels: list[dict[str, Any]] = []
    all_issues: list[dict[str, Any]] = []
    pad = search_margin_mm + 2000.0
    refs = axis_role_overrides.get("projectedAxes",[]) if isinstance(axis_role_overrides,dict) else []
    regs = axis_role_overrides.get("supportRegistrations",[]) if isinstance(axis_role_overrides,dict) else []
    supports = support_groups(source_rows,regs)
    if regs and not supports:
        all_issues.append(dict(check="support-source-missing",detail="原图独立重开未能证实外挑柱排布依据"))
    raw = {r.get("handle"):r for r in source_rows}
    actual = {r.get("handle"):r for r in reopened_model_rows}
    panels_ov_map = axis_role_overrides.get("panels") if isinstance(axis_role_overrides, dict) and isinstance(axis_role_overrides.get("panels"), dict) else {}
    for idx, (px0, px1, py0, py1) in enumerate(panel_boxes, 1):
        p_ov = panels_ov_map.get(str(idx)) or panels_ov_map.get(idx)
        eff_ov = p_ov if isinstance(p_ov, dict) else axis_role_overrides
        ex0, ex1, ey0, ey1 = px0, px1, py0, py1
        if isinstance(eff_ov, dict):
            ov_e = eff_ov.get("envelope")
            if isinstance(ov_e, (list, tuple)) and len(ov_e) == 4 and all(isinstance(v, (int, float)) for v in ov_e):
                ex0 = min(ex0, float(ov_e[0]))
                ey0 = min(ey0, float(ov_e[1]))
                ex1 = max(ex1, float(ov_e[2]))
                ey1 = max(ey1, float(ov_e[3]))
        if isinstance(eff_ov,dict) and eff_ov.get('sourceTerracePlacement') is True:
            # The outer rail may lie outside the ordinary wall-centred search band.
            found = terrace_edges(source_rows,[ex0,ey0,ex1,ey1])
            ex0,ey0,ex1,ey1 = [found.get(side,{}).get('coord',v) for side,v in
                               zip(('west','south','east','north'),(ex0,ey0,ex1,ey1))]
        p_src = [
            r for r in source_rows
            if (xy := _row_xy(r)) is not None and (ex0 - pad) <= xy[0] <= (ex1 + pad) and (ey0 - pad) <= xy[1] <= (ey1 + pad)
        ]
        p_mod = [
            r for r in reopened_model_rows
            if (xy := _row_xy(r)) is not None and (ex0 - pad) <= xy[0] <= (ex1 + pad) and (ey0 - pad) <= xy[1] <= (ey1 + pad)
        ]
        res = verify_outer_dims_independently(
            p_src,
            p_mod,
            tol_mm=tol_mm,
            search_margin_mm=search_margin_mm,
            plot_scale=plot_scale,
            axis_role_overrides=eff_ov,
            projections=[(reg,raw,actual) for reg in refs],
            support_profiles=supports,
            strict_a14=strict_a14, declared_dimensions=declared_dimensions, outdoor_steps=outdoor_steps,
        )
        panels.append({"panel": idx, "xSpan": [px0, px1], "ySpan": [py0, py1], "result": res})
        for iss in res.get("issues", []):
            tagged = dict(iss)
            tagged["panel"] = idx
            tagged["detail"] = f"[图幅{idx}] {iss.get('detail', '')}"
            all_issues.append(tagged)

    for reg in refs:
        proofs = [v for panel in panels for v in panel["result"]["sides"].get(reg["side"],{}).get("verifiedSourceWallAxes",[])
                  if v.get("lowerAxis")==reg["lowerAxis"] and v["sourceAxis"]==reg["axis"]
                  and v["wall"]==reg["wall"] and v["number"]==reg["number"]]
        if len(proofs)!=1:
            all_issues.append(dict(check="projected-axis-unverified",object=reg["axis"],
                                   detail="跨层参考轴缺唯一原轴、下层墙轴、标号或实测站点依据"))
    return {"verified": not all_issues, "panelCount": len(panels), "panels": panels, "issues": all_issues}
