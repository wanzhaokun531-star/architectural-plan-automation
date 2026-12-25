"""Independent enclosure and use checks for native plan openings (coordinates in mm)."""
import hashlib
import json
import math
import re
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, polygonize, unary_union

_OPENINGS = {'TDbOpening', 'TDbCornerWin'}
_EXTERIOR_TYPES = {'security': 'FMD', 'sliding': 'LM', 'open': 'DK'}
_CODE = re.compile(r'^([A-Z]+)\d{4,}[A-Z]?$', re.I)
_TOL = 0.2


def with_native_kinds(source_rows, survey_path):
    """Supplement source object classification using this survey's native LIST rows."""
    from plan_source_intake import parse_list_opening

    directory = Path(survey_path).parent
    try:
        products = json.loads((directory / 'receipt.json').read_text(encoding='utf-8-sig')).get('products') or {}
    except (OSError, ValueError, AttributeError):
        products = {}
    rows = []
    for row in source_rows:
        h = str(row.get('handle') or '').upper()
        if row.get('type') in _OPENINGS and re.fullmatch('[0-9A-F]+', h):
            report = directory / f'list-{h}.txt'
            signed = str(products.get(report.name) or '').upper() if isinstance(products, dict) else ''
            content = report.read_bytes() if signed and report.is_file() else b''
            if content and hashlib.sha256(content).hexdigest().upper() == signed:
                text = content.decode('utf-8-sig', errors='replace')
                if re.search(r'DXF名称[ \t]*[:：][ \t]*TCH_OPENING\b', text, re.I):
                    record = parse_list_opening(text)
                    if record and record.get('handle') == h and record.get('kind'):
                        row = dict(row, openingKind=record['kind'])
                        row['sourceListDimensions'] = {k: record[key] for k, key in (
                            ('openingWidth', 'widthMM'), ('openingHeight', 'heightMM'),
                            ('openingWinSill' if record['kind'] == '窗' else 'openingDoorSill', 'sillMM'))
                            if record.get(key) is not None}
        rows.append(row)
    return rows


def _xy(p):
    if not isinstance(p, (list, tuple)) or len(p) < 2:
        return None
    try:
        xy = tuple(round(float(v), 2) for v in p[:2])
    except (ValueError, TypeError, OverflowError):
        return None
    return xy if all(math.isfinite(v) for v in xy) else None


def opening_spans(row):
    """Return the physical jamb-to-jamb span or the two native corner-to-tip wings."""
    grips = row.get('grips') or ()
    if row.get('type') not in _OPENINGS or len(grips) < 3:
        return ()
    pairs = ((0, 1), (0, 2)) if row['type'] == 'TDbCornerWin' else ((1, 2),)
    segments = []
    for start, end in pairs:
        a, b = _xy(grips[start]), _xy(grips[end])
        if a is None or b is None or a == b:
            return ()
        segments.append(LineString([a, b]))
    return segments


def _walk(node):
    if isinstance(node, dict):
        yield node
        for child in node.get('children') or ():
            yield from _walk(child)


def _kind(row):
    native = str(row.get('openingKind') or row.get('kind') or '')
    if '门联窗' in native or '组合' in native:
        return 'unknown'
    if row.get('type') == 'TDbCornerWin':
        return 'window'
    if '洞' in native or native == 'opening':
        return 'opening'
    if '门' in native or native == 'door':
        return 'door'
    if '窗' in native or native == 'window':
        return 'window'
    if 'HOLE' in str(row.get('layer', '')).upper():
        return 'opening'
    names = ' '.join(str(n.get('blockName') or '') for n in _walk(row.get('geometry'))).upper()
    window = 'WIN2D' in names
    door = 'DOOR' in names or 'DORLIB' in names
    if window != door:
        return 'window' if window else 'door'
    return 'unknown'


def _source_door_type(row):
    literal = str(row.get('doorType') or row.get('openingKind') or row.get('kind') or '')
    for word, typ in (('防盗', 'security'), ('推拉', 'sliding'), ('无门扇', 'open')):
        if word in literal:
            return typ
    if literal in {'普通门', '普通平开门'}:
        return 'ordinary'
    return literal if literal in {*_EXTERIOR_TYPES, 'ordinary'} else ''


def _positive_source(text):
    return (isinstance(text, str) and bool(text.strip()) and
            not re.search(r'待核|未核|待定|(?:待|需|尚未|未)(?:业主|甲方|设计方?)?确认|未定|按默认|推测|暂按|unconfirmed|pending|unknown',
                          text, re.I))


def _confirmed(mapping, handle):
    item = mapping.get(handle) if isinstance(mapping, dict) else None
    return item if isinstance(item, dict) and _positive_source(item.get('source')) else {}


def _door_evidence(mapping, handle):
    """Require both a traceable project location and positive support for the selected use."""
    item = _confirmed(mapping, handle)
    text = item.get('source', '')
    if not text:
        return ''
    typ = item.get('type')
    descriptors = {'security': r'防盗|FMD|security', 'sliding': r'推拉|平移门|sliding',
                   'ordinary': r'普通(?:单扇|双扇)?(?:平开)?门|一般平开门|ordinary', 'open': r'无门扇|门洞|doorless'}
    if typ not in descriptors or not re.search(descriptors[typ], text, re.I):
        return ''
    # Either an explicit documentary reference, a source object, a numbered sheet/row
    # or a dated instruction can identify the cited evidence. Generic assent cannot.
    reference = str(item.get('reference') or '').strip()
    if not (re.search(r'(?<![0-9a-z])'+re.escape(handle)+r'(?![0-9a-z])', text, re.I)
            or re.search(r'第[一二三四五六七八九十0-9]+[行页张条]|[12]\d{3}[-/年]\d|[A-Z]{1,5}-\d{2,}', text, re.I)
            or re.search(r'\d|[#/.]', reference)):
        return ''
    return typ


