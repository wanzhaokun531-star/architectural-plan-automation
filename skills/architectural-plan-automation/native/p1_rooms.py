"""Reconstruct bathroom cells and their doors, external windows and solid wall segments."""
from collections import defaultdict
import hashlib
import math
import re
import unicodedata

from shapely import union_all
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union

from p0_holes import WET_NAMES, TEXT_TYPES
from p0_openings import (_OPENINGS, _TOL, _external_boundaries, _floor, _junction_links,
                         _kind, _linework, _walk, _xy)


_BATHS = (WET_NAMES - {'厨房', '中厨', '西厨'}) | {'私卫', '独卫', '独立卫生间', '公共卫生间', '无障碍卫生间', '男卫生间', '女卫生间', '男卫', '女卫', 'WC'}
KITCHEN_NAMES = {'厨房', '西厨', '中厨', '开放式厨房', '开放厨房', '灶房'}
_OTHER_ROOMS = KITCHEN_NAMES | {'卧室', '主卧', '次卧', '客厅', '起居室', '餐厅', '卧房', '书房',
                '储藏室', '衣帽间', '过厅', '门厅', '堂屋', '阳台', '露台', '门廊', '天井', '庭院', '室外平台'}
_TOILET = re.compile(r'马桶|坐便器|座便器|蹲便器|蹲厕|坐厕|\b(?:toilet|water closet)\b', re.I)
_DECORATION = ('图签', '图框', '图例表', '表格', 'SHEET_TEMPLATE')
_ROOM_TAG = re.compile(r'房名|房间名|ROOM[ _-]*(?:NAME|TAG|LABEL)', re.I)


def _room_use(value):
    name = ''.join(unicodedata.normalize('NFKC', str(value or '')).split())
    name = re.sub(r'^(?:(?:负?[一二三四五六七八九十\d]+|首|地上[一二三四五六七八九十\d]+|地下[一二三四五六七八九十\d]+)层|F?\d+F|F\d+)[_、-]?', '', name, flags=re.I)
    # Accept numbered room names, while excluding dimensions and annotations.
    if name.upper() == 'WC':
        return 'WC'
    return re.sub(r'(?:[-_]?(?:[一二三四五六七八九十\d]+|[A-Z])|\((?:[一二三四五六七八九十\d]+|[A-Z])\))$', '', name)


def is_bathroom_name(value):
    return _room_use(value) in _BATHS


def is_other_room_name(value):
    return _room_use(value) in _OTHER_ROOMS


def block_room_name(row):
    """Read the displayed name on a room-tag block, excluding furniture and title blocks."""
    if row.get('type') != 'AcDbBlockReference' or row.get('visibleForPlot') is False:
        return ''
    layer = str(row.get('layer', '')).upper()
    if ('图例' in layer or any(k in layer for k in _DECORATION)
            or str(row.get('space','')).lower() in ('paper','paperspace')):
        return ''
    identity = ' '.join(str(row.get(k) or '') for k in ('layer','effectiveBlockName','blockName'))
    if not _ROOM_TAG.search(identity):
        return ''
    geometry = row.get('geometry') or {}
    rendered = ''.join(str(v['value']) for v in _walk(geometry) if v.get('value'))
    if not rendered:
        rendered = ''.join(str(v['value']) for v in row.get('parts',()) if v.get('kind')=='text' and v.get('value'))
    if not rendered:
        rendered = ''.join(str(v) for v in row.get('blockTexts') or () if v)
    if rendered:
        return rendered if is_bathroom_name(rendered) or is_other_room_name(rendered) else ''
    properties = geometry.get('dynamicProperties') or row.get('dynamicProperties') or {}
    names = {str(value) for key,value in properties.items()
             if ('可见性' in key or 'visibility' in key.lower() or _ROOM_TAG.search(key))
             and (is_bathroom_name(value) or is_other_room_name(value))}
    return names.pop() if len(names)==1 else ''


