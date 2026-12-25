"""Spatial constraints and assignment of outdoor AC positions on measured candidate walls."""
from dataclasses import dataclass
from itertools import combinations
import math

from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import polygonize, unary_union

from p0_openings import _external_boundaries, _linework, opening_spans
from p1_rooms import _source_anchor, noded_wall_network
from p2_ac_review import floor_id


FACADES = ('existing', 'rear', 'side', 'front-recess', 'front-trial')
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
    # Explicit survey exception for service zoning only. Host strips remain unextended.
    corners=project.get('serviceCorners',[])
    if corners:
        if project.get('mmPerUnit',1)!=1:raise ValueError('空调墙端复核需要毫米单位')
        measured={r['handle']:r for r in local if r.get('type')=='TDbWall'}
        for rule in corners:
            if str(rule['floor'])!=str(floor):continue
            a,b=[measured[h] for h in rule['walls']]
            x,y=([p[:2] for p in w['grips'][:2]] for w in (a,b))
            p,q=min(((p,q) for p in x for q in y),key=lambda pair:math.dist(*pair))
            gap=math.dist(p,q)
            if (not rule.get('basis') or not 0<gap<=min(a['wallTotalWidth'],b['wallTotalWidth'])
                    or abs(gap-rule['axisGapMM'])>.1 or LineString(x+[q]).convex_hull.area>.1
                    or abs(sum((x[0][i]-x[1][i])*(y[0][i]-y[1][i]) for i in (0,1)))>.1):
                raise ValueError('机位分析墙端缺口不符')
            from shapely.ops import nearest_points
            link=[nearest_points(net,Point(t))[0] for t in (p,q)]
            if any(Point(t).distance(n)>.1 for t,n in zip((p,q),link)):raise ValueError('墙网端点偏差')
            net=unary_union([net,LineString(link)])
    _, enclosed, _, _ = _external_boundaries(local, {}, noded_network=net)
    cells = list(polygonize(net))
    wall_rows = [row for row in local if row.get('type') == 'TDbWall'
                 and len(row.get('grips', ())) >= 2 and row['grips'][0][:2] != row['grips'][1][:2]]
    walls = {r['handle']: LineString([p[:2] for p in r['grips'][:2]]) for r in wall_rows}
    holes = [span for row in local for span in opening_spans(row)]
    return {row['handle']: row for row in local}, walls, holes, enclosed, cells


def service_cell(system, model):
    """Bind the air target to independently polygonized walls and original room anchors."""
    if not isinstance(model, (list, tuple)) or len(model) < 5 or model[0] is None:
        return None, None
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
    target_pt = system.get('target') or (system.get('rooms') or [{}])[0].get('point')
    _require(target_pt is not None, '空调系统缺少房间目标参考点 target')
    target = locate(target_pt)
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


def _verified_recess(records, spec, frame, tolerance, *, max_side_distance=None):
    boundary = Polygon(spec['boundary'])
    handles = spec.get('evidence')
    handles = handles if isinstance(handles, list) else [handles]
    for handle in handles:
        if not isinstance(handle, str) or not handle:
            continue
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
        if len(coords) >= 3 and (row.get('closed') or (row.get('geometry') or {}).get('closed')):
            actual = Polygon(coords)
            if (max_side_distance is None and actual.is_valid and
                    actual.hausdorff_distance(boundary) <= tolerance and actual.buffer(tolerance).covers(frame)):
                return 'closed-platform' if _platform_name(row) else 'outline'
            if max_side_distance is not None and coords[-1] != coords[0]:
                coords.append(coords[0])
        for a,b in zip(coords,coords[1:]):
            edge = LineString((a,b))
            if edge.length <= tolerance:
                continue
            # A nearby horizontal segment cannot vouch for a distant vertical one.
            if max_side_distance is not None and edge.distance(frame) >= max_side_distance:
                continue
            tangent = tuple((y-x)/edge.length for x,y in zip(a,b))
            side = spec['sideNormal']
            if not math.hypot(*side):
                return False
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


