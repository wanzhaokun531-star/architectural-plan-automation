"""Derive equipment before annotation layout, using the current native survey only."""
from collections import Counter
from copy import deepcopy
from math import cos, sin, pi, sqrt

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

import ac_placement as ap
import indoor_ac as ac
import plan_physical_checks as physical
from p2_ac_review import floor_id, minimum_clearance_mm, outdoor_obstacles
from plan_heater_inventory import stove_obstacles


def _arcs(g):
    if g.get("visibleForPlot") is False:
        return
    if g.get("type") == "AcDbArc" and all(g.get(k) for k in ("center", "a", "b", "sweep")):
        x, y = g["center"][:2]
        u, v = g["a"][0] - x, g["a"][1] - y
        a = g["sweep"] / 2
        yield dict(kind="arc", a=g["a"], b=g["b"],
                   middle=[x + u*cos(a) - v*sin(a), y + u*sin(a) + v*cos(a)])
    for child in g.get("children", ()):
        yield from _arcs(child)


def _project_rows(plan, rows):
    """Resolve the layer changes the writer will apply, keeping original room anchors."""
    layers = {item["h"]: item["layer"] for item in plan.get("layers", ())}
    rooms = {r["h"]: r for r in plan.get("rooms", ()) if r.get("h") and r.get("name")}
    retired = {r["h"] for r in plan.get("retire", ())}
    for row in rows:
        h = row["handle"]
        if h in rooms:
            room = rooms[h]
            yield dict(row, layer="A-房间名称", floor=room.get("floor"),
                       parts=[dict(kind="text", value=room["name"])])
        elif h not in retired:
            item = dict(row, layer=layers.get(h, row.get("layer")))
            if row.get("type") == "TDbOpening" and not row.get("parts"):
                item["parts"] = list(_arcs(row.get("geometry") or {}))
            yield item


def _xy(k, normal, along):
    return [normal, along] if k == 0 else [along, normal]


def _walls(rows):
    return {r["handle"]: r for r in rows if r.get("type") == "TDbWall" and
            r.get("wallStart") and r.get("wallEnd") and physical.axis(r) is not None
            and ac._wall_strip(r) is not None}


def _front_trial(project,system,wall):
    if not system or len(system.get("rooms",[]))!=1 or not project.get("rootSourceSHA256"):
        return None
    room=system["rooms"][0]
    matches=[t for t in project.get("frontTrials",[]) if t.get("scope")=="candidate"
             and t.get("approved") is True and t.get("evidence") and t.get("window")
             and t.get("rootSourceSHA256")==project["rootSourceSHA256"]
             and t.get("handle")==room.get("handle") and t.get("floor")==room.get("floor")
             and t.get("wall")==wall and t.get("kind")==system.get("kind")=="柜"
             and t.get("end") in ("min","max") and system.get("noBlow")]
    return matches[0] if len(matches)==1 else None


def _spans(cell, model, walls, project, trace, system=None):
    """Clip exterior host walls to this room. Split at real jambs and return wall faces."""
    _, lines, openings, envelope, _ = model
    boundary = cell.boundary.buffer(.04).intersection(envelope.boundary.buffer(.04))
    front = ac.direction(project["frontNormal"])
    for h, line in lines.items():
        if h not in walls or not line.intersects(boundary):
            continue
        wall = walls[h]
        k = physical.axis(wall)
        t = 1 - k
        x = wall["wallStart"][k]
        net = line.intersection(boundary)
        cuts = []
        for span in openings:
            if span.distance(line) < .05 and span.bounds[k+2] - span.bounds[k] < .05:
                net = net.difference(span.buffer(.001, cap_style=2))
        for key, joint in walls.items():
            if physical.axis(joint) != t or not physical.on_segment(joint, k, x):
                continue
            if not physical.on_segment(wall, t, joint["wallStart"][t]):
                continue
            strip = ac._wall_strip(joint)[0]
            cuts.append((key, strip.bounds[t], strip.bounds[t+2]))
            net = net.difference(strip.buffer(.001, join_style=2))
        for segment in getattr(net, "geoms", (net,)):
            if segment.length < 350:
                continue
            lo, hi = round(segment.bounds[t], 2), round(segment.bounds[t+2], 2)
            mid = (lo + hi) / 2
            sides = [s for s in (-1, 1) if cell.contains(Point(_xy(k, x - s*50, mid)))
                     and not envelope.contains(Point(_xy(k, x + s*50, mid)))]
            if len(sides) != 1:
                continue
            sign = sides[0]
            normal = _xy(k, sign, 0)
            record = dict(wall=h, interval=[lo, hi], normal=normal)
            trace.append(record)
            if ac.dot(normal, front) > .70710678:
                trial=_front_trial(project,system,h)
                if not trial:
                    record["excluded"] = "入口正面无已核定复用或凹口依据"
                    continue
                window=model[0].get(trial["window"],{})
                ends=window.get("grips",[])[1:3]
                high=trial["end"]=="max"
                if (len(ends)!=2 or any(abs(p[k]-x)>.05 for p in ends)
                        or abs((max if high else min)(p[t] for p in ends)-(lo if high else hi))>.05):
                    record["excluded"]="非本次试排的窗侧墙段"
                    continue
                record["trialWindow"]=trial["window"]
            inside = physical.face(wall, k, _xy(k, x - sign, mid))[0]
            outside = physical.face(wall, k, _xy(k, x + sign, mid))[0]
            yield h, k, x, lo, hi, sign, inside, outside, cuts


