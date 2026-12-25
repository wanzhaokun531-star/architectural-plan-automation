"""Independent checks of wall-axis circles, opening chains and exterior control spans."""
from __future__ import annotations

import math

from plan_outer_dims_profile import _structural_columns


def _local_opening_chain(chain, openings, principal, sign, datum, band, tolerance):
    """Admit a shorter opening tier only between true stations of a full second tier."""
    tol = min(tolerance, .1)
    points = chain["stations"]
    values = chain["values"]
    if (not openings or not chain["hasGrips"] or chain["segments"] < 2 or
            len(points) != len(values)+1 or abs(sign*(chain["lineCoord"]-datum)-band)>tolerance):
        return False
    if not all(math.isfinite(x) for x in [*points,*values,chain["lineCoord"]]):
        return False
    if not all(v>0 and abs(abs(y-x)-v)<=tol for x,y,v in zip(points,points[1:],values)):
        return False
    if abs(abs(points[-1]-points[0])-chain["sumMM"]) > tol:
        return False
    # A jamb pair is a real measured segment. Never accept partial coverage or merged windows.
    for op in openings:
        left,right = sorted(op['coords'])
        if not any(abs(min(x,y)-left)<=tol and abs(max(x,y)-right)<=tol
                   for x,y in zip(points,points[1:])):
            return False
    for full in principal:
        stations=full["stations"]
        if (not stations or full["sumMM"] <= chain["sumMM"]+tol or
                not all(any(abs(x-p)<=tol for x in stations) for p in (points[0],points[-1]))):
            continue
        if all(any(abs(x-p)<=tol for x in stations) or
               any(abs(x-p)<=tol for op in openings for x in op["coords"]) for p in points):
            return True
    return False


def _verify_wall_axis_circle(source, reopened, circle, side, chain, projection=None):
    """Identify a real original wall axis missed by thickness or segment length filters.

    A new guide alone is insufficient. Require original and reopened wall + retained
    original axis + continuous extension to the native label + measured tier 2.
    """
    if not chain or not chain.get("hasGrips"):
        return None
    i = 0 if side in ("south", "north") else 1
    j = 1-i
    pos = (circle.get("fold") or {}).get("station", circle["cx" if i == 0 else "cy"])
    tol = 0.1
    def active(row, kind):
        return (row.get("type") == kind and row.get("visibleForPlot", (row.get("geometry") or {}).get("visibleForPlot")) is True
                and row.get("handle"))
    def interval(points):
        if not points or len(points) != 2:
            return None
        for p in points:
            if not isinstance(p, (list, tuple)) or len(p) < 2 or not all(
                    isinstance(v, (int, float)) and math.isfinite(v) for v in p[:2]):
                return None
            if abs(p[i]-pos) > tol:
                return None
        return sorted(p[j] for p in points)
    def line(row):
        if active(row, "AcDbLine") and row.get("layer") == "A-DOTE":
            return interval(row.get("vertices"))
    def wall(row):
        if active(row, "TDbWall"):
            return interval([row.get("wallStart"), row.get("wallEnd")])
    def same(a, b):
        return a and b and all(abs(x-y) <= tol for x, y in zip(a, b))

    label = reopened.get(circle.get("handle"), {})
    dim = reopened.get(chain.get("handle"), {})
    if not active(label, "TDbAxisLabelSet") or not active(dim, "TDbDimension2"):
        return None
    if not any(v.get("kind") == "text" and v.get("visibleForPlot") and
               str(v.get("value") or "").strip() for v in label.get("parts", [])):
        return None
    grips = label.get("grips") or []
    if not grips or not interval([grips[0], grips[0]]):
        return None
    anchor = grips[0][j]
    stations = chain["stations"]
    values = chain["values"]
    if len(stations) != len(values)+1 or not all(
            abs(abs(b-a)-v) <= tol for a, b, v in zip(stations, stations[1:], values)):
        return None
    hits = [idx for idx, v in enumerate(stations) if abs(v-pos) <= tol]
    if len(hits) != 1:
        return None
    station = dim["grips"][2+hits[0]][j]
    lines = {h: span for h, row in reopened.items() if (span := line(row))}
    if projection:
        reg, raw, actual = projection
        if (reg.get("basis") != "user-confirmed" or not reg.get("evidenceRef")
                or reg.get("side") != side or reg.get("axis") not in source
                or reg.get("lowerAxis") in source or reg.get("wall") in source
                or not any(p.get("kind")=="text" and p.get("visibleForPlot")
                           and str(p.get("value")).strip()==str(reg.get("number"))
                           for p in label.get("parts",[]))):
            return None
        lower, wh = reg["lowerAxis"], reg["wall"]
        base = line(raw.get(lower,{}))
        support = wall(raw.get(wh,{}))
        upper = line(source[reg["axis"]])
        shift = reg.get("translationMM")
        if (not same(base,line(actual.get(lower,{}))) or not same(support,wall(actual.get(wh,{})))
                or not upper or type(shift) not in (int,float) or not math.isfinite(shift)
                or abs(shift)<=base[1]-base[0] or not same(upper,[x+shift for x in base])
                or min(support[1],base[1])-max(support[0],base[0])<100):
            return None
        for ext,(lo,hi) in lines.items():
            if (same(upper,lines.get(reg["axis"])) and min(hi,upper[1])-max(lo,upper[0])>=-tol
                    and min(abs(lo-anchor),abs(hi-anchor))<=tol
                    and min(lo,upper[0])-tol<=station<=max(hi,upper[1])+tol):
                return dict(wall=wh,sourceAxis=reg["axis"],lowerAxis=lower,extension=ext,
                            label=label["handle"],dimension=dim["handle"],station=hits[0],
                            positionMM=pos,translationMM=shift,number=reg["number"])
        return None
    for wh, row in source.items():
        w = wall(row)
        if not w or w[1]-w[0] < 100 or not same(w, wall(reopened.get(wh, {}))):
            continue
        for ah, span in lines.items():
            # A18. A short return can locate a projecting column even when the original
            # had no labels. Require the original section and the rebuilt matching column.
            if (min(abs(span[0]-anchor),abs(span[1]-anchor))<tol
                    and span[0]-tol<=station<=span[1]+tol and span[0]<=w[0]+tol and span[1]>=w[1]-tol):
                for ch,cx,cy in _structural_columns(list(source.values())):
                    if ch not in source:continue
                    b=source[ch].get('bounds')
                    if not b:continue
                    edge=min(abs(p[i]-pos) for p in b)<=1 and abs((cx,cy)[j]-station)<=tol
                    # A shared axis can run through an eccentric column. Prove contact
                    # and both source faces independently of the dimension baseline.
                    width=row.get('wallTotalWidth') or 0
                    contact=(width>0 and b[0][i]+width/2-1<=pos<=b[1][i]-width/2+1
                             and min(abs(b[0][j]-w[1]),abs(b[1][j]-w[0]))<=1
                             and span[0]-tol<=(cx,cy)[j]<=span[1]+tol
                             and source[ch].get('closed') and len(source[ch].get('vertices',[]))==4
                             and not any(source[ch].get('bulges') or ()))
                    if not (edge or contact):continue
                    cols=[c for c in reopened.values() if active(c,'TDbColumn') and c.get('bounds')
                          and all(math.dist(p[:2],q[:2])<=tol for p,q in zip(c['bounds'],b))]
                    if len(cols)==1:
                        return dict(wall=wh,column=ch,actualColumn=cols[0]['handle'],axis=ah,offsetMM=(cx,cy)[i]-pos,
                            label=label['handle'],dimension=dim['handle'],station=hits[0],positionMM=pos)
            original = line(source.get(ah, {}))
            if not same(span, original) or min(span[1], w[1])-max(span[0], w[0]) < 100:
                continue
            for ext, (lo, hi) in lines.items():
                if (min(hi, span[1])-max(lo, span[0]) >= -tol and
                        min(abs(lo-anchor), abs(hi-anchor)) <= tol and
                        min(lo, span[0])-tol <= station <= max(hi, span[1])+tol):
                    return dict(wall=wh, sourceAxis=ah, extension=ext, label=label["handle"],
                                dimension=dim["handle"], station=hits[0], positionMM=pos)
    return None


