"""Measure the visible SHX caption strokes in each active, clipped plotting viewport."""
import json
import math
from pathlib import Path

from plan_runtime_identity import digest, read

MM_PER_POINT = 25.4 / 72
PLOT_TOLERANCE_MM = .085


def required_opening_caption_height(basis):
    """Keep source-bound writes and independent printed measurements on the released typography."""
    standard = Path(__file__).resolve().parents[1] / 'assets/annotation-template/standard.json'
    styles = json.loads(standard.read_text('utf-8-sig'))['finalTypographyPolicy']['styles']
    style = next(item for item in styles if item['name'] == '_TCH_WINDOW')
    height = float(style['heightMM'])
    if float(basis.get('openingTextHeightMM', height)) != height:
        raise ValueError(f'门窗编号项目依据与本版纸面字高 {height:g} mm 不符')
    return height


def active_views(views, layout=None, page_width=None):
    """Require an attributable, top-plan plotting transform for each enabled viewport."""
    if isinstance(views, dict):
        views = views.get(layout)
    required = {'handle', 'paperSpace', 'on', 'frozenLayers', 'nonRectClip', 'clip',
                'perspective', 'depthClip', 'paper', 'target', 'centre', 'scale',
                'width', 'height', 'twist', 'directionZ'}
    if not views:
        raise ValueError(f'{layout} 缺少打印视口')
    enabled = []
    for view in views:
        missing = required - view.keys()
        if missing:
            raise ValueError(f'{layout} 打印视口记录不完整，须重新实打 ' + ','.join(sorted(missing)))
        if any(type(view[k]) is not bool for k in ('on', 'paperSpace', 'nonRectClip', 'perspective', 'depthClip')):
            raise ValueError(f'{layout} 无法核实视口开关与裁剪状态')
        if view['paperSpace'] or not view['on']:
            continue
        if (not isinstance(view['frozenLayers'], list) or view['depthClip'] or view['perspective']
                or abs(view['directionZ']-1) > 1e-7
                or not all(math.isfinite(x) for k in ('paper','centre','target') for x in view[k])
                or not all(math.isfinite(view[k]) for k in ('scale','width','height','twist','directionZ'))
                or min(view['width'], view['height'], view['scale']) <= 0):
            raise ValueError(f'{layout} 视口 {view["handle"]} 无法核实平面投影')
        _viewport_clip(view, 0)
        enabled.append(dict(view,sheetWidthMM=page_width) if page_width is not None else view)
    if not enabled:
        raise ValueError(f'{layout} 缺少打开的模型打印视口')
    return enabled


def _viewport_clip(view, page_height):
    from shapely.geometry import Polygon, box
    x, y = view['paper']
    half_w, half_h = view['width']/2, view['height']/2
    rect = box(x-half_w,page_height-y-half_h,x+half_w,page_height-y+half_h)
    if view.get('sheetWidthMM') is not None:
        rect = rect.intersection(box(0,0,view['sheetWidthMM'],page_height))
    if not view.get('nonRectClip'):
        return rect
    coords = view.get('clip')
    if not coords:
        raise ValueError('缺少视口真实裁剪边界 ' + str(view.get('handle')))
    rings = [coords] if isinstance(coords[0][0], (int,float)) else coords
    clip = None
    for ring in rings:
        if len(ring)<3:
            raise ValueError('不完整的视口裁剪边界 ' + str(view.get('handle')))
        polygon = Polygon([(a,page_height-b) for a,b in ring])
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError('无效视口裁剪边界 ' + str(view.get('handle')))
        clip = polygon if clip is None else clip.symmetric_difference(polygon)
    return rect.intersection(clip)


def _paper_points(coords, view, page_height):
    cos, sin = math.cos(view['twist']), math.sin(view['twist'])
    result = []
    for point in coords:
        dx, dy = point[0]-view['target'][0], point[1]-view['target'][1]
        x = view['paper'][0] + (dx*cos-dy*sin-view['centre'][0])*view['scale']
        y = view['paper'][1] + (dx*sin+dy*cos-view['centre'][1])*view['scale']
        result.append((x,page_height-y))
    return result


def project_shape(coords, view, page_height, layers=(), *, closed=True):
    """Return the clipped paper footprint in mm, with the PDF top left as origin."""
    from shapely.geometry import GeometryCollection, Point, LineString, Polygon
    frozen = {s.casefold() for s in view.get('frozenLayers', ())}
    if any(s and s.casefold() in frozen for s in layers):
        return GeometryCollection()
    points = _paper_points(coords, view, page_height)
    if not points:
        return GeometryCollection()
    unique = list(dict.fromkeys(points))
    if len(unique) == 1:
        shape = Point(unique[0])
    elif len(unique) == 2 or not closed:
        shape = LineString(points)
    else:
        shape = Polygon(points)
        if not shape.is_valid:
            raise ValueError('无法核实投影对象的几何轮廓')
    return _viewport_clip(view, page_height).intersection(shape)