def _linework(rows):
    lines = []
    for row in rows:
        if row.get('type') != 'TDbWall':
            continue
        grips = row.get('grips') or ()
        if len(grips) < 2:
            continue
        a, b = map(_xy, grips[:2])
        if a and b and a != b:
            line = LineString((a, b))
            bounds = row.get('bounds') or ()
            lo, hi = ([_xy(v) for v in bounds] if len(bounds) == 2 else (None, None))
            # Use the source wall's own signed thickness, including eccentric walls.
            ux, uy = (b[0]-a[0])/line.length, (b[1]-a[1])/line.length
            nx, ny = -uy, ux
            if lo and hi:
                k, n = (0, nx) if abs(nx) >= abs(ny) else (1, ny)
                shifts = ((lo[k] - min(a[k], b[k]))/n, (hi[k] - max(a[k], b[k]))/n)
            else:
                shifts = (0.0, 0.0)
            lines.append((line, nx, ny, min(shifts), max(shifts)))
    return lines


def _junction_links(walls, rows):
    """Close physical joints, without extending a wall across a real gap."""
    links = []
    for line, *_ in walls:
        for tip, inner in (line.coords, line.coords[::-1]):
            dx, dy = (tip[0] - inner[0])/line.length, (tip[1] - inner[1])/line.length
            candidates = []
            for host, nx, ny, lo, hi in walls:
                if line is host or host.distance(Point(tip)) <= _TOL:
                    continue
                origin = host.coords[0]
                offset = (tip[0]-origin[0])*nx + (tip[1]-origin[1])*ny
                forward = dx*nx + dy*ny
                if abs(forward) < 1e-8 or not lo-_TOL <= offset <= hi+_TOL:
                    continue
                reach = -offset/forward
                if reach <= _TOL:
                    continue
                # Both end and intersection must lie within the finite host
                # footprint, including its original left/right eccentricity.
                foot = Point(tip[0]-offset*nx, tip[1]-offset*ny)
                cross = Point(tip[0]+reach*dx, tip[1]+reach*dy)
                if host.distance(foot) <= _TOL and host.distance(cross) <= _TOL:
                    candidates.append((reach, host.interpolate(host.project(cross))))
            if candidates:
                _, point = min(candidates, key=lambda item: item[0])
                links.append(LineString([tip, point.coords[0]]))

    for row in rows:
        if row.get('type') != 'TDbColumn':
            continue
        # A bounding box alone cannot certify contact with a rotated column.
        edges = []
        for part in list(_walk(row.get('geometry'))) + list(row.get('parts') or ()):
            if part.get('type') != 'AcDbLine' and part.get('kind') != 'line':
                continue
            a, b = _xy(part.get('a')), _xy(part.get('b'))
            if a and b and a != b:
                edges.append(LineString([a,b]))
        sections = list(polygonize(unary_union(edges))) if edges else []
        if len(sections) != 1:
            continue
        section = sections[0]
        contacts = []
        for wall, *_ in walls:
            cut = section.intersection(wall)
            if cut.is_empty:
                continue
            tip = next((Point(p) for p in wall.coords if section.covers(Point(p))), None)
            if tip is None and cut.geom_type in ('Point', 'LineString'):
                tip = cut if cut.geom_type == 'Point' else cut.interpolate(0.5, normalized=True)
            if tip is not None:
                contacts.append(tip)
        for i, first in enumerate(contacts):
            for second in contacts[i+1:]:
                if first.distance(second) > _TOL:
                    link = LineString([first, second])
                    if section.covers(link):
                        links.append(link)
    return links


def _offset_wall_return(a, b, native):
    """Only accept a physical right-angle joint with both tips on the opposite wall centre."""
    if abs(a[1]*b[1]+a[2]*b[2]) > 1e-7:
        return False
    for wall, host in ((a,b),(b,a)):
        line, nx, ny, lo, hi = host
        expected = native.get(tuple(line.coords))
        if not expected or len(expected) != 1:
            return False
        left, right = expected[0]
        if (not all(type(v) in (float,int) and math.isfinite(v) and v >= 0 for v in (left,right))
                or min(left,right) > _TOL or not 0 < left+right < min(line.length,wall[0].length)
                or abs(hi-left) > _TOL or abs(lo+right) > _TOL):
            return False
        origin = line.coords[0]
        gaps = [(x-origin[0])*nx+(y-origin[1])*ny for x,y in wall[0].coords]
        if sum(abs(gap-(left-right)/2) <= _TOL for gap in gaps) != 1:
            return False
    return True


def _native_cross(a, b, records, faces, anchors, openings):
    """Prove a four-arm native junction independently of the adopted drawing."""
    if abs(a[1]*b[1]+a[2]*b[2]) > 1.e-7:
        return False
    pt = a[0].intersection(b[0])
    if pt.geom_type != 'Point' or pt.is_empty:
        return False
    support = []
    for line, nx, ny, lo, hi in (a,b):
        match = records.get(tuple(line.coords), ())
        if len(match)!=1:
            return False
        r = match[0]
        left, right = r.get('wallLeft'), r.get('wallRight')
        if (not all(type(v) in (int,float) and math.isfinite(v)
                    for v in (left,right,r.get('wallBase'),r.get('wallHeight')))
                or min(left,right)<=0 or max(abs(hi-left), abs(lo+right))>_TOL
                or r['wallHeight']<=0):
            return False
        support.append(r)
    if (abs(support[0]['wallBase']-support[1]['wallBase'])>_TOL
            or abs(support[0]['wallHeight']-support[1]['wallHeight'])>_TOL):
        return False
    reach = max(max(r['wallLeft'], r['wallRight']) for r in support)
    if (any(Point(p).distance(pt)<=2*reach for wall in (a,b) for p in wall[0].coords)
            or any(g.distance(pt)<reach-_TOL for g in openings)):
        return False
    # In a bow-tie only opposite sectors have bounded interiors. A real
    # intersection here must bound at least three, with two distinct named cells.
    local = [f for f in faces if f.boundary.distance(pt)<=_TOL]
    occupied = set()
    count = 0
    for sx in (-1,1):
        for sy in (-1,1):
            probe = Point(pt.x+1.3*reach*(a[1]*sx+b[1]*sy),
                          pt.y+1.3*reach*(a[2]*sx+b[2]*sy))
            matches = [i for i,f in enumerate(local) if f.contains(probe)]
            if len(matches)==1:
                count += 1
                occupied.add(matches[0])
    return count>=3 and sum(any(local[i].contains(p) for p in anchors) for i in occupied)>=2


