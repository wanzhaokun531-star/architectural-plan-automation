"""Independently compare wall-based positioning with native TDbWall baselines."""
import math


TOL_MM = 0.01


def _number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _point(value):
    if isinstance(value, (tuple, list)) and len(value) >= 2 and all(_number(x) for x in value[:2]):
        return tuple(value[:2])
    return None


def _ends(row):
    pair = (row.get("wallStart"), row.get("wallEnd"))
    if not all(_point(p) for p in pair):
        pair = (row.get("grips") or [])[:2]
    if len(pair) == 2 and all(_point(p) for p in pair):
        a, b = map(_point, pair)
        if math.dist(a, b) > TOL_MM:
            return a, b
    return None


def _normal(a, b):
    length = math.dist(a, b)
    return (a[1] - b[1]) / length, (b[0] - a[0]) / length


def _offset(point, origin, normal):
    return sum((v - base) * n for v, base, n in zip(point, origin, normal))


def _widths(row, ends):
    left, right = row.get("wallLeft"), row.get("wallRight")
    if all(_number(n) and n >= 0 for n in (left, right)) and left + right > 0:
        return left, right, "native"
    # Orthogonal strip extents may suggest a wall for intake. Never infer the
    # thickness of an oblique wall by projecting its axis-aligned bounding box.
    box = row.get("bounds") or []
    if ends and len(box) == 2 and all(_point(p) for p in box):
        a, b = ends
        normal = _normal(a, b)
        if a[0] == b[0] or a[1] == b[1]:
            limits = sorted(_offset(_point(p), a, normal) for p in box)
            if limits[0] <= TOL_MM and limits[1] >= -TOL_MM and limits[1] - limits[0] > TOL_MM:
                return max(0, limits[1]), max(0, -limits[0]), "orthogonal-bounds"
    return None, None, "unreadable"


def _rows(rows):
    if isinstance(rows, dict):
        return rows.get("objects", []) if "objects" in rows else rows.values()
    return rows or ()


def intake_hints(source_rows):
    """Inventory all asymmetric or unresolved source walls. No wall role is inferred."""
    hints = []
    for row in _rows(source_rows):
        if row.get("type") != "TDbWall":
            continue
        ends = _ends(row)
        left, right, method = _widths(row, ends)
        if left is not None and abs(left-right) <= TOL_MM and ends:
            continue
        hints.append(dict(wallHandle=row.get("handle"), sourceStart=ends[0] if ends else None,
                          sourceEnd=ends[1] if ends else None, leftMM=left, rightMM=right,
                          evidence=method, axisRole="to-determine"))
    return hints


def _mapped(point, transform):
    if transform is None:
        return point
    if not isinstance(transform, list) or len(transform) != 6 or not all(_number(v) for v in transform):
        raise ValueError("楼层配准须提供六个二维刚体变换参数")
    a, b, c, d, tx, ty = transform
    if (abs(math.hypot(a, c)-1) > 1e-8 or abs(math.hypot(b, d)-1) > 1e-8 or
            abs(a*b+c*d) > 1e-8):
        raise ValueError("楼层配准须为保持毫米实际长度的刚体变换")
    return a*point[0]+b*point[1]+tx, c*point[0]+d*point[1]+ty


def _points_for(row, kind, ref):
    """Fetch actual native positioning points; text/circle centres can be staggered."""
    if kind == "axisLineHandles" and row.get("type") == "AcDbLine" and row.get("layer") == "A-DOTE":
        points = list(map(_point, row.get("vertices", [])))
        if len(points) == 2 and all(points) and math.dist(*points) > TOL_MM:
            return points
    if kind == "labelHandles" and row.get("type") == "TDbAxisLabelSet":
        # First public grip is the attachment to the logical axis. A28 allows the circle to move.
        grips = row.get("grips") or []
        i = ref.get("anchorGrip", 0)
        if type(i) is int and 0 <= i < len(grips) and _point(grips[i]):
            return [_point(grips[i])]
    if kind == "stationRefs" and row.get("type") == "TDbDimension2":
        grips = row.get("grips") or []
        segments = len(row.get("dimensionValues") or [])
        i = ref.get("index")
        if (type(i) is int and segments >= 1 and 0 <= i <= segments and
                len(grips) in (2*segments+3, 2*segments+6) and _point(grips[2+i])):
            return [_point(grips[2+i])]
    raise ValueError("复核引用的对象类型、定位夹点或原生尺寸测站不可读")


