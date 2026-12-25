"""Common plan checks. Coordinates are world XY drawing units."""

from math import acos, atan, atan2, ceil, cos, dist, isfinite, pi, remainder, sin
from pathlib import Path


from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union


def _children(node):
    for child in node.get("children") or ():
        yield child
        yield from _children(child)


def _arc_points(center, radius, angle, sweep):
    # Bound the sagitta to 0.01 model mm, below the 0.05 mm placement tolerance.
    if not all(isfinite(v) for v in (*center, radius, angle, sweep)) or not (
        0 < radius and 0 < abs(sweep) <= 2 * pi
    ):
        raise ValueError("圆弧参数无效")
    step = 2 * acos(max(0, 1 - 0.01 / radius))
    if not step or abs(sweep) > 65536 * step:
        raise ValueError("曲线无法在容差内展开")
    count = max(8, ceil(abs(sweep) / step))
    return [
        (center[0] + radius * cos(t), center[1] + radius * sin(t))
        for t in (angle + sweep * i / count for i in range(count + 1))
    ]


def _outline(node):
    """Return world vertices and whether an open edge needs proof of enclosure."""
    kind = node.get("type")
    if kind in ("AcDbCircle", "AcDbArc"):
        center = node["center"][:2]
        if kind == "AcDbCircle":
            return _arc_points(center, node["radius"], 0, 2 * pi)[:-1], True, True
        a, b = node["a"][:2], node["b"][:2]
        pts = _arc_points(center, node["radius"], atan2(a[1] - center[1], a[0] - center[0]), node["sweep"])
        if dist(pts[0], a) > 0.01 or dist(pts[-1], b) > 0.01:
            raise ValueError("圆弧端点与半径或方向不符")
        pts[0], pts[-1] = a, b
        return pts, False, True
    if node.get("a") and node.get("b"):
        return [node["a"][:2], node["b"][:2]], False, False
    pts = [p[:2] for p in node.get("vertices") or ()]
    closed = bool(node.get("closed"))
    bulges = node.get("bulges")
    if bulges is None:
        return pts, closed, False
    if len(bulges) != len(pts) or not all(isfinite(v) for v in bulges):
        raise ValueError("多段线凸度记录不完整")
    out = []
    for i, a in enumerate(pts):
        out.append(a)
        f = bulges[i]
        if not f or (not closed and i == len(pts) - 1):
            continue
        b = pts[(i + 1) % len(pts)]
        k = (1 - f * f) / (4 * f)
        cx = (a[0] + b[0]) / 2 - k * (b[1] - a[1])
        cy = (a[1] + b[1]) / 2 + k * (b[0] - a[0])
        out.extend(_arc_points((cx, cy), dist(a, (cx, cy)), atan2(a[1] - cy, a[0] - cx), 4 * atan(f))[1:-1])
    return out, closed, any(bulges)


def _profiles(node):
    if node.get("incomplete") or node.get("type") in ("AcDbSpline", "AcDbEllipse"):
        raise ValueError("构件曲线或截面不完整")
    edges, curves = [], []
    for part in node.get("children") or ():
        if part.get("children") is not None or (
            part.get("type") in ("TDbColumn", "AcDbBlockReference") and not part.get("vertices")
        ):
            if part.get("explodeStatus") or part.get("incomplete"):
                raise ValueError("嵌套构件未完整展开")
            yield from _profiles(part)
            continue
        if part.get("incomplete") or part.get("type") in ("AcDbSpline", "AcDbEllipse"):
            raise ValueError("构件曲线未展开")
        pts, closed, curved = _outline(part)
        if closed:
            from shapely import remove_repeated_points

            shape = remove_repeated_points(Polygon(pts), tolerance=1e-6)
            if not shape.is_valid or shape.area <= 0:
                raise ValueError("闭合构件轮廓无效")
            yield shape
        elif len(pts) >= 2:
            edge = LineString(pts)
            edges.append(edge)
            if curved:
                curves.append(edge)
    if edges:
        faces = list(polygonize(unary_union(edges)))
        if curves:
            boundaries = unary_union([f.boundary for f in faces]).buffer(0.001)
            if not all(boundaries.covers(edge) for edge in curves):
                raise ValueError("构件曲线未形成可核对的闭合截面")
        yield from faces


