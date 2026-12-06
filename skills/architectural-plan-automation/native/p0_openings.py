"""Independent enclosure and use checks for native plan openings (coordinates in mm)."""
import hashlib
import json
import math
import re
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union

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
                   'ordinary': r'普通门|一般平开门|ordinary', 'open': r'无门扇|门洞|doorless'}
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


def _external_boundaries(rows, evidence, *, noded_network=None):
    walls = _linework(rows)
    lines = [w[0] for w in walls]
    net = noded_network if noded_network is not None else unary_union(lines + _junction_links(walls, rows))
    faces = list(polygonize(net))
    # A bow-tie produces two valid faces after noding. Keep that ambiguous
    # instead of treating the crossing as an architectural junction.
    crossings = [a.intersection(b) for i, a in enumerate(lines) for b in lines[i+1:] if a.crosses(b)]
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
    outside_words = {'露台', '阳台', '门廊', '天井', '庭院', '室外平台'}
    inside_words = {'卧室','卫生间','客厅','起居室','书房','厨房','餐厅','储藏室','衣帽间','办公室'}
    for row in rows:
        if not ('房间' in str(row.get('layer', '')) or row.get('type') in ('TDbRoom', 'TDbRoomName', 'TDbText','AcDbText', 'AcDbMText')):
            continue
        for node in _walk(row.get('geometry')):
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
    uncertain = [] if remainder.is_empty else [
        part.boundary for part in getattr(enclosed, 'geoms', (enclosed,))
        if part.distance(remainder) <= _TOL]
    # A detached nested ring can enclose a courtyard or an indoor service room.
    # Unioning every planar face would silently classify a nameless courtyard as indoor.
    named = outdoor + named_interior
    for face in faces:
        for ring in face.interiors:
            island = Polygon(ring)
            if not any(area.covers(island.representative_point()) for area in named):
                bad_faces.append(ring)
    if outdoor:
        enclosed = enclosed.difference(unary_union(outdoor))
    return walls, enclosed, bad_faces, uncertain


def _inventory_level(source_rows, evidence):
    """Return every source opening with a separately determined host-wall side."""
    evidence = evidence or {}
    walls, enclosed, bad, uncertain = _external_boundaries(source_rows, evidence)
    result = {}
    for row in source_rows:
        if row.get('type') not in _OPENINGS:
            continue
        handle = str(row.get('handle') or '').upper()
        grips = row.get('grips') or ()
        mid = _xy(grips[0]) if grips else None
        ends = list(map(_xy, grips[1:3]))
        side = 'unknown'
        if mid and len(ends) == 2 and all(ends) and ends[0] != ends[1]:
            hosts = []
            for line, nx, ny, lo, hi in walls:
                a = line.coords[0]
                distances = [(p[0]-a[0])*nx+(p[1]-a[1])*ny for p in ends]
                if abs(distances[0]-distances[1]) > _TOL or not all(lo-_TOL <= d <= hi+_TOL for d in distances):
                    continue
                projected = LineString([(p[0]-d*nx, p[1]-d*ny) for p, d in zip(ends, distances)])
                if line.buffer(_TOL).covers(projected):
                    hosts.append(projected)
            classifications = set()
            for jambs in hosts:
                if enclosed.is_empty or any(f.distance(jambs) <= _TOL for f in bad):
                    classifications.add('unknown')
                elif enclosed.boundary.buffer(_TOL).covers(jambs):
                    classifications.add('unknown' if any(b.distance(jambs) <= _TOL for b in uncertain) else 'exterior')
                elif enclosed.contains(jambs):
                    classifications.add('interior')
                else:
                    classifications.add('unknown')
            if len(hosts) == 1 and len(classifications) == 1:
                side = classifications.pop()
        override = _confirmed(evidence.get('locations'), handle).get('side')
        if side == 'unknown' and override in {'exterior', 'interior'}:
            side = override
        result[handle] = {'side': side, 'kind': _kind(row), 'doorType': _source_door_type(row)}
    return result


def _floor(row):
    value = row.get('floor')
    if value is None:
        value = row.get('storey')
    if value is not None:
        return str(value).strip().upper().removeprefix('F')
    m = re.match(r'^F(\d+)[_-]', str(row.get('layer', '')), re.I)
    return m[1] if m else None


def inventory(source_rows, evidence=None):
    """Separate superimposed source storeys before polygonizing walls and locating openings."""
    evidence = evidence or {}
    levels = {_floor(r) for r in source_rows if r.get('type') == 'TDbWall'} - {None}
    if len(levels) < 2:
        return _inventory_level(source_rows, evidence)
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
        result.update(_inventory_level(rows,dict(evidence,openAirZones=zones)))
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


def check(source_rows, model_rows, evidence=None):
    """Check all source and final openings; evidence records independent door use/deletions."""
    evidence = evidence or {}
    original = inventory(source_rows, evidence)
    final = {str(r.get('handle', '')).upper(): r for r in model_rows if r.get('type') in _OPENINGS}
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
            if not _positive_source(reason):
                issue('p0-opening-missing', h, '原图洞口未在终图重开找到，缺少逐樘删除依据。')
            continue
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
        if not exp:
            issue('p0-opening-type-unverified', h, '外门须逐樘确认防盗、推拉或其他具体门型。' if kind == 'door' else '未能从源洞口识别类别。')
            continue
        row = final[h]
        final_kind = _kind(row)
        final_type = _source_door_type(row) if final_kind == 'door' else ''
        if dtype and final_type and dtype != final_type:
            issue('p0-opening-native-door-type', h, '终图可读门型与采用用途不一致。')
        if final_kind not in {'unknown',kind}:
            issue('p0-opening-native-kind', h, '采用类别与终图原生洞口类别不一致。')
        direct = str(row.get('openingLabel') or '').strip()
        if not direct:
            issue('p0-opening-native-label-missing', h, '天正对象自身编号为空，须核对原生特性并写入对象编号。')
            continue
        labels = {direct}
        labels.update(str(p['value']).strip() for p in row.get('parts') or ()
                      if p.get('kind') == 'text' and _CODE.fullmatch(str(p.get('value') or '').strip()))
        labels.discard('')
        if any(not (m := _CODE.fullmatch(label)) or m.group(1) != exp for label in labels):
            issue('p0-opening-prefix', h, f'按源墙及洞口用途应为 {exp}，终图实读 {", ".join(sorted(labels))}。')
        if any(label != direct for label in labels):
            issue('p0-opening-display-mismatch', h, '原生编号与实际显示字叶不一致：'+', '.join(sorted(labels)))
    for group in evidence.get('crossStorey') or ():
        ids = group.get('handles', []) if isinstance(group,dict) else []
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
        if len(set(labels)) > 1:
            issue('p0-cross-storey-number', ','.join(ids), '同一整窗在各层的原生编号不同：'+', '.join(labels))
    return issues
