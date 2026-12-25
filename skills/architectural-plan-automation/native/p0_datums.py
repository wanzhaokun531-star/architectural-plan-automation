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


def _provisional_offset(item, source_sha):
    """A provisional survey note supports arithmetic only, never design release."""
    record = Path(item.get('recordFile') or '')
    if not record.is_file() or digest(record)!=item.get('recordSHA256'):
        return False
    try:
        note=json.loads(record.read_text('utf-8-sig'))
        quote=item['quote']
        if (not isinstance(note,dict) or note.get('scope')!='核对稿'
                or note.get('sourceSHA256')!=source_sha or quote!=note.get('quote')
                or not isinstance(quote,str) or not source_sha):
            return False
        keys=('floor','location','point','offsetMM','heightRefs','value')
        matches=[r for r in note['items'] if r['location']==item['location'] and r['floor']==item['floor']]
        if matches!=[{k:item[k] for k in keys}]:
            return False
        clauses=re.split(r'[，。；,;]',quote.replace('−','-'))
        if any(re.search('作废|取消|不采用|改为|不要|未确认|另定',c) for c in clauses):
            return False
        if note.get('format')=='point-offset-v1':
            # A named trial must cover the complete schedule once, including floor qualifiers.
            points=note['items']
            def clause(r):
                return r['location']+'暂降'+str(-r['offsetMM'])+'mm'
            return (all(type(r['floor'])==int and type(r['offsetMM'])==int and r['offsetMM']<0
                        and re.fullmatch(r'[\u4e00-\u9fff0-9A-Za-z（）()_-]+',r['location']) for r in points)
                    and len({r['location'] for r in points})==len(points)
                    and len({tuple(r['point']) for r in points})==len(points)
                    and quote=='，'.join(map(clause,points)))
        if item['location']=='门廊' and item['floor']==1:
            readings=[re.fullmatch(r'门廊暂降\s*(\d+)\s*mm',c.strip()) for c in clauses if '门廊' in c]
            return len(readings)==1 and bool(readings[0]) and -int(readings[0][1])==item['offsetMM']
        if item['location']=='室外地坪' and item['floor']==1:
            readings=[re.fullmatch(r'室外暂按\s*([+-]?\d+\.\d+)\s*m',c.strip()) for c in clauses if '室外' in c]
            return len(readings)==1 and bool(readings[0]) and _value(readings[0][1])*1000==item['offsetMM']
        if item['location'].endswith(('阳台','露台')):
            readings=[re.fullmatch(r'阳台和露台暂降\s*(\d+)\s*mm',c.strip()) for c in clauses if '阳台' in c or '露台' in c]
            return len(readings)==1 and bool(readings[0]) and -int(readings[0][1])==item['offsetMM']
    except (OSError,KeyError,TypeError,ValueError,UnicodeError):
        return False
    return False


