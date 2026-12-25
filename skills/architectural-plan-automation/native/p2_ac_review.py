"""Measure installed outdoor AC frames and physical obstructions in model coordinates."""
import math
import re
from collections import Counter, defaultdict
from itertools import combinations

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, polygonize, unary_union

from p0_openings import _floor


def minimum_clearance_mm(project):
    value = project.get('outdoorClearanceMM', 300)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 300:
        raise ValueError('室外机身检修净距须为有限毫米数且至少 300 mm')
    return value


def floor_id(row):
    level = _floor(row)
    return re.sub(r'^(\d+)(?:F|层)$', r'\1', level) if level else None


def _polygon(coords):
    if not coords or len(coords) < 3:
        return None
    shape = Polygon([point[:2] for point in coords])
    return shape if shape.is_valid and shape.area > 0 else None


def _bounds(row):
    bounds = row.get('bounds') or []
    return box(*bounds[0][:2], *bounds[1][:2]) if len(bounds) == 2 else None


def _floor_panels(rows, project):
    """A physical drawing frame enclosing room labels from exactly one storey."""
    from indoor_ac import room_names, _norm_room
    names = [(r, {_norm_room(n) for n in room_names(r)}, _bounds(r)) for r in rows
             if r.get('bounds') and (r.get('parts') or r.get('blockTexts'))]
    anchors = []
    for system in project.get('systems', []):
        for room in system.get('rooms', []):
            point = Point(room['point'][:2]) if room.get('point') else None
            matches = [(r, bounds) for r, words, bounds in names if _norm_room(room.get('name', '')) in words
                       and (r.get('handle') == room.get('handle') or (point is not None and bounds.covers(point)))]
            if len(matches) == 1 and floor_id(room):
                row, bounds = matches[0]
                anchors.append((bounds.centroid, floor_id(row) or floor_id(room)))
    panels = []
    for row in rows:
        if str(row.get('layer', '')).casefold() != 'defpoints' or not row.get('closed'):
            continue
        poly = _polygon(row.get('vertices'))
        if poly is None:
            continue
        levels = {level for point, level in anchors if poly.covers(point)}
        if len(levels) == 1:
            panels.append((poly, levels.pop()))
    return panels


def _panel_floor(shape, panels):
    levels = {level for panel, level in panels if panel.covers(shape)}
    return next(iter(levels)) if len(levels) == 1 else None


def _column_shape(row):
    geom = row.get('geometry') or {}
    if row.get('type') == 'TDbColumn':
        bounds = _bounds(row)
        grips = row.get('grips') or []
        if '圆' in str(row.get('columnSection', '')) and bounds is not None:
            x1, y1, x2, y2 = bounds.bounds
            if math.isclose(x2-x1, y2-y1, rel_tol=1e-6):
                return bounds.centroid.buffer((x2-x1)/2, quad_segs=64)
        if len(grips) >= 5 and row.get('columnSection') == '矩形':
            poly = _polygon(grips[1:5])
            if poly is not None:
                return poly
        # Survey children can expose the true section even when the top-level
        # rectangle in a reopened model was synthesized from extents.
        edges = [LineString([child['a'][:2], child['b'][:2]]) for child in geom.get('children', [])
                 if child.get('a') and child.get('b')]
        faces = list(polygonize(unary_union(edges))) if edges else []
        if len(faces) == 1:
            return faces[0]
        if row.get('columnSection') and bounds is not None:
            if row.get('columnSection') == '矩形':
                dim = sorted([row.get('columnWidth') or 0, row.get('columnDeep') or 0])
                x1, y1, x2, y2 = bounds.bounds
                if all(math.isclose(a, b, abs_tol=.01) for a,b in zip(dim,sorted([x2-x1,y2-y1]))):
                    return bounds
            return None
    return _polygon(row.get('vertices') or geom.get('vertices')) if row.get('closed', geom.get('closed')) else None


def _circle(row, scale):
    bounds = _bounds(row)
    if bounds is None:
        return None
    x1, y1, x2, y2 = bounds.bounds
    if x2 <= x1 or y2 <= y1 or abs((x2-x1) - (y2-y1))*scale > .02:
        return None
    return bounds.centroid, (x2-x1)/2