def _control_span(entry, source, model, env, chains, side):
    """Adopt a signed original grid offset only with both actual complete dimension tiers."""
    idx = 1 if side in ("west", "east") else 0
    along = 1-idx
    lo, hi = (env["ymin"],env["ymax"]) if idx else (env["xmin"],env["xmax"])
    x0, x1 = (env["xmin"],env["xmax"]) if idx else (env["ymin"],env["ymax"])
    if not entry.get("evidenceRef") or entry.get("basis") != "user-confirmed":
        raise ValueError("缺原轴采用依据")
    ends = []
    for h, wh, offset, expected in zip(entry["axes"], entry["walls"], entry["offsetsMM"], (lo, hi), strict=True):
        if type(offset) not in (int,float) or not math.isfinite(offset):
            raise ValueError("偏距未量化")
        line = source[h]
        wall = source[wh]
        if wall.get("type") != "TDbWall" or line.get("type") != "AcDbLine":
            raise ValueError("原始控制对象类型不符")
        for data in (source, model):
            w = data[wh]
            ax = data[h]
            if (w.get("type") != "TDbWall" or ax.get("type") != "AcDbLine"
                    or ax.get("layer") != "A-DOTE" or ax.get("visibleForPlot") is not True):
                raise ValueError("原轴未按独立轴保留")
            pts = ax.get("vertices", [])
            if (len(pts) != 2 or any(abs(p[idx]-expected-offset) > .1 for p in pts)
                    or min(p[along] for p in pts) > x0+.1 or max(p[along] for p in pts) < x1-.1):
                raise ValueError("实际轴位、偏距或有效轴段不符")
            a,b = w["wallStart"],w["wallEnd"]
            if (max(abs(p[idx]-expected) for p in (a,b)) > .1 or abs(a[along]-b[along]) < 1
                    or abs(offset) > min(w["wallLeft"],w["wallRight"])):
                raise ValueError("实际外墙基线或偏距超出核定范围")
        ends.append(float(line["vertices"][0][idx]))
    matched = {}
    for c in chains:
        pts = c["stations"]
        if not pts or len(pts) != len(c["values"])+1:
            continue
        if pts[0] > pts[-1]:
            pts = pts[::-1]
            values = c["values"][::-1]
        else:
            values = c["values"]
        if (max(abs(pts[0]-ends[0]), abs(pts[-1]-ends[1])) <= .1
                and all(v>0 and abs(b-a-v) <= .1 for a,b,v in zip(pts,pts[1:],values))
                and model[c["handle"]].get("visibleForPlot") is True):
            role = "overall" if len(pts)==2 else "axes"
            if role in matched:
                raise ValueError("同侧同范围尺寸角色不唯一")
            matched[role] = c["handle"]
    if set(matched) != {"overall","axes"}:
        raise ValueError("缺少对应原轴的首道、第二道真实测站")
    return dict(ends=ends, axisHandles=entry["axes"],wallHandles=entry["walls"],
                offsetsMM=entry["offsetsMM"], dimensions=matched,
                totalMM=round(ends[1]-ends[0], 2), evidenceRef=entry["evidenceRef"])
