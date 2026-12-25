"""Bound single-rise entrances. Threshold datums and a limited exterior line survey."""
from math import dist

from shapely.geometry import LineString, box

from p0_axes import TOL_MM, _ends
from p0_openings import opening_spans
from rule_axis_scope import report, wall_sets
from rule_geometry import straight, strokes
from rule_sheet_evidence import contour, coincident_faces, measurement
from rule_window_details import dimension_hits, face_for, near


def at(along, x, y):
    return [x,y] if along==0 else [y,x]


def body_limits(door, wall, shape):
    """Require actual jambs on a single straight symmetric perimeter wall."""
    if door.get('type')!='TDbOpening' or wall.get('type')!='TDbWall' or not shape:
        return None
    spans = opening_spans(door)
    ends = _ends(wall)
    if len(spans)!=1 or not ends or not LineString(ends).buffer(TOL_MM).covers(spans[0]):
        return None
    run = straight(*spans[0].coords)
    half = wall.get('wallLeft')
    if (not run or not half or half<=0 or not near(half,wall.get('wallRight'))
            or not near(half*2,wall.get('wallTotalWidth'))):
        return None
    i,c,lo,hi = run
    if not near(door.get('openingWidth'),hi-lo):
        return None
    p = dict(along=i,axis=c,ends=[lo,hi],offsetsMM=[-half,half])
    face = face_for(p,shape)
    if not face:
        return None
    off = face['offsetMM']
    inner = [at(i,t,c-off) for t in (lo,hi)]
    if not shape['axis'].covers(LineString(inner)):
        return None
    return dict(**p,side=face['side'],outer=face['bodyEdge'],inner=inner,
                spanMM=hi-lo,wallThicknessMM=half*2)


def same_limits(a,b):
    return bool(a and b and a['side']==b['side'] and all(
        dist(x,y)<=TOL_MM for k in ('outer','inner') for x,y in zip(a[k],b[k])))


def arrow_strip(limits, arrow, planned):
    """Clip the search to the full jamb span between arrow origin and wall body."""
    if arrow.get('type')!='TDbSymbArrow' or arrow.get('visibleForPlot') is False:
        return None
    grips = arrow.get('grips') or []
    if len(grips)<2 or len(planned)!=2 or any(dist(a[:2],b[:2])>TOL_MM
                                               for a,b in zip(grips[:2],planned)):
        return None
    i = limits['along']
    j = 1-i
    lo,hi = limits['ends']
    a,b = grips[:2]
    outside = limits['outer'][0][j]
    direction = 1 if outside>limits['axis'] else -1
    if (not near(a[i],b[i]) or not lo<=a[i]<=hi or direction*(a[j]-b[j])<=TOL_MM
            or direction*(b[j]-outside)<=TOL_MM):
        return None
    return box(*at(i,lo,outside),*at(i,hi,a[j]))


def strip_edges(model, strip, excluded):
    """Keep suspect linework. Axis lines are recorded separately and never counted as treads."""
    candidates, guides = {}, {}
    for h,obj in model.items():
        if h in excluded or obj.get('visibleForPlot') is False:
            continue
        geo = obj.get('lineworkProfile') or obj.get('geometry') or obj
        for path,depth,p,q in strokes(geo,h):
            line = LineString([p,q])
            if not strip.intersects(line) or line.length<=TOL_MM:
                continue
            layer = obj.get('layer')
            item = dict(handle=h,depth=depth,layer=layer,segment=[p,q],
                        clipped=line.intersection(strip).wkt)
            if depth==0 and str(layer).upper() in ('A-DOTE','DEFPOINTS'):
                guides[path] = item
            else:
                candidates[path] = item
    return dict(candidates=candidates,guides=guides)


def linked_segment(p, floor, model, chains):
    candidates = [(h,d,model[h]) for h,d in chains.items()
                  if d.get('role')=='opening' and h in model]
    hits = dimension_hits(p,floor,p['side'],candidates)
    if len(hits)!=1:
        return None
    hit = hits[0]
    if (not all(hit[k] for k in ('originalText','linked','chainOK'))
            or not all(near(hit[k],p['spanMM']) for k in ('measuredMM','displayedMM'))
            or not all(near(x[1-p['along']],p['axis']) for x in hit['stations'])):
        return None
    return hit