def component_profiles(row):
    """Resolve each insert separately so sibling edges cannot close a missing profile."""
    geo = row.get("geometry") or {}
    if row.get("type") == "TDbColumn":
        from p2_ac_review import _column_shape

        if row.get("columnSection") in ("圆", "圆形", "圆柱", "圆形柱", "矩形"):
            shape = _column_shape(row)
            if shape is not None:
                yield shape
                return
    if not geo and (row.get("vertices") or row.get("type") in ("AcDbCircle", "AcDbArc")):
        geo = row
    if geo.get("explodeStatus"):
        raise ValueError("构件无法展开 " + str(row.get("handle")))
    try:
        if geo.get("vertices") or geo.get("type") in ("AcDbCircle", "AcDbArc"):
            geo = {"children": [geo]}
        yield from _profiles(geo)
    except (KeyError, TypeError, IndexError, ValueError, ArithmeticError) as error:
        raise ValueError("无法完整读取构件 " + str(row.get("handle")) + " " + str(error)) from error


def _complete(row):
    geo = row.get("geometry") or {}
    if row.get("type") == "TDbColumn" and row.get("columnSection") in ("圆", "圆形", "圆柱", "圆形柱"):
        # A native circular section has an analytic footprint. Exploding the
        # circle into a polyline is neither necessary nor a valid substitute.
        if row.get("bounds"):
            lo, hi = row["bounds"]
            dx, dy = hi[0] - lo[0], hi[1] - lo[1]
            if (
                0 < dx
                and abs(dx - dy) <= 1e-6 * dx
                and all(not row.get(k) or abs(row[k] - dx) <= 0.05 for k in ("columnWidth", "columnDeep"))
            ):
                return True
        return False
    for child in (geo, *_children(geo)):
        if child.get("incomplete"):
            return False
        if child.get("type") == "TDbColumn":
            if not any(component_profiles({"geometry": {"children": [child]}})):
                return False
    return True


def _legend(row):
    return str(row.get("blockName") or "").upper().startswith("PLAN_DEPTH_STRIP_") or row.get(
        "blockName"
    ) in {"FG54455445", "GF454543"}


def nested_column_centres(rows):
    for row in rows:
        if row.get("type") != "AcDbBlockReference":
            continue
        if _legend(row):
            continue
        children = list(_children(row.get("geometry") or {}))
        if any(v.get("type") == "TDbColumn" for v in children) and not _complete(row):
            raise ValueError("嵌套柱截面不完整 " + str(row.get("handle")))
        for i, child in enumerate(children):
            if child.get("type") != "TDbColumn":
                continue
            shapes = list(component_profiles({"geometry": {"children": [child]}}))
            if shapes:
                ctr = unary_union(shapes).bounds
                yield (
                    str(row.get("handle", "")) + "#" + str(i),
                    (ctr[0] + ctr[2]) / 2,
                    (ctr[1] + ctr[3]) / 2,
                )


def component_obstacles(rows, project):
    """Require the named groups to exist and resolve to actual nested outlines."""
    project = project or {}
    named = set(project.get("decorativeHandles", ())) | set(project.get("columnGroupHandles", ()))
    unseen = set(named)
    for row in rows:
        if row.get("type") != "AcDbBlockReference" and row.get("handle") not in named:
            continue
        h = row.get("handle")
        if _legend(row) and h not in named:
            continue
        unseen.discard(h)
        nested = any(x.get("type") == "TDbColumn" for x in _children(row.get("geometry") or {}))
        ring_group = any(
            child.get("type") == "AcDbBlockReference"
            and sum(1 for c in child.get("children", []) if c.get("closed") and c.get("vertices")) >= 2
            and any(c.get("type") == "AcDbHatch" for c in child.get("children", []))
            for child in (row.get("geometry") or {}).get("children", [])
        )
        if not (
            nested
            or h in named
            or (ring_group and row.get("layer") in ("0", "A-室外构件"))
            or row.get("layer") in ("A-COLUMN", "A-装饰构件")
        ):
            continue
        if not _complete(row):
            raise ValueError("无法完整读取组合构件 " + str(h))
        solids = list(component_profiles(row))
        if not solids and h in named:
            raise ValueError("未展开已指定构件 " + str(h))
        for g in solids:
            yield dict(handle=h, kind="column", floor=row.get("floor"), geometry=g, source="nested-profile")

    if unseen:
        raise ValueError("指定构件缺失 " + ", ".join(sorted(unseen)))


