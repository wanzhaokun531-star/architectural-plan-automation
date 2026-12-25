"""Classify plan projections and loose geometry only from the current drawing."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import math
import re


def _box(r):
    b = r.get('bounds')
    if b and len(b)==2 and all(len(p)>=2 for p in b):
        return tuple(round(v,2) for p in b for v in p[:2])


def _center(b):
    return tuple((b[i]+b[i+2])/2 for i in (0,1))


def _in(p,b):
    return all(b[i]<=p[i]<=b[i+2] for i in (0,1))


def _segment(r):
    g = r.get('geometry') or {}
    pts = r.get('vertices') or (g.get('a'),g.get('b'))
    if r.get('type')=='AcDbLine' and len(pts)==2 and all(pts):
        return tuple(tuple(round(v,2) for v in p[:2]) for p in pts)
    return ()


def _rectangle(r):
    g = r.get('geometry') or r
    b = _box(r)
    if not b or r['type']!='AcDbPolyline' or not g.get('closed') or any(g.get('bulges') or ()):
        return False
    vertices = [tuple(round(v,2) for v in p[:2]) for p in g.get('vertices') or ()]
    corners = {(b[x],b[y]) for x in (0,2) for y in (1,3)}
    return (len(corners)==4 and set(vertices)==corners and
            sum(p!=q for p,q in zip(vertices,vertices[1:]+vertices[:1]))==4 and
            all(p[0]==q[0] or p[1]==q[1] for p,q in zip(vertices,vertices[1:]+vertices[:1])))


def support_groups(rows, registrations):
    """Use a repeated bay only for plan layout. No inferred column type, z or demolition."""
    matches = defaultdict(list)
    for reg in registrations:
        origin = reg['origin']
        local = [r for r in rows if (b:=_box(r)) and _in(_center(b),reg['bounds'])
                 and (r.get('geometry') or r).get('visibleForPlot') is not False]
        walls = [r for r in local if r['type']=='TDbWall' and r.get('wallStart') and r.get('wallEnd')
                 and (r.get('wallTotalWidth') or 0)>=180]
        if not walls:
            continue
        lines = {tuple(sorted(pts)):r['handle'] for r in local if (pts:=_segment(r))
                 and r['layer'] in ('STEP','ROOF','DETAIL')}
        for side,k,sign in [('south',1,-1),('north',1,1),('west',0,-1),('east',0,1)]:
            t = 1-k
            def point(u,v):
                return (u,v) if k==1 else (v,u)
            exterior = max(sign*w[p][k] for w in walls for p in ('wallStart','wallEnd'))
            groups = defaultdict(list)
            for r in local:
                if r['layer'] not in ('STEP','ROOF') or not _rectangle(r):
                    continue
                b = _box(r)
                lo,hi = b[t],b[t+2]
                outer,inner = (b[k],b[k+2]) if sign<0 else (b[k+2],b[k])
                if (0<sign*inner-exterior<6000 and 250<=hi-lo<=1200 and 250<=abs(outer-inner)<=1200):
                    groups[outer,inner,round(hi-lo,2),r['layer']].append((lo,hi,r['handle']))
            for (outer,inner,width,layer),group in groups.items():
                group.sort()
                if len(group)<3 or any(a[1]>=b[0] for a,b in zip(group,group[1:])):
                    continue
                links = [lines.get((point(a[1],outer),point(b[0],outer))) for a,b in zip(group,group[1:])]
                if not all(links):
                    continue
                returns = []
                for x in (group[0][0],group[-1][1]):
                    corner = point(x,inner)
                    hits = [h for ends,h in lines.items() if corner in ends and
                            any(p[t]==x and p!=corner and abs(sign*p[k]-exterior)<=250 for p in ends)]
                    if len(hits)==1:
                        returns.extend(hits)
                if len(returns)!=2:
                    continue
                stations = [(a+b)/2 for a,b,_ in group]
                wall_ids = []
                for x in stations:
                    aligned = [w['handle'] for w in walls if all(abs(w[p][t]-x)<=10
                               for p in ('wallStart','wallEnd')) and abs(w['wallStart'][k]-w['wallEnd'][k])>200]
                    if aligned:
                        wall_ids.append(sorted(aligned)[0])
                if len(wall_ids)!=len(group):
                    continue
                coord = (outer+inner)/2
                key = (side,tuple(round(x-origin[t],1) for x in stations),round(coord-origin[k],1),
                       width,abs(outer-inner))
                matches[key].append(dict(floor=str(reg['floor']),side=side,coord=coord,layer=layer,
                    handles=[h for _,_,h in group],centers=[list(point(x,coord)) for x in stations],
                    links=links,returns=returns,wallHandles=wall_ids,
                    reason='跨层同位、逐跨相接、两侧回接且逐柱对墙轴，仅采用平面柱轴'))
    return [p for group in matches.values() if len({p['floor'] for p in group})>=2
            and {p['layer'] for p in group}=={'STEP','ROOF'} for p in group]


def support_edges(groups, edges, envelope):
    out = {}
    for item in groups:
        side = item['side']
        idx = ('west','south','east','north').index(side)
        ref = out.get(side,edges.get(side,{})).get('coord',envelope[idx])
        if (item['coord']-ref)*(-1 if idx<2 else 1) > .1:
            out[side] = item
    return out


def block_use(row):
    g = row.get('geometry') or {}
    props = g.get('dynamicProperties') or {}
    values = props.values() if isinstance(props,dict) else ()
    return ' '.join(str(x) for x in (g.get('blockName',''),*values) if isinstance(x,str))


def _backed(b,walls):
    k = 0 if b[2]-b[0]<b[3]-b[1] else 1
    t = 1-k
    for w in walls:
        c = _box(w)
        if (c[t]<=b[t] and c[t+2]>=b[t+2] and
                (abs(c[k+2]-b[k])<1 or abs(c[k]-b[k+2])<1)):
            return w['handle']


def _counter(a,b,walls,blocks,kitchens):
    one,two = _segment(a),_segment(b)
    joint = set(one)&set(two)
    if len(joint)!=1:
        return
    p = next(iter(joint))
    ends = [next((e for e in s if e!=p),None) for s in (one,two)]
    if not all(ends) or p not in [(ends[0][0],ends[1][1]),(ends[1][0],ends[0][1])]:
        return
    ends.sort(key=lambda e:e[0]==p[0])
    facings = []
    limits = []
    fixtures = []
    for k in (0,1):
        t = 1-k
        d = ends[k][k]-p[k]
        if abs(d)<900:
            return
        i = 2 if d>0 else 0
        # The long edge ends against one wall and is parallel to the opposite face.
        near = [c for w in walls if (c:=_box(w)) and c[t]<=p[t]<=c[t+2]
                and 450<=(p[k]-c[k+i])*(1 if d>0 else -1)<=750]
        far = [w for w in walls if (c:=_box(w)) and c[t]<=p[t]<=c[t+2]
               and abs(c[k+2-i]-ends[k][k])<1]
        if len(near)!=1 or not far:
            return
        face = near[0][k+i]
        limits.append(sorted((face,ends[k][k])))
        facings.append(far[0]['handle'])
        lo,hi = sorted((p[t],ends[t][t]))
        fixtures.append([r for r in blocks if (c:=_box(r)) and c[k]>=min(face,p[k])-35
                         and c[k+2]<=max(face,p[k])+35 and lo<=c[t] and c[t+2]<=hi
                         and re.search('灶台|灶具|水槽|洗菜盆',block_use(r))])
    if not all(fixtures):
        return
    rooms = [r for r in kitchens if all(l<=v<=h for v,(l,h) in zip(_center(_box(r)),limits))]
    if len(rooms)==1:
        return [rooms[0]['handle'],*facings,*(rs[0]['handle'] for rs in fixtures)]


def zero_assignments(rows,floors,changed,text):
    """Return drawing-backed assignments. Leave unsupported objects in place for review."""
    for f in floors:
        local = [r for r in f['rows'] if _box(r)]
        walls = [r for r in local if r['type']=='TDbWall']
        blocks = [r for r in local if r['type']=='AcDbBlockReference' and r['layer']=='FURNITURE']
        zero = [r for r in local if r['layer']=='0' and r['handle'] not in changed]
        lines = [r for r in zero if _segment(r)]
        landscape = [r for r in local if r['layer']=='LANDSCAPE' and _segment(r)]
        for r in lines:
            a,b = _segment(r)
            hits = [w for w in landscape if r.get('aci')==w.get('aci') and
                    (pts:=_segment(w)) and set(pts)&{a,b} and a!=b and pts[0]!=pts[1] and
                    abs(sum((b[i]-a[i])*(pts[1][i]-pts[0][i]) for i in (0,1)))<.1]
            if hits and all(not (set(_segment(w)) & {a,b}) or w['layer'] in ('0','LANDSCAPE')
                            for w in local if w['type']=='AcDbLine'):
                yield r,'LANDSCAPE',f,'同色正交端点与景观线相接 '+','.join(w['handle'] for w in hits)
        kitchens = [r for r in local if r['layer']=='A-房间名称' and '厨房' in text(r)]
        if kitchens:
            for a,b in combinations(lines,2):
                if a['handle'] in changed or b['handle'] in changed:
                    continue
                proof = _counter(a,b,walls,blocks,kitchens)
                if proof:
                    for r in (a,b):
                        yield r,'A-洁具、厨具',f,'厨房双墙面、相接台面及两侧厨具 '+','.join(proof)
        repeated = defaultdict(list)
        for r in zero:
            if not _rectangle(r):
                continue
            b = _box(r)
            wall = _backed(b,walls)
            k = 0 if b[2]-b[0]<b[3]-b[1] else 1
            t = 1-k
            if not wall or not 200<=b[k+2]-b[k]<=600 or b[t+2]-b[t]<1000:
                continue
            tv = [w for w in blocks if '电视' in block_use(w) and (c:=_box(w))
                  and abs(c[t]-b[t])<=20 and abs(c[t+2]-b[t+2])<=20
                  and c[k]>=b[k]-10 and c[k+2]<=b[k+2]+10]
            if len(tv)==1:
                yield r,'A-家具',f,'贴墙且与电视块边界对齐 '+wall+' '+tv[0]['handle']
                continue
            details = [w for w in local if w['layer']=='DETAIL' and w.get('blockName')
                       and math.dist(_center(_box(w)),_center(b))<1]
            if len(details)==1:
                ref = details[0]
                repeated[ref['blockName'],b[2]-b[0],b[3]-b[1]].append((r,wall,ref['handle']))
        for group in repeated.values():
            if len({x[2] for x in group})>=2:
                for r,wall,h in group:
                    yield r,'DETAIL',f,'同型贴墙轮廓与重复详图块同心 '+wall+' '+h
    for r in rows:
        if r['layer']!='0' or r['type']!='AcDbBlockReference' or r['handle'] in changed:
            continue
        b = _box(r)
        if not b or not all(any(b[i+2]<f['floorBounds'][i] or b[i]>f['floorBounds'][i+2]
                                 for i in (0,1)) for f in floors):
            continue
        if all(k in text(r) for k in ('工程名称','图纸名称','图号','比例')):
            yield r,'参考-原图框',floors[0],'各层范围之外的原图签块，按四项图签字段识别并保留'