def _proposals(system, project, spans, zones, apertures=()):
    """Section 2 donors at native mm. Offset the pipe along the back, never kink it."""
    cabinet = system["kind"] == "柜"
    kd = system["recommendedKD"]
    legend = project["holes"][kd]
    edge = float(legend.get("wallEdgeOffsetMM", 200))
    if not edge > legend["diameterMM"] / 2:
        raise ValueError("KD 孔离边不足")
    for h, k, x, lo, hi, sign, inside, outside, cuts in spans:
        normal = _xy(k, sign, 0)
        trial=(_front_trial(project,system,h) if project.get("frontNormal")
               and ac.dot(normal,ac.direction(project["frontNormal"]))>.70710678 else None)
        for a, side in ((lo, 1), (hi, -1)):
            if trial and (side==1)!=(trial['end']=='max'):
                continue
            at = a + side*edge
            if not lo < at < hi:
                continue
            hole = _xy(k, x, at)
            # Move the outdoor unit along its own facade, keeping the connection on the long side.
            outer_at = a + side*450 if hi-lo >= 900 else (lo+hi)/2
            if hi-lo>=1020 and any(span.distance(Point(_xy(k,x,a)))<.05
                                     and span.length<=1000 for span in apertures):
                # A short window has no room for a 1 mm caption gap by
                # shifting its text. Reserve space before evaluating this slot.
                outer_at += side*120
            def offer(air, centre, width, depth, mount=None):
                body = ac.rotated_cabinet_rect(centre, air, width, depth)
                frame = ac.rotated_cabinet_rect(_xy(k, outside + sign*245, outer_at), normal, 900, 320)
                choice = dict(wall=h, body=body, normal=normal, air=air, hole=hole, kd=kd,
                              sleeveLength=abs(outside-inside), cornerAngled=cabinet and abs(air[1-k])>1e-8)
                if mount:
                    choice["mountWall"] = mount
                return choice, dict(frame=frame, floor=system["rooms"][0]["floor"],
                                    textHeight=200, unitKind="lowSingle")

            if cabinet:
                if trial:
                    # End of a straight wall by a jamb. Use the unscaled donor;
                    # keep its entire footprint and the outdoor frame on the pier.
                    if hi-lo>=900 and edge<575:
                        choice,slot=offer(_xy(k,-sign,0),_xy(k,inside-sign*215,a+side*300),550,400)
                        slot['frontTrialHandle']=trial['handle']
                        choice['frontTrialWindow']=trial['window']
                        yield choice,slot
                    continue
                # 45 degree corner placement and a straight, wall-backed alternative.
                radius = 950 / sqrt(8)
                shifts = {25.0}
                for shape in zones["furnitureSolids"]:
                    # Small returns and curtains can occupy part of a nominally clear corner.
                    b = shape.bounds
                    face = b[1-k + (2 if side > 0 else 0)]
                    gap = (face-a)*side + 12
                    if 0 < gap < edge-5:
                        shifts.add(gap)
                for gap in sorted(shifts):
                    if hi-lo >= 2*radius + gap:
                        yield offer(_xy(k, -sign, side), _xy(k, inside-sign*(radius+35),
                                    a+side*(radius+gap)), 550, 400)
                if hi-lo >= 550 and not system.get("cornerAngled"):
                    yield offer(_xy(k, -sign, 0), _xy(k, inside-sign*215, a+side*285), 550, 400)
            else:
                if hi-lo >= 900:
                    yield offer(_xy(k, -sign, 0), _xy(k, inside-sign*175, a+side*450), 900, 350)
                    # Slide the entire installation along the same verified wall,
                    # keeping the sleeve and outdoor frame aligned with the body.
                    if project.get('fullHeightCabinets') and not trial:
                        offsets={450,550,575,600,750,900,1050,1200,1500}
                        for shape,info in zones.get('heightObjects',[]):
                            if info.get('heightClass')!='tall':continue
                            face=shape.bounds[1-k+(2 if side>0 else 0)]
                            offset=round((face-a)*side,3)
                            if 0<offset<=hi-lo-900:
                                offsets.update([offset,offset+5,offset+10])
                        for delta in sorted(offsets):
                            if hi-lo<delta+900:continue
                            option,slot=offer(_xy(k,-sign,0),_xy(k,inside-sign*175,a+side*(450+delta)),900,350)
                            option['hole']=_xy(k,x,at+side*delta)
                            for vertex in slot['frame']:vertex[1-k]+=side*delta
                            yield option,slot
                if edge < 350:
                    for key, start, end in cuts:
                        if abs((end if side == 1 else start)-a) < .05:
                            yield offer(_xy(k, 0, side), _xy(k, inside-sign*465, a+side*175),
                                        900, 350, key)
                            compact=system.get("compactWallUnit")
                            if compact and compact.get('basis'):
                                width,depth=compact["widthMM"],compact["depthMM"]
                                gap=compact["sideGapMM"]
                                if not (width<900 and depth>edge and gap>0 and
                                        abs(width*350-depth*900)<.01):
                                    raise ValueError("紧凑机位与挂机模板长宽比或孔位不符")
                                choice,slot=offer(_xy(k,0,side),
                                    _xy(k,inside-sign*(width/2+gap),a+side*depth/2),
                                    width,depth,key)
                                # Tuck the frame against the jamb, away from the window
                                # caption. The pipe still has to end on its long edge.
                                if hi-lo<900:
                                    lateral=a+side*((hi-lo)-450)
                                    slot['frame']=ac.rotated_cabinet_rect(
                                        _xy(k,outside+sign*245,lateral),normal,900,320)
                                choice['compactWallMount']=True
                                yield choice,slot

