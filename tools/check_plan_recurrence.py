"""Read-only supplement for a daily plan bundle. Never grants publication."""
import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

NATIVE = Path(__file__).resolve().parents[1] / "skills/architectural-plan-automation/native"
sys.path.insert(0, str(NATIVE))
from ac_room_coverage import required_room
from daily_details import measure_doors
from source_bound_draw import apply_short_dimension_avoidance


def load(path):
    return path.read_text(encoding="utf-8-sig")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def check(path, expected):
    if not expected or digest(path) != expected.upper():
        raise ValueError(f"凭据不匹配 {path}")


def needs_ac(name):
    name = re.sub(r"\s+", "", unicodedata.normalize("NFKC", name))
    if "挑空" in name or "上空" in name:
        return False
    return required_room(name) or any(required_room(x) for x in re.split(r"[+/、&兼及()]", name))


def inside(point, bounds):
    return all(bounds[0][i] - .1 <= point[i] <= bounds[1][i] + .1 for i in (0, 1))


def covered(a, b, axes):
    # Both sides of a break must meet. A nearby parallel wall cannot fill a gap.
    i = int(abs(b[1]-a[1]) > abs(b[0]-a[0]))
    j = 1-i
    if abs(b[j]-a[j]) > .1:
        return False
    lo, hi = sorted((a[i], b[i]))
    spans = [sorted((p[i], q[i])) for p, q in axes
             if max(abs(p[j]-a[j]), abs(q[j]-a[j])) <= .1]
    for u, v in sorted(spans):
        if u <= lo + .1:
            lo = max(lo, v)
    return lo >= hi - .1


def rail_missing(point, rails, axes):
    # Parallel L outlines enclosing the void label. Return a proposed centre,
    # never modify the DWG or infer a beam from a railing.
    corners = []
    for h, vs in rails:
        for a,b,c in zip(vs,vs[1:],vs[2:]):
            if abs(a[1]-b[1]) > .1:
                a,c = c,a
            if (abs(a[1]-b[1]) > .1 or abs(c[0]-b[0]) > .1 or
                    not all(min(a[i],c[i]) < point[i] < max(a[i],c[i]) for i in (0,1))):
                continue
            corners.append((h,a,b,c))
    results = []
    for idx,(h,a,b,c) in enumerate(corners):
        for k,d,e,f in corners[idx+1:]:
            dx,dy = abs(b[0]-e[0]),abs(b[1]-e[1])
            if h == k or not (1 < dx <= 500 and abs(dx-dy) < .1):
                continue
            if abs(a[0]-d[0]) > 1 or abs(c[1]-f[1]) > 1:
                continue
            mid = [[round((u[i]+v[i])/2,3) for i in (0,1)] for u,v in ((a,d),(b,e),(c,f))]
            # Only require the shared straight run up to the inner corner.
            x,y = mid[1]
            x1 = min((b[0], e[0]), key=lambda v:abs(v-a[0]))
            y1 = min((b[1], e[1]), key=lambda v:abs(v-c[1]))
            missing = [direction for direction,p,q in (
                ("横",mid[0],[x1,y]),("纵",mid[2],[x,y1])) if not covered(p,q,axes)]
            if missing:
                results.append(dict(handles=[h,k], tentative=mid, missing=missing))
    return results


def dim_offsets(row):
    g = row.get("grips", [])
    if len(g)<2 or not row.get("dimensionSegments"):
        return None
    dx,dy = (g[1][i]-g[0][i] for i in (0,1))
    length = math.hypot(dx,dy)
    if length < .01:
        return None
    return [round(((p[1]-g[0][1])*dx-(p[0]-g[0][0])*dy)/length,2)
            for s in row["dimensionSegments"] for p in (s["textPosition"],)]