_LANDSCAPE_NAMES = {'景观','景观区','景观空间'}


def _interior_faces(rows, faces, evidence):
    """Match a project decision to one labelled cell, never to all rooms of that name."""
    result = {}
    spaces = evidence.get('interiorSpaces') or {}
    if not spaces:
        return result
    levels = {_floor(r) for r in rows if r.get('type')=='TDbWall'} - {None}
    for r in rows:
        handle = r.get('handle')
        item = _confirmed(spaces, handle)
        if (not item or item.get('basis')!='user-confirmed' or not _floor(item)
                or (levels and levels!={_floor(item)}) or '房间' not in str(r.get('layer',''))
                or item.get('name') not in _LANDSCAPE_NAMES):
            continue
        pts = [_xy(g.get('position')) for g in _walk(r.get('geometry'))
               if g.get('visibleForPlot') is not False and str(g.get('value') or '').strip()==item['name']]
        if len(pts)!=1 or not pts[0]:
            continue
        point = Point(pts[0])
        matched = [f for f in faces if f.contains(point) and f.boundary.distance(point)>_TOL]
        if len(matched)==1:
            result[handle] = matched[0]
    return result


def _external_boundaries(rows, evidence, *, noded_network=None, check_native_joints=False,
                         interior_faces=None, exterior_rim=None):
    walls = _linework(rows)
    lines = [w[0] for w in walls]
    net = noded_network if noded_network is not None else unary_union(lines + _junction_links(walls, rows))
    faces = list(polygonize(net))
    # A bow-tie produces two valid faces after noding. Keep that ambiguous
    # instead of treating the crossing as an architectural junction.
    native, records = {}, {}
    for row in rows:
        if row.get('type') == 'TDbWall' and row.get('wallStart') and row.get('wallEnd'):
            key = (_xy(row['wallStart']),_xy(row['wallEnd']))
            native.setdefault(key, []).append((row.get('wallLeft'),row.get('wallRight')))
            records.setdefault(key, []).append(row)
    room_names = {'卧室','儿童房','客厅','起居室','娱乐室','衣帽间','衣帽间书房','卫','公卫','卫生间','厨房','书房','餐厅','储藏间','玄关'}
    anchors = [Point(xy) for r in rows
               if '房间' in str(r.get('layer','')) or (r.get('type')=='AcDbText' and
                    r.get('layer')=='PUB_TEXT' and r.get('geometry',{}).get('value') in room_names)
               for g in _walk(r.get('geometry')) if g.get('visibleForPlot') is not False
               and str(g.get('value') or '').strip() and (xy:=_xy(g.get('position')))]
    spans = [s for r in rows if r.get('type') in _OPENINGS for s in opening_spans(r)]
    crossings = [a[0].intersection(b[0]) for i,a in enumerate(walls) for b in walls[i+1:]
                 if a[0].crosses(b[0]) and not _offset_wall_return(a,b,native)
                 and not (check_native_joints and _native_cross(a,b,records,faces,anchors,spans))]
    bad_faces = [f for f in faces if any(f.distance(c) <= _TOL for c in crossings)]
    outdoor = []
    named_interior = []
    for zone in evidence.get('openAirZones') or ():
        if not isinstance(zone, dict) or not zone.get('source'):
            continue
        vertices = list(map(_xy, zone.get('polygon') or ()))
        if len(vertices) >= 3 and all(vertices):
            polygon = Polygon(vertices)
            if polygon.is_valid and polygon.area > 0:
                outdoor.append(polygon)
    # Source room names, when a bounded enclosed face is explicitly open air.
    outside_words = {'露台','阳台','门廊','天井','庭院','室外平台','室外休闲区','室外休息区','室外门庭','生活阳台','景观阳台'}
    inside_words = {'卧室','卫生间','客厅','起居室','书房','厨房','餐厅','储藏室','衣帽间','办公室'}
    for row in rows:
        if not ('房间' in str(row.get('layer', '')) or row.get('type') in ('TDbRoom', 'TDbRoomName', 'TDbText','AcDbText', 'AcDbMText')):
            continue
        nodes=list(_walk(row.get('geometry')))
        if not nodes and row.get('visibleForPlot') and row.get('type') in ('AcDbText','AcDbMText'):
            for part in row.get('parts',[]):
                if part.get('kind')=='text' and part.get('visibleForPlot') and part.get('bounds'):
                    nodes.append(dict(value=part.get('value'),position=[sum(p)/2 for p in zip(*part['bounds'])]))
        for node in nodes:
            if node.get('visibleForPlot') is False:continue
            name = ''.join(str(node.get('value') or '').split())
            if name not in outside_words | inside_words:
                continue
            pos = _xy(node.get('position'))
            if pos:
                target = outdoor if name in outside_words else named_interior
                target.extend(f for f in faces if f.contains(Point(pos)))
    enclosed = unary_union(faces)
    # An open outer shell can leave one or more closed rooms. A residual room
    # perimeter touching unmatched exterior wall runs is not an exterior datum.
    # Only its exterior classification is uncertain; two closed cells still
    # prove an interior wall. Separate storeys/components remain independent.
    remainder = net.difference(enclosed)
    if not remainder.is_empty and not enclosed.is_empty:
        rem_lines = [remainder] if remainder.geom_type == 'LineString' else [
            g for g in getattr(remainder, 'geoms', ()) if g.geom_type == 'LineString'
        ]
        if len(rem_lines) > 1:
            merged_rem = linemerge(rem_lines)
            rem_parts = [merged_rem] if merged_rem.geom_type == 'LineString' else list(getattr(merged_rem, 'geoms', (merged_rem,)))
        else:
            rem_parts = rem_lines
        all_op_spans = [sp for row in rows if row.get('type') in _OPENINGS for sp in opening_spans(row)]

        def _is_collinear_straight(seg):
            if seg.geom_type != 'LineString' or len(seg.coords) < 2 or seg.length <= _TOL:
                return False
            a, b = seg.coords[0], seg.coords[-1]
            dx, dy = b[0] - a[0], b[1] - a[1]
            base_len = math.hypot(dx, dy)
            if base_len <= _TOL:
                return False
            return all(abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / base_len <= _TOL for p in seg.coords[1:-1])

        kept_rem = []
        for idx_p, part in enumerate(rem_parts):
            if _is_collinear_straight(part) and part.length <= 1500.0:
                p_start = Point(part.coords[0])
                p_end = Point(part.coords[-1])
                t_start = enclosed.boundary.distance(p_start) <= _TOL
                t_end = enclosed.boundary.distance(p_end) <= _TOL
                has_opening = any(sp.distance(part) <= _TOL for sp in all_op_spans)
                touches_other_rem = any(
                    idx_o != idx_p and not (part.length <= 250.0 and other.length <= 250.0) and other.distance(part) <= _TOL
                    for idx_o, other in enumerate(rem_parts)
                )
                free_pt = p_end if t_start else p_start
                near_gap_target = any(
                    idx_o != idx_p and not (part.length <= 250.0 and other.length <= 250.0) and other.distance(free_pt) <= 600.0
                    for idx_o, other in enumerate(rem_parts)
                )
                if (t_start != t_end) and not has_opening and not touches_other_rem and not near_gap_target:
                    continue
            # A named open terrace can have an L-shaped free parapet. Only
            # exclude the remainder when its *whole* footprint is proven outside.
            if (check_native_joints and part.geom_type=='LineString' and len(part.coords)==3
                    and part.is_simple and not part.is_ring and part.envelope.area>0
                    and abs(part.length*2-part.envelope.length)<_TOL
                    and part.envelope.intersection(enclosed).area<_TOL**2
                    and not any(sp.distance(part)<=_TOL for sp in all_op_spans)
                    and sum(enclosed.boundary.distance(Point(p))<=_TOL for p in
                            (part.coords[0],part.coords[-1]))==1):
                names = [r['geometry'].get('value') for r in rows if r.get('type')=='AcDbText'
                         and r.get('layer')=='PUB_TEXT' and r.get('geometry',{}).get('position')
                         and part.envelope.contains(Point(r['geometry']['position'][:2]))]
                if names in (['露台'],['阳台']):
                    continue
            kept_rem.append(part)
        non_stub = unary_union(kept_rem) if kept_rem else LineString()
    else:
        non_stub = remainder
    uncertain = [] if non_stub.is_empty else [
        part.boundary for part in getattr(enclosed, 'geoms', (enclosed,))
        if part.distance(non_stub) <= _TOL]
    # A detached nested ring can enclose a courtyard or an indoor service room.
    # Unioning every planar face would silently classify a nameless courtyard as indoor.
    confirmed = _interior_faces(rows, faces, evidence) if check_native_joints else {}
    for handle,f in list(confirmed.items()):
        if any(f.intersection(p).area>_TOL**2 for p in outdoor):
            bad_faces.append(f)
            del confirmed[handle]
    if interior_faces is not None:
        interior_faces.update(confirmed)
    named = outdoor + named_interior + list(confirmed.values())
    for face in faces:
        for ring in face.interiors:
            island = Polygon(ring)
            if not any(area.covers(island.representative_point()) for area in named):
                bad_faces.append(ring)
    if outdoor:
        # A window on the outer edge of a balcony still has an exterior
        # face after its open-air cell has been removed from the indoor set.
        if exterior_rim is not None:
            exterior_rim.extend((enclosed, unary_union(outdoor).boundary))
        enclosed = enclosed.difference(unary_union(outdoor))
    if check_native_joints:
        # A room named 景观 does not establish that it is open to the sky.
        # Keep only its shared interfaces unresolved, not unrelated openings.
        for row in rows:
            if '房间' not in str(row.get('layer','')):
                continue
            for g in _walk(row.get('geometry')):
                xy = _xy(g.get('position'))
                if xy and str(g.get('value') or '').strip() in _LANDSCAPE_NAMES:
                    for f in faces:
                        if f.contains(Point(xy)) and enclosed.contains(Point(xy)):
                            if confirmed.get(row.get('handle')) is f:
                                continue
                            shared = f.boundary.difference(enclosed.boundary.buffer(_TOL))
                            if not shared.is_empty:
                                bad_faces.append(shared)
    return walls, enclosed, bad_faces, uncertain


