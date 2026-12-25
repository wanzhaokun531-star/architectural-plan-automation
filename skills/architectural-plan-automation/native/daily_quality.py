"""Source geometry only. Never create walls, fixtures or approvals in a DWG."""
import itertools
import math
import re
from collections import defaultdict
from shapely.geometry import LineString, Point, box
import p0_openings as op

T = .5


def xy(p):
    return tuple(round(v, 2) for v in p[:2])


def candidates(rows, floors):
    """Two fully witnessed gap patterns at a storey edge. Ambiguity fails closed."""
    walls = defaultdict(list)
    frames, strokes, lines = {}, {}, {}
    spans = []
    for r in rows:
        h, k = r['handle'], r['type']
        g = r.get('geometry') or {}
        if k == 'TDbWall' and h in floors and r.get('wallStart') and r.get('wallEnd'):
            walls[floors[h]].append((h, xy(r['wallStart']), xy(r['wallEnd']), r.get('wallLeft'), r.get('wallRight')))
        elif k in ('TDbOpening','TDbCornerWin'):
            spans.extend(op.opening_spans(r))
        elif g.get('visibleForPlot') and k == 'AcDbPolyline' and not any(g.get('bulges',())):
            v = [xy(p) for p in g.get('vertices',())]
            if g.get('closed') and len(v)==4 and LineString(v+[v[0]]).is_simple:
                frames[h] = set(v)
            elif len(v)==3 and not g.get('closed'):
                strokes[h] = v
        elif g.get('visibleForPlot') and k=='AcDbLine' and g.get('a') and g.get('b'):
            lines[h] = {xy(g['a']),xy(g['b'])}
    for floor, group in walls.items():
        for dim in (0,1):
            def pt(x,y):
                return (x,y) if dim==0 else (y,x)
            ends = [(h,*pt(*p),*pt(*q),w) for h,a,b,w,z in group if w and w==z and w>0
                    for p,q in ((a,b),(b,a))]
            limits = [pt(*p)[1] for _,a,b,_,_ in group for p in (a,b)]
            for h,x,y,u,v,w in ends:
                if y not in (min(limits),max(limits)):
                    continue
                for j,t,s,m,l,z in ends:
                    if h==j or s!=y or t<=x or z!=w:
                        continue
                    a,b = pt(x,y),pt(t,y)
                    edge = LineString([a,b])
                    if any(edge.distance(span)<=w for span in spans):
                        continue
                    if any(edge.intersection(LineString([p,q])).length>T or
                           edge.crosses(LineString([p,q])) for _,p,q,_,_ in group):
                        continue
                    corners = {pt(X,Y) for X in (x,t) for Y in (y-w,y+w)}
                    common = dict(floor=floor, ends=[h,j], start=a, end=b, half=w)
                    if y==l==v and u<x<t<m:
                        for f,c in frames.items():
                            if c!=corners:
                                continue
                            for k,pts in strokes.items():
                                if any(set(pts[::2])=={pt(x,y-d),pt(t,y-d)} and
                                       pts[1]==pt((x+t)/2,y+d) for d in (-w,w)):
                                    yield dict(common, kind='framed', evidence=[f,k])
                    if not (u==x and m==t and v==l and v!=y):
                        continue
                    d = w if y>v else -w
                    for tip,X,B,sign in ((j,t,x,1),(h,x,t,-1)):
                        if sum(Point(pt(X,y)).distance(LineString([p,q]))<T for _,p,q,_,_ in group)!=1:
                            continue
                        if any(LineString([pt(X,y),pt(X,l)]).distance(span)<=w for span in spans):
                            continue
                        if not any({p,q}=={pt(X,l),pt(B,l)} or
                                   LineString([p,q]).buffer(T).covers(LineString([pt(X,l),pt(B,l)]))
                                   for _,p,q,_,_ in group):
                            continue
                        for k,pair in lines.items():
                            if pt(B+sign*w,y+d) not in pair or len(pair)!=2:
                                continue
                            R,Y=pt(*next(iter(pair-{pt(B+sign*w,y+d)})))
                            if Y!=y+d or not 0<(X-R)*sign<=2*w:
                                continue
                            posts=[f for f,c in lines.items() if c=={pt(R,y-w),pt(R,y+w)}]
                            twins=[f for f,c in lines.items() if len(c)==2 and
                                   {pt(*p)[0] for p in c}=={R,B+sign*w} and
                                   len({pt(*p)[1] for p in c})==1 and
                                   all(0<abs(pt(*p)[1]-Y)<2*w for p in c)]
                            if len(posts)==len(twins)==1:
                                yield dict(common, kind='rail', free=tip, evidence=[k,*posts,*twins])