def frozen_label_positions(row, basis):
    """Compare a complete measured chain against the frozen layout, never by count only."""
    segs=row.get("dimensionSegments") or []
    n=len(segs)
    g=row.get("grips") or []
    if n==0 or len(g)<n+3:return False
    candidates=[c for c in basis.get("dimensions",[]) if
        len(c.get("points",[]))==n+1 and c.get("fromSegmentCenter") and
        c.get("baseline") and math.dist(c["baseline"][:2],g[0][:2])<.1 and
        all(math.dist(p[:2],q[:2])<.1 for p,q in zip(c["points"],g[2:]))]
    if len(candidates)!=1:return False
    c=candidates[0]
    if any(len(c.get(key) or [])!=n for key in ("textAlongMM","textNormalMM")):return False
    k=int(c.get("orientation")=="vertical")
    for i,seg in enumerate(segs):
        pos=seg.get("textPosition")
        if not pos:return False
        along=(g[i+2][k]+g[i+3][k])/2+c["textAlongMM"][i]
        normal=g[0][1-k]+(1-2*k)*c["textNormalMM"][i]
        if abs(pos[k]-along)>.1 or abs(pos[1-k]-normal)>.1:return False
    return True


def inspect(plan, basis, facts, source, model=None, ac=None, prepared=None):
    findings = []
    def flag(code, obj, **kwargs):
        findings.append(dict(code=code, object=obj, **kwargs))
    final = model is not None
    rows = model if final else source
    by = {v["handle"]: v for v in rows}
    layers = {r["h"]: r["layer"] for r in plan.get("layers",[])}
    stairs = basis.get("constructionDepth",{}).get("stairs",[])
    jobs = [v for k in ("nativeFlights","multiFlights","stairJobs") for v in plan.get(k,[])]
    for job in jobs:
        if job.get('kind')!='TRStair' or final:
            continue
        count=job.get('first',0)+job.get('second',0)
        if count and job.get('rise'):
            total=count*round(job['rise']/count,2)
            if abs(total-job['rise'])>.01:
                flag('STAIR_RISER_ROUNDING',job.get('key'),count=count,estimatedRise=round(total,3),rise=job['rise'])
    types = ("TDbRectStair","TDbArcStair","TDbMultiStair")
    def layer(r):
        return r["layer"] if final else layers.get(r["handle"],r["layer"])
    def center(v):
        return [(a+b)/2 for a,b in zip(*v["bounds"])][:2]
    heights = {str(f["floor"]):f.get("targetMM") for f in basis.get("wallHeights",{}).get("floors",[])}
    origins = basis.get("constructionDepth",{}).get("floorOrigins",{})
    line_sets = {}
    for st in stairs:
        box = st["bounds"]
        native = [r for r in rows if r["type"] in types and inside(center(r),box)]
        lines = [r["handle"] for r in rows if layer(r)=="A-楼梯" and r["type"]=="AcDbLine"
                 and inside(center(r),box)]
        matches = [j for j in jobs if str(j.get("floor"))==str(st["floor"]) and (
            j.get("key")==st.get("key") or set(j.get("members",[])).intersection(lines))]
        if not native and (final or not matches):
            flag("STAIR_NATIVE",st["key"],floor=st["floor"],lines=lines)
        floor = str(st["floor"])
        if floor in origins and heights.get(floor) and len(lines)>=5:
            origin = origins[floor]
            def relative(p):
                return tuple(round(p[i]-origin[i],1) for i in (0,1))
            shape = tuple(sorted(tuple(sorted(map(relative,by[h]["bounds"]))) for h in lines))
            other = line_sets.get(shape)
            if other and heights[other] != heights[floor]:
                flag("STAIR_REPEAT_REVIEW", st["key"], floors=[other,floor],
                     heights=[heights[other],heights[floor]], count=len(lines))
            line_sets[shape]=floor
        if final and native and len(lines)>=5:
            flag("STAIR_REMAINS_REVIEW",st["key"],lines=lines)
    outside = [r["handle"] for r in rows if layer(r)=="A-楼梯" and r["type"]=="AcDbLine"
               and not any(inside(center(r),s["bounds"]) for s in stairs)]
    from daily_space import level_change_matches
    for item in (basis.get('dailyDetails') or {}).get('levelChanges',[]):
        measured={h:dict(by[h],layer=layer(by[h])) for h in item['geometry'] if h in by}
        if level_change_matches(item,measured) and set(measured)<=set(outside):
            outside=[h for h in outside if h not in measured]
        else:
            flag('STAIR_LEVEL_CHANGE',item['location'],floor=item['floor'])
    if len(outside)>=5:
        flag("STAIR_INVENTORY","未登记梯线",lines=outside)

    # A missing/renamed source room must not erase its independent check.
    rooms = {r["h"]:r for r in plan.get("rooms",[])}
    for r in source:
        if r["type"] not in ("AcDbText","AcDbMText","TDbText"):
            continue
        g=r.get("geometry",{})
        name=g.get("value") or "".join(t.get("value","") for t in g.get("children",[]))
        if not name or len(name)>32 or g.get("visibleForPlot") is False:
            continue
        target=rooms.get(r["handle"],{}).get("name","")
        if needs_ac(name) and not needs_ac(target):
            flag("AC_SOURCE_ROOM",r["handle"],room=name)
        if name.strip() in ("挑空","客厅上空") and not any(x in target for x in ("上空","挑空")):
            flag("VOID_SOURCE_ROOM",r["handle"],room=name)
    systems = (basis.get("indoorAC") or {}).get("systems",[])
    declared={(t.get('handle'),str(t.get('floor'))) for s in systems for t in s.get('rooms',[])}
    devices = defaultdict(list)
    for room in plan.get("rooms",[]):
        h,name = room["h"],room["name"]
        if (h,str(room['floor'])) not in declared and not needs_ac(name):
            continue
        def match(v):
            return any(t.get("handle")==h and str(t["floor"])==str(room["floor"]) for t in v["rooms"])
        choices = [s for s in systems if match(s)]
        if len(choices)!=1 or not choices[0].get("candidates") or choices[0].get("pendingNonThroughWall"):
            flag("AC_MISSING",h,room=name,floor=room["floor"])
        elif len(choices[0]["rooms"])!=1:
            flag("AC_SHARED_REVIEW",h,room=name,floor=room["floor"])
        if final:
            valid = [r for r in (ac or {}).get("roomDiagnostics",[]) if match(r) and r["status"]=="verified"]
            if len(valid)!=1 or any(valid[0].get(k) not in by for k in ("indoorHandle","outdoorHandle")):
                flag("AC_UNVERIFIED",h,room=name)
            else:
                devices[valid[0]["indoorHandle"]].append(h)
    for device,handles in devices.items():
        if len(handles)>1:
            flag("AC_REUSED",device,rooms=handles)

    rails = [(r["handle"], r.get("vertices") or r.get("geometry",{}).get("vertices",[]))
             for r in rows if layer(r)=="A-栏杆" and r["type"]=="AcDbPolyline"]
    axes = [] if final else [(d["a"],d["b"]) for d in plan.get("lines",[]) if d.get("layer","A-DOTE")=="A-DOTE"]
    for r in rows:
        if layer(r)=="A-DOTE" and r["type"]=="AcDbLine" and r.get("visibleForPlot",True):
            g=r.get("geometry",{})
            pair=r.get("vertices") or [g.get("a"),g.get("b")]
            if len(pair)==2 and all(pair):
                axes.append(pair)
    for room in plan.get("rooms",[]):
        if "挑空" not in room["name"] and "上空" not in room["name"]:
            continue
        for item in rail_missing(room["center"],rails,axes):
            flag("VOID_AXIS",room["h"],**item)
    if prepared is not None:
        chains = prepared["dimensions"]
    elif plan.get("autoShortDimensionAvoidance",True):
        chains,_ = apply_short_dimension_avoidance(plan["dimensions"],plan.get("shortDimensionThresholdMM",600),axes=plan.get("axes",[]))
    else:
        chains = plan["dimensions"]
    for chain in chains:
        normal = chain.get("textNormalMM") or []
        if not final and normal and min(normal)<0<max(normal):
            flag("DIM_MIXED",chain["key"],offsets=normal)
        if chain.get("oppositeText"):
            flag("DIM_FLIP",chain["key"],indices=chain["oppositeText"])
        if any(any(chain.get(k,[])) for k in ("textAlongMM","textNormalMM")):
            reference=[c for c in basis.get("dimensions",[]) if c.get("key")==chain.get("key")]
            if not (final and len(reference)==1 and all(reference[0].get(k)==chain.get(k) for k in
                ("points","baseline","textAlongMM","textNormalMM","fromSegmentCenter")) and
                any(frozen_label_positions(r,{"dimensions":reference}) for r in rows if r["type"]=="TDbDimension2")):
                flag("DIM_OVERRIDE",chain["key"])
    if final:
        for r in rows:
            if r["type"]!="TDbDimension2":
                continue
            offsets = dim_offsets(r)
            if not offsets:
                flag("DIM_UNKNOWN",r["handle"])
            elif min(offsets)<-.1 and max(offsets)>.1:
                flag("DIM_MIXED",r["handle"],offsets=offsets)
            elif frozen_label_positions(r,basis):
                continue  # Separate real-print collision review remains required.
            moved = [s.get("segIndex") for s in r.get("dimensionSegments",[])
                     if s.get("usingDefaultTextPosition") is False]
            if moved:
                flag("DIM_NONDEFAULT",r["handle"],indices=moved)
    # Use final opening endpoints also before generation, including centre-anchored widening.
    caps = {c["handle"]:c for c in plan["captions"] if c.get("kind")=="door"}
    projected = dict(by)
    if not final:
        updates = {c["handle"]:c for c in plan.get("openingUpdates",[]) if c.get("width")}
        for h,c in caps.items():
            if h in by and c.get("endpoints") and len(by[h].get("grips",[]))>=3:
                projected[h]=dict(by[h],grips=by[h]["grips"][:1]+c["endpoints"])
            if h in updates and h in by:
                ends = projected[h].get("grips",[])[1:3]
                if len(ends)!=2 or abs(math.dist(ends[0][:2],ends[1][:2])-updates[h]["width"])>.1:
                    flag("JAMB_STALE_ENDPOINTS",h)
    measured = measure_doors(list(projected.values()), list(caps.values()))
    for h,door in facts["openings"]["doors"].items():
        if door.get("type")!="ordinary":
            continue
        z = measured.get(h,{})
        gaps = z.get("gaps",[])
        ref = basis.get("dailyDetails",{}).get("doors",{}).get(h,{})
        target = z.get("target") or ref.get("target")
        if not target or len(gaps)!=2 or None in gaps:
            flag("JAMB_UNKNOWN",h,gaps=gaps,width=z.get("width"))
        elif ref.get("side") in (0,1) and ref.get("autoTL11") and ref.get("expectedGaps"):
            # Position relative to the designated wall. Require both frozen faces to agree.
            i=ref["side"]
            if (min(gaps)<-.01 or abs(gaps[i]-target)>.1 or len(ref["expectedGaps"])!=2 or
                    any(abs(a-b)>.1 for a,b in zip(gaps,ref["expectedGaps"]))):
                flag("JAMB_SHORT",h,gaps=gaps,target=target,side=i)
        elif min(gaps)<-.01 or (min(gaps)<target-.1 and not (
             z.get("limited") and abs(max(gaps)-target)<.1)):
            flag("JAMB_SHORT",h,gaps=gaps,target=target)
        if gaps and min((v for v in gaps if v is not None),default=1)<=.01 and not (
                z.get("limited") and None not in gaps and abs(max(gaps)-target)<.1):
            flag("JAMB_ZERO",h,gaps=gaps)
    return findings

