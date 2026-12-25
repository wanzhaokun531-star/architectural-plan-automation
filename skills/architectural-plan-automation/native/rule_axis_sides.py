"""Bind one-sided and crowded wall-axis labels to approved lines and measured chains."""
from collections import defaultdict
from itertools import combinations
from math import dist

from shapely.geometry import LineString, Point, box
from shapely.ops import polygonize, unary_union

from p0_axes import _ends, TOL_MM
from plan_depth_titles import _center
from plan_placement import folded_station
from rule_axis_scope import in_view, report
from rule_geometry import straight
from rule_observations import values
from rule_sheet_evidence import coincident_faces, measurement

SIDES = (('west','east'), ('south','north'))


def station_evidence(rows, audit, links, declared):
    """Use the frozen project stations, including stations on sides without a circle."""
    chains = measurement(rows, 'D01', 'chain-stations')
    result = defaultdict(list)
    for d in audit.b.get('dimensions', []):
        if d.get('role') != 'axes':
            continue
        key = d['key']
        h = links.get(key)
        ref = declared.get(key) or {}
        check = chains.get(h, {})
        if (not h or ref.get('role') != 'axes' or ref.get('side') != d['side']
                or ref.get('view') != d['view'] or ref.get('points') != d.get('points')):
            continue
        pts = d['points']
        actual = (audit.model.get(h, {}).get('grips') or [])[2:2+len(pts)]
        ok = (len(pts) >= 2 and len(actual) == len(pts) and check.get('stationMatch')
              and all(dist(p[:2], q[:2]) <= TOL_MM for p,q in zip(pts,actual)))
        i = int(d['side'] in SIDES[0])
        result[d['view'],d['side']].append(dict(handle=h, valid=bool(ok),
            expected=[p[i] for p in pts], actual=[p[i] for p in actual]))
    return result


def side_stations(chains, view, along, station):
    result = {}
    for side in SIDES[along]:
        items = chains.get((view,side), [])
        if len(items) != 1:
            continue
        x = items[0]
        def hits(points):
            return [i for i,p in enumerate(points) if abs(p-station) <= TOL_MM]
        result[side] = dict(handle=x['handle'], chainMatched=x['valid'],
                            readable=len(x['actual']) == len(x['expected']) >= 2,
                            expectedIndices=hits(x['expected']), actualIndices=hits(x['actual']))
    return result


def retain_line(segment, lines):
    return sum(any(all(dist(p[:2], q[:2]) <= TOL_MM for p,q in zip(segment, pair))
                   for pair in ((line['a'],line['b']), (line['b'],line['a'])))
               for line in lines if line.get('a') and line.get('b')) == 1


def near_pairs(records, model):
    """Compare the spacing at true stations with the visible circle spacing after avoidance."""
    for x,y in combinations(records,2):
        if x['side'] != y['side'] or x['view'] != y['view'] or x['line'] == y['line']:
            continue
        circles = [[p for p in model[r['handle']].get('parts', [])
                    if p.get('kind') == 'circle' and p.get('visibleForPlot')
                    and p.get('center') and p.get('radius',0) > 0] for r in (x,y)]
        if any(len(c) != 1 for c in circles):
            continue
        a,b = (c[0] for c in circles)
        span = abs(x['station']-y['station'])
        radius = a['radius']+b['radius']
        if not TOL_MM < span < radius-TOL_MM:
            continue
        gap = dist(a['center'][:2], b['center'][:2])-radius
        folds = {}
        for r,c in ((x,a),(y,b)):
            if r['leader'] or abs(c['center'][1-r['along']]-r['station']) > TOL_MM:
                fold = folded_station(model[r['handle']], c, r['side'], model.values())
                folds[r['handle']] = fold
        yield x,y,dict(stationDistanceMM=span, circleClearanceMM=gap,
                       centres=[a['center'],b['center']], folds=folds)


def room_network(model, handles):
    return unary_union([LineString(_ends(model[h])) for h in handles])


def named_cells(network, floor, rooms, source, model):
    labels = [(h, values(r), _center(r.get('bounds'))) for h,r in model.items()
              if r.get('type') in ('TDbText','AcDbText','AcDbMText')]
    names = []
    for r in rooms:
        pt = r.get('center')
        if (str(r.get('floor')) != floor or not pt or not r.get('name')
                or r['name'] not in values(source.get(r.get('h'), {}))):
            continue
        found = [h for h,texts,p in labels if p and r['name'] in texts and dist(pt[:2],p) <= TOL_MM]
        if len(found) == 1:
            names.append((Point(pt[:2]), dict(source=r['h'], reopened=found[0], name=r['name'])))
    return [(cell, [item for p,item in names if cell.contains(p)]) for cell in polygonize(network)]