def _inventory_level(source_rows, evidence):
    """Return every source opening with a separately determined host-wall side."""
    evidence = evidence or {}
    rooms, rim = {}, []
    walls, enclosed, bad, uncertain = _external_boundaries(
        source_rows, evidence, check_native_joints=True, interior_faces=rooms, exterior_rim=rim)
    result = {}
    for row in source_rows:
        if row.get('type') not in _OPENINGS:
            continue
        handle = str(row.get('handle') or '').upper()
        location = _confirmed(evidence.get('locations'), handle)
        override = location.get('side')
        sides = set()
        exterior_normal = None
        neighbours = []
        for span in opening_spans(row):
            ends = span.coords
            hosts = []
            for line, nx, ny, lo, hi in walls:
                a = line.coords[0]
                distances = [(p[0]-a[0])*nx+(p[1]-a[1])*ny for p in ends]
                if abs(distances[0]-distances[1]) > _TOL or not all(lo-_TOL <= d <= hi+_TOL for d in distances):
                    continue
                projected = LineString([(p[0]-d*nx, p[1]-d*ny) for p, d in zip(ends, distances)])
                if line.buffer(_TOL).covers(projected):
                    hosts.append(projected)
            shell = enclosed
            if (rim and len(hosts)==1 and _kind(row)=='window'
                    and all(edge.buffer(_TOL).covers(hosts[0]) for edge in (rim[0].boundary,rim[1]))):
                shell = rim[0]
            classifications = set()
            for jambs in hosts:
                if enclosed.is_empty or any(f.distance(jambs) <= _TOL for f in bad):
                    classifications.add('unknown')
                elif shell.boundary.buffer(_TOL).covers(jambs):
                    classifications.add('unknown' if any(b.distance(jambs) <= _TOL for b in uncertain) else 'exterior')
                elif enclosed.contains(jambs):
                    classifications.add('interior')
                else:
                    classifications.add('unknown')
            span_side = classifications.pop() if len(hosts) == len(classifications) == 1 else 'unknown'
            sides.add(span_side)
            if span_side == 'interior' and rooms and row.get('type')=='TDbOpening':
                wall = hosts[0]
                a,b = wall.coords
                mid = wall.centroid
                nx,ny = (a[1]-b[1])/wall.length, (b[0]-a[0])/wall.length
                for key,cell in rooms.items():
                    if not cell.boundary.buffer(_TOL).covers(wall):
                        continue
                    for sign in (-1,1):
                        if cell.contains(Point(mid.x+nx*sign,mid.y+ny*sign)):
                            neighbours.append((key,[sign*nx,sign*ny]))
            # A confirmed exterior side can disambiguate a locally closed room next to
            # other unmatched wall runs. Its outward normal still has to come from DWG.
            adopted_exterior = (span_side == 'unknown' and override == 'exterior'
                                and location.get('basis') == 'user-confirmed' and len(hosts) == 1 and not enclosed.is_empty
                                and enclosed.boundary.buffer(_TOL).covers(hosts[0]))
            if (span_side == 'exterior' or adopted_exterior) and row.get('type') == 'TDbOpening' and _kind(row) in ('window','door'):
                wall = hosts[0]
                a, b = wall.coords
                nx, ny = (a[1]-b[1])/wall.length, (b[0]-a[0])/wall.length
                mid = wall.interpolate(.5, normalized=True)
                plus = shell.contains(Point(mid.x+nx, mid.y+ny))
                minus = shell.contains(Point(mid.x-nx, mid.y-ny))
                if plus != minus:
                    exterior_normal = [-nx, -ny] if plus else [nx, ny]
        side = sides.pop() if len(sides) == 1 else 'unknown'
        if side == 'unknown' and override in {'exterior', 'interior'}:
            side = override
        result[handle] = {'side': side, 'kind': _kind(row), 'doorType': _source_door_type(row)}
        if side=='interior' and len(neighbours)==1:
            result[handle].update(interiorSpace=neighbours[0][0],spaceNormal=neighbours[0][1])
        if exterior_normal is not None:
            result[handle]['exteriorNormal'] = exterior_normal
    return result