BASELINES = {"axis": 3400, "axes": 3400, "total": 4200, "overall": 4200, "opening": 2600, "openings": 2600}


def station_chain(chain, scale=100, mm_per_unit=1):
    d = dict(chain)
    if d.get("role") not in BASELINES:
        return d
    if not isfinite(float(mm_per_unit)) or float(mm_per_unit) <= 0:
        raise ValueError("比例或单位无效")
    unit = float(d.get("scale") or scale) / 100 / float(mm_per_unit)
    if unit <= 0 or not isfinite(unit):
        raise ValueError("比例或单位无效")
    required = BASELINES[d["role"]]
    if (
        not isfinite(d.get("offset", float("nan")))
        or abs(abs(d["offset"]) - required * unit) > 0.02
        or d.get("fixedExtLen")
    ):
        raise ValueError("外围基线或定长设置不符 " + str(d.get("key")))
    d["visibleExtensionStartMM"] = 1800 * unit
    return d


def frame_preflight(sheet):
    origin = sheet.get("modelOrigin") or []
    if not str(sheet.get("layout") or "").strip():
        raise ValueError("缺少图框布局")
    if (
        not sheet.get("mirrorToModelSpace")
        or len(origin) < 2
        or not all(type(x) in (float, int) and isfinite(x) for x in origin[:2])
    ):
        raise ValueError("缺少图框模型空间插入点 " + sheet.get("layout", ""))
    if not str(sheet.get("titleblockDwg") or "").strip():
        raise ValueError("未绑定独立图框 DWG " + sheet.get("layout", ""))
    path = Path(sheet["titleblockDwg"])
    if path.is_absolute() and not path.is_file():
        raise ValueError("图框资源不存在 " + str(path))


def _column_profiles(row):
    if row.get("type") != "AcDbBlockReference" or _legend(row):
        return []
    columns = [node for node in _children(row.get("geometry") or {}) if node.get("type") == "TDbColumn"]
    if columns and not _complete(row):
        raise ValueError("嵌套柱截面不完整 " + str(row.get("handle")))
    return [unary_union(list(component_profiles({"geometry": node}))) for node in columns]


def _match_columns(original, current):
    # Match in WCS, independent of explosion order. A single section may not
    # stand in for multiple source columns, even with repeated outer bounds.
    if len(original) != len(current):
        return False
    tol = 0.05
    for ref in original:
        matches = [
            i
            for i, g in enumerate(current)
            if all(abs(a - b) <= tol for a, b in zip(ref.bounds, g.bounds))
            and ref.boundary.hausdorff_distance(g.boundary) <= tol
            and ref.buffer(tol).covers(g)
            and g.buffer(tol).covers(ref)
        ]
        if len(matches) != 1:
            return False
        current.pop(matches[0])
    return True


def bind_source_geometry(rows, source_rows):
    """Verify nested columns against the source, and only use reopened shapes downstream."""
    required = {
        r["handle"]: shapes for r in source_rows if r.get("handle") and (shapes := _column_profiles(r))
    }
    for row in rows:
        expected = required.pop(row.get("handle"), None)
        if expected and not _match_columns(expected, _column_profiles(row)):
            raise ValueError("终图嵌套柱位置、数量或截面与原图不符 " + str(row["handle"]))
        yield row
    if required:
        raise ValueError("终图缺少原图嵌套柱组 " + ", ".join(sorted(required)))


def plot_witnesses(folder, layouts, chains):
    from plan_physical_paper import plot_witnesses as measure

    return measure(folder, layouts, chains)


