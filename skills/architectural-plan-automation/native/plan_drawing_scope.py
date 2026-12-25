"""Check reopened drawing objects against independently adopted source geometry."""
import json
from plotted_caption_heights import required_opening_caption_height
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


_OBSTACLE_EXCLUDED_LAYERS = ("DEFPOINTS", "PUB_TITLE", "SHEET_TEMPLATE", "图框", "图签", "图例", "表格")


def _obstacle_geometry(row):
    """Build planar geometry for a real plotted model-space obstacle entity."""
    if not isinstance(row, dict) or row.get("visibleForPlot") is False:
        return None
    if str(row.get("space", "model")).lower() in ("paper", "paperspace"):
        return None
    layer = str(row.get("layer", "")).upper()
    if any(tag in layer for tag in _OBSTACLE_EXCLUDED_LAYERS):
        return None
    from shapely.geometry import LineString, Point, Polygon, box as sbox
    from shapely.ops import unary_union
    geoms = []
    verts = [p[:2] for p in (row.get("vertices") or ()) if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(verts) >= 2:
        if row.get("closed") and len(verts) >= 3:
            poly = Polygon(verts)
            geoms.append(poly if poly.is_valid and poly.area > 0 else LineString(verts + [verts[0]]))
        else:
            geoms.append(LineString(verts))
    for part in row.get("parts") or ():
        kind = part.get("kind")
        if kind == "line" and part.get("a") and part.get("b"):
            geoms.append(LineString([part["a"][:2], part["b"][:2]]))
        elif kind == "circle" and part.get("center") and part.get("radius"):
            geoms.append(Point(part["center"][:2]).buffer(float(part["radius"])))
        elif kind == "arc" and part.get("a") and part.get("middle") and part.get("b"):
            geoms.append(LineString([part["a"][:2], part["middle"][:2], part["b"][:2]]))
        elif kind == "text" and isinstance(part.get("bounds"), list) and len(part["bounds"]) == 2:
            b0, b1 = part["bounds"]
            geoms.append(sbox(min(b0[0], b1[0]), min(b0[1], b1[1]), max(b0[0], b1[0]), max(b0[1], b1[1])))
    if not geoms:
        bounds = row.get("bounds")
        if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
            b0, b1 = bounds
            geoms.append(sbox(min(b0[0], b1[0]), min(b0[1], b1[1]), max(b0[0], b1[0]), max(b0[1], b1[1])))
    return unary_union(geoms) if geoms else None


def caption_span(row, endpoints, text):
    grips = row["grips"]
    def matches(a,z):
        p,q=endpoints
        return (near(a,p) and near(z,q)) or (near(a,q) and near(z,p))
    if row["type"]=="TDbOpening":
        if matches(grips[1],grips[2]):
            return endpoints
        raise ValueError("洞口测点变化")
    origin,tip1,tip2=grips[:3]
    for tip in (tip1,tip2):
        if matches(origin,tip):
            selected=tip
            break
    else:
        if not matches(tip1,tip2):
            raise ValueError("转角窗两翼测点变化")
        parallel=[tip for tip in (tip1,tip2) if abs(math.sin(text["rotation"]-
                  math.atan2(tip[1]-origin[1],tip[0]-origin[0])))<.001]
        if len(parallel)!=1:
            raise ValueError("无法由实际编号方向确定转角窗标注所在翼")
        selected=parallel[0]
    if min(abs(selected[0]-origin[0]),abs(selected[1]-origin[1]))>.02:
        raise ValueError("未能核实斜向转角窗的宿主墙面净距")
    return origin,selected


def compare_repaired_openings(before_folder, after_folder, repairs=()):
    """Bind geometry protection to two independent CAD readbacks across annotation repairs."""
    def collect(folder):
        path = Path(folder)/'model.jsonl'
        receipt = read(path.parent/'result.json')
        if digest(path) != receipt['products']['model.jsonl']:
            raise ValueError('门窗返修前后独立读回指纹不符')
        rows = [json.loads(line) for line in path.read_text('utf-8-sig').splitlines()]
        return {row['handle']:row for row in rows if row['type'] in ('TDbOpening','TDbCornerWin')}, receipt
    initial, original = collect(before_folder)
    revised, updated = collect(after_folder)
    if initial.keys() != revised.keys():
        raise ValueError('门窗标注返修改变了洞口对象集合 ' + ','.join(sorted(initial.keys() ^ revised.keys())))
    def same(a,b):
        if isinstance(a,(float,int)) and isinstance(b,(float,int)):
            return abs(a-b)<=.02
        if isinstance(a,list) and isinstance(b,list):
            return len(a)==len(b) and all(same(x,y) for x,y in zip(a,b))
        if isinstance(a,dict) and isinstance(b,dict):
            return a.keys()==b.keys() and all(same(x,b[k]) for k,x in a.items())
        return a==b
    # A font or caption stage has no authority to move an opening between layers.
    authorized = {}
    for repair in repairs:
        if repair[0] == 'layer' and repair[2] in ('TDbOpening', 'TDbCornerWin'):
            key = (repair[1], repair[2])
            if key in authorized and authorized[key] != repair[3]:
                raise ValueError('门窗根图层返修指令相互矛盾 '+repair[1])
            authorized[key] = repair[3]
    applied = {}
    for h,row in initial.items():
        other = revised[h]
        if row['type']!=other['type'] or row.get('openingLabel')!=other.get('openingLabel'):
            raise ValueError('标注返修改变了门窗类型或原生编号 '+h)
        names = ('openingHeight','cornerWidth1','cornerWidth2','openingWinSill') if row['type']=='TDbCornerWin' else ('openingHeight','openingWidth')
        names += tuple(k for k in ('openingWinSill','openingDoorSill','cornerDist1','cornerDist2') if k in row or k in other)
        for key in names:
            if row.get(key) is None or other.get(key) is None or not same(row[key],other[key]):
                raise ValueError(f'门窗 {h} 返修前后无法核实 {key}')
        shape = [part for part in row.get('parts',[]) if part['kind']!='text']
        changed = [part for part in other.get('parts',[]) if part['kind']!='text']
        original_layer, target_layer = row.get('layer'), other.get('layer')
        if original_layer != target_layer:
            if not original_layer or not target_layer or authorized.get((h,row['type'])) != target_layer:
                raise ValueError('门窗根图层变化未经本次返修授权 '+h)
            normalized = []
            for part in shape:
                path = part.get('layerPath')
                leaf = part.get('layer')
                if not leaf or not isinstance(path,list) or not path or path[0] != original_layer:
                    raise ValueError('门窗缺少可核对的原生图层路径 '+h)
                # Native PlotLayers deduplicates ancestor and leaf names in first-appearance order.
                # Keep the actual leaf layer and every known independent ancestor.
                names = {}
                for layer in (target_layer, *path[1:], leaf):
                    names.setdefault(layer.casefold(), layer)
                normalized.append(dict(part, layerPath=list(names.values())))
            shape = normalized
            applied[h] = dict(original=original_layer, target=target_layer)
        if not shape or not same(shape,changed):
            raise ValueError('门窗标注返修后洞口轮廓、两翼或定位变化 '+h)
    return dict(verified=True,openings=len(initial),rootLayerRepairs=applied,inputDWGSHA256=original['sourceSHA256'],
                outputDWGSHA256=updated['sourceSHA256'],beforeModelSHA256=original['products']['model.jsonl'],
                afterModelSHA256=updated['products']['model.jsonl'])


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

def visible_extension_error(row, expected):
    """Measure real witness strokes on each station, including shared segment endpoints."""
    segments = row.get("dimensionSegments") or []
    grips = row.get("grips") or []
    if not segments or len(grips) < len(segments) + 3:
        return "缺少可定位的分段及实际测站"
    stations = grips[2:len(segments)+3]
    x, y = stations[0][:2]
    dx, dy = stations[-1][0]-x, stations[-1][1]-y
    length = math.hypot(dx,dy)
    if length <= .05:
        return "首末测站重合"
    ux, uy = dx/length, dy/length
    nx, ny = -uy, ux
    if (grips[0][0]-x)*nx + (grips[0][1]-y)*ny < 0:
        nx, ny = -nx, -ny
    for index, segment in enumerate(segments):
        for station in stations[index:index+2]:
            starts = []
            sx, sy = station[:2]
            baseline = (grips[0][0]-sx)*nx + (grips[0][1]-sy)*ny
            if expected.get("offset") is not None and abs(baseline-abs(expected["offset"])) > .5:
                return f"第{index+1}段基线偏距实测 {baseline:g} mm"
            for line in segment.get("lineParts", []):
                if line.get("kind") != "line" or line.get("visibleForPlot") is False:
                    continue
                points = [line.get("a"), line.get("b")]
                if not all(isinstance(pt, (list, tuple)) and len(pt) >= 2 for pt in points):
                    continue
                if any(abs((pt[0]-sx)*ux+(pt[1]-sy)*uy) > .5 for pt in points):
                    continue
                lo,hi = sorted((pt[0]-sx)*nx + (pt[1]-sy)*ny for pt in points)
                if lo < baseline-.5 and hi >= baseline-.5:
                    starts.append(lo)
            if not starts or any(abs(d-expected["visibleExtensionStartMM"]) > .5 for d in starts):
                return f"第{index+1}段界线可见起笔 {starts}，应为 {expected['visibleExtensionStartMM']:g} mm"
    return None


def supported_door_flip(entry, basis, roots, standard_center, actual_bounds):
    """A changed drawing cannot establish the original collision."""
    from door_flip import verified_peer
    other = verified_peer(entry, basis)
    if not other:
        return False
    peer = roots.get(other, {})
    records = [r for r in basis["captions"] if r["handle"].upper() == other]
    texts = textparts(peer)
    if peer.get('type') != 'TDbOpening' or len(texts)!=1 or texts[0]['value']!=records[0]['number']:
        return False
    try:
        caption_span(peer, records[0]['endpoints'], texts[0])
    except (ValueError, KeyError, IndexError):
        return False
    return True


def _review_roof_trial(entry,basis,roots,centered,actual,axis,mid,span):
    from plan_opening_clearance import _covered
    move = entry['approvedAlong']
    permission = basis.get('windowRoofTrial') or {}
    delta = move['modelUnits']
    handles = move.get('roofHandles') or []
    if (entry['kind']!='window' or permission.get('approved') is not True
            or permission.get('handle')!=entry['handle'] or move.get('forHandle')!=entry['handle']
            or permission.get('side')!=entry.get('side') or permission.get('number')!=entry['number']
            or move.get('basis')!='user-confirmed' or permission.get('authorization')!=move.get('reason')
            or move.get('rootSourceSHA256')!=basis['sourceSHA256'] or permission.get('sourceSHA256')!=basis['sourceSHA256']
            or permission.get('approvedMM')!=delta or move.get('approvedMM')!=delta
            or not span/2<abs(delta)<=.6*span or len(set(handles))<2 or move['other'] not in handles):
        raise ValueError('窗号超出洞口，缺本单逐樘授权或实际位移与批准不符')
    blocked = []
    k = 1-axis
    for key in handles:
        row = roots.get(key,{})
        line = _obstacle_geometry(row)
        if (row.get('type')!='AcDbLine' or row.get('layer')!='A-屋面' or line is None
                or line.distance(actual)<.02 or line.bounds[axis+2]-line.bounds[axis]>.02
                or line.bounds[k]>centered.bounds[k] or line.bounds[k+2]<centered.bounds[k+2]):
            raise ValueError('屋面试排缺少重开后可见的横穿屋面线或仍相压')
        blocked.append((line.bounds[axis]-centered.bounds[axis+2],line.bounds[axis]-centered.bounds[axis]))
    if not _covered(blocked,span/2) or abs(actual.centroid.coords[0][axis]-mid[axis]-delta)>.02:
        raise ValueError('未证实洞口内无解或实际偏移不符')
    for row in roots.values():
        if row.get('layer') in ('A-屋面','A-DOTE') and row.get('type')=='AcDbLine':
            line = _obstacle_geometry(row)
            if line is not None and line.intersects(actual):
                raise ValueError('窗号试排与屋面线或轴线相交')


def dimension_style_error(row, expected, groups):
    """Compare whole T20 chains, independently of layer, side, tier and sheet."""
    role = expected.get("role")
    perimeter = role in ("opening", "axes", "axis", "total")
    start = expected.get("visibleExtensionStartMM")
    fixed = float(expected.get("fixedExtLen") or 0)
    if not perimeter and not fixed and start is None:
        return None
    scale = float(expected.get("scale") or 100)
    family = ("perimeter" if perimeter else role, scale, start, fixed)
    root = row.get("dimensionRootStyle")
    root_id = row.get("dimensionRootHandle")
    if not root or not root_id:
        return "缺少天正 DimStyle 根样式或关联的样式表记录"
    if not math.isclose(row.get("dimensionScale") or 0, scale, abs_tol=.01):
        return f"{root} 原生尺寸比例与 1:{scale:g} 不符"
    segments = row.get("dimensionSegments", [])
    if len(segments) != len(expected.get("points") or expected.get("stations") or []) - 1 or not segments:
        return f"{root} 实际分段样式未读全"
    reference = groups.get(family)
    for i, seg in enumerate(segments, 1):
        style = seg.get("dimensionStyle") or {}
        child = style.get("name", "")
        prefix = f"{root} 第{i}段"
        if not child or not style.get("handle"):
            return prefix + "缺少原生标注样式"
        if child.casefold() != root.casefold():
            parent, sep, suffix = child.rpartition("&&")
            try:
                related = sep and parent.casefold() == root.casefold() and math.isclose(float(suffix), scale, abs_tol=.01)
            except ValueError:
                related = False
            if not related:
                return f"{prefix} 的子样式 {child} 与根样式或比例不符"
        if seg.get("textStyle") != "_TCH_DIM" or not math.isclose(seg.get("textWidthFactor") or 0, .7, abs_tol=.00001):
            return prefix + "文字样式不符"
        if style.get("fixedOn") is not (fixed > 0):
            return prefix + "界线定长开关不符"
        checks = dict(textHeight=2.8*scale, arrowSize=scale, extensionTail=2.5*scale, measurementFactor=1)
        if start is not None:
            checks["extensionStart"] = start
        if fixed:
            checks["fixedLength"] = fixed
        for name, value in checks.items():
            tolerance = .000001 if name == "measurementFactor" else .05
            if style.get(name) is None or not math.isclose(style[name], value, abs_tol=tolerance):
                return f"{prefix} 的 {name} 实测 {style.get(name)}，应为 {value:g}"
        fields = ("dimscale", "textHeight", "arrowSize", "arrow", "extensionTail", "extensionStart",
                  "gap", "lineExtension", "measurementFactor", "textMove", "decimals", "units",
                  "textAbove", "textColor", "lineColor", "witnessColor")
        if any(style.get(k) is None for k in fields) or not style["dimscale"] > 0:
            return prefix + "有效标注参数未读全"
        identity = (root.casefold(), root_id, child.casefold(), style["handle"])
        values = tuple(round(style[k], 5) if isinstance(style[k], float) else style[k] for k in fields)
        if reference is None:
            reference = (identity, values, expected["key"], root, child)
        elif (identity, values) != reference[:2]:
            return (f"{prefix} 使用 {child}，与同用途 {reference[2]} 的 "
                    f"{reference[3]} / {reference[4]} 样式记录或有效参数不一致")
    groups[family] = reference
    return None


def confirmed_axis_obstacle(roots,basis,opening,center,lo,hi,axis):
    """Re-identify only an authorised axis clash, using this sheet's frozen stations."""
    move=opening.get('approvedAlong') or {}
    if (opening.get('kind') not in ('window','door') or move.get('exception') or
            '轴线' not in str(move.get('reason','')) or not move.get('other')):
        return None
    from shapely.geometry import box
    half=[abs(hi[i]-lo[i])/2 for i in (0,1)]
    centered=box(center[0]-half[0],center[1]-half[1],center[0]+half[0],center[1]+half[1])
    frozen=[a for a in basis.get('axes',[]) if a.get('view')==opening.get('view') and a.get('anchor')]
    ref=set((basis.get('sourceGuard') or {}).get('referenceHandles',[]))
    matches=[]
    for h,line in roots.items():
        if (h in ref or line.get('layer')!='A-DOTE' or line.get('type')!='AcDbLine'
                or len(line.get('vertices',[]))!=2):
            continue
        p,q=line['vertices']
        if abs(p[axis]-q[axis])>.02:
            continue
        shape=_obstacle_geometry(line)
        if shape is None or shape.distance(centered)>.02:
            continue
        stations=[a['key'] for a in frozen if any(math.dist(a['anchor'][:2],end[:2])<.02 for end in (p,q))]
        if stations and (not str(move['other']).startswith('axis:') or
                         move.get('station') in stations and move['other']=='axis:'+move['station']):
            matches.append((h,stations))
    return matches


def replacement_layers(basis,roots):
    """Match a retired NC07 line to one complete surviving edge before P0 accounting."""
    guard=basis.get('sourceGuard') or {}
    pairs=guard.get('coincidentLines',[])
    if not pairs or not guard.get('rootSourceSHA256') or guard['rootSourceSHA256']!=basis.get('sourceSHA256'):
        return {}
    survey=Path(basis.get('sourceSurvey') or '')
    if not survey.is_file() or digest(survey)!=guard.get('surveySHA256'):
        return {}
    from source_edge_check import stair_pairs,check_survivor
    from p0_lineage import index
    original=index(read(survey)['objects'])
    specs={e['handle']:e for e in basis['layers']}
    assigned=[dict(e,h=h) for h,e in specs.items()]
    protected=set(guard.get('referenceHandles',[]))|set(index(guard.get('changes',[])))
    allowed=stair_pairs(original,assigned,protected,guard.get('floors',[]))
    result={}
    for p in pairs:
        a,b=p['keep'],p['drop']
        if b in roots or p not in allowed or a not in roots:
            continue
        src={k:dict(original[k],visibleForPlot=True,
             vertices=[original[k]['geometry'][key][:2] for key in ('a','b')]) for k in (a,b)}
        if check_survivor(p,src,roots):
            result[b]=a
    return result


def local_operations(proposed):
    """Keep one instruction per property. Hold conflicting targets for review."""
    selected,held={},set()
    for op in proposed:
        kind,h,typ,*args=op
        key=(kind,h,args[0] if kind=='column-axis' else None)
        if key in selected and selected[key]!=op:
            held.add(key)
        selected[key]=op
    return [op for key,op in selected.items() if key not in held],sorted(held)


def local_result(op,before,after):
    """Check the requested change itself, even if assess stops proposing it."""
    kind,h,typ,*args=op
    old,new=before.get(h,{}),after.get(h,{})
    if old.get('type')!=typ or new.get('type')!=typ:
        return False
    if kind=='layer':
        return old.get('layer')!=args[0] and new.get('layer')==args[0]
    if kind=='caption':
        a,b=textparts(old),textparts(new)
        if len(a)!=1 or len(b)!=1 or not a[0].get('value') or a[0]['value']!=b[0].get('value'):
            return False
        if not all(x.get('bounds') and x.get('visibleForPlot',True) for x in (a[0],b[0])):
            return False
        def center(part):
            return [(lo+hi)/2 for lo,hi in zip(*part['bounds'])][:2]
        return (math.hypot(*args)>.02 and math.dist(center(b[0]),
                [v+d for v,d in zip(center(a[0]),args)])<=.02)
    if kind=='column-axis':
        k,*ctr=args
        def covered(rows):
            for r in rows.values():
                pts=r.get('vertices',[])
                if (r.get('type') in ('AcDbLine','AcDbPolyline') and r.get('layer')=='A-DOTE'
                        and not r.get('closed') and len(pts)==2 and r.get('visibleForPlot',True)
                        and all(abs(p[k]-ctr[k])<.02 for p in pts)
                        and min(p[1-k] for p in pts)-.02<=ctr[1-k]<=max(p[1-k] for p in pts)+.02
                        and math.dist(pts[0][:2],pts[1][:2])>.02):
                    return True
            return False
        return not covered(before) and covered(after)
    return False


def assess(folder,basis,original,*,drawing=None,cache=None):
    axis_links=[]
    receipt=read(folder/"result.json")
    if digest(original)!=basis["sourceSHA256"]:
        raise ValueError("复核依据或独立重开记录指纹不符")
    if drawing is not None:
        from indoor_ac_print import reopened_model
        rows=reopened_model(folder/"model.jsonl",drawing,cache=cache)
    else:
        if digest(folder/"model.jsonl")!=receipt["products"]["model.jsonl"]:
            raise ValueError("独立重开记录指纹不符")
        rows=map(json.loads,(folder/"model.jsonl").read_text("utf-8-sig").splitlines())
    roots={r["handle"]:r for r in rows}
    bytype={}
    for r in roots.values():bytype.setdefault(r["type"],[]).append(r)
    findings=[];repairs=[];used=set()
    def issue(kind,key,view,detail):
        findings.append(dict(check=kind,object=key,view=view,detail=detail))
    from daily_fit import dimension_axis_hits
    for h,index,value,axis in dimension_axis_hits(roots.values()):
        issue('dimension-axis-text',h,None,f'第{index+1}段 {value} 字框与轴线 {axis} 相交')
    from dimension_readback import failures
    for error in failures(roots.values(), "独立重开"):
        issue(error["check"],error["object"],None,error["detail"])
    def layer(r,expected,key,view,aci=None):
        if r["layer"]!=expected or (aci is not None and r["layerACI"]!=aci):
            issue("layer",key,view,r["layer"]+" → "+expected)
            if r["layer"]!=expected:repairs.append(["layer",r["handle"],r["type"],expected])
    dimensions = bytype.get("TDbDimension2", [])
    readable = [r for r in dimensions if r.get("dimensionReadError") is None]
    for r in readable:
        if r.get('visibleForPlot') is False:
            continue
        for i,seg in enumerate(r.get('dimensionSegments') or []):
            parts=[t for t in seg.get('textParts') or [] if t.get('visibleForPlot',True)]
            if not parts or any(not t.get('bounds') for t in parts):
                issue('dimension-axis-evidence',r['handle'],None,f'第{i+1}段缺少实读字框')
    if readable or (not dimensions and basis.get("dimensions")):
        file = folder / "textstyles.json"
        if not file.exists() or receipt["products"].get(file.name) != digest(file):
            issue("dimension-text-style-width", "_TCH_DIM", None, "缺少同版文字样式表")
        elif abs(read(file).get("_TCH_DIM", {}).get("width", 0) - .7) > .00001:
            issue("dimension-text-style-width", "_TCH_DIM", None, "样式表宽度因子应为 0.7")
    for r in readable:
        styles = r.get("dimensionStyles", [])
        widths = r.get("dimensionWidths", [])
        if not widths or len(styles) != len(widths) or any(
                style != "_TCH_DIM" or abs(width - .7) > .00001 for style, width in zip(styles, widths)):
            issue("dimension-text-style-width", r["handle"], None, "尺寸分段应引用 _TCH_DIM，宽度因子 0.7")
    target_cap_h = required_opening_caption_height(basis)
    registered_handles = {c["handle"] for c in basis.get("captions", [])}
    opening_types = ("TDbOpening", "TDbCornerWin")
    for r in (*bytype.get("TDbOpening", []), *bytype.get("TDbCornerWin", [])):
        texts = textparts(r)
        if not texts and not r.get("openingLabel"):
            continue
        if abs(r.get("openingTextHeight", 0) - target_cap_h) > .00001:
            issue("opening-property-height", r["handle"], None, f"门窗特性文字高度应为 {target_cap_h:g}")
        scale = r.get("openingScale", 0)
        if scale <= 0 or len(texts) != 1 or abs(texts[0]["height"] / scale - target_cap_h) > .0002:
            issue("opening-paper-height", r["handle"], None, f"门窗编号有效纸面字高应为 {target_cap_h:g} mm")
        if texts and r["handle"] not in registered_handles:
            text = texts[0]
            if r["type"]=="TDbCornerWin":
                grips=r.get("grips",[])
                if len(grips)<3 or not any(abs(math.sin(text.get("rotation",0)-math.atan2(
                        tip[1]-grips[0][1],tip[0]-grips[0][0])))<.001 for tip in grips[1:3]):
                    issue("opening-typeface-or-direction",r["handle"],None,"实际转角窗编号不平行于任一翼")

            if abs(text.get("width", 0)-.65) > .001:
                issue("opening-width", r["handle"], None, "实际文字宽度因子应为 0.65")
            if (text.get("style", "").upper() != "_TCH_WINDOW" or text.get("layer","").upper() != "A-WINDOW-TEXT"
                    or text.get("font","").lower() != "simplex" or text.get("bigfont","").lower() != "gbcbig"):
                issue("opening-typeface-or-direction", r["handle"], None, "实际文字样式、字体或图层不符")
        if r.get("openingTextStyle") and r["openingTextStyle"].upper() != "_TCH_WINDOW":
            issue("opening-property-style", r["handle"], None, f"门窗特性文字样式应为 _TCH_WINDOW，当前为 {r['openingTextStyle']}")
        if r.get("openingTextLayer") and r["openingTextLayer"].upper() != "A-WINDOW-TEXT":
            issue("opening-property-layer", r["handle"], None, f"门窗特性文字图层应为 A-WINDOW-TEXT，当前为 {r['openingTextLayer']}")
    # Still apply the layer and ACI checks. P0 separately audits the original
    # DWG and NC07 reconciles the native writer receipt against the final DWG.
    replacement=replacement_layers(basis,roots)
    from daily_details import flight_members
    flight_links=flight_members(roots,basis)
    from plan_precheck import check_furniture_sets
    check_furniture_sets(roots,basis.get('furnitureSets',[]),issue)
    for wall in bytype.get('TDbWall',[]):
        if wall.get('wallUsage')=='矮墙' and wall.get('layer','').upper().startswith('TZ_LOW_WALL_'):
            issue('low-wall-layer',wall['handle'],None,'矮墙仍在原天正临时层，核 A-WALL 及墙高')
    for e in basis.get("layers",[]):
        h=e["handle"];r=roots.get(h)
        if r is None and h in flight_links and e.get("layer")=="A-楼梯" and e["type"] in ("AcDbLine","AcDbPolyline","AcDbArc"):
            continue
        if r is None and h in replacement:
            r=roots[replacement[h]]
        if r is None:
            issue("source-object",h,e.get("view"),"重开未找到源对象或登记替代件，应有类型 "+e["type"])
            continue
        if r["type"]!=e["type"]:
            issue("source-object",h,e.get("view"),f"源对象类型变化，应有 {e['type']}，实读 {r['type']}")
            continue
        layer(r,e["layer"],h,e.get("view"),e.get("aci"))
    dimension_groups = {}
    for e in basis.get("dimensions",[]):
        want=DIMENSION_LAYERS[e["role"]];v=e["view"];key=e["key"]
        matches=[r for r in bytype.get("TDbDimension2",[]) if dimension_matches(r,e)]
        if len(matches)!=1:issue("dimension-geometry",key,v,"对应原生尺寸链数 "+str(len(matches)));continue
        r=matches[0]
        if r.get("dimensionReadError") is not None:continue
        if r["handle"] in used:issue("duplicate-dimension-binding",key,v,r["handle"]);continue
        used.add(r["handle"]);layer(r,want,r["handle"],v,3 if want=="A-AXIS" else 25)
        style_error = dimension_style_error(r, e, dimension_groups)
        if style_error:
            issue("dimension-style-consistency", key, v, style_error)
        if e.get("visibleExtensionStartMM") is not None:
            ext_error = visible_extension_error(r, e)
            if ext_error:
                issue("dimension-visible-extension", key, v, ext_error)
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
            if texts or r.get("type") not in opening_types:issue("opening-number",h,v,"未编号构件与源不符")
            continue
        if r.get("type") not in opening_types or len(texts)!=1 or r.get("openingLabel")!=e["number"] or texts[0]["value"]!=e["number"] or len(grips)<3:
            issue("opening-number",h,v,"编号、对象或原生夹点不符");continue
        t=texts[0]
        try:
            a,z=caption_span(r,e["endpoints"],t)
        except ValueError as exc:
            issue("opening-geometry",h,v,str(exc));continue
        axis=0 if abs(a[0]-z[0])>=abs(a[1]-z[1]) else 1;cross=1-axis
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
        if (arcs and type(e.get("side")) is int and e["side"]==-side
                and supported_door_flip(e,basis,roots,target,(lo,hi))):
            try:
                face=face_offset(r, bytype.get("TDbWall", []), mid, axis, -side)
            except ValueError as exc:
                issue("opening-clearance-reference",h,v,str(exc))
                continue
            target[cross]=mid[cross]-side*(face+120.0+half)
            from door_flip import overlap
            peer_handle, = [s.strip().upper() for s in e["collision"]["object"].split(",")
                            if s.strip().upper()!=h.upper()]
            if overlap((lo,hi), textparts(roots[peer_handle])[0]["bounds"]):
                issue("opening-collision",h,v,"换侧后仍与相邻门号相压")
        adopted=e.get("approvedAlong")
        if adopted:
            if not isinstance(adopted, dict):
                raise ValueError("门窗编号沿墙错位缺少本项目采用依据")
            other_key = str(adopted.get("other") or "").strip()
            other = roots.get(other_key) or roots.get(other_key.upper()) or {}
            if other_key.startswith("AC-") and e.get("kind")=="window":
                from shapely.geometry import Polygon
                slots = (basis.get("indoorAC") or {}).get("slots") or {}
                frame = slots.get(other_key[3:],{}).get("frame") if isinstance(slots,dict) else None
                if not frame:
                    raise ValueError("缺少窗号避让的外机位置依据")
                expected_bounds = Polygon(frame).bounds
                matches = [row for row in roots.values() if row.get("layer")=="J-空调机位"
                           and row.get("type")=="AcDbBlockReference" and row.get("visibleForPlot")
                           and row.get("bounds") and all(abs(a-b)<.02 for a,b in
                           zip(expected_bounds,[v for pt in row["bounds"] for v in pt[:2]],strict=True))]
                if len(matches)!=1:
                    raise ValueError("重开无法唯一匹配窗号避让的外机框 "+other_key)
                other=matches[0]
            units = adopted.get("modelUnits", float("nan"))
            candidates=confirmed_axis_obstacle(roots,basis,e,target,lo,hi,axis)
            if candidates is not None:
                if len(candidates)!=1:
                    issue('opening-axis-unresolved',h,v,'原轴关联失效，本幅居中冲突轴不能唯一核回')
                    continue
                current,stations=candidates[0]
                other=roots[current]
                if current!=other_key.upper():
                    axis_links.append(dict(opening=h,view=v,previous=other_key,current=current,
                                           stations=stations,approvedModelUnits=units))
            if (not str(adopted.get("reason") or "").strip() or not other or other is r
                    or isinstance(units, bool) or not isinstance(units, (int, float)) or not math.isfinite(units)):
                raise ValueError("门号沿墙错位缺少本项目采用或相邻洞口依据")
            if other.get("type") in opening_types:
                other_text=textparts(other)
                if len(other_text)!=1:
                    raise ValueError("门号沿墙错位缺少本项目采用或相邻洞口依据")
                if adopted.get("exception")=="adjacent-swing":
                    if (adopted.get("basis")!="user-confirmed" or adopted.get("forHandle")!=h
                            or adopted.get("approvedMM")!=units or not adopted.get("rootSourceSHA256")
                            or e["kind"]!="door" or abs(units)>1.25*abs(a[axis]-z[axis])
                            or not any(part["kind"]=="arc" and part.get("middle") and
                                all(lo[j]-.02<=part["middle"][j]+(units if j==axis else 0)<=hi[j]+.02 for j in (0,1))
                                for part in other.get("parts",[]))):
                        raise ValueError("门号错位缺相邻开启弧实测冲突或逐樘授权")
                target[axis]+=float(units)
                left,right=other_text[0]["bounds"]
                if all(min(hi[i],right[i])-max(lo[i],left[i])>.02 for i in (0,1)):
                    issue("opening-collision",h,v,"批准错位后仍与相邻门号相压")
            else:
                from shapely.geometry import box as sbox
                obs_geom = _obstacle_geometry(other)
                if obs_geom is None or abs(float(units)) <= 0.02:
                    raise ValueError("门窗编号沿墙错位缺少有效的同图障碍实体依据")
                half_along = abs(hi[axis] - lo[axis]) / 2.0
                c_lo = [target[0] - (half_along if axis == 0 else half), target[1] - (half if axis == 0 else half_along)]
                c_hi = [target[0] + (half_along if axis == 0 else half), target[1] + (half if axis == 0 else half_along)]
                centered_poly = sbox(c_lo[0], c_lo[1], c_hi[0], c_hi[1])
                clearance_tol = min(100.0, max(1.0, float(r.get("openingScale") or 100.0)))
                if obs_geom.distance(centered_poly) > clearance_tol:
                    raise ValueError("洞口编号居中位置未与指定障碍相交或净距不足，不能采用沿墙错位")
                span_lo, span_hi = min(a[axis], z[axis]), max(a[axis], z[axis])
                shifted_axis = target[axis] + float(units)
                if adopted.get("exception")=="roof-overhang":
                    _review_roof_trial(e,basis,roots,centered_poly,sbox(*lo[:2],*hi[:2]),
                                       axis,mid,span_hi-span_lo)
                elif adopted.get("exception")=="axis-overhang":
                    if (other.get("layer")!="A-DOTE" or other.get("type")!="AcDbLine"
                            or adopted.get("basis")!="user-confirmed" or adopted.get("forHandle")!=h
                            or adopted.get("approvedMM")!=units or not adopted.get("rootSourceSHA256")
                            or e["kind"]!="window" or obs_geom.distance(centered_poly)>.02
                            or abs(units)>(span_hi-span_lo)/3 or not span_lo<shifted_axis<span_hi):
                        raise ValueError("窗号局部越界未绑定原轴实测冲突和确认值")
                elif (e.get('kind') == 'door' and candidates and adopted.get('axisTrial') is True
                      and adopted.get('station') in candidates[0][1] and other.get('layer')=='A-DOTE'
                      and obs_geom.distance(centered_poly)<=.02 and obs_geom.distance(sbox(*lo[:2],*hi[:2]))>=clearance_tol
                      and abs(units)<=(span_hi-span_lo)/4 and span_lo<shifted_axis<span_hi):
                    if shifted_axis-half_along<span_lo-.02 or shifted_axis+half_along>span_hi+.02:
                        issue('door-axis-trial',h,v,'门号已避让本侧定位轴，字框局部超过洞边，待复核与门扇、邻墙关系')
                elif span_hi - span_lo >= 2.0 * half_along - 0.02:
                    if shifted_axis - half_along < span_lo - 0.02 or shifted_axis + half_along > span_hi + 0.02:
                        raise ValueError("门窗编号沿墙错位超出本洞口跨度范围")
                elif shifted_axis < span_lo - 0.02 or shifted_axis > span_hi + 0.02:
                    raise ValueError("门窗编号沿墙错位超出本洞口跨度范围")
                target[axis] = shifted_axis
                actual_poly = sbox(min(lo[0], hi[0]), min(lo[1], hi[1]), max(lo[0], hi[0]), max(lo[1], hi[1]))
                if obs_geom.distance(actual_poly) <= 0.02:
                    issue("opening-collision",h,v,"批准错位后仍与指定障碍相压")
        if not near(center,target):
            issue("opening-placement",h,v,"洞口中点、开启侧或净距偏差")
            repairs.append(["caption",h,r["type"],target[0]-center[0],target[1]-center[1]])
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
    from p0_lineage import business_rows
    project_rows=business_rows(roots.values(),basis.get('sourceGuard') or {})
    for r in project_rows:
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

    from p0_datums import check_planar_elevation_style
    for elev_iss in check_planar_elevation_style(project_rows):
        issue(elev_iss["check"], elev_iss["object"], None, elev_iss["detail"])

    repairs,held=local_operations(repairs)
    for kind,h,direction in held:
        issue("conflicting-repair",h,None,f"同一对象返修目标冲突，保留待核 {kind} {direction}")
    return dict(sourceSHA256=basis["sourceSHA256"],drawingSHA256=receipt["sourceSHA256"],
                scope={k:len(basis.get(k,[])) for k in ("layers","dimensions","axes","captions","columns","roofs")},
                modelAudit={
                    "openingAxisRebindings":axis_links,
                    "dimensionStyleGroups": [
                        dict(role=k[0], scale=k[1], start=k[2], fixed=k[3], root=v[3], child=v[4],
                             rootHandle=v[0][1], childHandle=v[0][3]) for k,v in dimension_groups.items()],
                    "layer0Count": l0_count,
                    "layer0Override250Count": l0_250_count,
                    "nonNativeColumnLayerCount": col_non_native_count,
                    "nativeColumnCount": len(bytype.get("TDbColumn", [])),
                },
                counts=dict(Counter(x["check"] for x in findings)),issues=findings,repairs=repairs)
