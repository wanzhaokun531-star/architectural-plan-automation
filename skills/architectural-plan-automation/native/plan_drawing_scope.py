"""Check reopened drawing objects against independently adopted source geometry."""
import json
import math
from pathlib import Path
from collections import Counter
from caption_clearance import face_offset
from plan_runtime_identity import digest,read

DIMENSION_LAYERS={"total":"A-AXIS","axes":"A-AXIS","axis":"A-AXIS","opening":"PUB_DIM",
                  "recessed-opening":"PUB_DIM","column-width":"PUB_DIM","column-depth":"PUB_DIM",
                  "roof-detail":"PUB_DIM","edge":"PUB_DIM","local":"PUB_DIM"}

def near(a,b,tol=.02):
    return len(a)>=2 and len(b)>=2 and math.dist(a[:2],b[:2])<=tol

def _column_matches_footprint(row, expected_verts, expected_center):
    verts = row.get("vertices", [])
    if row.get("closed") and len(verts) == len(expected_verts) and all(near(a, b, tol=.05) for a, b in zip(verts, expected_verts)):
        return True
    bounds = row.get("bounds")
    if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2 and expected_verts:
        ex = [v[0] for v in expected_verts]
        ey = [v[1] for v in expected_verts]
        ax0, ay0 = min(bounds[0][0], bounds[1][0]), min(bounds[0][1], bounds[1][1])
        ax1, ay1 = max(bounds[0][0], bounds[1][0]), max(bounds[0][1], bounds[1][1])
        if (abs(ax0 - min(ex)) <= .05 and abs(ax1 - max(ex)) <= .05
                and abs(ay0 - min(ey)) <= .05 and abs(ay1 - max(ey)) <= .05):
            if not expected_center or (abs((ax0 + ax1) * 0.5 - expected_center[0]) <= .05 and abs((ay0 + ay1) * 0.5 - expected_center[1]) <= .05):
                return True
    return False

def textparts(r):
    return [p for p in r.get("parts",[]) if p["kind"]=="text"]


def folded_end(r,expected,connectors):
    anchor=expected["anchor"];base=expected["centre"];radius=expected["diameter"]/2
    k=0 if abs(anchor[0]-base[0])>=abs(anchor[1]-base[1]) else 1
    links=[p for p in r.get("parts",[]) if p["kind"]=="line"]
    circles=[p for p in r.get("parts",[]) if p["kind"]=="circle" and abs(p["radius"]-radius)<.02]
    if len(links)!=1 or len(circles)!=1:return False
    c=circles[0]["center"];start,end=links[0]["a"],links[0]["b"]
    if abs(math.dist(start,c)-radius)<.02:start,end=end,start
    if abs(c[k]-base[k])>.02 or abs(start[1-k]-anchor[1-k])>.02:return False
    if abs(math.dist(end,c)-radius)>.02 or abs(abs(start[0]-c[0])-abs(start[1]-c[1]))>.02:return False
    if abs(math.dist(start,end)+radius-math.dist(start,c))>.02:return False
    return any((near(a,anchor) and near(z,start)) or (near(z,anchor) and near(a,start)) for a,z in connectors)

def dimension_matches(row,expected):
    g=row.get("grips",[])
    if "stations" in expected:
        seq=expected["stations"];n=len(seq)-1;k=expected["direction"]
        if n<1 or len(g) not in (2*n+3,2*n+6):return False
        points=g[2:3+n];normal=expected["wallNormal"]
        if (g[0][1-k]-normal)*expected["sideSign"]<=0:return False
        if abs(g[0][1-k]-normal)>expected["searchRadius"]:return False
        return (max(p[1-k] for p in points)-min(p[1-k] for p in points)<.02 and
                all(abs(a-b)<.02 for a,b in zip(sorted(p[k] for p in points),sorted(seq))))
    pts=expected["points"];n=len(pts)-1
    if n<1 or len(g) not in (2*n+3,2*n+6):return False
    actual=g[2:3+n]
    baseline=expected.get("baseline")
    if baseline and not (near(g[0],baseline) or near(g[1],baseline)):return False
    return any(all(near(a,b) for a,b in zip(actual,order)) for order in (pts,list(reversed(pts))))

