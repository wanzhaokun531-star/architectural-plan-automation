"""Read printed CAD vector paths and verify candidate interference against composited PDF ink."""
from functools import cached_property
import math

import pymupdf
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

MM_PER_POINT = 25.4 / 72


def _mm(point):
    return (point.x * MM_PER_POINT, point.y * MM_PER_POINT)


def _curve(points):
    a,b,c,d = points
    distance = sum(math.dist(i,j) for i,j in zip(points,points[1:]))
    n = min(1024,max(4,math.ceil(distance / .1)))
    for i in range(n+1):
        t = i/n
        yield tuple((1-t)**3*a[k] + 3*t*(1-t)**2*b[k] + 3*t*t*(1-t)*c[k] + t**3*d[k] for k in (0,1))


class PrintedPath:
    def __init__(self, drawing):
        self.drawing = drawing
        self.layer = drawing.get('layer') or ''
        self.bounds = tuple(c*MM_PER_POINT for c in drawing['rect'])
        self.stroke = 's' in drawing['type']
        self.fill = 'f' in drawing['type']

    @cached_property
    def shape(self):
        paths, current = [], []
        for op in self.drawing['items']:
            if op[0] == 'l':
                line = [_mm(p) for p in op[1:]]
            elif op[0] == 'c':
                line = list(_curve([_mm(p) for p in op[1:]]))
            elif op[0] in ('re','qu'):
                r = op[1]
                line = [_mm(p) for p in (r.ul if op[0]=='qu' else r.tl,
                    r.ur if op[0]=='qu' else r.tr,r.lr if op[0]=='qu' else r.br,
                    r.ll if op[0]=='qu' else r.bl)]
                line.append(line[0])
            else:
                raise ValueError('无法解析 PDF 图元 ' + str(op[0]))
            if current and current[-1] != line[0]:
                paths.append(current)
                current = []
            current.extend(line[1:] if current else line)
        if current:
            paths.append(current)
        shapes = []
        fill = None
        for points in paths:
            if self.stroke and len(points)>1:
                shapes.append(LineString(points + ([points[0]] if self.drawing.get('closePath') else [])))
            if self.fill and len(points)>=3:
                polygon = Polygon(points)
                if not polygon.is_valid:
                    polygon = polygon.buffer(0)
                if fill is None:
                    fill = polygon
                else:
                    fill = (fill.symmetric_difference(polygon) if self.drawing.get('even_odd')
                            else fill.union(polygon))
        if fill is not None:
            shapes.append(fill)
        return unary_union(shapes)


class PrintedGlyph:
    stroke = False

    def __init__(self, layer, bounds, codepoint, seqno, char_index):
        self.seqno = seqno
        self.char_index = char_index
        self.character = chr(codepoint)
        self.layer = layer or ''
        self.bounds = tuple(c*MM_PER_POINT for c in bounds)
        self.shape = box(*self.bounds)


def visible_paths(page):
    # get_drawings() includes the parts AutoCAD emitted outside a viewport.
    # Only discard a fill wholly outside an active clipping envelope. Retain
    # strokes, partial intersections and ambiguous paths for the ink test.
    clips = {}
    for d in page.get_drawings(extended=True):
        level = d.get('level', 0)
        for old in tuple(clips):
            if old >= level:
                del clips[old]
        if d['type'] == 'clip':
            clips[level] = d['scissor']
        elif d['type'] in ('s', 'f', 'fs'):
            r = d['rect']
            if d['type'] == 'f' and not r.is_empty and any(
                not c.is_empty and not c.is_infinite and
                max(c.x0-r.x1, r.x0-c.x1, c.y0-r.y1, r.y0-c.y1) > .05
                for c in clips.values()
            ):
                continue
            yield d


class PaperInk:
    def __init__(self, page):
        self.paths = [PrintedPath(d) for d in visible_paths(page)]
        for span in page.get_texttrace():
            if span.get('type')==3 or span.get('opacity',1)<=0:
                continue
            self.paths.extend(PrintedGlyph(span.get('layer'),character[3],character[0],span['seqno'],index)
                              for index,character in enumerate(span['chars'])
                              if character[0]>32)
        self.index = STRtree([box(*p.bounds) for p in self.paths])
        self.page = page

    @cached_property
    def images(self):
        # Include repeated placements and inline images as well as external image objects.
        found = []
        for item in self.page.get_image_info(xrefs=True):
            matrix = pymupdf.Matrix(*item['transform'])
            points = [_mm(pymupdf.Point(x,y) * matrix) for x,y in ((0,0),(1,0),(1,1),(0,1))]
            found.append((item['xref'], Polygon(points)))
        return found

    def images_near(self, shape):
        return [(xref, area.intersection(shape)) for xref,area in self.images if area.intersects(shape)]

    def near(self, shape, pad=0):
        x,y,z,w = shape.bounds
        rect = box(x-pad,y-pad,z+pad,w+pad)
        return (self.paths[int(i)] for i in self.index.query(rect))


