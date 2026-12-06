"""Prepare exactly one room name and one adopted PD1 per measured bathroom."""
import math

from shapely.geometry import LineString, Point, Polygon

from p0_holes import _pending_basis, _xy
from p0_openings import _positive_source
from p1_rooms import is_bathroom_name


def _floor_matches(floor, room):
    return floor is None or room.get('floor') is None or str(floor) == str(room['floor'])


def _owners(point, floor, rooms):
    if not point:
        return []
    probe = Point(point[:2])
    return [room for room in rooms if _floor_matches(floor, room)
            and Polygon(room['polygon'], room.get('interiors') or []).distance(probe) <= 0.5]


def _assign_holes(items, rooms):
    """Keep holes outside the measured bathroom scope, including other professions' symbols."""
    owned = {room['id']: [] for room in rooms}
    others = []
    for item in items:
        if str(item.get('code', '')).upper() != 'PD1':
            others.append(item)
            continue
        matches = _owners(item.get('point'), item.get('floor'), rooms)
        point = _xy(item.get('point'))
        if point:
            # A window centre can be on the outer side of its eccentric host baseline.
            for room in rooms:
                if room not in matches and _floor_matches(item.get('floor'), room) and any(
                    w['usable'] and math.dist(point,w['center'])<=0.5 for w in room['windows']
                ):
                    matches.append(room)
        declared = item.get('roomId')
        if declared:
            rooms_by_id = [r for r in rooms if r['id']==declared and _floor_matches(item.get('floor'),r)]
            if not rooms_by_id or matches and all(r['id']!=declared for r in matches):
                raise ValueError('PD1 房间编号与实际楼层或落点不符：'+str(declared))
            if not matches:
                matches = rooms_by_id
        if len(matches) > 1:
            raise ValueError('PD1 位于多个卫生间共用边界，需定位所属卫生间')
        if matches:
            owned[matches[0]['id']].append(item)
        else:
            others.append(item)
    return others, owned


def _adopted_targets(rooms, adoptions):
    targets = {}
    pending = {}
    for item in adoptions:
        if not isinstance(item, dict):
            raise ValueError('卫生间排风采用依据须逐室列出对象')
        door = str(item.get('doorHandle') or '').upper()
        matches = [r for r in rooms if door in r['doors'] and (not item.get('roomId') or item['roomId']==r['id'])]
        if not matches:
            raise ValueError('卫生间排风采用依据未绑定原图房间：' + door)
        if len(matches) != 1 or matches[0]['id'] in targets or matches[0]['id'] in pending:
            for room in matches:
                pending[room['id']] = '采用依据同时命中多间房或本室重复登记：' + door
            continue
        room = matches[0]
        reference = item.get('reference')
        if (not _positive_source(reference) or _pending_basis(reference)
                or item.get('basis') != 'user-confirmed'):
            pending[room['id']] = '本室特殊孔位缺少已确认的来源记录：' + door
            continue
        point = item.get('point')
        wall = str(item.get('wall') or '').upper()
        if item.get('mode') == 'partial-window':
            windows = [w for w in room['windows'] if not w['usable'] and w['handle']==item.get('windowHandle')
                       and w['wall']==wall]
            if len(windows) != 1:
                pending[room['id']] = '已确认的局部窗段不唯一或未与本室外墙对应：' + door
                continue
            window = windows[0]
            midpoint = LineString(window['segment']).interpolate(0.5, normalized=True)
            (a,b) = window['segment']
            length = math.dist(a,b)
            nx,ny = (a[1]-b[1])/length, (b[0]-a[0])/length
            cx,cy = window['center']
            offset = (cx-a[0])*nx + (cy-a[1])*ny
            targets[room['id']] = ([midpoint.x+offset*nx,midpoint.y+offset*ny],wall,window['handle'])
            continue
        segments = [side['segment'] for side in room['exteriorWalls'] if side['handle'] == wall]
        if (item.get('mode') != 'exterior-wall' or not isinstance(point, (tuple, list)) or len(point) < 2
                or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in point[:2])
                or not any(LineString(segment).distance(Point(point[:2])) <= 0.5 for segment in segments)):
            pending[room['id']] = '卫生间排风做法待核，采用孔中心未能定位到本室可用外墙：' + door
            continue
        targets[room['id']] = (list(point[:2]), wall, None)
    return targets, pending


