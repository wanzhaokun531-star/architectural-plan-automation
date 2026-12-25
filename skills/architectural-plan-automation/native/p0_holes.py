"""Reconcile every installed PD1–PD3 hole with independently surveyed wet areas.

Regions use model-space millimetres. The polygon includes the centreline of
each enclosing wall. sourceHandles identify surveyed walls, not produced holes.
expected holds integer counts per code; multiple same-code holes are permitted.
"""
from collections import defaultdict
import math
import re
import unicodedata

from shapely.geometry import Point, Polygon
from shapely.ops import polygonize, unary_union
from p0_openings import _external_boundaries, _junction_links, _linework

LAYER = 'J-PM-厨卫'
CODES = {'PD1', 'PD2', 'PD3'}
NATIVE_LABELS = {'TDbSymbComposing', 'TDbSymbMultiLeader'}
HOLE_BLOCK = 'A$C17957AA0'
PAIR_TOLERANCE_MM = 2.0
TEXT_TYPES = {'AcDbText', 'AcDbMText', 'TDbText', 'TDbRoomName', 'TDbRoom'}
LEGEND_BLOCKS = {'FG54455445', 'GF454543'}
BATH_NAMES = {'卫生间', '卫', '公卫', '套卫', '主卫', '次卫', '客卫', '北卫', '南卫', '内卫', '洗手间',
              '厕所', '淋浴间', '私卫', '独卫', '独立卫生间', '公共卫生间', '无障碍卫生间', '男卫生间', '女卫生间', '男卫', '女卫', 'WC'}
KITCHEN_NAMES = {'厨房', '西厨', '中厨', '开放式厨房', '开放厨房', '灶房'}
WET_NAMES = BATH_NAMES | KITCHEN_NAMES
PENDING = re.compile(r'待核|未核|待定|待确认|未确认|尚未采用|未定|暂拟|拟定|建议采用|\bpending\b|\bunverified\b', re.I)
RELATED = re.compile(r'孔|洞|排风|排气|油烟|燃气|热水器|厨卫|厨房|卫浴|卫生间|区域|分区|房间|\bPD[123]?\b', re.I)


def mtext_anchor(row, bounds, name):
    # A short left-aligned room name may own a multi-metre wrapping box.
    if row.get('type') != 'AcDbMText' or not bounds or not name:
        return None
    (x,y),(xx,yy) = [v[:2] for v in bounds]
    pos = _xy((row.get('geometry') or {}).get('position')) or _xy(row.get('textInsertion'))
    if (pos and yy > y and xx-x > max(5,2*len(name))*(yy-y)
            and abs(pos[0]-x)<.1 and y-.1 <= pos[1] <= yy+.1):
        return (pos[0],(y+yy)*.5)
    return None


def _room_use(value):
    name = ''.join(unicodedata.normalize('NFKC', str(value or '')).split())
    name = re.sub(r'^(?:(?:负?[一二三四五六七八九十\d]+|首|地上[一二三四五六七八九十\d]+|地下[一二三四五六七八九十\d]+)层|F?\d+F|F\d+)[_、-]?', '', name, flags=re.I)
    # Accept numbered room names, while excluding dimensions and annotations.
    if name.upper() == 'WC':
        return 'WC'
    return re.sub(r'(?:[-_]?(?:[一二三四五六七八九十\d]+|[A-Z])|\((?:[一二三四五六七八九十\d]+|[A-Z])\))$', '', name)


def _pending_basis(reason):
    for clause in re.split('[，,；;。\n]', reason):
        if not PENDING.search(clause):
            continue
        # A separate unresolved structural/detail item is not a missing
        # decision on room identity, host or number of holes.
        if not RELATED.search(clause) and re.search('配筋|结构降板|冷凝水|设备支承|雨水|屋顶|梁高', clause):
            continue
        return True
    return False


def _xy(value):
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    if all(type(k) in (int, float) and math.isfinite(k) for k in value[:2]):
        return tuple(value[:2])
    return None


def _box(row):
    bounds = row.get('bounds')
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        lo, hi = map(_xy, bounds)
        if lo and hi:
            return lo, hi
    return None


def _floor(row):
    if row.get('floor') is not None:
        return str(row['floor'])
    match = re.match(r'^F(-?\d+)_', str(row.get('layer', '')), re.I)
    return match.group(1) if match else None