def _confirmed_finish(item, source_sha):
    """Read one whole, signed-off schedule. Never select one number from free text."""
    try:
        record = Path(item['recordFile'])
        if not source_sha or not item.get('reference') or digest(record) != item['recordSHA256']:
            return False
        note = json.loads(record.read_text('utf-8-sig'))
        if (not isinstance(note, dict) or set(note) != {'sourceSHA256','quote','items'}
                or note['sourceSHA256'] != source_sha or note['quote'] != item['quote']):
            return False
        keys = ('floor','location','point','offsetMM','heightRefs','value')
        matches = [r for r in note['items'] if (r['floor'],r['location']) == (item['floor'],item['location'])]
        if matches != [{k:item[k] for k in keys}]:
            return False
        m = re.fullmatch(r'确认门廊完成面\s*([±+-]?\d+\.\d+)\s*m[、，,]\s*'
                         r'室外地坪\s*([±+-]?\d+\.\d+)\s*m[，,]\s*'
                         r'阳台和露台完成面比本层室内低\s*(\d+)\s*mm[。]?',
                         note['quote'].replace('−','-'))
        if not m or any(_value(v) is None for v in m.groups()[:2]):
            return False
        name = item['location']
        if name in ('门廊','室外地坪'):
            level = _value(m[1 if name=='门廊' else 2])
            return item['floor']==1 and level*1000 == item['offsetMM']
        return (bool(re.fullmatch(r'[东西南北中左右前后]*(?:阳台|露台)', name))
                and int(m[3])>0 and -int(m[3]) == item['offsetMM'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _supported(item, value, originals, source_geometry, source_sha=None):
    if not item.get('location') or _value(item.get('value')) != value:
        return False
    basis = item.get('basis')
    scheduled = basis=='user-confirmed' and item.get('finishSchedule') is True
    if scheduled and not _confirmed_finish(item,source_sha):
        return False
    if (scheduled or (basis=='derived' and item['location'].endswith('室内') and item.get('offsetMM')==0)
            or (basis=='provisional-offset' and _provisional_offset(item,source_sha))):
        from p0_openings import _floor
        refs = item.get('heightRefs') or []
        level=item.get('floor')
        if (not source_sha or item.get('sourceSHA256')!=source_sha or not refs
                or type(level)!=int or len(refs)!=abs(level) or len(set(refs))!=len(refs)):
            return False
        heights = []
        for index,h in enumerate(refs,1):
            floor=index if level>0 else -index
            row = source_geometry.get(h,{})
            label = ''.join(t for t in _leaves(row.get('geometry',{})) if t)
            match = re.fullmatch(r'层高[：:]([1-9][0-9]+)',label)
            if row.get('type')!='TDbText' or not match or _floor(row) not in (None,str(floor)):
                return False
            heights.append(int(match[1]))
        # Ground floor is zero. Basement references run B1 down to the target,
        # including the target storey's own floor-to-floor rise.
        total=sum(heights[:-1]) if level>0 else -sum(heights)
        return value*1000==total+item["offsetMM"]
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


def _collect_elevation_line_segments(row):
    segs = []
    for raw in row.get('lines') or ():
        if isinstance(raw, dict):
            a, b = raw.get('a'), raw.get('b')
        elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
            a, b = raw[0], raw[1]
        else:
            continue
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) >= 2 and len(b) >= 2:
            segs.append((float(a[0]), float(a[1]), float(b[0]), float(b[1])))
    for part in row.get('parts') or ():
        if not isinstance(part, dict) or part.get('kind') != 'line' or part.get('visibleForPlot') is False:
            continue
        a, b = part.get('a'), part.get('b')
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) >= 2 and len(b) >= 2:
            segs.append((float(a[0]), float(a[1]), float(b[0]), float(b[1])))
    return segs


def check_planar_elevation_style(model_rows, *, allowed_layers=('DIM_ELEV',), expected_aci=3):
    """Verify every TDbSymbElevation uses DIM_ELEV/ACI 3 ByLayer and omits any tip horizontal baseline."""
    issues = []
    for row in model_rows or ():
        if row.get('type') != 'TDbSymbElevation':
            continue
        h = row.get('handle') or 'TDbSymbElevation'
        layer = row.get('layer')
        aci = row.get('aci')
        layer_aci = row.get('layerACI')
        if layer is not None and layer not in allowed_layers:
            issues.append(dict(
                check='elevation-layer-style-mismatch',
                object=h,
                detail=f'平面标高 {h} 位于图层 {layer!r}（规定为 {", ".join(allowed_layers)}）',
            ))
        elif aci is not None and aci not in (256, expected_aci):
            issues.append(dict(
                check='elevation-layer-style-mismatch',
                object=h,
                detail=f'平面标高 {h} 实体颜色 ACI={aci} 未采用 ByLayer({expected_aci})',
            ))
        elif aci in (None, 256) and layer_aci is not None and layer_aci != expected_aci:
            issues.append(dict(
                check='elevation-layer-style-mismatch',
                object=h,
                detail=f'平面标高 {h} 图层 {layer} 层色 ACI={layer_aci}（规定为 {expected_aci} 绿色）',
            ))

        segs = _collect_elevation_line_segments(row)
        if not segs:
            continue
        grips = row.get('grips') or ()
        if grips and isinstance(grips[0], (list, tuple)) and len(grips[0]) >= 2:
            tip_y = float(grips[0][1])
        else:
            tip_y = min(y for _, ay, _, by in segs for y in (ay, by))
        for ax, ay, bx, by in segs:
            seg_len = math.hypot(bx - ax, by - ay)
            mid_y = (ay + by) * 0.5
            if abs(ay - by) <= 5.0 and seg_len >= 50.0 and abs(mid_y - tip_y) <= 15.0:
                issues.append(dict(
                    check='elevation-tip-baseline-forbidden',
                    object=h,
                    detail=f'平面标高 {h} 尖点处残留 {seg_len:.0f} mm 水平短基线（须改用无尖点基线 3 线段样件）',
                ))
                break
    return issues


