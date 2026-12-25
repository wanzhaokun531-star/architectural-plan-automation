"""Reconcile confirmed kitchen outlets, installed PD2 leaders and heater coverage."""

from collections import Counter
from math import dist
from pathlib import Path
import re

from shapely.geometry import Point, Polygon

from p0_holes import PAIR_TOLERANCE_MM, _in_region, _installed_symbols, _xy


def _reservation(item, region, evidence):
    from p0_evidence_verifier import _norm_heading, approved_document_cache, verify_document_reference

    location = evidence.get("_evidenceDirectory")
    name = str(region.get("id") or "").strip()
    quote = str(item.get("quote") or "")
    if (
        not location
        or not name
        or item.get("basis") != "user-confirmed"
        or not all(str(item.get(k) or "").strip() for k in ("recordFile", "section"))
        or not re.fullmatch(r"[0-9a-fA-F]{64}", str(item.get("recordSHA256") or "").strip())
        or not quote.strip()
    ):
        raise ValueError(f"{name} PD2 预留孔须有明确的分区确认原文及文件指纹")
    folder = Path(location)
    cache = approved_document_cache(evidence, folder)
    errors = verify_document_reference(
        item,
        evidence_dir=folder,
        object_label=name,
        category="PD2 预留孔",
        cache=cache,
    )
    if errors:
        raise ValueError("；".join(e["detail"] for e in errors))

    doc = cache.load((folder / item["recordFile"]).resolve())
    sections = [s for s in doc["sections"] if s["normHeading"] == _norm_heading(item["section"])]
    if len(sections) != 1:
        raise ValueError(f"{name} PD2 预留确认章节不唯一")
    _confirmed_reservation(sections[0]["body"], item, region, evidence)
    # A second section cannot silently override an explicit, keyed decision.
    for section in doc["sections"]:
        if section is not sections[0]:
            records = [
                line for line in section["body"].splitlines() if re.match(r"^[-*\s]*PD2\s*\|", line, re.I)
            ]
            if records:
                _confirmed_reservation("\n".join(records), item, region, evidence, require_citation=False)


def _confirmed_reservation(body, item, region, evidence, *, require_citation=True):
    """Resolve a complete decision, never a favourable substring of an amendment."""
    from plan_physical_checks import _floor

    name = re.sub(r"\s+", "", str(region["id"]))
    floor = _floor(region.get("floor"))
    point = _xy(item["point"])
    if not floor or (item.get("floor") is not None and _floor(item["floor"]) != floor):
        raise ValueError(f"{name} PD2 预留楼层不符")
    repeated = (
        sum(
            re.sub(r"\s+", "", str(r.get("id"))).casefold() == name.casefold()
            for r in evidence["holeRegions"]
        )
        > 1
    )
    subject = re.escape(name)
    number = r"-?\d+(?:\.\d+)?"
    record = re.compile(rf"PD2\|([^|]+)\|([^|]+)\|({number})\|({number})\|([^|]+)", re.I)
    # Older signed records have no explicit floor. Only an unambiguous region
    # can supply it, and only a single outlet may inherit its coordinates.
    legacy = re.compile(
        rf"(?:确认[:：]?)?{subject}(?:的|确认|[:：])?PD2"
        rf"(?:[（(]({number})[,，]({number})[）)])?(?:确认|[:：])?(.+)",
        re.I,
    )
    reserve = re.compile(r"(?:(?:仅|只)预留(?:孔位|孔)?(?:[，,]不(?:安装|设)热水器)?|不(?:安装|设)热水器)")
    citation = re.sub(r"\s+", "", item["quote"].strip().rstrip("。；;"))
    accepted = False
    for raw in re.split(r"[。；;\n]", body):
        line = re.sub(r"\s+", "", raw.strip().lstrip("-* "))
        if not line:
            continue
        if m := record.fullmatch(line):
            if _floor(m[1]) != floor or m[2].casefold() != name.casefold():
                continue
            xy = float(m[3]), float(m[4])
            state = m[5]
        elif m := legacy.fullmatch(line):
            if repeated or (m[1] is None and region["expected"]["PD2"] != 1):
                raise ValueError(f"{name} PD2 预留须明确楼层和孔位")
            xy = (float(m[1]), float(m[2])) if m[1] else point
            state = "reserved" if reserve.fullmatch(m[3]) else "unresolved"
        else:
            # Unknown statements about this target (including anaphoric
            # amendments) are not valid decision states.
            related = re.search(rf"(?<![A-Za-z0-9]){subject}(?![A-Za-z0-9])", raw, re.I)
            if (
                line.upper().startswith("PD2")
                or re.match(r"上述|以上|前述|该决定|本条|此条|原决定|该预留", line)
                or (related and re.search("PD2|热水器|预留", line, re.I))
            ):
                raise ValueError(f"{name} PD2 预留确认存在未解析的变更")
            continue
        if dist(xy, point) > PAIR_TOLERANCE_MM:
            continue
        if state != "reserved":
            raise ValueError(f"{name} PD2 预留确认存在冲突或状态未核定")
        accepted |= line == citation
    if require_citation and not accepted:
        raise ValueError(f"{name} PD2 预留须引用同楼层同分区同孔位的完整有效决定")