def _bed_options(proposals, system, project, zones, cell, walls):
    """Keep the facade slot. Try the opposite solid face only for obstructed beds."""
    beds = ap.bed_zones(system) if system['kind'] == '挂' else []
    if not beds:
        yield from proposals
        return
    blocks = beds + [box(*r['bounds']) for r in system['reviewedRoles'].values()
                     if r['role'] == '床头柜' and r.get('bounds')]
    blocks += [g for g, r in zones.get('heightObjects', []) if r['heightClass'] == 'tall']
    seen = set()
    for c, slot in proposals:
        body = Polygon(c['body'])
        if c.get('mountWall') in walls and not c.get('compactWallMount'):
            # A partition can be split at a T junction. Keep every real host.
            host = walls[c['mountWall']]
            k = physical.axis(host)
            back = physical.face(host, k, body.centroid.coords[0])[0]
            extra = [h for h, w in walls.items() if h != c['mountWall'] and physical.axis(w)==k
                     and abs(physical.face(w,k,body.centroid.coords[0])[0]-back)<.01
                     and ac._wall_strip(w)[0].boundary.buffer(.05).intersection(body.boundary).length>1]
            if extra:
                c['mountContinuations'] = extra
        yield c, slot
        if c.get('mountWall') or not any(body.intersects(g) for g in beds):
            continue
        normal = c['normal']
        k = 0 if normal[0] else 1
        t = 1-k
        frame = Polygon(slot['frame']).bounds
        if (c['wall'], frame) in seen:
            continue
        seen.add((c['wall'], frame))
        radius = project['holes'][c['kd']]['diameterMM']/2
        for h, w in walls.items():
            if h == c['wall'] or physical.axis(w) != k:
                continue
            if LineString([w['wallStart'][:2],w['wallEnd'][:2]]).distance(cell.boundary) > .05:
                continue
            ends = sorted((w['wallStart'][t], w['wallEnd'][t]))
            if ends[1] <= frame[t] or ends[0] >= frame[t+2]:
                continue
            face = physical.face(w, k, c['hole'])[0]
            x = c['hole'][k]
            if (x-face)*normal[k] <= 350:
                continue
            corridor = box(*_xy(k, face, frame[t]), *_xy(k, x, frame[t+2]))
            if not cell.buffer(.1).covers(corridor):
                continue
            gaps = [(frame[t], frame[t+2])]
            for g in blocks:
                if not corridor.intersects(g):
                    continue
                a, b = g.bounds[t], g.bounds[t+2]
                gaps = [(u,v) for lo,hi in gaps for u,v in ((lo,min(hi,a)),(max(lo,b),hi))
                        if v-u > 2*radius]
            for lo, hi in gaps:
                at = (lo+hi)/2
                centre = _xy(k, face+normal[k]*175, at)
                yield dict(c, oppositeMount=h, air=normal, hole=_xy(k,x,at),
                           body=ac.rotated_cabinet_rect(centre,normal,900,350)), dict(slot)


