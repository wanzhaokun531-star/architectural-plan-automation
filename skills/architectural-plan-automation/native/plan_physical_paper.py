"""Paper-space evidence for perimeter dimension witnesses and heater symbols."""

from collections import defaultdict
import json
from math import isfinite
from pathlib import Path

import pymupdf
from shapely.geometry import LineString
from shapely.ops import unary_union

from plotted_caption_heights import MM_PER_POINT, box_points, project_shape, _paper_points, _viewport_clip


def _normalise(chain, rows):
    """Resolve old station lists against the actual native chain, never guessed offsets."""
    from plan_drawing_scope import dimension_matches

    if "stations" not in chain:
        if len(chain.get("points") or []) < 2:
            raise ValueError("外围尺寸缺少测站 " + str(chain.get("key")))
        if chain.get("offset") is not None:
            return chain
    matches = [r for r in rows if r.get("type") == "TDbDimension2" and dimension_matches(r, chain)]
    if len(matches) != 1:
        raise ValueError("旧尺寸依据须匹配唯一原生尺寸链 " + str(chain.get("key")))
    grips = matches[0]["grips"]
    count = len(chain.get("stations") or chain.get("points"))
    pts = grips[2 : 2 + count]
    j = 0 if abs(pts[-1][0] - pts[0][0]) > abs(pts[-1][1] - pts[0][1]) else 1
    sign = (1 if j == 0 else -1) * (1 if pts[-1][j] > pts[0][j] else -1)
    return dict(chain, points=pts, offset=(grips[0][1 - j] - pts[0][1 - j]) * sign)


def reconcile_witnesses(report, rows, chains):
    """Join original-scope panel inventories to reopened handles and declared stations."""
    from plan_drawing_scope import dimension_matches
    from plan_physical_checks import BASELINES

    if report is None:
        raise ValueError("未完成原图独立外围核验")
    expected = {}
    for panel in report.get("panels", [{"result": report}]):
        for side in panel["result"]["sides"].values():
            for entry in side["paperChains"]:
                handle = entry["handle"]
                if not handle or handle in expected:
                    raise ValueError("外围链句柄缺失或跨侧重复 " + str(handle))
                expected[handle] = entry
    if not expected:
        raise ValueError("原图独立外围清单为空")
    native = [r for r in rows if r.get("type") == "TDbDimension2"]
    result = []
    for chain in chains:
        role = chain.get("role")
        if role not in BASELINES:
            continue
        matches = [r for r in native if dimension_matches(r, chain)]
        if len(matches) != 1:
            raise ValueError("外围依据无法匹配唯一原生链 " + str(chain.get("key")))
        row = matches[0]
        item = expected.pop(row["handle"], None)
        actual = _normalise({k: v for k, v in chain.items() if k != "offset"}, [row])
        if (
            item is None
            or BASELINES[role] != BASELINES[item["role"]]
            or len(actual["points"]) != item["stations"]
        ):
            raise ValueError("外围链重复、角色或测站不符 " + str(row["handle"]))
        # The resolved geometry comes from the independently reopened grips.
        actual.pop("stations", None)
        result.append(dict(actual, nativeHandle=row["handle"]))
    if expected:
        raise ValueError("审核依据遗漏独立外围链 " + ", ".join(sorted(expected)))
    return result


def _match_once(requests):
    """Maximum matching: one geometric stroke cannot prove two different stations."""
    owners = {}

    def take(station, seen):
        for stroke in sorted(requests[station], key=requests[station].get):
            if stroke in seen:
                continue
            seen.add(stroke)
            if stroke not in owners or take(owners[stroke], seen):
                owners[stroke] = station
                return True
        return False

    for station in sorted(requests, key=lambda k: len(requests[k])):
        take(station, set())
    return {station: stroke for stroke, station in owners.items()}


