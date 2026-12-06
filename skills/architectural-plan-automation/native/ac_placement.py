"""Spatial constraints and assignment of outdoor AC positions on measured candidate walls."""
from dataclasses import dataclass
from itertools import combinations
import math

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union

from p0_openings import _external_boundaries, _linework
from p1_rooms import _source_anchor, noded_wall_network
from p2_ac_review import floor_id


FACADES = ('existing', 'rear', 'side', 'front-recess')
EPS_MM = 1e-8


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def floor_of(system):
    levels = {floor_id(r) for r in system['rooms']}
    _require(len(levels) == 1 and None not in levels, '一组直穿空调须明确服务于同一楼层')
    return levels.pop()


def _signed_distance(point, hole, unit_normal):
    return sum((c - h) * n for c, h, n in zip(point, hole, unit_normal))


def outward_geometry(system, choice, frame):
    normal = choice['normal']
    length = math.hypot(*normal)
    normal = tuple(c/length for c in normal)
    hole = choice['hole']
    _require(_signed_distance(system['target'], hole, normal) < 0 and
             max(_signed_distance(p, hole, normal) for p in choice['body']) < 0 and
             min(_signed_distance(p, hole, normal) for p in frame.exterior.coords) > 0,
             '外法向、房内服务点及内外机须分别对应穿孔墙的内外侧')
    if system.get('roomBoundary'):
        _require(frame.disjoint(Polygon(system['roomBoundary'])), '外机落入室内房间范围')


def floor_model(rows, floor, project):
    """Unknown layer floors use original XY, as in side-by-side storey drawings."""
    local = [row for row in rows if floor_id(row) in (None, floor)]
    segments = _linework(local)
    # P0 junction tolerances are in native millimetres. For other units only
    # use positive evidence from precisely connected native wall segments.
    net = (noded_wall_network(segments,local) if project.get('mmPerUnit',1)==1
           else unary_union([w[0] for w in segments]))
    _, enclosed, _, _ = _external_boundaries(local, {}, noded_network=net)
    cells = list(polygonize(net))
    wall_rows = [row for row in local if row.get('type') == 'TDbWall'
                 and len(row.get('grips', ())) >= 2 and row['grips'][0][:2] != row['grips'][1][:2]]
    walls = {r['handle']: LineString([p[:2] for p in r['grips'][:2]]) for r in wall_rows}
    holes = [LineString([p[:2] for p in r['grips'][1:3]]) for r in local
             if r.get('type') in ('TDbOpening','TDbCornerWin') and len(r.get('grips', ())) >= 3]
    return {row['handle']: row for row in local}, walls, holes, enclosed, cells


def service_cell(system, model):
    """Bind the air target to independently polygonized walls and original room anchors."""
    records, _, _, _, cells = model
    def locate(point):
        matches = [i for i,c in enumerate(cells) if c.contains(Point(point))]
        return matches[0] if len(matches)==1 else None

    located = set()
    for room in system['rooms']:
        native = records.get(room.get('handle'), {})
        anchor = _source_anchor(native)
        observed = anchor[2] if anchor else None
        if not observed and native.get('bounds') and native.get('layer')=='A-房间名称':
            observed = box(*native['bounds'][0][:2], *native['bounds'][1][:2]).centroid.coords[0]
        positions = {locate(p) for p in (observed, room.get('point')) if p is not None} - {None}
        _require(len(positions)<=1, '原生房名与登记房间点落在隔墙两侧')
        located.update(positions)
    target = locate(system['target'])
    if target is None:
        _require(not located, '送风目标越出原生房名所属的墙围合空间')
        return None, '原生墙网未对该房服务点形成唯一围合，机身及穿孔墙的房间归属待核。'
    _require(not located or target in located, '送风目标与服务房名隔墙分属不同房间')
    return cells[target], (None if located else '仅能由服务点定位原生墙围合，房名点尚待核实。')


def check_room_fit(cell, choice, wall, scale):
    if cell is None:
        return
    tolerance = .05/scale
    _require(cell.buffer(tolerance).covers(Polygon(choice['body'])), '室内机越出服务房间的原生墙围合')
    _require(cell.boundary.distance(Point(choice['hole'])) <= tolerance and
             wall.intersection(cell.boundary.buffer(tolerance)).length > 5*tolerance,
             '穿孔位置或候选墙段不属于服务房间的原生墙边界')


def rear_wall_reviewed(system, review, model, front, scale):
    if not str(review.get('reason','')).strip():
        return False
    wall = model[1].get(review.get('wall'))
    if wall is None:
        return False
    anchor = Point(system['target'])
    rooms = [cell for cell in model[4] if cell.contains(anchor)]
    if len(rooms)!=1:
        return False
    threshold = .05/scale
    contact = wall.intersection(rooms[0].boundary.buffer(threshold))
    # Only an extended part of this room boundary qualifies. Merely touching
    # the corner of an adjacent room is insufficient.
    if contact.length <= 5*threshold:
        return False
    point = contact.interpolate(.5,normalized=True)
    return rear_offset(point, anchor.coords[0], front, scale) > 0


