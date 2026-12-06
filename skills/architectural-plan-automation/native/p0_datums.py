"""Match native finish-level markers to original measurements or a traceable decision."""
import math
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from plan_runtime_identity import digest


def _value(text):
    s = str(text).strip().replace('%%P', '±').replace('%%p', '±').replace('−', '-')
    if not re.fullmatch(r'[±+-]?\d+(?:\.\d+)?', s):
        return None
    try:
        value = Decimal(s.lstrip('±'))
        if s.startswith('±') and value != 0:
            return None
        return value
    except InvalidOperation:
        return None


def _leaves(node):
    yield node.get('value')
    for child in node.get('children', ()):
        yield from _leaves(child)


def _markers(rows, source):
    for row in rows:
        if row.get('type') != 'TDbSymbElevation':
            continue
        values = (_leaves(row.get('geometry', {})) if source else
                  (part.get('value') for part in row.get('parts', ()) if part.get('kind') == 'text'))
        point = next(iter(row.get('grips', ())), None)
        yield row['handle'], point, [n for v in values if (n := _value(v)) is not None]


def _near(a, b):
    return a is not None and b is not None and len(a) >= 2 and len(b) >= 2 and math.dist(a[:2], b[:2]) <= 1.0


def _area_from_sources(refs, source_geometry):
    """Use measured building/plan boundaries rather than a box fitted around two labels."""
    if not isinstance(refs, dict):
        return None
    edges = []
    for name, axis in (('west',0), ('south',1), ('east',0), ('north',1)):
        ref = refs.get(name, {})
        if not isinstance(ref, dict) or ref.get('edge') not in ('min','max'):
            return None
        row = source_geometry.get(ref.get('handle'), {})
        bounds = row.get('bounds') or ()
        if (row.get('type') not in ('TDbWall','TDbColumn','AcDbLine','AcDbPolyline','AcDbBlockReference')
                or len(bounds) != 2 or any(len(p) < 2 for p in bounds)):
            return None
        edges.append(bounds[ref['edge'] == 'max'][axis])
    return [edges[:2],edges[2:]] if edges[0] < edges[2] and edges[1] < edges[3] else None


def _adopted_confirmation(quote, record, location, value):
    # Require an entire decision clause so trimming an amendment after an old number cannot authorize it.
    segments = [s.strip() for s in re.split(r'[。；;\n]', record) if s.strip()]
    clause = quote.strip().rstrip('。；;').strip()
    if not clause or not location or location not in clause or clause not in segments:
        return False
    if re.search(r'待核|未确认|不采用|不改为|不应|不要|建议|暂列|原定值|作废|取消', clause):
        return False
    adoption = re.split(r'改为|改成|调整为|现定为|最终采用',clause)
    target = adoption[-1] if len(adoption)>1 else clause
    if len(adoption)==1 and re.search(r'原为|原值|旧值|拟为|拟定|由\s*[+−±-]?\d',clause):
        return False
    normalized = target.replace('−','-')
    readings = re.findall(r'(?<![\d.])[±+-]?\d+\.\d+(?![\d.])|[±+-]\d+(?![\d.])',normalized)
    return len(readings)==1 and _value(readings[0])==value


def _face_level(face, point):
    """Sample a surveyed horizontal face at the actual marker in registered source-DWG XY."""
    if not isinstance(face, dict) or not face.get('location') or not point:
        return None
    loops = face.get('loopsSourceXYModelZMM') or []
    if not loops or any(len(poly)<3 or any(len(p)!=3 or not all(isinstance(v,(int,float))
               and math.isfinite(v) for v in p) for p in poly) for poly in loops):
        return None
    if not _inside_outline(point,loops[0]) or any(_inside_outline(point,poly) for poly in loops[1:]):
        return None
    heights = [v[2] for poly in loops for v in poly]
    if max(heights)-min(heights) > 0.5:
        return None  # A sloping finish needs a point-specific measurement.
    return Decimal(str(sum(heights)/len(heights)))


