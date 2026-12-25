"""Identify indoor AC coverage, KD1/KD2/KD3 binding, and wet/drainage room classes."""
import re
import unicodedata

_FLOOR_PREFIX = re.compile(
    r"^(?:地下室|地下[一二三四五六七八九十0-9]+层|负[一二三四五六七八九十0-9]+层|首层|"
    r"[一二三四五六七八九十0-9]+层|夹层|阁楼|跃层|[Bb]?[1-9][Ff])"
)
_AUX_SUFFIX = re.compile(
    r"(?:带|含)(?:主卫|公卫|私卫|卫生间|独立卫|内卫|卫|阳台|露台|衣帽间|衣帽)"
)
_EXCLUDED_TERMS = (
    "上空", "挑空", "起居室", "露台", "阳台", "衣帽", "卫生间", "私卫", "主卫", "公卫",
    "洗手间", "淋浴", "厨房", "玄关", "门厅", "过道", "走廊", "走道",
    "楼梯", "电梯", "储藏", "贮藏", "杂物", "设备间", "水泵", "配电",
    "车库", "庭院", "院子", "门廊", "雨棚", "天井", "采光井", "管井",
    "空调机位", "茶水间", "洗衣房", "洗衣间",
)
_EXACT_ROOMS = {
    "客厅", "会客厅", "会客室", "会客区",
    "休闲厅", "活动室", "活动厅", "多功能厅", "多功能室", "视听室", "影音室",
    "健身房", "健身室", "餐厅", "客餐厅", "餐客厅", "餐区", "早餐厅",
    "西餐厅", "中餐厅", "茶室", "茶厅", "茶房", "茶吧", "品茗室",
    "品茗区", "品茶区", "品茶室", "书房", "书室", "书画室", "画室",
    "琴房", "棋牌室", "棋牌", "棋室", "麻将室", "麻将房", "麻将",
    "烤火房", "烤火室", "火塘房",
    "台球室", "台球房", "台球", "卧室", "主卧", "次卧", "客卧",
    "南卧", "北卧", "东卧", "西卧", "套卧", "单卧", "大卧", "小卧",
    "卧房", "主卧套房", "套房", "睡房", "老人房", "老人间", "长辈房",
    "父母房", "儿童房", "小孩房", "男孩房", "女孩房", "女儿房", "儿子房",
    "婴儿房", "客房", "保姆房", "佣人房",
}
_SUFFIX_ROOMS = (
    "卧室", "卧房", "主卧", "次卧", "客卧", "南卧", "北卧", "东卧", "西卧",
    "套卧", "睡房", "客厅", "会客厅", "会客室",
    "休闲厅", "餐厅", "餐区", "茶室", "茶厅", "茶房",
    "书房", "书室", "棋牌室", "麻将室", "麻将房", "烤火房", "烤火室", "台球室", "台球房",
    "活动室", "影音室", "视听室", "健身房", "老人房", "儿童房",
    "女儿房", "儿子房", "长辈房", "父母房", "客房", "保姆房", "套房",
)
_KD2_EXACT = {
    "客厅", "会客厅", "会客室", "会客区",
    "餐厅", "客餐厅", "餐客厅", "餐区", "早餐厅", "西餐厅", "中餐厅",
}
_KD2_SUFFIXES = ("客厅", "会客厅", "会客室", "餐厅", "餐区")


def _normalize_room_base(name):
    raw = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or "")))
    if not raw or any(term in raw for term in ("上空", "挑空")):
        return ""
    base = re.sub(r"[（(][^()（）]*[）)]", "", raw)
    stripped_floor = _FLOOR_PREFIX.sub("", base)
    if stripped_floor:
        base = stripped_floor
    base = re.sub(r"[A-Za-z0-9一二三四五六七八九十_-]+$", "", base)
    stripped_aux = _AUX_SUFFIX.sub("", base)
    if stripped_aux:
        base = stripped_aux
    return base