class VisibleObstacleInk:
    """Compare the complete print with the same crop rendered with an obstacle layer hidden."""
    def __init__(self, pdf, page):
        self.doc = pymupdf.open(pdf)
        self.page = page
        self.pdf = pdf
        self.images_removed = None
        self.unassigned = None
        self.controls = {v['text']:v for v in self.doc.layer_ui_configs() if v['type']=='checkbox' and v['on']}

    def close(self):
        for doc in (self.doc, self.images_removed, self.unassigned):
            if doc is not None:
                doc.close()

    def _crop(self, footprint):
        import numpy as np
        from PIL import Image, ImageDraw
        if footprint.is_empty or footprint.area <= 0:
            return None
        rect = pymupdf.Rect(*(v/MM_PER_POINT for v in footprint.bounds)) & self.page.rect
        if rect.is_empty:
            return None
        scale = 6
        opts = dict(clip=rect,matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csGRAY,annots=False)
        full = self.page.get_pixmap(**opts)
        if not full.width or not full.height:
            return None
        mask = Image.new('1',(full.width,full.height))
        def pixels(ring):
            return [(x*scale/MM_PER_POINT-full.x,y*scale/MM_PER_POINT-full.y) for x,y in ring.coords]
        draw = ImageDraw.Draw(mask)
        draw.polygon(pixels(footprint.exterior),fill=1)
        for ring in footprint.interiors:
            draw.polygon(pixels(ring),fill=0)
        gray = np.frombuffer(full.samples,np.uint8).reshape(full.height,full.width)
        return opts,np.asarray(mask),gray

    def has_ink(self, footprint):
        if footprint.geom_type != 'Polygon':
            return any(self.has_ink(g) for g in getattr(footprint,'geoms',()) if g.area>0)
        crop = self._crop(footprint)
        return bool(crop is not None and (crop[1] & (crop[2]<235)).any())

    def paper_shx_strokes(self, footprint, value, layers, candidates):
        """Recover SHX layer attribution when the renderer loses it across PDF Q/q."""
        import numpy as np
        from shapely import get_coordinates
        text = ' '.join(value.split())
        bounds = footprint.envelope.buffer(2)
        annotations = []
        for a in self.page.annots(types=[pymupdf.PDF_ANNOT_SQUARE]) or ():
            info = a.info
            if info.get('title') != 'AutoCAD SHX Text' or ' '.join(info.get('content','').split()) != text:
                continue
            area = box(*(v * MM_PER_POINT for v in a.rect))
            if bounds.covers(area) and area.buffer(.2).covers(footprint):
                annotations.append(area)
        if len(annotations) != 1:
            return []

        padded = footprint.buffer(.2)
        strokes = [p for p in candidates if p.stroke and not p.layer and not p.fill
                   and p.shape.intersects(footprint) and padded.covers(p.shape)]
        if not strokes:
            return []
        crop = self._crop(padded)
        if crop is None:
            return []
        opts,mask,full = crop
        scale = opts['matrix'].a
        # The annotation binds the text and location. The layer toggle must remove the
        # actual strokes, without leaving any visible foreign ink in that footprint.
        for name,control in self.controls.items():
            if control.get('locked') or name.casefold() not in {s.casefold() for s in layers if s}:
                continue
            self.doc.set_layer_ui_config(control['number'],action=2)
            try:
                pix = self.doc[0].get_pixmap(**opts)
            finally:
                self.doc.set_layer_ui_config(control['number'],action=1)
            hidden = np.frombuffer(pix.samples,np.uint8).reshape(full.shape)
            dark = mask & (full < 215)
            if not dark.any() or (dark & (hidden < 215)).any():
                continue
            changed = dark & (full.astype(np.int16)+16 < hidden)
            def visible_at(x,y):
                col,row = int(x*scale/MM_PER_POINT)-pix.x, int(y*scale/MM_PER_POINT)-pix.y
                if row + 2 <= 0 or col + 2 <= 0:
                    return False
                return changed[max(0,row-1):row+2,max(0,col-1):col+2].any()
            if all(all(visible_at(x,y) for x,y in get_coordinates(p.shape.segmentize(.08))) for p in strokes):
                return strokes
        return []

    def covered_strokes(self, mask_path, glyphs, footprint):
        """Test earlier native strokes under a later opaque light fill in the final composite."""
        import numpy as np
        from shapely import get_coordinates
        mark = getattr(mask_path, 'drawing', {})
        fill = mark.get('fill')
        if not fill or min(fill) < .9 or (mark.get('fill_opacity') or 0) < .98:
            return False
        mask = mask_path.shape.buffer(-.03).intersection(footprint)
        if mask.is_empty:
            return False
        scale = 10
        for glyph in glyphs:
            if not glyph.stroke or glyph.drawing['seqno'] >= mark['seqno']:
                continue
            cut = glyph.shape.intersection(mask)
            if cut.length < .2:
                continue
            rect = pymupdf.Rect(*(x/MM_PER_POINT for x in cut.buffer(.12).bounds)) & self.page.rect
            if rect.is_empty:
                continue
            pix = self.page.get_pixmap(clip=rect,matrix=pymupdf.Matrix(scale,scale),
                                       colorspace=pymupdf.csGRAY,annots=False)
            gray = np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width)
            hidden = 0
            for x,y in get_coordinates(cut.segmentize(.04)):
                col, row = int(x*scale/MM_PER_POINT)-pix.x, int(y*scale/MM_PER_POINT)-pix.y
                if row + 2 <= 0 or col + 2 <= 0:
                    continue
                patch = gray[max(0,row-1):row+2, max(0,col-1):col+2]
                if patch.size and patch.min() >= 235:
                    hidden += 1
                    if hidden >= 5:
                        return True
        return False

    def unassigned_ink(self, footprint):
        import numpy as np
        if footprint.geom_type != 'Polygon':
            return any(self.unassigned_ink(g) for g in getattr(footprint,'geoms',()) if g.area > 0)
        crop = self._crop(footprint)
        if crop is None:
            return False
        if self.unassigned is None:
            self.unassigned = pymupdf.open(self.pdf)
            for control in self.unassigned.layer_ui_configs():
                if control['type'] == 'checkbox' and control['on'] and not control.get('locked'):
                    self.unassigned.set_layer_ui_config(control['number'], action=2)
        opts,mask,full = crop
        remainder = np.frombuffer(self.unassigned[0].get_pixmap(**opts).samples,np.uint8).reshape(full.shape)
        return bool((mask & (full < 215) & (remainder < 215)).any())

    def image_ink(self, footprint, xref):
        import numpy as np
        if footprint.geom_type != 'Polygon':
            return any(self.image_ink(g,xref) for g in getattr(footprint,'geoms',()) if g.area > 0)
        crop = self._crop(footprint)
        if crop is None:
            return False
        opts,mask,full = crop
        if not xref:
            # Inline images cannot be disabled independently. Dark overlap is unresolved.
            return bool((mask & (full < 215)).any())
        if self.images_removed is None:
            self.images_removed = pymupdf.open(self.pdf)
            page = self.images_removed[0]
            for ref in {im['xref'] for im in page.get_image_info(xrefs=True)} - {0}:
                page.delete_image(ref)
        plain = np.frombuffer(self.images_removed[0].get_pixmap(**opts).samples,np.uint8).reshape(full.shape)
        return bool((mask & (full < 215) & (full.astype(np.int16) + 16 < plain)).any())

    def layer_pixels(self, footprint, layer):
        import numpy as np
        control = self.controls.get(layer)
        if not control or control.get('locked'):
            raise ValueError('PDF 无法单独辨识障碍图层 '+layer)
        crop = self._crop(footprint)
        if crop is None:
            return None
        opts,mask,original = crop
        self.doc.set_layer_ui_config(control['number'],action=2)
        try:
            other = self.doc[0].get_pixmap(**opts)
        finally:
            self.doc.set_layer_ui_config(control['number'],action=1)
        comparison = np.frombuffer(other.samples,np.uint8).reshape(original.shape)
        return mask & (original<215) & (original.astype(np.int16)+16<comparison)

    def visible(self, footprint, layer, *, continuous_stem=False):
        if footprint.geom_type != 'Polygon':
            return any(self.visible(g,layer,continuous_stem=continuous_stem) for g in getattr(footprint,'geoms',()) if g.area>0)
        changed = self.layer_pixels(footprint, layer)
        if changed is None:
            return False
        if continuous_stem:
            # Ignore the partially covered boundary pixels of the crop. A
            # horizontal knockout through the stem must not pass as two ends.
            rows = changed.any(axis=1)
            return bool(rows.any() and rows[1:-1].all())
        return bool(changed.any())
