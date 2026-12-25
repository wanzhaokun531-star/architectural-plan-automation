"""Shared deterministic checks before consuming an owned CAD session."""
import itertools
import math
import re
from pathlib import Path


def check_adoption(handle,delta,req,basis,evidence):
    from plan_runtime_identity import digest
    file=Path(req.get('recordFile') or '')
    sha=req.get('recordSHA256')
    quote=str(req.get('quote') or '').strip()
    registered=any(r.get('recordSHA256')==sha and
                   Path(r.get('recordFile') or '').resolve()==file.resolve()
                   for r in evidence.get('confirmationRecords',[]))
    if (not registered or req.get('basis')!='user-confirmed' or not quote or not file.is_file()
            or digest(file)!=sha or not basis.get('sourceSHA256')):
        raise ValueError('TL11 移门缺逐樘项目确认记录 '+handle)
    text=file.read_text('utf-8-sig')
    if (basis['sourceSHA256'] not in text or quote not in text
            or re.search('非业主确认|未确认|未授权|不得移动|仅测量|尚未确认|试排|未签发|待确认|不确认|拒绝',text)
            or not re.search(r'(?<![0-9A-F])'+re.escape(handle)+r'(?![0-9A-F])',quote,re.I)
            or not re.search(r'确认沿墙位移|授权移门|同意移门',quote)):
        raise ValueError('TL11 测量或试排记录不能授权移门 '+handle)
    signed=re.findall(r'(?:确认沿墙位移|授权移门|同意移门)\s*\[\s*([-+.\d]+)\s*[,，]\s*([-+.\d]+)\s*\]',quote)
    if len(signed)!=1 or not math.dist(list(map(float,signed[0])),delta)<.001:
        raise ValueError('TL11 逐樘位移方向或数值不符 '+handle)


def check_moves(plan,basis,evidence):
    ops=(evidence or {}).get('openings',{})
    seen=set()
    for m in plan.get('openingMoves',[]):
        h=m['handle']
        if h in seen:raise ValueError('重复移门 '+h)
        seen.add(h)
        if ((ops.get('doors',{}).get(h) or {}).get('type')=='ordinary'
            or any(c.get('handle')==h and re.fullmatch(r'M\d{4}',c.get('number','')) for c in plan.get('captions',[]))):
            req=ops.get('dimensions',{}).get(h,{})
            auth=req.get('moveAuthorization',req)
            if auth.get('basis')!='TL11-auto':
                check_adoption(h,m['delta'],auth,basis,evidence)
                continue
            d=basis['dailyDetails']['doors'][h]
            side=d['side']
            v=[0.,0.]
            v[d['axis']]=round((d['target']-d['gaps'][side])*(1-2*side),5)
            end=[[a[0]+v[0],a[1]+v[1]] for a in d['ends']]
            actual=[d['gaps'][0]+v[d['axis']],d['gaps'][1]-v[d['axis']]]
            if (not d.get('autoTL11') or auth.get('sourceSHA256')!=basis['sourceSHA256']
                    or d.get('exterior') and (not d.get('jambScope') or d['jambScope']!=req.get('reference'))
                    or (ops.get('doors',{}).get(h) or {}).get('type')!='ordinary'
                    or any(auth.get(k)!=d[k] for k in ('host','side','target','gaps','expectedGaps'))
                    or d.get('standardMM') and d['target']!=(100 if d.get('limited') else d['standardMM'])
                    or m['delta']!=v or req.get('delta')!=v or req.get('endpoints')!=end
                    or d.get('finalEnds')!=end or min(actual)<-.01 or actual!=d['expectedGaps']
                    or m.get('reverseHinge') or m.get('mirrorAcrossWall')):
                raise ValueError('TL11 自动移门与冻结数据不符 '+h)