def _contains(poly, p):
    x, y = p
    inside = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length_sq = dx * dx + dy * dy
        if length_sq:
            ratio = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / length_sq))
            if math.hypot(a[0] + ratio * dx - x, a[1] + ratio * dy - y) <= 0.5:
                return True
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * dx / dy:
            inside = not inside
    return inside


def _source_matches_region(row, region, poly):
    if not row or row.get('type') != 'TDbWall':
        return False
    floor = _floor(row)
    if floor is not None and str(floor) != str(region['floor']):
        return False
    box = _box(row)
    if not box:
        return False
    return all(min(pt[i] for pt in poly) <= box[1][i] + 0.5
               and max(pt[i] for pt in poly) >= box[0][i] - 0.5 for i in (0, 1))


def _in_region(region, point):
    if region.get('interiors'):
        return Polygon(region['polygon'], region['interiors']).distance(Point(point)) <= 0.5
    return _contains(region['polygon'], point)


def _validate_region(region, sources, seen):
    if not isinstance(region, dict):
        return '区域条目须为对象。'
    key = region.get('id')
    if not isinstance(key, str) or not key.strip() or key in seen:
        return '区域编号缺失或重复。'
    if type(region.get('floor')) not in (str, int) or not str(region['floor']).strip():
        return '缺少独立核定的楼层。'
    if not isinstance(region.get('basis'), str) or not region['basis'].strip():
        return '缺少区域用途和孔数的独立核定依据。'
    if region.get('pending') or _pending_basis(region['basis']) or PENDING.search(str(region.get('status', ''))):
        return '区域或孔数仍待确认，不能按已定设计核验。'
    expected = region.get('expected')
    if not isinstance(expected, dict) or not expected or any(
        code not in CODES or type(count) is not int or count < 0 for code, count in expected.items()
    ):
        return '需要逐类孔数，允许明确填写零或多个。'
    poly = [_xy(p) for p in region['polygon']] if isinstance(region.get('polygon'), list) else []
    if len(poly) < 3 or None in poly:
        return '区域边界须包含至少三个有效模型坐标。'
    holes = region.get('interiors', [])
    if not isinstance(holes, list) or any(not isinstance(h, list) or len(h)<3 or
                                          any(_xy(p) is None for p in h) for h in holes):
        return '区域内环须有至少三个有效模型坐标。'
    shape = Polygon(poly, holes)
    if not shape.is_valid or shape.area < 0.5:
        return '区域边界自交或无有效闭合面积。'
    handles = region.get('sourceHandles')
    if not isinstance(handles, list) or not handles or any(
        not _source_matches_region(sources.get(str(h).upper()), region, poly) for h in handles
    ):
        return '区域与原图墙体、楼层或坐标范围不符。'
    hosts = region.get('hostWallsByCode', {})
    if not isinstance(hosts, dict) or any(
        code not in expected or not isinstance(refs, list) or not refs
        or any(str(h).upper() not in {str(w).upper() for w in handles} for h in refs)
        for code, refs in hosts.items()
    ):
        return '指定的留洞宿主墙须列入该区域原图墙清单，且须与对应孔型配对。'
    return ''


def _source_room_census(sources, regions, shells, issues):
    """A standalone room name must identify a wet area even if a manifest omits it."""
    for row in sources.values():
        if row.get('type') not in TEXT_TYPES:
            continue
        if str(row.get('space', '')).lower() in ('paper', 'paperspace'):
            continue
        geometry = row.get('geometry') or {}
        values = [geometry.get('value')] if geometry.get('value') else []
        if not values:
            values = [v.get('value') for v in (row.get('parts') or geometry.get('children') or ()) if v.get('value')]
        name = ''.join(''.join(str(v) for v in values).split())
        if _room_use(name) not in WET_NAMES:
            continue
        bounds = _box(row)
        p = mtext_anchor(row,bounds,name) or _xy(geometry.get('position')) or (tuple((a+b)/2 for a,b in zip(*bounds)) if bounds else None)
        if not p:
            continue
        floor = _floor(row)
        layer = str(row.get('layer', '')).upper()
        if 'SHEET_TEMPLATE' in layer or any(tag in layer for tag in ('图框','图签','表格','图例')):
            continue
        # Common PUB_TEXT can contain both real room names and table entries.
        # A generic text located outside the measurable plan is not a room.
        scope = [v[0] for k,v in shells.items() if floor is None or k in (None,floor)]
        if ('房间' not in layer and not layer.endswith('_ROOM') and row.get('type') not in ('TDbRoom','TDbRoomName')
                and any(not shell.is_empty for shell in scope)
                and not any(not shell.is_empty and shell.distance(Point(p)) <= 0.5 for shell in scope)):
            continue
        matches = [r for r in regions.values() if _in_region(r, p)
                   and (floor is None or floor == str(r['floor']))]
        if len(matches) != 1:
            issues.append(dict(check='pd-source-room-coverage', object=row.get('handle'), detail=f'原图房名“{name}”对应 {len(matches)} 个独立核定区域。'))