def active_pd2(depth):
    return [
        h
        for h in depth.get("kitchenBathHoles") or ()
        if str(h.get("code", "")).strip().upper() == "PD2" and not h.get("pending")
    ]


def required_outlets(depth, evidence=None, *, rows=None):
    """Resolve equipment PD2 outlets and retain PD3 stations for cooker identification."""
    from plan_physical_checks import _floor

    holes = list(depth.get("kitchenBathHoles") or ())
    pd2 = active_pd2(depth)
    if any(_xy(h.get("point")) is None for h in pd2):
        raise ValueError("PD2 缺少有效定位点")
    regions = (evidence or {}).get("holeRegions") or []
    reserved = set()
    assigned = set()
    kitchens = {}
    for region in regions:
        expected = (region.get("expected") or {}).get("PD2", 0)
        if (
            not expected
            and not region.get("pd2Reservations")
            and region.get("expectedWaterHeaters") is None
        ):
            continue
        name = region.get("id")
        if not region.get("polygon") or type(expected) is not int or expected < 0:
            raise ValueError(f"{name} PD2 核定区域或数量无效")
        local = [
            i
            for i, h in enumerate(pd2)
            if _floor(h.get("floor")) == _floor(region.get("floor")) and _in_region(region, h["point"][:2])
        ]
        if len(local) != expected or assigned.intersection(local):
            raise ValueError(f"{name} PD2 孔位未逐个匹配核定区域，要求 {expected}，匹配 {len(local)}")
        assigned.update(local)
        if local:
            shape = Polygon(region["polygon"], region.get("interiors") or [])
            if shape.is_empty or not shape.is_valid or shape.area <= 0:
                raise ValueError(f"{name} PD2 厨房边界无效")
            kitchens.update((idx, shape) for idx in local)
        for item in region.get("pd2Reservations") or ():
            point = _xy(item.get("point")) if isinstance(item, dict) else None
            hits = [i for i in local if point and dist(point, pd2[i]["point"][:2]) <= PAIR_TOLERANCE_MM]
            if len(hits) != 1 or hits[0] in reserved:
                raise ValueError(f"{name} PD2 预留孔未唯一匹配")
            # Compare the signed coordinates directly to the outlet. An intermediate
            # reservation point must not double the pairing tolerance.
            _reservation(dict(item, point=pd2[hits[0]]["point"]), region, evidence)
            reserved.add(hits[0])
        confirmed = region.get("expectedWaterHeaters")
        if confirmed is not None and (
            type(confirmed) is not int or confirmed != len(set(local) - reserved)
        ):
            raise ValueError(f"{name} 核定热水器台数与 PD2 用途不符")
    if regions and len(assigned) != len(pd2):
        raise ValueError("PD2 未归属独立核定分区")
    if rows is not None:
        _, labels = _installed_symbols(rows, [])
        actual = [x for x in labels if x["code"] == "PD2"]
        seen = set()
        for label in actual:
            matches = [
                i
                for i, h in enumerate(pd2)
                if label["p"]
                and (label["floor"] is None or _floor(label["floor"]) == _floor(h.get("floor")))
                and dist(label["p"], h["point"][:2]) <= PAIR_TOLERANCE_MM
            ]
            if len(matches) != 1 or matches[0] in seen:
                raise ValueError("实装 PD2 引注未唯一对应依据 " + label["handle"])
            seen.add(matches[0])
        if len(seen) != len(pd2):
            raise ValueError("终图缺少已核定 PD2 引注")
    # Keep the confirmed polygon attached to its particular outlet in memory.
    needed = [dict(h, _kitchen=kitchens.get(i)) for i, h in enumerate(pd2) if i not in reserved]
    units = depth.get("waterHeaters") or []
    if Counter(_floor(h.get("floor")) for h in needed) != Counter(
        _floor(u.get("floor")) for u in units
    ) or (depth.get("requireKitchenWaterHeater") and not units):
        raise ValueError(
            f"PD2 与热水器逐层核销不符，请检查漏项或重复占用，应检 {len(needed)} 台，登记 {len(units)} 台"
        )
    if rows is not None:
        _check_installed_count(rows, units)
    return needed + [h for h in holes if str(h.get("code", "")).strip().upper() == "PD3"]