def _size(system, cell, zones, model, project, record):
    if system.get("kind") != "挂" or not zones.get("ownAnchors"):
        return
    # A shared polygon with an independently served neighbour is not one load area.
    other = {r.get("handle") for s in project["systems"] if s is not system for r in s["rooms"]}
    if any(r["handle"] in other for r in zones["siblingAnchors"]):
        return
    labels = [r["name"] for r in zones["roomLabels"]]
    area = ac.compute_cell_net_area_m2(cell, list(_walls(model[0].values()).values()))
    count = len(zones["furnitureClusters"])
    issues = ac.evaluate_multifunction_ac_sizing(
        labels, count, area, system["kind"], system.get("recommendedKD"),
        override_basis=system.get("kindOverrideBasis") or system.get("kdOverrideBasis") or "")
    if issues:
        record["sizing"] = dict(labels=labels, netAreaM2=round(area, 3), clusters=count,
                                previous=system.get("recommendedKD"), recommendation="KD2")
        system.update(kind="柜", recommendedKD="KD2", cornerAngled=True)


def _intrudes(tree, shape):
    return any(tree.geometries[i].intersection(shape).area > .1
               for i in tree.query(shape, predicate="intersects"))


def _solve_room(work, rows, index, model, obstacles, reserved, depth, record):
    system = work["systems"][index]
    floor = ap.floor_of(system)
    cell, warning = ap.service_cell(system, model)
    if cell is None or warning:
        raise ValueError(warning or "空调缺少唯一围合")
    zones = ap.collect_room_furniture_and_zones(rows, floor, cell, system)
    for r in rows:
        if r['handle'] in work.get('fullHeightCabinets',[]) and r.get('bounds'):
            a,b=r['bounds']
            outline=box(*a[:2],*b[:2]).buffer(30,join_style=2)
            if outline.intersects(cell):
                zones.setdefault('heightObjects',[]).append((outline,dict(handle=r['handle'],heightClass='tall',member='X')))
    _size(system, cell, zones, model, work, record)
    walls = _walls(model[0].values())
    solids = STRtree([ac._wall_strip(r)[0] for r in walls.values()])
    record.update(walls=[], rejected={}, furniture=len(zones["furnitureSolids"]),
                  openings=len(zones["doorSwings"]), options=[])
    record['cabinetSections']=[d for _,d in zones.get('heightObjects',[]) if d.get('member')]
    rejects = Counter()
    slots = work["slots"]
    spans = _spans(cell, model, walls, work, record["walls"],system)
    proposals = _proposals(system, work, spans, zones, model[2])
    for seq, (choice, slot) in enumerate(_bed_options(proposals, system, work, zones, cell, walls)):
        if any(Polygon(slot["frame"]).intersects(Polygon(zone))
               for zone in work.get("porchForbiddenZones", ())):
            rejects["外机位进入门廊禁放区"] += 1
            continue
        key = f"auto-{index}-{seq}"
        if key in slots:
            raise ValueError("自动机位与本单已登记槽位重名 " + key)
        slots[key] = slot
        choice["slot"] = key
        system["candidates"].append(choice)

    for choice in system["candidates"]:
        # candidate() checks the KD start point. Final routing is done after allocation.
        if "leader" not in choice:
            choice["leader"] = [choice["hole"], ac.offset(choice["hole"], choice["normal"], 100)]
            choice["_provisional"] = True
    checks, feasible, _, _, _ = ac._evaluate_system_candidates(
        work, system, index, floor, slots, rows, model, obstacles, reserved, 1, minimum_clearance_mm(work))
    record["trials"] = checks["candidates"]
    for trial,choice in zip(record['trials'],system['candidates'],strict=True):
        trial.update(body=choice['body'],frame=slots[choice['slot']]['frame'],normal=choice['normal'])
    for d in checks["candidates"]:
        if d.get("reason"):
            rejects[d["reason"]] += 1
    accepted = []
    for opt in feasible:
        c = opt.choice
        body = Polygon(c["body"])
        ok, reason = ac._airflow_reaches_activity_zone(ac.center(body), ac.direction(c["air"]), system, zones)
        hits=[info['handle'] for shape,info in zones.get('heightObjects',[])
              if info['heightClass']=='tall' and shape.intersection(body).area>.01]
        if hits:
            reason='机身与通高柜冲突 '+','.join(hits)
            rejects[reason]+=1
            opt.detail.update(reason=reason,reasonCode='hanging-unit-tall-cabinet')
        elif not ok:
            rejects[reason] += 1
        elif _intrudes(solids, body) or _intrudes(solids, opt.frame):
            rejects["机身或外机与墙实体相交"] += 1
        else:
            record["options"].append(dict(slot=c["slot"], wall=c["wall"], hole=c["hole"],
                                          facade=opt.detail["facade"]))
            accepted.append(opt)
    record["rejected"] = dict(rejects)
    return accepted


