"""Plan placements derived exclusively from the drawing, not previous viewports."""
from __future__ import annotations

import math


def _bounds(row):
    b = row.get('bounds') or []
    if len(b) == 2 and all(len(p) >= 2 for p in b):
        return (*b[0][:2], *b[1][:2])


def _terrace_label(row):
    if row.get('type') != 'AcDbText' or row.get('layer') != 'A-房间名称':
        return False
    g = row.get('geometry') or {}
    if g.get('visibleForPlot') is False or row.get('visibleForPlot') is False:
        return False
    text = g.get('value') or ''.join(p.get('value', '') for p in row.get('parts', [])
                                    if p.get('kind') == 'text' and p.get('visibleForPlot') is not False)
    return str(text).strip().endswith('露台')


def terrace_edges(rows, envelope):
    """Find a labelled projecting bay with two wall returns and paired parapet lines.

    Work on the intake geometry or the independently reopened source model.
    The structural envelope, axis stations and measured totals are immutable.
    """
    edges, labels, proof = [], [], {}
    for row in rows:
        b = _bounds(row)
        if not b:
            continue
        if _terrace_label(row):
            labels.append((row['handle'], [(b[0]+b[2])/2, (b[1]+b[3])/2]))
        elif (row.get('type') == 'AcDbLine' and row.get('layer') in ('ROOF','A-屋面','RAILING','A-栏杆')
              and row.get('visibleForPlot') is not False
              and (row.get('geometry') or {}).get('visibleForPlot') is not False):
            for k in (0, 1):
                t = 1-k
                if b[k+2]-b[k] < .1 and b[t+2]-b[t] > 250:
                    edges.append((k,b[k],b[t],b[t+2],row['handle']))
    names = ('west','south','east','north')
    def include(idx, coord, evidence):
        side = names[idx]
        sign = -1 if idx<2 else 1
        limit = proof.get(side, {}).get('coord',envelope[idx])
        if sign*(coord-envelope[idx])>250 and sign*(coord-limit)>.1:
            proof[side] = dict(coord=coord, structural=envelope[idx], **evidence)
    for h, pt in labels:
        outside = [idx for idx,limit in enumerate(envelope)
                   if (pt[idx%2]-limit)*(-1 if idx<2 else 1)>250]
        if len(outside)!=1:
            continue
        idx = outside[0]
        k,t = idx%2, 1-idx%2
        sign = -1 if idx<2 else 1
        face = envelope[idx]
        candidates = []
        for dim,x,lo,hi,outer in edges:
            if dim!=k or not lo<pt[t]<hi or sign*(x-pt[k])<=0:
                continue
            def returns_at(y):
                return [handle for d,c,a,b,handle in edges if d==t and abs(c-y)<.1
                        and abs((b if sign>0 else a)-x)<.1
                        and (a if sign>0 else b)*sign <= face*sign+300]
            low,high = returns_at(lo),returns_at(hi)
            inner = [handle for d,c,a,b,handle in edges if d==k and 80<=sign*(x-c)<=400
                     and sign*(c-pt[k])>0 and 0<=a-lo<=1000 and 0<=hi-b<=1000
                     and b-a >= .8*(hi-lo)]
            if len(low)==len(high)==len(inner)==1:
                candidates.append((x,lo,hi,dict(label=h,outer=outer,inner=inner[0],returns=low+high)))
        if len(candidates)==1:
            x,lo,hi,evidence = candidates[0]
            include(idx,x,evidence)
            include(t,lo,evidence)
            include(t+2,hi,evidence)
    return proof