def box_points(bounds):
    (x,y),(z,w) = (point[:2] for point in bounds)
    return [(x,y),(z,y),(z,w),(x,w)]


def project(box, view, page_height, layers=()):
    shape = project_shape(box_points(box), view, page_height, layers)
    return None if shape.is_empty else shape.bounds


def measure(rect, vectors, vertical, count, target_mm=2.5):
    # SHX capital letters and digits are emitted as stroked PDF paths; some glyphs
    # (e.g. simplex.shx 'K') split into touching sub-paths (a zero-width stem + diagonals).
    x0, y0, x1, y1 = rect
    raw = []
    for x, y, z, w in vectors:
        if x < x0-.18 or y < y0-.18 or z > x1+.18 or w > y1+.18:
            continue
        along, end, cap_lo, cap_hi = (y, w, x, z) if vertical else (x, z, y, w)
        if end-along < 3.2 and cap_hi-cap_lo > 1.0:
            raw.append((along, end, cap_lo, cap_hi))
    raw.sort(key=lambda item: (item[0], item[1]))
    grouped = []
    for along, end, cap_lo, cap_hi in raw:
        if grouped and along <= grouped[-1][1] + .02 and max(end, grouped[-1][1]) - grouped[-1][0] < 3.2:
            pa, pe, plo, phi = grouped[-1]
            grouped[-1] = (pa, max(pe, end), min(plo, cap_lo), max(phi, cap_hi))
        else:
            grouped.append((along, end, cap_lo, cap_hi))
    extents = [(a, e, hi - lo) for a, e, lo, hi in grouped if .04 < e - a < 3.2 and hi - lo > 1.0]
    full = [v for v in extents if abs(v[2]-target_mm) <= PLOT_TOLERANCE_MM]
    if len(full) < max(1, count):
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


class _VisibleCaptionStrokes:
    """Compare final pixels to the same display list with the SHX layer suppressed."""
    scale = 12  # 0.0294 mm per pixel, finer than the 0.085 mm measurement tolerance.

    def __init__(self, page):
        self.page = page
        self.full = page.get_displaylist(annots=False)
        self.controls = {c['text']: c for c in page.parent.layer_ui_configs()
                         if c['type']=='checkbox' and c['on'] and not c['locked']}
        self.hidden = {}

    def _contribution(self, layer, rect):
        import numpy as np
        import pymupdf
        from scipy.ndimage import maximum_filter
        control = self.controls.get(layer)
        if control is None:
            raise ValueError('无法在实打中独立辨识编号笔画图层 ' + layer)
        if layer not in self.hidden:
            self.page.parent.set_layer_ui_config(control['number'], action=2)
            try:
                self.hidden[layer] = self.page.get_displaylist(annots=False)
            finally:
                self.page.parent.set_layer_ui_config(control['number'], action=1)
        options = dict(clip=rect, matrix=pymupdf.Matrix(self.scale,self.scale),
                       colorspace=pymupdf.csGRAY, alpha=0)
        show = self.full.get_pixmap(**options)
        hide = self.hidden[layer].get_pixmap(**options)
        def samples(pix):
            return np.frombuffer(pix.samples, np.uint8).reshape(pix.height,pix.width)
        final, background = samples(show), samples(hide)
        visible = (final < 235) & (background.astype(np.int16) - final > 12)
        # A thin CAD stroke can straddle the two pixels adjacent to its centre line.
        return maximum_filter(visible,size=3), show.x, show.y

    def measure(self, ink, shape, layers, angle, count, target):
        import numpy as np
        import pymupdf
        from shapely import affinity, get_coordinates
        aligned = abs(math.sin(2*angle))<1e-8
        frame = shape if aligned else affinity.rotate(shape,angle,origin=(0,0),use_radians=True)
        vertical = aligned and abs(math.sin(angle))>.99
        rect = pymupdf.Rect(*(v/MM_PER_POINT for v in shape.buffer(.3).bounds)) & self.page.rect
        masks, bounds = {}, []
        for path in ink.near(shape,.18):
            if not path.stroke or path.layer not in layers or not shape.buffer(.18).covers(path.shape):
                continue
            flat = path.shape if aligned else affinity.rotate(path.shape,angle,origin=(0,0),use_radians=True)
            x,y,z,w = flat.bounds
            width, height = (w-y,z-x) if vertical else (z-x,w-y)
            if width>3.2 or height<1 or height>target+.18:
                continue
            if path.layer not in masks:
                masks[path.layer] = self._contribution(path.layer, rect)
            mask, left, top = masks[path.layer]
            xy = get_coordinates(path.shape.segmentize(MM_PER_POINT/self.scale))
            ix,iy = np.floor(xy*self.scale/MM_PER_POINT).astype(int).T
            x_index,y_index = ix-left,iy-top
            if ((x_index<0)|(x_index>=mask.shape[1])|(y_index<0)|(y_index>=mask.shape[0])).any():
                return None
            supported = mask[y_index,x_index]
            if not supported.all():
                return None
            # End coordinates are accepted only after the entire stroke is visible in the composite.
            bounds.append(flat.bounds)
        return measure(frame.bounds,bounds,vertical,count,target)