def _hole_at(room, previous, target):
    point, wall, window = target
    # Reuse the project's leader geometry, including the native symbol rotation.
    located = [item for item in previous if item.get('point') and not item.get('pending')]
    nearby = min(located, key=lambda item: math.dist(item['point'][:2], point)) if located else {}
    row = dict(nearby, code='PD1', room=nearby.get('room') or '卫生间', roomId=room['id'],
               floor=room['floor'] if room.get('floor') is not None else nearby.get('floor'), wall=wall, point=list(point))
    row.pop('windowHandle', None)
    if window:
        row['windowHandle'] = window
        source_window = next(w for w in room['windows'] if w['handle']==window)
        if not source_window['usable']:
            row['approvedWindowSegment'] = source_window['segment']
        else:
            row.pop('approvedWindowSegment', None)
    else:
        row.pop('approvedWindowSegment', None)
    if nearby:
        dx, dy = (point[i] - nearby['point'][i] for i in (0, 1))
        if nearby.get('leader'):
            row['leader'] = [[p[0]+dx, p[1]+dy] for p in nearby['leader']]
        if nearby.get('labelAt'):
            row['labelAt'] = [nearby['labelAt'][0]+dx, nearby['labelAt'][1]+dy]
    elif window:
        segment = next(w['segment'] for w in room['windows'] if w['handle'] == window)
        (ax, ay), (bx, by) = segment
        row['rotation'] = math.atan2(by-ay, bx-ax)
    return row


def normalize_depth(depth, topology, adoptions=()):
    rooms = topology['rooms']
    other, owned = _assign_holes(depth.get('kitchenBathHoles', ()), rooms)
    targets, unresolved = _adopted_targets(rooms, adoptions)
    for room in rooms:
        previous = owned[room['id']]
        target = targets.get(room['id'])
        if room['id'] in unresolved:
            other.append(dict(roomId=room['id'], floor=room.get('floor'), room='卫生间', code='PD1',
                              pending=True, pendingReason=unresolved[room['id']]))
            continue
        pending = [item for item in previous if item.get('pending')]
        if pending and not target:
            other.append(dict(pending[0], roomId=room['id']))
            continue
        if not target:
            available = [w for w in room['windows'] if w['usable']]
            adopted = {str(item['windowHandle']).upper() for item in previous if item.get('windowHandle')}
            if len(available) > 1 and len(adopted) == 1:
                available = [w for w in available if w['handle'] in adopted]
            if len(available) == 1:
                win = available[0]
                target = (list(win['center']), win['wall'], win['handle'])
        if target:
            other.append(_hole_at(room, previous, target))
        else:
            other.append(dict(roomId=room['id'], floor=room.get('floor'), room='卫生间', code='PD1',
                              pending=True, pendingReason='本室排风缺少唯一可用外窗或已确认外墙孔位'))
    return dict(depth, kitchenBathHoles=other)


def _normalize_labels(spec, rooms):
    room_jobs = list(spec.get('rooms', ()))
    texts = list(spec.get('texts', ()))
    retire = list(spec.get('retire', ()))
    retired = {str(r['h']).upper() for r in retire}
    text_groups = {r['id']: [] for r in rooms}
    for index, text in enumerate(texts):
        if text.get('layer') != 'A-房间名称' or not is_bathroom_name(text.get('value')):
            continue
        matches = _owners(text.get('p'), text.get('floor'), rooms)
        if len(matches) > 1:
            raise ValueError('待写房名同时落入多间卫生间，需明确楼层及落点')
        if matches:
            text_groups[matches[0]['id']].append(index)

    drop_texts = set()
    for room in rooms:
        center = room['center']
        indices = text_groups[room['id']]
        room_jobs = [job for job in room_jobs if str(job.get('h')).upper() not in retired.intersection(room['sourceLabels'])]
        labels = [r for r in room.get('sourceLabelDetails', ()) if r['handle'] not in retired]
        if labels:
            keep = min(labels, key=lambda r: math.dist(center, r['point'][:2]))
            drop_texts.update(indices)
            handles = {r['handle'] for r in labels}
            converted = [job for job in room_jobs if str(job.get('h')).upper() in handles]
            room_jobs = [job for job in room_jobs if str(job.get('h')).upper() not in handles]
            adoption = next((job for job in converted if str(job['h']).upper() == keep['handle']), None)
            room_jobs.append(adoption or dict(h=keep['handle'], name=keep['name'], center=keep['point'][:2]))
            for source in labels:
                if source['handle'] != keep['handle']:
                    retire.append(dict(h=source['handle'], type=source['type']))
        elif indices:
            # Retain an existing drafted placement with its leader clearance and typeface.
            keep = min(indices, key=lambda i: math.dist(texts[i]['p'][:2], center))
            drop_texts.update(i for i in indices if i != keep)
        else:
            texts.append(dict(value='卫生间', p=list(center), height=400.0, layer='A-房间名称'))
    return dict(spec, rooms=room_jobs, retire=retire, texts=[t for i,t in enumerate(texts) if i not in drop_texts])


def normalize(spec, depth, topology, adoptions=()):
    """Return fresh input dictionaries so the frozen project records remain reproducible."""
    if not topology['rooms'] and not adoptions:
        return spec, depth
    updated = _normalize_labels(spec, topology['rooms'])
    extra, direct = _assign_holes(spec.get('kitchenBathHoles', ()), topology['rooms'])
    if 'kitchenBathHoles' in spec:
        updated['kitchenBathHoles'] = extra
    holes = [*depth.get('kitchenBathHoles', ()), *(item for group in direct.values() for item in group)]
    return updated, normalize_depth(dict(depth, kitchenBathHoles=holes), topology, adoptions)
