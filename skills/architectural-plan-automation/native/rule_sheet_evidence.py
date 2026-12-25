"""Cross-check source wall boundaries, sheet areas, template use and plotted callouts."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from math import dist
from pathlib import Path
import re

from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

from native_title import area_value, area_ok
from p0_axes import _ends, TOL_MM
from plan_depth_titles import _cn_int, _center
from plan_runtime_identity import read, digest
from rule_axis_scope import wall_sets, report
from rule_observations import parts, values
from rule_geometry import straight


def contour(model, handles):
    """Only a single closed orthogonal shell with known symmetric perimeter walls."""
    lines = {}
    for h in handles:
        wall = model.get(h,{})
        pair = _ends(wall)
        if wall.get('type')!='TDbWall' or not pair or not straight(*pair):
            return None
        lines[h] = LineString(pair)
    if not lines:
        return None
    network = unary_union(list(lines.values()))
    shell = unary_union(list(polygonize(network))).simplify(.001)
    if not isinstance(shell,Polygon) or shell.is_empty or shell.interiors or not shell.is_valid:
        return None
    if not shell.buffer(TOL_MM).covers(network):
        return None
    perimeter = {}
    for h,line in lines.items():
        if line.intersection(shell.boundary).length<=TOL_MM:
            continue
        width = model[h].get('wallLeft')
        if not width or width<=0 or width!=model[h].get('wallRight'):
            return None
        perimeter[h] = width
    if len(set(perimeter.values()))!=1:
        return None
    face = shell.buffer(next(iter(perimeter.values())),join_style=2)
    if not isinstance(face,Polygon) or face.interiors or not face.is_valid:
        return None
    return dict(axis=orient(shell,sign=1),face=face,walls=perimeter,wallLines=lines)


def coincident_faces(a,b):
    return (a.boundary.hausdorff_distance(b.boundary)<=TOL_MM and
            a.symmetric_difference(b).area<=TOL_MM*max(a.length,b.length))


def square_metres(poly):
    """No rounding of component areas before summing."""
    pts = [(Decimal(str(x)),Decimal(str(y))) for x,y in poly.exterior.coords]
    return abs(sum(x*v-y*u for (x,y),(u,v) in zip(pts,pts[1:])))/Decimal(2000000)


def display(value):
    return str(value.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))


def ledger_text(row):
    # The separate quantity ledger can be deliberately non-plotting.
    return ''.join(p.get('value','') for p in row.get('parts',[]) if p.get('kind')=='text').strip()


def source_boundaries(source,ref):
    # Match each independent area outline by the floor label inside it, never by its area.
    rows = {h:r for h,r in source.items() if h not in ref and '面积' in r.get('layer','')
            and '计入' in r.get('layer','') and '不计入' not in r.get('layer','')}
    labels = {}
    for h,r in rows.items():
        if r.get('type') not in ('AcDbText','AcDbMText','TDbText') or not r.get('bounds'):
            continue
        match = re.fullmatch(r'(.+?)层主体[:：](\d+(?:\.\d+)?)(?:平方米|㎡|m²)',ledger_text(r))
        if match:
            labels[h] = (match.group(1),match.group(2),Point(_center(r['bounds'])))
    found = []
    for h,r in rows.items():
        if (r.get('type')!='AcDbPolyline' or not r.get('closed') or
                len(r.get('vertices',[]))<3 or any(r.get('bulges',[]))):
            continue
        poly = Polygon([p[:2] for p in r['vertices']])
        if not poly.is_valid or poly.area<=0:
            continue
        hits = [k for k,(_,_,p) in labels.items() if poly.contains(p)]
        if len(hits)==1:
            k = hits[0]
            floor,num,_ = labels[k]
            found.append((floor,h,k,num,poly))
    return found


def floor_aliases(floor):
    result = {floor.removesuffix('层')}
    if floor.isdecimal():
        result.add('一' if int(floor)==1 else _cn_int(int(floor)))
        if int(floor)==1:
            result.add('首')
    return result


def area_rows(audit,sheet):
    """Match only the model mirror of this paper title, excluding old off-sheet notes."""
    model, paper = {}, {}
    units = sheet.get('titleModelUnitsPerPaperMM')
    origin = sheet.get('modelOrigin')
    for row in audit.paper.get(sheet['layout'],{}).get('texts',[]):
        if row.get('type')!='TDbText' or not row.get('bounds') or row.get('visibleForPlot') is False:
            continue
        text = area_value(row)
        if '建筑面积' not in text:
            continue
        paper[row['handle']] = text
        if not (origin and units and sheet.get('mirrorToModelSpace')):
            continue
        for h,obj in audit.model.items():
            if obj.get('type')!='TDbText' or not obj.get('bounds'):
                continue
            if all(abs((obj['bounds'][j][i]-origin[i])/units-row['bounds'][j][i])<.1
                   for i in (0,1) for j in (0,1)) and area_ok(obj,units):
                model[h] = area_value(obj)
    return model,paper


def posted(texts,name):
    return [m.group(1) for text in texts
            if (m:=re.fullmatch(name+r'[:：](\d+\.\d{2})(?:㎡|m²|平方米)',text.strip()))]


def building_areas(rows,audit,source,shapes,emit):
    boundaries = source_boundaries(source,audit.ref)
    if not boundaries or not audit.paper:
        return
    floors,_ = wall_sets(audit.b)
    details, totals, problems, errors = {}, {}, [], []
    inventory = set()
    for f in audit.guard['floors']:
        floor = str(f.get('floor'))
        if floor not in floors:
            continue
        sheets = [s for s in audit.sheets if s.get('layout')==f.get('layout') and s.get('areaTexts')]
        candidates = [x for x in boundaries if x[0] in floor_aliases(floor)]
        if len(sheets)!=1 or len(candidates)!=1 or floor not in shapes or floor in details:
            problems.append(floor)
            continue
        sheet = sheets[0]
        _,h,k,num,boundary = candidates[0]
        if h in inventory or k in inventory:
            problems.append(floor)
            continue
        first,last = shapes[floor]
        face = first['face']
        dx,dy = (face.bounds[i]-boundary.bounds[i] for i in (0,1))
        translated = translate(boundary,xoff=dx,yoff=dy)
        delta = translated.symmetric_difference(face).area
        raw = square_metres(boundary)
        labels = area_rows(audit,sheet)
        declared = sheet['areaTexts']
        fields = dict(project=declared,model=list(labels[0].values()),paper=list(labels[1].values()))
        observed = {role:posted(texts,'本层建筑面积') for role,texts in fields.items()}
        for role,texts in fields.items():
            if (nums:=posted(texts,'总建筑面积')):
                totals.setdefault(sheet['layout'],{})[role] = nums
        kept = all(audit.raw.get(obj,{}).get('type')==source[obj]['type'] for obj in (h,k))
        kept = kept and all(audit.raw[h].get(key)==source[h].get(key) for key in ('vertices','closed','bulges'))
        kept = kept and ledger_text(audit.raw[k])==ledger_text(source[k])
        details[floor] = dict(layout=sheet['layout'],boundary=h,label=k,translatedBy=[dx,dy],
                              contourDifferenceMM2=delta,rawM2=str(raw),sourceLabel=num,
                              wallM2=str(square_metres(face)),finalWallM2=str(square_metres(last['face'])),
                              expectedDisplay=display(raw),sourceRetained=kept,wallOffsets=first['walls'],
                              paper=labels[1],model=labels[0],displayValues=observed)
        inventory.update([h,k,*labels[0],*labels[1],*first['walls']])
        if (not kept or not coincident_faces(translated,face) or not coincident_faces(face,last['face'])
                or num!=display(raw) or any(x!=[display(raw)] for x in observed.values())
                or sheet['layout'] not in audit.ink.get('checkedLayouts',[])):
            problems.append(h)
        # Only a contradiction with an explicitly supplied display is a hard error.
        if len(observed['project'])==1 and observed['paper']!=observed['project']:
            errors.append(sheet['layout'])
    if not details:
        return
    total = None
    if set(details)==set(floors) and len(details)==len(boundaries) and not problems:
        total = sum(Decimal(d['rawM2']) for d in details.values())
        for layout,fields in totals.items():
            if any(fields.get(role)!=[display(total)] for role in ('model','paper','project')):
                problems.append(layout)
    elif totals:
        problems.extend(totals)
    report(rows,emit,'Q05','independent-area-contours',
           dict(floors=details,declaredTotals=totals,unroundedSumM2=str(total) if total is not None else None,
                unresolved=problems),inventory,errors,problems,
           '按源图主体计入轮廓与对称外墙外边线复算，未舍入值汇总后核模型和布局。未确定井道扣除、平台折算或分区用途。')


def recesses(axis):
    pts = list(axis.exterior.coords)[:-1]
    for i,p in enumerate(pts):
        a,c = pts[i-1],pts[(i+1)%len(pts)]
        if (p[0]-a[0])*(c[1]-p[1])-(p[1]-a[1])*(c[0]-p[0]) < 0:
            yield p,(a,c)


def local_chain(dim,spec,p,q):
    """A projection, override or backtracking chain cannot prove a local return."""
    from plan_drawing_scope import dimension_matches
    segments = dim.get('dimensionSegments',[])
    if (dim.get('type')!='TDbDimension2' or not dim.get('visibleForPlot',True)
            or dim.get('dimensionReadError') or not segments):
        return 'native-read'
    if not (spec.get('points') or spec.get('stations')) or not dimension_matches(dim,spec):
        return 'frozen-stations'
    points = [x[:2] for x in dim['grips'][2:3+len(segments)]]
    ends = [[i for i,x in enumerate(points) if dist(x,t)<=TOL_MM] for t in (p,q)]
    if any(len(indices)!=1 for indices in ends):
        return 'local-endpoints'
    lo,hi = sorted(indices[0] for indices in ends)
    span = LineString([p,q])
    total = 0.
    for i in range(lo,hi):
        a,b = points[i:i+2]
        length = dist(a,b)
        part = segments[i]
        if length<=TOL_MM or not span.buffer(TOL_MM).covers(LineString([a,b])):
            return 'off-span'
        if (part.get('segIndex')!=i or part.get('measurement') is None or
            abs(part['measurement']-length)>TOL_MM or part.get('textOverride') not in ('','<>')):
            return 'segment-value'
        shown = [t.get('value','').strip() for t in part.get('textParts',[]) if t.get('visibleForPlot',True)]
        if len(shown)!=1 or not re.fullmatch(r'[0-9]+(?:[.][0-9]+)?',shown[0]) or abs(float(shown[0])-length)>TOL_MM:
            return 'printed-value'
        total += length
    return 'verified' if abs(total-span.length)<=TOL_MM else 'backtracking'


def span_walls(shape,p,q):
    span=LineString([p,q])
    return sorted(h for h,line in shape.get('wallLines',{}).items()
                  if line.intersection(span).length>TOL_MM)


def return_review(audit,d,h,p,q,before,after,links):
    from plan_local_stations import _local_dimension
    from rule_plan_labels import layouts_for
    from rule_recess_repair import matches_return
    if d.get('role')!='local':
        return 'other-role'
    obj=audit.dims[h]
    status=local_chain(obj,d,p,q)
    if status!='verified':
        return status
    hosts=span_walls(before,p,q)
    if not hosts or hosts!=span_walls(after,p,q):
        return 'wall-change'
    if (sum(k==h for k in links.values())!=1 or any(
            other!=h and local_chain(candidate,d,p,q)=='verified' for other,candidate in audit.dims.items())):
        return 'ambiguous-link'
    guard=audit.b.get('sourceGuard',{})
    views=[f for f in guard.get('floors',[]) if str(f.get('floor'))==str(d['floor'])]
    if len(views)!=1 or views[0].get('view')!=d.get('view'):
        return 'view'
    if 'recessWalls' not in d:
        from plan_local_stations import _local_component, _sections
        if _local_component(d.get('points') or [],d.get('offset') or 0,list(_sections(audit.raw.values())),
                            (audit.b.get('constructionDepth') or {}).get('outdoorSteps') or []):
            return 'other-component'
    if 'recessWalls' in d:
        handles=wall_sets(audit.b)[0].get(str(d['floor']))
        if (not matches_return(d,audit.raw,handles) or
                not _local_dimension(obj,[],[],audit.b['dimensions'],audit.raw)):
            return 'native-return'
        from rule_recess_repair import reopened_contacts
        if reopened_contacts(audit.raw,[d],straight(p,q)[0]):
            return 'reopened-interference'
    layout=views[0].get('layout')
    if (not audit.pdf or not audit.ink.get('verified') or layout not in audit.ink.get('checkedLayouts',[])
            or layout not in (layouts_for(obj,audit.label_inputs.get('views')) or [])
            or 'collisions' not in audit.ink
            or any(h in c.get('objects',[]) for c in audit.ink['collisions'])):
        return 'plot-unverified'
    return 'verified'


def check_returns(rows,audit,shapes,links,emit,missing=()):
    frozen=[d for d in audit.b.get('dimensions',[]) if 'recessWalls' in d]
    rechecked=set()
    details, pending, ids = [], [], set()
    for floor,before in missing:
        for p,adjacent in recesses(before['axis']):
            ids.update(before['walls'])
            details.append(dict(floor=floor,point=p,reopened=False,spans=[
                dict(end=q,lengthMM=dist(p,q),sourceWalls=span_walls(before,p,q),
                     reopenedWalls=[],mainChains=[],localChains=[],onReopenedBoundary=False)
                for q in adjacent]))
            pending.extend(f'{floor}层 {p} 至 {q} 重开缺闭合墙域' for q in adjacent)
    for floor,(before,after) in shapes.items():
        for p,adjacent in recesses(before['axis']):
            item = dict(floor=floor,point=p,spans=[],reopened=after['axis'].boundary.distance(Point(p))<=TOL_MM)
            ids.update(before['walls'])
            for q in adjacent:
                j,_,lo,hi = straight(p,q)
                local, main, rejected = [], [], {}
                for d in audit.b.get('dimensions',[]):
                    if str(d.get('floor'))!=floor:
                        continue
                    h = links.get(d['key'])
                    dim = audit.dims.get(h,{})
                    g = dim.get('grips',[])
                    if len(g)<4 or not (line:=straight(*g[:2])) or line[0]!=j:
                        continue
                    points = g[2:2+len(dim.get('dimensionSegments',[]))+1]
                    if not all(any(abs(v[j]-s)<=TOL_MM for v in points) for s in (lo,hi)):
                        continue
                    ids.add(h)
                    if d.get('role') in ('axes','total','opening'):
                        main.append(h)
                    else:
                        state = return_review(audit,d,h,p,q,before,after,links)
                        if state=='verified':
                            local.append(h)
                        else:
                            rejected[h]=state
                item['spans'].append(dict(end=q,lengthMM=hi-lo,mainChains=main,localChains=local,
                    rejected=rejected,sourceWalls=span_walls(before,p,q),reopenedWalls=span_walls(after,p,q)))
                item['spans'][-1]['onReopenedBoundary'] = after['axis'].boundary.buffer(TOL_MM).covers(LineString([p,q]))
                if not local and getattr(audit,'model',None) and item['spans'][-1]['onReopenedBoundary']:
                    from rule_recess_repair import verify_band
                    item['spans'][-1]['reopenedBand']=verify_band(audit.model,after,p,q,j)
                if len(local)!=1 or not item['reopened'] or not item['spans'][-1]['onReopenedBoundary']:
                    pending.append(f'{floor}层 {p} 至 {q}')
                else:
                    rechecked.add(local[0])
            details.append(item)
    for d in frozen:
        h=links.get(d['key'])
        ok=h in rechecked
        if not ok:
            pending.append(d['key'])
        rows['D07']['repairs'].append(dict(origin='automatic-before-write',strategy='supplement-return',
            attempt=1,placement=d.get('recessPlacement','standard'),objects=[h or d['key']],before='omitted',after=d['points'],operation=d,
            objectRecheck=dict(handle=h,verified=ok),rechecked=ok,finalDrawingSHA256=audit.sha))
    if frozen:
        rows['D07']['repairState']=('automatic-rechecked' if all(links.get(d['key']) in rechecked for d in frozen)
                                    else 'automatic-unresolved')
    if details or frozen:
        report(rows,emit,'D07','recess-local-stations',dict(turns=details,unresolved=pending),
               ids,[],pending,'核源墙凹角、相邻段和重开实测点。主链投影不能单独证明局部尺寸已表达，墙面净距及院落需另核。')


def measurement(rows, key, check):
    return next((e['measurement'] for e in rows.get(key,{}).get('events',[])
                 if e['check']==check),{})


def template_sources(rows,audit,links,plan,emit):
    """Template supplies native prototypes. Position is checked against other source facts."""
    from plan_source_graphics import _donors
    supplied = audit.label_inputs.get('templateSHA256')
    if not supplied or not plan.get('donors'):
        return
    folder = Path(__file__).resolve().parents[1]/'assets/annotation-template'
    std = read(folder/'standard.json')
    fingerprint = digest(folder/std['dwg'])
    if supplied.upper()!=fingerprint or fingerprint!=std['sha256'].upper():
        # A historical template mismatch cannot establish the current prototype set.
        report(rows,emit,'G04','template-source-binding',dict(actual=supplied,current=fingerprint),
               [supplied],[],[supplied],'模板指纹不同，未按当前母本认定历史写入。')
        return
    allowed = {x['handle'] for x in std['nativeDonors'] if x['type']=='TDbDimension2'}
    prototypes = {r['handle']:r['entity'] for r in read(folder/'native-readback.json')['objects']}
    labels = set(_donors(folder,std).values())
    dim_style = next(x for x in std['finalTypographyPolicy']['styles'] if x['name']=='_TCH_DIM')
    errors, pending, library = [], [], {}
    for size,h in plan['donors'].items():
        proto = prototypes.get(h,{})
        count = sum(x.get('type')=='AcDbAlignedDimension' for x in proto.get('children',[]))
        library[h] = dict(expectedSegments=size,segments=count,kind=proto.get('type'))
        if h not in allowed or proto.get('type')!='TDbDimension2' or str(count)!=str(size):
            pending.append(h)
    positioned = measurement(rows,'A26','axis-source-occupancy').get('instances',{})
    chains = measurement(rows,'D01','chain-stations')
    outer = {c['handle']:p['panel'] for p in audit.outer.get('panels',[])
             for side in p['result']['sides'].values() for c in side.get('paperChains',[])}
    axes, dims = {}, {}
    for x in plan.get('axes') or []:
        h = links.get(x['key'])
        if not h:
            pending.append(x['key'])
            continue
        pos = positioned.get(h,{})
        obj = audit.model.get(h,{})
        axes[h] = dict(donor=x.get('donor'),sourceWalls=pos.get('sourceWalls',[]),
                       projectAnchor=x.get('anchor'),actualAnchor=pos.get('anchor'),layer=obj.get('layer'))
        if x.get('donor') not in labels or not pos.get('sourceWalls'):
            pending.append(h)
        elif not x.get('anchor') or dist(x['anchor'][:2],pos['anchor'])>TOL_MM:
            errors.append(h)
    for d in plan.get('dimensions') or []:
        if d.get('role') not in ('axes','opening','total'):
            continue
        h = links.get(d['key'])
        if not h or h not in chains:
            pending.append(d['key'])
            continue
        checked = chains[h]
        obj = audit.dims.get(h,{})
        count = len(d['points'])-1
        styles = obj.get('dimensionStyles',[])
        widths = obj.get('dimensionWidths',[])
        dims[h] = dict(plannedSegments=count,exactSizeDonor=plan['donors'].get(str(count)),
                       independentPanel=outer.get(h),layer=obj.get('layer'),aci=obj.get('layerACI'),
                       root=checked['rootStyle'],stationMatch=checked['stationMatch'],
                       styleError=checked['styleError'],styles=styles,widths=widths)
        if (not checked['stationMatch'] or checked['styleError'] or
                len(styles)!=count or len(widths)!=count or set(styles)!={dim_style['name']} or
                any(abs(x-dim_style['width'])>.01 for x in widths)):
            errors.append(h)
        if h not in outer or (d.get('layer') and obj.get('layer')!=d['layer']):
            pending.append(h)
    if axes or dims:
        report(rows,emit,'G04','template-source-binding',
               dict(templateSHA256=fingerprint,readbackSHA256=digest(folder/'native-readback.json'),
                    donorInventory=library,axes=axes,chains=dims,unresolved=pending),
               set(axes)|set(dims),errors,pending,
               '按写入资源核模板和母本表，轴位对照源墙，测站与实际派生样式复用整链终核。未逐段证明克隆历史或全部参考样式。')


def label_gap(segments,obj,code):
    texts = [p for p in parts(obj) if p.get('value')==code and p.get('bounds')]
    if len(texts)!=1 or not segments:
        return None
    a,b = segments[-1]
    lo,hi = texts[0]['bounds']
    if abs(a[1]-b[1])>TOL_MM or not lo[1]-TOL_MM<=b[1]<=hi[1]+TOL_MM:
        return None
    return lo[0]-b[0] if b[0]>a[0] else b[0]-hi[0]


def leaders(rows,audit,source,plan,emit):
    from ac_plot_clearance import leader_segments
    from plan_depth_paper_audit import _paper_objects
    from plan_kitchen_leaders import host
    from rule_plan_labels import layouts_for
    approved = (audit.b.get('constructionDepth') or {}).get('kitchenBathHoles') or []
    if not approved or not plan.get('kitchenBathHoles'):
        return
    models = {h:r for h,r in audit.model.items() if r.get('type')=='TDbSymbComposing'}
    layouts = {str(f.get('floor')):f.get('layout') for f in audit.guard.get('floors',[])}
    facts, errors, pending = {}, [], []
    for i,item in enumerate(approved):
        code = item.get('code')
        pt = item.get('point')
        if code not in ('PD1','PD2','PD3') or item.get('pending') or not pt or not host(item):
            continue
        matches = [d for d in plan['kitchenBathHoles'] if d.get('code')==code
                   and d.get('point') and dist(d['point'][:2],pt[:2])<=TOL_MM]
        actual = [h for h,r in models.items() if r.get('grips') and dist(r['grips'][0][:2],pt[:2])<=TOL_MM]
        if len(actual)!=1 or len(matches)!=1 or len(matches[0].get('leader') or [])<2:
            pending.append(f'{item.get("floor")}层 {code} {i+1}')
            continue
        h = actual[0]
        obj = models[h]
        segments = [(x[:2],y[:2]) for x,y,_ in leader_segments(obj) if dist(x[:2],y[:2])>TOL_MM]
        expected = matches[0]['leader']
        point_on_wall = _ends(source.get(host(item),{}))
        offset = LineString(point_on_wall).distance(Point(pt[:2])) if point_on_wall else None
        layout = layouts.get(str(item.get('floor')))
        views = layouts_for(obj,audit.label_inputs.get('views'))
        kinds = Counter(x[0] for x in _paper_objects([obj]))
        collisions = [x for x in audit.ink.get('collisions',[]) if h in x.get('objects',[])]
        connection = bool(segments and dist(segments[0][0],pt[:2])<=TOL_MM and
                          dist(segments[0][1],expected[1][:2])<=TOL_MM and
                          all(dist(a[1],b[0])<=TOL_MM for a,b in zip(segments,segments[1:])))
        gap = label_gap(segments,obj,code)
        if h in facts:
            pending.append(h)
        facts[h] = dict(code=code,actual=values(obj),floor=item.get('floor'),wall=host(item),labelGapMM=gap,
                        offsetFromWallAxis=offset,point=pt,prepared=expected,segments=segments,
                        connected=connection,layout=layout,views=views,paperObjects=dict(kinds),
                        collisions=collisions)
        if code not in values(obj) or not segments:
            errors.append(h)
        elif (gap is None or gap < -TOL_MM or offset is None or offset>TOL_MM or not connection or
              not views or layout not in views or
              not kinds['hole_label'] or not kinds['callout_leader'] or collisions or
              layout not in audit.ink.get('checkedLayouts',[]) or 'collisions' not in audit.ink):
            pending.append(h)
    if facts or pending:
        report(rows,emit,'B03','native-hole-leader-routing',
               dict(leaders=facts,kitchenAudit=audit.depth.get('kitchenLeaderAudit',[]),unresolved=pending),
               facts,errors,pending,
               '复核厨卫孔位、宿主、引线实际折点、连续性、编号和同版视口碰撞记录。未验其他说明、索引及全部符号间距。')


def check_sheets(rows,audit,source,links,emit):
    if not source or not audit.guard or audit.guard.get('mmPerUnit')!=1:
        return
    plan = getattr(audit,'label_inputs',{}).get('sheetPlan',{})
    template_sources(rows,audit,links,plan,emit)
    leaders(rows,audit,source,plan,emit)
    floors,_ = wall_sets(audit.b)
    shapes,missing = {},[]
    for floor,handles in floors.items():
        before,after = contour(source,handles),contour(audit.raw,handles)
        if before and after:
            shapes[floor] = (before,after)
        elif before:
            missing.append((floor,before))
    check_returns(rows,audit,shapes,links,emit,missing)
    building_areas(rows,audit,source,shapes,emit)
    from rule_plan_details import check_project_details
    check_project_details(rows,audit,source,shapes,emit)
    if shapes and audit.b.get('captions'):
        from rule_window_details import check_windows
        check_windows(rows,audit,source,shapes,links,emit)
        from rule_sill_inputs import check_sill_inputs
        check_sill_inputs(rows,audit,source,shapes,emit)
    if shapes and getattr(audit,'label_inputs',{}).get('axisInputs'):
        from rule_axis_sides import check_sides
        check_sides(rows,audit,source,shapes,floors,links,emit)
