"""Perpendicular clearance from the visible frame or adjacent wall face to caption ink."""


def face_offset(opening, walls, mid, axis, side):
    cross = 1 - axis
    offsets = []
    for wall in walls:
        bounds = wall.get("bounds")
        grips = wall.get("grips", [])
        if not bounds or len(grips) < 2:
            continue
        a, b = grips[:2]
        lo, hi = bounds
        if abs(a[cross] - b[cross]) > .02 or abs(a[axis] - b[axis]) < .02:
            continue
        if not min(a[axis], b[axis])-.02 <= mid[axis] <= max(a[axis], b[axis])+.02:
            continue
        if lo[cross]-.02 <= mid[cross] <= hi[cross]+.02:
            offsets.append(max(side*(p[cross]-mid[cross]) for p in bounds))
    if offsets and max(offsets)-min(offsets) > .02:
        raise ValueError("洞口相交宿主墙提供不同的标注侧墙面")
    for part in opening.get("parts", []):
        if part["kind"] != "line":
            continue
        a, b = part["a"], part["b"]
        if abs(a[cross]-b[cross]) <= .02 and abs(a[axis]-b[axis]) > .02:
            if min(a[axis], b[axis])-.02 <= mid[axis] <= max(a[axis], b[axis])+.02:
                offsets.append(side*((a[cross]+b[cross])/2-mid[cross]))
    if not offsets:
        raise ValueError("未找到可量取的框边、洞口边或宿主墙面")
    return max(offsets)