def valid_no_datums_basis(evidence, *, base_dir=None):
    """Allow omitting finish-floor datums only for a specialty drawing backed by an affirmative verified confirmation."""
    raw = (evidence or {}).get('noDatumsBasis')
    if not isinstance(raw, dict):
        return False
    if raw.get('basis') != 'user-confirmed':
        return False
    scope = str(raw.get('specialtyScope') or '').strip()
    reason = str(raw.get('reason') or '').strip()
    quote = str(raw.get('quote') or '').strip()
    rec_file = raw.get('recordFile')
    sha = str(raw.get('recordSHA256') or '').strip()
    if not scope or not reason or not quote or not rec_file or not re.fullmatch(r'[0-9A-Fa-f]{64}', sha):
        return False
    if any(tok in s for s in (scope, reason, quote) for tok in ('待定', '待核', '未确认', 'TBD', '???')):
        return False
    path = Path(rec_file)
    if not path.is_absolute():
        anchor = base_dir or (evidence or {}).get('_evidenceDirectory')
        if anchor:
            path = Path(anchor) / path
    try:
        if not path.is_file() or digest(path) != sha.upper():
            return False
        text = path.read_text('utf-8-sig')
    except (OSError, UnicodeError):
        return False
    segments = [s.strip() for s in re.split(r'[。；;\n]', text) if s.strip()]
    clause = quote.rstrip('。；;').strip()
    if not clause or scope not in clause or clause not in segments:
        return False
    if '?' in clause or '？' in clause or re.search(r'是否|能否|可否|请问|吗$', clause):
        return False
    if re.search(r'尚未|暂未|仍未|未批准|未通过|未同意|等待|不同意|不允许|拒绝|禁止|不可免|不得免|须标|必须标|不采用|不免除|不应免|作废|取消|否决|撤回', clause):
        return False
    if not re.search(r'(?:经.*确认|已确认|已批准|同意|批准|核定|豁免|按专项图)', clause):
        return False
    if not re.search(r'无完成面标高|不标完成面标高|免标高|无室内标高|专项图.*无标高|无需标高', clause):
        return False
    expected_src = str((evidence or {}).get('sourceSHA256') or '').strip().upper()
    if expected_src:
        raw_src = str(raw.get('sourceSHA256') or '').strip().upper()
        if raw_src != expected_src:
            return False
        if expected_src[:12].lower() not in text.lower() and not (raw.get('sourceName') and str(raw['sourceName']).strip() in text):
            return False
    # Ensure no subsequent clause in the same record withdraws or overrides the waiver
    clause_idx = max(i for i, seg in enumerate(segments) if seg == clause)
    for later in segments[clause_idx + 1:]:
        if (scope in later or '标高' in later or '豁免' in later) and re.search(
            r'撤回|作废|取消|不同意|否决|不免除|不可免|改为.*标高|须标|必须标|恢复标高', later
        ):
            return False
    return True


def _visible_markers(rows):
    """Yield (handle, point, visible_values) for plotted native elevation markers."""
    for row in rows:
        if row.get('type') != 'TDbSymbElevation' or row.get('visibleForPlot') is False:
            continue
        values = (
            part.get('value')
            for part in row.get('parts', ())
            if part.get('kind') == 'text' and part.get('visibleForPlot') is not False
        )
        point = next(iter(row.get('grips', ())), None)
        yield row['handle'], point, [n for v in values if (n := _value(v)) is not None]