def _source_anchor(row):
    """A source text anchor or toilet insertion grip; dynamic block extents include hidden states."""
    kind = row.get('type')
    geometry = row.get('geometry') or {}
    layer = str(row.get('layer', '')).upper()
    if (row.get('visibleForPlot') is False or str(row.get('space', '')).lower() in ('paper', 'paperspace') or '图例' in layer
            or any(word in layer for word in _DECORATION)):
        return None
    grips = row.get('grips') or []
    anchor = _xy(grips[0]) if grips else None
    if kind == 'AcDbBlockReference':
        anchor = _xy(row.get('blockPosition')) or anchor
        name = block_room_name(row)
        if name:
            return ('label' if is_bathroom_name(name) else 'other'), name, anchor
        properties = geometry.get('dynamicProperties') or row.get('dynamicProperties') or {}
        state = [str(v) for k,v in properties.items() if '可见性' in k or 'visibility' in k.lower()]
        identity = state or [str(row.get('effectiveBlockName') or row.get('blockName') or '')]
        if not any(_TOILET.search(v) for v in identity):
            return None
        return 'fixture', identity[0], anchor
    if kind not in TEXT_TYPES:
        return None
    leaves = [p for child in geometry.get('children', ()) for p in _walk(child) if p.get('value')]
    value = geometry.get('value') or ''.join(str(p['value']) for p in leaves)
    if not value:
        value = ''.join(str(p['value']) for p in row.get('parts', ()) if p.get('kind')=='text' and p.get('value'))
    name = ''.join(str(value).split())
    if not is_bathroom_name(name) and not is_other_room_name(name):
        return None
    if anchor is None:
        anchor = _xy(geometry.get('position')) or next(
            (p for leaf in leaves if (p := _xy(leaf.get('position')))), None)
    return ('label' if is_bathroom_name(name) else 'other'), name, anchor


def _segments(geom):
    if geom.geom_type == 'LineString' and geom.length > _TOL:
        yield geom
    elif hasattr(geom, 'geoms'):
        for part in geom.geoms:
            yield from _segments(part)


def _jambs(row):
    grips = row.get('grips') or ()
    if len(grips) < 3:
        return None
    a, b = map(_xy, grips[1:3])
    if a and b and a != b:
        return LineString([a,b])
    return None


def _survey_wall(row):
    """Prefer native directed endpoints and left/right widths when available from reopening."""
    native=[_xy(row.get(field)) for field in ('wallStart','wallEnd')]
    ends=native if all(native) else [_xy(p) for p in (row.get('grips') or ())[:2]]
    if len(ends)!=2 or not all(ends) or ends[0]==ends[1]:
        return row
    a,b=ends
    length=math.dist(a,b)
    nx,ny=(a[1]-b[1])/length,(b[0]-a[0])/length
    left,right=row.get('wallLeft'),row.get('wallRight')
    prepared=dict(row,grips=[a,b])
    if all(type(v) in (int,float) and math.isfinite(v) and v>=0 for v in (left,right)):
        corners=[(p[0]+d*nx,p[1]+d*ny) for p in ends for d in (-right,left)]
        prepared['bounds']=[[fn(c[i] for c in corners) for i in (0,1)] for fn in (min,max)]
    elif a[0]!=b[0] and a[1]!=b[1]:
        # An oblique wall's axis-aligned bounding box alone cannot prove an eccentric strip.
        prepared.pop('bounds',None)
    return prepared


def _wall_floor_groups(groups):
    """An untagged partition may still have a unique storey in a tiled DWG."""
    layouts={}
    for level,walls in groups.items():
        if level is not None and (lines:=_linework(walls)):
            layouts[level]=unary_union([w[0].buffer(max(abs(w[3]),abs(w[4]),_TOL)) for w in lines]).envelope
    ambiguous=defaultdict(list)
    if layouts and None in groups:
        for wall in groups.pop(None):
            lines=_linework([wall])
            candidates=[level for level,outline in layouts.items() if lines and outline.intersects(lines[0][0])]
            if len(candidates)==1:
                groups[candidates[0]].append(wall)
            elif not candidates:
                groups[None].append(wall)
            else:
                for k in candidates:
                    ambiguous[k].append((str(wall['handle']),lines[0][0]))
    return ambiguous