def folded_station(row, circle, side, guides):
    """Use a bent label's true station only with the native arm, straight tail and axis."""
    grips = row.get('grips') or []
    if len(grips)<2 or not all(len(p)>=2 for p in grips[:2]):
        return None
    i = 0 if side in ('south','north') else 1
    j = 1-i
    sign = 1 if side in ('east','north') else -1
    bend,center = grips[0][:2], circle['center'][:2]
    radius = circle.get('radius') or 0.
    # A T20 grip offset keeps both the stem and its diagonal in the same object.
    if (row.get('type')=='TDbAxisLabelSet' and row.get('layer')=='A-AXIS' and
        len(grips)>=3 and len(grips[2])>=2 and radius>0 and
        math.dist(center,grips[1][:2])<.1 and abs(abs(center[i]-bend[i])-radius)<.1):
        elbow=grips[2][:2]
        if (abs(elbow[i]-bend[i])<.1 and sign*(elbow[j]-bend[j])>.1 and
                abs(sign*(center[j]-elbow[j])-radius)<.1):
            rim=[center[k]+(elbow[k]-center[k])/math.sqrt(2) for k in (0,1)]
            def segment(p,q):
                return any(v.get('kind')=='line' and v.get('visibleForPlot') and
                           v.get('layer')=='A-AXIS' and v.get('a') and v.get('b') and
                           any(math.dist(v[a][:2],p)<.1 and math.dist(v[b][:2],q)<.1
                               for a,b in [('a','b'),('b','a')]) for v in row.get('parts',[]))
            axes=[g for g in guides if g.get('type')=='AcDbLine' and g.get('layer')=='A-DOTE' and
                  g.get('visibleForPlot') and len(g.get('vertices',[]))==2 and
                  all(abs(p[i]-bend[i])<.1 for p in g['vertices']) and
                  any(math.dist(p[:2],bend)<.1 for p in g['vertices']) and
                  any(sign*(p[j]-bend[j])<-.1 for p in g['vertices'])]
            if len(axes)==1 and segment(bend,elbow) and segment(elbow,rim):
                return dict(station=bend[i],tail=row['handle'],axis=axes[0]['handle'],nativeGrip=True)
    dx,dy = center[0]-bend[0],center[1]-bend[1]
    length = math.hypot(dx,dy)
    if (radius<=0 or length<=radius or abs(abs(dx)-abs(dy))>.1 or
            sign*(center[j]-bend[j])<=0 or math.dist(center,grips[1][:2])>.1):
        return None
    rim = [center[n]+(bend[n]-center[n])*radius/length for n in (0,1)]
    def joined(a,b,pts):
        return len(pts)==2 and all(len(p)>=2 for p in pts) and any(
            math.dist(a,u[:2])<.1 and math.dist(b,v[:2])<.1 for u,v in (pts,pts[::-1]))
    if not any(p.get('kind')=='line' and p.get('visibleForPlot') and
               joined(bend,rim,[p.get('a') or [],p.get('b') or []]) for p in row.get('parts',[])):
        return None
    lines = []
    for g in guides:
        if g.get('type')!='AcDbLine' or not g.get('visibleForPlot') or g.get('layer') not in ('A-AXIS','A-DOTE'):
            continue
        ends = g.get('vertices') or []
        if len(ends)==2 and all(len(p)>=2 and abs(p[i]-bend[i])<.1 for p in ends):
            a,b = sorted(ends,key=lambda p:sign*p[j])
            if abs(a[j]-b[j])>.1:
                lines.append((g,a[:2],b[:2]))
    pairs = [(g['handle'],ax['handle']) for g,anchor,end in lines if g['layer']=='A-AXIS'
             and math.dist(end,bend)<.1 for ax,_,end_axis in lines if ax['layer']=='A-DOTE'
             and math.dist(end_axis,anchor)<.1]
    if len(pairs)==1:
        return dict(station=bend[i],tail=pairs[0][0],axis=pairs[0][1])


