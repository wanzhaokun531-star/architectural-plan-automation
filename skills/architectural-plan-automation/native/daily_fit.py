"""Local dimension text, side-specific stations, native paired T20 label grips."""
from math import dist
from copy import deepcopy


def symmetric_offsets(stations,diameter):
    # T20 V8 snaps one transverse drag to a radius. Keep true anchors unchanged.
    seq=sorted(set(stations))
    result=dict.fromkeys(seq,0.)
    for i,x in enumerate(seq[:-1]):
        y=seq[i+1]
        if y-x>=diameter+100-.1:continue
        if result[x] or (i+2<len(seq) and seq[i+2]-y<diameter+100):
            raise ValueError('连续三轴需按原生多圈专项排版')
        result[x],result[y]=-diameter/2,diameter/2
    return result


def screen_projection(plan,basis,floors,report):
    from plan_source_graphics import _wall_spans
    for f in floors:
        f['adoptedColumns']={r['handle'] for r in plan.get('columnReplacements',[])}
        for k,sides in enumerate((('south','north'),('west','east'))):
            for side,opposite in (sides,sides[::-1]):
                chain=f['chains'][side]
                pts=chain['points']
                lo,hi=f['env'][1-k],f['env'][3-k]
                def reach(x):
                    spans=_wall_spans(f,k,x)
                    if not spans:return None
                    return (min(p[0] for p in spans)-lo if side==sides[0] else hi-max(p[1] for p in spans))
                keep=[pts[0]]
                for p in pts[1:-1]:
                    x=p[k];gap=reach(x)
                    other=any(abs(t[k]-x)<.1 for t in f['chains'][opposite]['points'])
                    near=[q for q in pts if .1<abs(q[k]-x)<800 and reach(q[k]) is not None and reach(q[k])<=250]
                    if (gap is not None and gap>(hi-lo)/2 and other and near and
                        not any(abs(x-z)<.1 and k==dim for dim,z,_ in f.get('railAxes',[]))):
                        report.setdefault('oppositeOnlyStations',[]).append(dict(chain=chain['key'],station=x,
                            serviceGap=gap,opposite=opposite,local=[q[k] for q in near]))
                    else:keep.append(p)
                keep.append(pts[-1])
                if len(pts)!=len(keep):
                    for obj in (plan,basis):
                        dst=next(v for v in obj['dimensions'] if v['key']==chain['key'])
                        if any(dst.get(name) for name in ('textAlongMM','textNormalMM','oppositeText')):
                            raise ValueError('分侧测站变化后须重排已指定字位')
                        dst['points']=deepcopy(keep)