def _coincident_lines(lines, ends, normal, left, right):
    """A parallel axis running within the wall strip needs a documented relation."""
    direction = (normal[1], -normal[0])
    length = math.dist(*ends)
    for row in lines:
        points = [_point(v) for v in row.get("vertices", ())]
        if len(points) != 2 or not all(points):
            continue
        u, v = [_offset(p, ends[0], normal) for p in points]
        if abs(u-v) > TOL_MM or not -right-TOL_MM <= u <= left+TOL_MM:
            continue
        lo, hi = sorted(_offset(p, ends[0], direction) for p in points)
        if min(length, hi)-max(0, lo) > TOL_MM:
            yield row["handle"]


def _reference_key(ref, kind):
    if isinstance(ref,dict):
        return str(ref.get("handle") or "").upper(), ref.get("index" if kind == "stationRefs" else "anchorGrip",0)
    return str(ref).upper(), 0


def _native_attachments(model):
    """Index actual native attachment/measurement grips by drawing coordinate (mm)."""
    index = {}
    for handle, row in model.items():
        grips = row.get("grips") or []
        if row.get("type") == "TDbAxisLabelSet":
            kind, coords = "labelHandles", grips[:1]
        elif row.get("type") == "TDbDimension2":
            n = len(row.get("dimensionValues") or [])
            if not n or len(grips) not in (2*n+3, 2*n+6):
                continue
            kind, coords = "stationRefs", grips[2:3+n]
        else:
            continue
        for i, point in enumerate(coords):
            p = _point(point)
            if p:
                cell = tuple(math.floor(v) for v in p)
                index.setdefault(cell, []).append((kind,handle,i,p))
    return index


def _check_observed_bindings(fact, wall, model, attachments, assigned, issue):
    """Check the reverse link as well: attachments on a physical axis end cannot be dropped by the registry."""
    declared = {}
    for kind in ("axisLineHandles","labelHandles","stationRefs"):
        refs = [_reference_key(ref,kind) for ref in fact[kind]]
        if len(set(refs)) != len(refs):
            issue("coverage",wall,"轴线、轴号或尺寸测站有重复登记",role=kind)
        declared[kind] = set(refs)
    missing = set()
    for handle, _ in declared["axisLineHandles"]:
        row = model.get(handle,{})
        try:
            endpoints = _points_for(row,"axisLineHandles",{})
        except ValueError:
            continue  # The explicit-reference check reports the unreadable line.
        for p in endpoints:
            x, y = [math.floor(v) for v in p]
            for dx in (-1,0,1):
                for dy in (-1,0,1):
                    for kind,h,i,observed in attachments.get((x+dx,y+dy),()):
                        if math.dist(p,observed) > TOL_MM or (h,i) in declared[kind]:
                            continue
                        if any(math.dist(p,other) <= TOL_MM for other in assigned.get((kind,h,i),())):
                            continue  # Distinct valid storey/member owned by another axis at this coordinate.
                        if kind == "stationRefs":
                            chain = model[h]["grips"]
                            direction = _normal(*endpoints)
                            if abs(_offset(chain[0],chain[1],direction)) <= TOL_MM:
                                continue  # A parallel chain sharing a corner has a different measurement role.
                        missing.add((kind,h,i))
    for kind,h,i in sorted(missing):
        issue("coverage",wall,"实际轴线端点连接的轴号或尺寸测站未登记",
              role=kind,related=h,gripIndex=i)