def _closing_portal(row, wall_ends):
    """Some surveys split the wall at a portal. Only join its two verified collinear jambs."""
    opening = _jambs(row)
    if opening is None or _kind(row) not in ('door', 'window', 'opening'):
        return None
    a,b = opening.coords
    for tip,other in ((a,b),(b,a)):
        point=Point(tip)
        matches = []
        for line, end in wall_ends:
            if point.distance(Point(end)) > _TOL:
                continue
            tail = line.coords[-1] if line.coords[0]==end else line.coords[0]
            dx,dy=(other[i]-tip[i] for i in (0,1))
            vx,vy=(tail[i]-end[i] for i in (0,1))
            if abs(dx*vy-dy*vx)/line.length <= _TOL and dx*vx+dy*vy < 0:
                matches.append(end)
        if len(matches)!=1:
            return None
        if tip==a:
            left = matches[0]
        else:
            right = matches[0]
    return dict(type='TDbWall',grips=[left,right])


def _near_junctions(lines):
    """Node sub-tolerance CAD endpoint gaps that otherwise survive polygonization."""
    joined = set()
    for line in lines:
        for tip, inner in (line.coords, line.coords[::-1]):
            point = Point(tip)
            for host in lines:
                if host is line or not 0 < host.distance(point) <= _TOL:
                    continue
                foot = host.interpolate(host.project(point)).coords[0]
                if sum((a-b)*(c-a) for a,b,c in zip(tip,inner,foot)) <= 0:
                    continue
                ends = tuple(sorted((tip, foot)))
                if ends not in joined:
                    joined.add(ends)
                    yield LineString(ends)


def noded_wall_network(walls, rows):
    """Node the measured finite wall baselines and physical junctions in model millimetres."""
    lines = [wall[0] for wall in walls]
    # Projected contacts on oblique baselines can differ by floating-point roundoff.
    # Use a precision grid much finer than the native survey's 0.01 mm resolution.
    links = _junction_links(walls, rows) + list(_near_junctions(lines))
    return union_all(lines + links, grid_size=.0001)


def _overlap(span, boundary):
    """Project collinear noded edges onto the measured wall/window, including oblique ones."""
    a, b = span.coords
    ux, uy = ((b[i]-a[i])/span.length for i in (0,1))
    parts = []
    for line in getattr(boundary, 'geoms', (boundary,)):
        if line.geom_type not in ('LineString','LinearRing'):
            continue
        for first, last in zip(line.coords, list(line.coords)[1:]):
            if max(abs((p[0]-a[0])*uy-(p[1]-a[1])*ux) for p in (first,last)) > .001:
                continue
            distances = sorted((p[0]-a[0])*ux+(p[1]-a[1])*uy for p in (first,last))
            start, stop = max(0,distances[0]), min(span.length,distances[1])
            if stop-start > _TOL:
                parts.append(LineString([span.interpolate(start),span.interpolate(stop)]))
    return unary_union(parts)


def _host_projections(openings, wall_items):
    associations = defaultdict(list)
    for row in openings:
        span = _jambs(row)
        if span is None:
            continue
        for handle,(line,nx,ny,lo,hi) in wall_items:
            origin=line.coords[0]
            offsets=[(x-origin[0])*nx+(y-origin[1])*ny for x,y in span.coords]
            if abs(offsets[0]-offsets[1]) > _TOL or not all(lo-_TOL<=d<=hi+_TOL for d in offsets):
                continue
            projection=LineString([line.interpolate(line.project(Point(p))).coords[0] for p in span.coords])
            if abs(projection.length-span.length)<=_TOL and projection.length>_TOL:
                associations[handle].append((row,projection))
    return associations


def _wall_anchor_cells(point, level, cells, floor_data):
    """An insertion on a physical wall strip can fall across the wall's reference line."""
    touching=set()
    for k,(walls,*_) in floor_data.items():
        if k is not None and level not in (None,k):
            continue
        for handle,(line,nx,ny,lo,hi) in walls:
            origin=line.coords[0]
            offset=(point[0]-origin[0])*nx + (point[1]-origin[1])*ny
            if not handle or not lo-_TOL<=offset<=hi+_TOL:
                continue
            foot=Point(point[0]-offset*nx,point[1]-offset*ny)
            if line.distance(foot)<=_TOL:
                touching.update(i for i,(f,cell) in enumerate(cells)
                                if f==k and cell.boundary.distance(foot)<=_TOL)
    return touching


def _line_ends(line):
    return [list(line.coords[0]),list(line.coords[-1])]


def _problem(issues, check, obj, detail, floor):
    issues.append(dict(check='p1-room-'+check,object=str(obj),detail=detail,floor=floor))