def bed_zones(system):
    """Only verified bed roles bind an otherwise generic no-blow zone to a bed."""
    roles = list(system.get('reviewedRoles', {}).values())
    beds = [box(*v['bounds']) for v in roles if v.get('role') == '床' and v.get('bounds')]
    if not beds:
        return []
    return beds + [zone for zone in map(Polygon, system.get('noBlow', ()))
                   if any(zone.intersects(bed) for bed in beds)]


def check_bed(system, body, pipe):
    for zone in bed_zones(system):
        _require(body.disjoint(zone), '机身压床头或床位保护区')
        _require(pipe is None or pipe.disjoint(zone), '接管经过床头或床位保护区')


def check_mount(choice,body,records,openings,scale):
    h=choice.get("mountWall")
    from indoor_ac import _wall_strip
    opposite=choice.get('oppositeMount')
    if choice.get('directMount') or opposite:
        key=opposite or choice['directMount']
        _require(not h and key in records and bool(opposite)==(key!=choice['wall']) and
                 (not opposite or not choice.get('directMount') and choice['air']==choice['normal']),
                 '直挂宿主不匹配')
        solid=_wall_strip(records[key])[0]
        pts=list(body.exterior.coords)
        back=min([LineString(pair) for pair in zip(pts,pts[1:])],
                 key=lambda e:sum(v*n for v,n in zip(e.centroid.coords[0],choice['air'])))
        _require(solid.boundary.buffer(.1/scale).covers(back) and body.intersection(solid).area<.1
                 and all(back.distance(span)>max(records[key]['wallLeft'],records[key]['wallRight'])+.05/scale for span in openings),
                 '直挂机背未全长贴实墙或占用洞口')
        return
    if not h:return
    strip=_wall_strip(records.get(h))
    _require(h!=choice['wall'] and strip is not None,'内墙端部安装缺原生宿主墙')
    nx,ny=choice['normal']
    _require(abs(nx*strip[2][0]+ny*strip[2][1])<.001,'安装墙与穿孔外墙不垂直')
    edges=[LineString([a,b]) for a,b in zip(body.exterior.coords,list(body.exterior.coords)[1:])]
    back=min(edges,key=lambda edge:sum(a*b for a,b in zip(edge.centroid.coords[0],choice['air'])))
    hosts=[h,*choice.get("mountContinuations",[])]
    _require(len(set(hosts))==len(hosts),"重复的安装墙段")
    solids=[]
    for key in hosts:
        wall=_wall_strip(records.get(key))
        _require(key!=choice["wall"] and wall is not None and
                 abs(nx*wall[2][0]+ny*wall[2][1])<.001 and
                 wall[0].boundary.buffer(.05/scale).intersection(back).length*scale>1,
                 "机背续接墙缺实测共面支承")
        solids.append(wall[0])
    ref=choice.get('overheadBacking')
    if ref:
        from shapely.ops import snap
        r=records.get(ref['handle'],{})
        geom=r.get('geometry') or r
        vertices=geom.get('vertices') or r.get('vertices') or []
        _require(r.get('type')=='AcDbPolyline' and r.get('layer')=='A-AC-SUPPORT'
                 and len(vertices) in (4,5) and geom.get('closed',r.get('closed',False))
                 and not any(geom.get('bulges',[])) and ref.get('basis') and ref.get('reviewOnly') is True,
                 '高位支承缺闭合实测投影及试排说明')
        board=Polygon([v[:2] for v in vertices])
        _require(board.is_valid and board.area>0 and
                 board.hausdorff_distance(Polygon(ref['outline']))*scale<.1 and
                 board.equals(board.envelope) and board.intersection(solids[0]).area*scale*scale<1 and
                 board.boundary.buffer(.05/scale).intersection(back).length*scale>1 and
                 solids[0].boundary.buffer(.05/scale).intersection(board.boundary).length*scale>20,
                 '试排挂板未与安装墙及机背相接')
        solids.append(snap(board,solids[0],.01/scale))
    solid=unary_union(solids)
    _require(back.length>=max(e.length for e in edges)-.1/scale and solid.geom_type=="Polygon"
             and solid.boundary.buffer(.1/scale).covers(back)
             and body.intersection(solid).area*scale*scale<1,'挂机机背未全长贴合实墙')
    _require(all(back.distance(span)>max(records[h]['wallLeft'],records[h]['wallRight'])+.05/scale for span in openings),
             '挂机机背与洞口冲突')


