"""Identify plotted numeric dimension text from complete, local, font-matched ink runs."""
from functools import lru_cache
import math
from pathlib import Path
import re

from shapely import affinity
from shapely.geometry import LineString
from shapely.ops import unary_union

from plan_runtime_identity import digest


class DimensionInk:
    def __init__(self, resource):
        self.font = None
        if not isinstance(resource, dict) or not resource.get('path'):
            return
        path = Path(resource['path'])
        try:
            from ezdxf.fonts.shapefile import ShapeFileException, readfile
        except ImportError:
            return
        try:
            if path.name.lower() == 'simplex.shx' and digest(path) == str(resource.get('sha256', '')).upper():
                self.font = readfile(str(path))
        except (OSError, ShapeFileException, ValueError):
            return
        self.outline = lru_cache(maxsize=256)(self.outline)

    def outline(self, value):
        if self.font is None:
            return None
        paths = self.font.render_text(value)
        lines = [list(part.flattening(.05)) for part in paths.sub_paths()]
        return unary_union([LineString(pts) for pts in lines if len(pts) > 1])

    def identify(self, value, footprint, candidates, layers):
        if not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?', value) or footprint.geom_type != 'Polygon':
            return ()
        edges = list(footprint.minimum_rotated_rectangle.exterior.coords)
        lengths = [math.dist(a, b) for a, b in zip(edges, edges[1:])]
        # Allow a nearby baseline shift for the search only. A halo never establishes ownership.
        halo = min(.65, .22 * min(lengths))
        search = footprint.buffer(halo)
        nearby = [s for s in candidates if re.sub(r'^(?:\$\d+\$)+','',s.layer).casefold() in layers and search.covers(s.shape)]
        runs = []
        text = sorted((s for s in nearby if getattr(s, 'character', '')), key=lambda s:(s.seqno, s.char_index))
        for i in range(len(text) - len(value) + 1):
            group = text[i:i+len(value)]
            if (''.join(s.character for s in group) == value
                    and all(a.seqno == b.seqno and b.char_index == a.char_index+1 for a,b in zip(group,group[1:]))):
                runs.append(group)
        outline = self.outline(value)
        if outline is not None and not outline.is_empty:
            vectors = sorted((s for s in nearby if getattr(s,'drawing',{}).get('type') == 's'),
                             key=lambda s:s.drawing['seqno'])
            for i in range(len(vectors) - len(value) + 1):
                group = vectors[i:i+len(value)]
                if any(a.drawing['seqno']+1 != b.drawing['seqno'] for a,b in zip(group,group[1:])):
                    continue
                actual = unary_union([s.shape for s in group])
                if self._matches(outline, actual, footprint, edges, halo):
                    runs.append(group)
        return tuple(runs[0]) if len(runs) == 1 else ()

    @staticmethod
    def _matches(outline, actual, footprint, edges, halo):
        # Test only the four native box directions. Fit a single translation and scale
        # across the full word, retaining glyph order, spacing and stroke topology.
        for a,b in zip(edges, edges[1:]):
            angle = math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))
            aligned = affinity.rotate(actual,-angle,origin=(0,0))
            region = affinity.rotate(footprint,-angle,origin=(0,0)).bounds
            bounds=aligned.bounds
            if max(abs(u-v) for u,v in zip(region,bounds)) > halo:
                continue
            x,y,xx,yy = outline.bounds
            w,h = bounds[2]-bounds[0],bounds[3]-bounds[1]
            if min(xx-x,yy-y,w,h) <= 0:
                continue
            reference = affinity.affine_transform(outline,[w/(xx-x),0,0,-h/(yy-y),bounds[0]-w*x/(xx-x),bounds[3]+h*y/(yy-y)])
            # Plotter vertex quantization can move a stroke by a fraction of its pen width.
            tol = min(.10,.04*h)
            if reference.hausdorff_distance(aligned) <= tol and abs(reference.length-aligned.length) <= .06*reference.length:
                return True
        return False