def _describe(face, traces, level, wall_items, shell, bad, uncertain, openings, issues):
    face=face.normalize()
    point=face.centroid
    if not face.contains(point):
        point=face.representative_point()
    room_id=(level or '?')+'-'+hashlib.sha256(face.wkb).hexdigest()[:14]
    room=dict(id=room_id,floor=level,polygon=[list(p) for p in face.exterior.coords[:-1]],
              interiors=[[list(p) for p in ring.coords[:-1]] for ring in face.interiors],
              center=list(point.coords[0]),doors=[],windows=[],exteriorWalls=[],sourceLabels=[],
              sourceLabelDetails=[],fixtures=[],wallHandles=[])
    for role,row,name,pt in traces:
        handle=str(row['handle']).upper()
        if role=='fixture':
            room['fixtures'].append(handle)
        elif role=='label':
            room['sourceLabels'].append(handle)
            room['sourceLabelDetails'].append(dict(handle=handle,type=row['type'],name=name,point=list(pt)))
    for handle,(line,*_) in wall_items:
        boundary = _overlap(line,face.boundary)
        if boundary.length<=_TOL:
            continue
        if handle:
            room['wallHandles'].append(handle)
        holes=[]
        for row,projection in openings[handle]:
            hit=_overlap(projection,boundary)
            if hit.length<=_TOL:
                continue
            holes.append(hit)
            opening=str(row['handle']).upper()
            if level is not None and _floor(row) not in (None,level):
                _problem(issues,'floor',opening,'本室围合与洞口的楼层依据不一致。',level)
                continue
            kind=_kind(row)
            if kind=='door' and abs(hit.length-projection.length)<=_TOL:
                room['doors'].append(opening)
            if kind!='window':
                if kind=='unknown' or (kind=='door' and hit.length+_TOL<projection.length):
                    _problem(issues,'opening',opening,'门窗类别或与本室的洞口归属待核。',level)
                continue
            outside=unary_union([_overlap(part,shell.boundary) for part in _segments(hit)])
            for part in _segments(outside):
                if any(g.distance(part)<=_TOL for g in [*bad,*uncertain]):
                    _problem(issues,'exterior',opening,'窗段临近未闭合或有歧义的外包络。',level)
                    continue
                center = _xy(row['grips'][0])
                if center is None or Point(center).distance(_jambs(row).interpolate(0.5, normalized=True)) > _TOL:
                    _problem(issues,'window-center',opening,'原窗中心夹点与两端洞口不符，无法定位排风孔。',level)
                    continue
                room['windows'].append(dict(handle=opening,wall=handle,center=list(center),
                    segment=_line_ends(part),usable=bool(handle) and abs(part.length-projection.length)<=_TOL))
        if not handle:
            continue
        exterior=_overlap(line,face.boundary.intersection(shell.boundary))
        if holes:
            exterior=exterior.difference(unary_union(holes).buffer(.001,cap_style=2))
        for part in _segments(exterior):
            if not any(g.distance(part)<=_TOL for g in [*bad,*uncertain]):
                room['exteriorWalls'].append(dict(handle=handle,segment=_line_ends(part)))
    for field in ('wallHandles','doors','fixtures','sourceLabels'):
        room[field]=sorted(set(room[field]))
    for field in ('windows','exteriorWalls','sourceLabelDetails'):
        room[field].sort(key=lambda item:(item['handle'],item.get('segment',[])))
    return room


