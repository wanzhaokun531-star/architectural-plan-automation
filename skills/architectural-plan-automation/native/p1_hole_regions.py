"""Complete the P0 physical-hole census from independently measured bathroom cells."""
import re

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from p0_holes import _floor, _pending_basis, _validate_region, _xy
from p0_openings import _linework
from p1_rooms import _source_anchor


def _kitchen_anchor(row):
    anchor = _source_anchor(row)
    if anchor and anchor[1] in ('厨房','西厨','中厨') and anchor[2]:
        return anchor[2]
    if (row.get('type') != 'AcDbBlockReference' or str(row.get('space','')).lower() in ('paper','paperspace')
            or any(word in str(row.get('layer','')).upper() for word in ('图例','图签','图框','表格','SHEET_TEMPLATE'))):
        return None
    props = (row.get('geometry') or {}).get('dynamicProperties') or {}
    states = [str(v) for k,v in props.items() if '可见性' in k or 'visibility' in k.lower()]
    name = ' '.join(states) if states else str(row.get('effectiveBlockName') or row.get('blockName') or '')
    if re.search(r'燃气灶|煤气炉|燃气炉|gas cooktop|gas hob', name, re.I):
        grips = row.get('grips') or []
        return _xy(grips[0]) if grips else None
    return None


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
    if not rooms or not isinstance(manual, list):
        return evidence, []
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
    if added and evidence.get('noWetAreas'):
        issue('wet-area-conflict','厨卫','已声明无湿区的范围须与原图识别的卫生间重新核对。')
    kitchen_points = [(row, p) for row in source if (p:=_kitchen_anchor(row)) is not None]
    for row, point in kitchen_points:
        if not any(floor_matches(reg['floor'],_floor(row)) and shape.distance(Point(point))<=0.5
                   for reg,shape in kitchens):
            issue('kitchen-coverage',row['handle'],'原图厨房或燃气灶未被独立核定的厨房孔数区域覆盖。')
    if added and not kitchens and not kitchen_points:
        no_kitchens = evidence.get('noKitchens') or {}
        levels = {_floor(row) for row in source if row.get('type')=='TDbWall'} - {None}
        stated = no_kitchens.get('floors') if isinstance(no_kitchens,dict) else None
        basis = no_kitchens.get('basis') if isinstance(no_kitchens,dict) else None
        if (not isinstance(stated,list) or not stated or not all(type(fl) in (int,str) and str(fl).strip() for fl in stated)
                or not levels<={str(fl) for fl in stated}
                or not isinstance(basis,str) or not basis.strip() or _pending_basis(basis)):
            issue('kitchen-coverage','厨房','卫生间已按原墙核定，厨房孔数或逐层无厨房的独立依据待核。')
    return (dict(evidence,holeRegions=result) if added else evidence), issues