def _supported(item, value, originals, source_geometry, source_sha=None):
    if not item.get('location') or _value(item.get('value')) != value:
        return False
    basis = item.get('basis')
    if basis == 'source-dwg':
        source = originals.get(item.get('sourceHandle'))
        if not source or value not in source[1]:
            return False
        # A relocated symbol still has to describe the *same* adopted area.
        box = _area_from_sources(item.get('sourceBoundaryRefs'),source_geometry)
        return (box and source[0] and item.get('point') and
                all(box[0][i] <= p[i] <= box[1][i] for p in (source[0], item['point']) for i in (0, 1)))
    if basis == 'user-confirmed':
        quote = str(item.get('quote', ''))
        record = Path(item.get('recordFile') or '')
        return (bool(item.get('reference')) and record.is_file()
                and digest(record) == item.get('recordSHA256')
                and _adopted_confirmation(quote, record.read_text('utf-8-sig'), item['location'], value))
    if basis == 'skp-measured':
        model = Path(item.get('modelFile') or '')
        measurement = Path(item.get('measurementFile') or '')
        if not (model.is_file() and measurement.is_file() and item.get('faceId') and item.get('referenceFaceId')
                and digest(measurement) == item.get('measurementSHA256')
                and digest(model) == item.get('modelSHA256')):
            return False
        try:
            data = json.loads(measurement.read_text('utf-8-sig'))
        except (ValueError,UnicodeError):
            return False
        if (not source_sha or data.get('sourceSHA256')!=source_sha or not data.get('registrationRef')
                or data.get('modelSHA256') != item['modelSHA256']):
            return False
        faces = data.get('registeredFaces', {})
        reference = originals.get(item.get('referenceDatumHandle'))
        reference_value = _value(item.get('referenceElevationM'))
        if not reference or reference[1].count(reference_value)!=1:
            return False
        target = faces.get(str(item['faceId']), {})
        if item['location'] != target.get('location'):
            return False
        target_z = _face_level(target,item['point'])
        ref_z = _face_level(faces.get(str(item['referenceFaceId'])),reference[0])
        if target_z is None or ref_z is None:
            return False
        elevation = (target_z-ref_z)/1000 + reference_value
        return abs(elevation - value) <= Decimal('0.0005')
    return False


def _polyline(row, closed):
    points = row.get('vertices') or ()
    if (row.get('type') != 'AcDbPolyline' or row.get('layer') != 'A-屋顶'
            or row.get('closed') is not closed or len(points) < (3 if closed else 2)):
        return []
    return [p[:2] for p in points]


def _segment_distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy))) if dx or dy else 0
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)


def _inside_outline(p, outline):
    inside = False
    for a, b in zip(outline, outline[1:]+outline[:1]):
        if _segment_distance(p,a,b) <= 1:
            return True
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0]:
            inside = not inside
    return inside


def _roof_feature(item, point, model):
    polygon = _polyline(model.get(item.get('outlineHandle'), {}), True)
    if not polygon or not _inside_outline(point,polygon):
        return False
    role = item['role']
    if role == 'ridge':
        ridge = _polyline(model.get(item.get('featureHandle'), {}), False)
        return (len(ridge)>=2 and all(_inside_outline(p,polygon) for p in ridge)
                and min(_segment_distance(point,a,b) for a,b in zip(ridge,ridge[1:])) <= 1)
    # Eave marker may sit inward for legibility. Use a native overhang dimension for that roof.
    index = item.get('edgeIndex')
    if type(index) is not int or not 0 <= index < len(polygon):
        return False
    dim = model.get(item.get('overhangDimensionHandle'), {})
    grips = dim.get('grips', [])
    values = dim.get('dimensionValues') or []
    if dim.get('type')!='TDbDimension2' or len(values)!=1 or len(grips)<4:
        return False
    p,q = [v[:2] for v in grips[2:4]]
    width = math.dist(p,q)
    edges = list(zip(polygon,polygon[1:]+polygon[:1]))
    a,b = edges[index]
    if not width or not math.dist(a,b) or not math.isclose(width,values[0],abs_tol=1):
        return False
    if abs((p[0]-q[0])*(b[0]-a[0])+(p[1]-q[1])*(b[1]-a[1]))/math.dist(a,b) > 1:
        return False
    boundary = lambda u:min(_segment_distance(u,v,w) for v,w in edges)
    return (min(boundary(p),boundary(q)) <= 1 and max(boundary(p),boundary(q)) >= width-1
            and _inside_outline(p,polygon) and _inside_outline(q,polygon)
            and _segment_distance(point,a,b) <= width+1)


