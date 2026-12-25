"""Scoped readback of wall axes, opening swings, jambs and existing linework."""
import math
import re
from collections import defaultdict

EPS=.02   # CAD readback noise in mm, never a wall or column merge distance.


def straight(a,b):
    if not a or not b:
        return None
    for j in (0,1):
        k=1-j
        if abs(a[k]-b[k])<=EPS and abs(a[j]-b[j])>EPS:
            return j,(a[k]+b[k])/2,min(a[j],b[j]),max(a[j],b[j])


def gaps(lo,hi,segments):
    missing=[]
    end=lo
    for a,b in sorted(segments):
        if b<=lo or a>=hi:
            continue
        if a>end+EPS:
            missing.append([end,a])
        end=max(end,b)
    if end<hi-EPS:
        missing.append([end,hi])
    return missing


def walls_in(model):
    walls={}
    for h,x in model.items():
        if x.get('type')!='TDbWall' or not x.get('wallTotalWidth'):
            continue
        run=straight(x.get('wallStart'),x.get('wallEnd'))
        if run and x.get('bounds'):
            walls[h]=run
    return walls


def check_axes(audit,rows,emit,walls,links):
    model=audit.model
    axes={}
    for h,x in model.items():
        if x.get('layer')!='A-DOTE' or x['type']!='AcDbLine' or len(x.get('vertices',[]))!=2:
            continue
        line=straight(*x['vertices'])
        if line:
            axes[h]=line
    measured={};unresolved=[];hosts=defaultdict(list)
    for h,(j,x,a,b) in walls.items():
        wall=model[h]
        if min(abs(wall['wallTotalWidth']-t) for t in (200,240))>EPS:
            continue
        if abs(wall.get('wallLeft',0)-wall.get('wallRight',0))>EPS:
            measured[h]=dict(reason='偏心墙须核原有效轴位',width=wall['wallTotalWidth'])
            unresolved.append(h)
            continue
        served={k:[p,q] for k,(direction,y,p,q) in axes.items() if
                j==direction and abs(x-y)<=EPS and min(b,q)-max(a,p)>EPS}
        missing=gaps(a,b,served.values())
        measured[h]=dict(anchor=x,span=[a,b],width=wall['wallTotalWidth'],axisHandles=sorted(served),uncovered=missing)
        if missing:
            unresolved.append(h)
        for k in served:
            hosts[k].append(h)
    emit('A01','major-wall-axis',measured,[],
         '按 200/240 对称直墙的平面中线逐段求覆盖，偏心及缺口单列，不推断未核柱轴。')
    if unresolved:
        rows['A01'].update(status='pending',reason='有主要墙体缺口或偏心需核对，保留构件和原轴。',reviewObjects=unresolved)
    sides={}
    for x in audit.b.get('axes',[]):
        h=links.get(x['key'])
        anchor=x.get('anchor')
        if not h or not anchor or not model.get(h):
            continue
        connected=[k for k in axes if any(math.dist(anchor[:2],p[:2])<=EPS for p in model[k]['vertices'])]
        sides[h]=dict(view=x.get('view'),number=x['number'],anchor=anchor,actualLines=connected,
                      majorWalls=sorted({w for k in connected for w in hosts[k]}))
    emit('A04','axis-to-service',sides,[],
         '从本幅已标端逐根追溯到实际轴线和主要墙段，未命中者不自动删轴或改号。')
    patterns={h:dict(scale=model[h].get('linetypeScale'),globalScale=model[h].get('dbLtscale'),
                     pattern=model[h].get('linetypePatternLength')) for h in axes}
    patterns={h:x for h,x in patterns.items() if all(t is not None for t in x.values())}
    emit('Y03','axis-line-pattern',patterns,[h for h,x in patterns.items() if min(x.values())<=0 or x["scale"]!=1],
         '核独立轴线实读线型节距和比例，实际纸面可辨性另核。')