def opposite_region(x, shape, network, cells):
    """Measure from the inner end of the real line, never from the displaced circle."""
    along = x['along']
    anchor = x['anchor']
    stop = max(x['segment'], key=lambda p: dist(p[:2], anchor[:2]))[:2]
    sign = 1 if stop[along] > anchor[along] else -1
    edge = list(stop)
    edge[along] = shape.bounds[along + (2 if sign > 0 else 0)]
    if sign*(edge[along]-stop[along]) <= TOL_MM:
        return None
    gap = LineString([stop,edge])
    inside = shape.intersection(gap).length
    overlaps = network.intersection(gap).length
    sections = []
    for cell,names in cells:
        cut = cell.intersection(gap)
        for segment in getattr(cut,'geoms',[cut]):
            if segment.length <= TOL_MM:
                continue
            ends = sorted([list(segment.coords[0]),list(segment.coords[-1])],
                          key=lambda p:sign*p[along])
            sections.append(dict(lengthMM=segment.length,rooms=names,bounds=list(cell.bounds),
                                 start=ends[0],end=ends[1]))
    sections.sort(key=lambda s:sign*s['start'][along])
    # Transverse intersections do not create collinear support. Empty cells
    # (including shaft and stair areas) do not prove a building setback.
    kind = 'unresolved'
    if Point(stop).distance(network) <= TOL_MM and overlaps <= TOL_MM:
        if inside <= TOL_MM and shape.boundary.distance(Point(stop)) <= TOL_MM:
            kind = 'setback'
        elif (abs(inside-gap.length) <= TOL_MM and sections and all(s['rooms'] for s in sections)
              and abs(sum(s['lengthMM'] for s in sections)-inside) <= TOL_MM):
            kind = 'occupied'
    return dict(kind=kind, stop=stop, limit=edge, lengthMM=gap.length,
                insideMM=inside, collinearMM=overlaps, sections=sections,
                unnamedMM=sum(s['lengthMM'] for s in sections if not s['rooms']),
                stopToNetworkMM=Point(stop).distance(network))


def opposite_cues(x, region, model, stairs):
    # Flag a second collinear axis or orphan arm even if it lacks an axis circle.
    j, station = x['along'], x['station']
    stop = region['stop'][j]
    sign = 1 if region['limit'][j] > stop else -1
    extra, hints = [], []
    path = LineString([region['stop'],region['limit']])
    for h,r in model.items():
        if h == x['line']:
            continue
        if r.get('type') == 'AcDbLine' and r.get('layer') in ('A-AXIS','A-DOTE'):
            ends = r.get('vertices') or []
            if len(ends) != 2 or any(abs(p[1-j]-station) > TOL_MM for p in ends):
                continue
            lo,hi = sorted(sign*(p[j]-stop) for p in ends)
            # A dedicated dangling leader can legitimately lie outside the shell.
            if (hi>TOL_MM if r.get('layer')=='A-AXIS' else min(hi,path.length)-max(0,lo)>TOL_MM):
                extra.append(h)
        if (h in stairs or r.get('type') in ('TDbColumn','TDbBeam')) and r.get('bounds'):
            a,b = r['bounds']
            length = path.intersection(box(*a[:2], *b[:2])).length
            if length > TOL_MM:
                lines = [LineString([t['a'][:2],t['b'][:2]]) for t in r.get('parts',[])
                         if t.get('kind')=='line' and t.get('visibleForPlot',True)]
                hints.append(dict(handle=h,kind=r['type'],boundsOverlapMM=length,
                    visibleLines=len(lines),crossings=sum(t.crosses(path) for t in lines),
                    collinearLines=sum(t.intersection(path).length>TOL_MM for t in lines)))
    return sorted(extra), hints


