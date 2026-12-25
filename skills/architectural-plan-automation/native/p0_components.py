"""P0-1 confirmed component per-handle reconciliation (anti-omission, anti-table-deletion, 1-to-1 injective)."""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from plan_source_intake import detect_column_outline_candidates

VALID_DISPOSITIONS = (
    "convert_to_native",
    "add_native",
    "keep_existing_native",
    "exclude_non_column",
    "deferred_pending",
)

POSITION_TOL_MM = 2.0
SIZE_TOL_MM = 2.0
DIM_MATCH_TOL_MM = 50.0

_HANDLE_RE = re.compile(r"\b([0-9A-F]{4,6})\b")
_BLANKET_CONVERT_RE = re.compile(
    r"(\d+)\s*个?\s*(?:非原生)?(?:闭合)?(?:矩形)?柱[^\n。；;]{0,30}(?:转|转换|替换)[^\n。；;]{0,20}(?:TDbColumn|原生柱)",
    re.IGNORECASE,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _norm_handle(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def _row_box(row: dict[str, Any]) -> tuple[list[float], float, float] | None:
    bounds = row.get("bounds")
    if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
        x0 = min(float(bounds[0][0]), float(bounds[1][0]))
        x1 = max(float(bounds[0][0]), float(bounds[1][0]))
        y0 = min(float(bounds[0][1]), float(bounds[1][1]))
        y1 = max(float(bounds[0][1]), float(bounds[1][1]))
        return [(x0 + x1) * 0.5, (y0 + y1) * 0.5], (x1 - x0), (y1 - y0)
    geom = row.get("geometry") or {}
    verts = geom.get("vertices") or row.get("vertices") or []
    pts = [v[:2] for v in verts if isinstance(v, (list, tuple)) and len(v) >= 2]
    if len(pts) >= 2:
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        return [(x0 + x1) * 0.5, (y0 + y1) * 0.5], (x1 - x0), (y1 - y0)
    return None


def _size_matches(actual_w: float, actual_d: float, exp_w: float | None, exp_d: float | None, tol: float = SIZE_TOL_MM) -> bool:
    if exp_w is None or exp_d is None:
        return True
    direct = abs(actual_w - exp_w) <= tol and abs(actual_d - exp_d) <= tol
    swapped = abs(actual_w - exp_d) <= tol and abs(actual_d - exp_w) <= tol
    return direct or swapped


def _extract_expected_size(rec: dict[str, Any], source_cand: dict[str, Any] | None) -> tuple[float | None, float | None]:
    sz = rec.get("expectedSizeMM")
    if isinstance(sz, (list, tuple)) and len(sz) == 2:
        return float(sz[0]), float(sz[1])
    if isinstance(sz, dict) and sz.get("width") is not None and (sz.get("deep") is not None or sz.get("depth") is not None):
        return float(sz["width"]), float(sz.get("deep") if sz.get("deep") is not None else sz["depth"])
    if rec.get("widthMM") is not None and (rec.get("depthMM") is not None or rec.get("deepMM") is not None):
        return float(rec["widthMM"]), float(rec.get("depthMM") if rec.get("depthMM") is not None else rec["deepMM"])
    if rec.get("width") is not None and (rec.get("deep") is not None or rec.get("depth") is not None):
        return float(rec["width"]), float(rec.get("deep") if rec.get("deep") is not None else rec["depth"])
    if source_cand is not None:
        return float(source_cand["width"]), float(source_cand["deep"])
    return None, None


def _resolve_doc_path(raw: str, evidence_dir: Path | None) -> Path:
    p = Path(raw)
    if p.is_absolute() or evidence_dir is None:
        return p
    return (evidence_dir / p).resolve()


def enumerate_source_column_candidates(
    originals: list[dict[str, Any]],
    *,
    registered_handles: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Independently enumerate all source column outline candidates and existing native TDbColumns."""
    candidates: dict[str, dict[str, Any]] = {}
    orig_by_handle = {_norm_handle(r.get("handle")): r for r in originals if _norm_handle(r.get("handle"))}

    for c in detect_column_outline_candidates(originals, include_furniture_noise=True):
        h = _norm_handle(c.get("handle"))
        if not h:
            continue
        candidates[h] = {
            "sourceHandle": h,
            "kind": "outline_candidate",
            "sourceType": "AcDbPolyline",
            "sourceLayer": c.get("layer", ""),
            "center": list(c["center"]),
            "width": float(c["width"]),
            "deep": float(c["deep"]),
        }

    for row in originals:
        if row.get("type") != "TDbColumn":
            continue
        h = _norm_handle(row.get("handle"))
        if not h:
            continue
        box = _row_box(row)
        center, w, d = box if box is not None else ([0.0, 0.0], 0.0, 0.0)
        candidates[h] = {
            "sourceHandle": h,
            "kind": "existing_native",
            "sourceType": "TDbColumn",
            "sourceLayer": row.get("layer", ""),
            "center": [round(center[0], 3), round(center[1], 3)],
            "width": round(w, 3),
            "deep": round(d, 3),
        }

    for h in sorted(registered_handles or ()):
        nh = _norm_handle(h)
        if not nh or nh in candidates:
            continue
        row = orig_by_handle.get(nh)
        if row is None:
            continue
        box = _row_box(row)
        center, w, d = box if box is not None else ([0.0, 0.0], 0.0, 0.0)
        candidates[nh] = {
            "sourceHandle": nh,
            "kind": "registered_candidate",
            "sourceType": str(row.get("type") or ""),
            "sourceLayer": str(row.get("layer") or ""),
            "center": [round(center[0], 3), round(center[1], 3)],
            "width": round(w, 3),
            "deep": round(d, 3),
        }

    return candidates


def _normalize_records(raw_columns: Any) -> list[dict[str, Any]]:
    if raw_columns is None:
        return []
    if isinstance(raw_columns, list):
        return [dict(item) for item in raw_columns if isinstance(item, dict)]
    if isinstance(raw_columns, dict):
        out = []
        for k, v in raw_columns.items():
            if isinstance(v, dict):
                rec = dict(v)
                rec.setdefault("sourceHandle", k)
                out.append(rec)
        return out
    raise ValueError("confirmedComponents.columns 必须为对象列表或句柄映射")


def _scan_confirmation_conflicts(
    comp_cfg: dict[str, Any],
    records: list[dict[str, Any]],
    source_candidates: dict[str, dict[str, Any]],
    evidence_dir: Path | None,
) -> list[dict[str, Any]]:
    """Detect unresolved conflicts across confirmation documents or explicit conflict flags."""
    issues: list[dict[str, Any]] = []
    resolution = comp_cfg.get("conflictResolution") if isinstance(comp_cfg.get("conflictResolution"), dict) else None
    resolution_valid = bool(
        resolution
        and str(resolution.get("authoritativeFile") or "").strip()
        and str(resolution.get("resolutionBasis") or resolution.get("basis") or "").strip()
    )
    superseded_names = {
        Path(str(x)).name.lower()
        for x in ((resolution or {}).get("supersededFiles") or ())
        if str(x).strip()
    }

    # 1. Explicit conflict items or conflict_pending disposition
    for conflict in comp_cfg.get("conflicts") or ():
        if isinstance(conflict, dict) and not conflict.get("resolved"):
            issues.append(
                dict(
                    check="p0-component-confirmation-conflict",
                    object=str(conflict.get("handle") or conflict.get("object") or "columns"),
                    detail=str(conflict.get("detail") or "存在未消歧的构件确认冲突"),
                )
            )

    for rec in records:
        if rec.get("conflictPending") is True or str(rec.get("status") or "").strip().lower() == "conflict_pending":
            issues.append(
                dict(
                    check="p0-component-confirmation-conflict",
                    object=_norm_handle(rec.get("sourceHandle")) or str(rec.get("id") or "column"),
                    detail=str(rec.get("conflictDetail") or "该构件句柄在多轮确认记录中存在冲突且尚未消歧"),
                )
            )

    # 2. Cross-file text conflict analysis (e.g. round-1 "4 columns" vs round-2 "15 columns convert to TDbColumn")
    conf_sources = list(comp_cfg.get("confirmationSources") or ())
    seen_paths: set[str] = set()
    parsed_claims: list[dict[str, Any]] = []
    candidate_handles = set(source_candidates.keys())

    for entry in conf_sources:
        if isinstance(entry, str):
            entry = {"recordFile": entry}
        if not isinstance(entry, dict) or not entry.get("recordFile"):
            continue
        p = _resolve_doc_path(str(entry["recordFile"]), evidence_dir)
        key = str(p).lower()
        if key in seen_paths:
            continue
        seen_paths.add(key)
        if not p.is_file():
            issues.append(
                dict(
                    check="p0-component-evidence-mismatch",
                    object=str(entry["recordFile"]),
                    detail=f"引用的构件确认记录文件不存在: {entry['recordFile']}",
                )
            )
            continue
        exp_sha = str(entry.get("recordSHA256") or "").strip().upper()
        if exp_sha and _sha256_file(p) != exp_sha:
            issues.append(
                dict(
                    check="p0-component-evidence-mismatch",
                    object=str(entry["recordFile"]),
                    detail=f"引用的构件确认记录文件 SHA-256 不符: {entry['recordFile']}",
                )
            )
            continue
        text = p.read_text(encoding="utf-8-sig", errors="replace")
        blanket_counts = [int(m.group(1)) for m in _BLANKET_CONVERT_RE.finditer(text)]
        mentioned_col_handles: set[str] = set()
        for line in text.splitlines():
            if any(kw in line for kw in ("柱", "TDbColumn", "A-COLUMN")):
                for tok in _HANDLE_RE.findall(line.upper()):
                    if tok in candidate_handles:
                        mentioned_col_handles.add(tok)
        parsed_claims.append(
            {
                "label": str(entry.get("label") or entry["recordFile"]),
                "fileName": p.name.lower(),
                "path": str(p),
                "blanketCounts": blanket_counts,
                "mentionedHandles": sorted(mentioned_col_handles),
            }
        )

    # Compare pairwise across confirmation sources (unless explicitly superseded by valid conflictResolution)
    if len(parsed_claims) >= 2 and not resolution_valid:
        for i in range(len(parsed_claims)):
            for j in range(i + 1, len(parsed_claims)):
                a, b = parsed_claims[i], parsed_claims[j]
                a_max_blanket = max(a["blanketCounts"], default=None)
                b_max_blanket = max(b["blanketCounts"], default=None)
                a_cnt = len(a["mentionedHandles"]) or None
                b_cnt = len(b["mentionedHandles"]) or None
                # Conflict case A: one file states blanket count N (e.g. 15) while the other names explicit subset M < N (e.g. 4)
                if a_max_blanket is not None and b_cnt is not None and a_max_blanket != b_cnt:
                    issues.append(
                        dict(
                            check="p0-component-confirmation-conflict",
                            object="confirmedComponents.columns",
                            detail=(
                                f"两份确认记录口径冲突且未消歧：{a['label']} 写明 {a_max_blanket} 个转原生柱，"
                                f"而 {b['label']} 仅点名 {b_cnt} 个候选句柄（{','.join(b['mentionedHandles'])}）"
                            ),
                        )
                    )
                elif b_max_blanket is not None and a_cnt is not None and b_max_blanket != a_cnt:
                    issues.append(
                        dict(
                            check="p0-component-confirmation-conflict",
                            object="confirmedComponents.columns",
                            detail=(
                                f"两份确认记录口径冲突且未消歧：{b['label']} 写明 {b_max_blanket} 个转原生柱，"
                                f"而 {a['label']} 仅点名 {a_cnt} 个候选句柄（{','.join(a['mentionedHandles'])}）"
                            ),
                        )
                    )
                elif (
                    a_max_blanket is not None
                    and b_max_blanket is not None
                    and a_max_blanket != b_max_blanket
                ):
                    issues.append(
                        dict(
                            check="p0-component-confirmation-conflict",
                            object="confirmedComponents.columns",
                            detail=(
                                f"两份确认记录转柱数量冲突且未消歧：{a['label']}({a_max_blanket}) vs {b['label']}({b_max_blanket})"
                            ),
                        )
                    )
                elif (
                    a["mentionedHandles"]
                    and b["mentionedHandles"]
                    and set(a["mentionedHandles"]) != set(b["mentionedHandles"])
                ):
                    issues.append(
                        dict(
                            check="p0-component-confirmation-conflict",
                            object="confirmedComponents.columns",
                            detail=(
                                f"两份确认记录点名柱句柄集合不一致且未消歧：{a['label']}({','.join(a['mentionedHandles'])}) "
                                f"vs {b['label']}({','.join(b['mentionedHandles'])})"
                            ),
                        )
                    )

    # Also check if a single active confirmation source asserts blanket convert N while disposition table converts M != N without conflictResolution
    convert_count = sum(1 for r in records if str(r.get("disposition") or "").strip() == "convert_to_native")
    if records and not resolution_valid:
        for claim in parsed_claims:
            if claim["fileName"] in superseded_names:
                continue
            for n in claim["blanketCounts"]:
                if n > convert_count:
                    issues.append(
                        dict(
                            check="p0-component-confirmation-conflict",
                            object="confirmedComponents.columns",
                            detail=(
                                f"确认文件 {claim['label']} 写明 {n} 个非原生柱转 TDbColumn，"
                                f"但逐柄处置表仅将 {convert_count} 个设为 convert_to_native 且未提供 conflictResolution 消歧说明"
                            ),
                        )
                    )

    return issues


def bind_planned_components(plan,rows,decisions,evidence):
    """Derive only documented source dispositions. Unknown candidates stay open."""
    cfg=evidence.get('confirmedComponents') or {}
    records=_normalize_records(cfg.get('columns'))
    count=len(records)
    seen={_norm_handle(r.get('sourceHandle')) for r in records}
    candidates=enumerate_source_column_candidates(rows)
    columns={c['handle']:c for c in plan.get('columnReplacements',[]) if c.get('retireSource')}
    groups={m['h']:g for g in plan.get('furnitureSets',[]) for m in g['members']}
    layers={m['h']:m['layer'] for m in plan.get('layers',[])}
    fixtures=set((decisions.get('semanticObjects') or {}).get('fixtures',[]))
    retired={r['h'] for r in plan.get('retire',[])}
    def nested_corner(a,b):
        return all(b[w]>a[w] and abs(abs(x-y)*2+a[w]-b[w])<.1
                   for x,y,w in zip(a['center'],b['center'],('width','deep')))
    for h,a in candidates.items():
        if h in seen:continue
        rec=dict(sourceHandle=h,disposition='exclude_non_column')
        if h in columns:
            c=columns[h]
            rec.update(disposition='convert_to_native',basis='原图轮廓及原生柱替换表 '+h,
                       center=c['center'],width=c['width'],deep=c['deep'])
        elif h in groups:
            g=groups[h]
            rec.update(basis='已登记家具组原成员 '+g['name'],memberOf=g['name'],useLayer=g['layer'])
        elif h in fixtures and layers.get(h)=='A-洁具、厨具':
            rec.update(basis='源图洁厨清单与逐件用途层一致',useLayer=layers[h])
        elif h in retired:
            owners=[k for k in columns if k in candidates and nested_corner(a,candidates[k])]
            if len(owners)!=1:continue
            rec.update(basis='已列退出的小轮廓与原生柱替换外框同角内含 '+owners[0],retiredInside=owners[0])
        else:continue
        records.append(rec)
    if len(records)>count:
        evidence.setdefault('confirmedComponents',{})['columns']=records


def check(
    originals: list[dict[str, Any]],
    model: list[dict[str, Any]],
    evidence: dict[str, Any],
    *,
    column_local_dims: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run P0-1 confirmed component reconciliation and return structured audit + issues + pendingItems."""
    issues: list[dict[str, Any]] = []
    pending_items: list[dict[str, Any]] = []

    evidence_dir_raw = evidence.get("_evidenceDirectory")
    evidence_dir = Path(evidence_dir_raw) if evidence_dir_raw else None

    comp_cfg = evidence.get("confirmedComponents")
    if comp_cfg is None:
        comp_cfg = {}
    if not isinstance(comp_cfg, dict):
        raise ValueError("p0-evidence.json 的 confirmedComponents 须为 JSON 对象")

    local_dims = list(column_local_dims if column_local_dims is not None else (evidence.get("_columnLocalDims") or ()))
    registered_handles = {
        _norm_handle(h)
        for h in (evidence.get("_registeredColumnCandidates") or ())
        if _norm_handle(h)
    }

    source_candidates = enumerate_source_column_candidates(originals, registered_handles=registered_handles)
    records = _normalize_records(comp_cfg.get("columns"))

    # Index final model objects and final native TDbColumns
    final_by_handle = {_norm_handle(r.get("handle")): r for r in model if _norm_handle(r.get("handle"))}
    final_columns: list[dict[str, Any]] = []
    for row in model:
        if row.get("type") != "TDbColumn":
            continue
        fh = _norm_handle(row.get("handle"))
        box = _row_box(row)
        if not fh or box is None:
            continue
        center, w, d = box
        final_columns.append(
            {
                "handle": fh,
                "layer": str(row.get("layer") or ""),
                "center": center,
                "width": w,
                "deep": d,
                "row": row,
            }
        )

    # Map each columnLocalDims entry to closest source candidate (if any) for crystal-clear diagnostics
    dim_candidate_handles: dict[str, dict[str, Any]] = {}
    for entry in local_dims:
        pt = entry.get("point")
        if not (isinstance(pt, (list, tuple)) and len(pt) >= 2):
            continue
        px, py = float(pt[0]), float(pt[1])
        loc = str(entry.get("location") or "")
        # Try matching candidate by proximity first, then by handle embedded in location
        best_h = None
        best_dist = DIM_MATCH_TOL_MM
        for h, cand in source_candidates.items():
            dist = math.hypot(cand["center"][0] - px, cand["center"][1] - py)
            if dist <= best_dist:
                best_dist = dist
                best_h = h
        if best_h is None:
            for tok in _HANDLE_RE.findall(loc.upper()):
                if tok in source_candidates:
                    best_h = tok
                    break
        if best_h:
            dim_candidate_handles[best_h] = entry

    # 1. Cross-confirmation conflict detection
    issues.extend(_scan_confirmation_conflicts(comp_cfg, records, source_candidates, evidence_dir))

    # 2. Validate per-handle coverage of source_candidates (prevents deleting table or omitting 1 handle)
    seen_source_handles: set[str] = set()
    deferred_handles: set[str] = set()
    deferred_centers: list[list[float]] = []

    for idx, rec in enumerate(records):
        sh = _norm_handle(rec.get("sourceHandle"))
        if sh:
            if sh in seen_source_handles:
                issues.append(
                    dict(
                        check="p0-component-duplicate-source-handle",
                        object=sh,
                        detail=f"confirmedComponents.columns 中重复登记源句柄 {sh}",
                    )
                )
            seen_source_handles.add(sh)

    missing_candidates = sorted(set(source_candidates.keys()) - seen_source_handles)
    for mh in missing_candidates:
        cand = source_candidates[mh]
        dim_hint = dim_candidate_handles.get(mh)
        extra = f"（且在 constructionDepth.columnLocalDims 中标注为 {dim_hint.get('location')}）" if dim_hint else ""
        issues.append(
            dict(
                check="p0-component-disposition-missing",
                object=mh,
                detail=(
                    f"源图柱候选句柄 {mh}（{cand['sourceType']}，层 {cand['sourceLayer']}，"
                    f"{cand['width']:.0f}x{cand['deep']:.0f} mm）未在 confirmedComponents.columns 中逐柄登记处置{extra}"
                ),
            )
        )

    # 3. Verify each disposition record with strict 1-to-1 injective final TDbColumn consumption
    used_final_handles: set[str] = set()
    final_owner: dict[str, str] = {}
    disposition_counts: dict[str, int] = {d: 0 for d in VALID_DISPOSITIONS}
    verified_bindings: list[dict[str, Any]] = []

    def _verify_record_doc(rec: dict[str, Any], label: str) -> bool:
        rf = rec.get("recordFile")
        rsha = str(rec.get("recordSHA256") or "").strip().upper()
        if not rf and not rsha:
            return True
        if not rf or not rsha:
            issues.append(
                dict(
                    check="p0-component-evidence-mismatch",
                    object=label,
                    detail=f"构件 {label} 的 recordFile 与 recordSHA256 须同时提供",
                )
            )
            return False
        p = _resolve_doc_path(str(rf), evidence_dir)
        if not p.is_file():
            issues.append(
                dict(
                    check="p0-component-evidence-mismatch",
                    object=label,
                    detail=f"构件 {label} 引用的确认文件不存在: {rf}",
                )
            )
            return False
        if _sha256_file(p) != rsha:
            issues.append(
                dict(
                    check="p0-component-evidence-mismatch",
                    object=label,
                    detail=f"构件 {label} 引用的确认文件 SHA-256 不符: {rf}",
                )
            )
            return False
        return True

    def _find_matching_final_columns(center: list[float], exp_w: float | None, exp_d: float | None) -> list[dict[str, Any]]:
        matches = []
        for fc in final_columns:
            dist = math.hypot(fc["center"][0] - center[0], fc["center"][1] - center[1])
            if dist <= POSITION_TOL_MM and _size_matches(fc["width"], fc["deep"], exp_w, exp_d):
                matches.append((dist, fc))
        matches.sort(key=lambda pair: pair[0])
        return [pair[1] for pair in matches]

    for idx, rec in enumerate(records):
        sh = _norm_handle(rec.get("sourceHandle"))
        rec_id = sh or _norm_handle(rec.get("finalHandle")) or str(rec.get("id") or f"column#{idx + 1}")
        disp = str(rec.get("disposition") or "").strip()
        basis = str(rec.get("basis") or "").strip()

        if disp not in VALID_DISPOSITIONS:
            issues.append(
                dict(
                    check="p0-component-invalid-disposition",
                    object=rec_id,
                    detail=f"无效的柱构件处置类型 '{disp}'，须为 {', '.join(VALID_DISPOSITIONS)}",
                )
            )
            continue

        disposition_counts[disp] += 1
        if not basis:
            issues.append(
                dict(
                    check="p0-component-basis-missing",
                    object=rec_id,
                    detail=f"构件 {rec_id}（{disp}）缺少书面采用依据 basis",
                )
            )

        doc_ok = _verify_record_doc(rec, rec_id)
        source_cand = source_candidates.get(sh) if sh else None
        expected_layer = str(rec.get("expectedLayer") or "A-COLUMN").strip()

        if disp in ("convert_to_native", "add_native", "keep_existing_native"):
            if disp in ("convert_to_native", "keep_existing_native") and not sh:
                issues.append(
                    dict(
                        check="p0-component-invalid-disposition",
                        object=rec_id,
                        detail=f"{disp} 记录缺少 sourceHandle",
                    )
                )
                continue
            raw_center = rec.get("center")
            if isinstance(raw_center, (list, tuple)) and len(raw_center) >= 2:
                target_center = [float(raw_center[0]), float(raw_center[1])]
            elif source_cand is not None:
                target_center = list(source_cand["center"])
            else:
                issues.append(
                    dict(
                        check="p0-component-geometry-missing",
                        object=rec_id,
                        detail=f"{disp} 构件 {rec_id} 缺少目标中心坐标 center 且源图中不存在对应候选句柄",
                    )
                )
                continue

            exp_w, exp_d = _extract_expected_size(rec, source_cand)
            matches = _find_matching_final_columns(target_center, exp_w, exp_d)

            # For keep_existing_native, also allow direct handle match if coordinates match
            if disp == "keep_existing_native" and not matches and sh in final_by_handle:
                fr = final_by_handle[sh]
                if fr.get("type") == "TDbColumn":
                    box = _row_box(fr)
                    if box is not None and math.hypot(box[0][0] - target_center[0], box[0][1] - target_center[1]) <= POSITION_TOL_MM:
                        matches = [{"handle": sh, "layer": str(fr.get("layer") or ""), "center": box[0], "width": box[1], "deep": box[2], "row": fr}]

            if not matches:
                cur_row = final_by_handle.get(sh) if sh else None
                cur_desc = (
                    f"终图原句柄 {sh} 仍为 {cur_row.get('type')}（图层 {cur_row.get('layer')}）"
                    if cur_row is not None
                    else "终图中该位置无原生 TDbColumn 对象"
                )
                issues.append(
                    dict(
                        check="p0-component-missing",
                        object=rec_id,
                        detail=(
                            f"已确认柱 {rec_id}（{disp}，目标位置 [{target_center[0]:.1f}, {target_center[1]:.1f}]，"
                            f"截面 {exp_w or 0:.0f}x{exp_d or 0:.0f} mm）未在终图独立重开中核销：{cur_desc}"
                        ),
                    )
                )
            else:
                # 1-to-1 injective assignment: prefer an unused match, reject if every matching final column is already bound
                chosen = next((m for m in matches if m["handle"] not in used_final_handles), None)
                if chosen is None:
                    reused = matches[0]["handle"]
                    prev_owner = final_owner.get(reused, "其他记录")
                    issues.append(
                        dict(
                            check="p0-component-duplicate-binding",
                            object=rec_id,
                            detail=(
                                f"构件记录 {rec_id} 与 {prev_owner} 共用同一根终图原生柱 {reused}，"
                                "违反一对一单射核销规则"
                            ),
                        )
                    )
                else:
                    fh = chosen["handle"]
                    used_final_handles.add(fh)
                    final_owner[fh] = rec_id
                    if expected_layer and chosen["layer"] != expected_layer:
                        issues.append(
                            dict(
                                check="p0-component-layer-mismatch",
                                object=rec_id,
                                detail=f"终图原生柱 {fh}（对应 {rec_id}）图层为 {chosen['layer']}，应为 {expected_layer}",
                            )
                        )
                    verified_bindings.append(
                        {
                            "recordId": rec_id,
                            "sourceHandle": sh or None,
                            "disposition": disp,
                            "finalHandle": fh,
                            "finalLayer": chosen["layer"],
                            "center": [round(chosen["center"][0], 3), round(chosen["center"][1], 3)],
                            "width": round(chosen["width"], 3),
                            "deep": round(chosen["deep"], 3),
                        }
                    )

            # Source polyline retirement check for convert_to_native (even if moved off A-COLUMN to A-建筑细线!)
            if disp == "convert_to_native" and sh:
                retained = final_by_handle.get(sh)
                if retained is not None and retained.get("type") != "TDbColumn":
                    issues.append(
                        dict(
                            check="p0-component-source-retained",
                            object=sh,
                            detail=(
                                f"已确认转柱的源句柄 {sh} 未从终图退场，仍以 {retained.get('type')} "
                                f"残留在图层 {retained.get('layer')}"
                            ),
                        )
                    )

        elif disp == "exclude_non_column":
            if not sh:
                issues.append(
                    dict(
                        check="p0-component-invalid-disposition",
                        object=rec_id,
                        detail="exclude_non_column 记录缺少 sourceHandle",
                    )
                )
                continue
            final_row = final_by_handle.get(sh)
            name=rec.get('memberOf')
            if rec.get('useLayer'):
                live=([r for r in model if r.get('blockName')==name and r.get('type')=='AcDbBlockReference']
                      if name else [final_row or {}])
                if (len(live)!=1 or live[0].get('layer')!=rec['useLayer'] or live[0].get('visibleForPlot') is False
                        or (name and final_row is not None)):
                    issues.append(dict(check='p0-component-use',object=sh,detail='源构件与重开块、用途层不一致'))
            owner=rec.get('retiredInside')
            if owner and (final_row is not None or not any(_norm_handle(r.get('sourceHandle'))==owner and
                          r.get('disposition')=='convert_to_native' for r in records)):
                issues.append(dict(check='p0-component-retirement',object=sh,detail='内轮廓未退出或缺关联原生柱转换'))
            if final_row is not None and str(final_row.get("layer") or "") == "A-COLUMN":
                issues.append(
                    dict(
                        check="p0-component-excluded-on-column-layer",
                        object=sh,
                        detail=f"排除为非柱对象的句柄 {sh} 不应保留在 A-COLUMN 图层",
                    )
                )
            if source_cand is not None:
                # Guard against accidentally converting an excluded furniture/sanitary polyline into an unowned TDbColumn
                cx, cy = source_cand["center"]
                accidental = [
                    fc for fc in final_columns
                    if fc["handle"] not in used_final_handles
                    and math.hypot(fc["center"][0] - cx, fc["center"][1] - cy) <= POSITION_TOL_MM
                    and _size_matches(fc["width"], fc["deep"], source_cand["width"], source_cand["deep"])
                ]
                if accidental:
                    issues.append(
                        dict(
                            check="p0-component-unexpected-conversion",
                            object=sh,
                            detail=f"排除为非柱对象的句柄 {sh} 所在位置出现了未登记的原生柱 {accidental[0]['handle']}",
                        )
                    )

        elif disp == "deferred_pending":
            if not sh:
                issues.append(
                    dict(
                        check="p0-component-invalid-disposition",
                        object=rec_id,
                        detail="deferred_pending 记录缺少 sourceHandle",
                    )
                )
                continue
            has_written_deferral = bool(doc_ok and rec.get("recordFile") and rec.get("recordSHA256") and basis)
            if not has_written_deferral:
                issues.append(
                    dict(
                        check="p0-component-deferral-unverified",
                        object=sh,
                        detail=f"构件 {sh} 登记为 deferred_pending 但缺少已校验指纹的书面缓办记录（recordFile + recordSHA256 + basis）",
                    )
                )
            else:
                deferred_handles.add(sh)
                if source_cand is not None:
                    deferred_centers.append(source_cand["center"])
                pending_items.append(
                    {
                        "floor": rec.get("floor"),
                        "room": str(rec.get("location") or f"结构柱候选 {sh}"),
                        "object": sh,
                        "code": "p06-deferred-component",
                        "reason": basis,
                        "recordFile": str(rec["recordFile"]),
                        "recordSHA256": str(rec["recordSHA256"]).upper(),
                    }
                )

    # 4. Independent columnLocalDims -> native TDbColumn cross-check (catches omitted columns even when confirmedComponents & columns are BOTH empty!)
    for entry in local_dims:
        pt = entry.get("point")
        if not (isinstance(pt, (list, tuple)) and len(pt) >= 2):
            continue
        px, py = float(pt[0]), float(pt[1])
        loc = str(entry.get("location") or f"[{px:.1f},{py:.1f}]")
        exp_w = float(entry["widthMM"]) if entry.get("widthMM") is not None else None
        exp_d = float(entry["depthMM"]) if entry.get("depthMM") is not None else None

        # Match handle for accurate diagnostic reporting
        matched_h = None
        for h, cand in source_candidates.items():
            if math.hypot(cand["center"][0] - px, cand["center"][1] - py) <= DIM_MATCH_TOL_MM:
                matched_h = h
                break
        if matched_h is None:
            for tok in _HANDLE_RE.findall(loc.upper()):
                if tok in final_by_handle or tok in source_candidates:
                    matched_h = tok
                    break

        if matched_h in deferred_handles or any(math.hypot(dc[0] - px, dc[1] - py) <= DIM_MATCH_TOL_MM for dc in deferred_centers):
            continue

        has_native_col = any(
            math.hypot(fc["center"][0] - px, fc["center"][1] - py) <= DIM_MATCH_TOL_MM
            and _size_matches(fc["width"], fc["deep"], exp_w, exp_d, tol=5.0)
            for fc in final_columns
        )
        if not has_native_col:
            cur_row = final_by_handle.get(matched_h) if matched_h else None
            cur_info = (
                f"当前句柄 {matched_h} 实际为 {cur_row.get('type')}（图层 {cur_row.get('layer')}）"
                if cur_row is not None
                else "终图该坐标未检出天正原生 TDbColumn"
            )
            issues.append(
                dict(
                    check="column-dim-without-native-column",
                    object=matched_h or loc,
                    detail=f"施工图局部柱尺寸标注 {loc}（[{px:.1f}, {py:.1f}]）缺少对应的原生 TDbColumn：{cur_info}",
                )
            )

    return {
        "verified": not issues,
        "sourceCandidateCount": len(source_candidates),
        "sourceCandidateHandles": sorted(source_candidates.keys()),
        "dispositionCounts": disposition_counts,
        "verifiedBindings": verified_bindings,
        "missingCandidateHandles": missing_candidates,
        "pendingItems": pending_items,
        "issues": issues,
    }