def check_width_jambs(plan,doors):
    """Only gate changes. Existing short piers remain visible in the full audit."""
    changed={c['handle'] for c in plan.get('captions',[]) if c.get('kind')=='door'
             and re.fullmatch(r'M\d{4}',c.get('number') or '')}
    errors=[]
    for u in plan.get('openingUpdates',[]):
        h=u['handle']
        if h not in changed or u.get('width') is None:
            continue
        ref=doors.get(h,{})
        gaps=ref.get('expectedGaps',ref.get('gaps',[]))
        side=ref.get('side')
        required=max(ref.get('target') or 0,u.get('minJambMM') or 0)
        if (not ref.get('widthUpdated') or len(gaps)!=2 or
                not all(isinstance(x,(int,float)) and math.isfinite(x) and x>=-.01 for x in gaps)
                or ref.get('pending') or not required or side not in (None,0,1)
                or ((ref.get('limited') or not ref.get('standardMM')) and side is None)
                or (min(gaps) if side is None else gaps[side])+.1<required):
            errors.append(f'{h} 改宽至 {u["width"]}，两端净垛 {gaps}，目标 {required or "待核"}，'
                          +str(ref.get('pending') or '缺两端复测、采用侧或有效净距'))
    if errors:
        raise ValueError('写图前门垛检查未通过，保留原图。'+' / '.join(errors))


def check_segment_positions(chain):
    """The writer checks grips relative to each measured span, in drawing units."""
    pts=chain["points"]
    scale=float(chain.get("scale") or 100)
    shifts=chain.get("textAlongMM") or []
    offsets=chain.get("textNormalMM") or []
    key=str(chain.get("key"))
    clear=(chain.get('clearWitnessRow') is True and chain.get('role')=='opening'
           and chain.get('side') in ('east','south') and chain.get('tier')==1 and scale==100
           and chain.get('offset')==-2600 and chain.get('visibleExtensionStartMM')==1800)
    if (not math.isfinite(scale) or scale<=0 or len(shifts)!=len(pts)-1 or len(offsets)!=len(shifts)
            or any(type(v) not in (int,float) or not (1.5*scale<=abs(v)<=650 or clear and v==1040) for v in offsets)):
        raise ValueError("须提供整链同侧排位 "+key)
    prev=-math.inf
    for x,y,v in zip(pts,pts[1:],shifts):
        span=math.dist(x[:2],y[:2])
        extra=5*scale if span<=15*scale else 0
        pos=math.dist(pts[0][:2],x[:2])+span/2
        if (not span or type(v) not in (int,float) or not math.isfinite(v)
                or abs(v)>=span/2+extra or pos+v<=prev):
            raise ValueError("移字越界或颠倒尺寸顺序 "+key)
        prev=pos+v


def geometry(plan,basis):
    check_width_jambs(plan,basis.get('dailyDetails',{}).get('doors',{}))
    issues=[]
    for key,field in [('dimensions','key'),('axes','key'),('captions','handle'),('nativeFlights','key')]:
        seen=set()
        for r in plan.get(key,[]):
            name=str(r.get(field) or '').strip().upper()
            if not name or name in seen:
                issues.append(key+' 缺失或重复 '+name)
            seen.add(name)
    for d in plan.get('dimensions',[]):
        pts=d.get('points') or []
        if (len(pts)<2 or not all(len(p)>=2 and all(math.isfinite(v) for v in p[:2]) for p in pts)
                or any(math.dist(a[:2],b[:2])<.01 for a,b in zip(pts,pts[1:]))):
            issues.append('尺寸链空段或无效测点 '+str(d.get('key')))
        elif d.get('orientation') in ('horizontal','vertical'):
            k=int(d['orientation']=='vertical')
            steps=[b[k]-a[k] for a,b in zip(pts,pts[1:])]
            if min(steps)<=0<=max(steps):
                issues.append('尺寸测站反折 '+str(d.get('key')))
        if d.get('fromSegmentCenter') and not issues:check_segment_positions(d)
    if frame_conflicts(basis):issues.append('模型图框重叠，需先整幅排布')
    if issues:raise ValueError('CAD 启动前检查 '+' / '.join(issues))


def frame_conflicts(basis):
    sizes={'A1':(841,594),'A2':(594,420),'A3':(420,297),'A4':(297,210)}
    sheets=(basis.get('constructionDepth') or {}).get('titleAndArea',{}).get('sheets',[])
    frames={}
    for s in sheets:
        if not s.get('mirrorToModelSpace'):continue
        x,y=s['modelOrigin'][:2]
        w,h=sizes[s.get('paperSize','A3').upper()]
        scale=s.get('titleModelUnitsPerPaperMM') or 100
        if not math.isfinite(scale) or scale<=0 or not math.isfinite(x+y):raise ValueError('图幅比例或原点无效')
        frames[s['layout']]=(x,y,x+w*scale,y+h*scale)
    out=[]
    for (a,p),(b,q) in itertools.combinations(frames.items(),2):
        overlap=[round(min(p[k+2],q[k+2])-max(p[k],q[k]),3) for k in range(2)]
        if min(overlap)>0:
            out.append(dict(layouts=[a,b],overlap=overlap))
    return out


