"""Measure visible non-AC ink in projected label footprints in a layered CAD print."""
import re
import math

import numpy as np
import pymupdf
from PIL import Image, ImageDraw


def template_letter_clearance(paths, layer, frame, diagonal, letters):
    """Return template clearance and the projected strokes to validate on the final composite."""
    from shapely.geometry import box, LineString
    from shapely.ops import unary_union
    from plan_pdf_ink import MM_PER_POINT, PrintedPath

    if frame is None or frame.is_empty or diagonal.is_empty or letters.is_empty:
        raise ValueError('实打视口缺少完整外机框、对角线或字框')
    # Match native model geometry to plotter coordinates. Ink clearance below uses
    # the printed line widths, independently of this endpoint matching tolerance.
    tolerance = .12
    region = box(*frame.bounds).buffer(tolerance)
    letter_region = letters.buffer(tolerance)
    same_layer = re.sub(r'^(?:\$\d+\$)+', '', layer)
    corners = list(frame.exterior.coords)
    expected = [LineString(pair) for pair in zip(corners, corners[1:])] + [diagonal]
    edges = [[] for _ in expected]
    glyph_ink = []
    for path in paths:
        if (path.get('type') != 's' or not path.get('stroke_opacity', 1)
                or re.sub(r'^(?:\$\d+\$)+', '', path.get('layer') or '') != same_layer):
            continue
        bounds = tuple(x * MM_PER_POINT for x in path['rect'])
        if not region.covers(box(*bounds)):
            continue
        mark = PrintedPath(path).shape
        if mark.is_empty:
            continue
        radius = (path.get('width') or 0) * MM_PER_POINT / 2
        if letter_region.covers(mark):
            glyph_ink.append((mark, radius))
            continue
        # CAD can emit the rectangle and its diagonal in one continuous pen
        # stroke. Match the four sides and the diagonal as individual segments.
        for op in path['items']:
            if op[0] == 'l':
                points = op[1:3]
            elif op[0] in ('re', 'qu'):
                quad = op[1] if op[0] == 'qu' else op[1].quad
                points = (quad.ul, quad.ur, quad.lr, quad.ll, quad.ul)
            else:
                continue
            for a, b in zip(points, points[1:]):
                segment = LineString([(p.x * MM_PER_POINT, p.y * MM_PER_POINT) for p in (a, b)])
                for idx, target in enumerate(expected):
                    if segment.hausdorff_distance(target) <= tolerance:
                        edges[idx].append((segment, radius))

    if any(len(matches) != 1 for matches in edges) or not glyph_ink:
        raise ValueError('未能在同版 PDF 唯一匹配外机模板的框、对角线及 AC 笔画')
    actual_bounds = unary_union([mark for mark, _ in glyph_ink]).bounds
    if any(abs(a - b) > tolerance for a, b in zip(actual_bounds, letters.bounds)):
        raise ValueError('模板 AC 实打笔画未覆盖预期字形范围')
    gap = min(edge.distance(mark) - pen - radius for matches in edges for edge, pen in matches
              for mark, radius in glyph_ink)
    if not math.isfinite(gap) or gap <= 0:
        raise ValueError('模板 AC 的实际字形与自身边框或对角线相碰')
    return round(gap, 4), [mark for mark, _ in glyph_ink]


def _verify_visible_strokes(strokes, final, background, alpha, gray, own_pigment, pixmap, scale):
    from scipy.ndimage import maximum_filter
    from shapely import get_coordinates
    from plan_pdf_ink import MM_PER_POINT

    # Require actual dark AC ink in the isolated layer and in the assembled page.
    # A light AC backing can make a black letter legible even on a black substrate.
    final = final.astype(np.int32)
    background = background.astype(np.int32)
    predicted = gray + (255 - alpha) * background / 255
    light_backing = (alpha >= 224) & (gray >= 224) & (final - background > 12)
    backing_contrast = maximum_filter(np.where(light_backing, final, 0), size=9) - final > 12
    visible = (own_pigment & (final < 235) & (np.abs(final - predicted) <= 18)
               & ((background - final > 12) | backing_contrast))
    # Use the same one-pixel raster alignment allowance as native caption strokes.
    supported = maximum_filter(visible, size=3)
    count = 0
    for stroke in strokes:
        xy = get_coordinates(stroke.segmentize(MM_PER_POINT / scale))
        x, y = np.floor(xy * scale / MM_PER_POINT).astype(int).T
        x, y = x - pixmap.x, y - pixmap.y
        if (not len(x) or ((x < 0) | (x >= pixmap.width) | (y < 0) | (y >= pixmap.height)).any()
                or not supported[y, x].all()):
            raise ValueError('外机 AC 的实际字形笔画在最终合成纸面被遮挡或不可辨识')
        count += len(x)
    return dict(pathCount=len(strokes), sampleCount=count, visibleSampleCount=count, rasterScale=scale)