def native_rooms(plan, basis, source):
    """Older drafts place new room labels directly and have no source text handle."""
    origins=basis.get("constructionDepth",{}).get("floorOrigins",{})
    refs=[r for s in (basis.get("indoorAC") or {}).get("systems",[]) for r in s["rooms"]]
    handles={r["handle"] for r in source}
    rooms=[]
    for i,label in enumerate(plan.get("nativeLabels",[])):
        if label.get("targetLayer")!="A-房间名称":
            continue
        point=label["center"]
        def within(pt):
            return x<=pt[0]<=u and y<=pt[1]<=v
        floors=set()
        for x,y,u,v in plan.get("frames",[]):
            if within(point):
                floors.update(k for k,p in origins.items() if within(p))
        if len(floors)!=1:
            raise ValueError("原生房名不能定位到唯一楼层 "+label["name"])
        floor=floors.pop()
        matches={r["handle"] for r in refs if str(r["floor"])==str(floor)
                 and r["name"]==label["name"] and r.get("handle") in handles
                 and r.get("point") and math.dist(r["point"][:2],point[:2])<.01}
        # An unmatched name remains a separate check, never borrow another room's unit.
        h=matches.pop() if len(matches)==1 else "native-label-"+str(i)
        if any(r["h"]==h for r in rooms):
            raise ValueError("重复的房间依据 "+h)
        rooms.append(dict(h=h,floor=floor,name=label["name"],center=point))
    return rooms