def wardrobes(rows):
    """Require a closed rectangle AND two matching, opposite X chains in model coordinates."""
    groups={}
    for r in rows:
        g=r.get('geometry') or r
        if (r.get('type')=='AcDbBlockReference' and re.fullmatch(r'PLAN_CABINET_[0-9A-F]+',g.get('blockName') or r.get('blockName') or '')
                and r.get('bounds') and len(g.get('children') or (r.get('lineworkProfile') or {}).get('children',[]))>=3):
            yield dict(handle=r['handle'],members=[r['handle']],bounds=[v for pt in r['bounds'] for v in pt[:2]])
            continue
        if (r.get('type')!='AcDbPolyline' or r.get('visibleForPlot') is False or
                g.get('visibleForPlot') is False or any(g.get('bulges',[])) or not r.get('bounds')):continue
        x,y,u,v=[round(c,2) for p in r['bounds'] for c in p[:2]]
        w,h=u-x,v-y
        if not (380<=min(w,h)<=850 and max(w,h)<=6500 and max(w,h)>=2*min(w,h)):continue
        k=int(h>w)
        verts=[(round(p[k],2),round(p[1-k],2)) for p in g.get('vertices',[])]
        a,b=(x,u) if not k else (y,v)
        lo,hi=(y,v) if not k else (x,u)
        rec=groups.setdefault((x,y,u,v,r.get('layer')),dict(frames=[],up=[],down=[]))
        if g.get('closed') and len(verts)==4 and set(verts)==set(itertools.product([a,b],[lo,hi])):
            if all((p[0]==q[0])!=(p[1]==q[1]) for p,q in zip(verts,verts[1:]+verts[:1])):
                rec['frames'].append(r['handle'])
        elif not g.get('closed') and len(verts)>=4 and not len(verts)%2:
            if verts[-1][0]<verts[0][0]:verts.reverse()
            if (verts[0][0]!=a or verts[-1][0]!=b or any(t not in (lo,hi) for _,t in verts)
                    or any(p[1]==q[1] or (p[0]!=q[0] if i%2 else q[0]-p[0]<100)
                           for i,(p,q) in enumerate(zip(verts,verts[1:])))):continue
            rec['up' if verts[0][1]==lo else 'down'].append((r['handle'],[x for x,y in verts]))
    for (x,y,u,v,layer),g in groups.items():
        if not all(len(t)==1 for t in g.values()) or g['up'][0][1]!=g['down'][0][1]:continue
        # Short two-bay returns can be shorter than one metre. Require both
        # complete X paths, realistic bay spans and a closed common perimeter.
        stations=g['up'][0][1]
        if max(u-x,v-y)<1000 and any(not 250<=b-a<=750 for a,b in zip(stations[::2],stations[1::2])):
            continue
        members=[g['frames'][0],g['up'][0][0],g['down'][0][0]]
        for r in rows:
            if r.get('type')!='AcDbLine' or r.get('layer')!=layer or not r.get('bounds'):continue
            a,b,c,d=[round(t,2) for p in r['bounds'] for t in p[:2]]
            if ((a==c and (abs(a-x+30)<.1 or abs(a-u-30)<.1) and abs(b-y+30)<.1 and abs(d-v-30)<.1)
             or (b==d and (abs(b-y+30)<.1 or abs(b-v-30)<.1) and abs(a-x+30)<.1 and abs(c-u-30)<.1)):
                members.append(r['handle'])
        yield dict(handle=members[0],members=members,bounds=[x,y,u,v])


def crossings(model):
    from shapely.geometry import LineString
    paths=[]
    for r in model:
        if r.get('type')!='TDbSymbComposing' or r.get('visibleForPlot') is False:continue
        lines=[LineString([q['a'][:2],q['b'][:2]]) for q in r.get('parts',[])
               if q.get('kind')=='line' and math.dist(q['a'],q['b'])>.1]
        if lines:paths.append((r['handle'],lines))
    for (a,u),(b,v) in itertools.combinations(paths,2):
        if any(p.crosses(q) or p.overlaps(q) for p,q in itertools.product(u,v)):
            yield a,b