def _continuous_ink(display, isolated, without_layer, a, b, j):
    """Sample the composited stroke along its length, including both ends."""
    import numpy as np

    scale = 6
    factor = scale / MM_PER_POINT
    clip = pymupdf.Rect(*(v / MM_PER_POINT for v in LineString([a, b]).buffer(0.1).bounds))
    pix = display.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, colorspace=pymupdf.csGRAY)
    if not pix.width or not pix.height:
        return False
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    hidden = without_layer.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), clip=clip, colorspace=pymupdf.csGRAY
    )
    comparison = np.frombuffer(hidden.samples, np.uint8).reshape(gray.shape)
    reference = gray
    if isolated is not display:
        pix_layer = isolated.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale), clip=clip, colorspace=pymupdf.csGRAY
        )
        reference = np.frombuffer(pix_layer.samples, np.uint8).reshape(gray.shape)
    if j == 1:
        gray = gray.T
        reference = reference.T
        comparison = comparison.T
    origin = (pix.x, pix.y)
    start, end = sorted((a, b), key=lambda v: v[1 - j])
    first, last = (round(pt[1 - j] * factor) - origin[1 - j] for pt in (start, end))
    if first < 0 or last > len(gray) or last <= first:
        return False
    cross = np.linspace(start[j], end[j], last - first) * factor - origin[j]
    near = np.abs(np.arange(gray.shape[1]) + 0.5 - cross[:, None]) <= 0.055 * factor
    visible = ((gray[first:last] < 215) & near).any(axis=1)
    # Pixels on an unrelated layer may cross the line, but may not substitute
    # for the witness. Compare identical crops with the requested OCG disabled.
    owned = (
        (reference[first:last] < 215)
        & near
        & (reference[first:last].astype(np.int16) + 16 < comparison[first:last])
    ).any(axis=1)
    # Leave room for narrow crossings but do not credit a long foreign overprint.
    if not owned.any() or (np.diff(np.r_[-1, np.flatnonzero(owned), len(owned)]) - 1).max() > 0.5 * factor:
        return False
    # Allow raster rounding at the ends, never a visible gap over 0.15 mm.
    gaps = np.diff(np.r_[-1, np.flatnonzero(visible), len(visible)]) - 1
    return gaps.max() <= 0.15 * factor


