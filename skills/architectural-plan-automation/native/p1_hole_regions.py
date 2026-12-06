"""Complete the P0 physical-hole census from independently measured bathroom cells."""

from shapely.geometry import Polygon
from shapely.ops import unary_union
from p0_holes import _validate_region, _xy
from p0_openings import _linework
from p1_kitchens import kitchen_clue, kitchen_coverage


def _kitchen_anchor(row):
    clue = kitchen_clue(row)
    return clue[1] if clue else None


def _boundary_strip(room, source):
    """Both native positioning lines and finished wall faces may delimit a survey region."""
    strips = []
    for handle in room['wallHandles']:
        wall = source.get(handle, {})
        for line, nx, ny, low, high in _linework([wall]):
            left, right = wall.get('wallLeft'), wall.get('wallRight')
            if left is not None and right is not None:
                low, high = -right, left
            if high > low:
                a,b=line.coords
                strips.append(Polygon([(p[0]+nx*d,p[1]+ny*d) for p,d in
                                       ((a,low),(b,low),(b,high),(a,high))]))
    return unary_union(strips).buffer(0.5)


def complete(evidence, bathrooms, source, *, pd1_targets=None):
    """Keep manual adoptions verbatim and add source cells only where uncovered."""
    rooms = bathrooms['rooms']
    manual = evidence.get('holeRegions', [])
    if not isinstance(manual, list):
        manual = []  # Keep the malformed original for the separate P0 basis diagnostic.
    result = list(manual)
    issues = []
    def issue(kind, obj, detail):
        issues.append(dict(check='pd-'+kind, object=obj, detail=detail))

    sources = {str(row['handle']).upper():row for row in source}
    known = {}
    covered = set()
    kitchens = []
    def floor_matches(a,b):
        return a is None or b is None or str(a)==str(b)
    shapes = {r['id']:Polygon(r['polygon'], r.get('interiors', [])) for r in rooms}
    strips = {r['id']:_boundary_strip(r,sources) for r in rooms}
    room_cores = {rid:shape.difference(strips[rid]).buffer(-0.5) for rid,shape in shapes.items()}
    for reg in manual:
        if _validate_region(reg, sources, known):
            # Leave an explicitly pending, or malformed, but locatable area
            # open. Its existing P0 finding survives without a second adoption.
            if isinstance(reg,dict) and isinstance(reg.get('polygon'),list):
                points=[_xy(p) for p in reg['polygon']]
                if len(points)>=3 and all(p is not None for p in points):
                    boundary=Polygon(points)
                    if boundary.is_valid:
                        covered.update(r['id'] for r in rooms if floor_matches(reg.get('floor'),r.get('floor'))
                                       and boundary.intersects(room_cores[r['id']]))
            continue
        known[reg['id']] = reg
        shape = Polygon(reg['polygon'], reg.get('interiors', []))
        expected = reg['expected']
        if set(expected) & {'PD2','PD3'}:
            kitchens.append((reg,shape))
        hits = [r for r in rooms if floor_matches(reg['floor'],r.get('floor'))
                and shape.intersects(room_cores[r['id']])]
        if not hits:
            continue
        if 'PD1' not in expected or len(hits) > 1:
            issue('region-topology',reg['id'],'已核分区与原墙卫生间用途或隔墙冲突：'+', '.join(r['id'] for r in hits))
        else:
            rid = hits[0]['id']
            if rid in covered:
                issue('region-topology',reg['id'],'同一原墙卫生间重复登记了独立分区：'+rid)
            extra = shape.difference(shapes[rid].buffer(0.5)).difference(strips[rid])
            missing = room_cores[rid].difference(shape.buffer(0.5))
            if not extra.buffer(-0.5).is_empty or not missing.buffer(-0.5).is_empty:
                issue('region-topology',reg['id'],'登记的卫生间边界与原墙围合边界不一致：'+rid)
            elif pd1_targets is not None:
                pd1_targets[reg['id']] = hits[0]['expectedPlacements']
        covered.update(r['id'] for r in hits)

    added = False
    for room in rooms:
        if room['id'] in covered:
            continue
        # A dark/unresolved room has no approved number or outlet location.
        # Its independent P1 decision issue remains active.
        targets = room['expectedPlacements']
        if not targets:
            continue
        hosts = sorted({t['wall'] for t in targets})
        region_id='原图卫生间 '+room['id']
        result.append(dict(id=region_id,floor=room.get('floor') or '未标层模型区',
            polygon=room['polygon'],interiors=room.get('interiors', []),
            sourceHandles=room['wallHandles'],expected={'PD1':1},hostWallsByCode={'PD1':hosts},
            basis='原图天正墙闭合空间、独立房名或洁具与可核排风位置'))
        if pd1_targets is not None:
            pd1_targets[region_id] = targets
        added = True
    issues.extend(kitchen_coverage(source, rooms, kitchens, evidence))
    return (dict(evidence,holeRegions=result) if added and isinstance(evidence.get('holeRegions', []), list)
            else evidence), issues
