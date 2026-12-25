"""Pure-Python reopened DWG wall-height reconciliation via PlanDrawingReview model readback."""
from pathlib import Path
import hashlib
import json
import math
import os
import tempfile

CONTRACT = 'plan.final-wall-heights.v2'
TOLERANCE_MM = 0.02


def _file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest().upper()


def _read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _readable(field, value):
    values = value if field in ('start', 'end') else [value]
    if field in ('start', 'end') and (not isinstance(values, (list, tuple)) or len(values) != 2):
        return False
    return all(_finite(number) for number in values)


def _same_measurement(a, b, tol=0.01):
    if isinstance(a, (list, tuple)) or isinstance(b, (list, tuple)):
        return (
            isinstance(a, (list, tuple))
            and isinstance(b, (list, tuple))
            and len(a) == len(b)
            and all(_same_measurement(x, y, tol=tol) for x, y in zip(a, b))
        )
    return _finite(a) and _finite(b) and abs(a - b) <= tol


def wall_height_target(floor, wall):
    if wall.get('nativeLowWall') is True:
        return wall.get('height'), 'frozen-low-wall'
    if 'component' not in floor and 'targetMM' not in floor:
        # Older project manifests freeze an explicit target for each handle.
        # An unresolved target in a storey manifest must stay unresolved.
        return wall.get('height'), 'frozen-per-wall'
    return floor.get('targetMM'), 'storey-target'


def compare_walls(expected, actual):
    """Verify identity, ownership, native height, base and thickness, including skips."""
    def index(data):
        rows = {}
        for floor in data['floors']:
            for wall in floor['walls']:
                handle = str(wall['handle']).upper()
                if handle in rows:
                    raise ValueError('同一面墙出现多个楼层归属')
                rows[handle] = (floor, wall)
        return rows

    before, after = index(expected), index(actual)
    issues, walls = [], []
    for handle in sorted(before.keys() | after.keys()):
        reason = ''
        protection = {}
        target = None
        target_basis = None
        if handle not in before or handle not in after:
            reason = '最终逐墙覆盖与原应有清单不一致'
        else:
            floor, wall = before[handle]
            current_floor, current = after[handle]
            target, target_basis = wall_height_target(floor, wall)
            reversed_axis = (
                not _same_measurement(wall.get('start'), current.get('start'))
                and _same_measurement(wall.get('start'), current.get('end'))
                and _same_measurement(wall.get('end'), current.get('start'))
            )
            reversed_keys = {'left': 'right', 'right': 'left', 'start': 'end', 'end': 'start'}
            for key in ('base', 'left', 'right', 'start', 'end'):
                saved_key = reversed_keys.get(key, key) if reversed_axis else key
                original, saved = wall.get(key), current.get(saved_key)
                if not _readable(key, original) or not _readable(key, saved):
                    protection[key] = 'unreadable'
                else:
                    protection[key] = 'verified' if _same_measurement(original, saved) else 'changed'
            if floor.get('floor') in (None, '') or (
                floor.get('component'), floor.get('floor')
            ) != (current_floor.get('component'), current_floor.get('floor')):
                reason = '最终墙体楼层归属发生变化'
            elif type(wall.get('nativeLowWall')) is not bool or type(current.get('nativeLowWall')) is not bool:
                reason = '冻结墙体或重开墙体缺少可辨认的用途属性'
            elif bool(wall.get('nativeLowWall')) != bool(current.get('nativeLowWall')):
                reason = '普通墙与矮墙用途发生变化'
            elif target is None and not wall.get('nativeLowWall'):
                reason = '层高来源冲突，尚未取得该楼层可采用的目标高度'
            elif not _readable('height', target) or not _readable('height', current.get('height')):
                reason = '目标或实际墙高不可读'
            elif 'unreadable' in protection.values() or 'changed' in protection.values():
                reason = '墙体保护字段未通过：' + ', '.join(k + '=' + v for k, v in protection.items() if v != 'verified')
            elif abs(current['height'] - target) > 0.01:
                reason = '独立重开实际墙高与目标不符'
        row = {'object': handle, 'targetHeight': target, 'heightBasis': target_basis,
               'issue': reason, 'protectedFields': protection}
        if handle in after:
            f, w = after[handle]
            row.update(
                panel=f.get('component'),
                floor=f.get('floor'),
                actualHeight=w.get('height'),
                actualBase=w.get('base'),
                nativeLowWall=w.get('nativeLowWall'),
            )
        walls.append(row)
        if reason:
            issues.append({'object': handle, 'role': 'wall-height', 'reason': reason})
    old_excluded = {row['handle']: row for row in expected.get('excludedWalls', [])}
    new_excluded = {row['handle']: row for row in actual.get('excludedWalls', [])}
    for handle in sorted(old_excluded.keys() | new_excluded.keys()):
        row = new_excluded.get(handle) or old_excluded[handle]
        if row.get('role') not in ('roof', 'confirmed-non-floor') or old_excluded.get(handle) != new_excluded.get(handle):
            issues.append({
                'object': handle,
                'role': 'wall-height-coverage',
                'reason': row.get('reason', '墙体未进入可靠的楼层逐墙清单'),
            })
    if not before:
        issues.append({'object': '楼层', 'role': 'wall-height-coverage', 'reason': '未取得主体楼层逐墙清单'})
    return walls, issues