def _check_split_baths(rows, regions, issues):
    if len(regions) < 2:
        return
    walls = _linework(rows)
    network = unary_union([w[0] for w in walls] + _junction_links(walls, rows))
    shapes = {r['id']: Polygon(r['polygon'], r.get('interiors', [])) for r in regions}
    for cell in polygonize(network):
        measured = cell.buffer(0.5)
        names = [name for name, shape in shapes.items() if measured.covers(shape)]
        if len(names) > 1:
            issues.append(dict(check='pd-room-split', object='、'.join(names), floor=regions[0]['floor'],
                               detail='多组 PD1 区域落在同一个原墙围合空间。须按同一空间核用途和孔数，合法多个孔可在同一区域登记。'))


def _check_host(point, code, region, sources, shell):
    explicit = region.get('hostWallsByCode', {}).get(code)
    handles = explicit or region['sourceHandles']
    physical = []
    for h in handles:
        row = sources[str(h).upper()]
        b = _box(row)
        if not b or any(point[k] < b[0][k]-0.5 or point[k] > b[1][k]+0.5 for k in (0, 1)):
            continue
        lines = _linework([row])
        if lines:
            line, nx, ny, lo, hi = lines[0]
            delta = (point[0]-line.coords[0][0])*nx + (point[1]-line.coords[0][1])*ny
            axis_point = Point(point[0]-delta*nx, point[1]-delta*ny)
            if not (lo-0.5 <= delta <= hi+0.5 and line.distance(axis_point) <= 0.5):
                continue
            physical.append(axis_point)
        elif explicit or len(handles) == 1:
            # Early source surveys can omit wall-end grips. A unique directly
            # adopted axis-aligned wall still has a source-bound physical box.
            physical.append(Point(point))
    if not physical:
        return '孔中心未落在该区域核定的原图宿主墙。'
    if explicit:
        return ''
    enclosed, bad_faces, uncertain = shell
    if not enclosed.is_empty and not any(
        enclosed.boundary.distance(p) <= 0.5 and all(face.distance(p) > 0.5 for face in bad_faces)
        and all(edge.distance(p) > 0.5 for edge in uncertain) for p in physical
    ):
        return '孔中心所在墙未能核实为外墙；经确认采用其他排放墙时须逐类指定宿主。'
    if enclosed.is_empty and len(handles) > 1:
        return '墙网不闭合且未逐类指定宿主，安装墙尚未核定。'
    return ''


def _match_stoves(region, stoves, holes, sources, shell):
    """Each stove and its hole must project onto the same station of the actual host wall."""
    hosts = region.get('hostWallsByCode', {}).get('PD3') or region['sourceHandles']
    wall_holes = []
    for host in hosts:
        host_region = dict(region, hostWallsByCode={'PD3': [host]})
        on_wall = [hole for hole in holes if not _check_host(hole['p'], 'PD3', host_region, sources, shell)]
        for axis, *_ in _linework([sources[str(host).upper()]]):
            a, b = axis.coords
            ux, uy = (b[0]-a[0])/axis.length, (b[1]-a[1])/axis.length
            stations = [(hole['handle'], axis.project(Point(hole['p']))) for hole in on_wall]
            wall_holes.append((a, ux, uy, axis.length, stations))
    matches = defaultdict(set)
    owners = defaultdict(set)
    for stove, point in stoves:
        for a, ux, uy, length, stations in wall_holes:
            station = (point[0]-a[0])*ux + (point[1]-a[1])*uy
            for hole, position in stations:
                if 0 <= station <= length and abs(position-station) <= PAIR_TOLERANCE_MM:
                    matches[stove].add(hole)
                    owners[hole].add(stove)
    for stove, point in stoves:
        yield stove, point, {h for h in matches[stove] if len(owners[h]) == 1}