def check_sides(rows, audit, source, shapes, floors, links, emit):
    frozen = audit.label_inputs['axisInputs']
    axes, lines = frozen.get('axes'), frozen.get('lines')
    stations = frozen.get('stations')
    if not axes or not lines or not isinstance(stations, dict):
        return
    occupancy = measurement(rows, 'A26', 'axis-source-occupancy')
    instances = occupancy.get('instances', {})
    chains = station_evidence(rows, audit, links, stations)
    granted = {a['key']:a for a in axes if a.get('key')}
    basis = {a['key']:a for a in audit.b.get('axes', [])}
    if len(granted) != len(axes) or granted != basis:
        return
    records, groups = [], defaultdict(list)
    views = {f['view']:str(f['floor']) for f in audit.guard.get('floors', [])}
    complete = (rows.get('A26',{}).get('status') == 'partial'
                and not occupancy.get('unmatched') and not occupancy.get('pending')
                and {x['key'] for x in instances.values()} == set(granted))
    for h,x in instances.items():
        run = straight(*x['segment'])
        floor = views.get(x['view'])
        if not run or floor not in shapes or x['key'] not in granted:
            continue
        along, pos, lo, hi = run
        side = SIDES[along][int(abs(x['anchor'][along]-hi) < TOL_MM)]
        stations_by_side = side_stations(chains, x['view'], along, pos)
        supports = [w for w in x.get('sourceWalls', []) if _ends(source[w])
                    and LineString(_ends(source[w])).intersection(LineString(x['segment'])).length > TOL_MM]
        row = dict(x, handle=h, floor=floor, side=side, along=along, station=pos, supports=supports,
                   lineKept=retain_line(x['segment'], lines), stations=stations_by_side)
        records.append(row)
        groups[x['line']].append(row)

    def verify(item, errors, unclear):
        h = item['handle']
        axis = granted[item['key']]
        if (not item['lineKept'] or item['label'] != str(axis['number'])
                or dist(item['anchor'][:2],axis['anchor'][:2]) > TOL_MM):
            unclear.append(h)
        if (not complete or not item['supports'] or len(item['stations']) != 2
                or item.get('excludedWalls')):
            unclear.append(h)
        for hit in item['stations'].values():
            if hit['readable'] and hit['expectedIndices'] != hit['actualIndices']:
                errors.append(hit['handle'])
            elif not hit['chainMatched'] or hit['expectedIndices'] != hit['actualIndices']:
                unclear.append(hit['handle'])

    pairs, errors, unclear, ids = [], [], [], set()
    for x,y,data in near_pairs(records, audit.model):
        for r in (x,y):
            verify(r, errors, unclear)
            h = r['handle']
            ids.add(h)
            if h in data['folds']:
                fold = data['folds'][h]
                if (not fold or fold['tail'] != r['leader'] or fold['axis'] != r['line']
                        or abs(fold['station']-r['station']) > TOL_MM):
                    unclear.append(h)
            here = r['stations'].get(r['side'], {})
            if not here.get('expectedIndices'):
                unclear.append(h)
        if data['circleClearanceMM'] < -TOL_MM:
            errors.extend([x['handle'],y['handle']])
        pairs.append(dict(data, members=[x,y]))
    if pairs:
        report(rows, emit, 'A05', 'nearby-axis-circles', dict(pairs=pairs), ids, errors, unclear,
               '按真实轴距与原生圈径筛同侧近邻，核折引线、实际圈间净距、服务墙和两侧轴间测站。未验借柱轴。')

    areas = measurement(rows, 'Q05', 'independent-area-contours').get('floors', {})
    geometry = {}
    for floor,(before,after) in shapes.items():
        if not coincident_faces(before['axis'], after['axis']):
            continue
        network = room_network(source, floors[floor])
        if not network.equals(room_network(audit.raw, floors[floor])):
            continue
        cells = named_cells(network, floor, frozen.get('rooms') or [], source, audit.model)
        geometry[floor] = (before['axis'], network, cells)
    trials = {'A20':{}, 'A21':{}}
    stairs = {x['handle'] for x in audit.depth.get('returnStairAudit', []) if x.get('handle')}
    nearby = defaultdict(dict)
    for h,r in audit.model.items():
        if (h in stairs or r.get('type') in ('AcDbLine','TDbColumn','TDbBeam')) and r.get('bounds'):
            p = _center(r['bounds'])
            if p:
                nearby[in_view(p, audit.guard['floors'])][h] = r
    for group in groups.values():
        if len(group) != 1:
            continue
        x = group[0]
        f = x['floor']
        if f not in geometry:
            continue
        region = opposite_region(x, *geometry[f])
        if region is None:
            continue
        extra,hints = opposite_cues(x, region, nearby[x['view']], stairs)
        item = dict(x, opposite=region, extraLines=extra, componentHints=hints)
        if region['kind'] == 'setback':
            ledger = areas.get(f, {})
            item['areaBoundary'] = ledger.get('boundary')
            item['ledgerMatched'] = bool(ledger.get('sourceRetained') and ledger.get('contourDifferenceMM2') == 0)
            trials['A21'][x['handle']] = item
        else:
            trials['A20'][x['handle']] = item

    for key, items in trials.items():
        if not items:
            continue
        errors, unclear = [], []
        for h,x in items.items():
            verify(x, errors, unclear)
            if (x['opposite']['kind'] == 'unresolved' or x.get('ledgerMatched') is False
                    or x['extraLines'] or x['componentHints']):
                unclear.append(h)
        note = ('逐根核实单侧轴线止点、墙域内房名与两侧测站。无明确房名的区段保留待核，不能推定特定梁柱或投影归属。'
                if key == 'A20' else
                '以墙轴闭合轮廓、源面积边界与重开线段核退空侧，按冻结轴端和独立轴间测站复核。未试补第二侧轴圈。')
        report(rows, emit, key, 'single-sided-room-axis' if key == 'A20' else 'single-sided-setback-axis',
               items, items, errors, unclear, note)
