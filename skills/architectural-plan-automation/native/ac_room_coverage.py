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
    "书房", "书室", "棋牌室", "麻将室", "麻将房", "台球室", "台球房",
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
    """Return True when the room is specifically named 起居室 (no AC by default)."""
    base = _normalize_room_base(name)
    return bool(base and "起居室" in base)


def ambiguous_living_hall(name):
    """Return True for 起居厅 so intake confirms whether it acts as sole living hall."""
    base = _normalize_room_base(name)
    return bool(base and "起居厅" in base)


def required_room(name):
    base = _normalize_room_base(name)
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
    base = _normalize_room_base(name)
    if not base:
        return None
    from p1_rooms import is_bathroom_name
    if is_bathroom_name(name):
        return "bath"
    if any(k in base for k in ("厨房", "中厨", "西厨")):
        return "kitchen"
    if any(k in base for k in ("洗衣房", "洗衣间", "家政间")):
        return "laundry"
    if "阳台" in base:
        return "balcony"
    if "露台" in base:
        return "terrace"
    return None