def flight_orientation(f):
    """T20 starts at the upper left and extends toward +X,-Y unless turned."""
    (x,y),(u,v)=f['bounds']
    a,b=f['origin'][:2]
    minimum=(max(f['first'],f['second'])-1)*f['going']+f['landing']
    direct=x-.1<=a<=u-f['well']+.1 and y+minimum-.1<=b<=v+.1
    turned=x+f['well']-.1<=a<=u+.1 and y-.1<=b<=v-minimum+.1
    if direct==turned:
        raise ValueError('原点和梯段不能唯一落入梯间 '+str(f.get('key')))
    return turned


def reference_views(plan,basis,requests,rows):
    """Separate model notes from the main viewport and preserve all original text."""
    from shapely.geometry import box
    nodes={r['handle']:r for r in rows}
    allowed={n['handle']:n['layout'] for n in basis['dailyDetails']['originalNotes']}
    used=set()
    for view in requests:
        panel,=[p for p in plan['panels'] if p['name']==view['layout']]
        sheet,=[s for s in basis['constructionDepth']['titleAndArea']['sheets'] if s['layout']==view['layout']]
        handles=view['handles']
        if (not handles or any(allowed.get(h)!=view['layout'] for h in handles) or set(handles)&used or len(set(handles))!=len(handles)
            or sheet['paperSize']!='A2' or not any(d['name']==panel['name'] for d in plan.get('pageDetails',[]))):
            raise ValueError('原说明未唯一绑定 A2 图幅')
        used.update(handles)
        dx,dy=view.get('shift',[0,0])
        bounds=[nodes[h]['bounds'] for h in handles]
        x=min(b[0][0] for b in bounds)+dx
        y=min(b[0][1] for b in bounds)+dy
        w=(max(b[1][0] for b in bounds)+dx-x)/100+2
        height=(max(b[1][1] for b in bounds)+dy-y)/100+2
        cx,cy=view['paper']
        page=box(cx-w/2,cy-height/2,cx+w/2,cy+height/2)
        others=[box(*sheet['viewportPaperBox']),box(*sheet['bottomStripBox'])]
        others.extend(box(*s['paperBounds']) for s in panel.get('sourceNoteViews',[]))
        if not box(8,8,535,412).covers(page) or any(page.intersects(t) for t in others):
            raise ValueError('原说明视口与主图或说明栏冲突 '+str(page.bounds))
        if dx or dy:
            for h in handles:
                layer=next((a['layer'] for a in plan['layers'] if a['h']==h),nodes[h]['layer'])
                plan.setdefault('referenceGroupMoves',[]).append(dict(handles=[h],layer=layer,displacement=[dx,dy]))
        panel.setdefault('sourceNoteViews',[]).append(dict(center=[x+50*(w-2),y+50*(height-2)],
            width=w,height=height,paper=[cx,cy],paperBounds=list(page.bounds)))


def prepared_leaders(plan):
    from plan_label_clearance import _leader_geometry
    lines=[]
    for item in [*plan.get('kitchenBathHoles',[]),*plan.get('rainwaterPipes',[])]:
        code=item.get('code') or item.get('tag')
        lead=item.get('leader')
        if not code or not lead or len(lead)<2:continue
        stroke,_=_leader_geometry(lead,code)
        for other,line in lines:
            if stroke.crosses(line) or stroke.overlaps(line):
                raise ValueError('设备引线交叉 '+code+' / '+other+' '+str(lead[0]))
        lines.append((code,stroke))


def furniture_set(rows, kind, layer='A-家具'):
    """Freeze the original members, never collect by a handle interval."""
    hs = [r['handle'] for r in rows]
    if len(set(hs)) != len(hs) or not 2 <= len(rows) <= 2000:
        raise ValueError('家具成员重复或不完整')
    bounds = [min(r['bounds'][0][k] for r in rows) for k in (0, 1)]
    bounds += [max(r['bounds'][1][k] for r in rows) for k in (0, 1)]
    return dict(name='PLAN_'+kind+'_'+min(hs, key=lambda h: int(h, 16)), layer=layer, bounds=bounds,
                members=[dict(h=r['handle'], type=r['type'], layer=r['layer']) for r in rows])