def _sheet_witnesses(page, layout, views, chains):
    from plan_drawing_scope import DIMENSION_LAYERS

    height = page.rect.height * MM_PER_POINT
    strokes = defaultdict(set)
    widths = {}
    display = page.get_displaylist(annots=False)
    rendered = {}
    controls = {c["text"]: c for c in page.parent.layer_ui_configs() if c["type"] == "checkbox" and c["on"]}
    hidden = {(): display}

    def without(*layers):
        layers = tuple(sorted(layers))
        if layers not in hidden:
            doc = page.parent
            toggled = []
            try:
                for layer in layers:
                    control = controls.get(layer)
                    if not control or control.get("locked"):
                        raise ValueError("无法核验尺寸界线的 PDF 图层 " + layer)
                    doc.set_layer_ui_config(control["number"], action=2)
                    toggled.append(control["number"])
                hidden[layers] = doc[page.number].get_displaylist(annots=False)
            finally:
                for number in toggled:
                    doc.set_layer_ui_config(number, action=1)
        return hidden[layers]

    for drawing in page.get_drawings():
        layer = drawing.get("layer")
        if (
            layer not in ("A-AXIS", "PUB_DIM")
            or "s" not in drawing["type"]
            or drawing.get("stroke_opacity") == 0
            or (drawing.get("color") and min(drawing["color"]) >= 0.99)
        ):
            continue
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            a, b = [tuple(round(c * MM_PER_POINT, 5) for c in pt) for pt in item[1:3]]
            for j in (0, 1):
                if abs(a[j] - b[j]) < 0.071 and abs(a[1 - j] - b[1 - j]) > 3.5:
                    edge = tuple(sorted((a, b)))
                    strokes[layer, j].add(edge)
                    widths[layer, edge] = max(widths.get((layer, edge), 0), (drawing.get("width") or 0)*MM_PER_POINT)
    # Name each printed interval independently of the station asking for it.
    # A duplicate path may have a different overrun (up to 5 mm), whereas
    # adjacent perimeter tiers end 8 mm apart. Keep distinct parallel lines.
    physical_ids = {}
    for (layer, j), paths in strokes.items():
        by_normal = defaultdict(list)
        for a, b in sorted(paths):
            normal = (a[j] + b[j]) / 2
            # Merge overprints closer than half a sample at the audit raster
            # scale. Do not quantize into bins (neighbours can straddle an edge).
            pos = next(
                (v for v in reversed(by_normal) if abs(v - normal) <= 0.5 * MM_PER_POINT / 6), normal
            )
            lo, hi = sorted((a[1 - j], b[1 - j]))
            intervals = by_normal[pos]
            for left, right in intervals:
                if max(lo, left) < min(hi, right) and max(abs(lo - left), abs(hi - right)) <= 5.15:
                    break
            else:
                left, right = lo, hi
                intervals.append((lo, hi))
            physical_ids[layer, a, b] = (layer, j, pos, left, right)
    requests = defaultdict(dict)
    records = []
    for chain in chains:
        pts = chain["points"]
        j = 0 if abs(pts[-1][0] - pts[0][0]) > abs(pts[-1][1] - pts[0][1]) else 1
        k = 1 - j
        layer = DIMENSION_LAYERS.get(chain["role"], "PUB_DIM" if chain["role"] == "openings" else "A-AXIS")
        offset = chain["offset"] * (1 if j == 0 else -1) * (1 if pts[-1][j] > pts[0][j] else -1)
        if not isfinite(offset) or not offset:
            raise ValueError("外围尺寸偏距无效 " + str(chain["key"]))
        rec = dict(layout=layout, chain=chain["key"], stations=len(pts), starts=[], missing=[])
        if chain.get("nativeHandle"):
            rec["nativeHandle"] = chain["nativeHandle"]
        keys = []
        records.append((rec, keys))
        candidates = []
        for vp in views:
            if (
                vp.get("paperSpace")
                or not vp.get("on")
                or abs(vp.get("twist", 0)) > 1e-7
                or vp.get("scale", 0) <= 0
                or layer.casefold() in {s.casefold() for s in vp.get("frozenLayers", [])}
            ):
                continue
            view = dict({"target": [0, 0], "twist": 0}, **vp)
            projected = _paper_points(pts, view, height)
            cross = offset * view["scale"] * (-1 if k == 1 else 1)
            clip = _viewport_clip(view, height).buffer(0.01)
            if all(
                clip.covers(
                    LineString([p, (p[0] + (cross if k == 0 else 0), p[1] + (cross if k == 1 else 0))])
                )
                for p in projected
            ):
                candidates.append((projected, cross, clip))
        if len(candidates) != 1:
            rec["missing"] = list(range(len(pts)))
            continue
        projected, cross, clip = candidates[0]
        for p in projected:
            # Only identical stations on the same layer, normal and baseline can share proof.
            key = (layer, j, *[round(c, 5) for c in p], round(cross, 5))
            keys.append(key)
            opts = requests[key]
            for a, b in strokes[layer, j]:
                deviation = max(abs(a[j] - p[j]), abs(b[j] - p[j]))
                if deviation > 0.15:
                    continue
                start, end = sorted((pt[k] - p[k]) * (1 if cross > 0 else -1) for pt in (a, b))
                if -0.15 <= end - abs(cross) <= 5 and start >= 0 and clip.covers(LineString([a, b])):
                    if (layer, a, b) not in rendered:
                        # Axis and opening witnesses can share an endpoint. Only
                        # suppress a peer sharing the start and ink footprint, never its station identity.
                        other = "A-AXIS" if layer == "PUB_DIM" else "PUB_DIM"
                        shared = any(
                            max(abs(u[j]-a[j]), abs(v[j]-b[j])) <= min(.15, max(.071,
                                (widths[layer,(a,b)]+widths[other,(u,v)])/2))
                            and min(abs(u[k] - a[k]), abs(v[k] - b[k]), abs(u[k] - b[k]), abs(v[k] - a[k]))
                            < 0.15
                            for u, v in strokes[other, j]
                        )
                        peer = (other,) if shared else ()
                        rendered[layer, a, b] = _continuous_ink(
                            display, without(*peer), without(layer, *peer), a, b, j
                        )
                    if not rendered[layer, a, b]:
                        continue
                    physical = physical_ids[layer, a, b]
                    opts[physical] = min(opts.get(physical, (float("inf"),)), (round(deviation, 6), start))
    matched = _match_once(requests)
    for rec, keys in records:
        for station, key in enumerate(keys):
            if key not in matched:
                rec["missing"].append(station)
            else:
                rec["starts"].append(round(requests[key][matched[key]][1], 3))
        yield rec