def check(plots, basis, expected_layouts, *, diagnostics=None):
    import pymupdf
    plots = Path(plots)
    receipt = read(plots/"result.json")
    if receipt.get("layouts") != list(expected_layouts):
        raise ValueError("门窗笔画实打布局与本次应核图幅不一致")
    for name in ("model.jsonl", "viewports.json"):
        if receipt["products"][name] != digest(plots/name):
            raise ValueError("实打与文字定位资料指纹不符 " + name)
    rows = {r["handle"]: r for r in map(json.loads, (plots/"model.jsonl").read_text("utf-8-sig").splitlines())}
    views = read(plots/"viewports.json")
    captions = {r["handle"]: r for r in basis.get("captions", []) if r.get("number")}
    target_mm = required_opening_caption_height(basis)
    measured = []
    for index, layout in enumerate(expected_layouts, 1):
        pdf = plots/f"sheet-{index}.pdf"
        if receipt["products"][pdf.name] != digest(pdf):
            raise ValueError("实打文件指纹不符 " + pdf.name)
        with pymupdf.open(pdf) as document:
            page = document[0]
            from shapely.geometry import Polygon
            from plan_pdf_ink import PaperInk
            ink = PaperInk(page)
            visible = _VisibleCaptionStrokes(page)
            enabled = active_views(views, layout, page.rect.width*MM_PER_POINT)
            page_h = page.rect.height * MM_PER_POINT
            seen = set()
            for row in rows.values():
                if row["type"] not in ("TDbOpening","TDbCornerWin") or not row.get("openingLabel"):
                    continue
                handle, number = row["handle"], row["openingLabel"]
                if row.get("visibleForPlot") is False:
                    continue
                matches = [t for t in row.get("parts", []) if t["kind"]=="text" and t["value"]==number]
                if len(matches) != 1:
                    raise ValueError(f'{layout} {handle} {number} 缺少唯一的实际编号轮廓')
                text = matches[0]
                corners = text.get('corners') or box_points(text['bounds'])
                if text.get('visibleForPlot') is False:
                    continue
                layers = (row['layer'],*text.get('layerPath',[text['layer']]))
                for view in enabled:
                    shape = project_shape(corners, view, page_h, layers)
                    if shape.area <= 1e-8:
                        continue
                    if text.get('sourceKind')=='mtext' and not text.get('corners'):
                        raise ValueError(f'{layout} {handle} {number} 多行文字实际四角未核')
                    complete = Polygon(_paper_points(corners,view,page_h))
                    if complete.difference(shape).area > 1e-6:
                        raise ValueError(f'{layout} {handle} {number} 编号在视口 {view["handle"]} 边界被裁切')
                    angle = text['rotation'] + view['twist']
                    # Punctuation and lowercase letters need not have a full-height cap.
                    caps = sum(c.isupper() or c.isdigit() for c in number)
                    values = visible.measure(ink,shape,set(layers),angle,caps,target_mm)
                    if not values:
                        message = f'{layout} {handle} {number} 在视口 {view["handle"]} 未量得 {target_mm:g} mm 编号笔画'
                        if diagnostics is None:
                            raise ValueError(message)
                        diagnostics.append(dict(handle=handle,layout=layout,detail=message))
                        seen.add(handle)
                        continue
                    measured.append(dict(handle=handle,number=number,layout=layout,viewport=view['handle'],
                                         glyphHeightsMM=[values]))
                    seen.add(handle)
            required = {handle for handle,item in captions.items() if caption_layout(item["view"],basis["layouts"])==layout}
            missing = required-seen
            if missing:
                raise ValueError(f'{layout} 登记的门窗编号未在纸面核实 ' + ','.join(sorted(missing)))
    result = dict(drawingSHA256=receipt["sourceSHA256"], toleranceMM=PLOT_TOLERANCE_MM, captions=measured)
    if diagnostics is not None:
        result.update(verified=not diagnostics,unverified=diagnostics)
    return result