def _automatic(s):
    return not (s.get("pendingNonThroughWall") or s.get("confirmed") or s.get("locked")
                or s.get("autoPlace") is False) and (not s.get("candidates") or s.get("autoPlace") is True)


def _ac(project, rows, depth, report, *, alignment=None, freeze=False):
    if not any(_automatic(s) for s in project.get("systems", ())):
        return
    if not project.get("useSection2NativeSymbols") or project.get("mmPerUnit", 1) != 1:
        raise ValueError("自动机位须核定毫米单位和第二部分设备模板")
    work = deepcopy(ac.project_from_basis(dict(indoorAC=project, constructionDepth=depth)))
    slots = work.setdefault("slots", {})
    ac._check_site_review_gates(work)
    reserved = [(name, floor_id(s), Polygon(s["frame"])) for name, s in slots.items() if s.get("reserved")]
    obstacles = outdoor_obstacles(rows, work)
    models = {}
    groups, missing = [], []
    old = {c["slot"] for s in project["systems"] if _automatic(s) for c in s.get("candidates", ())}
    for i, system in enumerate(work["systems"]):
        if system.get("pendingNonThroughWall"):
            continue
        floor = ap.floor_of(system)
        if floor not in models:
            models[floor] = ap.floor_model(rows, floor, work)
        record = dict(index=i, floor=floor, room=system["rooms"][0]["handle"])
        report.append(record)
        if _automatic(system):
            system.pop("automaticPlacementError", None)
            system.setdefault("candidates", [])
            options = _solve_room(work, rows, i, models[floor], obstacles, reserved, depth, record)
        else:
            record["fixed"] = True
            for c in system.get("candidates", ()):
                c.setdefault("leader", [c["hole"], ac.offset(c["hole"], c["normal"], 100)])
            _, options, _, _, _ = ac._evaluate_system_candidates(
                work, system, i, floor, slots, rows, models[floor], obstacles, reserved, 1,
                minimum_clearance_mm(work))
        trials = record.get("trials") or []
        if options:
            groups.append(options)
        elif (system.get('kind')=='挂' and project.get('rootSourceSHA256') and trials
              and (any('床头或床位保护区' in str(t.get('reason')) for t in trials)
                   or record.get('cabinetSections') and any(t.get('reasonCode')=='hanging-unit-tall-cabinet' for t in trials))
              and all(t.get('reason') for t in trials)):
            error=dict(room=record['room'],sourceSHA256=project['rootSourceSHA256'],
                       code='cabinet-and-opening',tried=len(trials),
                       reason='本房直穿候选与床位、柜体、洞口或送风等条件冲突。整组保留待核')
            record.update(error=error)
            project['systems'][i]=dict(system,candidates=[],automaticPlacementError=error)
        elif (system.get("kind") == "柜" and project.get("rootSourceSHA256") and trials
              and (all(t.get("reasonCode") in {"furniture-or-door", "service-zone"} for t in trials)
                   or any('接管穿过通高柜' in str(t.get('reason','')) for t in trials))):
            reason = "核过的本房直穿位置均与家具、开启范围或相邻服务区冲突，机组及孔未画，需核实管路"
            error = dict(room=record["room"], sourceSHA256=project["rootSourceSHA256"],
                         reason=reason, tried=len(trials))
            record.update(error=error)
            project["systems"][i] = dict(system, candidates=[], automaticPlacementError=error)
        else:
            missing.append(record["room"] + " " + str(record.get("rejected", {})))
    if missing:
        raise ValueError("无核定成套直穿机位，须核对 " + ", ".join(missing))
    gap = minimum_clearance_mm(work)
    chosen = ap.allocate(groups, 1, gap) if groups else []
    if chosen and alignment is not None:
        from ac_vertical import align
        chosen = align(chosen, groups, work, 1, gap, alignment, report, freeze=freeze)
    for opt in chosen:
        i = opt.system
        if not _automatic(project["systems"][i]):
            continue
        choice = opt.choice
        if choice.pop("_provisional", False):
            choice.pop("leader")
        project.setdefault("slots", {})[opt.slot] = slots[opt.slot]
        project["systems"][i] = dict(work["systems"][i], candidates=[choice])
        next(r for r in report if r["index"] == i)["selected"] = opt.slot
    kept = {c["slot"] for s in project["systems"] for c in s.get("candidates", ())}
    for key in old - kept:
        slot = project["slots"][key]
        if not any(slot.get(k) for k in ("reserved", "host", "reuseBlock", "confirmed", "locked")):
            del project["slots"][key]