def round_dining_sets(rows):
    """Require concentric tops, uniformly spaced seat fronts and complete repeated chair strokes."""
    import math
    def circle(r):
        return r.get('geometry') or r
    linework = [r for r in rows if (r.get('layer') or '').upper() in ('FURNITURE', 'A-家具', '0')
                and r.get('type') in ('AcDbCircle', 'AcDbLine', 'AcDbArc', 'AcDbPolyline', 'AcDbEllipse')
                and r.get('bounds') and r.get('visibleForPlot', True)
                and (r.get('geometry') or {}).get('visibleForPlot', True)]
    used = set()
    for top in linework:
        if top['type'] != 'AcDbCircle' or top['handle'] in used:
            continue
        g = circle(top)
        radius = g.get('radius') or 0
        if not 450 <= radius <= 1800 or not g.get('center'):
            continue
        x, y = g['center'][:2]
        rings, seats, fronts = [], [], []
        for r in linework:
            (u, v), (a, b) = [pt[:2] for pt in r['bounds']]
            dx, dy = (u+a)/2-x, (v+b)/2-y
            dist = math.hypot(dx, dy)
            if dist > radius+620:
                continue
            if r['type'] == 'AcDbCircle' and dist <= 1:
                rings.append(r)
            elif radius-5 <= dist and max(a-u, b-v) <= 650:
                seats.append(r)
                if r['type'] == 'AcDbLine' and dist <= radius+100 and 240 <= math.hypot(a-u, b-v) <= 620:
                    fronts.append(math.atan2(dy, dx))
        n = len(fronts)
        if (len(rings) < 2 or not 4 <= n <= 24 or len(seats) != n*6 or
                max(circle(r).get('radius', 0) for r in rings) != radius or
                not any(r['layer'].upper() in ('FURNITURE','A-家具') for r in seats)):
            continue
        fronts.sort()
        pitch = 2*math.pi/n
        if any(abs(b-a-pitch) > .015 for a, b in zip(fronts, fronts[1:]+[fronts[0]+2*math.pi])):
            continue
        # Compare the endpoints of each spoke with those of the next chair.
        signatures = []
        for r in seats:
            g = circle(r)
            pts = g.get('vertices') or [g.get('a'),g.get('b')]
            if len(pts) != 2 or not all(pts):
                break
            p, q = [complex(pt[0]-x,pt[1]-y) for pt in pts]
            signatures.append((r['type'],p,q,g.get('radius',0)))
        if (len(signatures)!=len(seats) or sum(t[0]=='AcDbArc' for t in signatures)!=2*n or
                sum(t[0]=='AcDbLine' for t in signatures)!=4*n):
            continue
        rotation = complex(math.cos(pitch),math.sin(pitch))
        def repeats(kind, p, q, rad):
            a,b = p*rotation,q*rotation
            return any(kind==t and abs(rad-r)<1 and min(max(abs(a-u),abs(b-v)),max(abs(a-v),abs(b-u)))<1
                       for t,u,v,r in signatures)
        if not all(repeats(*t) for t in signatures):
            continue
        group = rings+seats
        if used.intersection(r['handle'] for r in group):
            continue
        used.update(r['handle'] for r in group)
        yield furniture_set(group,'DINING')