def _check_installed_count(rows, units):
    """Reverse census. A frame alone can be unrelated electrical equipment."""
    from p0_holes import _box
    from shapely.geometry import box

    layers = {"A-电气专业设备"} | {u.get("layer") for u in units if u.get("layer")}
    texts = {"J-PM-厨卫"} | {u.get("textLayer") for u in units if u.get("textLayer")}
    frames, letters = [], []
    for row in rows:
        if row.get("visibleForPlot") is not True or str(row.get("space", "")).lower() in (
            "paper",
            "paperspace",
        ):
            continue
        if row.get("layer") in layers and row.get("closed") and (bounds := _box(row)):
            frames.append((row, box(*bounds[0], *bounds[1])))
        if row.get("layer") in texts:
            for part in row.get("parts") or ():
                if (
                    part.get("value") == "R"
                    and part.get("visibleForPlot") is True
                    and (bounds := _box(part) or _box(row))
                ):
                    letters.append(box(*bounds[0], *bounds[1]))
    installed = [str(r.get("handle")) for r, g in frames if any(g.covers(letter) for letter in letters)]
    if len(installed) > len(units):
        raise ValueError("终图存在未登记热水器外框与 R 字组合 " + ", ".join(installed))


def check_heaters(rows, depth, evidence, add_issue):
    from plan_physical_checks import verify_corner

    try:
        outlets = required_outlets(depth, evidence, rows=rows)
    except ValueError as error:
        add_issue("water-heater-coverage", "PD2", str(error))
        outlets = depth.get("kitchenBathHoles", [])
    pairs, footprints, used = [], [], set()
    for wh in depth.get("waterHeaters") or ():
        mismatch = verify_corner(rows, wh, outlets, used=used, footprints=footprints, matches=pairs)
        if mismatch:
            add_issue("water-heater-face", str(wh.get("wallHandle") or wh.get("floor")), mismatch)
    return pairs


def stove_obstacles(rows, holes):
    """Use a visible cooker perimeter, never the whole enclosing countertop when burners are known."""
    from p1_kitchens import kitchen_clue, _visible_parts
    from plan_physical_checks import _floor, component_profiles

    for row in rows:
        if row.get("type") != "AcDbBlockReference" or row.get("visibleForPlot") is False:
            continue
        # Earlier native readbacks store the insert's visibility on the row.
        geom = row.get("geometry") or {}
        if row.get("isDynamicBlock") and "visibleForPlot" not in geom and row.get("visibleForPlot") is True:
            row = dict(row, geometry=dict(geom, visibleForPlot=True))
        clue = kitchen_clue(row)
        # Original furniture blocks may move to the kitchen layer during generation.
        # Require a second signal (PD3 on the same station) before using this fallback.
        if not clue and "家具" in str(row.get("layer", "")):
            clue = kitchen_clue(dict(row, layer="A-洁具、厨具"))
            if not (
                clue
                and clue[0] == "stove"
                and clue[1]
                and any(
                    str(h.get("code", "")).strip().upper() == "PD3"
                    and not h.get("pending")
                    and (
                        row.get("floor") is None
                        or h.get("floor") is None
                        or _floor(row["floor"]) == _floor(h["floor"])
                    )
                    and _xy(h.get("point"))
                    and min(abs(a - b) for a, b in zip(clue[1], h["point"])) <= PAIR_TOLERANCE_MM
                    for h in holes
                )
            ):
                continue
        if not clue or clue[0] != "stove":
            continue
        parts = list(_visible_parts(row.get("geometry") or {}))
        centers = Counter(
            tuple(round(v, 2) for v in pt)
            for part in parts
            if part.get("type") == "AcDbCircle" and (pt := _xy(part.get("center")))
        )
        burners = [Point(pt) for pt, count in centers.items() if count >= 2]
        outlines = []
        for part in parts:
            if not part.get("closed") or not part.get("vertices"):
                continue
            # Use the same signed bulges and tolerance as column/decorative profiles.
            # Burner circles identify the appliance, not its outer enclosure.
            for shape in component_profiles(dict(geometry=part, handle=row.get("handle"))):
                if all(shape.covers(p) for p in burners):
                    outlines.append(shape)
        if burners and outlines:
            outlines = [min(outlines, key=lambda g: g.area)]
        if not outlines:
            from p0_holes import _box
            from shapely.geometry import box

            bounds = _box(row)
            if not bounds:
                raise ValueError("灶具缺少可核对的占位范围 " + str(row.get("handle")))
            outlines = [box(*bounds[0], *bounds[1])]
        for shape in outlines:
            yield row.get("handle"), shape