def outdoor_obstacles(rows, project, *, warnings=None):
    """Native solids plus expressly drawn project limits. Never use leader or caption extents as a pipe."""
    rows = list(rows)
    scale = project.get('mmPerUnit', 1)
    panels = _floor_panels(rows, project)
    from plan_physical_checks import component_obstacles
    obstacles = []
    def add(handle, kind, floor, shape, source, **extra):
        obstacles.append(dict(handle=handle, kind=kind, floor=floor or _panel_floor(shape, panels),
                              geometry=shape, source=source, **extra))

    def warn(detail):
        if warnings is not None and detail not in warnings:
            warnings.append(detail)

    profiled = set()
    for item in component_obstacles(rows, project):
        add(item['handle'], 'column', floor_id(item), item['geometry'], item['source'])
        profiled.add(item['handle'])

    labels = []
    for row in rows:
        layer = str(row.get('layer', ''))
        entity = row.get('type', '')
        handle = row.get('handle', '')
        if '雨水' in layer:
            if entity == 'AcDbCircle':
                circle = _circle(row, scale)
                if circle:
                    pt, radius = circle
                    add(handle, 'rainwater', floor_id(row), pt.buffer(radius, quad_segs=64), 'native',
                        point=pt, radius=radius)
                else:
                    warn('雨水管圆 {} 缺少可量取的管径'.format(handle))
            elif entity in ('TDbSymbComposing','TDbSymbMultiLeader'):
                tag = next((str(p.get('value','')).strip() for p in row.get('parts', [])
                            if re.fullmatch(r'Y[1-9]\d*', str(p.get('value','')).strip(), re.I)), None)
                if tag:
                    grips = row.get('grips') or []
                    labels.append((handle, tag, floor_id(row), Point(grips[0][:2]) if grips else None))
        identity = ' '.join(str(row.get(k) or '') for k in ('layer','blockName','effectiveBlockName'))
        explicit_column = entity == 'TDbColumn' or any(k in identity for k in ('装饰柱','柱墩','角柱','柱饰'))
        outdoor_layer = layer.endswith('A-室外构件')
        component_block = outdoor_layer and entity=='AcDbBlockReference'
        if handle in profiled:
            continue
        if explicit_column or (outdoor_layer and row.get('closed')) or component_block:
            shape = _column_shape(row)
            if shape is None and (component_block or explicit_column):
                geometry = row.get('geometry') or {}
                children = geometry.get('children') or []
                solids = []
                edges = []
                for child in children:
                    if child.get('closed'):
                        face = _polygon(child.get('vertices') or child.get('points'))
                        if face is not None:
                            solids.append(face)
                    if child.get('a') and child.get('b'):
                        edges.append(LineString([child['a'][:2],child['b'][:2]]))
                if edges:
                    solids.extend(polygonize(unary_union(edges)))
                if solids:
                    bounds = _bounds(row)
                    physical = unary_union(solids)
                    if bounds is not None and bounds.buffer(.01/scale).covers(physical):
                        shape = physical
                elif children and not explicit_column and all(
                    c.get('type') in ('AcDbLine','AcDbPolyline','AcDb2dPolyline','AcDbText','AcDbMText')
                    and not c.get('closed') for c in children):
                    continue
            if shape is None:
                bounds = _bounds(row)
                compact_profile = False
                if bounds is not None:
                    x1,y1,x2,y2 = bounds.bounds
                    compact_profile = all(200 <= n*scale <= 1500 for n in (x2-x1,y2-y1))
                if explicit_column or (outdoor_layer and compact_profile):
                    warn('柱 {} 缺少可核的闭合实体轮廓'.format(handle))
                    if bounds is not None:
                        add(handle, 'column', floor_id(row), bounds, 'unresolved-bounds')
                continue
            if outdoor_layer and not explicit_column:
                x1,y1,x2,y2 = shape.bounds
                if not all(200 <= length*scale <= 1500 for length in (x2-x1, y2-y1)):
                    continue
            add(handle, 'column', floor_id(row), shape, 'native')
    circles = [obs for obs in obstacles if obs['kind']=='rainwater']
    for handle, tag, level, tip in labels:
        if tip is None or not any((not level or not o['floor'] or level == o['floor'])
                                  and o['point'].distance(tip)*scale <= .1 for o in circles):
            warn('雨水引注 {} {} 未匹配实物管圆'.format(tag, handle))
    for i, pipe in enumerate(project.get('rainwaterPipes', ())):
        if pipe.get('freeDrainage') or not pipe.get('point'):
            continue
        pt = Point(pipe['point'][:2])
        level = floor_id(pipe)
        at_point = [o for o in circles if (not level or not o['floor'] or level == o['floor'])
                    and o['point'].distance(pt)*scale <= .1]
        radius_mm = pipe.get('radiusMM')
        if radius_mm is None:
            if not at_point:
                warn('雨水管 {} 楼层 {} 缺可量取实物或已知管径'.format(pipe.get('tag'),level))
            continue
        if isinstance(radius_mm,bool) or not math.isfinite(radius_mm) or radius_mm <= 0:
            raise ValueError('雨水管半径须为有效正数')
        radius = radius_mm/scale
        # A real circle is also checked at its own position, even when the
        # design point matches a different location or a different diameter.
        if len(at_point) == 1 and abs(at_point[0]['radius']-radius)*scale <= .1:
            if level and at_point[0]['floor'] is None:
                at_point[0]['floor'] = level
            continue
        warn('雨水管 {} 楼层 {} 的设计位置与管径缺唯一实物核对'.format(pipe.get('tag'),level))
        add(pipe.get('tag') or str(i), 'rainwater', level, pt.buffer(radius, quad_segs=64), 'design',
            point=pt, radius=radius)
    for i, spec in enumerate(project.get('outdoorObstacles', ())):
        poly = _polygon(spec.get('polygon'))
        if poly is None:
            raise ValueError('室外障碍 {} 缺少有效多边形'.format(spec.get('handle') or i))
        add(spec.get('handle') or 'obstacle-'+str(i+1), spec.get('kind') or '项目障碍',
            floor_id(spec), poly, 'project')
    return obstacles


