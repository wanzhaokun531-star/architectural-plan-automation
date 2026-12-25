"""Deterministic assembler turning compact project-decisions JSON + intake drafts into frozen CAD plan bundles."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from plan_wall_assembly import (
    _row_center,
    _in_floor_spec,
    _freeze_survey_wall,
    _assemble_walls_and_heights,
)
from pathlib import Path
import tempfile
from typing import Any

from p0_openings import _door_evidence, inventory as opening_inventory, with_native_kinds
from plan_outer_dims_deriver import derive_outer_three_tier_spec
from plan_runtime_identity import digest, read
from source_bound_draw import _build_prepared_plan
from wall_height_pipeline import (
    compare_walls as _compare_walls,
    wall_height_target as _wall_height_target,
)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _locate_survey_json(
    intake_dir: Path,
    basis_draft: dict[str, Any],
    summary: dict[str, Any],
    source_sha: str,
    *,
    require_receipt: bool = False,
) -> tuple[Path, dict[str, Any]]:
    candidates: list[Path] = []
    if basis_draft.get("sourceSurvey"):
        candidates.append((intake_dir / str(basis_draft["sourceSurvey"])).resolve())
    if summary.get("surveyDirectory"):
        candidates.append((Path(str(summary["surveyDirectory"])) / "survey.json").resolve())
    candidates.extend(sorted(intake_dir.glob("survey-*/survey.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    if (intake_dir / "survey.json").is_file():
        candidates.append((intake_dir / "survey.json").resolve())

    for cand in candidates:
        if not cand.is_file():
            continue
        receipt_path = cand.parent / "receipt.json"
        if receipt_path.is_file():
            rec = read(receipt_path)
            if rec.get("sourceSHA256") != source_sha or rec.get("products", {}).get(cand.name) != digest(cand):
                continue
        elif require_receipt:
            continue
        return cand, read(cand)
    raise FileNotFoundError(f"未能定位匹配 sourceSHA256={source_sha} 的 survey.json（目录：{intake_dir}）")


def _line_at_to_offset(points: list[list[float]], line_at: list[float]) -> tuple[float, list[float]]:
    """Convert a derived baseline point `lineAt` into the signed normal `offset` consumed by NativeDimensions.Piece()."""
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise ValueError("尺寸链至少需要两个测站 points 才能计算偏距 offset。")
    p0 = (float(points[0][0]), float(points[0][1]))
    pn = (float(points[-1][0]), float(points[-1][1]))
    dx, dy = pn[0] - p0[0], pn[1] - p0[1]
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        raise ValueError("尺寸链首末测站重合，无法计算法向偏距 offset。")
    nx, ny = -dy / length, dx / length
    offset = round((float(line_at[0]) - p0[0]) * nx + (float(line_at[1]) - p0[1]) * ny, 2)
    baseline = [round(p0[0] + nx * offset, 2), round(p0[1] + ny * offset, 2)]
    return offset, baseline


def _normalize_dimension_chain(chain: dict[str, Any]) -> dict[str, Any]:
    """Ensure every dimension chain carries a numeric signed `offset` and matching `baseline`."""
    row = copy.deepcopy(chain)
    pts = row.get("points")
    has_offset = type(row.get("offset")) in (int, float) and math.isfinite(float(row["offset"]))
    if not has_offset and isinstance(pts, (list, tuple)) and len(pts) >= 2 and isinstance(row.get("lineAt"), (list, tuple)) and len(row["lineAt"]) >= 2:
        offset, baseline = _line_at_to_offset(pts, row["lineAt"])
        row["offset"] = offset
        row.setdefault("baseline", baseline)
    elif has_offset and "baseline" not in row and isinstance(pts, (list, tuple)) and len(pts) >= 2:
        p0 = (float(pts[0][0]), float(pts[0][1]))
        pn = (float(pts[-1][0]), float(pts[-1][1]))
        dx, dy = pn[0] - p0[0], pn[1] - p0[1]
        length = math.hypot(dx, dy)
        if length > 1e-6:
            nx, ny = -dy / length, dx / length
            off = float(row["offset"])
            row["baseline"] = [round(p0[0] + nx * off, 2), round(p0[1] + ny * off, 2)]
    row.pop("lineAt", None)
    return row


def bind_equipment_views(basis, floors, views):
    indexes = {}
    for fc, view in zip(floors, views, strict=True):
        if fc.get('floor') is not None:
            indexes.setdefault(str(fc['floor']), set()).add(view)
    for system in (basis.get('indoorAC') or {}).get('systems', []):
        for room in system.get('rooms', []):
            choices = indexes.get(str(room.get('floor')), set())
            if len(choices) == 1 and room.get('view') is None:
                room['view'] = next(iter(choices))
            elif len(choices)>1 and room.get('view') is None:
                raise ValueError('同层多图幅须按设备位置明确所属图幅')


def _resolve_view_index(
    fcfg: dict[str, Any],
    floor_idx: int,
    layouts: list[str] | None,
) -> int:
    """Resolve 1-based integer view index expected by plan_drawing_scope.py."""
    raw_view = fcfg.get("view")
    if isinstance(raw_view, int) and not isinstance(raw_view, bool) and raw_view >= 1:
        return raw_view
    if isinstance(raw_view, str) and raw_view.strip().isdigit():
        val = int(raw_view.strip())
        if val >= 1:
            return val
    layout_list = [str(x).strip() for x in (layouts or ()) if str(x).strip()]
    for needle in (raw_view, fcfg.get("layout"), fcfg.get("floor")):
        if isinstance(needle, str) and needle.strip():
            cand = needle.strip()
            for idx, lyt in enumerate(layout_list, 1):
                if lyt == cand or cand in lyt:
                    return idx
    return floor_idx


def _assemble_outer_dims(
    floors_cfg: list[dict[str, Any]],
    floor_objects_map: dict[str, list[dict[str, Any]]],
    outer_cfg: dict[str, Any],
    *,
    layouts: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    side_overrides = outer_cfg.get("sideOverrides") or {}
    tier_role = {1: "opening", 2: "axes", 3: "total"}
    plan_dims: list[dict[str, Any]] = []
    basis_dims: list[dict[str, Any]] = []
    for floor_idx, fcfg in enumerate(floors_cfg, 1):
        flabel = str(fcfg.get("floor") or "").strip()
        view_index = _resolve_view_index(fcfg, floor_idx, layouts)
        plot_scale = float(fcfg.get("plotScale") or outer_cfg.get("plotScale") or 100.0)
        derived = derive_outer_three_tier_spec(
            floor_objects_map.get(flabel, []),
            floor_label=flabel,
            plot_scale=plot_scale,
        )
        for item in derived.get("dimensions") or []:
            side = item["side"]
            override = side_overrides.get(f"{flabel}:{side}") or side_overrides.get(side) or {}
            if item["tier"] == 1 and (override.get("noOpeningChain") or override.get("windowless")):
                continue
            key = f"{flabel}-{side}-t{item['tier']}"
            role = tier_role[item["tier"]]
            layer = "A-AXIS" if role in ("axes", "total") else "PUB_DIM"
            offset, baseline = _line_at_to_offset(item["points"], item["lineAt"])
            entry = {
                "key": key,
                "role": role,
                "floor": flabel,
                "view": view_index,
                "side": side,
                "tier": item["tier"],
                "orientation": item["orientation"],
                "layer": layer,
                "points": item["points"],
                "offset": offset,
                "baseline": baseline,
            }
            if item.get("visibleExtensionStartMM") is not None:
                entry["visibleExtensionStartMM"] = item["visibleExtensionStartMM"]
            if abs(plot_scale - 100.0) > 1e-6:
                entry["scale"] = plot_scale
            plan_dims.append(entry)
            basis_dims.append(dict(entry))
    return plan_dims, basis_dims


def approved_translations(plan, survey_rows):
    """Translate only explicitly approved static inserts or rigid text extents after freeze."""
    from p0_lineage import index
    src = index(survey_rows)
    layers = {x["h"].upper(): x["layer"] for x in plan.get("layers", [])}
    groups = {}
    for item in plan.get("sourceChanges", []):
        if item.get("operation") != "modify" or item.get("approved") is not True:
            continue
        h = item["handle"].upper()
        row, target = src[h], item["expected"]
        if row["type"] == "AcDbBlockReference" and set(target) == {"blockPosition"}:
            if row.get("isDynamicBlock") or len(row.get("grips", [])) != 1:
                continue  # no unambiguous source anchor, keep this change pending
            start, end = row["grips"], [target["blockPosition"]]
        elif row["type"] in ("AcDbText", "AcDbMText", "TDbText") and set(target) == {"bounds"}:
            start, end = row.get("bounds", []), target["bounds"]
            if len(start) != 2 or len(end) != 2:
                raise ValueError("已批准文字缺少完整范围 " + h)
        else:
            continue
        if any(len(p) != 2 or any(type(a) not in (int,float) or not math.isfinite(a) for a in p)
               for p in end):
            raise ValueError("已批准平移坐标不完整 " + h)
        dx, dy = (round(end[0][i] - start[0][i], 8) for i in range(2))
        if any(not math.isclose(a[i] + delta, b[i], abs_tol=1e-6, rel_tol=0)
               for a,b in zip(start,end) for i,delta in enumerate((dx,dy))):
            raise ValueError("批准的目标不属于刚性平移 " + h)
        if dx or dy:
            groups.setdefault((layers.get(h, row["layer"]), dx, dy), []).append(h)
    return [dict(layer=layer, handles=handles, displacement=[dx,dy])
            for (layer,dx,dy), handles in groups.items()]


def assemble_plan_bundle(
    source_path: Path | str,
    intake_dir: Path | str,
    decisions: dict[str, Any] | Path | str,
    output_dir: Path | str,
    *,
    skill_root: Path | str | None = None,
    verify_shared_nodes: bool = False,
    strict: bool = True,
) -> dict[str, Any]:
    """Assemble verified `plan.json`, `review-basis.json`, and `p0-evidence.json` from compact decisions."""
    src = Path(source_path).resolve(strict=True)
    intake = Path(intake_dir).resolve(strict=True)
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dec = read(decisions) if isinstance(decisions, (str, Path)) else copy.deepcopy(decisions)
    if not isinstance(dec, dict):
        raise ValueError("decisions 须为 JSON 对象或路径")

    source_sha = digest(src)
    plan_draft = read(intake / "plan-draft.json")
    for layer in plan_draft.get('layerSpecs',[]):
        if layer['name'] in ('A-表格','DIM_SYMB'):
            layer['aci']={'A-表格':50,'DIM_SYMB':3}[layer['name']]
    basis_draft = read(intake / "review-basis-draft.json")
    p0_draft = read(intake / "p0-evidence-draft.json")
    summary = read(intake / "intake-summary.json") if (intake / "intake-summary.json").is_file() else {}
    for label, doc in (("plan-draft.json", plan_draft), ("review-basis-draft.json", basis_draft), ("p0-evidence-draft.json", p0_draft)):
        if doc.get("sourceSHA256") != source_sha:
            raise ValueError(f"{label} 的 sourceSHA256 与原图不一致")

    survey_path, survey_data = _locate_survey_json(
        intake,
        basis_draft,
        summary,
        source_sha,
        require_receipt=bool(strict),
    )
    survey_rows = survey_data.get("objects") or []

    floors_cfg = list(dec.get("floors") or [])
    excluded_cfg = list(dec.get("excludedWalls") or [])
    plan_walls, excluded_handles, wall_heights, floor_objects_map = _assemble_walls_and_heights(
        survey_rows, floors_cfg, excluded_cfg, strict=strict,
    )

    expectations = None
    door_records = {}
    policy = dec.get('sourcePolicy') or {}
    if strict:
        from source_requirements import inventory, fingerprint
        expectations = inventory(source_sha, survey_path, floor_objects_map, dec, Path(__file__).resolve().parents[1])
        if "sourcePolicy" in dec:
            from plan_grid import source_grid
            expectations['grid'] = source_grid(floor_objects_map, dec)
        if (out_dir/'source-expectations.json').exists():
            raise FileExistsError("源图应有清单已冻结，重新装配须使用新目录")
        _atomic_write_json(out_dir/'source-decisions.json', dec)
        _atomic_write_json(out_dir/'source-expectations.json', expectations)
        from source_project import resolve
        dec = resolve(dec, summary, survey_rows, floor_objects_map, basis_draft, source_sha)
        if policy.get('doorAdoptions'):
            from plan_components import adopt
            border_names = policy['objects']['oldBorders']
            active = [r for r in survey_rows if r['geometry'].get('blockName') not in border_names]
            door_records = adopt(dec,policy['doorAdoptions'],source_sha,active,out_dir)
            for rec in door_records.values():
                rec['borders'] = border_names
            _atomic_write_json(out_dir/'door-review.json',door_records)
    outer_cfg = dict(dec.get("outerDimensions") or {})
    declared_layouts = list(dec.get("layouts") or basis_draft.get("layouts") or ())
    if strict and not declared_layouts:
        title = dec.get("titleAndArea") or (dec.get("constructionDepth") or {}).get("titleAndArea") or {}
        declared_layouts = [s["layout"] for s in title.get("sheets") or [] if s.get("layout")]
    from rule_plan_details import roof_inventory
    roof_scan = roof_inventory(survey_rows, dec.get('titleAndArea') or
                               (dec.get('constructionDepth') or {}).get('titleAndArea') or {})
    plan_dims, basis_dims = _assemble_outer_dims(floors_cfg, floor_objects_map, outer_cfg, layouts=declared_layouts)

    if expectations and expectations.get('grid'):
        from plan_grid import apply_dimensions
        plan_dims = apply_dimensions(expectations['grid'], plan_dims)
        basis_dims = copy.deepcopy(plan_dims)
        dec['sourceGrid'] = expectations['grid']
    plan = copy.deepcopy(plan_draft)
    basis = copy.deepcopy(basis_draft)
    p0_ev = copy.deepcopy(p0_draft)

    plan["contract"] = "plan.source-plan.v1"
    if "captionBatchSize" in policy:
        from source_plan_host import project_caption_batch_size
        plan["captionBatchSize"] = project_caption_batch_size(policy)
    basis["contract"] = "plan.review-basis.v1"
    plan["project"] = str(dec.get("project") or plan.get("project") or src.stem)
    if expectations:
        plan["sourceExpectationsSHA256"] = basis["sourceExpectationsSHA256"] = digest(out_dir/'source-expectations.json')
    if verify_shared_nodes:
        plan["verifySharedNodes"] = True
    plan["walls"] = plan_walls
    plan["excludedWalls"] = excluded_handles
    plan["verifyAllWalls"] = True
    extra_dims = [_normalize_dimension_chain(d) for d in (dec.get("extraDimensions") or [])]
    # Restore measured stations per named side/tier only. Keep independently derived chains for all other sides.
    facade={d['key']:d['points'] for d in plan_dims if d['role']=='opening'}
    stations = dec.get("measuredStations") or {}
    if set(stations)-{r["key"] for r in plan_dims}:
        raise ValueError("未知外围尺寸链")
    for i,row in enumerate(plan_dims):
        override=stations.get(row["key"])
        if not override:
            continue
        if not override.get("evidence") or override.get("role")!=row["role"]:
            raise ValueError("测站修订缺依据或用途不符 "+row["key"])
        fixed=_normalize_dimension_chain({**{k:v for k,v in row.items() if k!="baseline"},
             **{k:override[k] for k in ("points","offset","visibleExtensionStartMM") if k in override}})
        if len(fixed["points"])<2 or any(len(pt)!=2 or not all(math.isfinite(t) for t in pt) for pt in fixed["points"]):
            raise ValueError("无效尺寸测站")
        plan_dims[i]=fixed
        basis_dims[i]=dict(fixed)
    graphics=dec.get("sheetGraphics") or {}
    if graphics:
        if graphics.get("panels") and [r.get("name") for r in graphics["panels"]]!=declared_layouts:
            raise ValueError("模型视口与图幅清单不对应")
        for key in ("panels","pageDetails","frames","lines","architecturalLines","texts"):
            if key in graphics:
                plan[key]=copy.deepcopy(graphics[key])
        for layer in graphics.get("additionalLayers",[]):
            if not any(item["name"]==layer["name"] for item in plan["layerSpecs"]):
                plan["layerSpecs"].append(dict(layer))
        basis["layers"]=[dict(handle=r["h"],type=r["type"],layer=r["layer"],view=r["view"])
                         for r in dec.get("layers",[]) if r.get("view")]
    plan["dimensions"] = plan_dims + extra_dims
    for key, shifts in (dec.get("dimensionTextAlongMM") or {}).items():
        matches = [r for r in plan["dimensions"] if r["key"] == key]
        if len(matches) != 1 or not isinstance(shifts, list) or len(shifts) != len(matches[0]["points"])-1:
            raise ValueError("尺寸文字调整缺唯一链或分段数不符 "+key)
        pts = matches[0]["points"]
        if any(type(value) not in (int,float) or not math.isfinite(value)
               or 2*abs(value) >= math.dist(u,v) for u,v,value in zip(pts,pts[1:],shifts)):
            raise ValueError("尺寸文字移动超出原段 "+key)
        matches[0]["textAlongMM"] = shifts[:]
    # Freeze the full chain before native creation. Use a positive distance on
    # the rule side (above horizontal, left of vertical), never a mirrored text grip.
    for key, normal in (dec.get("dimensionTextNormalMM") or {}).items():
        matches = [r for r in plan["dimensions"] if r["key"] == key]
        if len(matches) != 1 or not isinstance(normal, list) or len(normal) != len(matches[0]["points"])-1:
            raise ValueError("同侧移字需要完整尺寸链 "+key)
        chain = matches[0]
        if any(type(x) not in (int,float) or not math.isfinite(x)
               or not 1.5*float(chain.get("scale") or 100) <= x <= 650 for x in normal):
            raise ValueError("尺寸文字法向距离不合规 "+key)
        chain["textNormalMM"] = normal[:]
        chain.setdefault("textAlongMM",[0]*len(normal))
        chain["oppositeText"] = []
    if dec.get("columnReplacements") is not None:
        plan["columnReplacements"] = list(dec["columnReplacements"])
    if dec.get("axes") is not None:
        plan["axes"] = list(dec["axes"])
        basis["axes"] = list(dec["axes"])
    if dec.get("datums") is not None:
        plan["datums"] = [dict(item) for item in dec["datums"]]
    if dec.get("rooms") is not None:
        plan["rooms"] = list(dec["rooms"])

    basis["wallHeights"] = wall_heights
    for key, values in (dec.get("dimensionCenterOffsetsMM") or {}).items():
        matched = [c for c in plan["dimensions"] if c["key"] == key]
        if len(matched)!=1 or not isinstance(values,list) or key in (dec.get("dimensionTextAlongMM") or {}):
            raise ValueError("尺寸移字基准不唯一 "+key)
        c = matched[0]
        from plan_precheck import check_segment_positions
        c.update(fromSegmentCenter=True,textAlongMM=values[:],oppositeText=[])
        check_segment_positions(c)
    basis["dimensions"] = basis_dims + [copy.deepcopy(d) for d in extra_dims]
    if outer_cfg:
        basis["outerDimensions"] = outer_cfg
    if dec.get("projectedAxes"):
        refs = dec["projectedAxes"]
        kinds = {r["handle"]:r["type"] for r in survey_rows if r.get("handle")}
        for ref in refs:
            if (ref.get("basis")!="user-confirmed" or not ref.get("evidenceRef") or not ref.get("number")
                    or ref.get("side") not in ("north","south","west","east")
                    or ref.get("axis")==ref.get("lowerAxis") or kinds.get(ref.get("wall"))!="TDbWall"
                    or any(kinds.get(ref.get(key))!="AcDbLine" for key in ("axis","lowerAxis"))):
                raise ValueError("跨层参考轴缺原图对象或逐轴确认")
        basis.setdefault("axisRoles",{})["projectedAxes"]=copy.deepcopy(refs)
    if dec.get("sourceControlSpans"):
        spans = dec["sourceControlSpans"]
        if not isinstance(spans, list):
            raise ValueError("原轴偏距登记必须逐项列出")
        for item in spans:
            if (not isinstance(item,dict) or item.get("basis") != "user-confirmed"
                    or not item.get("evidenceRef") or not item.get("sides")
                    or not all(isinstance(item.get(k),list) and len(item[k])==2
                               for k in ("axes","walls","offsetsMM"))):
                raise ValueError("须成对登记原轴、外墙及有向偏距")
            for name, kind in (("axes","AcDbLine"),("walls","TDbWall")):
                if len(set(item[name])) != 2 or not set(item[name]) <= {
                        r.get("handle") for r in survey_rows if r.get("type")==kind}:
                    raise ValueError("登记的轴或墙无法回查原图")
        basis.setdefault("axisRoles", {})["sourceControlSpans"] = copy.deepcopy(spans)
    if dec.get("layouts") is not None:
        basis["layouts"] = list(dec["layouts"])
    elif declared_layouts:
        basis["layouts"] = declared_layouts

    # Openings, captions & exterior door evidence
    openings_dec = copy.deepcopy(dec.get("openings") or {})
    doors_ev = openings_dec.get("doors") or {}
    interior = openings_dec.get('interiorSpaces') or {}
    if interior:
        from p0_openings import _confirmed, _LANDSCAPE_NAMES
        if not isinstance(interior,dict):
            raise ValueError('室内空间确认须按本单房名句柄登记')
        for label in interior:
            item = _confirmed(interior,label)
            floors = [str(fl) for fl,objects in floor_objects_map.items()
                      if any(r.get('handle')==label and '房间' in r.get('layer','') for r in objects)]
            if (item.get('sourceSHA256')!=source_sha or item.get('basis')!='user-confirmed'
                    or item.get('name') not in _LANDSCAPE_NAMES or floors!=[str(item.get('floor'))]):
                raise ValueError('室内空间确认与本单原图、楼层或房名不符 '+label)
    if strict:
        inv = opening_inventory(with_native_kinds(survey_rows, survey_path),{'interiorSpaces':interior})
        for h, info in sorted(inv.items()):
            if info.get("kind") == "door" and info.get("side") == "exterior":
                if not _door_evidence(doors_ev, h):
                    raise ValueError(f"外门 {h} 缺少可追溯且含具体用途的 openings.doors 采用依据")

    cap_overrides = {
        str(c.get("handle") or "").upper(): c
        for c in (openings_dec.get("captions") or [])
        if isinstance(c, dict) and c.get("handle")
    }
    for handle,item in cap_overrides.items():
        along=item.get('approvedAlong')
        if along is not None and (not isinstance(along,dict) or not str(along.get('other','')).strip()
                or str(along['other']).strip().upper()==handle or not along.get('reason')):
            raise ValueError('编号沿墙错位须指定独立障碍对象与避让依据 '+handle)
        if along and along.get("exception"):
            if (not strict or along.get("rootSourceSHA256")!=source_sha or along.get("basis")!="user-confirmed"
                    or along.get("forHandle")!=handle or along["exception"] not in ("axis-overhang","adjacent-swing")
                    or along["other"] not in {r.get("handle") for r in survey_rows}
                    or along.get("approvedMM")!=along.get("modelUnits")):
                raise ValueError("沿墙例外缺原图、对象和用户确认位移 "+handle)
            if along["exception"]=="adjacent-swing":
                dec.setdefault("pendingDecisions",[]).append(dict(object=handle,question="移位门号与原门归属待核 "+handle))
    if cap_overrides:
        for coll in (plan.get("captions") or [], basis.get("captions") or []):
            for row in coll:
                ov = cap_overrides.get(str(row.get("handle") or "").upper())
                if ov:
                    row.update({k: v for k, v in ov.items() if k != "handle"})
                    if ov.get("number") and "sourceNumber" in row:
                        row["newNumber"] = row["number"] != row["sourceNumber"]

    for mutation_key in ("openingUpdates", "openingDeletes", "openingAdds", "openingMoves"):
        if mutation_key in openings_dec:
            plan[mutation_key] = copy.deepcopy(openings_dec[mutation_key])

    p0_openings = dict(p0_ev.get("openings") or {})
    for k in ("doors", "dimensions", "deleted", "added", "locations", "interiorSpaces"):
        if k in openings_dec:
            p0_openings[k] = copy.deepcopy(openings_dec[k])
    p0_ev["openings"] = p0_openings

    # Wet areas, PD holes & P0 evidence fields
    for k in ("confirmedComponents", "confirmationRecords", "offsetWallAxisGroups", "offsetAxisStoreys", "holeRegions", "bathroomExhaust", "noKitchens", "noWetAreas", "datums", "retiredDatums", "nonFinishDatums", "noDatumsBasis", "noIndoorACBasis", "offsetWallAxes", "otherKitchenLayerFixtures", "crossStorey", "pendingDecisions", "skpEnvelopeReport"):
        if k in dec:
            p0_ev[k] = copy.deepcopy(dec[k])
    p0_ev.pop("toConfirm", None)
    if strict:
        p0_ev.pop("draft", None)
        p0_ev.pop("status", None)

    # Construction depth & indoorAC
    depth = copy.deepcopy(basis.get("constructionDepth") or {})
    dict_merge_keys = {"bottomStrip", "titleAndArea", "roofSuOverlay", "projectIdentity"}
    for k, v in (dec.get("constructionDepth") or {}).items():
        if k in dict_merge_keys and isinstance(depth.get(k), dict) and isinstance(v, dict):
            merged = copy.deepcopy(depth[k])
            merged.update(copy.deepcopy(v))
            depth[k] = merged
        else:
            depth[k] = copy.deepcopy(v)
    depth_shortcut_keys = (
        "projectIdentity", "floorOrigins", "bottomStrip", "titleAndArea",
        "entryDoorFMD", "kitchenBathHoles", "waterHeaters", "stairs",
        "outdoorSteps", "drainageZones", "rainwaterPipes", "noStairsBasis",
        "noOutdoorStepsBasis", "noDrainageBasis", "noRainwaterPipesBasis", "topFloorStairToRoof", "roofSuOverlay",
    )
    for k in depth_shortcut_keys:
        if k in dec:
            if k in dict_merge_keys and isinstance(depth.get(k), dict) and isinstance(dec[k], dict):
                merged = copy.deepcopy(depth[k])
                merged.update(copy.deepcopy(dec[k]))
                depth[k] = merged
            else:
                depth[k] = copy.deepcopy(dec[k])
    if "entryDoorFMD" in openings_dec:
        depth["entryDoorFMD"] = copy.deepcopy(openings_dec["entryDoorFMD"])
    for key in ('drainageInventory','supportDetails'):
        if key in dec:
            depth[key]=copy.deepcopy(dec[key])
    if basis.get("indoorAC") and not depth.get("floorOrigins"):
        registered = {str(fc['floor']):fc['origin'] for fc in floors_cfg
                      if fc.get('floor') is not None and fc.get('origin') is not None}
        if registered:
            depth['floorOrigins'] = registered
    basis["constructionDepth"] = depth
    if dec.get("frontTrials"):
        # Source-derived decisions already carry the immutable input hash
        # and the matching, per-room list in the frozen source policy.
        bound_sha=dec.get("rootSourceSHA256")
        if policy.get("frontTrials")==dec["frontTrials"]:
            bound_sha=policy.get("sourceSHA256")
        if not strict or bound_sha!=source_sha:
            raise ValueError("正面试排须与原图绑定")
        for opt in dec["frontTrials"]:
            if opt.get("rootSourceSHA256")!=source_sha or not opt.get("evidence") or opt.get("approved") is not True:
                raise ValueError("缺正面试排依据")
            depth.setdefault("pendingItems",[]).append(dict(code="front-trial",floor=opt["floor"],handle=opt["handle"],
                room=opt["name"],reason="正面机位仅供试排，立面、支承和检修待核"))

    if "indoorAC" in dec:
        merged_ac = dict(basis.get("indoorAC") or {})
        merged_ac.update(copy.deepcopy(dec["indoorAC"]))
        merged_ac["frontTrials"]=dec.get("frontTrials",[])
        merged_ac["rootSourceSHA256"]=source_sha
        basis["indoorAC"] = merged_ac
    elif not dec.get("rooms") and not any(
        isinstance(rm, dict) and (rm.get("name") or rm.get("room"))
        for sys_item in ((basis.get("indoorAC") or {}).get("systems") or ())
        if isinstance(sys_item, dict)
        for rm in (sys_item.get("rooms") or ())
    ):
        basis.pop("indoorAC", None)

    from p0_lineage import requested, freeze
    guarded = requested(dec)
    derived = None
    if strict:
        from daily_fit import fit_chains
        obstacles=[r['bounds'] for r in survey_rows if r.get('bounds') and r.get('type') in
                   ('TDbWall','TDbColumn','TDbOpening','AcDbText','AcDbMText','TDbText','TDbSymbElevation','TDbRectStair')]
        if guarded:
            for text in plan.get('texts',[]):
                if text.get('layer')=='PUB_TEXT':text['height']=400
            from plan_precheck import avoid_project_frame
            for panel in plan.get('panels',[]):
                sheets=[s for s in basis.get('constructionDepth',{}).get('titleAndArea',{}).get('sheets',[])
                        if s['layout']==panel['name'] and s.get('viewportPaperBox')]
                if len(sheets)!=1 or not all(panel.get(k) for k in ('height','width','center')):continue
                sheet=sheets[0]
                hit=avoid_project_frame(panel,survey_rows,(sheet.get('titleblockAttributes') or {}).get('工程名称',''))
                if not hit:continue
                handle,delta=hit
                x,y=panel['center'][:2]
                top=y+50*panel['height']-delta
                lower=y-50*panel['height']+delta
                xmin,xmax=x-50*panel['width'],x+50*panel['width']
                if any(xmin<=q['centre'][0]<=xmax and lower-delta-400<=q['centre'][1]<=top+delta+400
                       and not lower+550<=q['centre'][1]<=top-550 for q in plan['axes']):continue
                if any(r.get('bounds') and r['handle']!=handle and (r.get('geometry') or {}).get('visibleForPlot')
                       and r['bounds'][0][0]<xmax and r['bounds'][1][0]>xmin
                       and (r['bounds'][0][1]<top+delta and r['bounds'][1][1]>top
                            or r['bounds'][0][1]<lower and r['bounds'][1][1]>lower-delta)
                       and r['bounds'][1][1]-r['bounds'][0][1]<panel['height']*100 for r in survey_rows):continue
                # Keep the model-to-paper transform. Moving the centre can expose a second model title.
                box=sheet['viewportPaperBox']
                if abs(box[3]-box[1]-panel['height'])>.01 or delta<=0 or lower>=top:continue
                panel['height']-=delta/50
                box[1]+=delta/100
                box[3]-=delta/100
                basis.setdefault('frameAvoidance',[]).append(dict(handle=handle,layout=panel['name'],trimMM=delta/100))
            # Include measured source piers even when an earlier drawing supplied label offsets.
            changed=[]
            for chain in plan['dimensions']:
                if chain.get('role')!='opening' or chain.get('tier')!=1 or chain.get('locked'):continue
                side=chain.get('side')
                if side not in ('north','south','east','west'):continue
                k=int(side in ('east','west'))
                facts=expectations['floors'][str(chain['floor'])]['sides'][side]
                pts=chain['points']
                missing=[x for x in facts['shared'] if pts[0][k]<x<pts[-1][k] and all(abs(t[k]-x)>.05 for t in pts)]
                if not missing:continue
                pts=sorted(pts+[[x,pts[0][1]] if not k else [pts[0][0],x] for x in missing],key=lambda a:a[k])
                other=next(c for c in basis['dimensions'] if c['key']==chain['key'])
                for obj in (chain,other):
                    obj['points']=copy.deepcopy(pts)
                    for name in ('textAlongMM','textNormalMM','fromSegmentCenter','oppositeText'):obj.pop(name,None)
                changed.append(chain['key'])
            if changed:
                layout={}
                fit_chains(dict(plan,dimensions=[r if r['key'] in changed else dict(r,locked=True) for r in plan['dimensions']]),basis,layout,obstacles=obstacles)
                basis['stationRepairs']=dict(keys=changed,report=layout)
        from plan_source_graphics import derive
        views = [_resolve_view_index(fc, i, declared_layouts) for i, fc in enumerate(floors_cfg, 1)]
        # Basement and split-level floor numbers are not sheet ordinals.
        bind_equipment_views(basis, floors_cfg, views)
        derived = derive(plan, basis, dec, survey_rows, floors_cfg, floor_objects_map, views, guarded)
        if derived is not None and not guarded:
            from plan_annotation_layout import place_dimension_text, route_pd1
            from plan_label_clearance import place_labels
            if derived["added"]["axes"] and not dec.get("dimensions") and not dec.get("measuredStations"):
                place_dimension_text(plan,basis,derived)
            if stations:
                from plan_grid import complete_exterior_stations
                derived['terraceDoorStations']=complete_exterior_stations(plan,basis,inv,facade,survey_rows)
            typed_rows = with_native_kinds(survey_rows,survey_path)
            if strict and not guarded and plan.get('columnReplacements'):
                from p0_components import bind_planned_components
                bind_planned_components(dict(columnReplacements=plan['columnReplacements']),survey_rows,{},p0_ev)
            if dec.get('nativeDetails',{}).get('fixtureAnchors'):
                from daily_quality import fixtures
                refs=dec['nativeDetails']['fixtureAnchors']
                fixtures(typed_rows,refs,basis['sourceSHA256'])
                p0_ev['fixtureAnchors']=refs
            from plan_equipment_placement import place_equipment
            if door_records and plan.get('openingMoves'):
                from plan_components import projected
                typed_rows = projected(typed_rows,plan['openingMoves'],door_records)
                derived['projectedDoors'] = door_records
            # Retain an already signed-off layout unless its revision has an explicit basis.
            freeze_ac = bool(policy.get('layoutAdoption') and not policy.get('verticalAC',{}).get('request'))
            requests=dec.get('nativeDetails',{}).get('jambs',{})
            if not guarded:
                from daily_details import adopt_jambs
                from plan_components import _project
                fixed={m['handle']:m for m in plan.get('openingMoves',[])}
                if fixed and not door_records:
                    def prior_position(r):
                        m=fixed.get(r['handle'])
                        return _project(r,m['delta'],m.get('mirrorAcrossWall',False),m.get('reverseHinge',False)) if m else r
                    typed_rows=[prior_position(r) for r in typed_rows]
                frozen=adopt_jambs(plan,basis,typed_rows,requests,p0_ev,inv)
                from plan_precheck import check_width_jambs
                check_width_jambs(plan,frozen)
                plan['_jambProjection']=frozen
                moves={v['handle']:v['delta'] for v in plan.get('openingMoves',[]) if v['handle'] not in fixed}
                typed_rows=[_project(r,moves[r['handle']],False) if r['handle'] in moves else r for r in typed_rows]
                for r in typed_rows:
                    h=r['handle']
                    if h in moves:
                        for pt,end in zip(r['grips'][1:3],frozen[h]['finalEnds']):pt[:2]=end
                        r['openingWidth']=math.dist(*frozen[h]['finalEnds'])
                derived['jambProjection']=[*fixed,*moves]
            # These are strict assembly checks. Legacy project switches cannot opt out.
            fit_chains(plan,basis,derived,obstacles=obstacles)
            from plan_precheck import wardrobes
            cabinets=list(wardrobes(typed_rows))
            if cabinets and basis.get('indoorAC'):
                derived['wardrobes']=cabinets
                for config in [basis['indoorAC'],dec.setdefault('nativeDetails',{}).setdefault('spaceChecks',{})]:
                    config['fullHeightCabinets']=sorted(set(config.get('fullHeightCabinets',[]))|{c['handle'] for c in cabinets})
            if basis.get('indoorAC'):
                from p0_equipment import bind_furniture_roles
                bind_furniture_roles(typed_rows,dec,basis['indoorAC'],source_sha)
            place_equipment(plan, basis, typed_rows, p0_ev, derived, freeze=freeze_ac)
            from daily_fit import fit_local_axes
            fit_local_axes(plan,basis,typed_rows)
            if ((not plan.get('openingMoves') or derived.get('projectedDoors') or derived.get('jambProjection'))
                    and not any(plan.get(k) for k in ('openingAdds','openingDeletes','openingUpdates'))):
                from plan_opening_facts import derive_facts
                derive_facts(plan, basis, typed_rows, p0_ev, derived)
                from plan_opening_clearance import place_opening_numbers
                place_opening_numbers(plan,basis,typed_rows,cap_overrides,derived,
                                      roof_trial=dec.get('windowRoofTrial'))
                if dec.get("openingPairTrial"):
                    from plan_door_pair_trial import trial_door_numbers
                    trial_door_numbers(plan,basis,typed_rows,dec["openingPairTrial"],derived)
                if dec.get("openingGroupTrial"):
                    from plan_joint_captions import place_groups
                    place_groups(plan,basis,typed_rows,dec["openingGroupTrial"],derived)
                basis['automaticDoorPairs'] = True
            # Resolve actual AC choices only after the KD candidates have their leaders.
            from functools import cache
            @cache
            def reservations():
                from plan_annotation_layout import _ac_occupancy
                return _ac_occupancy(basis,src,survey_path)
            if policy.get('layoutAdoption'):
                from plan_layout_adoptions import retain_callouts
                retain_callouts(policy['layoutAdoption'],source_sha,basis['indoorAC'])
            place_labels(plan,basis,typed_rows,derived,reservations=reservations,auto_rooms=bool(dec.get('autoSourceRoomLabels')) or
                         ('rooms' not in dec and bool(derived['added']['rooms'])))
            if not plan.get("kitchenBathHoles"):
                route_pd1(plan,basis,typed_rows,p0_ev,derived,
                          source=src,survey=survey_path,reservations=reservations)
            if (depth.get('outdoorSteps') or (not depth.get('noOutdoorStepsBasis')
                    and 'outdoorSteps' not in dec and 'outdoorSteps' not in (dec.get('constructionDepth') or {})
                    and derived.get('openingFacts'))):
                from plan_step_dimensions import derive_step_dimensions
                derive_step_dimensions(plan,basis,typed_rows,derived)
            if policy.get('porchColumnSections'):
                from plan_components import column_sections
                column_sections(plan,basis,floor_objects_map,floors_cfg)
                basis['componentReview'] = 'source-doors-and-porch-v1'
    for sheet in depth.get('titleAndArea',{}).get('sheets',[]):
        if sheet.get('insertTitleGroup'):
            panels=[p for p in plan['panels'] if p.get('name')==sheet['layout'] and not p.get('detail')]
            if len(panels)!=1 or not panels[0].get('paperX'):
                raise ValueError('图名缺少唯一主图视口 '+sheet['layout'])
            sheet['titleCenterX']=panels[0]['paperX']
            from native_title import clear_south_dimension
            clear_south_dimension(sheet,panels[0],plan.get('dimensions',[]),plan.get('axes',[]))
    if guarded and strict and (p0_ev.get('bathroomExhaust') or any(
            h.get('pending') and h.get('code')=='PD1' for h in depth.get('kitchenBathHoles',()))):
        from plan_annotation_layout import route_pd1
        from p0_evidence_verifier import verify_bathroom_exhaust_record
        for item in p0_ev.get('bathroomExhaust',()):
            verify_bathroom_exhaust_record(item,p0_ev,out_dir)
        pd_report=dict(pending=[])
        route_pd1(plan,basis,with_native_kinds(survey_rows,survey_path),p0_ev,pd_report,
                  source=src,survey=survey_path)
        depth=basis['constructionDepth']
        depth['pd1HostAudit']=pd_report
    if depth.get('returnStairDesign'):
        from return_stairs import bind
        bind(plan, basis, dec, survey_data)
    if guarded:
        if not strict:
            raise ValueError('根图核账要求严格装配和明确项目决策')
        from stair_clearance import require_decisions
        require_decisions(depth, dec, survey_rows)
        freeze(src, survey_path, intake, dec, plan, basis, p0_ev)
        from rule_recess_repair import derive_returns
        recess_review = derive_returns(plan, basis, survey_rows)
        translations = approved_translations(plan, survey_rows)
        if translations:
            plan["referenceGroupMoves"] = translations
    elif (out_dir / 'approved-decisions.json').exists():
        raise ValueError('已启用核账的作业不可降级，请另建装配目录')

    if policy.get('layoutAdoption'):
        if not strict or not dec.get('frontTrials'):
            raise ValueError('平面采用记录须经原图严格装配')
        from plan_layout_adoptions import adopt as adopt_layout
        revision = None
        request = policy.get('verticalAC',{}).get('request')
        if request:
            matched = (basis.get('outdoorAlignment') or {}).get('pairs',[])
            owners = {c['slot']:sys['rooms'][0]['handle'] for sys in basis['indoorAC']['systems']
                      for c in sys.get('candidates',[])}
            if matched:
                revision = dict(request=request,pairs=[[owners[t['lower']],owners[t['upper']]] for t in matched])
        adopt_layout(policy['layoutAdoption'],basis,p0_ev,revision,floors_cfg)
    if guarded and dec.get("nativeDetails"):
        raise ValueError("受保护作业不可绕过原图逐件核账。保留源对象并登记专项。")
    if strict and not guarded:
        from daily_details import prepare as prepare_details
        prepare_details(plan,basis,survey_rows,dec,p0_ev)
        from plan_precheck import frame_conflicts
        basis['dailyDetails']['frameConflicts']=frame_conflicts(basis)
        basis['dailyDetails']['originalNotes']=(derived or {}).get('originalNotes',[])
        from plan_precheck import reference_views,fit_original_table
        reference_views(plan,basis,dec.get('sourceNoteViews',[]),survey_rows)
        fit_original_table(plan,basis,survey_rows)
        from plan_label_clearance import finish_clearance, sync_datum_positions
        finish_clearance(plan,basis,survey_rows,derived)
        sync_datum_positions(plan,p0_ev,(derived or {}).get('datumMoves',()))
        from plan_precheck import freeze_furniture_sets
        freeze_furniture_sets(plan,basis,survey_rows,dec)
        from p0_components import bind_planned_components
        bind_planned_components(plan,survey_rows,dec,p0_ev)
        from daily_fit import fit_local_axes
        fit_local_axes(plan,basis,survey_rows)
        # A door or a balcony label proves location, never capacity or ventilation.
        for slot,config in (basis.get('indoorAC') or {}).get('slots',{}).items():
            if config.get('outdoorCellTrial'):
                depth.setdefault('pendingItems',[]).append(dict(code='balcony-ac-trial',floor=config['floor'],
                    slot=slot,room=slot,reason='阳台或露台机位试排，须核开敞通风、支承、冷凝排水和检修'))
        from daily_quality import compile_basis
        compile_basis(plan,basis,with_native_kinds(survey_rows,survey_path),dec.get('nativeDetails',{}),p0_ev)
    p0_path = out_dir / "p0-evidence.json"
    p0_bytes = (json.dumps(p0_ev, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    p0_sha = hashlib.sha256(p0_bytes).hexdigest().upper()

    basis["sourceSurvey"] = str(survey_path)
    basis["p0Evidence"] = {"path": p0_path.name, "sha256": p0_sha}

    if strict:
        ev_dir = out_dir if out_dir.is_dir() else (Path(decisions).resolve().parent if isinstance(decisions, (str, Path)) else None)
        val = validate_assembled_bundle(
            plan,
            basis,
            p0_ev,
            survey_rows=survey_rows,
            survey_path=survey_path,
            source_path=src,
            evidence_dir=ev_dir,
        )
    else:
        val = {"valid": True, "skippedValidation": True}

    if guarded:
        _atomic_write_json(out_dir / 'approved-decisions.json', dec)
    _atomic_write_json(p0_path, p0_ev)
    plan_path = out_dir / "plan.json"
    basis_path = out_dir / "review-basis.json"
    _atomic_write_json(plan_path, plan)
    _atomic_write_json(basis_path, basis)

    receipt = {
        "contract": "plan.spec-assembly.v1",
        "sourceExpectationsSHA256": basis.get("sourceExpectationsSHA256"),
        "roofBeforeLayout": roof_scan,
        "sourceSHA256": source_sha,
        "surveyJson": str(survey_path),
        "planJson": str(plan_path),
        "planSHA256": digest(plan_path),
        "reviewBasisJson": str(basis_path),
        "reviewBasisSHA256": digest(basis_path),
        "p0EvidenceJson": str(p0_path),
        "p0EvidenceSHA256": p0_sha,
        "validation": val,
    }
    if guarded:
        receipt["rootSourceSHA256"] = source_sha
        if recess_review:
            receipt["recessReview"] = recess_review
    if derived is not None:
        derivation_path = out_dir / "source-derivation.json"
        derived["surveySHA256"] = digest(survey_path)
        _atomic_write_json(derivation_path, derived)
        receipt["sourceDerivation"] = dict(path=derivation_path.name, sha256=digest(derivation_path),
                                           added=derived["added"], pending=derived["pending"])
    _atomic_write_json(out_dir / "assembly-receipt.json", receipt)
    return receipt


from plan_spec_completeness import (  # noqa: E402
    _has_retained_source_finish_datum,
    _has_survey_rainwater_callout,
    _validate_full_depth_completeness,
)


def validate_assembled_bundle(
    plan: dict[str, Any],
    basis: dict[str, Any],
    p0_evidence: dict[str, Any],
    *,
    survey_rows: list[dict[str, Any]] | None = None,
    survey_path: Path | str | None = None,
    source_path: Path | str | None = None,
    evidence_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Validate wall handle parity, SHA alignment, non-draft P0 evidence, and prepared plan construction."""
    src_sha = plan.get("sourceSHA256")
    if not src_sha or basis.get("sourceSHA256") != src_sha or p0_evidence.get("sourceSHA256") != src_sha:
        raise ValueError("装配产物 sourceSHA256 不一致。")
    if p0_evidence.get("draft") is True or str(p0_evidence.get("status", "")).strip().lower() == "draft":
        raise ValueError("定案 p0-evidence.json 仍带 draft 标记。")

    plan_wall_handles = {str(h).upper() for grp in plan.get("walls") or () for h in grp.get("handles") or ()}
    basis_wall_handles = {
        str(w.get("handle") or "").upper()
        for f in (basis.get("wallHeights") or {}).get("floors") or ()
        for w in f.get("walls") or ()
        if w.get("handle")
    }
    if plan_wall_handles != basis_wall_handles:
        raise ValueError("plan.walls 与 review-basis.wallHeights 墙句柄集合不一致。")

    # Validate that every assembled dimension chain has a finite native offset (never silently defaulting to 0)
    for chain in plan.get("dimensions") or ():
        if type(chain.get("offset")) not in (int, float) or not math.isfinite(float(chain["offset"])):
            raise ValueError(f"尺寸链 {chain.get('key', '')} 缺少数值法向偏距 offset。")

    from plan_precheck import geometry,check_moves
    geometry(plan,basis)
    check_moves(plan,basis,p0_evidence)
    # Validate that frozen wallHeights records satisfy wall_height_pipeline.compare_walls()
    wh = basis.get("wallHeights") or {}
    if wh.get("floors") and basis_wall_handles:
        sim_floors = []
        for floor in wh["floors"]:
            sim_walls = []
            for wall in floor.get("walls") or ():
                target, _ = _wall_height_target(floor, wall)
                sim_walls.append(dict(wall, height=target))
            sim_floors.append(dict(floor, walls=sim_walls))
        _, wall_issues = _compare_walls(wh, {"floors": sim_floors, "excludedWalls": list(wh.get("excludedWalls") or ())})
        if wall_issues:
            first = wall_issues[0]
            raise ValueError(
                f"review-basis.wallHeights 冻结墙表无法通过终核比对（共 {len(wall_issues)} 项，首项 {first.get('object')}: {first.get('reason')}）。"
            )

    # Full construction-depth anti-omission completeness gate (strict assembly)
    _validate_full_depth_completeness(plan, basis, p0_evidence, survey_rows=survey_rows, survey_path=survey_path, evidence_dir=evidence_dir)

    # Pass ac_model when indoorAC systems exist and survey rows are available
    ac_model = None
    if basis.get("indoorAC") or any(d.get('recessWalls') for d in plan.get('dimensions',[])):
        if survey_path is not None and source_path is not None and (Path(survey_path).parent / "receipt.json").is_file():
            from indoor_ac import model_from_survey
            ac_model = model_from_survey(survey_path, source_path)
        elif survey_rows is not None:
            ac_model = survey_rows
    prepared = _build_prepared_plan(plan, basis, ac_model)
    return {
        "valid": True,
        "counts": {
            "wallHandles": len(plan_wall_handles),
            "dimensions": len(prepared.get("dimensions") or ()),
            "captions": len(prepared.get("captions") or ()),
            "rooms": len(prepared.get("rooms") or ()),
            "holeRegions": len(p0_evidence.get("holeRegions") or ()),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--intake-dir", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--verify-shared-nodes", action="store_true")
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args(argv)
    rec = assemble_plan_bundle(
        args.source,
        args.intake_dir,
        args.decisions,
        args.output_dir,
        strict=not args.allow_incomplete,
        verify_shared_nodes=args.verify_shared_nodes,
    )
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