def _control_offset(control, source, start, normal):
    """Use only an independently bound source control or signed confirmed design offset."""
    if not isinstance(control, dict) or not str(control.get("evidenceRef") or "").strip():
        raise ValueError("独立控制轴缺少项目采用依据")
    if control.get("type") == "confirmed-offset":
        offset = control.get("signedLeftMM")
        if not _number(offset):
            raise ValueError("项目确认的偏距须以本层墙走向左法线带正负号登记")
        return offset
    row = source.get(str(control.get("sourceHandle") or "").upper(), {})
    if control.get("type") == "column-centre" and row.get("type") == "TDbColumn":
        center = _point(row.get("columnCenter"))
        grips = row.get("grips") or []
        if not center and grips:
            center = _point(grips[0])
        bounds = row.get("bounds") or []
        if not center or len(bounds) != 2 or not all(_point(p) for p in bounds):
            raise ValueError("独立柱轴须核实源柱原生中心点")
        mid = tuple((bounds[0][k]+bounds[1][k])/2 for k in (0,1))
        if math.dist(mid, center) > TOL_MM:
            raise ValueError("源柱公开中心点与截面范围不一致，须单列核实")
        return _offset(_mapped(center, control.get("toModel")), start, normal)
    if control.get("type") == "registered-wall" and row.get("type") == "TDbWall":
        points = _ends(row)
    elif control.get("type") == "source-axis" and row.get("type") == "AcDbLine":
        geo = row.get("geometry") or {}
        points = row.get("vertices") or (geo.get("a"), geo.get("b"))
    else:
        raise ValueError("依法采用的其他楼层定位墙或源设计轴须可回查源对象")
    if not points or len(points) != 2 or not all(_point(p) for p in points):
        raise ValueError("独立控制轴缺少可量取端点")
    mapped = [_mapped(_point(p), control.get("toModel")) for p in points]
    if math.dist(*mapped) <= TOL_MM:
        raise ValueError("独立控制轴控制区段退化")
    offsets = [_offset(p, start, normal) for p in mapped]
    if abs(offsets[0]-offsets[1]) > TOL_MM:
        raise ValueError("独立控制轴与本层墙走向不平行，需核实配准及服务关系")
    return offsets[0]


def _registration(record, model, excluded):
    if not isinstance(record, dict) or not record.get("evidenceRef") or "toCommon" not in record:
        raise ValueError("跨层轴缺独立配准依据及楼层刚体变换")
    transform = record["toCommon"]
    actual = {}
    for ref in record.get("anchors", []):
        key = str(ref.get("id") or "")
        handle = str(ref.get("handle") or "").upper()
        wall = model.get(handle, {})
        ends = _ends(wall)
        expected = _point(ref.get("common"))
        end = ref.get("end")
        if (handle in excluded or not key or key in actual or wall.get("type") != "TDbWall" or
                not ends or end not in ("start", "end") or not expected):
            raise ValueError("配准控制点须引用独立墙体的实测端点及共同坐标")
        actual[key] = _mapped(ends[end == "end"], transform)
        if math.dist(expected, actual[key]) > 1.0:
            raise ValueError("楼层独立控制点配准残差超过1 mm")
    if len(actual) < 2 or max(math.dist(p,q) for p in actual.values() for q in actual.values()) < 1.0:
        raise ValueError("跨层配准须具备两个可分辨的共同控制点")
    if transform is None:
        raise ValueError("模型坐标一致时也须登记单位刚体变换")
    if transform[0]*transform[3]-transform[1]*transform[2] < 0:
        a = next(iter(actual.values()))
        if not any(abs((p[0]-a[0])*(q[1]-a[1])-(p[1]-a[1])*(q[0]-a[0])) > 1.0
                   for p in actual.values() for q in actual.values()):
            raise ValueError("镜像楼层须有第三个非共线控制点")
    return transform, actual