def _installed_symbols(rows, issues):
    blocks, labels = [], []
    for row in rows:
        # The review reader returns top-level model entities. Never count text
        # inside a title/legend block as an installed leader.
        if str(row.get('space', 'model')).lower() in ('paper', 'paperspace'):
            continue
        kind = row.get('type')
        handle = str(row.get('handle', ''))
        item = {'handle': handle, 'floor': _floor(row)}
        codes = {''.join(unicodedata.normalize('NFKC', str(part.get('value', ''))).upper().split())
                 for part in row.get('parts', [])} & CODES
        if kind == 'AcDbBlockReference':
            name = str(row.get('effectiveBlockName') or row.get('blockName', ''))
            name = re.sub(r'^(?:\$\d+\$)+', '', name).upper()
            if name != HOLE_BLOCK:
                if name not in LEGEND_BLOCKS and codes and row.get('layer') == LAYER:
                    issues.append(dict(check='pd-label-type', object=handle, detail='厨卫用途层出现含 PD 编号的非模板块，无法证实是独立安装的留洞。'))
                continue
            if row.get('layer') != LAYER:
                issues.append(dict(check='pd-layer', object=handle, detail='实物留洞块未归 J-PM-厨卫。'))
            bounds = _box(row)
            item['p'] = tuple((a+b)/2 for a, b in zip(*bounds)) if bounds else None
            blocks.append(item)
            continue
        if not codes or kind not in TEXT_TYPES | NATIVE_LABELS:
            continue
        if row.get('layer') != LAYER:
            if kind not in NATIVE_LABELS:
                continue
            issues.append(dict(check='pd-layer', object=handle, detail='原生 PD 引注未归 J-PM-厨卫。'))
        if kind not in NATIVE_LABELS or len(codes) != 1:
            issues.append(dict(check='pd-label-type', object=handle, detail='PD 留洞文字未关联唯一原生引注。'))
            continue
        item['code'] = codes.pop()
        grips = row.get('grips') or []
        item['p'] = _xy(grips[0]) if grips else None
        labels.append(item)
    return blocks, labels


