"""Geometry and airflow of indoor units, independent of candidate selection."""
import math
import re

from shapely.geometry import LineString, Point, Polygon


def _base_block_name(name):
    return re.sub(r'^\$\d+\$', '', str(name or ''))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rectangle(points):
    poly = Polygon(points)
    require(len(points) == 4 and poly.is_valid and poly.area > 0 and
            all(abs(dot(direction(delta(points[(i+1)%4], points[i])),
                        direction(delta(points[(i+2)%4], points[(i+1)%4])))) < 1e-6 for i in range(4)),
            '需要四角闭合矩形')
    return poly


def direction(vector):
    length = math.hypot(*vector)
    require(math.isfinite(length) and length > 0, '方向向量无效')
    return tuple(v / length for v in vector)


def offset(point, vector, length):
    return tuple(a + b * length for a, b in zip(point, vector))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def delta(a, b):
    return (a[0]-b[0], a[1]-b[1])


def center(poly):
    return poly.centroid.coords[0]


def extract_indoor_block_air_vector(row, expected_kind=None):
    """Extract true WCS air-outlet unit vector from reopened $0$空调柜机/$0$空调挂机 geometry (rotation & mirror aware)."""
    if not isinstance(row, dict):
        return None
    segs = []
    for p in row.get('acParts') or ():
        if p.get('kind') == 'line' and p.get('visibleForPlot') is not False:
            pts = p.get('points') or ()
            if len(pts) == 2:
                a = (float(pts[0][0]), float(pts[0][1]))
                b = (float(pts[1][0]), float(pts[1][1]))
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L > 1e-6:
                    segs.append((a, b, L))

    # Match the symmetrical arrowhead chevron (two equal flank lines meeting at a shared tip with flare ~20..110 deg)
    best_arrow = None
    flank_segs = [(a, b, L) for a, b, L in segs if 30.0 <= L <= 140.0]
    for i in range(len(flank_segs)):
        a1, b1, l1 = flank_segs[i]
        for j in range(i + 1, len(flank_segs)):
            a2, b2, l2 = flank_segs[j]
            if abs(l1 - l2) > max(2.0, 0.08 * max(l1, l2)):
                continue
            for t1, o1 in ((a1, b1), (b1, a1)):
                for t2, o2 in ((a2, b2), (b2, a2)):
                    if math.dist(t1, t2) > 2.0:
                        continue
                    v1 = ((o1[0] - t1[0]) / l1, (o1[1] - t1[1]) / l1)
                    v2 = ((o2[0] - t2[0]) / l2, (o2[1] - t2[1]) / l2)
                    cang = v1[0] * v2[0] + v1[1] * v2[1]
                    if 0.20 <= cang <= 0.96:
                        tip = ((t1[0] + t2[0]) * 0.5, (t1[1] + t2[1]) * 0.5)
                        base_mid = ((o1[0] + o2[0]) * 0.5, (o1[1] + o2[1]) * 0.5)
                        vec = (tip[0] - base_mid[0], tip[1] - base_mid[1])
                        hlen = math.hypot(*vec)
                        if hlen > 5.0:
                            # Score higher when base ends align with remaining short tail segments (~40..70 mm)
                            tail_score = sum(
                                1 for ta, tb, tL in segs
                                if 20.0 <= tL <= 90.0 and (
                                    min(math.dist(ta, o1), math.dist(tb, o1)) <= 2.5
                                    or min(math.dist(ta, o2), math.dist(tb, o2)) <= 2.5
                                )
                            )
                            cand = (tail_score, l1, (vec[0] / hlen, vec[1] / hlen))
                            if best_arrow is None or cand[:2] > best_arrow[:2]:
                                best_arrow = cand
    if best_arrow is not None:
        return best_arrow[2]

    # Fallback: transform block prototype outlet vector by blockScale (handles mirror flips!) & blockRotation
    rot = row.get('blockRotation')
    if isinstance(rot, (int, float)) and not isinstance(rot, bool) and math.isfinite(rot):
        bname = _base_block_name(row.get('blockName'))
        kind = '柜' if ('柜' in bname or expected_kind == '柜') else '挂'
        local_v = (0.0, 1.0) if kind == '柜' else (-1.0, 0.0)
        sc = row.get('blockScale') or (1.0, 1.0, 1.0)
        sx = -1.0 if (isinstance(sc, (list, tuple)) and len(sc) >= 1 and float(sc[0]) < 0) else 1.0
        sy = -1.0 if (isinstance(sc, (list, tuple)) and len(sc) >= 2 and float(sc[1]) < 0) else 1.0
        lx, ly = local_v[0] * sx, local_v[1] * sy
        cr, sr = math.cos(float(rot)), math.sin(float(rot))
        return (lx * cr - ly * sr, lx * sr + ly * cr)
    return None


def _airflow_reaches_activity_zone(origin, air_vec, system, zones_info=None, scale=1.0):
    """Verify air outlet vector faces and enters the room's actual activity zone (rejects 89.6 deg tangential blow)."""
    target = system.get('target')
    if not target:
        return True, None
    to_target = delta(target, origin)
    dist_t = math.hypot(*to_target)
    if dist_t <= 1e-6:
        return True, None
    u_target = (to_target[0] / dist_t, to_target[1] / dist_t)
    cos_val = dot(air_vec, u_target)
    if cos_val < 0.25:
        deg = math.degrees(math.acos(max(-1.0, min(1.0, cos_val))))
        return False, f"实际出风方向与本房目标活动区偏角过大（{deg:.1f}°，cos={cos_val:.3f}）"

    # For cabinet units (or wide open spaces), verify a +-20 deg outlet cone actually enters the activity zone
    act_zone = (zones_info or {}).get('activityZone')
    if system.get('kind') == '柜' or act_zone is not None:
        if act_zone is None or act_zone.is_empty:
            act_zone = Point(target).buffer(1100.0 / scale)
        ray_len = max(4500.0 / scale, dist_t * 1.5)
        base_ang = math.atan2(air_vec[1], air_vec[0])
        hits = False
        for deg_off in (-20.0, 0.0, 20.0):
            rad = base_ang + math.radians(deg_off)
            ray = LineString([origin, (origin[0] + ray_len * math.cos(rad), origin[1] + ray_len * math.sin(rad))])
            if ray.intersects(act_zone):
                hits = True
                break
        if not hits:
            return False, '实际出风气流锥（±20°）未进入本房有效活动家具/功能区'
    return True, None


def rotated_cabinet_rect(center_xy, air_vec, width=550.0, depth=400.0):
    """Build a 4-corner rectangle for a corner-angled (e.g. 45-deg) cabinet AC facing air_vec."""
    u = direction(air_vec)
    t = (-u[1], u[0])
    cx, cy = float(center_xy[0]), float(center_xy[1])
    hw, hd = float(width) * 0.5, float(depth) * 0.5
    return [
        [round(cx - hd * u[0] - hw * t[0], 4), round(cy - hd * u[1] - hw * t[1], 4)],
        [round(cx - hd * u[0] + hw * t[0], 4), round(cy - hd * u[1] + hw * t[1], 4)],
        [round(cx + hd * u[0] + hw * t[0], 4), round(cy + hd * u[1] + hw * t[1], 4)],
        [round(cx + hd * u[0] - hw * t[0], 4), round(cy + hd * u[1] - hw * t[1], 4)],
    ]