def prepare_physical(plan, basis, model, *, evidence=None):
    if plan.get("dimensions"):
        plan["dimensions"] = [
            station_chain(c, plan.get("plotScale", 100), plan.get("mmPerUnit", 1))
            for c in plan["dimensions"]
        ]
    depth = with_obstacles(basis.get("constructionDepth") or {}, basis.get("indoorAC"))
    local = [d for d in plan.get("dimensions", []) if d.get("role") == "local" and d.get("scale") == 75]
    if local:
        from plan_outer_dims_deriver import _local_component, _sections

        sections = list(_sections(model or []))
        if plan.get('columnReplacements'):
            from shapely.geometry import Polygon, box
            by_handle = {r['handle']:r for r in model if r.get('handle')}
            for col in plan['columnReplacements']:
                src = by_handle[col['handle']]
                g = src.get('geometry',{})
                if (src['type']!='AcDbPolyline' or not g.get('closed') or any(g.get('bulges',[]))
                        or col.get('rotation') or not col.get('retireSource')):
                    continue
                x,y = col['center']
                w,d = col['width']/2,col['deep']/2
                shape = Polygon([p[:2] for p in g['vertices']])
                if shape.is_valid and shape.hausdorff_distance(box(x-w,y-d,x+w,y+d))<.01:
                    sections.append(shape)
        for d in local:
            if 'recessWalls' in d:
                from rule_recess_repair import matches_return, wall_sets
                handles = wall_sets(basis)[0].get(str(d.get('floor')))
                if not matches_return(d,{r['handle']:r for r in (model or []) if r.get('handle')},handles):
                    raise ValueError("凹角局部尺寸与本层原墙不符 " + str(d.get("key")))
                continue
            if d.get("fixedExtLen") != 500 or not _local_component(
                d.get("points") or [], d.get("offset") or 0, sections, depth.get("outdoorSteps") or []
            ):
                raise ValueError("局部尺寸缺少对应柱截面或台阶测站 " + str(d.get("key")))
    used = set()
    if not depth.get("isDraft") and not (depth.get("bottomStrip") or {}).get("singleSourceOnly"):
        for sheet in plan.get("depthPaperSheets", []):
            frame_preflight(sheet)
    from plan_heater_inventory import required_outlets

    outlets = required_outlets(depth, evidence)
    if len(plan.get("waterHeaters") or []) != len(depth.get("waterHeaters") or []):
        raise ValueError("待写热水器与 PD2 核定设备台数不符")
    footprints = []
    for wh in plan.get("waterHeaters", []):
        if not model:
            raise ValueError("热水器贴墙须读取原图墙段")
        candidates = [
            w
            for w in depth.get("waterHeaters", [])
            if w.get("center")
            and dist(w["center"][:2], wh["center"][:2]) < 0.01
            and (wh.get("floor") is None or _floor(w.get("floor")) == _floor(wh["floor"]))
        ]
        if len(candidates) != 1:
            raise ValueError("须唯一绑定热水器定位依据")
        bind = candidates[0]
        dims = bind.get("boxSizeMM")
        if not dims and wh.get("boxDonor") == "1AD6":
            from hashlib import sha256

            template = Path(__file__).resolve().parents[1] / "assets/annotation-template/平面标注.dwg"
            if (
                sha256(template.read_bytes()).hexdigest().upper()
                == "F7897469B5A33B5895AD709AECC38A334E1D7A38763438A8AB206902702645D7"
            ):
                dims = (573.625304529, 204.866180189)
        if not dims:
            raise ValueError("非标准热水器须核定外框尺寸")
        target = corner(model, bind, [n * float(wh.get("scale") or 1) for n in dims], outlets)
        _claim(target, used)
        claim_footprint(footprints, bind, _footprint(target))
        for field in ("center", "rotation", "textCenter"):
            wh[field] = target[field]


def axis(w):
    a, b = w["wallStart"], w["wallEnd"]
    if abs(a[0] - b[0]) < 0.01 and abs(a[1] - b[1]) > 1:
        return 0
    if abs(a[1] - b[1]) < 0.01 and abs(a[0] - b[0]) > 1:
        return 1
    return None