def _verified_recess(records, spec, frame, tolerance):
    boundary = Polygon(spec['boundary'])
    handles = spec.get('evidence')
    handles = handles if isinstance(handles, list) else [handles]
    for handle in handles:
        row = records.get(handle)
        if not row:
            continue
        points = row.get('vertices') or (row.get('geometry') or {}).get('vertices')
        if not points:
            points = row.get('grips') if row.get('type') in ('TDbWall','AcDbLine') else None
            points = points[:2] if points else None
        if not points or len(points)<2:
            continue
        coords = [p[:2] for p in points]
        if row.get('closed') or (row.get('geometry') or {}).get('closed'):
            actual = Polygon(coords)
            if actual.is_valid and actual.hausdorff_distance(boundary) <= tolerance and actual.buffer(tolerance).covers(frame):
                return 'closed-platform' if _platform_name(row) else 'outline'
        for a,b in zip(coords,coords[1:]):
            edge = LineString((a,b))
            if edge.length <= tolerance:
                continue
            tangent = tuple((y-x)/edge.length for x,y in zip(a,b))
            side = spec['sideNormal']
            normal_dot = sum(t*n for t,n in zip(tangent,side))/math.hypot(*side)
            if abs(normal_dot) < .001 and edge.intersection(boundary.boundary.buffer(tolerance)).length > 5*tolerance:
                # An open side railing corroborates the side of the recess.
                # It does not establish that a closed interior cell is open air.
                return 'side-edge'
    return False


def _platform_name(record):
    name = ' '.join(str(record.get(k,'')) for k in ('layer','blockName','effectiveBlockName')).upper()
    if any(k in name for k in ('室内机','挂机','柜机','套管','留洞','引注')):
        return False
    return any(k in name for k in ('空调板','空调机位','空调位','室外机','外机','低位空调','高位空调',
                                   '阳台','平台','BALCONY','PLATFORM'))


def _platform_label(record, outline, tolerance):
    if not record:
        return False
    geom = record.get('geometry') or {}
    text = [p.get('value','') for p in record.get('parts',()) if p.get('kind')=='text']
    text += [geom.get('value',''), *(p.get('value','') for p in geom.get('children',()))]
    if not any(str(t).strip().upper() in ('空调板','空调机位','空调位','阳台','设备平台','室外机','AC') for t in text):
        return False
    pts = record.get('grips') or []
    p = record.get('textInsertion') or geom.get('position') or (pts[0] if pts else None)
    return p is not None and outline.buffer(tolerance).covers(Point(p[:2]))


def _check_platform(record, frame, tolerance, label=None, reuse=False):
    _require(record and len(record.get('bounds', ())) == 2, '既有机位缺少本层原生实物')
    geom = record.get('geometry') or {}
    points = record.get('vertices') or geom.get('vertices')
    frames = [p['points'] for p in record.get('acParts', ()) if p.get('kind') == 'frame' and p.get('closed')]
    if frames and reuse:
        _require(any(Polygon(p).hausdorff_distance(frame) <= tolerance for p in frames), '复用外机的实物外框与候选不符')
        _require(any(p.get('value')=='AC' for p in record['acParts']), '复用外机缺少 AC 标识')
        return True
    allowed = record.get('type') in ('AcDbBlockReference','AcDbPolyline','AcDb2dPolyline','TDbSlab')
    _require(allowed, '平台或既有外机句柄所指对象类型不符')
    layer = str(record.get('layer','')).casefold()
    if not _platform_name(record):
        _require(layer != 'defpoints' and not any(word in layer for word in ('家具','标注','图框','尺寸')),
                 '机位句柄指向家具、标注或辅助框，不能作为既有平台')
    if points and (record.get('closed') or geom.get('closed')):
        outline = Polygon([p[:2] for p in points])
    else:
        _require(_platform_name(record),'无法由原生对象识别平台或既有外机')
        outline = box(*record['bounds'][0][:2], *record['bounds'][1][:2])
    _require(outline.is_valid and outline.buffer(tolerance).covers(frame), '原机位记录与可用槽位不符')
    _require(_platform_name(record) or _platform_label(label,outline,tolerance),
             '普通闭合轮廓缺少原生平台或既有外机身份凭据')
    return bool(points)