def _fixture(row):
    # A pair of open counter lines is not a solid rectangle across the whole kitchen.
    parts = [g for g in (row.get("geometry") or {}).get("children", ())
             if g.get("visibleForPlot") is not False]
    if parts and all(g.get("type") == "AcDbLine" and g.get("a") and g.get("b") for g in parts):
        lines = [LineString([g["a"][:2], g["b"][:2]]) for g in parts]
        geom = unary_union(lines + list(polygonize(lines)))
        if all(abs(a-b)<.1 for a, b in zip(geom.bounds, [v for p in row["bounds"] for v in p[:2]])):
            return geom.buffer(.05)
    return ap._entity_geometry_for_furniture(row) or box(*row["bounds"][0][:2], *row["bounds"][1][:2])


def _heater(rows, depth, evidence, heater):
    """One confirmed kitchen, one heater, one PD2. Never relocate the stove or PD3."""
    local, spec = physical._storey_context(rows, heater)
    walls = _walls(local)
    host = walls.get(spec.get("wallHandle"))
    regions = [r for r in evidence.get("holeRegions", ())
               if floor_id(r) == floor_id(spec) and r.get("kind") == "kitchen" and r.get("polygon")
               and (r.get("expected") or {}).get("PD2") == 1
               and spec.get("wallHandle") in (r.get("hostWallsByCode") or {}).get("PD2", ())
               and (not spec.get("kitchenId") or spec["kitchenId"] == r.get("id"))]
    if len(regions) != 1 or not host or not spec.get("boxSizeMM"):
        raise ValueError("热水器自动排位须有本层唯一厨房、PD2 宿主墙和实测外框")
    region = regions[0]
    kitchen = Polygon(region["polygon"])
    holes = depth["kitchenBathHoles"]
    matched = [h for h in holes if h.get("code") == "PD2" and not h.get("pending")
               and floor_id(h) == floor_id(spec)
               and (not h.get("wallHandle") or h["wallHandle"] == host["handle"])
               and (not h.get("kitchenId") or h["kitchenId"] == region["id"])
               and (kitchen.covers(Point(h["point"])) if h.get("point") else h.get("kitchenId") == region["id"])]
    if len(matched) != 1:
        raise ValueError("热水器未能唯一匹配本厨房 PD2")
    hole = matched[0]
    if any(hole.get(k) for k in ("confirmed", "locked", "leader", "labelAt")):
        raise ValueError("已采用的 PD2 或引注不得自动移位")
    k = physical.axis(host)
    t = 1-k
    seed = list(kitchen.representative_point().coords[0])
    options = []
    if spec.get("center") and hole.get("point"):
        options.append((spec, hole["point"]))
    x = host["wallStart"][k]
    dims = spec["boxSizeMM"]
    for adj in walls.values():
        if (physical.axis(adj) != t or adj["handle"] not in region.get("sourceHandles", ())
                or not physical.on_segment(adj, k, x)
                or not physical.on_segment(host, t, adj["wallStart"][t])):
            continue
        edge, side = physical.face(adj, t, seed)
        pipe = _xy(k, x, edge + side * max(dims) / 2)
        options.append((dict(spec, center=seed, cornerWallHandle=adj["handle"]), pipe))

    openings = [line for r in local for line in ap.opening_spans(r)]
    stoves = list(stove_obstacles(local, holes))
    fixtures = [r for r in local if r.get("bounds") and r.get("type") == "AcDbBlockReference"
                and r.get("layer") in ("A-家具", "A-洁具、厨具")]
    rejected = []
    for loc, pipe in options:
        try:
            target = physical.corner(local, loc, dims, [dict(hole, point=pipe, _kitchen=kitchen)])
            shape = physical._footprint(target)
            physical._check_stoves(shape, stoves)
            for r in fixtures:
                if shape.intersection(_fixture(r)).area > .1:
                    raise ValueError("设备与固定家具或厨具占位冲突 " + r["handle"])
            if any(shape.distance(o) < .05 or Point(pipe).distance(o) < 60 for o in openings):
                raise ValueError("热水器或孔遇门窗洞口")
            if not kitchen.covers(Point(pipe)):
                raise ValueError("PD2 越出本厨房")
        except ValueError as exc:
            rejected.append(dict(at=pipe, reason=str(exc)))
            continue
        previous = hole.get("point")
        hole.update(point=pipe, rotation=pi/2 if k == 0 else 0)
        heater.update(center=target["center"], cornerWallHandle=target["cornerWallHandle"])
        return dict(kitchen=region["id"], host=host["handle"], corner=target["cornerWallHandle"],
                    originalPD2=previous, point=pipe, footprint=list(shape.bounds), rejected=rejected,
                    stoves=[h for h, g in stoves if g.intersects(kitchen)])
    raise ValueError(f"{region['id']} 没有可用的热水器与 PD2 墙角组合 {rejected}")