def obstacle_intersects(obstacle, frame):
    if 'point' in obstacle:
        return frame.distance(obstacle['point']) <= obstacle['radius']
    return frame.intersects(obstacle['geometry'])


def audit_outdoors(rows, project, blocks):
    """Measure even when candidate selection fails or when an installed frame drifted off its proposed slot."""
    from indoor_ac import rectangle
    rows = list(rows)
    minimum = minimum_clearance_mm(project)
    scale = project.get('mmPerUnit', 1)
    panels = _floor_panels(rows, project)
    warnings, issues, installed, pairs, conflicts = [], [], [], [], []
    slots = project.get('slots', {})
    slot_floors = defaultdict(set)
    for system in project.get('systems', []):
        levels = {floor_id(room) for room in system.get('rooms', [])} - {None}
        for choice in system.get('candidates', []):
            slot_floors[choice.get('slot')].update(levels)
    obstacles = outdoor_obstacles(rows,project,warnings=warnings)
    for block in blocks:
        handle = block['handle']
        frames = [p for p in block.get('acParts', []) if p.get('closed')]
        if len(frames)!=1:
            issues.append('外机 {} 缺少唯一实物闭合机框'.format(handle))
            continue
        try:
            frame = rectangle(frames[0]['points'])
        except (TypeError, KeyError, ValueError) as exc:
            issues.append(f'外机 {handle} 的原生机身轮廓无法量取：{exc}')
            continue
        slot_matches = [name for name,spec in slots.items() if spec.get('reuseBlock')==handle or
                        (spec.get('frame') and rectangle(spec['frame']).hausdorff_distance(frame)*scale < 80)]
        slot_levels = set().union(*(slot_floors[name] for name in slot_matches))
        slot_levels.update(floor_id(slots[name]) for name in slot_matches if floor_id(slots[name]))
        actual = floor_id(block)
        panel = _panel_floor(frame, panels)
        if (actual and panel and panel != actual) or ((actual or panel) and slot_levels and (actual or panel) not in slot_levels):
            issues.append('外机 {} 原生楼层或所属图幅与槽位楼层冲突'.format(handle))
        floor = actual or panel or (next(iter(slot_levels)) if len(slot_levels)==1 else None)
        source = 'native' if actual else 'drawing-frame' if panel else 'registered-slot' if floor else 'unknown'
        if not floor:
            issues.append('外机 {} 的所属楼层未能核实'.format(handle))
        elif source == 'registered-slot':
            warnings.append(f'外机 {handle} 所属 {floor} 层仅由已登记槽位推定，原生楼层及独立图幅未能核实')
        installed.append((handle,frame,floor,source))
        for obs in obstacles:
            if floor and obs['floor'] and floor != obs['floor']:
                continue
            if obstacle_intersects(obs,frame):
                conflicts.append(dict(block=handle,obstacle=obs['handle'], floor=floor, kind=obs['kind'],basis=obs['source']))
                issue = ('外机 {} 与 {} {} 的实体相交' if obs['source']!='unresolved-bounds' else
                         '外机 {} 进入 {} {} 待核柱边界，需实测闭合截面')
                issues.append(issue.format(handle,obs['kind'],obs['handle']) +
                              ('，障碍楼层待核' if not obs['floor'] else ''))
    for a,b in combinations(installed,2):
        ha,sa,fa,_ = a
        hb,sb,fb,_ = b
        if not fa or not fb:
            continue
        gap = sa.distance(sb)*scale
        if fa != fb:
            if gap < minimum and 'registered-slot' in (a[3], b[3]):
                issues.append(f'外机 {ha}/{hb} 的 XY 净距不足，所属不同楼层缺少原生楼层或图幅依据')
            continue
        nearest = nearest_points(sa,sb)
        pair = dict(floor=fa, blocks=[ha,hb], clearanceMM=gap,
                    nearestPoints=[list(p.coords[0]) for p in nearest])
        # WCS coordinates may be millions of drawing units. Limit roundoff to
        # coordinate precision; compare unrounded geometric measurements.
        eps = 8*max(math.ulp(abs(x)) for x in (*sa.bounds,*sb.bounds))*scale
        pair['passed'] = gap+eps >= minimum
        pairs.append(pair)
        if not pair['passed']:
            issues.append(f'楼层 {fa} 外机 {ha}/{hb} 实测机身净距 {gap:.6f} mm，低于 {minimum:g} mm')
    return dict(minimumMM=minimum, verified=not issues, issues=issues,warnings=warnings,
                frames=[dict(block=h,floor=f,floorBasis=b,points=list(s.exterior.coords)[:-1]) for h,s,f,b in installed],
                pairs=pairs,obstacleCounts=dict(Counter(o['kind']+'/'+o['source'] for o in obstacles)),
                obstacleConflicts=conflicts)