def face(w, k, pt):
    a, b = w["wallStart"], w["wallEnd"]
    sign = 1 if pt[k] > a[k] else -1
    left = (-1 if k == 0 else 1) * (b[1 - k] - a[1 - k]) * sign > 0
    return a[k] + sign * w["wallLeft" if left else "wallRight"], sign


def on_segment(w, t, value, tol=0.1):
    a, b = sorted([w["wallStart"][t], w["wallEnd"][t]])
    return a - tol <= value <= b + tol


def _heater_obstacles(rows, spec):
    profile = spec.get("cornerProfileHandle")
    named = set(spec.get("obstacleHandles") or ())
    if profile:
        named.add(profile)
    found = set()
    for r in rows:
        if _legend(r):
            continue
        h = r.get("handle")
        if not (
            h in named
            or r.get("type") == "TDbColumn"
            or r.get("layer") in ("A-COLUMN", "A-装饰构件")
            or any(c.get("type") == "TDbColumn" for c in _children(r.get("geometry") or {}))
        ):
            continue
        shapes = list(component_profiles(r))
        if not _complete(r) or not shapes:
            if (
                h in named
                or r.get("type") == "TDbColumn"
                or any(v.get("type") == "TDbColumn" for v in _children(r.get("geometry") or {}))
            ):
                raise ValueError("须展开实际柱或装饰构件截面 " + str(h))
            continue
        found.add(h)
        # Only an actual corner pier may serve as the reference face.
        for shape in shapes:
            yield (
                shape,
                h == profile if profile else (r.get("type") == "TDbColumn" or r.get("layer") == "A-COLUMN"),
            )
    if named - found:
        raise ValueError("指定柱或装饰构件缺失 " + str(sorted(named - found)))


def with_obstacles(depth, project):
    if not project or not depth or not depth.get("waterHeaters"):
        return depth
    handles = set(project.get("decorativeHandles") or ()) | set(project.get("columnGroupHandles") or ())
    return dict(
        depth,
        waterHeaters=[
            dict(wh, obstacleHandles=sorted(handles | set(wh.get("obstacleHandles") or ())))
            for wh in depth["waterHeaters"]
        ],
    )


def _floor(value):
    import re

    return re.sub(r"^(\d+)(?:F|层)$", r"\1", str(value or "").strip().upper())


def _storey_context(rows, spec):
    # A project-wide obstacle list can contain handles for other storeys.
    def same_storey(r):
        return (
            r.get("floor") is None
            or spec.get("floor") is None
            or _floor(r["floor"]) == _floor(spec["floor"])
        )

    other_floors = {r.get("handle") for r in rows if not same_storey(r)}
    if other_floors:
        spec = dict(spec, obstacleHandles=set(spec.get("obstacleHandles") or ()) - other_floors)
        rows = [r for r in rows if same_storey(r)]
    return rows, spec


def corner(rows, spec, dims, holes):
    """Filter by storey, host and kitchen before measuring proximity to a viable outlet."""
    seed = spec["center"][:2]
    if len(dims) != 2 or not all(isfinite(v) and v > 0 for v in dims):
        raise ValueError("设备外框尺寸无效")
    rows, spec = _storey_context(rows, spec)
    walls = [
        w
        for w in rows
        if w.get("type") == "TDbWall" and w.get("wallStart") and w.get("wallEnd") and axis(w) is not None
    ]
    from plan_heater_inventory import stove_obstacles

    stoves = list(stove_obstacles(rows, holes))
    options = []
    errors = []
    for hole in holes:
        if (
            str(hole.get("code", "")).strip().upper() != "PD2"
            or hole.get("pending")
            or not hole.get("point")
            or _floor(hole.get("floor")) != _floor(spec.get("floor"))
        ):
            continue
        if any(
            spec.get(k) and hole.get(k) and str(spec[k]).strip() != str(hole[k]).strip()
            for k in ("kitchenId", "roomHandle", "roomId", "room")
        ):
            continue
        host = spec.get("wallHandle")
        wall = hole.get("wallHandle") or hole.get("wall")
        if host and wall and host != wall:
            continue
        pipe = hole["point"][:2]
        try:
            target = _corner_at(rows, walls, dict(spec, wallHandle=host or wall), dims, pipe, seed)
            kitchen = hole.get("_kitchen")
            if kitchen is not None:
                if not kitchen.buffer(0.05).covers(_footprint(target)):
                    raise ValueError("热水器落在核定厨房之外，须复核安装侧及墙角")
                target["kitchen"] = kitchen
            _check_stoves(_footprint(target), stoves)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        known = sum(
            bool(spec.get(k) and hole.get(k)) for k in ("kitchenId", "roomHandle", "roomId", "room")
        )
        target["pipe"] = pipe
        target["pipeKey"] = (_floor(spec.get("floor")), *[round(c, 2) for c in pipe])
        options.append(((-known, dist(pipe, seed)), target))
    if not options:
        raise ValueError(errors[0] if errors else "热水器需对应本层、本厨房及宿主墙的 PD2")
    options.sort(key=lambda pair: pair[0])
    if len(options) > 1 and options[0][0] == options[1][0]:
        raise ValueError("多个 PD2 等距，须明确热水器对应厨房和墙")
    return options[0][1]