def analyze(source_rows):
    """Return independently identified wet cells and explicit uncertainties in source-DWG XY."""
    rows=list(source_rows)
    groups=defaultdict(list)
    anchors=[]
    issues=[]
    for row in rows:
        level=_floor(row)
        if row.get('type')=='TDbWall':
            groups[level].append(_survey_wall(row))
        anchor=_source_anchor(row)
        if anchor:
            anchors.append((level,anchor[0],row,anchor[1],anchor[2]))
    if not anchors:
        return dict(rooms=[],issues=[])
    ambiguous_walls=_wall_floor_groups(groups)
    layers={}
    for level,walls in groups.items():
        baseline=[(str(row['handle']).upper(),line) for row in walls for line in _linework([row])]
        if baseline:
            extent=unary_union([w[0].buffer(max(abs(w[3]),abs(w[4]),_TOL)) for _,w in baseline]).envelope
            layers[level]=(walls,baseline,extent)

    # Objects on generic layers are assigned by XY only when a single floor can contain them.
    objects=defaultdict(list)
    unknown=defaultdict(list)
    for row in rows:
        if row.get('type') not in _OPENINGS | {'TDbColumn'}:
            continue
        level=_floor(row)
        if level is not None and level in layers:
            objects[level].append(row)
            continue
        if level is not None and None not in layers:
            continue
        grips=row.get('grips') or ()
        pos=_xy(grips[0]) if grips else None
        if pos is None and len(row.get('bounds') or ())==2:
            lo,hi=map(_xy,row['bounds'])
            if lo and hi:
                pos=tuple((x+y)/2 for x,y in zip(lo,hi))
        levels=[k for k,(_,_,extent) in layers.items() if pos and extent.covers(Point(pos))]
        if len(levels)==1:
            objects[levels[0]].append(row)
        elif len(levels)>1 and row.get('type') in _OPENINGS:
            for k in levels:
                unknown[k].append(row)

    cells=[]
    data={}
    for level,(walls,baseline,_) in layers.items():
        local=objects[level]
        opening_rows=[r for r in local if r['type'] in _OPENINGS]
        ends=[(w[0],p) for _,w in baseline for p in w[0].coords]
        portals=[portal for row in opening_rows if (portal:=_closing_portal(row,ends))]
        # Use the same projected finite wall contacts as the exterior-enclosure reader.
        extra=[(None,line) for line in _linework(portals)]
        wall_items=baseline+extra
        all_walls=[w for _,w in wall_items]
        local_rows=walls+portals+local+[a[2] for a in anchors if level is None or a[0] in (None,level)]
        net=noded_wall_network(all_walls,local_rows)
        _,shell,bad,uncertain=_external_boundaries(local_rows,{},noded_network=net)
        faces=polygonize(net)
        cells.extend((level,f) for f in faces)
        # Portal edges with no native wall through the opening have no writable host.
        data[level]=(wall_items,shell,bad,uncertain,_host_projections(opening_rows,wall_items))
    assigned=defaultdict(list)
    # A published room name resolves an insertion grip sitting inside a partition.
    for level,role,row,name,point in sorted(anchors,key=lambda a:a[1]=='fixture'):
        hits=[i for i,(k,cell) in enumerate(cells) if point and (k is None or level in (None,k)) and cell.contains(Point(point))]
        if role=='fixture' and point:
            nearby=_wall_anchor_cells(point,level,cells,data)
            if nearby:
                plausible=[i for i in nearby if not any(t[0]=='other' for t in assigned[i])]
                hits=plausible if plausible else list(nearby)
        if len(hits)==1:
            assigned[hits[0]].append((role,row,name,point))
            continue
        if role!='other':
            _problem(issues,'enclosure',row['handle'],f'卫生间房名或便器对应 {len(hits)} 个闭合房间，核实位置、楼层及墙体连续性。',level)
    rooms=[]
    for i,traces in assigned.items():
        wet=[r for r in traces if r[0]!='other']
        if not wet:
            continue
        level,face=cells[i]
        traced_levels = {_floor(row) for _,row,_,_ in traces if _floor(row) is not None}
        if level is None and len(traced_levels) > 1:
            _problem(issues,'floor',wet[0][1]['handle'],'未分层墙围合内的用途依据属于多个楼层，不能合并。',level)
            continue
        room_level = level if level is not None else next(iter(traced_levels), None)
        if len(wet)!=len(traces):
            _problem(issues,'use',wet[0][1]['handle'],'同一闭合房间同时含卫生间依据及其他房名，须核实用途或隔墙。',level)
            continue
        for handle,line in ambiguous_walls[level]:
            if face.intersection(line).length>_TOL:
                _problem(issues,'floor',handle,'穿过卫生间或与其共边的源墙缺唯一楼层，隔墙待核。',level)
        for occurrences in _host_projections(unknown[level],data[level][0]).values():
            for row, projection in occurrences:
                if face.boundary.intersection(projection).length>_TOL:
                    _problem(issues,'floor',row['handle'],'本室边界上的门窗落入重叠楼层，缺唯一楼层依据。',level)
        rooms.append(_describe(face,traces,room_level,*data[level],issues))
    rooms.sort(key=lambda room:(room['floor'] or '',room['id']))
    return dict(rooms=rooms,issues=issues)
