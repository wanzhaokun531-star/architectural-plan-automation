"""Prepare exactly one room name and one adopted PD1 per measured bathroom."""
import math
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon

from p0_holes import PAIR_TOLERANCE_MM, _pending_basis, _xy
from p0_openings import _positive_source
from p1_rooms import is_bathroom_name


def _floor_matches(floor, room):
    return floor is None or room.get('floor') is None or str(floor) == str(room['floor'])


def _owners(point, floor, rooms, tolerance=.5):
    if not point:
        return []
    probe = Point(point[:2])
    return [room for room in rooms if _floor_matches(floor, room)
            and Polygon(room['polygon'], room.get('interiors') or []).distance(probe) <= tolerance]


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
        door = str(item.get('doorHandle') or '').upper()
        if door:
            bound = [room for room in rooms if door in room['doors']
                     and _floor_matches(item.get('floor'), room)]
            if (len(bound) != 1 or (declared and declared != bound[0]['id'])
                    or (point and bound[0] not in matches)):
                raise ValueError('PD1 门洞依据未唯一对应指定楼层、房间与落点：' + door)
            declared = bound[0]['id']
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


def confirmed_midpoint(room,wall,item):
    """Only for a documented per-room choice. No default wall outlet."""
    if (item.get('mode')!='exterior-wall' or item.get('location')!='segment-midpoint'
            or item.get('basis')!='user-confirmed' or not item.get('recordSHA256')
            or not any(word in str(item.get('quote','')) for word in ('中点','居中'))):
        return None
    segments=[LineString(w['segment']) for w in room.get('exteriorWalls',[]) if w['handle']==wall]
    if len(segments)!=1 or segments[0].length<=120:
        return None
    return list(segments[0].interpolate(.5,normalized=True).coords[0])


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
        if item.get('mode') == 'window-center':
            window_handle = str(item.get('windowHandle') or '').upper()
            windows = [w for w in room['windows'] if w['usable'] and w['handle'] == window_handle
                       and w['wall'] == wall]
            if len(windows) != 1:
                pending[room['id']] = '已确认窗心未能绑定本室唯一的可用外窗及宿主墙：' + door
                continue
            window = windows[0]
            targets[room['id']] = (list(window['center']), wall, window_handle)
            continue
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
        if item.get('location')=='segment-midpoint':
            point=confirmed_midpoint(room,wall,item)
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
        source_window = next(w for w in room['windows'] if w['handle']==window and w['wall']==wall)
        if not source_window['usable']:
            row['approvedWindowSegment'] = source_window['segment']
        else:
            row.pop('approvedWindowSegment', None)
    else:
        row.pop('approvedWindowSegment', None)
    if not window:
        walls=[w['segment'] for w in room.get('exteriorWalls',[]) if w['handle']==wall and
               LineString(w['segment']).distance(Point(point))<=.5]
        if len(walls)==1:
            a,b=walls[0]
            row.update(wallHandle=wall,solidHostSegment=walls[0],
                       rotation=math.atan2(b[1]-a[1],b[0]-a[0]))
    if nearby:
        dx, dy = (point[i] - nearby['point'][i] for i in (0, 1))
        if nearby.get('leader'):
            row['leader'] = [[p[0]+dx, p[1]+dy] for p in nearby['leader']]
        if nearby.get('labelAt'):
            row['labelAt'] = [nearby['labelAt'][0]+dx, nearby['labelAt'][1]+dy]
    elif window:
        segment = source_window['segment']
        (ax, ay), (bx, by) = segment
        row['rotation'] = math.atan2(by-ay, bx-ax)
    return row


NO_HOST = '本室排风缺少唯一可用外窗或已确认外墙孔位'


def solid_trial(room, regions):
    # Requires one surveyed exterior solid and an independently scoped demand.
    walls=room.get('exteriorWalls',())
    if (len(walls)!=1 or len(room.get('doors',()))!=1 or room.get('windows') or
            room.get('interiorWindows') or not room.get('sourceLabels')):
        return None
    wall=walls[0]
    host=LineString(wall['segment'])
    shape=Polygon(room['polygon'],room.get('interiors',()))
    if host.length<=300 or not shape.boundary.buffer(.1).covers(host):
        return None
    matches=[r for r in regions if r.get('kind')=='bathroom' and not r.get('locked')
             and str(r.get('floor'))==str(room['floor']) and r.get('expected',{}).get('PD1')==1
             and wall['handle'] in r.get('sourceHandles',()) and r.get('basis')
             and wall['handle'] in (r.get('hostWallsByCode',{}).get('PD1') or [wall['handle']])
             and r.get('polygon') and Polygon(r['polygon'],r.get('interiors',())).equals(shape)]
    if len(matches)==1:
        return dict(code='PD1',roomId=room['id'],floor=room['floor'],doorHandle=room['doors'][0],
                    point=list(host.interpolate(.5,normalized=True).coords[0]),wallHandle=wall['handle'],
                    trialSolidSegment=True,trialRegion=matches[0]['id'],
                    trialReason='本室唯一实测外墙实段中点试排，孔高、构造及排风去向待核')