def check(source_rows, model_rows, evidence, *, pd1_targets=None):
    """Return closed-world discrepancies, including an explicit unverified basis."""
    issues = []
    sources = {str(row.get('handle', '')).upper(): row for row in source_rows}
    raw = evidence.get('holeRegions') if isinstance(evidence, dict) else None
    if not isinstance(raw, list):
        return [dict(check='pd-basis-missing', object='厨卫', detail='缺少独立核定的厨卫区域及分区孔数。')]
    regions = {}
    for region in raw:
        error = _validate_region(region, sources, regions)
        if error:
            issues.append(dict(check='pd-basis-invalid', object=str(region.get('id', '厨卫')) if isinstance(region, dict) else '厨卫', detail=error))
        else:
            regions[region['id']] = region

    if not raw and sources:
        no_wet = evidence.get('noWetAreas')
        stated = no_wet.get('floors') if isinstance(no_wet, dict) else None
        measured = {_floor(row) for row in sources.values() if row.get('type') == 'TDbWall'} - {None}
        reason = no_wet.get('basis') if isinstance(no_wet, dict) else None
        if (not isinstance(stated, list) or not stated
                or not all(type(f) in (str, int) and str(f).strip() for f in stated)
                or not measured <= {str(f) for f in stated}
                or not isinstance(reason, str) or not reason.strip()
                or _pending_basis(reason)):
            issues.append(dict(check='pd-basis-empty', object='厨卫', detail='原图存在模型对象；零区域须记录逐层核定无湿区的独立依据。'))
    shells = {}
    floors = {str(region['floor']) for region in regions.values()}
    floors.update(_floor(r) for r in sources.values() if r.get('type') == 'TDbWall' and _floor(r) is not None)
    for floor in floors or {None}:
        floor_rows = [r for r in sources.values() if _floor(r) in (None, floor)]
        _, boundary, bad_faces, uncertain = _external_boundaries(floor_rows, evidence.get('openings', {}),check_native_joints=True)
        shells[floor] = (boundary, bad_faces, uncertain)
        _check_split_baths(floor_rows, [r for r in regions.values()
                           if str(r['floor']) == floor and r['expected'].get('PD1',0) > 0], issues)
    _source_room_census(sources, regions, shells, issues)

    blocks, labels = _installed_symbols(model_rows, issues)
    claimed = defaultdict(list)
    found = defaultdict(lambda: defaultdict(list))
    for label in labels:
        matches = [block for block in blocks if block['p'] and label['p']
                   and (block['floor'] is None or label['floor'] is None or str(block['floor']) == str(label['floor']))
                   and math.dist(block['p'], label['p']) <= PAIR_TOLERANCE_MM]
        if len(matches) != 1:
            issues.append(dict(check='pd-pair', object=label['handle'], detail=f"{label['code']} 引注端点匹配 {len(matches)} 个留洞块，应为一个。"))
            continue
        claimed[matches[0]['handle']].append(label)
    stove_pairs = defaultdict(list)
    for block in blocks:
        owners = claimed[block['handle']]
        if len(owners) != 1:
            issues.append(dict(check='pd-block-pair', object=block['handle'], detail=f'留洞块匹配 {len(owners)} 个独立 PD 引注，应为一个。'))
            continue
        label = owners[0]
        floor = block['floor'] if block['floor'] is not None else label['floor']
        # A verified physical window centre may sit outside an eccentric wall baseline.
        # Only a point re-measured by the P1 audit can extend the PD1 census there.
        matches = [rid for rid, region in regions.items()
                   if (floor is None or str(region['floor']) == str(floor)) and
                   (_in_region(region, block['p']) or label['code']=='PD1' and any(
                       math.dist(block['p'], t['point']) <= PAIR_TOLERANCE_MM for t in (pd1_targets or {}).get(rid,())))]
        if len(matches) != 1:
            issues.append(dict(check='pd-region', object=block['handle'], detail=f"{label['code']} 留洞块的核定区域匹配数为 {len(matches)}。"))
            continue
        rid = matches[0]
        region = regions[rid]
        if label['code'] == 'PD1' and not (region.get('hostWallsByCode') or {}).get('PD1'):
            # A document resolves only the side. P1 still measures the reopened window
            # on this room's finite wall. Apply it only at that particular window centre.
            walls = {t['wall'] for t in (pd1_targets or {}).get(rid, ())
                     if t.get('confirmedOpeningSide') == 'exterior' and t.get('wall') in region['sourceHandles']
                     and math.dist(block['p'], t['point']) <= PAIR_TOLERANCE_MM}
            if len(walls) == 1:
                region = dict(region, hostWallsByCode=dict(region.get('hostWallsByCode') or {}, PD1=list(walls)))
        host_error = _check_host(block['p'], label['code'], region, sources, shells[str(region['floor'])])
        if host_error:
            issues.append(dict(check='pd-host-wall', object=block['handle'], region=rid, code=label['code'], detail=host_error))
        if label['code'] == 'PD3':
            stove_pairs[rid].append(block)
        found[rid][label['code']].append((block['handle'], label['handle']))
    from p1_kitchens import kitchen_clue
    stoves = []
    for row in sources.values():
        clue = kitchen_clue(row)
        if clue and clue[0] == 'stove' and clue[1] is not None:
            stoves.append((row['handle'], _floor(row), clue[1]))
    for rid, region in regions.items():
        if 'PD3' in region['expected']:
            local = [(h, point) for h, floor, point in stoves if floor in (None, str(region['floor']))
                     and _in_region(region, point)]
            for handle, point, matches in _match_stoves(region, local, stove_pairs[rid], sources, shells[str(region['floor'])]):
                if len(matches) != 1:
                    issues.append(dict(check='pd-stove-alignment', object=handle, region=rid, stoveCentre=point,
                                       detail='燃气灶中心沿实测宿主墙法向投影，未唯一对应独立 PD3 实物孔。'))
        for code in sorted(CODES):
            expected = region['expected'].get(code, 0)
            observed = found[rid][code]
            if len(observed) != expected:
                issues.append(dict(check='pd-region-count', object=rid, floor=region['floor'], code=code,
                                   expected=expected, actual=len(observed), pairs=observed,
                                   detail=f"{rid} 的 {code} 核定 {expected} 处，成图 {len(observed)} 处。"))
    return issues