def assess(folder,basis,original):
    receipt=read(folder/"result.json")
    if digest(original)!=basis["sourceSHA256"] or digest(folder/"model.jsonl")!=receipt["products"]["model.jsonl"]:
        raise ValueError("复核依据或独立重开记录指纹不符")
    with (folder/"model.jsonl").open(encoding="utf-8-sig") as stream:roots={r["handle"]:r for r in map(json.loads,stream)}
    bytype={}
    for r in roots.values():bytype.setdefault(r["type"],[]).append(r)
    findings=[];repairs=[];used=set()
    def issue(kind,key,view,detail):
        findings.append(dict(check=kind,object=key,view=view,detail=detail))
    def layer(r,expected,key,view,aci=None):
        if r["layer"]!=expected or (aci is not None and r["layerACI"]!=aci):
            issue("layer",key,view,r["layer"]+" → "+expected)
            if r["layer"]!=expected:repairs.append(["layer",r["handle"],r["type"],expected])
    if bytype.get("TDbDimension2") or basis.get("dimensions"):
        file = folder / "textstyles.json"
        if not file.exists() or receipt["products"].get(file.name) != digest(file):
            issue("dimension-text-style-width", "_TCH_DIM", None, "缺少同版文字样式表")
        elif abs(read(file).get("_TCH_DIM", {}).get("width", 0) - .7) > .00001:
            issue("dimension-text-style-width", "_TCH_DIM", None, "样式表宽度因子应为 0.7")
    for r in bytype.get("TDbDimension2", []):
        styles = r.get("dimensionStyles", [])
        widths = r.get("dimensionWidths", [])
        if not widths or len(styles) != len(widths) or any(
                style != "_TCH_DIM" or abs(width - .7) > .00001 for style, width in zip(styles, widths)):
            issue("dimension-text-style-width", r["handle"], None, "尺寸分段应引用 _TCH_DIM，宽度因子 0.7")
    target_cap_h = float(basis.get("openingTextHeightMM", 2.5))
    for r in bytype.get("TDbOpening", []):
        texts = textparts(r)
        if not texts and not r.get("openingLabel"):
            continue
        if abs(r.get("openingTextHeight", 0) - target_cap_h) > .00001:
            issue("opening-property-height", r["handle"], None, f"门窗特性文字高度应为 {target_cap_h:g}")
        scale = r.get("openingScale", 0)
        if scale <= 0 or len(texts) != 1 or abs(texts[0]["height"] / scale - target_cap_h) > .0002:
            issue("opening-paper-height", r["handle"], None, f"门窗编号有效纸面字高应为 {target_cap_h:g} mm")
        if r.get("openingTextStyle") and r["openingTextStyle"].upper() != "_TCH_WINDOW":
            issue("opening-property-style", r["handle"], None, f"门窗特性文字样式应为 _TCH_WINDOW，当前为 {r['openingTextStyle']}")
        if r.get("openingTextLayer") and r["openingTextLayer"].upper() != "A-WINDOW-TEXT":
            issue("opening-property-layer", r["handle"], None, f"门窗特性文字图层应为 A-WINDOW-TEXT，当前为 {r['openingTextLayer']}")
    for e in basis.get("layers",[]):
        h=e["handle"];r=roots.get(h)
        if r is None or r["type"]!=e["type"]:issue("source-object",h,e.get("view"),"源对象缺失或类型变化");continue
        layer(r,e["layer"],h,e.get("view"),e.get("aci"))
    for e in basis.get("dimensions",[]):
        want=DIMENSION_LAYERS[e["role"]];v=e["view"];key=e["key"]
        matches=[r for r in bytype.get("TDbDimension2",[]) if dimension_matches(r,e)]
        if len(matches)!=1:issue("dimension-geometry",key,v,"对应原生尺寸链数 "+str(len(matches)));continue
        r=matches[0]
        if r["handle"] in used:issue("duplicate-dimension-binding",key,v,r["handle"]);continue
        used.add(r["handle"]);layer(r,want,r["handle"],v,3 if want=="A-AXIS" else 25)
        if e.get("scale") is not None and r.get("dimensionScale") is not None:
            if abs(float(r["dimensionScale"]) - float(e["scale"])) > 0.1:
                issue("dimension-scale", key, v, f"尺寸比例应为 1:{e['scale']:g}，实际为 1:{r['dimensionScale']:g}")
        if e.get("fixedExtLen") is not None and "dimensionFixedExtOn" in r:
            if (not r.get("dimensionFixedExtOn")) or abs(float(r.get("dimensionFixedExtLen", 0.0)) - float(e["fixedExtLen"])) > 1.0:
                issue("dimension-fixed-ext", key, v, f"定长尺寸界线应为 {e['fixedExtLen']:g} mm，实际 on={r.get('dimensionFixedExtOn')} len={r.get('dimensionFixedExtLen')}")
    if not basis.get("allowSplitOpeningChains"):
        opening_dims = [e for e in basis.get("dimensions", []) if e.get("role") == "opening" and e.get("points") and e.get("baseline")]
        for i, a in enumerate(opening_dims):
            for b in opening_dims[i + 1:]:
                if a.get("view") != b.get("view"):
                    continue
                pa0, pa1 = a["points"][0], a["points"][-1]
                pb0, pb1 = b["points"][0], b["points"][-1]
                horiz_a = abs(pa1[1] - pa0[1]) < 0.05
                horiz_b = abs(pb1[1] - pb0[1]) < 0.05
                if horiz_a != horiz_b:
                    continue
                cross = 1 if horiz_a else 0
                if abs(a["baseline"][cross] - b["baseline"][cross]) > 0.5:
                    continue
                if any(near(u, w, tol=0.5) for u in (pa0, pa1) for w in (pb0, pb1)):
                    issue("split-opening-dimension-chain", f"{a['key']}+{b['key']}", a.get("view"), "同侧相邻有门窗开间的第三道洞口尺寸应合并为连续整链，不得在中间轴线断开")
    connectors=[r["vertices"] for typ in ("AcDbLine","AcDbPolyline") for r in bytype.get(typ,[])
                if r["layer"]=="A-AXIS" and not r.get("closed") and len(r.get("vertices",[]))==2]
    for e in basis.get("axes",[]):
        candidates=[r for r in bytype.get("TDbAxisLabelSet",[]) if any(p["kind"]=="circle" and near(p["center"],e["centre"])
                    and abs(2*p["radius"]-e["diameter"])<.02 for p in r.get("parts",[]))]
        matches=[r for r in candidates if any(p["value"]==e["number"] for p in textparts(r))
                 and any(near(p,e["anchor"]) for p in r.get("grips",[]))]
        if not matches and e.get("allowFold",True):
            matches=[r for r in bytype.get("TDbAxisLabelSet",[]) if any(p["value"]==e["number"] for p in textparts(r)) and folded_end(r,e,connectors)]
        if len(matches)!=1:issue("axis-end",e["number"],e["view"],"应有轴圈、引线轴端或编号不符 "+str(e["centre"]))
    for e in basis.get("captions",[]):
        h=e["handle"];v=e["view"];r=roots.get(h,{});texts=textparts(r);grips=r.get("grips",[])
        for spec_key, read_key, label in (
            ("expectedWidthMM", "openingWidth", "洞口宽度"),
            ("expectedWidth1MM", "cornerWidth1", "转角窗宽1"),
            ("expectedWidth2MM", "cornerWidth2", "转角窗宽2"),
            ("expectedHeightMM", "openingHeight", "洞口高度"),
            ("expectedWinSillMM", "openingWinSill", "窗台高度"),
            ("expectedDoorSillMM", "openingDoorSill", "门槛高度"),
        ):
            if e.get(spec_key) is not None:
                expected_val = float(e[spec_key])
                actual_val = r.get(read_key)
                if actual_val is None or abs(float(actual_val) - expected_val) > 1.0:
                    issue("opening-size", h, v, f"{label}不符: {actual_val} != {expected_val}")
        if e["number"]=="":
            if texts or r.get("type")!="TDbOpening":issue("opening-number",h,v,"未编号构件与源不符")
            continue
        if len(texts)!=1 or r.get("openingLabel")!=e["number"] or texts[0]["value"]!=e["number"] or len(grips)<3:
            issue("opening-number",h,v,"编号、对象或原生夹点不符");continue
        t=texts[0];a,z=e["endpoints"];axis=0 if abs(a[0]-z[0])>=abs(a[1]-z[1]) else 1;cross=1-axis
        if not any(near(grips[1],p) and near(grips[2],q) for p,q in [(a,z),(z,a)]):
            issue("opening-geometry",h,v,"洞口测点变化");continue
        lo,hi=t["bounds"];mid=[(x+y)/2 for x,y in zip(a,z)];center=[(x+y)/2 for x,y in zip(lo,hi)]
        if abs(t["width"]-.65)>.001:
            issue("opening-width",h,v,str(t["width"])+" → 0.65")
        if (t["style"].upper()!="_TCH_WINDOW" or t["layer"].upper()!="A-WINDOW-TEXT"
                or (t.get("font") or "").lower()!="simplex" or (t.get("bigfont") or "").lower()!="gbcbig"
                or abs(t["height"]-target_cap_h*r.get("openingScale", 0))>.02
                or abs(math.sin(t["rotation"]-math.atan2(z[1]-a[1],z[0]-a[0])))>.001):
            issue("opening-typeface-or-direction",h,v,"实际文字样式、方向或图层不符")
        arcs=[p["middle"][cross]-mid[cross] for p in r.get("parts",[]) if p["kind"]=="arc"]
        side=e.get("side")
        if e["kind"]=="door" and arcs:
            if min(arcs)*max(arcs)<=0:issue("opening-side",h,v,"开启弧朝向不唯一");continue
            side=-1 if arcs[0]>0 else 1
        if side not in (-1,1):issue("opening-side",h,v,"缺侧别依据");continue
        target=list(mid);half=(hi[cross]-lo[cross])/2
        try:
            face = face_offset(r, bytype.get("TDbWall", []), mid, axis, side)
        except ValueError as exc:
            issue("opening-clearance-reference",h,v,str(exc))
            continue
        target[cross]+=side*(face+120.0+half)
        adopted=e.get("approvedAlong")
        if adopted:
            other=roots.get(adopted.get("other"),{})
            other_text=textparts(other)
            if (not adopted.get("reason") or other.get("type")!="TDbOpening" or other is r
                    or len(other_text)!=1 or not math.isfinite(adopted.get("modelUnits",float("nan")))):
                raise ValueError("门号沿墙错位缺少本项目采用或相邻洞口依据")
            target[axis]+=adopted["modelUnits"]
            left,right=other_text[0]["bounds"]
            if all(min(hi[i],right[i])-max(lo[i],left[i])>.02 for i in (0,1)):
                issue("opening-collision",h,v,"批准错位后仍与相邻门号相压")
        if not near(center,target):
            issue("opening-placement",h,v,"洞口中点、开启侧或净距偏差")
            repairs.append(["caption",h,"TDbOpening",target[0]-center[0],target[1]-center[1]])
    col_lines=[t["vertices"] for typ in ("AcDbLine","AcDbPolyline") for t in bytype.get(typ,[])
               if t["layer"]=="A-DOTE" and not t.get("closed") and len(t.get("vertices",[]))==2]
    for e in basis.get("columns",[]):
        r=roots.get(e["handle"],{})
        if r.get("type")!="TDbColumn":
            matched_cols=[c for c in bytype.get("TDbColumn",[]) if _column_matches_footprint(c,e["vertices"],e.get("center"))]
            if len(matched_cols)==1:
                r=matched_cols[0]
        ctr=e["center"];verts=r.get("vertices",[])
        if r.get("type")!="TDbColumn" and not e.get("allowNonNative"):
            issue("column-native-type",e["handle"],e.get("view"),f"柱对象应为天正原生 TDbColumn，当前为 {r.get('type') or '缺失'}")
        outline=_column_matches_footprint(r,e["vertices"],ctr)
        if not outline:
            issue("column-outline",e["handle"],e["view"],"闭合原柱边线变化")
        for k in (0,1):
            if not any(all(abs(p[k]-ctr[k])<.02 for p in seg) and
                       min(p[1-k] for p in seg)-.02<=ctr[1-k]<=max(p[1-k] for p in seg)+.02 for seg in col_lines):
                issue("column-axis",e["handle"],e["view"],"缺柱心方向 "+str(k))
                if outline and len(verts)==4:
                    repairs.append(["column-axis",r["handle"],r["type"],k,ctr[0],ctr[1]])
    for roof in basis.get("roofs",[]):
        from shapely.geometry import LineString,Polygon
        v=roof["view"];shape=roots.get(roof["body"],{})
        if shape.get("type")!="TDbSlopeRoof":issue("roof-body",roof["body"],v,"屋面本体缺失")
        level=roof.get("arrival")
        if level and not any(any(near(pt,level["tip"]) for pt in r.get("grips",[]))
                    and any(t["value"]==level["value"] for t in textparts(r)) for r in bytype.get("TDbSymbElevation",[])):
            issue("roof-arrival",roof["body"],v,"楼梯到达标高或尖点不符")
        arrows=[]
        for r in bytype.get("AcDbPolyline",[]):
            p=r.get("vertices",[])
            if r["layer"]=="DIM_SYMB" and len(p)==5 and near(p[1],p[3]) and not near(p[0],p[1]):arrows.append(LineString(p[:2]))
        for i,face in enumerate(roof.get("faces",[])):
            if not any(Polygon(face).buffer(.02).contains(a) for a in arrows):issue("roof-slope",str(i+1),v,"坡面缺坡向箭头")
        note_types=("AcDbText","TDbText","AcDbMText")
        for note in roof.get("notes",[]):
            if not any(t["value"]==note for typ in note_types for r in bytype.get(typ,[]) for t in textparts(r)):issue("roof-note",roof["body"],v,note)
    # The expected roof is identified by its sheet, even if its annotation list omitted a whole side.
    for view, layout in enumerate(basis.get("layouts", []), 1):
        if "屋顶" not in layout and "屋面" not in layout:
            continue
        dims = [r for r in basis.get("dimensions", []) if r.get("view") == view and r.get("points") and r.get("baseline")]
        axes = [r for r in basis.get("axes", []) if r.get("view") == view]
        exemptions = {row["side"]: row for row in basis.get("perimeterExemptions", [])
                      if row.get("view") == view and row.get("reason")}
        for side in ("S", "N", "W", "E"):
            if side in exemptions:
                continue
            horizontal = side in "SN"
            cross = 1 if horizontal else 0
            sign = 1 if side in "NE" else -1
            sides = [d["role"] for d in dims if abs(d["points"][-1][cross]-d["points"][0][cross])<.02
                     and (d["baseline"][cross]-d["points"][0][cross])*sign > .02]
            axis_end = any((a["centre"][cross]-a["anchor"][cross])*sign >
                           abs(a["centre"][1-cross]-a["anchor"][1-cross]) for a in axes)
            if not axis_end or not {"axes","total"}.issubset(sides) or not {"edge","roof-detail","opening"}.intersection(sides):
                issue("roof-perimeter-coverage", layout, view, side+"侧缺应有轴端或外围尺寸道次")
    for panel in basis.get("perimeterCoverage", []):
        view = panel["view"]
        required_dims = {(r["view"], r["key"]) for r in basis.get("dimensions", [])}
        required_axes = {(r["view"], r["key"], r["number"]) for r in basis.get("axes", [])}
        for side, requirements in panel["sides"].items():
            for key in requirements["dimensions"]:
                if (view, key) not in required_dims:
                    issue("perimeter-missing-chain", key, view, side)
            for number in requirements["axes"]:
                key = f"{view}-{side}-{number}"
                if (view, key, number) not in required_axes:
                    issue("perimeter-missing-axis", key, view, side)
    allowed_col_non_native = set(basis.get("allowedColumnNonNativeHandles", []))
    allowed_layer0 = set(basis.get("allowedLayer0Handles", []))
    require_l0 = bool(basis.get("requireZeroLayerAccounting", False))
    l0_count = 0
    l0_250_count = 0
    col_non_native_count = 0
    for r in roots.values():
        h = r.get("handle")
        if r.get("layer") == "A-COLUMN" and r.get("type") != "TDbColumn" and h not in allowed_col_non_native:
            col_non_native_count += 1
            issue("column-non-native-entity", h, None, f"A-COLUMN 图层存在非天正原生柱对象 {r['type']}")
        if r.get("layer") == "0":
            l0_count += 1
            if h not in allowed_layer0:
                if r.get("aci") == 250:
                    l0_250_count += 1
                    issue("layer-0-override-residual", h, None, f"模型空间 0 层残留 ACI 250 未归层对象 {r['type']}")
                elif require_l0:
                    issue("layer-0-unaccounted", h, None, f"模型空间 0 层残留未登记对象 {r['type']} (ACI={r.get('aci')})")

    return dict(sourceSHA256=basis["sourceSHA256"],drawingSHA256=receipt["sourceSHA256"],
                scope={k:len(basis.get(k,[])) for k in ("layers","dimensions","axes","captions","columns","roofs")},
                modelAudit={
                    "layer0Count": l0_count,
                    "layer0Override250Count": l0_250_count,
                    "nonNativeColumnLayerCount": col_non_native_count,
                    "nativeColumnCount": len(bytype.get("TDbColumn", [])),
                },
                counts=dict(Counter(x["check"] for x in findings)),issues=findings,repairs=repairs)