def build_wall_floor_map(wall_heights):
    """Build {WALL_HANDLE: normalized_floor} and detect cross-floor handle conflicts from frozen wallHeights."""
    mapping = {}
    conflicts = []
    if not isinstance(wall_heights, dict):
        return mapping, conflicts
    for entry in wall_heights.get('floors') or ():
        if not isinstance(entry, dict):
            continue
        fl = entry.get('floor')
        if fl is None:
            continue
        fl_str = str(fl).strip().upper().removeprefix('F').removesuffix('F')
        for raw_w in (entry.get('walls') or entry.get('handles') or ()):
            wh = str(raw_w.get('handle') if isinstance(raw_w, dict) else raw_w or '').strip().upper()
            if not wh:
                continue
            if wh in mapping and mapping[wh] != fl_str:
                conflicts.append((wh, mapping[wh], fl_str))
            else:
                mapping[wh] = fl_str
    return mapping, conflicts


def _floor(row, wall_floor_map=None):
    if wall_floor_map:
        handle = str(row.get('handle') or '').strip().upper()
        if handle and handle in wall_floor_map:
            return str(wall_floor_map[handle]).strip().upper().removeprefix('F').removesuffix('F')
    value = row.get('floor')
    if value is None:
        value = row.get('storey')
    if value is not None:
        return str(value).strip().upper().removeprefix('F').removesuffix('F')
    m = re.match(r'^F(\d+)[_-]', str(row.get('layer', '')), re.I)
    return m[1] if m else None


def _handle_records(evidence):
    normalized = dict(evidence or {})
    for field in ('added', 'deleted', 'doors', 'locations', 'dimensions', 'interiorSpaces'):
        records = normalized.get(field)
        if records is None:
            continue
        if not isinstance(records, dict):
            raise ValueError(f'{field} 须为按句柄登记的对象')
        keys = {str(k).strip().upper(): value for k, value in records.items()}
        if len(keys) != len(records):
            raise ValueError(f'{field} 中存在大小写归一后重复的句柄')
        normalized[field] = keys
    return normalized


def inventory(source_rows, evidence=None):
    """Separate superimposed source storeys before polygonizing walls and locating openings."""
    evidence = _handle_records(evidence)
    levels = {_floor(r) for r in source_rows if r.get('type') == 'TDbWall'} - {None}
    if len(levels) < 2:
        result = _inventory_level(source_rows, evidence)
        for row in source_rows:
            handle = str(row.get('handle') or '').upper()
            if handle in result:
                result[handle]['floor'] = (_floor(row) or _floor(_confirmed(evidence.get('locations'), handle))
                                           or next(iter(levels), None))
        return result
    grouped = {level: [] for level in levels}
    for row in source_rows:
        level = _floor(row)
        if level in grouped:
            grouped[level].append(row)
    extent = {level: unary_union([w[0] for w in _linework(rows)]).envelope.buffer(_TOL)
              for level,rows in grouped.items()}
    unknown = {}
    for row in source_rows:
        if _floor(row) in levels:
            continue
        grips, bounds = row.get('grips') or (), row.get('bounds') or ()
        pos = _xy(grips[0]) if grips else None
        if not pos and len(bounds)==2 and all(_xy(p) for p in bounds):
            pos = tuple((x+y)*.5 for x,y in zip(_xy(bounds[0]),_xy(bounds[1])))
        if pos is None:
            pos = next((pt for n in _walk(row.get('geometry')) if (pt:=_xy(n.get('position')))),None)
        matches = [level for level,box in extent.items() if pos and box.covers(Point(pos))]
        handle = str(row.get('handle') or '').upper()
        source_level = _floor(_confirmed(evidence.get('locations'), handle))
        if source_level in matches:
            matches = [source_level]
        if len(matches)==1:
            grouped[matches[0]].append(row)
        elif row.get('type') in _OPENINGS:
            unknown[handle] = dict(side='unknown',kind=_kind(row),doorType=_source_door_type(row))
    result = dict(unknown)
    for level, rows in grouped.items():
        zones = []
        for zone in evidence.get('openAirZones', ()):
            if not isinstance(zone,dict):
                continue
            tagged = _floor(zone)
            if tagged == level:
                zones.append(zone)
            elif not tagged:
                vertices = [_xy(p) for p in zone.get('polygon', ())]
                hit = [k for k,box in extent.items() if vertices and
                       all(p and box.covers(Point(p)) for p in vertices)]
                if hit == [level]:
                    zones.append(zone)
        local = _inventory_level(rows, dict(evidence, openAirZones=zones))
        result.update({h: dict(item, floor=level) for h, item in local.items()})
    return result