def check(source_rows, model_rows, evidence):
    model_rows = list(model_rows)
    source_rows = list(source_rows)
    from p0_openings import _floor
    source_geometry = {r['handle']:r for r in source_rows}
    wall_floor_map = evidence.get('_wallFloorMap') or {}
    final_floor = {r['handle']: _floor(r, wall_floor_map) for r in model_rows}
    excluded = {item['object'] for item in scope_exclusions(source_rows, model_rows, evidence)}
    originals = list(_markers(source_rows, True))
    by_handle = {h: (point, values) for h, point, values in originals}
    consumed = set()
    issues = []
    retired_datums = {
        str(item.get('handle') or '').strip().upper()
        for item in (evidence.get('retiredDatums') or ())
        if isinstance(item, dict) and item.get('handle') and item.get('basis') == 'user-confirmed' and item.get('recordSHA256')
    }
    active_originals = [
        (h, p, v) for h, p, v in originals
        if h not in excluded and str(h).strip().upper() not in retired_datums
    ]
    actual = list(_markers(model_rows, False))
    actual_finish = [(h, p, v) for h, p, v in _visible_markers(model_rows) if h not in excluded and v]
    wall_rows = [r for r in model_rows if r.get('type') == 'TDbWall']
    has_arch_walls = bool(wall_rows)
    waiver_ok = valid_no_datums_basis(evidence)
    if active_originals and not actual:
        issues.append(dict(check='p0-datum-coverage', object='完成面标高',
                           detail='原图有标高，重开成图没有可读原生标高以核实完成面'))
    elif has_arch_walls and not actual_finish and not waiver_ok:
        issues.append(dict(check='p0-datum-coverage', object='完成面标高',
                           detail='终图未检出任何可打印可见的天正原生完成面标高符号（排除非完成面及隐藏/禁打层标高后为 0），建筑施工图平面禁止全图零完成面标高交付（仅经核验的专项无标高图可提供结构化 noDatumsBasis）'))
    elif has_arch_walls and actual_finish and not waiver_ok:
        wall_floors = {final_floor[r['handle']] for r in wall_rows if final_floor.get(r['handle']) is not None}
        if len(wall_floors) >= 2:
            # Build per-floor wall bboxes for untagged actual_finish markers
            fl_boxes = {}
            for r in wall_rows:
                fl = final_floor.get(r['handle'])
                b = r.get('bounds')
                if fl is None or not (isinstance(b, (list, tuple)) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2):
                    continue
                x0, y0, x1, y1 = float(b[0][0]), float(b[0][1]), float(b[1][0]), float(b[1][1])
                if fl not in fl_boxes:
                    fl_boxes[fl] = [x0, y0, x1, y1]
                else:
                    fb = fl_boxes[fl]
                    fb[0], fb[1], fb[2], fb[3] = min(fb[0], x0), min(fb[1], y0), max(fb[2], x1), max(fb[3], y1)
            datum_floors = set()
            for h, p, _ in actual_finish:
                df = final_floor.get(h)
                if df is not None:
                    datum_floors.add(df)
                elif p is not None and len(p) >= 2 and fl_boxes:
                    best_fl, best_d = None, 5000.0
                    for fl_id, (x0, y0, x1, y1) in fl_boxes.items():
                        d = math.hypot(max(x0 - p[0], 0.0, p[0] - x1), max(y0 - p[1], 0.0, p[1] - y1))
                        if d <= best_d:
                            best_d, best_fl = d, fl_id
                    if best_fl is not None:
                        datum_floors.add(best_fl)
            for missing_fl in sorted(wall_floors - datum_floors, key=str):
                issues.append(dict(check='p0-datum-coverage', object=f'第{missing_fl}层完成面标高',
                                   detail=f'第 {missing_fl} 层存在主体墙体但终图未检出该层任何可打印可见完成面标高符号'))
        elif not wall_floors:
            # Spatial floor-panel fallback: tight 1500mm wall clustering + single-nearest-panel datum assignment
            clusters = []
            for r in wall_rows:
                b = r.get('bounds')
                if not (isinstance(b, (list, tuple)) and len(b) == 2 and len(b[0]) >= 2 and len(b[1]) >= 2):
                    continue
                x0, y0, x1, y1 = float(b[0][0]), float(b[0][1]), float(b[1][0]), float(b[1][1])
                merged = [c for c in clusters if not (x1 + 1500 < c[0] or x0 - 1500 > c[2] or y1 + 1500 < c[1] or y0 - 1500 > c[3])]
                if not merged:
                    clusters.append([x0, y0, x1, y1, 1])
                else:
                    nx0 = min([x0] + [c[0] for c in merged]); ny0 = min([y0] + [c[1] for c in merged])
                    nx1 = max([x1] + [c[2] for c in merged]); ny1 = max([y1] + [c[3] for c in merged])
                    ncnt = 1 + sum(c[4] for c in merged)
                    clusters = [c for c in clusters if c not in merged]
                    clusters.append([nx0, ny0, nx1, ny1, ncnt])
            panels = sorted((c for c in clusters if c[4] >= 4), key=lambda c: (-c[1], c[0]))
            if len(panels) >= 2:
                covered_panels = set()
                for _, p, _ in actual_finish:
                    if p is None or len(p) < 2:
                        continue
                    best_idx, best_d = None, 5000.0
                    for idx_p, (x0, y0, x1, y1, _) in enumerate(panels):
                        dx = max(x0 - p[0], 0.0, p[0] - x1)
                        dy = max(y0 - p[1], 0.0, p[1] - y1)
                        d = math.hypot(dx, dy)
                        if d <= best_d:
                            best_d, best_idx = d, idx_p
                    if best_idx is not None:
                        covered_panels.add(best_idx)
                for idx_p, (x0, y0, x1, y1, _) in enumerate(panels):
                    if idx_p not in covered_panels:
                        issues.append(dict(check='p0-datum-coverage', object=f'楼层区域#{idx_p + 1}完成面标高',
                                           detail=f'多楼层平面第 {idx_p + 1} 个墙体区域（[{x0:.0f},{y0:.0f}]..[{x1:.0f},{y1:.0f}]）缺少可打印可见完成面标高符号'))
    from daily_quality import covers_offsets
    records = evidence.get('datums') or []
    if any(r.get('basis')=='provisional-offset' for r in records) and not any(
            ('核对稿' in r.get('question','') and (r.get('object')=='室外及降板' or
             (r.get('scope')=='provisional-offset' and covers_offsets(r,records))))
            for r in evidence.get('pendingDecisions') or []):
        issues.append(dict(check='p0-design-decision-pending',object='室外及降板',
                           detail='暂定完成面仅限核对稿，须保留设计复核。'))
    for h, point, values in actual:
        if h in excluded:
            continue
        if not values:
            issues.append(dict(check='p0-datum-unreadable', object=h, detail='标高符号无可核读数'))
        for value in values:
            same = [(sh, i) for sh, sp, sv in originals if _near(sp, point)
                    and (final_floor[h] is None or _floor(source_geometry[sh]) in (None, final_floor[h]))
                    and ('original-value', sh, value) not in consumed
                    for i, n in enumerate(sv) if n == value and ('source', sh, i) not in consumed]
            same_handle = [item for item in same if item[0] == h]
            if len(same_handle) == 1:
                same = same_handle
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
                item = matches[0][1]
                source = by_handle.get(item.get('sourceHandle'))
                if source:
                    if value in source[1]:
                        consumed.add(('original-value', item['sourceHandle'], value))
                    elif item.get('basis') in ('user-confirmed', 'skp-measured') and _near(source[0], item.get('point')):
                        previous = _value(item.get('replacesSourceValue'))
                        indices = [i for i, old in enumerate(source[1]) if old == previous]
                        if len(indices) == 1:
                            consumed.add(('source', item['sourceHandle'], indices[0]))
                continue
            near=[t for t in records if _near(point,t.get('point')) and _value(t.get('value'))==value]
            location=''
            if len(near)==1 and near[0].get('location'):
                location=near[0]['location']
                if near[0].get('basis')=='derived' and near[0].get('offsetMM'):
                    location+=f"（试排高差 {near[0]['offsetMM']} mm）"
            issues.append(dict(check='p0-datum-source', object=h,
                               detail=f'{location}标高 {value} m 在该测点缺少唯一原图标高、模型面测量或项目确认依据'))
    for handle, point, values in originals:
        if handle in excluded or str(handle).strip().upper() in retired_datums:
            continue
        if not values:
            issues.append(dict(check='p0-datum-unreadable', object=handle, detail='原图标高符号缺可核读数'))
        for i, value in enumerate(values):
            if ('source', handle, i) not in consumed and ('original-value', handle, value) not in consumed:
                issues.append(dict(check='p0-datum-coverage', object=handle,
                                   detail=f'原图测点 {point} 的标高 {value} m 未在终图逐项核实'))
    for item in records:
        value = _value(item.get('value'))
        at_point = [(h,vv) for h,p,vv in actual if _near(p,item.get('point')) and h not in excluded]
        if (not any(value in vv for _,vv in at_point)
                and not any(issue['object']==h for h,_ in at_point for issue in issues)):
            issues.append(dict(check='p0-datum-coverage',object=item.get('location') or '完成面标高',
                               detail='已登记采用的完成面标高在应有位置未找到'))
    issues.extend(check_planar_elevation_style(model_rows))
    return issues