class ACPrintInk:
    def __init__(self, pdf, ac_layers):
        self.pdf = pdf
        self.ac_layers = set(ac_layers)-{'0',''}
        self.without = self.only = None

    def __enter__(self):
        self.without = pymupdf.open(self.pdf)
        self.only = pymupdf.open(self.pdf)
        self.coverage = ''
        controls = self.without.layer_ui_configs()
        active = [c for c in controls if c['on'] and c['type']=='checkbox']
        ac = [c for c in active if re.sub(r'^(?:\$\d+\$)+','',c['text']) in self.ac_layers]
        other = [c for c in active if c not in ac]
        if not ac or not other or any(c.get('locked') for c in active):
            self.coverage = 'PDF 未提供可单独开关的空调与其他可见图层'
            return self
        for doc, group in ((self.without,ac), (self.only,other)):
            for c in group:
                doc.set_layer_ui_config(c['number'],action=2)
        return self

    def __exit__(self, *_):
        for doc in (self.without, self.only):
            if doc is not None:
                doc.close()

    def measure(self, page, corners, *, required_strokes=()):
        """Corners are the actual paper glyph footprint in PDF points."""
        if self.coverage:
            return dict(coverage='unverified', reason=self.coverage)
        rect = pymupdf.Rect(corners[0],corners[0])
        for p in corners[1:]:
            rect.include_point(p)
        pad = 3.0
        clip = (rect + (-pad,-pad,pad,pad)) & page.rect
        scale = 10
        opts = dict(clip=clip, matrix=pymupdf.Matrix(scale,scale), colorspace=pymupdf.csGRAY, annots=False)
        visible = page.get_pixmap(**opts)
        foreign = self.without[0].get_pixmap(**opts)
        target = self.only[0].get_pixmap(alpha=True,**opts)
        if not visible.width or not visible.height:
            return dict(coverage='unverified',reason='文字范围不在当前纸面')
        dims = (visible.height,visible.width)
        area = Image.new('1',(visible.width,visible.height))
        ImageDraw.Draw(area).polygon([(p[0]*scale-visible.x,p[1]*scale-visible.y) for p in corners],fill=1)
        inside = np.asarray(area)
        final_gray = np.frombuffer(visible.samples,np.uint8).reshape(dims)
        other_gray = np.frombuffer(foreign.samples,np.uint8).reshape(dims)
        glyph = np.frombuffer(target.samples,np.uint8).reshape(*dims,2).astype(np.int32)
        alpha = glyph[:,:,1]
        # MuPDF returns premultiplied grey on transparent paper.
        own_pigment = (alpha > 32) & (glyph[:,:,0]*255 < 195*alpha)
        if not (inside & own_pigment).any() or not (inside & (final_gray!=other_gray)).any():
            return dict(coverage='unverified',reason='目标文字无法从纸面其他图层独立分辨')
        surround = other_gray[~inside]
        paper = float(np.median(surround)) if surround.size else 255.
        cutoff = min(200.,paper-18)
        dark = inside & (other_gray<cutoff)
        # White masks and opaque letter strokes belonging to the AC group can
        # hide an underlying obstacle. Count the ink that survives compositing,
        # including dark foreign marks drawn over an opaque white mask.
        own_on_white = glyph[:,:,0]+255-alpha
        remains = dark & (final_gray<cutoff) & ((alpha<224) | (final_gray.astype(np.int32)+18<own_on_white))
        result = dict(coverage='measured',otherLayerPixels=int(dark.sum()),visibleOtherLayerPixels=int(remains.sum()))
        if required_strokes:
            result['templateStrokeVisibility'] = _verify_visible_strokes(
                required_strokes, final_gray, other_gray, alpha, glyph[:,:,0], own_pigment, visible, scale)
        return result