def fit_chains(plan,basis,report,*,obstacles=None):
    """Only change labels which touch a witness, stem or adjacent value."""
    import math
    adjacent={}
    for c in sorted(plan['dimensions'],key=lambda x:x.get('tier') or 0):
        side=c.get('side')
        if c.get('locked'):continue
        normals=c.get('textNormalMM') or []
        if normals and min(normals)<0<max(normals):
            # A surveyed local chain may already reserve a clear outside row.
            # Preserve its stagger and along-line correspondence for the entire chain.
            if c.get('role')=='local' and c.get('fromSegmentCenter') and not c.get('oppositeText'):
                outer=c['offset']<0 and sum(n<0 for n in normals)>len(normals)/2
                row=min(abs(n) for n in normals if (n<0)==outer)
                new=[n if (n<0)==outer else (-row if outer else row) for n in normals]
                for dst in (c,next(t for t in basis['dimensions'] if t['key']==c['key'])):
                    dst['textNormalMM']=new[:]
            else:report.setdefault('pending',[]).append(c['key']+' 指定字位异侧')
            continue
        if c.get('role')=='local' and c.get('scale')==75 and not any(c.get(k) for k in ('textAlongMM','textNormalMM','oppositeText')):
            k=int(c['orientation']=='vertical')
            xs=[p[k] for p in c['points']]
            base=c['offset']
            direction=1 if base>0 else -1
            # Single column spans use the bounded-axis and ink solver after assembly.
            # An axis circle does not prove a line crosses this particular value.
            if len(xs)==2:
                continue
            ys=[direction*180.]*(len(xs)-1); dx=[0.]*len(ys)
            for j,(lo,hi) in enumerate(zip(xs,xs[1:])):
                if hi-lo<395:
                    ys[j]=direction*380.
                    dx[j]=(-110 if j==0 else 110)
            if any(dx):
                for obj in (c,next(r for r in basis['dimensions'] if r['key']==c['key'])):
                    obj.update(fromSegmentCenter=True,textAlongMM=dx,textNormalMM=ys,oppositeText=[])
            continue
        if side not in ('south','north','east','west') or c.get('tier') not in (1,2,3):continue
        if any(c.get(k) for k in ('textAlongMM','textNormalMM','oppositeText')):continue
        k=int(side in ('east','west'))
        pts=[p[k] for p in c['points']]
        stems=[a['anchor'][k] for a in plan.get('axes',[]) if a['key'].startswith(str(c['floor'])+'-'+side+'-')]
        if c['tier']==1:
            # A hidden circle does not remove the second-tier witness through the opening chain.
            stems.extend(p[k] for other in plan['dimensions'] if other.get('tier')==2 and
                         str(other.get('floor'))==str(c['floor']) and other.get('side')==side for p in other['points'])
        if any(b<=a for a,b in zip(pts,pts[1:])):continue
        # D17. Work in the reading direction. The normal is always up/left.
        # Only the outward witness ends at +250. The inward one crosses both rows.
        outward=side in ('north','west')
        key=(str(c['floor']),side)
        below=[p[k] for t in plan['dimensions'] if t.get('tier')==c['tier']-1 and
               str(t.get('floor'))==key[0] and t.get('side')==side for p in t['points']]
        base=c.get('offset',(1 if outward else -1)*800*c['tier'])
        prev=adjacent.get(key,[])
        # The next tier's diagonal tick also prints on A-AXIS. Leave 100 mm
        # between the raised ink and that baseline, plus clearance at the stem.
        rows=[(240.,stems+pts),(560. if outward else 610.,stems if outward else stems+pts+below)]
        # One more stagger only beyond the end of the first inward witness.
        # Longitudinal order and the native reach limits still apply.
        corridor=(obstacles is not None and not outward and c.get('role')=='opening'
                  and c['tier']==1 and base==-2600 and c.get('visibleExtensionStartMM')==1800
                  and (c.get('scale') or 100)==100)
        if corridor:
            rows.append((1040.,stems))
            cross=c['points'][0][1-k]+(base+1040)*(1-2*k)
            spans=[(a[k],b[k]) for a,b in obstacles if a[1-k]-205<=cross<=b[1-k]+205]
        states={(-math.inf,)*len(rows):(0,[])}
        for i,(a,b) in enumerate(zip(pts,pts[1:])):
            mid=(a+b)/2
            value=str(round(b-a))
            # simplex dimension ink at 1:100. A digit 1 has a narrower advance.
            half=280*(len(value)/3-.1-value.count('1')/15)
            options=[]
            for lane,(y,avoid) in enumerate(rows):
                scale=float(c.get('scale') or 100)
                limit=(b-a)/2+(4.9*scale if b-a<=15*scale else -1)
                xs={mid}|{p+d*(half+62) for p in avoid for d in (-1,1) if abs(p-mid)<limit+half+63}
                for x in xs:
                    if abs(x-mid)>limit or any(abs(x-t)<half+14 for t in avoid):continue
                    if lane==2 and (b-a>1500 or any(lo-half-60<x<hi+half+60 for lo,hi in spans)):continue
                    if any(abs(x-u)<half+w+32 and abs(base+y-v)<320 for u,v,w in prev):continue
                    # Prefer an unused outer bay over stacking either side of an opening at its centre.
                    bias=35 if i and i+2<len(pts) and (x-mid)*((pts[i+2]-b)-(a-pts[i-1]))>0 else 0
                    options.append((abs(x-mid)+(100000 if lane==2 else 0)+lane*(140 if b-a<2*half+40 else 220)+bias,x,lane))
            best={}
            for occupied,(cost,placed) in states.items():
                for delta,x,lane in options:
                    if placed and x<=placed[-1][0]+10 or x-half<occupied[lane]+36:continue
                    ends=occupied[:lane]+(x+half,)+occupied[lane+1:]
                    if ends not in best or cost+delta<best[ends][0]:
                        best[ends]=(cost+delta,placed+[(x,rows[lane][0],half)])
            if not best:
                report.setdefault('pending',[]).append(c['key']+' 同侧净空不足 '+str(i))
                states={}
                break
            states=dict(sorted(best.items(),key=lambda r:r[1][0])[:32])
        if not states:continue
        chosen=min(states.values())[1]
        adjacent[key]=[(x,base+y,h) for x,y,h in chosen]
        shifts=[round(x-(a+b)/2,4) for (x,y,h),a,b in zip(chosen,pts,pts[1:])]
        chosen=[(x,y) for x,y,h in chosen]
        if not any(shifts) and all(y==240 for x,y in chosen):continue
        for chain in (c,next(r for r in basis['dimensions'] if r['key']==c['key'])):
            if any(y==1040 for x,y in chosen):chain['clearWitnessRow']=True
            chain.update(fromSegmentCenter=True,textAlongMM=shifts,textNormalMM=[y for x,y in chosen],oppositeText=[])
        report.setdefault('collisionLayout',{})[c['key']]=chosen


