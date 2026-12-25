import math

USE = {"A-家具":254,"A-洁具、厨具":165}

def validate_systems(systems, permissions, sha):
    for system in systems:
        for room in system.get("rooms",[]):
            name = room["name"].strip().rstrip("0123456789一二三四五六七八九十 ")
            if name not in ("客厅","会客厅","客餐厅","客饭厅","客廳"):
                continue
            if system.get("kind")=="柜":
                if any(x["kd"]!="KD2" for x in system.get("candidates",[])):
                    raise ValueError("客厅柜机须配 KD2")
                continue
            if not any(sha and t.get("rootSourceSHA256")==sha and t.get("approved") is True
                       and t.get("handle")==room.get("handle") and t.get("floor")==room.get("floor")
                       and t.get("kind")==system.get("kind")=="挂" and str(t.get("evidence") or "").strip()
                       for t in permissions):
                raise ValueError("客厅默认柜机，改挂机须按房间和原图单独确认，正面机位许可不能代替机型许可")

def check_dimension(dim,unit):
    if dim.get("role")!="local" or dim.get("scale")!=75:
        return
    if abs(dim.get("fixedExtLen",0)*unit-500)>0.1:
        raise ValueError("1:75 局部界线须定长 500 mm")
    # Native plot may ignore DIMFXLON. The template leaves 3 paper mm before the line.
    if abs(dim["offset"])*unit>500+3*75+0.1:
        raise ValueError("局部标注离测点过远，实打界线可能超过 500 mm，请就近排版 "+dim["key"])

def check_pd(hole,opening,unit):
    if not opening or opening["type"]!="TDbOpening" or not opening.get("bounds"):
        raise ValueError("PD1 必须绑定外窗")
    b=opening["bounds"]
    axis=0 if abs(b[1][0]-b[0][0])<abs(b[1][1]-b[0][1]) else 1
    start,elbow=hole["leader"][:2]
    sign=1 if elbow[axis]>start[axis] else -1
    face=b[int(sign>0)][axis]
    if math.dist(start[:2],hole["point"][:2])*unit>0.1 or sign*(elbow[axis]-face)*unit<199.9:
        raise ValueError("PD1 引注折点应离开窗外皮至少 200 mm "+hole["windowHandle"])
    return dict(point=start,elbow=elbow,axis=axis,face=face,sign=sign)

def trim(row,request,sha):
    pts=[p[:2] for p in (row.get("geometry") or {}).get("vertices") or []]
    i=request["axis"]
    if not (request.get("approved") is True and request.get("evidence") and sha and
            request.get("rootSourceSHA256")==sha and i in (0,1) and row["type"]=="AcDbPolyline"
            and (row.get("geometry") or {}).get("closed") and len(pts)==len(set(map(tuple,pts)))==4 and
            all(len(set(p[j] for p in pts))==2 for j in (0,1)) and
            all(sum(x!=y for x,y in zip(a,b))==1 for a,b in zip(pts,pts[1:]+pts[:1]))):
        raise ValueError("仅允许本图明确批准的矩形家具端部内收")
    lo,hi=min(p[i] for p in pts),max(p[i] for p in pts)
    if not lo<request["to"]<hi or request["from"] not in (lo,hi):
        raise ValueError("家具端部内收越界")
    for p in pts:
        if p[i]==request["from"]:
            p[i]=request["to"]
    return pts

def bind(dec,plan,rows,sha,unit):
    raw={r["handle"]:r for r in rows}
    validate_systems((dec.get("indoorAC") or {}).get("systems",[]), dec.get("approvedLivingRoomChanges",[]),sha)
    for dim in plan.get("dimensions",[]):
        check_dimension(dim,unit)
    layers={}
    edits={}
    for t in dec.get("furnitureEndTrims",[]):
        if t["handle"] in edits:raise ValueError("重复家具端部变更")
        edits[t["handle"]]=t
    for item in plan.get("layers",[]):
        h=item["h"]
        lay=item["layer"]
        row=raw[h]
        if "endTrim" in item:raise ValueError("禁止直接修改家具轮廓")
        if lay in USE:
            layers[h]=dict(layer=lay,aci=USE[lay])
            if h in edits:
                if lay!="A-家具":raise ValueError("家具端部用途不符")
                item["endTrim"]=layers[h]["vertices"]=trim(row,edits.pop(h),sha)
        if row["type"]=="TDbWall" and lay in ("A-WALL","A-轻质隔墙"):
            material=str(row.get("wallStyle") or "")
            light="轻质" in material or "轻钢" in material
            if lay=="A-轻质隔墙" and not light:
                evidence=dec.get("lightPartitionEvidence",{}).get(h)
                if not (evidence and str(evidence).strip()) or "砖" in material:
                    raise ValueError("轻质隔墙缺材料依据或与砖墙冲突，不能按厚度判定 "+h)
            if light and lay!="A-轻质隔墙":raise ValueError("明确轻质隔墙分层错误 "+h)
            layers[h]=dict(layer=lay,aci=4 if lay=="A-WALL" else 31)
    if edits:raise ValueError("未命中家具端部变更")
    # Keep the daily workflow for pending holes, exterior walls and automatic leaders.
    pd=[check_pd(x,raw.get(str(x["windowHandle"]).upper()),unit)
        for x in dec.get("kitchenBathHoles") or ()
        if x.get("code")=="PD1" and not x.get("pending") and x.get("point")
        and x.get("windowHandle") and x.get("leader")]
    return dict(layers=layers,callouts=pd) if pd else dict(layers=layers)