def _column_returns(rows, floors, components):
    # Only measured rectangular replacements. Two perpendicular free wall
    # ends must meet adjacent faces, one in contact and one within drafting
    # precision. This is an enclosure hypothesis, never a wall or host edit.
    from p0_components import _normalize_records
    records={c.get('sourceHandle'):c for c in _normalize_records((components or {}).get('columns'))
             if c.get('disposition')=='convert_to_native'}
    if not records:return
    walls=[(r['handle'],xy(r['wallStart']),xy(r['wallEnd']),r.get('wallLeft'),r.get('wallRight'))
           for r in rows if r['type']=='TDbWall' and r['handle'] in floors and r.get('wallStart') and r.get('wallEnd')]
    spans=[sp for r in rows if r['type'] in op._OPENINGS for sp in op.opening_spans(r)]
    for r in rows:
        c=records.get(r['handle'])
        if not c or r['type']!='AcDbPolyline' or not c.get('center'):continue
        g=r.get('geometry') or r
        pts=[xy(p) for p in g.get('vertices',())]
        if (g.get('visibleForPlot') is False or not g.get('closed') or len(pts)!=4
                or any(g.get('bulges',())) or not LineString(pts+pts[:1]).is_simple):continue
        section=LineString(pts).envelope
        if not section.area or set(pts)!=set(section.exterior.coords):continue
        a,b,x,y=section.bounds
        if xy(c['center'])!=xy(section.centroid.coords[0]) or (c.get('width'),c.get('deep'))!=(round(x-a,2),round(y-b,2)):continue
        ends=[]
        for h,p,q,w,z in walls:
            if not w or w!=z or w<=0 or math.dist(p,q)<2*w:continue
            for i,j in ((p,q),(q,p)):
                k=int(i[0]==j[0])
                if i[1-k]!=j[1-k] or i[k]==j[k]:continue
                if not (a,b)[1-k]+w-T<=i[1-k]<=(x,y)[1-k]-w+T:continue
                face=(a,b)[k] if i[k]>j[k] else (x,y)[k]
                delta=abs(i[k]-face)
                if delta<=min(5,w*.05) and abs(j[k]-face)>w:
                    ends.append((h,i,w,k,delta))
        if len(ends)!=2:continue
        (h,p,w,k,d),(f,q,z,m,e)=ends
        if k==m or floors[h]!=floors[f] or min(d,e)>T:continue
        if any(section.distance(sp)<=max(w,z) for sp in spans):continue
        link=LineString([p,q])
        if any(wh not in (h,f) and floors[wh]==floors[h] and link.distance(LineString([u,v]))<=T
               for wh,u,v,_,_ in walls):continue
        yield dict(kind='column-return',floor=floors[h],ends=[h,f],start=p,end=q,half=min(w,z),
                   evidence=[r['handle']],faceResidualMM=[round(d,2),round(e,2)])


def scenarios(rows, floors, inputs, components=None):
    gaps = list(candidates(rows,floors))
    if len(gaps)<=4:gaps.extend(_column_returns(rows,floors,components))
    if not gaps or sum(g['kind']!='column-return' for g in gaps)>4:
        return {}, dict(gaps=gaps, stable={}, unresolved={})
    rows=[dict(r,floor=floors[r['handle']]) if r.get('handle') in floors and r['type']=='TDbWall' else r for r in rows]
    base = op.inventory(rows,inputs)
    variants=[]
    for bits in itertools.product((False,True),repeat=sum(a['kind']=='rail' for a in gaps)):
        toggles=iter(bits)
        objects=list(rows)
        for i,g in enumerate(gaps):
            if g['kind']=='rail' and next(toggles):
                objects=[o for o in objects if o['handle']!=g['free']]
                continue
            a,b,w=g['start'],g['end'],g['half']
            objects.append(dict(handle='@hypothesis'+str(i),type='TDbWall',wallStart=a,wallEnd=b,
                                wallLeft=w,wallRight=w,grips=[a,b],layer='WALL',floor=g['floor']))
        variants.append(op.inventory(objects,inputs))
    stable,unresolved={},{}
    for h,val in base.items():
        if val['side']!='unknown':
            continue
        options=[v[h] for v in variants]
        if (all(o==options[0] for o in options) and options[0]['side'] in ('interior','exterior')
                and val['kind']==options[0]['kind']):
            stable[h]=options[0]
        else:
            unresolved[h]=[v['side'] for v in options]
    return stable,dict(gaps=gaps,stable={h:v['side'] for h,v in stable.items()},unresolved=unresolved)