def check_joints(rows,audit,source,checks,entries,emit):
    """Only run on the approved single-rise, zero-tread records selected by C20."""
    if not {'C06','TL01'}<=rows.keys():
        return
    hosts = measurement(rows,'NC03','opening-host-and-sill')
    roles = measurement(rows,'O04','opening-category-prefix').get('openings',{})
    native = measurement(rows,'T02','public-opening-readback')
    chains = measurement(rows,'D01','chain-stations')
    if not hosts or not roles or not native or not chains:
        return
    floors,_ = wall_sets(audit.b)
    refs = set(audit.guard.get('referenceHandles') or [])
    plans = {str(f['view']):f for f in audit.guard.get('floors',[]) if f.get('floor') is not None}
    profiles, regions, unresolved, shapes = {}, {}, [], {}
    for h,check in checks.items():
        entry = entries.get(h,{})
        basis = entry.get('basis') or ''
        if (not isinstance(basis,str) or '单级门槛' not in basis or entry.get('oneRise')!=1
                or any(v in basis for v in ('无门槛','不设门槛','取消门槛','取消单级门槛','无单级门槛','不设单级门槛'))):
            continue
        plan = plans.get(str(check['floor']),{})
        floor = str(plan.get('floor',''))
        role = roles.get(h,{})
        walls = list(hosts.get(h,{}).get('hosts') or {})
        public = native.get(h,{})
        item = dict(floor=floor,location=check['location'],basis=basis,hosts=walls,
                    number=role.get('actual'),doorType=role.get('doorType'),
                    node=None,thresholdLengthMM=None,depthMM=None,material=None,
                    thicknessMM=None,topLevelMM=None)
        profiles[h] = item
        if (not floor or len(walls)!=1 or walls[0] not in floors.get(floor,[])
                or role.get('kind')!='door' or role.get('side')!='exterior'
                or not public.get('sourceMatch') or not public.get('finalMatch')
                or any((public.get(k) or {}).get('kind')!='门' for k in ('sourceList','relabelledList'))
                or not check['positionAndSpanKept']):
            item['needs'] = '逐樘确认门型、宿主及洞口位置'
            continue
        w = walls[0]
        if floor not in shapes:
            shapes[floor] = contour(source,floors[floor]),contour(audit.raw,floors[floor])
        before,after = shapes[floor]
        if (not before or not after or w not in before['walls'] or w not in after['walls']
                or not coincident_faces(before['face'],after['face'])):
            item['needs'] = '核实本层外墙本体轮廓'
            continue
        old = body_limits(source.get(h,{}),source.get(w,{}),before)
        new = body_limits(audit.raw.get(h,{}),audit.raw.get(w,{}),after)
        item.update(source=old,reopened=new,limitsKept=same_limits(old,new))
        if not item['limitsKept'] or not near(new['spanMM'],check['openingWidthMM']):
            item['needs'] = '复核洞口两端及墙体两侧基准'
            continue
        hit = linked_segment(new,floor,audit.model,chains)
        if not hit or check['openingChains']!=[hit['chain']]:
            item['needs'] = '核实唯一洞宽测站及其显示值'
            continue
        item.update(segment=hit,flushReferenceMM=new['spanMM'],
                    needs='门型适用节点、端部伸入或收进、进深偏移、厚度、材料及顶标高另核')
        arrows = check['visibleUp']
        region = dict(floor=floor,location=check['location'],arrows=arrows,
                      spanMM=new['spanMM'],outer=new['outer'],adoptedTreads=0)
        regions[h] = region
        if (len(arrows)!=1 or check['arrowHandles']!=arrows or plan.get('layout') not in (check['layouts'].get(arrows[0]) or [])
                or check['treadCandidates'] or check['sourceEdges'] or check['reopenedEdges']):
            unresolved.append(h)
            region['needs'] = '箭头或横向构件待核'
            continue
        strip = arrow_strip(new,audit.raw.get(arrows[0],{}),entry['arrow'])
        if strip is None or strip.intersection(after['face']).area>TOL_MM**2:
            unresolved.append(h)
            region['needs'] = '箭头未在可核的洞外范围内'
            continue
        src = strip_edges(source,strip,refs)
        dst = strip_edges(audit.raw,strip,refs)
        region.update(bounds=list(strip.bounds),source=src,reopened=dst)
        if src['candidates'] or dst['candidates']:
            unresolved.append(h)
            region['needs'] = '核对交接线的实际用途，保留原线'
    for h,item in profiles.items():
        item['geometryVerified']=bool(item.get('limitsKept') and item.get('segment')
                                      and item.get('flushReferenceMM') and h in regions)
        item['jointUnclear']=h in unresolved
        item['decision']='node-required' if item['geometryVerified'] and not item['jointUnclear'] else 'geometry-review'
    if profiles:
        report(rows,emit,'C06','threshold-body-datums',profiles,profiles,[],list(profiles),
               '按单级入口复核洞口两端、墙体本体内外边及同宽尺寸段。齐平长度仅供核对，门型节点及门槛参数待核。')
    if regions:
        missing = sorted(set(profiles)-set(regions))
        report(rows,emit,'TL01','single-rise-joint-linework',regions,profiles,[],unresolved+missing,
               '逐入口在墙外边至上行箭头起点的全洞宽范围，核源图与重开可读直线及直线型多段线段。未判定曲线、未展开块、平台外界及多级补线。')