def same_geometry(a,b):
    if isinstance(a,dict):
        return isinstance(b,dict) and set(a)==set(b) and all(same_geometry(v,b[k]) for k,v in a.items())
    if isinstance(a,list):
        return isinstance(b,list) and len(a)==len(b) and all(same_geometry(x,y) for x,y in zip(a,b))
    if type(a) in (float,int):
        return type(b) in (float,int) and math.isclose(a,b,abs_tol=.001,rel_tol=0)
    return a==b


def audit(h,r,d,entry,expected,fail):
    if not entry:return
    layer=entry["layer"]
    if d["layer"]!=layer or d.get("layerACI")!=entry["aci"] or d.get("aci")!=256:
        fail(h,"用途层或颜色继承不符")
    if "vertices" in entry:expected["vertices"]=entry["vertices"]
    if layer in USE and r["type"]=="AcDbBlockReference":
        check=d.get("inheritance") or {}
        if not check.get("total") or check.get("bad")!=0:
            fail(h,"家具块内部继承未核实或存在未归层成员")
        if r.get('isDynamicBlock'):
            name=r.get('effectiveBlockName','')
            alias=name+'$Y09'+str(r.get('authoringHandle',''))
            if (not d.get('isDynamicBlock') or d.get('effectiveBlockName') not in (name,alias)
                or d.get('dynamicParameters')!=r.get('dynamicParameters')
                or not r.get('geometry') or not same_geometry(r['geometry'],d.get('geometry'))):
                fail(h,'动态家具创作定义、公开参数或成员几何未核回')
            elif d['effectiveBlockName']==alias and r.get('authoringHandle') and r.get('dynamicParameters'):
                expected['blockName']=d['blockName']
                expected['bounds']=r['bounds']
        if (not r.get("isDynamicBlock") and not d.get("isDynamicBlock") and
            d.get("blockName")==r["blockName"]+"$Y09"):
            expected["blockName"]=d["blockName"]
            # A private definition changes the name, not the shape. Apply only
            # the displacement authorised by the frozen source ledger, never
            # one inferred from the candidate. Keep explicit bounds binding.
            if "bounds" not in expected:
                before, target = r.get("blockPosition"), expected.get("blockPosition")
                if target is not None and before and len(target) >= 2 and len(before) >= 2:
                    delta = [target[i] - before[i] for i in range(2)]
                    expected["bounds"] = [[pt[0]+delta[0], pt[1]+delta[1], *pt[2:]]
                                          for pt in r["bounds"]]
                else:
                    expected["bounds"] = r["bounds"]

def check_callouts(targets,dst,unit,fail):
    for t in targets:
        rows=[d for d in dst.values() if d["type"]=="TDbSymbComposing" and len(d.get("grips") or [])>1
              and any(x.get("value")=="PD1" for x in (d.get("parts") or []))
              and math.dist(t["point"][:2],d["grips"][0][:2])*unit<0.1]
        if len(rows)!=1 or math.dist(rows[0]["grips"][1][:2],t["elbow"][:2])*unit>0.1:
            fail(str(t["point"]),"PD1 未按冻结孔位和避墙折点重开")

def printed_extensions(page,views,rows):
    """Measure real template witness strokes, target side only, excluding the far tail."""
    from plotted_caption_heights import MM_PER_POINT,project_shape
    vectors=None
    ph=page.rect.height*MM_PER_POINT
    for row in rows:
        if (row.get("dimensionScale")!=75 or not row.get("dimensionFixedExtOn")
            or row.get("dimensionFixedExtLen")!=500 or row.get("visibleForPlot") is False):
            continue
        gp=row["grips"]
        for view in views:
            layers=[row.get("layer","")]
            baseline=project_shape(gp[:2],view,ph,layers,closed=False)
            if baseline.is_empty or baseline.length<.1:continue
            if vectors is None:
                vectors=[tuple((p.x*MM_PER_POINT,p.y*MM_PER_POINT) for p in item[1:3])
                         for path in page.get_drawings() for item in path["items"] if item[0]=="l"]
            for pt in gp[2:3+len(row["dimensionSegments"])]:
                mark=project_shape([pt],view,ph,layers,closed=False)
                if mark.is_empty:continue
                base=baseline.interpolate(baseline.project(mark))
                length=base.distance(mark)
                if length<.1:continue
                x,y=base.x,base.y
                u,v=(mark.x-x)/length,(mark.y-y)/length
                # The standard local dimension terminates 2.5 x 75 beyond the baseline.
                scale=view["scale"]
                tail=187.5*scale
                matches=[]
                for a,b in vectors:
                    if abs((a[0]-x)*v-(a[1]-y)*u)>.15 or abs((b[0]-x)*v-(b[1]-y)*u)>.15:continue
                    lo,hi=sorted((i-x)*u+(j-y)*v for i,j in (a,b))
                    if abs(lo+tail)<.15 and hi>.08:matches.append(hi/scale)
                yield row["handle"],max(matches,default=None)