def jamb(ends,model,walls):
    """Measure from the jamb to the adjacent wall face, not the neighbouring centreline."""
    opening=straight(*ends)
    if not opening:
        return dict(reason='斜门未取正交门垛')
    j,x,a,b=opening
    hosts=[h for h,(i,y,p,q) in walls.items() if i==j and p<=a+EPS and q>=b-EPS
           and model[h]['bounds'][0][1-j]-EPS<=x<=model[h]['bounds'][1][1-j]+EPS]
    if len(hosts)!=1:
        return dict(reason='宿主墙不唯一',hosts=hosts)
    h=hosts[0]
    width=model[h]['wallTotalWidth']
    expected=next((t/2 for t in (200,240) if abs(width-t)<=EPS),None)
    _,axis,left,right=walls[h]
    neighbours=[]
    for k,(i,y,p,q) in walls.items():
        if i==j or not p-EPS<=axis<=q+EPS:
            continue
        if model[k]['bounds'][1][j]<left-EPS or model[k]['bounds'][0][j]>right+EPS:
            continue
        w=model[k]
        lo,hi=w['bounds'][0][j],w['bounds'][1][j]
        if abs(hi-lo-w['wallTotalWidth'])>EPS:
            continue  # joints or projections make a bounding face ambiguous
        if y<a:
            neighbours.append((a-hi,k,hi,a))
        if y>b:
            neighbours.append((lo-b,k,lo,b))
    out=dict(host=h,width=width)
    if expected is None:
        out['reason']='本墙厚无明确标准门垛'
    else:
        out['standardMM']=expected
    if not neighbours:
        return dict(out,reason='无可靠相交墙面')
    neighbours.sort()
    distance,k,face,edge=neighbours[0]
    out.update(neighbour=k,face=face,edge=edge,clearMM=round(distance,5),
               sides=[dict(wall=t,clearMM=round(g,5),face=f,edge=e) for g,t,f,e in neighbours])
    if distance < -EPS or any(i!=j and a+EPS<y<b-EPS and p-EPS<=axis<=q+EPS
                              for i,y,p,q in walls.values()):
        return dict(out,reason='洞口与邻墙重叠，需核实际支承')
    out['supportingWalls']=[k for d,k,f,e in neighbours if abs(face-f)<=EPS and abs(edge-e)<=EPS]
    if any(d-distance<=EPS and abs(edge-e)>EPS for d,_,_,e in neighbours):
        return dict(out,reason='靠墙侧不唯一')
    if expected is None:
        return out
    out['matches']=abs(distance-expected)<=EPS
    delta=[0.,0.]
    delta[j]=round((expected-distance)*(1 if edge==a else -1),5)
    if not out['matches']:
        if a+delta[j]<left-EPS or b+delta[j]>right+EPS:
            return dict(out,reason='归整后超出宿主墙')
        out['suggestedDelta']=delta
    return out


def check_doors(audit,rows,emit,walls):
    model=audit.model
    doors={};jambs={};cautions=[];captions={};bad=[]
    for x in audit.b.get('captions',[]):
        h=x['handle'];obj=model.get(h,{})
        if obj.get('type')!='TDbOpening' or not x.get('number'):
            continue
        parts=[p for p in obj.get('parts',[]) if p.get('visibleForPlot',True)]
        labels=[p['bounds'] for p in parts if p.get('kind')=='text' and p.get('value')==x['number'] and p.get('bounds')]
        caps=dict(number=x['number'],view=x.get('view'),bounds=labels,approvedShift=x.get('approvedAlong'))
        captions[h]=caps
        if len(labels)!=1:
            bad.append(h)
            continue
        if x.get('kind')!='door' or len(obj.get('grips',[]))<3:
            continue
        ends=obj['grips'][1:3]
        opening=straight(*ends)
        if not opening:
            continue
        j,axis,_,_=opening
        offsets=[p['middle'][1-j]-axis for p in parts if p['kind']=='arc' and p.get('middle')]
        side=(sum(p[1-j] for p in labels[0])/2)-axis
        clear=bool(offsets and min(offsets)*max(offsets)>0 and min(map(abs,offsets))>EPS)
        opposite=side*offsets[0]<0 if clear else None
        doors[h]=dict(view=x.get('view'),label=x['number'],arcOffsets=offsets,captionOffset=side,
                      opposite=opposite,defaultSide=x.get('side') if not offsets else None)
        if (clear and not opposite and not x.get('collision')) or (offsets and not clear):
            cautions.append(h)
        if clear and re.fullmatch(r'M[0-9]+',x['number']):
            jambs[h]=dict(jamb(ends,model,walls),floor=x.get('view'),label=x['number'])
    emit('L02','door-arc-side',doors,[],'实读开启弧与自身编号位置，无弧不推断开向。')
    if cautions:
        rows['L02'].update(status='pending',reviewObjects=cautions,reason='同侧或开启弧方向待核，不擅自翻门。')
    daily=audit.b.get('dailyDetails') or {}
    if daily.get('doors'):
        from daily_details import measure_doors
        actual=measure_doors(list(model.values()),audit.b['captions'])
        for h,x in jambs.items():
            measured=actual.get(h) or {}
            req=daily['doors'].get(h) or {}
            x.pop('suggestedDelta',None)
            if 'side' in req and 'gaps' in measured:
                observed=measured['gaps'][req['side']]
                x.update(adoptedSide=req['side'],adoptedMM=req['target'],actualMM=observed,
                         matches=observed is not None and abs(observed-req['target'])<=.1,
                         limited=measured.get('limited',False),bothSidesMM=measured['gaps'])
    emit('TL11','jamb-to-face',jambs,[],'有明确弧线的室内门量至墙面，逐门采用时复测指定侧与对侧。')
    pending=[h for h,x in jambs.items() if x.get('matches') is not True]
    if pending:
        rows['TL11'].update(status='pending',reviewObjects=pending,reason='非标准门垛或相交墙面依据不足，见逐门实测明细。')
    if audit.pdf and audit.ink.get('checkedLayouts'):
        hits=[x for x in audit.ink.get('collisions',[]) if 'opening' in x.get('pair',[])]
        emit('L07','opening-caption-clearance',dict(captions=captions,conflicts=hits),bad+hits,
             '核逐樘实际字框、批准沿墙位移与同版打印冲突，未授权不改变洞口。',objects=captions)