def _roof_declaration(item, row, point, model):
    roles = {'ridge':('脊',), 'eave':('檐',)}
    if (item.get('role') not in roles or row['handle'] != item.get('markerHandle')
            or not _near(point, item.get('point'))):
        return False
    record = Path(item.get('recordFile') or '')
    quote,location = str(item.get('quote') or ''),str(item.get('location') or '')
    if not (location and location in quote and any(t in location for t in roles[item['role']])
            and record.is_file() and digest(record)==item.get('recordSHA256')
            and quote in record.read_text('utf-8-sig')):
        return False
    return _roof_feature(item, point, model)


def scope_exclusions(source_rows, model_rows, evidence):
    """List scope-only classifications. The elevation value remains unverified."""
    del source_rows
    model = {r['handle']:r for r in model_rows}
    out = []
    for h,p,values in _markers(model.values(),False):
        records = [item for item in evidence.get('nonFinishDatums', ())
                   if _roof_declaration(item,model[h],p,model)]
        if len(records)==1 and len(values)==1:
            item=records[0]
            out.append(dict(object=h, role=item['role'], location=item['location'], drawingValueM=str(values[0]),
                            roleEvidence=item['quote'],
                            heightVerified=False, detail='建筑高度已按图面位置核定用途，其数值待屋面与立面专项复核'))
    return out


def check(source_rows, model_rows, evidence):
    model_rows = list(model_rows)
    source_rows = list(source_rows)
    source_geometry = {r['handle']:r for r in source_rows}
    excluded = {item['object'] for item in scope_exclusions(source_rows, model_rows, evidence)}
    originals = list(_markers(source_rows, True))
    by_handle = {h: (point, values) for h, point, values in originals}
    consumed = set()
    issues = []
    actual = list(_markers(model_rows, False))
    if originals and not actual:
        issues.append(dict(check='p0-datum-coverage', object='完成面标高',
                           detail='原图有标高，重开成图没有可读原生标高以核实完成面'))
    records = evidence.get('datums') or []
    for h, point, values in actual:
        if h in excluded:
            continue
        if not values:
            issues.append(dict(check='p0-datum-unreadable', object=h, detail='标高符号无可核读数'))
        for value in values:
            same = [(sh, i) for sh, sp, sv in originals if _near(sp, point)
                    and ('original-value', sh, value) not in consumed
                    for i, n in enumerate(sv) if n == value and ('source', sh, i) not in consumed]
            if len(same) == 1:
                consumed.add(('source', *same[0]))
                consumed.add(('original-value', same[0][0], value))
                continue
            matches = [(i, item) for i, item in enumerate(records)
                       if ('record', i) not in consumed and _near(point, item.get('point'))
                       and (not item.get('sourceHandle') or ('original-value', item['sourceHandle'], value) not in consumed)
                       and _supported(item, value, by_handle, source_geometry, evidence.get('sourceSHA256'))]
            if len(matches) == 1:
                consumed.add(('record', matches[0][0]))
                if matches[0][1].get('sourceHandle'):
                    consumed.add(('original-value', matches[0][1]['sourceHandle'], value))
                continue
            issues.append(dict(check='p0-datum-source', object=h,
                               detail=f'标高 {value} m 在该测点缺少唯一原图标高、模型面测量或项目确认依据'))
    for item in records:
        value = _value(item.get('value'))
        at_point = [(h,vv) for h,p,vv in actual if _near(p,item.get('point')) and h not in excluded]
        if (not any(value in vv for _,vv in at_point)
                and not any(issue['object']==h for h,_ in at_point for issue in issues)):
            issues.append(dict(check='p0-datum-coverage',object=item.get('location') or '完成面标高',
                               detail='已登记采用的完成面标高在应有位置未找到'))
    return issues