def _corner_at(rows, walls, spec, dims, pipe, seed):
    hosts = [
        w
        for w in walls
        if (not spec.get("wallHandle") or w["handle"] == spec["wallHandle"])
        and abs(pipe[axis(w)] - w["wallStart"][axis(w)]) < 0.1
        and on_segment(w, 1 - axis(w), pipe[1 - axis(w)])
    ]
    if len(hosts) != 1:
        raise ValueError("PD2 须绑定唯一厨房外墙")
    host = hosts[0]
    k = axis(host)
    t = 1 - k
    p = [0.0, 0.0]
    sg = [0, 0]
    p[k], sg[k] = face(host, k, seed)
    walls2 = []
    for w in walls:
        if axis(w) != t or (spec.get("cornerWallHandle") and w["handle"] != spec["cornerWallHandle"]):
            continue
        if not on_segment(w, k, host["wallStart"][k]) or not on_segment(host, t, w["wallStart"][t]):
            continue
        edge, sign = face(w, t, seed)
        if (pipe[t] - edge) * sign > 0:
            walls2.append((abs(edge - pipe[t]), w, edge, sign))
    if not walls2:
        raise ValueError("PD2 旁缺少相交墙段")
    walls2.sort(key=lambda x: x[0])
    if len(walls2) > 1 and abs(walls2[0][0] - walls2[1][0]) < 1:
        raise ValueError("需指定唯一墙角")
    _, adj, p[t], sg[t] = walls2[0]
    size = [0.0, 0.0]
    size[k], size[t] = sorted(dims)
    if not 0 < size[k] < size[t]:
        raise ValueError("设备外框应有明确长短边")

    def footprint():
        return box(*p, *[p[j] + size[j] * sg[j] for j in (0, 1)])

    solids = list(_heater_obstacles(rows, spec))
    for g, can_anchor in solids:
        if g.intersection(footprint()).area < 0.01:
            continue
        if not can_anchor or not g.buffer(0.05).covers(Point(p)):
            raise ValueError("墙角空间内有独立柱体")
        candidates = [c for c in g.exterior.coords if all((c[j] - p[j]) * sg[j] >= -0.01 for j in (0, 1))]
        if not candidates:
            raise ValueError("柱边无法定位设备")
        vertices = set(candidates)
        # A projecting rectangular pier can meet a wall in the middle of an edge.
        for j in (k, t):
            for vertex in g.exterior.coords:
                q = list(p)
                q[j] = vertex[j]
                if (q[j] - p[j]) * sg[j] >= 0 and g.boundary.distance(Point(q)) <= 0.05:
                    candidates.append(q)
        # Keep genuine inside corners of L-shaped piers ahead of projected
        # wall intersections. A convex tip fails the two contact tests.
        origin = p

        def priority(q):
            return (tuple(q) not in vertices, abs(q[k] - origin[k]) > 0.05, dist(q, origin))

        for vertex in sorted(candidates, key=priority):
            p = list(vertex)
            if g.intersection(footprint()).area <= 0.01 and _supported(footprint(), p, host, adj, solids):
                break
        else:
            raise ValueError("柱边缺少可贴合的墙柱内角")
    if any(g.intersection(footprint()).area > 0.01 for g, _ in solids):
        raise ValueError("设备侵入柱体")
    if not on_segment(host, t, p[t] + sg[t] * size[t]) or not on_segment(adj, k, p[k] + sg[k] * size[k]):
        raise ValueError("角部实体墙段长度不足")
    along = (pipe[t] - p[t]) * sg[t]
    if not 0 < along < size[t]:
        raise ValueError("PD2 未落在热水器长边投影内，须核定孔位")
    if not _supported(footprint(), p, host, adj, solids):
        raise ValueError("设备两边未贴实墙柱内角")
    ctr = [p[j] + sg[j] * size[j] / 2 for j in (0, 1)]
    text = list(ctr)
    gap = 60.0
    text[t] = p[t] + sg[t] * ((along - gap) / 2 if along >= size[t] / 2 else (size[t] + along + gap) / 2)
    return dict(
        center=ctr,
        textCenter=text,
        corner=p,
        size=size,
        rotation=pi / 2 if (dims[0] > dims[1]) == (k == 0) else 0.0,
        wallHandle=host["handle"],
        cornerWallHandle=adj["handle"],
    )


