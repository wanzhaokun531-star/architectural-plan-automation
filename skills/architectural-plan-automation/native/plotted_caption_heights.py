"""Measure plotted SHX caption strokes in the primary viewport at the adopted scale."""
import json
import math
from pathlib import Path

from plan_runtime_identity import digest, read

MM_PER_POINT = 25.4 / 72
PLOT_TOLERANCE_MM = .085


def project(box, view, page_height):
    if abs(view["directionZ"] - 1) > 1e-7 or abs(view["twist"]) > 1e-7:
        return None
    x, y = view["paper"]
    points = [[view["paper"][i] + (pt[i] - view["target"][i] - view["centre"][i]) * view["scale"]
               for i in range(2)] for pt in box]
    if any(abs(px-x) > view["width"]/2 or abs(py-y) > view["height"]/2 for px, py in points):
        return None
    return points[0][0], page_height - points[1][1], points[1][0], page_height - points[0][1]


def measure(rect, vectors, vertical, count, target_mm=2.5):
    # SHX capital letters and digits are emitted as individual stroked PDF paths.
    x0, y0, x1, y1 = rect
    extents = []
    for x, y, z, w in vectors:
        if x < x0-.18 or y < y0-.18 or z > x1+.18 or w > y1+.18:
            continue
        along, end, cap = (y, w, z-x) if vertical else (x, z, w-y)
        if .04 < end-along < 3.2 and cap > 1.0:
            extents.append((along, end, cap))
    full = [v for v in extents if abs(v[2]-target_mm) <= PLOT_TOLERANCE_MM]
    if len(full) < max(1, math.ceil(count/2)):
        return None
    if max(v[1] for v in full)-min(v[0] for v in full) < .78*((y1-y0) if vertical else (x1-x0)):
        return None
    return [round(v[2], 4) for v in full]


def caption_layout(view, layouts):
    if view in layouts:
        return view
    if isinstance(view, int) and 1 <= view <= len(layouts):
        return layouts[view-1]
    matches = [layout for layout in layouts if isinstance(view, str) and layout.startswith(view)]
    if len(matches) == 1:
        return matches[0]
    if len(layouts) == 1:
        return layouts[0]
    raise ValueError("门窗编号缺少唯一对应图幅 " + str(view))


def check(plots, basis, expected_layouts):
    import pymupdf
    plots = Path(plots)
    receipt = read(plots/"result.json")
    for name in ("model.jsonl", "viewports.json"):
        if receipt["products"][name] != digest(plots/name):
            raise ValueError("实打与文字定位资料指纹不符 " + name)
    rows = {r["handle"]: r for r in map(json.loads, (plots/"model.jsonl").read_text("utf-8-sig").splitlines())}
    views = read(plots/"viewports.json")
    captions = {r["handle"]: r for r in basis.get("captions", []) if r.get("number")}
    target_mm = float(basis.get("openingTextHeightMM", 2.5))
    measured = []
    for index, layout in enumerate(expected_layouts, 1):
        pdf = plots/f"sheet-{index}.pdf"
        if receipt["products"][pdf.name] != digest(pdf):
            raise ValueError("实打文件指纹不符 " + pdf.name)
        with pymupdf.open(pdf) as document:
            page = document[0]
            paths = {}
            for item in page.get_drawings():
                if item["type"] == "s":
                    paths.setdefault(item.get("layer",""), []).append(tuple(c*MM_PER_POINT for c in item["rect"]))
            for row in rows.values():
                if row["type"] != "TDbOpening" or not row.get("openingLabel"):
                    continue
                handle, number = row["handle"], row["openingLabel"]
                item = captions.get(handle)
                if item and caption_layout(item["view"], basis["layouts"]) != layout:
                    continue
                text, = [t for t in row.get("parts", []) if t["kind"]=="text" and t["value"]==number]
                readings = []
                visible = False
                for view in views[layout]:
                    if abs(view["scale"] * row["openingScale"] - 1) > .00001:
                        continue
                    rect = project(text["bounds"], view, page.rect.height*MM_PER_POINT)
                    if rect is None:
                        continue
                    visible = True
                    vectors = [v for layer in {row["layer"], text["layer"], ""} for v in paths.get(layer, [])]
                    values = measure(rect, vectors, abs(math.sin(text["rotation"]))>.99, len(text["value"]), target_mm=target_mm)
                    if values:
                        readings.append(values)
                if not visible and not item:
                    continue
                if not readings:
                    raise ValueError(f'{layout} {handle} {number} 未在对应位置量得 {target_mm:g} mm 编号笔画')
                measured.append(dict(handle=handle, number=number, layout=layout, glyphHeightsMM=readings))
    return dict(drawingSHA256=receipt["sourceSHA256"], toleranceMM=PLOT_TOLERANCE_MM, captions=measured)