def check_wall(project, choice, pipe, frame, model, rank):
    records, walls, openings, enclosed, _ = model
    scale = project.get('mmPerUnit', 1)
    tolerance = .05 / scale
    slot = project['slots'][choice['slot']]
    native_platform = False
    for key in ('host','reuseBlock'):
        if slot.get(key):
            measured = _check_platform(records.get(slot[key]),frame,tolerance,
                                       label=records.get(slot.get('platformLabelHandle')),reuse=(key=='reuseBlock'))
            native_platform = native_platform or measured
    wall = walls.get(choice['wall'])
    hole = Point(choice['hole'])
    _require(wall is not None and wall.distance(hole) < tolerance, '管孔偏离本层原生实墙')
    _require([key for key, line in walls.items() if line.intersects(pipe)] == [choice['wall']], '连接管穿墙数错误')
    a,b = wall.coords
    normal = choice['normal']
    cosine = sum((y-x)*n for x,y,n in zip(a,b,normal)) / (wall.length * math.hypot(*normal))
    _require(abs(cosine) < .001, '斜穿墙面')
    radius = project['holes'][choice['kd']]['diameterMM']/(2*scale)
    _require(not any(pipe.distance(opening) <= radius for opening in openings), '连接管或套管遇门窗洞')
    recess = False
    if rank == 3:
        recess = _verified_recess(records,slot['balconySide'],frame,tolerance)
        _require(recess,'正立面凹口缺少与边界相符的原生阳台侧边或闭合轮廓')
    if not native_platform and recess != 'closed-platform' and not enclosed.is_empty:
        _require(not (enclosed.contains(hole) and enclosed.boundary.distance(hole) > tolerance)
                 and not enclosed.contains(frame.representative_point()), '实测墙网显示机位位于室内或穿孔墙为内隔墙')


@dataclass(eq=False)
class Option:
    system: int
    floor: str
    choice: dict
    pipe: LineString
    edge: tuple
    frame: Polygon
    rank: int
    rear_mm: float
    length_mm: float
    detail: dict
    cost: tuple = ()

    @property
    def slot(self):
        return self.choice['slot']


def rear_offset(frame, target, front, scale):
    normal_length = math.hypot(*front)
    return -_signed_distance(frame.centroid.coords[0], target, [n/normal_length for n in front]) * scale


def cost_options(options):
    # Compare along each room's own side facade. The relative loss also works
    # when one of two rooms has to give up a shared rear or existing position.
    furthest = max((c.rear_mm for c in options if c.rank == 2), default=0.0)
    for c in options:
        c.cost = (int(c.rank > 0), int(c.rank > 1), int(c.rank > 2),
                  furthest-c.rear_mm if c.rank == 2 else 0.0, c.length_mm)
    return sorted(options, key=lambda c: c.cost)


def conflict(a, b, scale, threshold):
    if a.slot == b.slot:
        return '同一槽位已分配'
    if a.floor == b.floor:
        gap = a.frame.distance(b.frame)*scale
        if gap + EPS_MM < threshold:
            return f'同层外机 {b.slot} 轮廓净距 {gap:.6f} mm，小于 {threshold:g} mm'
    return None


def _sum_cost(a, b):
    return tuple(x+y for x,y in zip(a,b))


def _solve_group(options, conflicts):
    """Exact lexicographic optimum; the cheapest remaining choices bound each branch."""
    options = sorted(options, key=len)
    zero = (0,0,0,0.,0.)
    suffix = [zero] * (len(options)+1)
    for i in reversed(range(len(options))):
        suffix[i] = _sum_cost(options[i][0].cost, suffix[i+1])
    best_cost, best = None, []

    def search(i, score, selected):
        nonlocal best_cost, best
        if best_cost is not None and _sum_cost(score, suffix[i]) >= best_cost:
            return
        if i == len(options):
            best_cost, best = score, list(selected)
            return
        for c in options[i]:
            if conflicts[c].isdisjoint(selected):
                search(i+1, _sum_cost(score, c.cost), selected + [c])

    search(0, zero, [])
    return best


def allocate(by_system, scale, threshold):
    options = [cost_options(group) for group in by_system]
    conflicts = {c: set() for group in options for c in group}
    neighbors = {i: set() for i in range(len(options))}
    example = {}
    for i,j in combinations(range(len(options)),2):
        for a in options[i]:
            for b in options[j]:
                reason = conflict(a,b,scale,threshold)
                if reason:
                    conflicts[a].add(b)
                    conflicts[b].add(a)
                    neighbors[i].add(j)
                    neighbors[j].add(i)
                    example[i] = f'{a.slot} / {b.slot}：{reason}'
    result = []
    remaining = set(neighbors)
    while remaining:
        first = min(remaining)
        group, queue = set(), [first]
        while queue:
            i = queue.pop()
            if i not in group:
                group.add(i)
                queue.extend(neighbors[i]-group)
        remaining -= group
        chosen = _solve_group([options[i] for i in sorted(group)], conflicts)
        _require(chosen, '候选槽位争用或同层机身净距不足，须补充候选。' + example.get(first,''))
        result.extend(chosen)
    return sorted(result, key=lambda c: c.system)