def _pt2(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2 and _finite(value[0]) and _finite(value[1]):
        return [float(value[0]), float(value[1])]
    return None


def _wall_from_model_row(row, expected_wall=None):
    wh = row.get('wallHeight')
    eh = row.get('wallExtentHeight')
    if _finite(wh) and wh > 0:
        height = float(wh)
        if _finite(eh) and eh > TOLERANCE_MM and abs(wh - eh) > TOLERANCE_MM:
            height = None
    elif _finite(eh) and eh > TOLERANCE_MM:
        height = float(eh)
    else:
        height = None

    ez = row.get('wallExtentZ')
    if _finite(row.get('wallBase')):
        base = float(row['wallBase'])
    elif isinstance(ez, (list, tuple)) and len(ez) == 2 and all(_finite(v) for v in ez):
        base = float(ez[0])
    else:
        base = None

    ws = _pt2(row.get('wallStart'))
    we = _pt2(row.get('wallEnd'))
    grips = row.get('grips') or []
    if ws is not None and we is not None:
        start, end = ws, we
    elif len(grips) >= 2:
        gs, ge = _pt2(grips[0]), _pt2(grips[1])
        start, end = (gs, ge) if (gs is not None and ge is not None) else (None, None)
    else:
        start = end = None

    bounds = row.get('bounds')
    has_bounds = (
        isinstance(bounds, (list, tuple))
        and len(bounds) == 2
        and _pt2(bounds[0]) is not None
        and _pt2(bounds[1]) is not None
    )
    if has_bounds and (
        (start is not None and end is not None and math.hypot(end[0] - start[0], end[1] - start[1]) <= 1e-6)
        or (start is None and expected_wall and expected_wall.get('heightOnlyDegenerate'))
    ):
        mid = [(float(bounds[0][0]) + float(bounds[1][0])) * 0.5, (float(bounds[0][1]) + float(bounds[1][1])) * 0.5]
        start, end = mid, list(mid)

    left = float(row['wallLeft']) if _finite(row.get('wallLeft')) else None
    right = float(row['wallRight']) if _finite(row.get('wallRight')) else None
    if (left is None or right is None) and start is not None and end is not None and has_bounds:
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        if math.hypot(dx, dy) > 1e-6:
            calc_left = calc_right = None
            if abs(dy) <= 0.01:
                yc = (start[1] + end[1]) * 0.5
                pos_w = float(bounds[1][1]) - yc
                neg_w = yc - float(bounds[0][1])
                calc_left, calc_right = (pos_w, neg_w) if dx > 0 else (neg_w, pos_w)
            elif abs(dx) <= 0.01:
                xc = (start[0] + end[0]) * 0.5
                neg_w = xc - float(bounds[0][0])
                pos_w = float(bounds[1][0]) - xc
                calc_left, calc_right = (neg_w, pos_w) if dy > 0 else (pos_w, neg_w)
            if calc_left is not None and calc_left >= -0.01 and calc_right >= -0.01:
                if left is None:
                    left = max(0.0, calc_left)
                if right is None:
                    right = max(0.0, calc_right)

    usage_texts = [
        str(row.get(k)).strip()
        for k in ('wallUsage', 'wallEntityName', 'wallStyle', 'wallEnUsage')
        if row.get(k) is not None and str(row.get(k)).strip()
    ]
    if usage_texts:
        low_wall = any('矮墙' in t or 'lowwall' in t.lower() for t in usage_texts)
    else:
        low_wall = None

    out = {
        'handle': row['handle'],
        'height': height,
        'base': base,
        'left': left,
        'right': right,
        'start': start,
        'end': end,
        'nativeLowWall': low_wall,
    }
    if expected_wall and expected_wall.get('heightOnlyDegenerate'):
        out['heightOnlyDegenerate'] = True
    return out


def reconcile_wall_heights_from_model(capture_dir, drawing, expected, output_dir, *, source_sha=None):
    """Verify final saved-reopened DWG TDbWall attributes from PlanDrawingReview `model.jsonl`."""
    capture_dir = Path(capture_dir)
    drawing = Path(drawing)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    receipt = _read_json(capture_dir / 'result.json')
    drawing_hash = _file_hash(drawing)
    model_path = capture_dir / 'model.jsonl'
    if receipt.get('sourceSHA256') != drawing_hash or receipt.get('products', {}).get('model.jsonl') != _file_hash(model_path):
        raise ValueError('独立重开墙高模型数据与交付 DWG 指纹不符')

    model_walls = {}
    for line in model_path.read_text('utf-8-sig').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get('type') == 'TDbWall':
            handle = str(row['handle']).upper()
            if handle in model_walls:
                raise ValueError(f'独立重开重复枚举墙 {handle}')
            model_walls[handle] = row

    actual_floors = []
    seen_handles = set()
    for floor in expected.get('floors', []):
        actual_walls = []
        for wall in floor.get('walls', []):
            h = str(wall['handle']).upper()
            if h not in model_walls:
                continue
            seen_handles.add(h)
            actual_walls.append(_wall_from_model_row(model_walls[h], expected_wall=wall))
        actual_floors.append(dict(floor, walls=actual_walls))

    actual_excluded = []
    for item in expected.get('excludedWalls', []):
        h = str(item['handle']).upper()
        if h in model_walls:
            seen_handles.add(h)
            actual_excluded.append(item)

    for h in sorted(set(model_walls) - seen_handles):
        actual_excluded.append({
            'handle': h,
            'role': 'unassigned',
            'reason': '重开成图新增未登记墙体，未进入逐墙清单',
        })

    actual_spec = {'floors': actual_floors, 'excludedWalls': actual_excluded}
    walls, issues = compare_walls(expected, actual_spec)

    # Extra explicit height consistency guard (COM Height vs GeometricExtents Z)
    for w_row in walls:
        raw = model_walls.get(w_row['object'])
        if not raw or w_row['issue']:
            continue
        wh, eh = raw.get('wallHeight'), raw.get('wallExtentHeight')
        if _finite(wh) and _finite(eh) and eh > TOLERANCE_MM and abs(wh - eh) > TOLERANCE_MM:
            w_row['issue'] = '原生墙特性高度与三维包络高度不一致'
            issues.append({'object': w_row['object'], 'role': 'wall-height', 'reason': w_row['issue']})

    proof = {
        'contract': CONTRACT,
        'savedReopened': True,
        'reader': 'PlanDrawingReview.dll',
        'sourceSHA256': source_sha,
        'outputSHA256': drawing_hash,
        'expected': expected,
        'walls': walls,
        'unresolved': issues,
        'repairs': [],
        'verified': not issues,
    }
    _write_json(output_dir / 'storey-wall-height-readback.json', proof)
    return proof