def check_flight(a):
    cfg=a['envelope']
    left,bottom=a['bounds'][0]
    right,top=a['bounds'][1]
    x,y=a['origin']
    approach=cfg['clearApproach']
    side=cfg['sidePassage']
    occupied=max(a['first']-1,a['second']-1)*a['going']+a['landing']
    limits=dict(bottomMM=y-occupied-bottom,sideMM=right-x-a['well'],
                landingZ=a['riser']*a['first'],topGapMM=top-y)
    if (x<left-.1 or y>top+.1 or y-occupied<bottom+approach-.1 or x+a['well']>right-side+.1
            or a['landing']<a['width'] or a['width']<cfg['minimumFlight']
            or a['riser']*a['first']<cfg.get('belowTop',0)+cfg.get('reservedDepth',0)
            or (cfg.get('odd') and (a['first']%2==0 or a['second']%2==0))):
        raise ValueError('楼梯与平台、下部洞口或到达净区冲突 '+a['key'])
    return limits


def _axis_paths(rows):
    from shapely.geometry import LineString
    for row in rows:
        if row.get('layer') != 'A-DOTE' or row.get('visibleForPlot') is False:
            continue
        pts = row.get('vertices') or []
        if len(pts) >= 2:
            yield row['handle'], LineString([p[:2] for p in pts])


def dimension_axis_hits(rows):
    """Check the entire printed envelope against finite axis geometry, including dash gaps."""
    from shapely.geometry import box
    axes = list(_axis_paths(rows))
    for row in rows:
        if row.get('visibleForPlot') is False:
            continue
        for i, segment in enumerate(row.get('dimensionSegments') or []):
            for part in segment.get('textParts') or []:
                if part.get('visibleForPlot') is False or not part.get('bounds'):
                    continue
                a,b = part['bounds']
                ink = box(*a[:2], *b[:2])
                for name, path in axes:
                    if ink.distance(path) <= .01:
                        yield row['handle'], i, part.get('value',''), name