def expected_prefix(kind, side, door_type=''):
    if kind == 'opening':
        return 'DK'
    if side not in {'exterior', 'interior'}:
        return ''
    if kind == 'window':
        return 'LC' if side == 'exterior' else 'C'
    if kind == 'door' and door_type == 'open':
        return 'DK'
    if kind == 'door':
        if side == 'interior':
            return 'M'
        return _EXTERIOR_TYPES.get(door_type, '')
    return ''


def _tl11_remeasure(source_rows, model_rows, evidence):
    """Use original hinge geometry, reopened grips and both wall faces, never the planned endpoints alone."""
    from daily_details import measure_doors
    from plan_components import _parts
    items = {h: d for h, d in (evidence.get('dimensions') or {}).items()
             if isinstance(d, dict) and d.get('basis') == 'source-dwg'
             and isinstance(d.get('moveAuthorization'), dict) and d['moveAuthorization'].get('basis') == 'TL11-auto'}
    if not items:
        return {}
    caps = [dict(handle=h, kind='door', number='M0000') for h in items]
    originals = {}
    for obj in source_rows:
        h = obj.get('handle')
        if h in items and obj.get('type') == 'TDbOpening' and len(obj.get('nativeOpeningEnds') or []) == 2:
            originals[h] = dict(obj, grips=[None, *obj['nativeOpeningEnds']])
    before = measure_doors([originals.get(r.get('handle'), r) for r in source_rows], caps)
    after = measure_doors(model_rows, caps)
    result = {}
    for h in items.keys() & originals.keys() & before.keys() & after.keys():
        d, end, item = before[h], after[h], items[h]
        auth = item['moveAuthorization']
        meta = (evidence.get('doors') or {}).get(h) or {}
        if (not evidence.get('_sourceSHA256') or auth.get('sourceSHA256') != evidence['_sourceSHA256']
                or meta.get('type') != 'ordinary' or meta.get('protected') or meta.get('locked')
                or not d.get('host') or d['host'] != end.get('host') or auth.get('host') != d['host']
                or d['axis'] != end['axis'] or d['width'] != end['width']
                or None in d['gaps'] + end['gaps'] or min(d['gaps'] + end['gaps']) < 0):
            continue
        arcs = [r for r in _parts(originals[h].get('geometry') or {})
                if r.get('type') == 'AcDbArc' and r.get('visibleForPlot', True)]
        if len(arcs) != 1 or not _xy(arcs[0].get('center')):
            continue
        axis, gaps = d['axis'], d['gaps']
        lo, hi = sorted(p[axis] for p in d['ends'])
        pin = arcs[0]['center'][axis]
        if min(abs(pin-lo), abs(pin-hi)) > max(1, (hi-lo)*.12):
            continue
        side = int(pin > (lo+hi)/2) if abs(gaps[0]-gaps[1]) < .01 else int(gaps[1] < gaps[0])
        target = d.get('target')
        if not target and d['width'] in (120,140) and auth.get('target')==100:
            # Thin partitions require an original-bound explicit measured adoption.
            from plan_runtime_identity import digest
            from pathlib import Path
            record=Path(item.get('recordFile') or '')
            quote=item.get('quote') or ''
            if record.is_file() and digest(record)==item.get('recordSHA256') and quote:
                text=record.read_text('utf-8-sig')
                if (evidence['_sourceSHA256'] in text and quote in text and quote.strip() and quote.split()[0].upper()==h
                        and '薄' in quote and f"净垛 {gaps[side]:g} 调至 {auth['target']}，" in quote
                        and f"{'XY'[axis]} {'正' if (auth['target']-gaps[side])*(1-2*side)>0 else '负'}向平移 {abs(auth['target']-gaps[side]):g} mm" in quote):
                    target=100
        if not target or target != auth.get('target') or auth.get('side') != side:
            continue
        shift = round((target-gaps[side])*(1-2*side), 5)
        delta = [0., 0.]
        delta[axis] = shift
        expected = [gaps[0]+shift, gaps[1]-shift]
        ends = [[p[0]+delta[0], p[1]+delta[1]] for p in d['ends']]
        def close(a, b):
            return (isinstance(b, (list, tuple)) and len(b) == len(a)
                    and all(type(x) in (int, float) for x in b) and math.dist(a, b) < .1)
        points = item.get('endpoints')
        if (abs(shift) <= d['width'] and close(delta, item.get('delta')) and close(gaps, auth.get('gaps'))
                and close(expected, auth.get('expectedGaps')) and close(expected, end['gaps'])
                and isinstance(points, list) and len(points) == 2
                and all(close(a, b) for a, b in zip(ends, points))):
            result[h] = ends
    return result