def freeze_furniture_sets(plan, basis, rows, decisions):
    """Scope to this drawing. Preserve other uses, existing blocks and protected objects."""
    targets = {r['h']:r for r in plan.get('layers',[])}
    excluded = {r['h'] for r in plan.get('retire',[])}
    excluded.update(h for r in plan.get('referenceGroupMoves',[]) for h in r['handles'])
    layers = {r['name'] for r in plan.get('layerSpecs',[])}
    lookup = {r['handle']:r for r in rows}
    groups = []
    used = set()
    def register(group):
        if group['layer'] not in layers:
            raise ValueError('缺少家具用途层 '+group['layer'])
        for member in group['members']:
            h = member['h']
            if h in excluded or h in used or member['type'] not in ('AcDbLine','AcDbArc','AcDbCircle','AcDbEllipse','AcDbPolyline'):
                raise ValueError('家具组与现有用途或成员冲突 '+h)
            if h in targets:
                if targets[h].get('endTrim') or targets[h]['layer']!=group['layer']:
                    raise ValueError('家具组与图层或修剪冲突 '+h)
                member['layer'] = targets[h]['layer']
            used.add(h)
        groups.append(group)
    # Explicitly reviewed mixed-layer sets take precedence. Never infer a kitchen
    # appliance or table solely from FURNITURE or a bounding-box intersection.
    for item in (decisions.get('semanticObjects') or {}).get('furnitureSets',[]):
        if item['kind'] not in ('TABLE','COUNTER','SEATING','DINING','APPLIANCE') or not item.get('evidence'):
            raise ValueError('组合家具须登记原图用途依据')
        layer = 'A-洁具、厨具' if item['kind']=='APPLIANCE' else 'A-家具'
        register(furniture_set([lookup[h] for h in item['handles']],item['kind'],layer))
    if 'A-家具' in layers:
        for cabinet in wardrobes(rows):
            hs = cabinet['members']
            if len(hs)<3 or any(h in used or h in excluded or targets.get(h,{}).get('endTrim')
                                or targets.get(h,{}).get('layer','A-家具')!='A-家具'
                                or lookup[h]['layer'].upper() not in ('0','FURNITURE','A-家具','A-洁具、厨具') for h in hs):
                continue
            register(furniture_set([lookup[h] for h in hs],'CABINET'))
        for group in round_dining_sets(rows):
            if any(m['h'] in excluded|used or targets.get(m['h'],{}).get('layer','A-家具')!='A-家具'
                   or targets.get(m['h'],{}).get('endTrim') for m in group['members']):
                continue
            register(group)
    if groups:
        plan['furnitureSets'] = groups
        basis['furnitureSets'] = groups
        # Replace per-root checks only for members checked through the new block.
        basis['layers'] = [r for r in basis.get('layers',[]) if r['handle'] not in used]


def check_furniture_sets(roots, sets, issue):
    """Require reopened inserts, inheritance, placement, and no loose duplicates."""
    for cabinet in wardrobes(roots.values()):
        if len(cabinet['members'])>1 and roots[cabinet['handle']]['layer'] in ('0','A-洁具、厨具','FURNITURE','A-家具'):
            issue('wardrobe-loose',cabinet['handle'],None,'双向交叉格柜体仍为散件，核家具层和成块')
    for row in roots.values():
        if (row.get('layer','').upper()=='FURNITURE' and row.get('visibleForPlot', True)
                and row.get('type') in ('AcDbLine','AcDbArc','AcDbPolyline','AcDbEllipse','AcDbCircle')):
            issue('legacy-furniture-linework',row['handle'],None,'旧家具层仍有可见散件，核实组合及用途')
    bind_furniture(roots,sets,issue)


def bind_furniture(roots,sets,issue=None):
    """Map retired members to an unambiguous, verified live INSERT."""
    from collections import Counter, defaultdict
    names=defaultdict(list)
    for h,r in roots.items():
        if r.get('blockName'):names[r['blockName']].append(h)
    links={}
    for group in sets:
        name = group['name']
        found = names[name]
        members = group['members']
        br=roots[found[0]] if len(found)==1 else {}
        if (br.get('type')!='AcDbBlockReference' or br.get('visibleForPlot') is False
                or any(m['h'] in roots for m in members)):
            if issue:issue('furniture-block',name,None,'成组家具缺失、重复或源散件仍在模型空间')
            continue
        actual = (br.get('lineworkProfile') or {}).get('children') or []
        if (br.get('layer') != group['layer'] or br.get('layerACI') != (254 if group['layer']=='A-家具' else 165)
                or br.get('aci')!=256 or br.get('inheritance')!={'total':len(members),'bad':0}
                or Counter(c['type'] for c in actual)!=Counter(m['type'] for m in members)):
            if issue:issue('furniture-members',name,None,'用途层、块内继承或成员类型数量不符')
            continue
        coords = [x for p in (br.get('bounds') or []) for x in p[:2]]
        if len(coords)!=4 or math.dist(coords,group['bounds'])>.1:
            if issue:issue('furniture-geometry',name,None,'成组家具包围框与源成员不符')
            continue
        for m in members:links[m['h']]=found[0]
    return links