def normalize_depth(depth, topology, adoptions=(), *, regions=()):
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
        if (not target and regions and (not previous or len(previous)==len(pending)==1
                and pending[0].get('pendingReason')==NO_HOST and not pending[0].get('locked'))):
            trial=solid_trial(room,regions)
            if trial:
                previous,pending=[trial],[]
        if pending and not target:
            other.append(dict(pending[0], roomId=room['id']))
            continue
        if not target:
            available = [w for w in room['windows'] if w['usable']]
            adopted = {str(item['windowHandle']).upper() for item in previous if item.get('windowHandle')}
            if len(available) > 1 and len(adopted) == 1:
                available = [w for w in available if w['handle'] in adopted]
                if len(available) > 1:
                    walls = {str(item['wall']).upper() for item in previous if item.get('wall')
                             and str(item.get('windowHandle', '')).upper() in adopted}
                    available = [w for w in available if w['wall'] in walls]
            if len(available) == 1:
                win = available[0]
                target = (list(win['center']), win['wall'], win['handle'])
        if not target and len(previous)==1 and previous[0].get('trialSolidSegment') is True:
            # Optional preview only. Review still requires the normal independent adoption.
            trial=previous[0]
            point=_xy(trial.get('point'))
            segments=[s for s in room.get('exteriorWalls',[]) if s['handle']==trial.get('wallHandle')
                      and point and LineString(s['segment']).distance(Point(point))<.1 and
                      min(math.dist(point,v[:2]) for v in s['segment'])>150]
            if (len(segments)==1 and not any(w['usable'] for w in room['windows']) and
                trial.get('doorHandle') in room['doors'] and trial.get('trialReason')):
                target=(point,segments[0]['handle'],None)
        if target:
            other.append(_hole_at(room, previous, target))
        elif (room.get('regionEvidence') and len(previous)==1 and _xy(previous[0].get('point'))
              and any(w['wall']==previous[0].get('wall') and w['center'] and
                      math.dist(w['center'],previous[0]['point'][:2])<=.5
                      for w in room.get('interiorWindows',()))):
            # Keep the existing project location for review only. Never infer an exterior outlet.
            other.append(dict(previous[0],roomId=room['id'],ventConflict='内窗排风去向待核'))
        else:
            other.append(dict(roomId=room['id'], floor=room.get('floor'), room='卫生间', code='PD1',
                              pending=True, pendingReason=NO_HOST))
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
            # A source can already be reserved for native conversion. Keep
            # its adopted placement, and never erase that source twice.
            handles = {r['handle'] for r in labels}
            reserved=[t for t in spec.get('nativeLabels',()) if str(t.get('h','')).upper() in handles]
            if reserved:
                t=reserved[0]
                if (len(reserved)!=1 or t.get('targetLayer')!='A-房间名称' or not is_bathroom_name(t.get('name'))
                        or _owners(t.get('center'),t.get('floor'),rooms)!=[room]):
                    raise ValueError('原生房名与原墙归属冲突 '+str(t.get('h')))
                keep=next(r for r in labels if r['handle']==str(t['h']).upper())
            else:
                keep = min(labels, key=lambda r: math.dist(center, r['point'][:2]))
            drop_texts.update(indices)
            converted = [job for job in room_jobs if str(job.get('h')).upper() in handles]
            room_jobs = [job for job in room_jobs if str(job.get('h')).upper() not in handles]
            adoption = next((job for job in converted if str(job['h']).upper() == keep['handle']), None)
            if not reserved:
                room_jobs.append(adoption or dict(h=keep['handle'], name=keep['name'], center=keep['point'][:2]))
            for source in labels:
                if source['handle'] != keep['handle']:
                    retire.append(dict(h=source['handle'], type=source['type']))
        elif any(t.get('targetLayer')=='A-房间名称' and is_bathroom_name(t.get('name'))
                 and room in _owners(t.get('center'), t.get('floor'), rooms)
                 for t in spec.get('nativeLabels',())):
            drop_texts.update(indices)
        elif indices:
            # Retain an existing drafted placement with its leader clearance and typeface.
            keep = min(indices, key=lambda i: math.dist(texts[i]['p'][:2], center))
            drop_texts.update(i for i in indices if i != keep)
        else:
            texts.append(dict(value='卫生间', p=list(center), height=400.0, layer='A-房间名称'))
    written={str(r['h']).upper() for r in retire}
    for job in [*room_jobs,*spec.get('nativeLabels',())]:
        if not job.get('h'):continue
        h=str(job['h']).upper()
        if h in written:raise ValueError('房名源对象重复转换或已退出 '+h)
        written.add(h)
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