def verified_outdoor_cell(model,frame,choice,spec,scale):
    """Only an adjacent measured balcony/terrace can host a proposed unit. No installation approval."""
    from indoor_ac import room_names
    records, walls, openings, envelope, cells=model
    label=spec.get('name','')
    if label not in ('阳台','生活阳台','露台','室外休闲区','室外休息区','设备平台') or not spec.get('sourceLabel'):
        return False
    hole=Point(choice['hole'])
    tol=.1/scale
    matches=[c for c in cells if c.buffer(tol).covers(frame) and c.boundary.distance(hole)<=tol
             and c.boundary.intersection(envelope.boundary).length*scale>=900]
    if len(matches)!=1:return False
    cell,=matches
    if not (any(c.boundary.intersection(cell.boundary).length*scale>=900 and c!=cell
                and c.buffer(tol).covers(Polygon(choice['body'])) for c in cells)):
        return False
    labels=[]
    for r in records.values():
        if r.get('type') not in ('TDbText','AcDbText','AcDbMText') or not r.get('bounds'):continue
        a,b=r['bounds']
        if not cell.contains(Point((a[0]+b[0])/2,(a[1]+b[1])/2)):continue
        values=room_names(r) or [(r.get('geometry') or {}).get('value','')]
        if label in values:labels.append(r['handle'])
        if any(any(term in t for term in ('卧室','主卧','卫生间','书房','客厅','厨房','餐厅','衣帽间','储藏','杂物间')) for t in values if t):
            return False
    if len(labels)!=1 or (spec['sourceLabel'] in records and labels[0]!=spec['sourceLabel']):return False
    return all(not frame.intersects(line) for line in walls.values())