def plot_witnesses(folder, layouts, chains):
    from plan_physical_checks import BASELINES

    folder = Path(folder)
    scopes = {name: [] for name in layouts}
    rows = None
    for d in chains:
        if d.get("role") not in BASELINES:
            continue
        matches = [name for i, name in enumerate(layouts, 1) if str(d.get("view")) in (str(i), name)]
        if len(matches) != 1:
            raise ValueError("外围尺寸缺少唯一布局 " + str(d.get("key")))
        if rows is None and ("stations" in d or d.get("offset") is None):
            rows = [
                json.loads(z)
                for z in (folder / "model.jsonl").read_text("utf-8-sig").splitlines()
                if z.strip()
            ]
        scopes[matches[0]].append(_normalise(d, rows))
    if not any(scopes.values()):
        return []
    views = json.loads((folder / "viewports.json").read_text("utf-8-sig"))
    out = []
    for i, name in enumerate(layouts, 1):
        if not scopes[name]:
            continue
        with pymupdf.open(folder / f"sheet-{i}.pdf") as doc:
            out.extend(_sheet_witnesses(doc[0], name, views.get(name, []), scopes[name]))
    return out


def print_heaters(rows, depth, evidence, views, layouts, local_layouts=None):
    """Resolve the whole model first. A cropped viewport never changes a kitchen count."""
    from plotted_caption_heights import active_views

    if local_layouts is not None and not depth:
        return [], "unverified-no-basis"
    pairs = heater_pairs(rows, depth or {}, evidence=evidence)
    if local_layouts is None:
        return pairs, "full"
    if local_layouts and set(local_layouts) == set(layouts):
        return pairs, "all-layouts"
    active = [vp for layout in layouts for vp in active_views(views, layout)]
    selected = [
        pair
        for pair in pairs
        if any(project_shape(box_points(pair[0]["bounds"]), vp, 0).area > 0 for vp in active)
    ]
    return selected, "selected-layouts"


def heater_pairs(rows, depth, *, evidence=None):
    from plan_heater_inventory import check_heaters

    def reject(check, obj, detail):
        raise ValueError(detail)

    return check_heaters(rows, depth, evidence, reject)


def _visible_r(label, glyph, visible, layer):
    """Require visible stem, upper bowl and lower leg, not just a bounding box."""
    from shapely.geometry import box

    x, y, right, bottom = label.bounds
    w, h = right - x, bottom - y
    stem = box(x - 0.01, y, x + 0.32 * w, bottom)
    if not visible.visible(stem, layer, continuous_stem=True):
        return False
    zones = (
        (0, 0, 0.32, 0.30),
        (0, 0.7, 0.32, 1),
        (0.65, 0, 1, 0.4),
        (0.65, 0.7, 1, 1),
        (0.41, 0.38, 0.78, 0.64),
    )
    for u, v, r, s in zones:
        zone = box(x + w * u, y + h * v, x + w * r, y + h * s)
        if not glyph.intersects(zone.buffer(0.01)):
            return False
    # Require one eight-connected component of the equipment layer to reach
    # stem, bowl, middle joint and foot. Scattered dark pixels cannot prove R.
    mask = visible.layer_pixels(label, layer)
    if mask is None:
        return False
    height, width = mask.shape
    remaining = set(zip(*mask.nonzero()))
    while remaining:
        stack = [remaining.pop()]
        hit = set()
        while stack:
            i, j = stack.pop()
            for k, (u, v, r, s) in enumerate(zones):
                if u * width <= j + 0.5 <= r * width and v * height <= i + 0.5 <= s * height:
                    hit.add(k)
            if len(hit) == len(zones):
                return True
            for a in range(i - 1, i + 2):
                for b in range(j - 1, j + 2):
                    if (a, b) in remaining:
                        remaining.remove((a, b))
                        stack.append((a, b))
    return False