def is_excluded_living_room(name):
    """Legacy frozen projects only. New bundles require individual decisions."""
    base = _normalize_room_base(name)
    return bool(base and "起居室" in base)


def ambiguous_living_hall(name):
    """Both living-space names require a project decision."""
    base = _normalize_room_base(name)
    return bool(base and ("起居厅" in base or "起居室" in base))


def required_room(name):
    base = _normalize_room_base(name)
    if base and not any(t in base for t in ('挑空','上空')):
        parts = re.split(r'[+＋、/兼及与（）()]+',unicodedata.normalize('NFKC',str(name)))
        if len(parts)>1 and any(_normalize_room_base(p) in ('书房','书室','主卧','卧室') for p in parts):
            return True
    if not base or any(term in base for term in _EXCLUDED_TERMS):
        return False
    if base in _EXACT_ROOMS:
        return True
    return base.endswith(_SUFFIX_ROOMS)


def expected_kd_for_room(name):
    """Return KD2 for living/dining rooms, KD1 for other AC rooms, else None."""
    if not required_room(name):
        return None
    base = _normalize_room_base(name)
    if base in _KD2_EXACT or base.endswith(_KD2_SUFFIXES):
        return "KD2"
    return "KD1"


def classify_wet_or_drainage_room(name):
    """Classify rooms requiring PD1/PD2/PD3 holes, floor offsets, or slope arrows."""
    from p1_rooms import is_bathroom_name
    if is_bathroom_name(name):
        return "bath"
    base = _normalize_room_base(name)
    if not base:
        return None
    if any(k in base for k in ("厨房", "中厨", "西厨")):
        return "kitchen"
    if any(k in base for k in ("洗衣房", "洗衣间", "家政间")):
        return "laundry"
    if "阳台" in base:
        return "balcony"
    if "露台" in base:
        return "terrace"
    return None


_MULTIFUNCTION_ACTIVITY_TOKENS = ("客餐", "餐客", "多功", "活动厅")
_PASSIVE_ANNEX_TERMS = ("衣帽间", "更衣室", "储藏", "储物", "杂物", "玄关", "走廊", "过道", "门厅", "阳台", "飘窗")


def _is_passive_annex_room(base_name):
    return any(term in base_name for term in _PASSIVE_ANNEX_TERMS)


def compute_cell_net_area_m2(cell, wall_rows, scale=1.0):
    """Compute interior finish net area (m^2) by subtracting native TDbWall thickness strips from a wall-axis cell."""
    import math
    from shapely.geometry import Polygon as _Poly
    from shapely.ops import unary_union as _union

    if cell is None or cell.is_empty or cell.area <= 0:
        return 0.0
    strips = []
    minx, miny, maxx, maxy = cell.bounds
    pad = 500.0 / scale
    for row in wall_rows or ():
        if row.get("type") != "TDbWall":
            continue
        start = row.get("wallStart") or ((row.get("grips") or [None])[0])
        end = row.get("wallEnd") or ((row.get("grips") or [None, None])[1])
        if not (start and end and len(start) >= 2 and len(end) >= 2):
            continue
        sx, sy = float(start[0]), float(start[1])
        ex, ey = float(end[0]), float(end[1])
        if max(sx, ex) < minx - pad or min(sx, ex) > maxx + pad or max(sy, ey) < miny - pad or min(sy, ey) > maxy + pad:
            continue
        dx, dy = ex - sx, ey - sy
        length = math.hypot(dx, dy)
        if length <= 1e-6:
            continue
        left = row.get("wallLeft")
        right = row.get("wallRight")
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 for v in (left, right)) and (left + right) > 1e-6:
            lw, rw = float(left), float(right)
        else:
            lw = rw = 120.0 / scale
        nx, ny = -dy / length, dx / length
        poly = _Poly([
            (sx - rw * nx, sy - rw * ny),
            (ex - rw * nx, ey - rw * ny),
            (ex + lw * nx, ey + lw * ny),
            (sx + lw * nx, sy + lw * ny),
        ])
        if poly.is_valid and poly.area > 0 and poly.intersects(cell):
            strips.append(poly)
    if strips:
        net_poly = cell.difference(_union(strips))
    else:
        net_poly = cell.buffer(-120.0 / scale)
    return round(max(0.0, float(net_poly.area)) * (scale ** 2) / 1_000_000.0, 4)