def place_equipment(plan, basis, rows, evidence, derived, *, freeze=False):
    depth = basis["constructionDepth"]
    project = basis.get("indoorAC") or {}
    for system in project.get("systems", ()):
        system.pop("automaticPlacementError", None)
    heaters = [h for h in depth.get("waterHeaters", ()) if not h.get("locked") and not h.get("confirmed")
               and (h.get("autoPlace") is True or (not h.get("center") and h.get("autoPlace") is not False))]
    if not heaters and not any(_automatic(s) for s in project.get("systems", ())):
        return
    projected=derived.get("jambProjection",[])
    unverified=any((set(u)-{'handle','height','winSill','doorSill'} and
                    (not u.get('width') or u['handle'] not in projected or
                     set(u)-{'handle','width','height','anchor','hostWallHandle','minJambMM'}))
                   for u in plan.get("openingUpdates",[]))
    if ((plan.get("openingMoves") and not derived.get("projectedDoors") and not projected)
            or unverified or any(plan.get(k) for k in ("openingAdds", "openingDeletes"))):
        raise ValueError("机位排布须以调整后的门窗洞口实测结果为准")
    local = list(_project_rows(plan, rows))
    report = dict(systems=[], heaters=[])
    for heater in heaters:
        report["heaters"].append(_heater(local, depth, evidence, heater))
    _ac(project, local, depth, report["systems"], alignment=report, freeze=freeze)
    if "verticalAlignment" in report:
        basis["outdoorAlignment"] = report["verticalAlignment"]
    for entry in report["systems"]:
        if entry.get("error"):
            derived["pending"].append(entry["room"] + " " + entry["error"]["reason"])
    derived["equipment"] = report
