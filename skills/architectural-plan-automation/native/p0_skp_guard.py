"""A7 SKP 2% envelope admission guard and 4-category roof projection geometric binding."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from shapely.geometry import LineString, Point
from shapely.ops import unary_union


ROOF_PROJECTION_CATEGORIES = (
    "主屋面",
    "偏屋低屋面",
    "栏顶/女儿墙",
    "下层可见投影",
)
DEFAULT_SKP_MAX_DEVIATION_PCT = 2.0
DEFAULT_ROOF_EAVE_SHIFT_TOL_MM = 50.0

_ROOF_LAYER_TOKENS = ("屋面", "屋顶", "A-屋顶", "ROOF", "栏杆", "女儿墙", "檐", "分水", "A-建筑细线", "A-室外构件", "A-WALL")


def parse_skp_envelope_report(report_path: Path | str) -> dict[str, Any]:
    """Parse a JSON or Markdown DWG<->SKP envelope comparison report (e.g., dwg_skp_report.md)."""
    p = Path(report_path)
    if not p.is_file():
        raise FileNotFoundError(f"SKP envelope report not found: {p}")
    raw = p.read_text("utf-8-sig", errors="replace")
    if p.suffix.lower() == ".json":
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("SKP JSON report must be an object")
        return data

    # Markdown parser matching dwg_skp_report.md format:
    # - 尺度偏差: X=`2.635%`, Y=`4.003%`
    mx = re.search(r'X\s*=\s*`?([+-]?[0-9]+(?:\.[0-9]+)?)%`?', raw, re.I)
    my = re.search(r'Y\s*=\s*`?([+-]?[0-9]+(?:\.[0-9]+)?)%`?', raw, re.I)
    x_pct = float(mx.group(1)) if mx else None
    y_pct = float(my.group(1)) if my else None
    same_floor = True
    if re.search(r'跨层取样|楼层不一致|不可比|incomparable', raw, re.I):
        same_floor = False
    return {
        "reportFile": str(p),
        "xDeviationPct": x_pct,
        "yDeviationPct": y_pct,
        "maxDeviationPct": max(abs(v) for v in (x_pct, y_pct) if v is not None) if (x_pct is not None or y_pct is not None) else None,
        "sameFloorComparable": same_floor,
    }


def check_skp_envelope_admission(
    skp_config: dict[str, Any] | None,
    *,
    openings_evidence: dict[str, Any] | None = None,
    base_dir: Path | str | None = None,
    source_sha: str | None = None,
    require_report: bool = False,
    document_cache=None,
    max_deviation_pct: float = DEFAULT_SKP_MAX_DEVIATION_PCT,
) -> dict[str, Any]:
    """Enforce the 2% same-floor/same-location SKP envelope threshold before allowing automatic opening overwrites."""
    issues = []
    config = skp_config if isinstance(skp_config, dict) else {}
    entries = (openings_evidence or {}).get("dimensions") or {}
    auto_handles = set()
    manual_checked = False
    for handle, item in entries.items():
        if not isinstance(item, dict):
            continue
        uses_skp = str(item.get("basis", "")).lower() in ("skp", "skp-auto", "skp-measured")
        if not uses_skp and item.get("basis") != "source-dwg":
            uses_skp = "skp" in str(item.get("source", "")).lower()
        if not uses_skp:
            continue
        if item.get("manualConfirmed") is True:
            manual_checked = True
            from p0_evidence_verifier import verify_document_reference
            issues.extend(verify_document_reference(
                item, evidence_dir=Path(base_dir) if base_dir else None, object_label=str(handle),
                category="洞口逐樘人工确认", require_handle_mention=str(handle), cache=document_cache))
        else:
            auto_handles.add(str(handle).upper())
    automatic = bool(auto_handles or config.get("autoApplyToOpenings"))
    required = automatic or require_report or bool(config.get("modelFile"))
    if not config and not required:
        return {"verified": not issues, "checked": manual_checked, "issues": issues, "metrics": {}}

    def issue(code, detail):
        issues.append(dict(check=code, object="skpEnvelope", detail=detail))

    def bound_file(file, sha):
        if not file or not sha:
            return False
        path = (Path(base_dir or ".") / file).resolve()
        if not path.is_file():
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest().upper() == str(sha).upper()

    metrics = {}
    report = config.get("reportFile") or config.get("path")
    if report:
        path = (Path(base_dir or ".") / report).resolve()
        try:
            metrics = parse_skp_envelope_report(path)
        except (OSError, ValueError) as exc:
            issue("skp-report-missing", f"SKP 包络比对报告不可读取：{exc}")
    elif required:
        issue("skp-report-missing", "采用 SKP 的洞口或屋面缺少项目测量报告。")

    if required and not metrics:
        if not any(i["check"] == "skp-report-missing" for i in issues):
            issue("skp-report-missing", "缺少可核验的项目测量数据。")
        if config.get("sameFloorComparable") is False or config.get("sameLocationComparable") is False:
            issue("skp-sampling-incomparable", "输入已明确记载取样不可比。")
        return dict(verified=False, checked=True, issues=issues, metrics={}, comparable=False, exceedsThreshold=False)
    if required:
        if not source_sha or str(metrics.get("sourceSHA256", "")).upper() != str(source_sha).upper():
            issue("skp-source-unbound", "测量报告未绑定当前原图 SHA-256。")
        if not bound_file(report, config.get("reportSHA256")):
            issue("skp-source-unbound", "本次采用记录没有锁定实际测量报告 SHA-256。")
        model = config.get("modelFile") or metrics.get("modelFile")
        model_path = (Path(base_dir or ".") / model) if model else None
        if not model_path or model_path.suffix.lower() != ".skp" or not bound_file(model, metrics.get("modelSHA256")):
            issue("skp-source-unbound", "报告中的模型 SHA-256 与本次采用的 SKP 文件不符。")

    # Configuration may declare intent. Only independently frozen report measurements can authorize it.
    x, y = metrics.get("xDeviationPct"), metrics.get("yDeviationPct")
    valid = all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))
    maximum = max(abs(x), abs(y)) if valid else None
    if required and not valid:
        issue("skp-metrics-incomplete", "缺少可信、有限的 X/Y 双向包络偏差。")
    comparable = metrics.get("sameFloorComparable") is True and metrics.get("sameLocationComparable") is True
    if automatic and (not comparable or config.get("sameFloorComparable") is False or config.get("sameLocationComparable") is False):
        issue("skp-sampling-incomparable", "须由报告确认同层、同部位包络可比。")
    exceeds = maximum is not None and maximum > max_deviation_pct + 1e-9
    if automatic and exceeds:
        issue("skp-envelope-exceeds-threshold", f"包络最大绝对偏差 {maximum:g}% 超过 {max_deviation_pct:g}%。")
    allowed = metrics.get("openingHandles")
    scoped = {str(h).upper() for h in allowed} if isinstance(allowed, list) else set()
    if automatic and (not auto_handles or not auto_handles <= scoped):
        issue("skp-adoption-unscoped", "SKP 自动采用须按实际洞口在测量报告逐樘列明。")
    measurements = metrics.get("openingMeasurements") or {}
    for handle in sorted(auto_handles & scoped):
        adopted = next((v for k, v in entries.items() if str(k).upper() == handle), {})
        row = measurements.get(handle) if isinstance(measurements, dict) else None
        values = {k: v for k, v in adopted.items() if k in
                  ("openingWidth", "openingHeight", "cornerWidth1", "cornerWidth2", "openingWinSill", "openingDoorSill")}
        if not isinstance(row, dict) or not values or any(
            type(value) not in (float, int) or not math.isfinite(value)
            or type(row.get(key)) not in (float, int) or not math.isfinite(row[key])
            or not math.isclose(row[key], value, rel_tol=0, abs_tol=0.5)
            for key, value in values.items()
        ):
            issues.append(dict(check="skp-opening-measurement-unbound", object=handle,
                               detail="逐樘采用值未与报告中的洞口实测量核符。"))
    metrics.update(maxDeviationPct=maximum, thresholdPct=max_deviation_pct)
    return dict(verified=not issues, checked=True, issues=issues, metrics=metrics,
                comparable=comparable, exceedsThreshold=exceeds)


def project_skp_candidates(source):
    """Input models requiring a project disposition; shared directories may contain unrelated models."""
    source = Path(source).resolve()
    if not source.is_file():
        return []
    siblings = sorted(source.parent.glob("*.skp"))
    if not siblings:
        return []
    dedicated = (source.parent.name.casefold() in {"source", "sources", "原图", "原图快照", "源文件"}
                 and len(list(source.parent.glob("*.dwg"))) == 1)
    tokens = re.findall(r"[\u3400-\u9fff]{4,}", source.stem)
    return [model for model in siblings if dedicated or model.stem.casefold() == source.stem.casefold()
            or any(token in model.stem for token in tokens)]


def check_project_skp_sources(source, evidence, depth, basis_dir):
    """Resolve SKP applicability for this DWG; a neighbouring unrelated file is not a design source."""
    from plan_runtime_identity import digest
    from p0_evidence_verifier import approved_document_cache, verify_document_reference

    siblings = project_skp_candidates(source)
    if not siblings:
        return []
    ev_dir = Path(evidence.get("_evidenceDirectory") or basis_dir)
    registrations = [
        (evidence.get("skpEnvelopeReport") or {}, ev_dir),
        (depth.get("skpReference") or {}, Path(basis_dir)),
    ]
    frozen = {(base / item["modelFile"]).resolve() for item, base in registrations if item.get("modelFile")}
    decisions = {str(d.get("modelSHA256") or "").upper(): d for d in evidence.get("skpSourceDecisions") or ()
                 if isinstance(d, dict)}
    cache = approved_document_cache(evidence, ev_dir)
    issues = []
    for model in siblings:
        sha = digest(model)
        if model.resolve() in frozen:
            for cfg, base in registrations:
                if cfg.get("modelFile") and (base / cfg["modelFile"]).resolve() == model.resolve():
                    if cfg.get("reportFile") and cfg.get("reportSHA256"):
                        break
            else:
                issues.append(dict(check="skp-source-unbound", object=model.name, detail="已登记模型未绑定本项目测量报告。"))
            continue
        decision = decisions.get(sha)
        if decision and decision.get("use") == "excluded" and decision.get("reason") and decision.get("quote") and decision.get("recordSHA256"):
            problems = verify_document_reference(decision, evidence_dir=ev_dir, object_label=model.name, cache=cache)
            statement = decision["quote"]
            excludes = re.search(r"排除|不采用|不适用|不作为|不参与|仅供参考|exclude|not adopted", statement, re.I)
            if not problems and model.name in statement and excludes:
                continue
        issues.append(dict(check="skp-source-unresolved", object=model.name,
                           detail="原图输入中检测到可能相关的 SKP，须绑定采用报告，或用含文件名的书面记录排除该模型。"))
    return issues


def _extract_model_roof_lines(model_rows: list[dict[str, Any]]) -> list[LineString]:
    lines: list[LineString] = []
    for row in model_rows or ():
        if row.get("visibleForPlot") is False:
            continue
        layer = str(row.get("layer") or "").upper()
        rtype = str(row.get("type") or "")
        if rtype != "TDbSlopeRoof" and not any(tok in layer for tok in _ROOF_LAYER_TOKENS):
            continue
        verts = row.get("vertices") or ()
        if len(verts) >= 2:
            pts = [(float(v[0]), float(v[1])) for v in verts if isinstance(v, (list, tuple)) and len(v) >= 2]
            if len(pts) >= 2:
                closed = bool(row.get("closed"))
                segs = zip(pts, pts[1:]) if not closed else [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
                for a, b in segs:
                    if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-3:
                        lines.append(LineString([a, b]))
        for part in row.get("parts") or ():
            if isinstance(part, dict) and part.get("kind") == "line" and part.get("a") and part.get("b"):
                a = (float(part["a"][0]), float(part["a"][1]))
                b = (float(part["b"][0]), float(part["b"][1]))
                if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-3:
                    lines.append(LineString([a, b]))
    return lines


def check_roof_projection_geometry(
    roof_spec: dict[str, Any] | None,
    model_rows: list[dict[str, Any]],
    *,
    max_eave_shift_mm: float = DEFAULT_ROOF_EAVE_SHIFT_TOL_MM,
) -> dict[str, Any]:
    """Bind the 4 SU roof top-projection categories to reference model eave lines and actual output CAD geometry."""
    issues: list[dict[str, Any]] = []
    if not isinstance(roof_spec, dict) or not roof_spec.get("hasSuModel"):
        return {"verified": True, "checked": False, "issues": [], "categoryResults": {}}

    checked_cats = set(roof_spec.get("checkedCategories") or ())
    not_applicable = {
        (item.get("category") if isinstance(item, dict) else str(item)): (
            item.get("reason", "") if isinstance(item, dict) else ""
        )
        for item in (roof_spec.get("notApplicable") or ())
    }
    for cat in ROOF_PROJECTION_CATEGORIES:
        if cat not in checked_cats and cat not in not_applicable:
            issues.append(dict(
                check="roof-projection-category-missing",
                object=cat,
                detail=f"屋顶 SU 顶视正投影核对遗漏必核类别「{cat}」（须核对或在 notApplicable 中说明依据）",
            ))

    cat_geoms = roof_spec.get("categoryGeometries") or {}
    if not isinstance(cat_geoms, dict):
        cat_geoms = {}
    for cat in ROOF_PROJECTION_CATEGORIES:
        if cat in not_applicable and (cat in checked_cats or not str(not_applicable[cat]).strip()):
            issues.append(dict(check="roof-projection-category-invalid", object=cat, detail="类别冲突或缺少不适用理由"))
        if cat in checked_cats and not isinstance(cat_geoms.get(cat), dict):
            issues.append(dict(check="roof-projection-geometry-missing", object=cat, detail="已采用类别缺少参考几何"))

    cat_results: dict[str, Any] = {}

    for cat, spec_entry in sorted(cat_geoms.items()):
        if cat in not_applicable:
            continue
        if not isinstance(spec_entry, dict):
            continue
        ref_lines = list(spec_entry.get("referenceEaveLines") or ())
        for poly in spec_entry.get("referencePolygons") or ():
            if isinstance(poly, (list, tuple)) and len(poly) >= 3:
                for i in range(len(poly)):
                    ref_lines.append([poly[i], poly[(i + 1) % len(poly)]])
        tol = spec_entry.get("maxShiftMM", max_eave_shift_mm)
        if type(tol) not in (int, float) or not math.isfinite(tol) or not 0 <= tol <= max_eave_shift_mm:
            issues.append(dict(check="roof-projection-geometry-invalid", object=cat, detail="参考容差无效或超过规定上限"))
            continue
        target_handles = {str(h).upper() for h in spec_entry.get("targetHandles") or ()}
        target_rows = [r for r in model_rows if str(r.get("handle", "")).upper() in target_handles] if target_handles else model_rows
        lines = _extract_model_roof_lines(target_rows)
        actual_union = unary_union(lines) if lines else None
        coverage = actual_union.buffer(tol) if lines and tol else actual_union
        valid_segments = 0
        category_passed = True
        max_measured_shift = 0.0
        for idx, seg in enumerate(ref_lines):
            if not (isinstance(seg, (list, tuple)) and len(seg) == 2):
                continue
            if not all(isinstance(pt, (list, tuple)) and len(pt) >= 2
                       and all(type(v) in (int, float) and math.isfinite(v) for v in pt[:2]) for pt in seg):
                continue
            p0 = (float(seg[0][0]), float(seg[0][1]))
            p1 = (float(seg[1][0]), float(seg[1][1]))
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= 1e-3:
                continue
            valid_segments += 1
            sample_pts = [
                Point(p0),
                Point(((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5)),
                Point(p1),
            ]
            if actual_union is None or actual_union.is_empty:
                shift = float("inf")
            else:
                shift = max(actual_union.distance(pt) for pt in sample_pts)
            max_measured_shift = max(max_measured_shift, shift)
            if coverage is None or not coverage.covers(LineString([p0, p1])):
                category_passed = False
                shift_str = "无穷大（无输出几何）" if not math.isfinite(shift) else f"{shift:.1f} mm"
                issues.append(dict(
                    check="roof-projection-eave-shifted",
                    object=f"{cat}#{idx}",
                    detail=(
                        f"屋顶正投影「{cat}」第 {idx} 条参考檐线与成图实际输出几何偏移 {shift_str}，"
                        f"完整参考线未被输出几何的 {tol:g} mm 容差区覆盖"
                    ),
                ))
        if not valid_segments:
            issues.append(dict(check="roof-projection-geometry-missing", object=cat, detail="没有可测量的参考几何"))
        cat_results[cat] = {
            "referenceSegmentCount": valid_segments,
            "maxShiftMM": round(max_measured_shift, 2) if math.isfinite(max_measured_shift) else None,
            "toleranceMM": tol,
            "passed": bool(valid_segments) and category_passed,
        }

    return {
        "verified": not issues,
        "checked": True,
        "issues": issues,
        "categoryResults": cat_results,
    }
