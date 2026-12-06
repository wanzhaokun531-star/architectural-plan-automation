"""Assess source kitchen clues independently of the bathroom census."""
from collections import Counter, defaultdict
import re

from shapely.geometry import Point
from shapely.ops import polygonize
from p0_holes import _box, _floor, _pending_basis, _xy
from p0_openings import _linework
from p1_rooms import KITCHEN_NAMES, _room_use, _source_anchor, _survey_wall, noded_wall_network


def _visible_parts(node):
    if not isinstance(node, dict) or node.get('visibleForPlot') is False or node.get('visible') is False:
        return
    yield node
    for child in node.get('children', ()):
        yield from _visible_parts(child)


def kitchen_clue(row):
    """Return (kind, point). A vendor code alone has no appliance semantics."""
    label = _source_anchor(row)
    if label and _room_use(label[1]) in KITCHEN_NAMES:
        return 'room', label[2]
    layer = str(row.get('layer', '')).upper()
    if (row.get('type') != 'AcDbBlockReference' or row.get('visibleForPlot') is False
            or str(row.get('space', '')).lower() in ('paper','paperspace')
            or any(s in layer for s in ('图例','图签','图框','表格','SHEET_TEMPLATE'))):
        return None
    geom = row.get('geometry') or {}
    props = geom.get('dynamicProperties') or row.get('dynamicProperties') or {}
    states = [str(v) for k,v in props.items() if '可见性' in k or 'visibility' in k.lower()]
    name = ' '.join(states) if states else str(row.get('effectiveBlockName') or row.get('blockName') or '')
    named = re.search(r'燃气灶|煤气炉|燃气炉|gas cooktop|gas hob', name, re.I)
    if not named:
        if not any(s in layer for s in ('厨卫','厨具')):
            return None
        if re.search(r'洗手盆|洗脸盆|洗菜盆|水槽|洗碗机|马桶|便器|淋浴|花洒|冰箱|\b(?:sink|basin|toilet|shower|dishwasher|refrigerator)\b', name, re.I):
            return None
    points, centers = [], Counter()
    for part in _visible_parts(geom):
        for key in ('a','b','center','start','end'):
            if (p := _xy(part.get(key))) is not None:
                points.append(p)
        for item in part.get('vertices') or ():
            if (p := _xy(item)) is not None:
                points.append(p)
        if part.get('type') == 'AcDbCircle' and (p := _xy(part.get('center'))) is not None:
            centers[tuple(round(v, 2) for v in p)] += 1
    burners = [p for p, count in centers.items() if count >= 2]
    if not named and len(burners) < 2:
        # An isolated ring set needs corroboration. A shared layer and an
        # arbitrary block name by themselves provide no evidence of a stove.
        return ('candidate', None) if burners else None
    # Multiple concentric burner outlines give a useful centre even for an
    # insert whose base point is many metres beyond the visible block.
    if burners:
        return 'stove', tuple(sum(axis)/len(axis) for axis in zip(*burners))
    if points:
        return 'stove', tuple((min(axis)+max(axis))/2 for axis in zip(*points))
    bounds = _box(row)
    if bounds and not row.get('isDynamicBlock'):
        return 'stove', tuple((a+b)/2 for a,b in zip(*bounds))
    return 'stove', None


def _declared_floors(evidence, key):
    item = evidence.get(key) or {}
    if not isinstance(item, dict):
        return set()
    floors, reason = item.get('floors'), item.get('basis')
    if (not isinstance(floors,list) or not floors or not isinstance(reason,str)
            or not reason.strip() or _pending_basis(reason)
            or not all(type(f) in (int,str) and str(f).strip() for f in floors)):
        return set()
    return {str(f) for f in floors}


