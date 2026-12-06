"""Measure visible non-AC ink in projected label footprints in a layered CAD print."""
import re

import numpy as np
import pymupdf
from PIL import Image, ImageDraw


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

    def measure(self, page, corners):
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
        return dict(coverage='measured',otherLayerPixels=int(dark.sum()),visibleOtherLayerPixels=int(remains.sum()))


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