def check_wall(project, choice, pipe, frame, model, rank):
    records, walls, openings, enclosed, _ = model
    from daily_space import obstruction
    conflicts=obstruction(pipe,records,project.get('fullHeightCabinets',[]))
    _require(not conflicts,'接管穿过通高柜 '+','.join(conflicts))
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
    check_mount(choice,Polygon(choice['body']),records,openings,scale)
    radius = project['holes'][choice['kd']]['diameterMM']/(2*scale)
    _require(not any(pipe.distance(opening) <= radius for opening in openings), '连接管或套管遇门窗洞')
    recess = False
    if rank == 3:
        corners=slot['frame']
        reach=max(math.dist(a,b) for a,b in zip(corners,corners[1:]+corners[:1]))
        recess = _verified_recess(records,slot['balconySide'],frame,tolerance,max_side_distance=reach)
        _require(recess,'正立面凹口缺少与边界相符的原生阳台侧边或闭合轮廓')
    if slot.get('outdoorCellTrial'):
        _require(verified_outdoor_cell(model,frame,choice,slot['outdoorCellTrial'],scale),
                 '外机试排缺少与本房共墙、外沿及原生房名相符的阳台或露台')
        return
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
    # Keep the preferred side wall before optimizing along it. A different
    # facade can break a vertical stack even when both choices have rank 2.
    rear={}
    for c in options:
        if c.rank==2:
            wall=c.choice.get('wall',c.slot)
            rear[wall]=max(c.rear_mm,rear.get(wall,c.rear_mm))
    for c in options:
        c.cost = (int(c.rank > 0), int(c.rank > 1), int(c.rank > 2),
                  len(c.detail.get('unknownFurniture',())),
                  furthest-rear[c.choice.get('wall',c.slot)] if c.rank==2 else 0.,
                  c.detail.get('occupiedMM2',0),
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
    zero = (0,)*len(options[0][0].cost)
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


def _entity_geometry_for_furniture(row, scale=1.0):
    """Build planar geometry for a furniture polyline or block inside a room cell."""
    # Use complete world-space linework only when every visible child is supported.
    kids=[v for v in (row.get('geometry') or {}).get('children',[]) if v.get('visibleForPlot') is not False]
    if kids and row.get('bounds') and not row.get('blockFootprint') and row.get('type')=='AcDbBlockReference':
        shapes=[]
        segments=[]
        for child in kids:
            if child.get('type')=='AcDbLine' and child.get('a') and child.get('b'):
                segments.append(LineString([child['a'][:2],child['b'][:2]]))
            elif child.get('type')=='AcDbPolyline' and child.get('closed') and len(child.get('vertices',[]))>=3 and not any(child.get('bulges') or []):
                poly=Polygon([pt[:2] for pt in child['vertices']])
                if not poly.is_valid or not poly.area:break
                shapes.append(poly)
            else:break
        else:
            if shapes:
                shapes.extend(polygonize(segments))
                combined=unary_union(shapes+segments)
                if all(abs(x-y)*scale<.1 for x,y in zip(combined.bounds,[c for p in row['bounds'] for c in p[:2]])):
                    return unary_union(shapes+[line.buffer(25/scale) for line in segments])
    fp = row.get('blockFootprint')
    if isinstance(fp, list) and len(fp) >= 3:
        poly = Polygon([pt[:2] for pt in fp])
        if poly.is_valid and poly.area > 0:
            return poly
    verts = [p[:2] for p in (row.get('vertices') or ()) if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(verts) >= 2:
        if row.get('closed') and len(verts) >= 3:
            poly = Polygon(verts)
            if poly.is_valid and poly.area > 0:
                return poly
        line = LineString(verts)
        if line.length > 10.0 / scale:
            return line.buffer(25.0 / scale)
    b = row.get('bounds') or ()
    if len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2:
        x0, x1 = min(b[0][0], b[1][0]), max(b[0][0], b[1][0])
        y0, y1 = min(b[0][1], b[1][1]), max(b[0][1], b[1][1])
        if (x1 - x0) * scale > 50.0 or (y1 - y0) * scale > 50.0:
            return box(x0, y0, x1, y1)
    return None


def _cluster_geometries(geoms, gap_tol):
    """Merge geometries within gap_tol into cohesive furniture clusters."""
    items = [g for g in geoms if g is not None and not g.is_empty]
    if not items:
        return []
    merged = unary_union([g.buffer(gap_tol * 0.5) for g in items])
    parts = [merged] if merged.geom_type == 'Polygon' else [g for g in getattr(merged, 'geoms', ()) if g.geom_type == 'Polygon']
    clusters = []
    for part in parts:
        members = [g for g in items if part.intersects(g)]
        if members:
            u = unary_union(members)
            # Keep re-entrant corners free. Buffered linework is already part
            # of the solids; a single box around a mixed cluster fills real gaps.
            if u.geom_type=='GeometryCollection' and u.area>0:
                u=unary_union([v if v.area>0 else v.buffer(gap_tol/10) for v in u.geoms])
            elif u.geom_type in ('MultiLineString','LineString'):
                u=u.buffer(gap_tol/10)
            clusters.append(u)
    return clusters


def collect_room_furniture_and_zones(rows, floor, cell, system, scale=1.0):
    """Collect room labels, automatic 3-tier furniture/door-swing obstacles, and functional zone geometry."""
    from indoor_ac import _norm_room, room_names

    if cell is None or cell.is_empty:
        return {
            'roomLabels': [], 'ownAnchors': [], 'siblingAnchors': [],
            'furnitureSolids': [], 'furnitureClusters': [], 'doorSwings': [],
            'activityZone': None, 'isOpenMultiZone': False,
        }

    interior_cell = cell.buffer(-5.0 / scale)
    if interior_cell.is_empty:
        interior_cell = cell
    sys_handles = {str(r.get('handle') or '') for r in (system.get('rooms') or ()) if r.get('handle')}
    sys_names = {_norm_room(r.get('name')) for r in (system.get('rooms') or ()) if r.get('name')}

    room_labels = []
    own_anchors = []
    sibling_anchors = []
    for row in rows or ():
        if floor_id(row) not in (None, floor):
            continue
        names = room_names(row)
        if not names or not row.get('bounds'):
            continue
        anchor = _source_anchor(row)
        bound = row.get('_acSourceRoom')
        pt_xy = bound['point'] if bound else (anchor[2] if anchor else None)
        if pt_xy is None:
            pt_xy = box(*row['bounds'][0][:2], *row['bounds'][1][:2]).centroid.coords[0]
        if not cell.buffer(50.0 / scale).covers(Point(pt_xy)):
            continue
        entry = {'handle': bound['sourceHandle'] if bound else str(row.get('handle') or ''), 'name': names[0], 'allNames': names, 'point': pt_xy}
        room_labels.append(entry)
        is_own = (entry['handle'] in sys_handles) or (not sys_handles and any(_norm_room(n) in sys_names for n in names))
        if not is_own and sys_handles and any(_norm_room(n) in sys_names for n in names):
            # In reopened DWG, room text handle may differ from source survey handle: match by proximity to registered point
            for sr in system.get('rooms') or ():
                if sr.get('point') and math.dist(pt_xy, sr['point'][:2]) * scale <= 200.0:
                    is_own = True
                    break
        if is_own:
            own_anchors.append(entry)
        else:
            sibling_anchors.append(entry)

    # Also ensure explicit point anchors in system['rooms']
    if not own_anchors:
        for r in system.get('rooms') or ():
            if r.get('point'):
                own_anchors.append({'handle': str(r.get('handle') or ''), 'name': str(r.get('name') or ''), 'point': tuple(r['point'][:2])})

    # Scan reopened A-家具 inside this room cell (Tier-1 fixed/solid furniture)
    from p0_equipment import classify,named
    heights=classify(rows,cell,floor,system,scale)
    recognized={d['handle'] for _,d in heights if d['heightClass']!='unknown'}
    raw_furniture = []
    for row in rows or ():
        if floor_id(row) not in (None, floor):
            continue
        layer = str(row.get('layer') or '')
        if layer != 'A-家具' and row.get('handle') not in recognized and not named(row):
            continue
        g = _entity_geometry_for_furniture(row, scale=scale)
        if g is None or g.is_empty:
            continue
        gx0, gy0, gx1, gy1 = g.bounds
        if (gx1 - gx0) * scale > 9000.0 or (gy1 - gy0) * scale > 9000.0:
            continue
        if interior_cell.intersects(g):
            clipped = g.intersection(cell)
            if not clipped.is_empty:
                raw_furniture.append(clipped)

    # Group touching/nearby furniture lines (e.g., cabinet sections along a wall) into cohesive solids & activity groups
    furniture_solids = _cluster_geometries(raw_furniture, gap_tol=60.0 / scale)
    furniture_clusters = _cluster_geometries(furniture_solids, gap_tol=450.0 / scale)
    # Keep substantive furniture objects (>= 0.04 m^2 area or envelope)
    substantive_solids = [
        s for s in furniture_solids
        if (box(*s.bounds).area * (scale ** 2) >= 40000.0)
    ]
    substantive_clusters = [
        c for c in furniture_clusters
        if (box(*c.bounds).area * (scale ** 2) >= 80000.0)
    ]

    # Scan TDbOpening door-swing arcs bordering/entering this cell (Tier-3 door-leaf clearance)
    door_swings = []
    for row in rows or ():
        if floor_id(row) not in (None, floor) or row.get('type') != 'TDbOpening':
            continue
        for part in row.get('parts') or ():
            if part.get('kind') == 'arc' and part.get('a') and part.get('middle') and part.get('b'):
                a_pt, m_pt, b_pt = part['a'][:2], part['middle'][:2], part['b'][:2]
                chord = math.dist(a_pt, b_pt) * scale
                if chord < 350.0:
                    continue
                wedge = Polygon([a_pt, m_pt, b_pt]).convex_hull
                if wedge.is_valid and wedge.area > 0 and wedge.intersects(interior_cell):
                    door_swings.append(wedge.intersection(cell))

    # Build functional activity zone polygon for own room (distinguishing living room vs tea room / corridor)
    zone_pts = []
    for oa in own_anchors:
        zone_pts.append(Point(oa['point']))
    if system.get('target'):
        zone_pts.append(Point(system['target'][:2]))
    for poly_pts in system.get('noBlow') or ():
        try:
            p = Polygon(poly_pts)
            if p.is_valid and p.area > 0 and cell.buffer(50.0 / scale).intersects(p):
                zone_pts.append(p)
        except Exception:
            pass
    for sol in substantive_solids:
        sc = sol.centroid
        d_own = min((sc.distance(Point(oa['point'])) for oa in own_anchors), default=0.0)
        d_sib = min((sc.distance(Point(sa['point'])) for sa in sibling_anchors), default=float('inf'))
        if d_own <= 4500.0 / scale and d_own <= d_sib + 100.0 / scale:
            zone_pts.append(sol)

    activity_zone = None
    if zone_pts:
        seed_union = unary_union(zone_pts)
        hull = seed_union.convex_hull
        activity_zone = hull.buffer(1400.0 / scale).intersection(cell)

    net_area_est = cell.area * (scale ** 2) / 1_000_000.0
    is_open_multi_zone = bool(sibling_anchors) or net_area_est >= 45.0
    return {
        'roomLabels': room_labels,
        'ownAnchors': own_anchors,
        'roomReturns': {r['handle']:r for r in rows if r.get('type')=='TDbWall'
                        and r.get('wallHeight',0)*scale>=2000 and floor_id(r) in (None,floor)},
        'partitions': [LineString([v[:2] for v in r['grips'][:2]]) for r in rows
                       if r.get('type')=='TDbWall' and len(r.get('grips',[]))>=2
                       and r.get('wallHeight',0)*scale>=2000 and floor_id(r) in (None,floor)],
        'apertures': [span for r in rows if floor_id(r) in (None,floor) for span in opening_spans(r)],
        'siblingAnchors': sibling_anchors,
        'heightObjects':heights, 'unknownFurniture':set(),
        'furnitureSolids': substantive_solids,
        'furnitureClusters': substantive_clusters,
        'doorSwings': door_swings,
        'activityZone': activity_zone,
        'isOpenMultiZone': is_open_multi_zone,
    }


def _across_room_threshold(system, zones, shape, sibling, scale):
    """A clear opening between two measured wall ends can separate adjoining functions."""
    keys=system.get('serviceReturns') or []
    if len(set(keys))!=2 or len(keys)!=2:return False
    walls=zones.get('roomReturns',{})
    if any(k not in walls for k in keys):return False
    runs=[w.get('grips',[])[:2] for w in (walls[k] for k in keys)]
    if any(len(r)!=2 for r in runs):return False
    for k in (0,1):
        xs=[p[k] for r in runs for p in r]
        if (max(xs)-min(xs))*scale>.1:continue
        x=sum(xs)/4
        lo,hi=sorted(sorted(p[1-k] for p in r) for r in runs)
        if not 600<=(hi[0]-lo[1])*scale<=3000:continue
        if min(lo[1]-lo[0],hi[1]-hi[0])*scale<200:continue
        pt=system.get('target')
        if not pt or (pt[k]-x)*(sibling[k]-x)>=0:continue
        if not all((p[k]-x)*(pt[k]-x)>0 for p in shape.exterior.coords):continue
        if not all((a['point'][k]-x)*(pt[k]-x)>0 for a in zones['ownAnchors']):continue
        if not lo[0]<=pt[1-k]<=hi[1]:continue
        edge=LineString([(x,v) if k==0 else (v,x) for v in (lo[1],hi[0])])
        if edge.crosses(LineString([shape.centroid.coords[0],sibling])):return True
    return False


def verify_functional_service_zone(system, body_poly, cell, zones_info, scale=1.0):
    """Verify indoor unit actually serves its named room's functional activity zone (rejecting corridor/other-room drift)."""
    if cell is None or not zones_info or not zones_info.get('isOpenMultiZone'):
        return None
    origin = body_poly.centroid
    if system.get('roomBoundary'):
        rb = Polygon(system['roomBoundary'])
        if not rb.buffer(50.0 / scale).covers(body_poly):
            return '室内机越出项目划定的本房服务区边界 (roomBoundary)'

    own_anchors = zones_info.get('ownAnchors') or []
    sibling_anchors = zones_info.get('siblingAnchors') or []
    own_dist = min((origin.distance(Point(a['point'])) * scale for a in own_anchors), default=None)
    for sib in sibling_anchors:
        sib_dist = origin.distance(Point(sib['point'])) * scale
        if own_dist is not None and sib_dist + 400.0 < own_dist:
            if _across_room_threshold(system,zones_info,body_poly,sib['point'],scale):
                continue
            # A nearer label behind a solid partition is not in the direct service zone.
            sight=LineString([origin.coords[0],sib['point']])
            if any(sight.crosses(wall) and all(sight.intersection(wall).distance(hole)*scale>50
                   for hole in zones_info.get('apertures',())) for wall in zones_info.get('partitions',())):
                continue
            room_label = '/'.join(r.get('name', '') for r in system.get('rooms', ()))
            return (
                f"室内机落入相邻「{sib['name']}」功能区一侧（距本房 {own_dist/1000:.2f} m，距{sib['name']} {sib_dist/1000:.2f} m），"
                f"脱离「{room_label}」服务范围 (ac-service-zone-mismatch)"
            )

    activity_zone = zones_info.get('activityZone')
    if activity_zone is not None and not activity_zone.is_empty:
        zone_gap_mm = activity_zone.distance(body_poly) * scale
        if zone_gap_mm > 2200.0 or (own_dist is not None and own_dist > 6000.0 and zone_gap_mm > 500.0):
            room_label = '/'.join(r.get('name', '') for r in system.get('rooms', ()))
            return (
                f"室内机脱离「{room_label}」有效活动区（距活动区边界 {zone_gap_mm:.0f} mm，距房名点 {own_dist/1000:.2f} m），"
                "严禁把通道或相邻空间当作客厅机位 (ac-service-zone-mismatch)"
            )
    return None


def verify_body_furniture_and_door_clearances(body_poly, zones_info, scale=1.0, *, check_furniture=True, hanging=False,
                                             candidate_detail=None):
    """Check measured body polygon against model-scanned furniture solids and door swings without false-failing flush placement."""
    if not zones_info:
        return None
    if hanging:
        from p0_equipment import interference
        error,unknown=interference(body_poly,zones_info.get('heightObjects',()),scale)
        zones_info.setdefault('unknownFurniture',set()).update(unknown)
        if candidate_detail is not None and unknown:
            candidate_detail['unknownFurniture']=unknown
        if error:
            if candidate_detail is not None:
                candidate_detail['reasonCode'] = 'hanging-unit-tall-cabinet'
            return error
    elif check_furniture:
        for solid in zones_info.get('furnitureSolids') or ():
            if not body_poly.intersects(solid):
                continue
            inter = body_poly.intersection(solid)
            overlap_mm2 = inter.area * (scale ** 2)
            # Measure approximate intrusion depth along minor axis to allow flush touching (<=15 mm tolerance)
            ib = inter.bounds
            min_dim_mm = min(ib[2] - ib[0], ib[3] - ib[1]) * scale if overlap_mm2 > 0 else 0.0
            if overlap_mm2 > 2500.0 and min_dim_mm > 15.0:
                return f'室内机实测机身与房内固定柜/家具冲突（重叠面积 {overlap_mm2/10000:.2f} 万mm²，侵入约 {min_dim_mm:.0f} mm）'
    for swing in zones_info.get('doorSwings') or ():
        if not body_poly.intersects(swing):
            continue
        overlap_mm2 = body_poly.intersection(swing).area * (scale ** 2)
        if overlap_mm2 > 5000.0:
            return f'室内机实测机身侵入房门开启扇范围（重叠约 {overlap_mm2/10000:.2f} 万mm²）'
    return None


def verify_pending_non_through_wall(project, system, cell, zones_info, model, scale=1.0):
    """Anti-abuse guard for pendingNonThroughWall: reject if functional zone actually has a valid non-porch exterior wall."""
    reason = str(system.get('pendingReason') or '').strip()
    if not reason:
        return '标记 pendingNonThroughWall=true 时必须填写 pendingReason 说明受限原因'
    if model is None or cell is None:
        return None
    _, walls, openings, enclosed, _ = model
    if enclosed.is_empty:
        return None
    front = project.get('frontNormal') or [0, -1]
    fn_len = math.hypot(*front)
    u_front = (front[0] / fn_len, front[1] / fn_len) if fn_len > 0 else (0.0, -1.0)
    forbidden = [Polygon(p) for p in (project.get('porchForbiddenZones') or ()) if len(p) >= 3]
    activity = (zones_info or {}).get('activityZone')
    search_region = activity.buffer(2200.0 / scale) if (activity is not None and not activity.is_empty) else cell
    search_region = search_region.intersection(cell.buffer(300.0 / scale))

    open_union = unary_union([op.buffer(100.0 / scale) for op in openings]) if openings else None
    forbid_union = unary_union([f.buffer(50.0 / scale) for f in forbidden]) if forbidden else None

    tol = 50.0 / scale
    for wh, wline in walls.items():
        # Must lie on exterior perimeter of the building AND touch the room's functional zone
        ext_touch = wline.intersection(enclosed.boundary.buffer(tol))
        if ext_touch.length < 600.0 / scale:
            continue
        zone_touch = ext_touch.intersection(search_region.buffer(tol))
        if zone_touch.length < 600.0 / scale:
            continue
        # Compute outward normal from wall midpoint wrt cell interior
        a, b = list(wline.coords)[0], list(wline.coords)[-1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        wlen = math.hypot(dx, dy)
        if wlen <= 1e-6:
            continue
        n1 = (-dy / wlen, dx / wlen)
        mid = zone_touch.interpolate(0.5, normalized=True)
        out_n = n1 if not cell.contains(Point(mid.x + n1[0] * (50.0 / scale), mid.y + n1[1] * (50.0 / scale))) else (-n1[0], -n1[1])
        # Front entrance facade is restricted unless balconySide exists; porchForbiddenZones also exclude exterior slots
        if (u_front[0] * out_n[0] + u_front[1] * out_n[1]) > 0.70710678:
            continue
        # Subtract openings and outdoor porch forbidden strips shifted outward by 350mm
        usable = zone_touch
        if open_union is not None and not open_union.is_empty:
            usable = usable.difference(open_union)
        if usable.is_empty or usable.length < 600.0 / scale:
            continue
        # Check if outdoor strip along usable segments is free of porchForbiddenZones
        segs = [usable] if usable.geom_type == 'LineString' else [g for g in getattr(usable, 'geoms', ()) if g.geom_type == 'LineString']
        for seg in segs:
            if seg.length < 600.0 / scale:
                continue
            smid = seg.interpolate(0.5, normalized=True)
            out_pt = Point(smid.x + out_n[0] * (350.0 / scale), smid.y + out_n[1] * (350.0 / scale))
            if forbid_union is not None and forbid_union.covers(out_pt):
                continue
            return (
                f"房间功能区内存在可直穿的非门廊外墙 {wh}（可用段 {seg.length * scale:.0f} mm），"
                "禁止以 pendingNonThroughWall 跳过直穿设置"
            )
    return None