def _footprint(target):
    low, high = [
        [x + sign * length / 2 for x, length in zip(target["center"], target["size"])] for sign in (-1, 1)
    ]
    return box(*low, *high)


def _check_stoves(rect, stoves):
    for handle, shape in stoves:
        if rect.intersection(shape).area > 0.01:
            raise ValueError(f"热水器与灶具 {handle} 占位冲突，须核实位置")


def _supported(rect, corner_pt, host, adj, solids):
    """Measure contact on both adjoining edges, excluding isolated vertex touches."""
    lo, hi = rect.bounds[:2], rect.bounds[2:]
    for wall in (host, adj):
        k = axis(wall)
        t = 1 - k
        start = [min((lo[i], hi[i]), key=lambda v: abs(v - corner_pt[i])) for i in (0, 1)]
        end = start.copy()
        end[t] = hi[t] if start[t] == lo[t] else lo[t]
        edge = LineString([start, end])
        wall_face, _ = face(wall, k, rect.centroid.coords[0])
        a, b = sorted((wall["wallStart"][t], wall["wallEnd"][t]))
        if (
            abs(start[k] - wall_face) <= 0.05
            and a - 0.05 <= start[t] <= b + 0.05
            and a - 0.05 <= end[t] <= b + 0.05
        ):
            continue
        # Check an actual parallel supporting segment beginning at the corner.
        # A protruding pier can support only part of the long edge.
        for shape, anchor in solids:
            if not anchor:
                continue
            if any(
                max(abs(u[k] - start[k]), abs(v[k] - start[k])) <= 0.05
                and min(u[t], v[t]) - 0.05 <= start[t] <= max(u[t], v[t]) + 0.05
                and min(max(u[t], v[t]), edge.bounds[t + 2]) - max(min(u[t], v[t]), edge.bounds[t]) > 0.05
                for u, v in zip(shape.exterior.coords, list(shape.exterior.coords)[1:])
            ):
                break
        else:
            return False
    return True


def _identity(row):
    return row.get("handle") or id(row)


def _claim(target, used, *objects):
    if used is None:
        return
    keys = {("PD2", target["pipeKey"]), *(("entity", _identity(row)) for row in objects)}
    if used.intersection(keys):
        raise ValueError("多台热水器重复使用同一 PD2、外框或 R 字")
    used.update(keys)


def _installed_pipe(rows, point):
    from p0_holes import _installed_symbols, PAIR_TOLERANCE_MM

    visible = [
        dict(r, parts=[p for p in r.get("parts", ()) if p.get("visibleForPlot") is not False])
        for r in rows
        if r.get("layer") == "J-PM-厨卫" and r.get("visibleForPlot") is True
    ]
    blocks, labels = _installed_symbols(visible, [])
    near = [v for v in blocks if v["p"] and dist(v["p"], point) <= PAIR_TOLERANCE_MM]
    tips = [v for v in labels if v["code"] == "PD2" and v["p"] and dist(v["p"], point) <= PAIR_TOLERANCE_MM]
    if len(near) != 1 or len(tips) != 1 or dist(near[0]["p"], tips[0]["p"]) > PAIR_TOLERANCE_MM:
        raise ValueError("热水器缺少唯一可打印 PD2 实物与原生引注")
    return near[0]