def leader_crossings(rooms, records, layouts):
    """Intersect only the actual KD leader segments with printed AC letter interiors on the same sheet."""
    from shapely.geometry import LineString, Polygon
    from plotted_caption_heights import caption_layout
    labels, leaders = [], []
    for room in rooms:
        served = room['roomList'][0]
        layout = caption_layout(served.get('view',served['floor']), layouts)
        block = records[room['block']]
        if block.get('visibleForPlot') is not False:
            for part in block.get('acParts',()):
                if part.get('value')=='AC' and part.get('corners'):
                    shape = Polygon(part['corners'])
                    if shape.is_valid and shape.area>0:
                        labels.append((layout,block['handle'],shape))
        leader = records.get(room.get('leader'),{})
        if not leader or leader.get('visibleForPlot') is False:
            continue
        coords = leader.get('vertices') or ()
        segments = list(zip(coords,coords[1:])) if coords else [
            (part['a'],part['b']) for part in leader.get('parts',()) if part.get('kind')=='line' and part.get('a') and part.get('b')]
        for a,b in segments:
            if a[:2]!=b[:2]:
                leaders.append((layout,leader['handle'],LineString([a[:2],b[:2]])))
    result = []
    for layout,handle,line in leaders:
        for sheet,block,shape in labels:
            if sheet==layout and line.relate_pattern(shape,'T********'):
                length=line.intersection(shape).length
                if length>0:
                    result.append(dict(layout=layout,leader=handle,block=block,lengthDrawingUnits=length))
    return result


def part_layers(row, part):
    return (row['layer'], *part.get('layerPath', [part.get('layer') or row['layer']]))


def leader_segments(row):
    if not row or row.get('visibleForPlot') is False:
        return []
    vertices = row.get('vertices') or []
    if len(vertices) >= 2:
        return [(a,b,(row['layer'],)) for a,b in zip(vertices,vertices[1:]) if a[:2] != b[:2]]
    return [(p['a'],p['b'],part_layers(row,p)) for p in row.get('parts', ())
            if p.get('kind') == 'line' and p.get('visibleForPlot') is not False
            and p.get('a') and p.get('b') and p['a'][:2] != p['b'][:2]]


def complete_footprint(shape, points, view):
    # Top-plan rotation/translation preserve area, and the viewport scales both axes equally.
    from shapely.geometry import Polygon
    full_area = Polygon(points).area * view['scale'] ** 2
    return (shape.geom_type == 'Polygon' and full_area > 0
            and abs(full_area - shape.area) <= max(1e-8, full_area * 1e-7))


def sheet_label_conflicts(layout, views, page_height, rooms, records):
    """Compare printed AC/KD footprints with other units and KD leaders across a sheet."""
    from plotted_caption_heights import project_shape, box_points

    labels, frames, leaders = [], [], []
    for system in rooms:
        block = records[system['block']]
        leader = records.get(system.get('leader'), {})
        for index, view in enumerate(views):
            owner = (system['block'], index)
            if block.get('visibleForPlot') is not False:
                for part in block.get('acParts', []):
                    is_label = part.get('value') == 'AC'
                    points = part.get('corners') if is_label else part.get('points') if part.get('closed') else None
                    if points and part.get('visibleForPlot') is not False:
                        shape = project_shape(points, view, page_height, part_layers(block, part))
                        if shape.area > 0:
                            if is_label:
                                labels.append((owner, 'AC', shape))
                            else:
                                frames.append((owner, shape))
            if not leader or leader.get('visibleForPlot') is False:
                continue
            layers = (leader['layer'],)
            kd_bounds = system.get('kdBounds')
            if kd_bounds and system.get('kdVisible') is not False:
                shape = project_shape(system.get('kdCorners') or box_points(kd_bounds), view, page_height,
                                      system.get('kdLayers') or layers)
                if shape.area > 0:
                    labels.append((owner, 'KD', shape))
            for a,b,segment_layers in leader_segments(leader):
                line = project_shape([a,b], view, page_height, segment_layers, closed=False)
                if not line.is_empty:
                    leaders.append((owner, leader['handle'], line))

    issues = set()
    for index, (owner, name, glyph) in enumerate(labels):
        for other, other_name, other_glyph in labels[index+1:]:
            if glyph.intersection(other_glyph).area > 1e-8:
                issues.add(f'{layout} 字框重叠 {owner[0]}/{name} 与 {other[0]}/{other_name}')
        for other, handle, segment in leaders:
            if name == 'KD' and owner == other:
                continue
            if segment.relate_pattern(glyph, 'T********'):
                issues.add(f'{layout} KD 引线 {handle} 正穿 {owner[0]} 的 {name} 字框')
        for other, frame in frames:
            if owner != other and glyph.intersection(frame).area > 1e-8:
                issues.add(f'{layout} 外机框 {other[0]} 与 {owner[0]} 的 {name} 字框重叠')
    return sorted(issues)