def kitchen_coverage(source, rooms, kitchens, evidence):
    issues = []
    def issue(check, handle, detail):
        issues.append(dict(check=check, object=handle, detail=detail))

    no_kitchen = _declared_floors(evidence, 'noKitchens')
    dry = _declared_floors(evidence, 'noWetAreas')
    walls = defaultdict(list)
    for row in source:
        if row.get('type') == 'TDbWall':
            walls[_floor(row)].append(_survey_wall(row))
    levels = set(walls) - {None}
    adopted = {str(reg['floor']) for reg, _ in kitchens}
    for room in rooms:
        if str(room.get('floor')) in dry or (room.get('floor') is None and dry):
            issue('pd-wet-area-conflict', room['id'], '无湿区声明与原图卫生间冲突。')
    for reg, _ in kitchens:
        if str(reg['floor']) in dry | no_kitchen:
            issue('pd-kitchen-coverage', reg['id'], '厨房分区与同层无厨房或无湿区依据冲突。')
    covered_baths = {str(room.get('floor')) for room in rooms}
    manual = evidence.get('holeRegions')
    for reg in manual if isinstance(manual, list) else ():
        if (isinstance(reg, dict) and isinstance(reg.get('expected'), dict) and 'PD1' in reg['expected']
                and str(reg.get('floor')) in dry - covered_baths):
            issue('pd-wet-area-conflict', str(reg.get('id')), '无湿区声明与同层已登记的卫生间分区冲突。')

    cells = {}
    def containing_cells(p, level):
        if not cells:
            for fl, local in walls.items():
                net = noded_wall_network(_linework(local), local)
                cells[fl] = list(polygonize(net))
        return [(fl, i) for fl, faces in cells.items() if level is None or fl in (level, None)
                for i, face in enumerate(faces) if face.covers(p)]

    missing = defaultdict(list)
    located_regions = defaultdict(lambda: defaultdict(list))
    for row in source:
        clue = kitchen_clue(row)
        if clue is None:
            continue
        kind, xy = clue
        level = _floor(row)
        if kind == 'candidate':
            # A frozen review may identify an opaque sink or other fixture on
            # a shared kitchen/sanitary layer. This override never hides an
            # observed hob or a printed kitchen label.
            decisions = evidence.get('otherKitchenLayerFixtures', {})
            fact = decisions.get(str(row['handle']).upper()) if isinstance(decisions, dict) else None
            if (isinstance(fact, dict) and isinstance(fact.get('use'), str) and fact['use'].strip()
                    and isinstance(fact.get('basis'), str) and fact['basis'].strip()
                    and not _pending_basis(fact['basis']) and fact.get('recordFile') and fact.get('recordSHA256')):
                continue
        if xy is None:
            issue('pd-kitchen-coverage', row['handle'], '厨具线索的用途或可见位置待核。')
            continue
        p = Point(xy)
        if level is None and len(levels) > 1:
            locatable = {fl for fl,_ in containing_cells(p, None) if fl is not None}
            if len(locatable) > 1:
                issue('pd-kitchen-coverage', row['handle'], '同一原图点落在多个楼层，厨房归属待核。')
                continue
            level = next(iter(locatable), None)
        matches = [reg for reg, area in kitchens if (level is None or str(reg['floor'])==level)
                   and area.distance(p)<=0.5]
        if len(matches) == 1:
            hits = containing_cells(p, level)
            if len(hits) == 1:
                located_regions[matches[0]['id']][hits[0]].append(row['handle'])
            continue
        if len(matches) > 1:
            issue('pd-kitchen-coverage', row['handle'], '厨房线索同时落入多个独立区域，须核对楼层与边界。')
            continue
        # Deduplicate physically coincident clues by their source room. In an
        # ambiguous or open floor every unresolved object remains traceable.
        hits = containing_cells(p, level)
        key = hits[0] if len(hits)==1 else ('handle', row['handle'])
        missing[key].append(row['handle'])
    for ids in missing.values():
        issue('pd-kitchen-coverage', '、'.join(ids), '原图厨房或燃气灶未被唯一核定的厨房孔数区域覆盖。')
    for region_id, occupied in located_regions.items():
        if len(occupied) > 1:
            ids = ' / '.join('、'.join(group) for group in occupied.values())
            issue('pd-kitchen-coverage', region_id, '同一厨房分区跨过源墙，覆盖多个独立厨房空间：' + ids)
    for level in sorted(levels - adopted - no_kitchen - dry):
        issue('pd-kitchen-coverage', level + '层', '本层厨房分区或逐层无厨房的独立依据待核。')
    if None in walls and not levels and not (adopted or no_kitchen or dry or missing):
        issue('pd-kitchen-coverage', '未标层模型区', '源墙缺楼层标识，厨房覆盖范围待核。')
    return issues