def _local_target(row, axes, obstacles):
    """Single horizontal/vertical native segment. Keep measured geometry and text style."""
    from shapely.geometry import box, LineString
    from shapely.affinity import translate
    g = row['grips']
    k = int(abs(g[1][1]-g[0][1]) > abs(g[1][0]-g[0][0]))
    scale = row['dimensionScale']
    if abs(g[1][1-k]-g[0][1-k]) > .01 or scale <= 0:
        return
    seg, = row['dimensionSegments']
    parts = [t for t in seg.get('textParts',[]) if t.get('visibleForPlot',True)]
    if len(parts) != 1 or not parts[0].get('bounds'):
        return
    a,b = parts[0]['bounds']
    ink = box(*a[:2],*b[:2])
    own = [LineString([p['a'][:2],p['b'][:2]]) for p in seg.get('lineParts',[])
           if p.get('a') and p.get('b') and p.get('visibleForPlot',True)]
    nearby = [(kind,obj) for kind,obj in obstacles if obj.distance(ink)<20*scale]
    axes = [path for _,path in axes if path.distance(ink)<20*scale]
    gap=min((path.distance(ink) for path in axes),default=float("inf"))
    solid_hit=any(kind in ('TDbWall','TDbColumn') and obj.intersects(ink) for kind,obj in nearby)
    fixed=row.get('dimensionFixedExtLen') or 0
    if gap>=(.8*scale if fixed else .01) and not solid_hit:
        return
    start,end = sorted((g[2][k],g[3][k]))
    span = end-start
    centre = (start+end)/2
    reach = 5*scale if span<=15*scale else 0
    base = g[0][1-k]
    normal = g[4][1-k]-base
    sign = 1 if normal>=0 else -1
    along = g[4][k]-centre
    offsets = {along,0.}
    balanced=set()
    # Centre digits in the usable subspan when an eccentric axis divides a short value.
    for path in axes:
        a,b=path.bounds[k],path.bounds[k+2]
        if abs(a-b)<.01 and start<a<end:
            for lo,hi in ((start,a),(a,end)):
                if hi-lo>=ink.bounds[k+2]-ink.bounds[k]+scale*.6:
                    balanced.add((lo+hi)/2-centre)
    offsets.update(balanced)
    for j in range(1,41):
        offsets.update((j*scale/4,-j*scale/4))
    options = []
    wider=max(balanced,key=lambda d: -abs(d)) if balanced else 0
    for u in offsets:
        if abs(u) >= span/2+reach-.1:
            continue
        for v in {normal, *(sign*j*scale for j in (2.4,3,4,5,6,7,-2.4,-4,-6))}:
            if not 1.5*scale<=abs(v)<=650:
                continue
            q = [0.,0.]
            q[k],q[1-k] = centre+u,base+v
            cost = dist(q,g[4][:2]) + abs(v-normal)*1.25 + (scale*3 if v*normal<0 else 0)
            if u in balanced and abs(v-normal)<.1:
                cost-=scale
            if min(base,q[1-k])<max(base,q[1-k]) and any(
                    p.bounds[1-k]==p.bounds[3-k] and min(base,q[1-k])<p.bounds[1-k]<max(base,q[1-k])
                    and p.bounds[k]<=q[k]<=p.bounds[k+2] for p in axes):
                cost+=scale*2
            if abs(u)>span/2:
                cost+=scale*(4 if fixed and u*wider<0 else 3)
            options.append((cost, -u if k else u, q))
    fallback=None
    for _,_,q in sorted(options):
        test = translate(ink,q[0]-g[4][0],q[1]-g[4][1])
        pocket=(q[k]-centre in balanced and abs(q[1-k]-base-normal)<.1)
        if (any(test.distance(p)<scale*(.3 if pocket else .55) for p in axes)
                or any(test.distance(p)<scale*(.3 if pocket else .42) for p in own)
                or any(test.distance(obj)<scale*(4 if kind=='TDbSymbArrow' else .5) for kind,obj in nearby)):
            continue
        # First try a clear slot with one paper millimetre to the grid. A narrow
        # pocket is a fallback only for a genuine hit, never a reason to move twice.
        new_gap=min((p.distance(test) for p in axes),default=float("inf"))
        edge=abs(abs(q[k]-centre)-span/2)
        if not fixed or (new_gap>=scale and edge>=(ink.bounds[k+2]-ink.bounds[k])/2+scale*.6):
            return q, test
        if fallback is None and (gap<=.01 or solid_hit):
            fallback=q,test
    return fallback


def local_text_repairs(rows):
    from shapely.geometry import box, LineString
    axes = list(_axis_paths(rows))
    obstacles = []
    for r in rows:
        if r.get('visibleForPlot') is False or r.get('layer') in ('Defpoints','PUB_TITLE','A-DOTE'):
            continue
        h,kind = r['handle'], r['type']
        if kind == 'TDbDimension2':
            for seg in r.get('dimensionSegments') or []:
                for part in seg.get('textParts') or []:
                    if part.get('bounds'):
                        obstacles.append((h,kind,box(*part['bounds'][0][:2],*part['bounds'][1][:2])))
                for line in seg.get('lineParts') or []:
                    if line.get('a') and line.get('b'):
                        obstacles.append((h,kind,LineString([line['a'][:2],line['b'][:2]])))
        elif kind in ('TDbColumn','TDbWall','TDbSymbArrow') and r.get('bounds'):
            a,b=r['bounds']
            obstacles.append((h,kind,box(*a[:2],*b[:2])))
        elif len(r.get('vertices') or [])>=2:
            pts=[p[:2] for p in r['vertices']]
            obstacles.append((h,kind,LineString(pts+pts[:1] if r.get('closed') else pts)))
        elif r.get('bounds'):
            a,b=r['bounds']
            obstacles.append((h,kind,box(*a[:2],*b[:2])))
    moves=[]
    for r in rows:
        if (r.get('type')!='TDbDimension2' or r.get('layer')!='PUB_DIM'
                or r.get('dimensionScale')!=75 or len(r.get('dimensionSegments') or [])!=1
                or len(r.get('grips',[])) not in (5,8) or r.get('visibleForPlot') is False):
            continue
        target = _local_target(r,axes,((k,o) for h,k,o in obstacles if h!=r['handle']))
        if target:
            q,ink=target
            moves.append({'handle':r['handle'],'index':4,'from':r['grips'][4],'to':q})
            obstacles.append((r['handle'],'placed',ink))
    return moves