def _cross_storey(evidence, registry, model, issue):
    groups = evidence.get("offsetWallAxisGroups", [])
    storeys = evidence.get("offsetAxisStoreys", {})
    if not isinstance(groups, list) or not isinstance(storeys, dict):
        issue("coverage", "offsetWallAxisGroups", "跨层共轴及配准登记格式无效")
        return
    checked = set()
    for group in groups:
        key = str(group.get("id") or "") if isinstance(group, dict) else ""
        try:
            if not key or key in checked or not group.get("evidenceRef"):
                raise ValueError("跨层共轴身份重复或依据缺失")
            checked.add(key)
            members = group.get("members") or []
            if not isinstance(members, list) or len(members) < 2:
                raise ValueError("共轴组至少须登记两个楼层的墙与轴")
            seen = set()
            prior_points = None
            reference = None
            for member in members:
                floor = str(member.get("storey") or "")
                h = str(member.get("wallHandle") or "").upper()
                wall = registry.get(h, {})
                if (floor in seen or not floor or group["id"] != wall.get("commonAxis") or
                        wall.get("use") not in ("wall-axis","independent")):
                    raise ValueError("跨层共轴组成员与逐墙用途、登记轴身份或楼层不一致")
                seen.add(floor)
                if group.get("number") is not None:
                    for ref in wall.get("labelHandles", []):
                        handle = str(ref["handle"] if isinstance(ref, dict) else ref).upper()
                        labels = [str(p.get("value")) for p in model.get(handle, {}).get("parts", [])
                                  if p.get("kind") == "text"]
                        if str(group["number"]) not in labels:
                            issue("cross-storey", h, "跨层共轴应有编号与重开轴号不一致", related=handle, group=key)
                transform, anchors = _registration(storeys.get(floor), model, {str(wall.get("modelWallHandle") or h).upper()})
                if prior_points is None:
                    prior_points = anchors
                else:
                    shared = sorted(prior_points.keys() & anchors.keys())
                    if (len(shared) < 2 or
                            max(math.dist(prior_points[i], prior_points[j]) for i in shared for j in shared) < 1.0 or
                            any(math.dist(prior_points[i], anchors[i]) > 1.0 for i in shared)):
                        raise ValueError("跨层成员缺可对照的同组共用控制点或实测配准残差超限")
                lines = wall.get("axisLineHandles") or []
                if not lines:
                    raise ValueError("共轴组缺实际独立轴线")
                for line in lines:
                    lh = str(line["handle"] if isinstance(line, dict) else line).upper()
                    pts = _points_for(model.get(lh, {}), "axisLineHandles", {})
                    a, b = [_mapped(p, transform) for p in pts]
                    if reference is None:
                        reference = a, _normal(a, b)
                    residual = max(abs(_offset(p, *reference)) for p in (a, b))
                    if residual > TOL_MM:
                        issue("cross-storey", h, f"已配准共轴组 {key} 的实际轴线相差 {residual:.2f} mm",
                              related=lh, group=key, deviationMM=round(residual,4))
            if {h for h,v in registry.items() if v.get("commonAxis")==key} != {
                    str(m.get("wallHandle") or "").upper() for m in members}:
                raise ValueError("逐墙声明的共轴组成员存在遗漏")
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            issue("coverage", key, str(exc))
    for handle, wall in registry.items():
        if wall.get("commonAxis") and wall["commonAxis"] not in checked:
            issue("coverage", handle, "逐墙登记的跨层逻辑轴没有对应的配准应有表")


def _resolve_geometry(fact, model):
    """Resolve a frozen physical reference without trusting transient new DWG handles."""
    result = dict(fact)
    for field in ('axisLineHandles', 'labelHandles', 'stationRefs'):
        if not isinstance(fact.get(field), list):
            continue
        refs = []
        for item in fact[field]:
            if not isinstance(item, dict) or 'geometryXY' not in item:
                refs.append(item)
                continue
            target = item['geometryXY']
            if (not isinstance(target, list) or len(target) < 2 or
                    not all(_point(x) for x in target) or 'handle' in item):
                raise ValueError('轴线定位凭据须指定完整几何，不能同时指定成图句柄')
            matches = []
            for h, row in model.items():
                if row.get('visibleForPlot') is False:
                    continue
                if field == 'axisLineHandles':
                    if row.get('type') != 'AcDbLine' or row.get('layer') != 'A-DOTE':
                        continue
                    actual = row.get('vertices') or []
                elif field == 'stationRefs':
                    if row.get('type') != 'TDbDimension2':
                        continue
                    actual = (row.get('grips') or [])[:3+len(row.get('dimensionValues') or [])]
                else:
                    if row.get('type') != 'TDbAxisLabelSet':
                        continue
                    actual = (row.get('grips') or [])[:2]
                if len(actual) != len(target) or not all(_point(x) for x in actual):
                    continue
                candidates = [actual, actual[::-1]] if field == 'axisLineHandles' else [actual]
                if any(all(math.dist(_point(a), _point(b)) <= TOL_MM for a,b in zip(seq,target))
                       for seq in candidates):
                    matches.append(h)
            if len(matches) != 1:
                raise ValueError(f'{field} 实际匹配 {len(matches)} 个对象，不能唯一定位')
            refs.append(dict(item, handle=matches[0]))
        result[field] = refs
    return result