def compare_installed_slots(report, project, chosen, tolerance):
    """Locate physical frames at the selected or alternative candidate, with no assumed device coordinate."""
    from indoor_ac import rectangle, direction
    frames = [(row, Polygon(row['points'])) for row in report['frames']]
    slots = {name:rectangle(slot['frame']) for name,slot in project['slots'].items() if slot.get('frame')}
    front = direction(project['frontNormal']) if chosen else None
    scale = project.get('mmPerUnit', 1)
    tie = .001/scale
    slot_levels = defaultdict(set)
    for system, choice, _, _ in chosen:
        for candidate in system['candidates']:
            slot_levels[candidate['slot']].add(floor_id(system['rooms'][0]))
    matched_slots = {}
    for row, shape in frames:
        matches = []
        for name, slot in slots.items():
            if row['floor'] not in slot_levels.get(name, set()):
                continue
            edge = shape.hausdorff_distance(slot)
            if edge < tolerance:
                matches.append((shape.centroid.distance(slot.centroid), edge, name))
        if not matches:
            continue
        shortest = min(m[0] for m in matches)
        near = [m for m in matches if m[0] <= shortest+tie]
        best_edge = min(m[1] for m in near)
        best = sorted(m[2] for m in near if m[1] <= best_edge+tie)
        # Coincident labels may denote alternative names for one physical slot.
        # Separate candidate centres equidistant from this AC cannot be attributed.
        ambiguous = any(slots[best[0]].hausdorff_distance(slots[n])>tie for n in best[1:])
        matched_slots[row['block']] = (best, ambiguous)
    assigned = defaultdict(set)
    for index, (system, choice, _, _) in enumerate(chosen):
        floor = floor_id(system['rooms'][0])
        for row, _ in frames:
            hits, ambiguous = matched_slots.get(row['block'], ([],False))
            if row['floor']==floor and not ambiguous and choice['slot'] in hits:
                assigned[row['block']].add(index)
    observed = []
    issues = []
    for index, (system, choice, _, _) in enumerate(chosen):
        floor = floor_id(system['rooms'][0])
        expected = choice['slot']
        expected_center = slots[expected].centroid
        occupied = []
        for row, shape in frames:
            if row['floor'] != floor or assigned.get(row['block'],{index}) != {index}:
                continue
            all_hits, ambiguous = matched_slots.get(row['block'], ([],False))
            hits = sorted(set(all_hits) & {c['slot'] for c in system['candidates']})
            if hits:
                pt = shape.centroid
                to_rear = ((pt.x-expected_center.x)*front[0]+(pt.y-expected_center.y)*front[1])*scale
                occupied.append(dict(block=row['block'],slots=hits,center=[pt.x,pt.y], ambiguous=ambiguous,
                                     rearShiftToExpectedMM=to_rear))
                if ambiguous:
                    issues.append(f"外机 {row['block']} 与不同候选机位 {' / '.join(all_hits)} 等距，归属待核")
        matched = [hit for hit in occupied if expected in hit['slots'] and not hit['ambiguous']]
        passed = len(matched)==1
        observed.append(dict(rooms=system['rooms'],floor=floor,expectedSlot=expected,matched=passed,observed=occupied))
        if not passed:
            where = ', '.join(hit['block']+' @ '+ '/'.join(hit['slots']) for hit in occupied)
            issues.append(f'楼层 {floor} 比选机位 {expected} 实物机框匹配 {len(matched)} 个' +
                          (f'，其他候选处读到 {where}' if where else ''))
    report.update(systems=observed,verified=report['verified'] and not issues)
    report['issues'].extend(issues)
    return issues