def fit_local_axes(plan,basis,survey):
    """Preflight the local 1:75 native prototype after all axis and column generation."""
    if not plan.get('lines'):
        return
    rows=[dict(handle=f'axis-{i}',type='AcDbLine',layer='A-DOTE',vertices=[line['a'],line['b']])
          for i,line in enumerate(plan['lines']) if line.get('a') and line.get('b')]
    for col in plan.get('columnReplacements',[]):
        x,y=col['center']
        w,h=col['width']/2,col['deep']/2
        rows.append(dict(handle=col['handle'],type='TDbColumn',bounds=[[x-w,y-h],[x+w,y+h]]))
    retired={r['h'] for r in plan.get('retire',[]) if 'h' in r}
    for r in survey:
        if r.get('handle') in retired or not r.get('bounds') or r.get('type') not in (
                'TDbWall','TDbColumn','TDbSymbComposing','TDbSymbArrow','TDbSymbMultiLeader',
                'AcDbLine','AcDbPolyline','AcDbText','AcDbMText','TDbDoorWindow'):
            continue
        geom=r.get('geometry') or {}
        rows.append(dict(r,vertices=geom.get('vertices'),closed=geom.get('closed',False)))
    reserved={s.get('dimensionKey') for s in plan.get('shortValuePlacements',[])}
    local={}
    for c in plan['dimensions']:
        if (c.get('role')!='local' or c.get('scale')!=75 or len(c['points'])<2
                or c['key'] in reserved or c.get('oppositeText') or c.get('layer')!='PUB_DIM'):
            continue
        count=len(c['points'])-1
        along=list(c.get('textAlongMM') or [0.]*count)
        normals=list(c.get('textNormalMM') or [180.]*count)
        if len(along)!=count or len(normals)!=count:continue
        for idx,(p,q) in enumerate(zip(c['points'],c['points'][1:])):
            k=int(c['orientation']=='vertical')
            if q[k]<=p[k] or abs(p[1-k]-q[1-k])>.01:
                continue
            sign=1-2*k
            delta=sign*c['offset']
            start,end=list(p[:2]),list(q[:2])
            for v in (start,end):
                v[1-k]+=delta
            centre=(p[k]+q[k])/2
            pos=list(start)
            pos[k]=centre+along[idx]
            pos[1-k]+=sign*normals[idx]
            half=[105.,105.]
            half[k]=63*len(str(round(q[k]-p[k])))
            bounds=[[x+d*w for x,w in zip(pos,half)] for d in (-1,1)]
            lines=[dict(a=start,b=end)]
            for v in (start,end):
                a,b=v[:],v[:]
                side=1 if delta>0 else -1
                a[1-k]+=side*187.5
                b[1-k]-=side*max(0.,abs(delta)-225)
                lines.append(dict(a=a,b=b))
            seg=dict(textParts=[dict(bounds=bounds)],lineParts=lines)
            rows.append(dict(type='TDbDimension2',handle=(c['key'],idx),layer=c['layer'],dimensionScale=75,
                             dimensionFixedExtLen=c.get('fixedExtLen') if count==1 else None,
                             grips=[start,end,p,q,pos],dimensionSegments=[seg]))
            local[(c['key'],idx)]=(c,k,centre,start,along,normals,idx)
    if not local:
        return
    for move in local_text_repairs(rows):
        c,k,centre,start,along,normals,idx=local[move['handle']]
        target=move['to']
        for obj in (c,next(t for t in basis['dimensions'] if t['key']==c['key'])):
            along[idx]=target[k]-centre
            normals[idx]=(1-2*k)*(target[1-k]-start[1-k])
            obj.update(fromSegmentCenter=True,textAlongMM=along[:],textNormalMM=normals[:],oppositeText=[])