def strokes(obj,path,depth=0):
    if obj.get('visibleForPlot') is False:
        return
    kind=obj.get('type')
    if kind=='AcDbLine' and obj.get('a') and obj.get('b'):
        yield path,depth,obj['a'][:2],obj['b'][:2]
    elif kind in ('AcDbLine','AcDbPolyline'):
        verts=obj.get('vertices',[])
        bulges=obj.get('bulges') or []
        for i,(a,b) in enumerate(zip(verts,verts[1:]+(verts[:1] if obj.get('closed') else []))):
            if i>=len(bulges) or not bulges[i]:
                yield path+':'+str(i),depth,a[:2],b[:2]
    for i,child in enumerate(obj.get('children',[])):
        yield from strokes(child,path+'/'+str(i),depth+1)


def overlap(a,b,c,d):
    length=math.dist(a,b)
    if length<=EPS or math.dist(c,d)<=EPS:
        return 0
    u,v=(b[0]-a[0])/length,(b[1]-a[1])/length
    if any(abs((p[0]-a[0])*v-(p[1]-a[1])*u)>EPS for p in (c,d)):
        return 0
    lo,hi=sorted((p[0]-a[0])*u+(p[1]-a[1])*v for p in (c,d))
    return max(0,min(hi,length)-max(lo,0))


def check_linework(audit,rows,src,emit,facts):
    if not src:
        return
    model=audit.model
    masks={}
    for h,x in src.items():
        if h in audit.ref:
            continue
        if x.get('type') in ('AcDbHatch','AcDbPolyline','AcDbLine') and (
                x.get('layer') in ('A-DOTE','DOTE','平面填色') or x['type']=='AcDbHatch'):
            masks[h]=dict(type=x['type'],layer=x.get('layer'),plotted=x.get('visibleForPlot'),
                remains=h in audit.raw,visible=h in model,action=audit.account.get('ledger',{}).get(h,{}).get('operation'))
    emit('NC06','source-line-disposition',masks,[h for h,x in masks.items() if not x['action']],
         '核原轴线辅助层及源填充根对象去向，未按层名或颜色自动删除。')
    from rule_joint_review import examine
    examine(audit,rows,src,emit,facts)


def inspect(rows,audit,src,links,emit,facts=None):
    if not audit.model:
        return
    if audit.guard.get('mmPerUnit')!=1:
        if audit.b.get('dailyDetails') and not audit.guard:
            check_doors(audit,rows,emit,walls_in(audit.model))
        return
    walls=walls_in(audit.model)
    check_axes(audit,rows,emit,walls,links)
    check_doors(audit,rows,emit,walls)
    if src:
        from source_edge_check import check_apertures
        check_apertures(audit,rows,src,emit,links)
    check_linework(audit,rows,src,emit,facts or {})