def fixtures(rows, bindings, sha):
    by={r['handle']:r for r in rows}
    anchors={}
    for item in bindings:
        h=item['handle']
        r=by[h]
        g=r['geometry']
        a,b=map(xy,r['bounds'])
        dims=sorted(t-s for s,t in zip(a,b))
        # Non-dynamic sanitary blocks with an insertion point on the fixture itself.
        # A project must bind the complete source geometry in addition to the box and type.
        import hashlib,json
        proof=hashlib.sha256(json.dumps(g,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        inline=(item.get('geometrySHA256')==proof and item.get('visibleFixture') is True and
                box(*a,*b).buffer(1).covers(Point(xy(r['grips'][0]))) and
                sum(k['type']=='AcDbLine' for k in g.get('children',()))>=4 and
                any(k['type'] in ('AcDbArc','AcDbEllipse','AcDbSpline') for k in g.get('children',())))
        if (not sha or item['sourceSHA256']!=sha or h in anchors or item['role']!='toilet'
                or r['type']!='AcDbBlockReference' or not g.get('visibleForPlot') or g.get('isDynamicBlock')
                or item['blockName']!=r.get('blockName') or not item.get('reason')
                or list(map(xy,item['bounds']))!=[a,b] or not (250<=dims[0]<=650 and 450<=dims[1]<=1000)
                or (not inline and (sum(c['type'] in ('AcDbCircle','AcDbArc') for c in g.get('children',()))<2
                or box(*a,*b).buffer(1000).covers(Point(xy(r['grips'][0])))))):
            raise ValueError('洁具绑定与原图静态可见轮廓或偏置条件不符 '+h)
        anchors[h]=[(x+y)/2 for x,y in zip(a,b)]
    return anchors


def compile_basis(plan,basis,rows,config,evidence):
    import p0_datums
    sha=basis['sourceSHA256']
    floors,conflicts=op.build_wall_floor_map(basis.get('wallHeights'))
    bindings=config.get('fixtureAnchors',[])
    anchors=fixtures(rows,bindings,sha)
    stable,trace=scenarios(rows,{} if conflicts else floors,evidence.get('openings') or {},evidence.get('confirmedComponents'))
    trace.update(anchors=anchors,sourceSHA256=sha)
    basis['dailyQuality']=trace
    evidence['fixtureAnchors']=bindings
    records=evidence.get('datums') or []
    for r in records:
        if r.get('basis')!='derived' or not r.get('offsetMM'):
            continue
        options={}
        for ref in records:
            if ref.get('basis')=='provisional-offset':
                candidate=dict(r,basis='provisional-offset',**{k:ref.get(k) for k in ('recordFile','recordSHA256','quote')})
                if p0_datums._provisional_offset(candidate,sha):
                    options[candidate['recordSHA256']]=candidate
        if len(options)==1:
            adopted=next(iter(options.values()))
            for p in plan.get('datums',[]):
                if p==r:
                    p.update(adopted)
            r.update(adopted)
    for pending in evidence.get('pendingDecisions',[]):
        if covers_offsets(pending,records):
            pending['scope']='provisional-offset'
            pending['question']+=' 暂定完成面仅限核对稿，须保留设计复核。'


def covers_offsets(pending,records):
    offsets=[r for r in records if r.get('basis')=='provisional-offset']
    text=pending.get('question','')
    if offsets and '待核' in text and all('暂降' in (r.get('quote') or '') for r in offsets):
        clauses=[r['location']+'暂降'+str(-r['offsetMM'])+'mm' for r in offsets]
        if all((r.get('quote') or '')=='，'.join(clauses) for r in offsets):
            return all(text.count(c)==1 and text.count(r['location']+'暂降')==1 for r,c in zip(offsets,clauses))
    return bool(offsets and '待核' in text and all(
        r['location'].removesuffix('地坪') in text and r['offsetMM']<0 and
        re.search(re.escape(r['location'].removesuffix('地坪'))+r'暂降\s*'+str(abs(r['offsetMM']))+r'(?![\d.])',text)
        for r in offsets))