def check(source_rows, model_rows, evidence):
    """Check every source wall using native model readback and frozen source-to-axis relations."""
    source = {str(r.get("handle")).upper(): r for r in _rows(source_rows)}
    model = {str(r.get("handle")).upper(): r for r in _rows(model_rows)}
    lines = [r for r in model.values() if r.get("layer") == "A-DOTE" and r.get("type") == "AcDbLine"]
    facts = (evidence or {}).get("offsetWallAxes", [])
    issues = []

    def issue(kind, handle, message, **data):
        issues.append(dict(check="p0-offset-wall-"+kind, object=str(handle), detail=message, **data))

    registry = {}
    if not isinstance(facts, list):
        issue("coverage", "offsetWallAxes", "偏墙应有表格式无效")
        facts = []
    for fact in facts:
        if not isinstance(fact, dict):
            issue("coverage", "offsetWallAxes", "偏墙登记项应为对象")
            continue
        key = str(fact.get("wallHandle") or "").upper()
        if key in registry or source.get(key, {}).get("type") != "TDbWall":
            issue("coverage", key, "偏墙应有表源墙引用重复或无法回查")
        try:
            registry[key] = _resolve_geometry(fact, model)
        except ValueError as exc:
            issue("binding", key, str(exc))
    owners = {}
    assigned = {}
    for h,record in registry.items():
        if record.get("use") in ("wall-axis","independent"):
            ends = []
            for ref in record.get("axisLineHandles") or []:
                line = _reference_key(ref,"axisLineHandles")[0]
                owners.setdefault(line,set()).add(h)
                ends.extend(p for v in model.get(line,{}).get("vertices",()) if (p:=_point(v)))
            for kind in ("labelHandles","stationRefs"):
                for ref in record.get(kind) or []:
                    assigned.setdefault((kind,*_reference_key(ref,kind)),[]).extend(ends)
    for h, row in model.items():
        if row.get("type") != "TDbWall":
            continue
        ends = _ends(row)
        left, right = row.get("wallLeft"), row.get("wallRight")
        if ends and _number(left) and _number(right) and abs(left - right) <= TOL_MM:
            for lh in _coincident_lines(lines, ends, _normal(*ends), left, right):
                owners.setdefault(str(lh).upper(), set()).add(h)
    line_pts_by_h = {
        str(row.get("handle") or "").upper(): [_point(v) for v in row.get("vertices", ())]
        for row in lines if row.get("handle") and len(row.get("vertices") or ()) == 2
    }
    label_rows = [
        (g0, [str(p.get("value")).strip() for p in row.get("parts", ()) if p.get("kind") == "text" and p.get("value")])
        for row in model.values()
        if row.get("type") == "TDbAxisLabelSet" and (g0 := _point((row.get("grips") or [None])[0]))
    ]
    main_grid_labels = set()
    for lh in list(owners.keys()):
        pts = line_pts_by_h.get(lh)
        if not pts or not all(pts):
            continue
        for g0, vals in label_rows:
            if any(math.dist(g0, ep) <= TOL_MM for ep in pts):
                main_grid_labels.update(vals)
    if main_grid_labels:
        for lh, pts in line_pts_by_h.items():
            if lh in owners or not all(pts):
                continue
            for g0, vals in label_rows:
                if any(math.dist(g0, ep) <= TOL_MM for ep in pts):
                    matched = [v for v in vals if v in main_grid_labels]
                    if matched:
                        owners.setdefault(lh, set()).add("GRID:" + matched[0])
    attachments = _native_attachments(model)

    for h, row in source.items():
        if row.get("type") != "TDbWall":
            continue
        fact = registry.get(h, {})
        src_ends = _ends(row)
        sl, sr, method = _widths(row, src_ends)
        final = model.get(str(fact.get("modelWallHandle") or h).upper(), {})
        ends = _ends(final)
        left, right = final.get("wallLeft"), final.get("wallRight")
        native = (final.get("type") == "TDbWall" and ends and
                  all(_number(v) and v >= 0 for v in (left, right)) and left+right > 0)
        original_offset = sl is not None and abs(sl-sr) > TOL_MM
        if not fact and not original_offset and sl is not None and native and abs(left-right) <= TOL_MM:
            continue
        if not native or not src_ends:
            issue("coverage", h, "缺独立重开墙起终点、原生左右宽或源墙定位线")
            continue
        if not original_offset and not fact and abs(left-right) <= TOL_MM:
            continue
        aligned = list(_coincident_lines(lines, ends, _normal(*ends), left, right))
        if not fact:
            issue("coverage", h, "偏墙缺轴用途和应有对象清单，无法证明覆盖",
                  leftMM=left, rightMM=right, candidateLines=aligned)
            continue
        try:
            transform = fact.get("sourceToModel")
            mapped = [_mapped(p, transform) for p in src_ends]
            reverse = math.dist(mapped[0], ends[1]) <= TOL_MM and math.dist(mapped[1], ends[0]) <= TOL_MM
            if not reverse and any(math.dist(p, q) > TOL_MM for p, q in zip(mapped, ends)):
                raise ValueError("源墙基线与重开墙起终点无法按登记变换对应")
            mirrored = bool(transform and transform[0]*transform[3]-transform[1]*transform[2] < 0)
            if method == "native":
                wl, wr = (sr, sl) if reverse != mirrored else (sl, sr)
                if max(abs(wl-left), abs(wr-right)) > TOL_MM:
                    raise ValueError("源墙与重开墙的原生左右宽不一致")
            use = fact.get("use")
            if use not in ("no-axis", "wall-axis", "independent") or not str(fact.get("basis") or "").strip():
                raise ValueError("偏墙须登记是否服务该轴及可追溯的源依据")
            normal = _normal(*ends)
            target = _control_offset(fact.get("control"), source, ends[0], normal) if use == "independent" else 0.0
            if use == "no-axis":
                if any(fact.get(k) for k in ("axisLineHandles","labelHandles","stationRefs")):
                    raise ValueError("无定位用途的登记与已关联的轴线、轴号或尺寸测站相矛盾")
                unassigned = [handle for handle in aligned if not owners.get(handle.upper())]
                if unassigned:
                    raise ValueError("墙厚内存在平行轴线，须逐一明确有效区段及独立控制依据：" + ", ".join(unassigned))
                continue
            for k in ("axisLineHandles", "labelHandles", "stationRefs"):
                if not isinstance(fact.get(k), list):
                    raise ValueError("偏墙须逐项声明应有独立轴线、分侧轴号和尺寸测站")
            if not fact["axisLineHandles"]:
                raise ValueError("承担定位的墙缺少应有的独立轴线")
            if not fact.get("commonAxis") and not str(fact.get("singleStoreyReason") or "").strip():
                raise ValueError("须声明跨层同轴组，或给出本层独立定位依据")
            if not fact["labelHandles"] and not str(fact.get("labelOmission") or "").strip():
                raise ValueError("无号或隐圈轴须登记分侧显隐依据")
            if not fact["stationRefs"] and not str(fact.get("stationOmission") or "").strip():
                raise ValueError("本侧无有效定位测站时须登记测站用途依据")
            unassigned = [handle for handle in aligned if not owners.get(handle.upper())]
            if unassigned:
                issue("coverage",h,"墙厚内的实际平行轴线缺服务构件登记",candidateLines=unassigned)
            _check_observed_bindings(fact,h,model,attachments,assigned,issue)
            for k, label in (("axisLineHandles", "轴线"), ("labelHandles", "轴号引线"), ("stationRefs", "尺寸测站")):
                for ref in fact[k]:
                    ref = ref if isinstance(ref, dict) else {"handle": ref}
                    key = str(ref.get("handle") or "").upper()
                    try:
                        points = _points_for(model.get(key, {}), k, ref)
                    except ValueError as exc:
                        issue("binding", h, str(exc), related=key, role=label)
                        continue
                    residuals = [_offset(p, ends[0], normal)-target for p in points]
                    actual = max(residuals, key=abs)
                    if abs(actual) > TOL_MM:
                        issue("position", h, f"{label}与采用定位线相差 {abs(actual):.2f} mm",
                              related=key, role=label, signedLeftErrorMM=round(actual, 4))
        except ValueError as exc:
            issue("coverage", h, str(exc))
    _cross_storey(evidence or {}, registry, model, issue)
    return issues