def avoid_project_frame(panel,rows,project):
    """Trim only unused viewport headroom above the top axis circles, at 1:100."""
    from shapely.geometry import box, Polygon
    x,y=panel['center'][:2]
    w,h=panel['width']*50,panel['height']*50
    for r in rows:
        g=r.get('geometry') or {}
        if (r.get('type')!='AcDbPolyline' or not g.get('closed') or len(g.get('vertices',[]))!=4
                or any(g.get('bulges') or [])):continue
        rect=Polygon([v[:2] for v in g['vertices']])
        a,lo,b,hi=rect.bounds
        if not (rect.equals(rect.envelope) and a<x+w and b>x-w and y+h-600<lo<y+h<hi):continue
        labels=[v for v in rows if '项目名称' in v.get('layer','') and v.get('bounds')
                and (v.get('geometry') or {}).get('visibleForPlot') is False
                and rect.contains(box(*v['bounds'][0][:2],*v['bounds'][1][:2]))]
        if len(labels)!=1:continue
        text=labels[0]['geometry'].get('value') or ''
        if len(text)>=2 and text in project:
            return r['handle'],y+h-lo+100


def fit_original_table(plan,basis,rows):
    """Rotate one clipped landscape schedule into a free A3 margin at full scale."""
    from shapely.geometry import box
    nodes={r['handle']:r for r in rows}
    moved={h for a in plan.get('referenceGroupMoves',[]) for h in a['handles']}
    retired={r['h'] for r in plan.get('retire',[])}
    for panel in plan.get('panels',[]):
        layout=panel['name']
        sheets=[s for s in basis.get('constructionDepth',{}).get('titleAndArea',{}).get('sheets',[])
                if s.get('layout')==layout and s.get('paperSize')=='A3' and s.get('replaceDefaultBorder')]
        if len(sheets)!=1 or panel.get('detail') or panel.get('notesView') or panel.get('sourceNoteViews'):continue
        sheet=sheets[0]
        vp=sheet.get('viewportPaperBox')
        if not vp or not panel.get('paperX') or abs(panel['paperX']-(vp[0]+vp[2])/2)>.01:continue
        tables=[n for n in basis['dailyDetails']['originalNotes'] if n['layout']==layout and n['type']=='AcDbBlockReference']
        if len(tables)!=1:continue
        n=tables[0];h=n['handle'];r=nodes[h]
        if h in moved|retired or r.get('isDynamicBlock') or not r.get('bounds'):continue
        if not any(i['h']==h and i['layer']=='A-表格' for i in plan['layers']):continue
        (x,y),(u,v)=[a[:2] for a in r['bounds']]
        cx,cy=panel['center'][:2]
        right=cx+50*panel['width']
        if not (x<right<u and 0<v-y<u-x<panel['height']*100-600):continue
        axes=[q['centre']for q in plan['axes']if abs(q['centre'][1]-cy)<50*panel['height']]
        if not axes:continue
        left=min(a[0]for a in axes)-650-(v-y)
        strip=box(left,cy-(u-x)/2,left+v-y,cy+(u-x)/2)
        if any(s.get('bounds') and s['handle'] not in retired|{h}
               and strip.buffer(100).intersects(box(*s['bounds'][0][:2],*s['bounds'][1][:2])) for s in rows):continue
        # Extend into the unused margin. The paper title and frame keep their own positions.
        shift=max(0,15-panel['paperX']-(left-cx)/100)
        if shift>7 or max(q[0]for q in axes)+600>right-100*shift or vp[0]<14:continue
        if any(s.get('bounds') and s['handle'] not in retired|{h} and
               s['bounds'][1][0]>right-shift*100 and s['bounds'][0][0]<right and
               s['bounds'][1][1]>cy-50*panel['height'] and s['bounds'][0][1]<cy+50*panel['height']
               for s in rows):continue
        cut=vp[0]-14
        panel['center'][0]-=50*cut+100*shift
        panel['width']+=cut;panel['paperX']-=cut/2;vp[0]=14
        n['placedBounds']=[list(strip.bounds[:2]),list(strip.bounds[2:])]
        plan.setdefault('referenceGroupMoves',[]).append(dict(layer='A-表格',handles=[h],quarterTurn=True,
            displacement=[strip.centroid.x-(x+u)/2,strip.centroid.y-(y+v)/2]))