def claim_footprint(footprints, spec, rect):
    """One occupancy rule for proposed and measured boxes. Touching edges have no area."""
    floor = _floor(spec.get("floor"))
    for other, shape in footprints:
        if (not floor or not other or floor == other) and rect.intersection(shape).area > 0.01:
            raise ValueError("同层热水器外框重叠")
    footprints.append((floor, rect))


def verify_corner(rows, spec, holes, *, used=None, matches=None, footprints=None):
    def mid(z):
        return [(a + b) / 2 for a, b in zip(*z["bounds"])][:2]

    try:
        rows, spec = _storey_context(rows, spec)
        raw = spec.get("boxSizeMM") or [573.625304529, 204.866180189]
        target = corner(rows, spec, [v * float(spec.get("scale") or 1) for v in raw], holes)
        refs = [
            r
            for r in rows
            if r.get("layer") == (spec.get("layer") or "A-电气专业设备")
            and r.get("visibleForPlot") is True
            and r.get("closed")
            and r.get("bounds")
            and dist(mid(r), target["center"]) <= 0.05
        ]
        if len(refs) != 1:
            return "墙角处缺唯一可打印热水器外框，须贴合宿主墙和相邻墙或柱内角"
        frame = refs[0]
        lo, hi = frame["bounds"]
        if any(abs(hi[i] - lo[i] - target["size"][i]) > 0.05 for i in range(2)):
            return "设备尺寸或朝向错误，长边须沿 PD2 宿主墙"
        rect = box(*lo[:2], *hi[:2])
        from plan_heater_inventory import stove_obstacles

        if target.get("kitchen") is not None and not target["kitchen"].buffer(0.05).covers(rect):
            return "实装热水器超出核定厨房"
        _check_stoves(rect, stove_obstacles(rows, holes))
        walls = {r.get("handle"): r for r in rows if r.get("type") == "TDbWall"}
        if not _supported(
            rect,
            target["corner"],
            walls[target["wallHandle"]],
            walls[target["cornerWallHandle"]],
            list(_heater_obstacles(rows, spec)),
        ):
            return "重开外框未实际贴合两侧墙柱"

        labels = []
        for row in rows:
            if row.get("visibleForPlot") is not True or row.get("layer") != (
                spec.get("textLayer") or "J-PM-厨卫"
            ):
                continue
            for part in row.get("parts", []):
                bounds = part.get("bounds") or row.get("bounds")
                if part.get("value") != "R" or part.get("visibleForPlot") is not True or not bounds:
                    continue
                shape = box(*bounds[0][:2], *bounds[1][:2])
                if shape.area > 0 and rect.covers(shape):
                    labels.append((row, part, shape))
        if len(labels) != 1:
            return "热水器缺唯一可打印且完整位于框内的 R 字"
        row, part, label = labels[0]
        angle = part.get("rotation")
        if type(angle) not in (int, float) or not isfinite(angle) or abs(remainder(angle, 2 * pi)) > 1e-5:
            return "热水器 R 字须正向且有有效的原生旋转角"
        if any(
            label.intersects(box(*r["bounds"][0][:2], *r["bounds"][1][:2]))
            for r in rows
            if r.get("layer") == "J-PM-厨卫"
            and r.get("type") == "AcDbBlockReference"
            and r.get("bounds")
            and r.get("visibleForPlot") is not False
        ):
            return "R 字与排气孔图符相压"
        pipe = _installed_pipe(rows, target["pipe"])
        _claim(target, used, frame, row, pipe)
        if footprints is not None:
            claim_footprint(footprints, spec, rect)
        if matches is not None:
            matches.append((frame, row, part))
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        return str(exc) or "热水器定位依据不可读"