def _frame_continuous(page, contour, edges):
    """Follow the actual polyline, including bevels, in both the vector and final raster."""
    import numpy as np

    if not edges.buffer(0.15).covers(contour):
        return False
    scale = 8
    factor = scale / MM_PER_POINT
    clip = pymupdf.Rect(*(v / MM_PER_POINT for v in contour.buffer(0.14).bounds))
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), clip=clip, colorspace=pymupdf.csGRAY, annots=False
    )
    if not pix.width or not pix.height or not contour.length:
        return False
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    count = int(np.ceil(contour.length * factor))
    pts = np.array([contour.interpolate(i / count, normalized=True).coords[0] for i in range(count)])
    coords = pts * factor - [pix.x, pix.y]
    visible = np.zeros(count, dtype=bool)
    # Sample pixel centres near the contour. Permit raster rounding, including
    # across the last/first vertex, but not a gap exceeding 0.15 mm.
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            xy = coords.astype(int) + [dx, dy]
            near = np.linalg.norm(xy + 0.5 - coords, axis=1) <= 0.065 * factor
            x, y = xy.T
            inside = near & (x >= 0) & (x < pix.width) & (y >= 0) & (y < pix.height)
            visible[inside] |= gray[y[inside], x[inside]] < 215
    on = np.flatnonzero(visible)
    return bool(len(on) and (np.diff(np.r_[on, on[0] + count]) - 1).max() * contour.length / count <= 0.15)


def heater_ink(pairs, views, height, ink, visible):
    """Confirm four projected edges and the upright R in the final PDF composite."""
    for frame, row, part in pairs:
        for vp in views:
            outer = project_shape(box_points(frame["bounds"]), vp, height)
            if outer.is_empty:
                continue
            if outer.area <= 0:
                continue
            label = project_shape(
                box_points(part.get("bounds") or row["bounds"]), vp, height, [row["layer"]]
            )
            expected = (
                (frame["bounds"][1][0] - frame["bounds"][0][0])
                * (frame["bounds"][1][1] - frame["bounds"][0][1])
                * vp["scale"] ** 2
            )
            if (
                outer.area < expected * 0.99
                or label.area <= 0
                or frame["layer"] in vp.get("frozenLayers", ())
            ):
                raise ValueError("热水器图框或 R 字受视口裁切或冻结 " + frame["handle"])
            x, y, z, w = outer.bounds
            edges = unary_union(
                [
                    path.shape
                    for path in ink.near(outer, 0.15)
                    if path.layer == frame["layer"] and path.stroke
                ]
            )
            vertices = frame.get("vertices") or box_points(frame["bounds"])
            points = _paper_points(vertices, vp, height)
            contour = LineString([*points, points[0]])
            if not _frame_continuous(ink.page, contour, edges):
                raise ValueError("实打热水器外框断开或被遮挡 " + frame["handle"])
            independent_edges = 0
            for a, b in [((x, y), (x, w)), ((z, y), (z, w)), ((x, y), (z, y)), ((x, w), (z, w))]:
                line = LineString([a, b])
                core = LineString([line.interpolate(t, normalized=True) for t in (0.18, 0.82)])
                # At a wall or pier the structural stroke can coincide with an edge.
                # Require a real equipment path and dark composite ink along every side.
                if not edges.buffer(0.15).covers(core):
                    raise ValueError("实打热水器缺少完整外框 " + frame["handle"])
                if visible.visible(core.buffer(0.15), frame["layer"]):
                    independent_edges += 1
                else:
                    structure = unary_union(
                        [
                            path.shape
                            for path in ink.near(core, 0.15)
                            if path.layer in {"A-WALL", "A-COLUMN", "COLUMN", "S-COLU"} and path.stroke
                        ]
                    )
                    if not structure.buffer(0.15).covers(core):
                        raise ValueError("实打热水器外框被遮挡 " + frame["handle"])
            if independent_edges < 2:
                raise ValueError("实打无法区分热水器外框与墙柱 " + frame["handle"])
            area = label.buffer(0.13)
            glyph = unary_union(
                [
                    path.shape
                    for path in ink.near(area)
                    if path.layer == row["layer"]
                    and area.covers(path.shape)
                    and (
                        path.stroke or getattr(path, "fill", False) or getattr(path, "character", "") == "R"
                    )
                ]
            )
            if (
                glyph.is_empty
                or not glyph.envelope.buffer(0.15).covers(label)
                or not _visible_r(label, glyph, visible, row["layer"])
            ):
                raise ValueError("实打热水器缺少可见 R 字 " + row["handle"])
            yield frame["handle"]
