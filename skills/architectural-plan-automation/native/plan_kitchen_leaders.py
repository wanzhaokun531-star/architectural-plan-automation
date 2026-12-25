"""Same-wall PD2 / PD3: retain the hole centres, route only the annotation."""
from collections import defaultdict
from math import dist, hypot, isfinite


def host(item):
    return str(item.get('wallHandle') or item.get('wall') or '').strip().upper()


def groups(holes):
    by_wall = defaultdict(list)
    for h in holes:
        if h.get('code') in ('PD2', 'PD3') and not h.get('pending') and host(h):
            by_wall[str(h.get('floor')), host(h)].append(h)
    return {k: v for k, v in by_wall.items() if {h['code'] for h in v} == {'PD2','PD3'}}


def vector(grips):
    if not grips or len(grips) < 2 or not all(p and len(p) >= 2 for p in grips[:2]):
        return None
    dx, dy = (grips[1][k] - grips[0][k] for k in (0, 1))
    size = hypot(dx, dy)
    if not isfinite(size) or size <= 1e-6:
        return None
    return (dx / size, dy / size)


def parallel(directions):
    # Compare direction rather than slopes, including vertical and reversed lines.
    if not directions or not all(directions):
        return False
    return all(dist(directions[0], d) < 1e-4 for d in directions[1:])


def outward(wall, holes, evidence, unit):
    """Use only the declared kitchen side of this actual wall, never screen left/right."""
    from shapely.geometry import Point, Polygon, LineString
    if not wall or not all(h.get('point') for h in holes):
        return None
    a = wall.get('wallStart') or wall.get('start')
    b = wall.get('wallEnd') or wall.get('end')
    t = vector([a,b])
    if not t:
        return None
    span = LineString([a[:2],b[:2]])
    signs = set()
    for hole in holes:
        p = hole['point']
        half = max(float(wall.get(k) or 0) for k in ('left','right','wallLeft','wallRight'))
        if span.distance(Point(p[:2])) > half + 2 / unit:
            return None
        sides = set()
        for region in (evidence or {}).get('holeRegions', ()):
            if str(region.get('floor')) != str(hole.get('floor')) or region.get('kind') != 'kitchen':
                continue
            walls = (region.get('hostWallsByCode') or {}).get(hole['code']) or region.get('sourceHandles', ())
            if host(hole) not in {str(w).upper() for w in walls} or len(region.get('polygon') or ()) < 3:
                continue
            area = Polygon(region['polygon'])
            if not area.is_valid or area.distance(Point(p[:2])) > half + 2 / unit:
                continue
            for sign in (-1, 1):
                offset = sign * (2 * half + 10 / unit)
                if area.contains(Point(p[0]-t[1]*offset, p[1]+t[0]*offset)):
                    sides.add(sign)
        if len(sides) != 1:
            return None
        signs.update(sides)
    if len(signs) != 1:
        return None
    sign = signs.pop()
    return (t[1]*sign, -t[0]*sign)


def _shapes(p, elbow, unit):
    from shapely.geometry import LineString, box
    x,y = elbow[:2]
    hand = 1 if x-p[0] > 30 else -1  # NativeConstructionDepth.PositionDepthCallout
    end = [x+hand*610/unit,y]
    return (LineString([p[:2],elbow[:2],[x+hand*155/unit,y]]),
            box(x+hand*145/unit,y-165/unit,x+hand*690/unit,y+165/unit), end)


def _choose(plan, basis, targets, normal, unit):
    from shapely.geometry import LineString, Polygon, box
    from plan_annotation_layout import _caption_box
    obstacles = [_caption_box(c,box) for c in plan.get('captions',())
                 if c.get('number') and len(c.get('endpoints') or ()) == 2]
    slots = (basis.get('indoorAC') or {}).get('slots') or {}
    selected = {sys.get('selectedSlot') for sys in (plan.get('outdoorPlacement') or {}).get('systems',())}
    obstacles.extend(Polygon(slot['frame']) for key,slot in slots.items()
                     if slot.get('frame') and (key in selected or slot.get('reserved')))
    axes = [LineString([l['a'][:2],l['b'][:2]]) for l in plan.get('lines',()) if l.get('a') and l.get('b')]
    for other in plan['kitchenBathHoles']:
        if any(other is target for target in targets):
            continue
        lead = other.get('leader') or ()
        if len(lead) >= 2:
            obstacles.extend(_shapes(*lead[:2],unit)[:2])
    # Trial as one group. Do not accept a partial rewrite when the second label fails.
    nx,ny = normal
    for slope in (0, .25, -.25, .5, -.5, .75, -.75):
        for size in (450,600,800,1000,1200,1450,1700):
            placed, shapes = [], []
            for target in targets:
                p = target['point'][:2]
                bend = [p[0]+(nx-ny*slope)*size/unit,p[1]+(ny+nx*slope)*size/unit]
                leg,label,end = _shapes(p,bend,unit)
                if any(min(label.distance(o),leg.distance(o))*unit < 50 for o in obstacles+shapes):
                    break
                if any(label.distance(o)*unit < 50 for o in axes):
                    break
                shapes.extend((leg,label))
                placed.append([p,bend,end])
            if len(placed) == len(targets):
                return placed
    return None


def route(plan, basis, evidence):
    """Operate on prepared writer copies only. Never change approved decisions or wall geometry."""
    depth = basis.get('constructionDepth') or {}
    unit = float(depth.get('mmPerUnit') or 1)
    walls = {str(w['handle']).upper():w for floor in (basis.get('wallHeights') or {}).get('floors',())
             for w in floor.get('walls',())}
    result = []
    for (floor,wall), holes in groups(depth.get('kitchenBathHoles',())).items():
        rec = dict(floor=floor,wall=wall,codes=[h['code'] for h in holes],status='pending')
        result.append(rec)
        normal = outward(walls.get(wall), holes, evidence, unit)
        if not normal:
            rec['reason'] = '缺少唯一可核的厨房内外侧'
            continue
        matches = [[t for t in plan.get('kitchenBathHoles',()) if t.get('code') == h['code']
                    and t.get('point') and dist(t['point'][:2],h['point'][:2])*unit <= .1] for h in holes]
        if any(len(group)!=1 for group in matches) or len({id(group[0]) for group in matches}) != len(holes):
            rec['reason'] = '孔位未唯一对应'
            continue
        targets = [group[0] for group in matches]
        rec['before'] = [t.get('leader') for t in targets]
        dirs = [vector(h.get('leader')) for h in holes]
        if parallel(dirs) and sum(x*y for x,y in zip(dirs[0],normal)) > 1e-4:
            rec['status'] = 'retained'
            continue
        if any(h.get('leaderLocked') for h in holes):
            rec['reason'] = '锁定引线与同墙规则冲突'
            continue
        routes = _choose(plan,basis,targets,normal,unit)
        if routes is None:
            rec['reason'] = '同墙引线未找到可用位置'
            continue
        for t,leader in zip(targets,routes):
            t.update(leader=leader, labelAt=leader[-1])
        rec.update(status='routed',after=routes)
    return result