def check(source_rows, model_rows, evidence=None, *, ordinary_numbers=None, prefix_audit=None, inferred=None):
    """Check all source and final openings; evidence records independent door use/deletions."""
    try:
        evidence = _handle_records(evidence)
    except ValueError as exc:
        return [dict(check='p0-opening-evidence-conflict', object='门窗依据', detail=str(exc))]
    def by_handle(rows):
        entries = [(str(r.get('handle') or '').strip().upper(), r) for r in rows if r.get('type') in _OPENINGS]
        result = dict(entries)
        if len(result) != len(entries) or '' in result:
            raise ValueError('原图或成图洞口含空句柄或归一后重复句柄')
        return result

    try:
        source_by_handle, final = by_handle(source_rows), by_handle(model_rows)
    except ValueError as exc:
        return [dict(check='p0-opening-evidence-conflict', object='门窗清单', detail=str(exc))]
    moves = _tl11_remeasure(source_rows, model_rows, evidence)
    original = inventory(source_rows, evidence)
    for handle,info in (inferred or {}).items():
        if original[handle]['side']=='unknown' and original[handle]['kind']==info['kind']:
            original[handle]=info
    issues = []

    def issue(key, handle, detail):
        issues.append({'check': key, 'object': handle, 'detail': detail})

    added_records = evidence.get('added') or {}
    deleted_records = evidence.get('deleted') or {}
    for h in sorted(added_records):
        if h not in final or h in original:
            issue('p0-opening-addition-mismatch', h, '确认新增的洞口未在终图找到或该句柄已属于原图。')
    for h in sorted(deleted_records):
        if h not in original or h in final:
            issue('p0-opening-deletion-mismatch', h, '确认删除与原图、终图逐樘对照结果不符。')

    # New native openings also require classification in the finished wall network.
    added = set(final) - set(original)
    if added:
        final_inventory = inventory(model_rows, evidence)
        for h in sorted(added):
            info = final_inventory[h]
            supplied = _confirmed(added_records, h)
            if not supplied:
                issue('p0-opening-addition-unverified', h, '终图多出的洞口缺逐樘采用依据。')
                continue
            adopted_kind = supplied.get('kind')
            if adopted_kind not in {'door','window','opening'}:
                issue('p0-opening-type-unverified', h, '新增洞口缺少独立采用类别。')
                continue
            original[h] = dict(info,kind=adopted_kind)
    for h, info in original.items():
        if h not in final:
            reason = (evidence.get('deleted') or {}).get(h)
            reason_text = reason.get('source') if isinstance(reason, dict) else reason
            if not _positive_source(reason_text):
                issue('p0-opening-missing', h, '原图洞口未在终图重开找到，缺少逐樘删除依据。')
            continue
        source = source_by_handle.get(h)
        if source and (source.get('nativeGeometryRead') or 'openingWidth' in source or 'cornerWidth1' in source):
            adopted = _confirmed(evidence.get('dimensions'), h)
            if adopted.get('basis') == 'source-dwg':
                # A retained opening takes every measurement from the independently reopened source.
                if adopted.get('sourceHandle') and str(adopted['sourceHandle']).upper() != h:
                    issue('p0-opening-evidence-unverified', h, '原图尺寸引用的句柄与本洞口不符。')
                auth = adopted.get('moveAuthorization')
                adopted = {}
                if isinstance(auth, dict) and auth.get('basis') == 'TL11-auto':
                    if h not in moves or info['kind'] != 'door':
                        issue('p0-opening-jamb', h, 'TL11 原门铰侧、宿主、沿墙位移或双端净垛与独立实测不符。')
                    else:
                        adopted = dict(endpoints=moves[h])
            if source['type'] == 'TDbOpening':
                expected_ends = adopted.get('endpoints', source.get('nativeOpeningEnds', (source.get('grips') or [])[1:3]))
                actual_ends = (final[h].get('grips') or [])[1:3]
                before = [_xy(p) for p in (expected_ends or [])]
                after = [_xy(p) for p in actual_ends]
                if (len(before) != 2 or len(after) != 2 or None in before or None in after or
                        min(max(math.dist(p, q) for p, q in zip(before, ends)) for ends in (after, after[::-1])) > 1):
                    issue('p0-opening-geometry', h, '原图或冻结采用的洞口两端与成图实际洞口定位未核符。')
            fields = ['openingHeight', 'openingWidth'] if source['type'] == 'TDbOpening' else ['openingHeight', 'cornerWidth1', 'cornerWidth2']
            if info['kind'] in ('door', 'window'):
                sill = 'openingWinSill' if info['kind'] == 'window' else 'openingDoorSill'
                if sill in adopted or source.get(sill) is not None:
                    fields.append(sill)
            for field in fields:
                expected = adopted.get(field, source.get(field))
                actual = final[h].get(field)
                if (not all(type(n) in (float, int) and math.isfinite(n) and ('Sill' in field or n > 0) for n in (expected, actual))
                        or not math.isclose(expected, actual, abs_tol=0.5, rel_tol=0)):
                    issue('p0-opening-dimension', h, f'{field} 原图或采用值 {expected} 与成图实读 {actual} 未核符。')
        side, kind = info['side'], info['kind']
        overrides = evidence.get('doors') or {}
        adopted_type = _door_evidence(overrides, h)
        if h in overrides and not adopted_type:
            issue('p0-opening-evidence-unverified', h, '门型采用记录缺具体用途、可定位来源，或仍标记待核。')
        dtype = adopted_type or info['doorType']
        if side == 'unknown' and kind != 'opening':
            issue('p0-opening-side-unverified', h, '源墙网络无法唯一确定洞口内外，须核对墙闭合、交叉或室外平台。')
            continue
        exp = expected_prefix(kind, side, dtype)
        exact_number = None
        if kind == 'door' and side == 'exterior' and adopted_type == 'ordinary':
            exact_number = (ordinary_numbers or {}).get(h)
            if exact_number:
                exp = 'M'
        if not exp:
            from plan_opening_facts import swing, exterior_swing
            direction=exterior_swing(info,swing(source)) if kind=='door' else None
            message='外门须逐樘确认防盗、推拉或其他具体门型。' if kind=='door' else '未能从源洞口识别类别。'
            if direction:
                row=final[h]
                number=row.get('openingLabel') or ''
                level=info.get('floor') or _floor(source) or ''
                message=(f'{level}层' if level else '')+f'{direction}外门，实读 {number}。须核防护要求及完整门号。'
                visible={p.get('value') for p in row.get('parts',[]) if p.get('kind')=='text'
                         and p.get('visibleForPlot') is not False and _CODE.fullmatch(str(p.get('value','')))}
                if not number or visible!={number}:
                    issue('p0-opening-display-mismatch',h,'未定型外门原生编号与可见字叶不符。')
            issue('p0-opening-type-unverified', h, message)
            continue
        row = final[h]
        final_kind = _kind(row)
        final_type = _source_door_type(row) if final_kind == 'door' else ''
        if dtype and final_type and dtype != final_type:
            issue('p0-opening-native-door-type', h, '终图可读门型与采用用途不一致。')
        if final_kind not in {'unknown',kind}:
            issue('p0-opening-native-kind', h, '采用类别与终图原生洞口类别不一致。')
        direct = str(row.get('openingLabel') or '').strip()
        comp_sup = _confirmed(evidence.get('compositeSuppressed') or {}, h)
        if not direct:
            master_h = str(comp_sup.get('master') or '').strip().upper()
            if master_h and master_h in final and str(final[master_h].get('openingLabel') or '').strip():
                continue
            issue('p0-opening-native-label-missing', h, '天正对象自身编号为空，须核对原生特性并写入对象编号。')
            continue
        labels = {direct}
        labels.update(str(p['value']).strip() for p in row.get('parts') or ()
                      if p.get('kind') == 'text' and _CODE.fullmatch(str(p.get('value') or '').strip()))
        labels.discard('')
        if prefix_audit is not None:
            prefix_audit[h] = dict(kind=kind, side=side, doorType=dtype, adopted=bool(adopted_type),
                                   expected=exp, native=direct, labels=sorted(labels),
                                   ordinaryApproval=exact_number)
        if exact_number and labels != {exact_number}:
            issue('p0-exterior-door-number', h, f'本樘普通外门批准采用 {exact_number}，终图实读 {", ".join(sorted(labels))}。')
        if any(not (m := _CODE.fullmatch(label)) or m.group(1) != exp for label in labels):
            issue('p0-opening-prefix', h, f'按源墙及洞口用途应为 {exp}，终图实读 {", ".join(sorted(labels))}。')
        if any(label != direct for label in labels):
            issue('p0-opening-display-mismatch', h, '原生编号与实际显示字叶不一致：'+', '.join(sorted(labels)))
        normal = info.get('exteriorNormal')
        if kind=='window' and normal and row.get('type') == 'TDbOpening':
            text = [p for p in row.get('parts') or () if p.get('kind') == 'text'
                    and p.get('value') == direct and p.get('visibleForPlot') is not False]
            spans = list(opening_spans(row))
            bounds = text[0].get('bounds') if len(text) == 1 else None
            if len(spans) == 1 and isinstance(bounds, (list, tuple)) and len(bounds) == 2 and all(_xy(pt) for pt in bounds):
                center = spans[0].interpolate(.5, normalized=True)
                label_center = [(a+b)*.5 for a, b in zip(_xy(bounds[0]), _xy(bounds[1]))]
                signed = (label_center[0]-center.x)*normal[0] + (label_center[1]-center.y)*normal[1]
                if signed <= _TOL:
                    issue('p0-window-caption-side', h, '源墙围合已确定外侧，终图原生窗号中心未置于该侧。')
            elif 'openingTextHeight' in row:
                issue('p0-window-caption-side-unverified', h, '缺少唯一可见的原生窗号字框或实际洞口端点，无法核实外侧。')
    for group in evidence.get('crossStorey') or ():
        ids = group.get('handles', []) if isinstance(group,dict) else []
        if isinstance(ids, list) and all(isinstance(h, str) for h in ids):
            ids = [h.strip().upper() for h in ids]
        if (not isinstance(ids,list) or not all(isinstance(h,str) for h in ids)
                or len(ids)<2 or len(set(ids))!=len(ids) or not _positive_source(group.get('source'))):
            issue('p0-cross-storey-evidence', str(ids), '跨层通窗须提供上下层不同洞口及独立模型依据。')
            continue
        labels = []
        for h in ids:
            if h not in final or original.get(h,{}).get('kind') != 'window':
                issue('p0-cross-storey-member', h, '跨层通窗的该层缺少原生窗。')
            else:
                labels.append(str(final[h].get('openingLabel') or '').strip().upper())
        levels = [original.get(h, {}).get('floor') for h in ids]
        if None in levels or len(set(levels)) != len(ids):
            issue('p0-cross-storey-floor', ','.join(ids), '跨层通窗须逐樘核实来源楼层，且同组须分别属于不同楼层。')
        elif all(h in source_by_handle and h in final for h in ids):
            # Distinct floors can still refer to unrelated windows. Compare centres and axes
            # in measured common coordinates, or directly for superimposed model floors.
            from p0_axes import _mapped, _registration
            registry = evidence.get('storeyRegistration') or {}
            anchors = None
            reference = None
            try:
                model = {str(r.get('handle') or '').upper(): r for r in source_rows}
                for h, level in zip(ids, levels):
                    transform = None
                    if registry:
                        transform, current = _registration(registry.get(level), model, set(ids))
                        if anchors is not None:
                            shared = anchors.keys() & current.keys()
                            if (len(shared) < 2 or any(math.dist(anchors[k], current[k]) > 1 for k in shared)
                                    or max(math.dist(anchors[i], anchors[j]) for i in shared for j in shared) < 1):
                                raise ValueError('缺两层共同控制点')
                        anchors = current
                    for opening in (source_by_handle[h], final[h]):
                        pts = [_xy(p) for p in (opening.get('grips') or [])[:3]]
                        if len(pts) != 3 or None in pts or math.dist(pts[1], pts[2]) < 1:
                            raise ValueError('窗中心或端点不可读')
                        if transform:
                            pts = [_mapped(p, transform) for p in pts]
                        direction = LineString(pts[1:]).length
                        unit = [(pts[2][i] - pts[1][i])/direction for i in (0, 1)]
                        if reference is None:
                            reference = pts[0], unit
                        elif (math.dist(pts[0], reference[0]) > 1 or
                              abs(unit[0]*reference[1][1] - unit[1]*reference[1][0]) > 0.001):
                            raise ValueError('窗中心或窗轴向与对应楼层不符')
            except ValueError as exc:
                issue('p0-cross-storey-location', ','.join(ids), str(exc))
        if len(set(labels)) > 1:
            issue('p0-cross-storey-number', ','.join(ids), '同一整窗在各层的原生编号不同：'+', '.join(labels))
    return issues