def check_pd1_template_clones(plan, depth, topology):
    """A model-space template clone must not bypass a room's normalized PD1 decision."""
    from plan_construction_depth import KB_LAYER, SECTION2_CALLOUT_DONORS, SECTION2_HOLE_BLOCK_DONORS, TEMPLATE_DWG

    clones = plan.get('templateClones') or []
    if not clones or not topology['rooms']:
        return
    standard = Path(plan.get('constructionTemplateDwg') or TEMPLATE_DWG).name == TEMPLATE_DWG
    labels = {SECTION2_CALLOUT_DONORS['PD1']} if standard else set()
    blocks = {SECTION2_HOLE_BLOCK_DONORS['PD1']} if standard else set()
    callouts = set(SECTION2_CALLOUT_DONORS.values()) if standard else set()
    layers = {KB_LAYER}
    planned = {}
    for item in depth.get('kitchenBathHoles', ()):
        if str(item.get('code') or '').upper() != 'PD1':
            continue
        if item.get('roomId'):
            planned[item['roomId']] = item
        if item.get('donor'):
            labels.add(str(item['donor']).upper())
        if item.get('layer'):
            layers.add(item['layer'])
        if item.get('holeBlockDonor'):
            blocks.add(str(item['holeBlockDonor']).upper())
    def callout_code(clone):
        handle = str(clone.get('handle') or '').upper()
        text = str(clone.get('text') or '').strip().upper()
        if handle in labels:
            return text or 'PD1'
        if handle in callouts:
            return text or next(code for code, donor in SECTION2_CALLOUT_DONORS.items() if donor == handle)
        return None

    for clone in clones:
        handle = str(clone.get('handle') or '').upper()
        if (clone.get('layer') or KB_LAYER) not in layers:
            continue
        body = handle in blocks
        if not body and callout_code(clone) != 'PD1':
            continue
        anchor = _xy(clone.get('anchor'))
        if not anchor:
            raise ValueError('PD1 模板引注缺少可定位的模型空间落点')
        floor = clone.get('floor')
        owners = _owners(anchor, floor, topology['rooms'], PAIR_TOLERANCE_MM)
        for room in topology['rooms']:
            target = planned.get(room['id'], {}).get('point')
            if (target and room not in owners and _floor_matches(floor, room)
                    and math.dist(target[:2], anchor) <= PAIR_TOLERANCE_MM):
                owners.append(room)
        if not owners:
            continue
        if len(owners) != 1:
            raise ValueError('PD1 模板引注同时落入多间卫生间，需区分实际楼层与所属房间')
        room = owners[0]
        layer = clone.get('layer') or KB_LAYER
        matches = [other for other in clones if other is not clone and (other.get('layer') or KB_LAYER) == layer
                   and _floor_matches(other.get('floor'), room) and _xy(other.get('anchor'))
                   and math.dist(other['anchor'][:2], anchor) <= PAIR_TOLERANCE_MM]
        if body:
            codes = [code for other in matches if (code := callout_code(other))]
            if len(codes) == 1 and codes[0] != 'PD1':
                continue  # The shared hole block also represents PD2 and PD3.
            paired = codes == ['PD1']
        else:
            paired = sum(str(other.get('handle') or '').upper() in blocks for other in matches) == 1
        member = '成对模板克隆' if paired else '未唯一配对的留洞块或引注'
        state = '待确认' if planned.get(room['id'], {}).get('pending') else '已有规范孔位'
        raise ValueError(f"卫生间 {room['id']} 的 PD1 {state}，不能另写{member}。请通过 kitchenBathHoles 统一孔位和引注")