def elevation_moves(rows, lines, report):
    """Move a four-grip label past a crossing axis without translating its datum."""
    result = []
    occupied = []
    for row in rows:
        if row.get('type')!='TDbSymbElevation' or len(row.get('grips') or ())!=4 or not _bounds(row):
            continue
        g = row.get('geometry') or {}
        words = [c for m in g.get('children',[]) for c in m.get('children',[])
                 if c.get('type')=='AcDbText' and c.get('visibleForPlot') and c.get('value')]
        if len(words)!=1 or not words[0].get('position'):
            continue
        w = words[0]
        anchor,_,_,at = [p[:2] for p in row['grips']]
        left, y = w['position'][:2]
        right,top = at[0],y+w['height']
        if abs(at[1]-y)>.1 or right<=left or abs(w.get('rotation',0))>.001:
            continue
        def intersects(b, gap):
            return (b[0]<right+dx+gap and b[2]>left+dx-gap
                    and b[1]<top+dy+gap and b[3]>y+dy-gap)
        axes = [(min(a[0],b[0]),min(a[1],b[1]),max(a[0],b[0]),max(a[1],b[1]))
                for a,b in ((line['a'],line['b']) for line in lines)]
        dx = dy = 0
        xs = [b[0] for b in axes if b[2]-b[0]<.1 and intersects(b,.01)]
        ys = [b[1] for b in axes if b[3]-b[1]<.1 and intersects(b,.01)]
        if not (xs or ys):
            continue
        offsets = ([math.floor(min(xs)-right-150),math.ceil(max(xs)-left+150)] if xs else [0])
        # A horizontal axis cannot be cleared by sliding left or right. Keep the ink
        # above its native baseline and stop short of the next annotation.
        lifts = [math.ceil(max(ys)-y+m) for m in (150,125,100)] if ys else [0]
        for dx,dy in sorted(((u,v) for u in offsets for v in lifts), key=lambda t:abs(t[0])):
            if (math.hypot(dx,dy)>500 or right+dx<anchor[0]+400
                    or any(intersects(b,100) for b in axes+occupied)):
                continue
            if any(b and intersects(b,100 if dy else 50)
                   for r in rows if r is not row and r.get('type') in
                   ('TDbWall','TDbColumn','TDbOpening','AcDbText','TDbText','TDbSymbElevation','AcDbBlockReference')
                   and r.get('layer')!='0' for b in [_bounds(r)]):
                continue
            result.append({'handle':row['handle'],'anchor':anchor,'from':at,'textOffsetX':dx,
                           'value':w['value'].replace('%%P','±')})
            if dy:
                result[-1]['textOffsetY'] = dy
            occupied.append((left+dx,y+dy,right+dx,top+dy))
            break
        else:
            report['pending'].append('标高文字缺少安全的局部移位空间 '+row['handle'])
    return result


def check_elevation_moves(moves, source, reopened):
    """Compare source and final native grips, value and identity, without writer receipts."""
    def check(row, anchor, grip, value):
        grips = row.get('grips') or []
        labels = [str(p['value']).replace('%%P','±') for p in row.get('parts',[])
                  if p.get('kind')=='text' and p.get('visibleForPlot') and p.get('value')]
        return (row.get('type')=='TDbSymbElevation' and row.get('visibleForPlot') and len(grips)==4
                and math.dist(grips[0][:2],anchor)<.025 and math.dist(grips[3][:2],grip)<.025
                and labels==[value])
    before = {r['handle']:r for r in source if r.get('type')=='TDbSymbElevation'}
    after = {r['handle']:r for r in reopened if r.get('type')=='TDbSymbElevation'}
    for m in moves:
        h,point,value = m['handle'],m['anchor'],m['value']
        target = [m['from'][0]+m['textOffsetX'],m['from'][1]+m.get('textOffsetY',0)]
        if (not check(before.get(h,{}),point,m['from'],value)
                or not check(after.get(h,{}),point,target,value)):
            yield dict(check='elevation-text-move',object=h,view=None,
                       detail='原生标高的原图与成图测点、标值或文字夹点不符 '+h)
        elif m.get('textOffsetY'):
            def ink(row):
                return next(p.get('bounds') for p in row['parts'] if p.get('kind')=='text'
                            and p.get('visibleForPlot') and p.get('value'))
            a,b = ink(before[h]),ink(after[h])
            if not a or not b or any(math.dist([p[0]+m['textOffsetX'],p[1]+m['textOffsetY']],q[:2])>.1
                                      for p,q in zip(a,b)):
                yield dict(check='elevation-text-ink',object=h,view=None,
                           detail='标高字形实读范围与拟移动量不符 '+h)