def run(bundle, audit=None, drawing=None, prepared=None):
    if bool(audit)!=bool(drawing):
        raise ValueError("终核需要同时提供成图及审图目录")
    receipt=json.loads(load(bundle/"assembly-receipt.json"))
    for name,key in [("plan","planSHA256"),("review-basis","reviewBasisSHA256"),("p0-evidence","p0EvidenceSHA256")]:
        check(bundle/(name+".json"),receipt[key])
    plan,basis,facts=[json.loads(load(bundle/(k+".json"))) for k in ("plan","review-basis","p0-evidence")]
    survey=Path(basis["sourceSurvey"])
    check(survey,json.loads(load(survey.parent.parent/"intake-summary.json"))["surveySHA256"])
    source=json.loads(load(survey))["objects"]
    if source and not plan.get("rooms") and plan.get("nativeLabels"):
        plan=dict(plan, rooms=native_rooms(plan,basis,source))
    if not source or not plan.get("rooms"):
        raise ValueError("缺少原始对象或逐层房名，不能核实")
    actual=ac=None
    info=dict(sourceSHA256=receipt["sourceSHA256"],planSHA256=receipt["planSHA256"],phase="pre")
    if audit:
        review=json.loads(load(audit/"review.json"))
        readback=json.loads(load(audit/"read-0/result.json"))
        path=audit/"read-0/model.jsonl"
        check(path,readback["products"]["model.jsonl"])
        check(bundle/"review-basis.json",review["basisSHA256"])
        check(drawing,review["drawingSHA256"])
        check(drawing,readback["sourceSHA256"])
        actual=[json.loads(line) for line in load(path).splitlines() if line.strip()]
        if not actual:
            raise ValueError("成图读回为空")
        if (audit/"indoor-ac-check.json").exists():
            ac=json.loads(load(audit/"indoor-ac-check.json"))
            check(drawing,ac["drawingSHA256"])
        info.update(phase="reopen",drawingSHA256=digest(drawing),releaseState=review["releaseState"])
    p=json.loads(load(prepared)) if prepared else None
    if p is not None:
        if p["sourceSHA256"]!=receipt["sourceSHA256"] or p["sourceExpectationsSHA256"]!=receipt["sourceExpectationsSHA256"]:
            raise ValueError("写入配置与本轮装配不符")
        info.update(preparedSHA256=digest(prepared))
    findings=inspect(plan,basis,facts,source,actual,ac,p)
    # Equipment coverage cannot be inferred from the room name alone. Keep
    # specialist failures visible even when every native block exists.
    if audit:
        for item in review.get('issues',[]):
            k=item.get('check','')
            if k.startswith(('indoor-ac','ac-multifunction','native-flight','flight-limit','stair-window-section',
                             'dimension-axis-text','construction-depth-print')):
                findings.append(dict(code="REOPEN_"+k.upper().replace('-','_'),
                                     object=item.get('object'),detail=item.get('detail'),view=item.get('view')))
    return dict(**info,findings=findings,publicationAuthorized=False)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for key in ("bundle","audit","drawing","prepared","out"):
        cli.add_argument("--"+key,type=Path,required=key in ("bundle","out"))
    args=vars(cli.parse_args())
    out=args.pop("out")
    result=run(**args)
    with out.open("x",encoding="utf-8") as output:
        json.dump(result,output,ensure_ascii=False,indent=2)
    from collections import Counter
    print(result["phase"],dict(Counter(r["code"] for r in result["findings"])))
    sys.exit(2 if result["findings"] else 0)