def is_multifunction_ac_space(room_labels_in_cell, furniture_cluster_count=0, net_area_m2=0.0, area_threshold_m2=20.0):
    """Return True only when an unpartitioned space (>=20m2 net finish area) serves multiple active functions/activities."""
    if net_area_m2 < float(area_threshold_m2):
        return False
    distinct_names = list(dict.fromkeys(
        _normalize_room_base(lbl) for lbl in (room_labels_in_cell or ()) if _normalize_room_base(lbl)
    ))
    active_names = [n for n in distinct_names if not _is_passive_annex_room(n)]
    if len(active_names) >= 2:
        return True
    if any(any(tok in n for tok in _MULTIFUNCTION_ACTIVITY_TOKENS) for n in distinct_names) and int(furniture_cluster_count) >= 2:
        return True
    return False


def evaluate_multifunction_ac_sizing(
    room_labels_in_cell,
    furniture_cluster_count,
    net_area_m2,
    system_kind,
    kd_code,
    *,
    override_basis="",
    area_threshold_m2=20.0,
):
    """Check whether a >=20 m2 multifunction space requires cabinet AC + KD2 (unless explicitly overridden)."""
    issues = []
    if not is_multifunction_ac_space(
        room_labels_in_cell,
        furniture_cluster_count=furniture_cluster_count,
        net_area_m2=net_area_m2,
        area_threshold_m2=area_threshold_m2,
    ):
        return issues
    if str(override_basis or "").strip():
        return issues
    if str(system_kind or "").strip() != "柜" or str(kd_code or "").strip() != "KD2":
        names_str = "+".join(dict.fromkeys(str(x).strip() for x in (room_labels_in_cell or ()) if str(x).strip())) or "多功能合用空间"
        issues.append(dict(
            check="ac-multifunction-sizing-mismatch",
            object=names_str,
            detail=(
                f"多功能合用空间「{names_str}」实测墙内净面积 {net_area_m2:.2f} ㎡（≥ {area_threshold_m2:g} ㎡，含 {furniture_cluster_count} 组活动家具），"
                f"当前选型「{system_kind}机 / {kd_code}」容量与送风覆盖不足，应合并为整体空间采用柜机 + KD2（或补充书面复核依据）"
            ),
        ))
    return issues



def match_same_name_labels(peers, matches, project, cell, name, floor, bounds, normalize):
    """Bind each open zone to its frozen native replacement or unmoved source label."""
    from shapely.geometry import LineString, Point

    mapped = {}
    for s in peers:
        key = s['handle']
        src_point = bounds(s).centroid
        frozen = [c for c in project.get('_roomReplacements', []) if c['handle']==key]
        if frozen:
            c = frozen[0]
            if (len(frozen)!=1 or normalize(c.get('name'))!=name or
                    str(c.get('floor'))!=str(floor) or not c.get('center')):
                break
            dest_point = Point(c['center'][:2])
        else:
            dest_point = src_point
        candidates = [t for t in matches if
                      bounds(t).centroid.distance(dest_point)*project.get('mmPerUnit',1)<=2]
        if len(candidates)!=1:
            break
        text = candidates[0]
        pos = bounds(text).centroid
        if (text.get('visibleForPlot') is False or not cell.covers(LineString([src_point,pos])) or
                any(pos.distance(bounds(o).centroid) <= pos.distance(src_point)+.05
                    for o in peers if o['handle']!=key)):
            break
        mapped[key] = candidates
    if len(mapped)!=len(peers) or len({v[0]['handle'] for v in mapped.values()})!=len(peers):
        return {}
    return mapped
