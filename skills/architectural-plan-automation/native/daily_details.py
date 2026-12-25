"""Source inventory, native flight and lettering assembly for daily plans (millimetres)."""
from collections import defaultdict
from itertools import combinations
from copy import deepcopy
import math
import re


def inventory(rows):
    """Detect concentric stairs with radial treads and paired, regularly spaced straight flights."""
    arcs, lines, runs, found = [], [], defaultdict(list), []
    for row in rows:
        g = row.get('geometry',{})
        if g.get('visibleForPlot') is False or row.get('visibleForPlot') is False:
            continue
        if row['type']=='AcDbArc' and g.get('center') and g.get('radius',0)>0:
            arcs.append((row['handle'],g))
        if row['type']!='AcDbLine':
            continue
        ends = [g.get(k) for k in ('a','b')] if g.get('a') else row.get('vertices',[])
        if len(ends)!=2:
            continue
        a,b = [v[:2] for v in ends]
        lines.append((row['handle'],a,b))
        for i in (0,1):
            if abs(a[1-i]-b[1-i])<.1 and 600<=abs(a[i]-b[i])<=3000:
                runs[i,round(min(a[i],b[i])),round(max(a[i],b[i]))].append((round(a[1-i]),row['handle']))
    for (h,a),(k,b) in combinations(arcs,2):
        origin=a['center'][:2]
        if math.dist(origin,b['center'][:2])>1:
            continue
        lo,hi=sorted([a['radius'],b['radius']])
        if not 550<=hi-lo<=3500:
            continue
        spokes=[]
        for m,u,v in lines:
            r1,r2=sorted((math.dist(u,origin),math.dist(v,origin)))
            if abs(r1-lo)<2 and abs(r2-hi)<2 and abs(math.dist(u,v)-(hi-lo))<2:
                spokes.append(m)
        if len(spokes)>=5:
            found.append(dict(kind='TAStair',origin=origin,inner=lo,outer=hi,core=[h,k]+spokes))
    series=[]
    for (i,lo,hi),points in runs.items():
        group=[]
        for pt in sorted(points):
            if group and (not 175<=pt[0]-group[-1][0]<=400 or
                    (len(group)>1 and abs(pt[0]-2*group[-1][0]+group[-2][0])>1)):
                if len(group)>=5:
                    series.append((i,lo,hi,group))
                group=[]
            group.append(pt)
        if len(group)>=5:
            series.append((i,lo,hi,group))
    for (i,a,b,p),(j,c,d,q) in combinations(series,2):
        if i!=j or not 0<=max(a,c)-min(b,d)<=500 or abs(b-a-d+c)>50:
            continue
        pitch=p[1][0]-p[0][0]
        if abs(pitch-q[1][0]+q[0][0])>1 or len({x for x,h in p}&{x for x,h in q})<4:
            continue
        found.append(dict(kind='TRStair',axis=i,well=max(b,d)-min(a,c),width=b-a,
                          going=pitch,core=[h for x,h in p+q]))
    paired={h for v in found for h in v['core']}
    stair={v['handle'] for v in rows if v.get('layer','').upper() in ('STAIR','A-楼梯','楼梯')}
    for i,a,b,p in series:
        core=[h for _,h in p]
        if set(core)<=stair and not paired.intersection(core):
            found.append(dict(kind='singleRun',axis=i,width=b-a,going=p[1][0]-p[0][0],core=core))
    return found


def lettering(plan,rows,adopt):
    labels=[]
    keep=[]
    for t in plan.get('texts',[]):
        if t.get('layer')!='A-房间名称':
            keep.append(t)
            continue
        text=t['value'].strip()
        center=t.get('center') or [t['p'][0]+len(text)*140,t['p'][1]+200]
        labels.append(dict(name=text,center=center,targetLayer=t['layer']))
    plan['texts']=keep
    sources={x['handle']:x for x in rows}
    adopt=dict(adopt)
    reserved={v.get('h') for k in ('retire','rooms','layers') for v in plan.get(k,())}
    for h,row in sources.items():
        g=row.get('geometry') or {}
        text=(g.get('value') or '').strip()
        if (h in reserved or h in adopt or row.get('layer') not in ('PUB_TEXT','A-房间名称')
            or row.get('type') not in ('AcDbText','AcDbMText') or g.get('visibleForPlot') is False
            or not re.fullmatch(r'神龛|神台|壁龛|玄关|门厅|门廊|洗衣区|储藏间|衣帽间|起居室|卧室|餐厅|厨房|卫生间|客厅|阳台|露台',text)):
            continue
        position=g.get('position')
        if position and not g.get('rotation'):
            # A wide multiline box can extend far beyond its actual glyphs.
            sign=-1 if row['type']=='AcDbMText' else 1
            adopt[h]=[position[0]+len(text)*140,position[1]+sign*200]
    for h,pos in adopt.items():
        obj=sources[h]
        if obj['type'] not in ('AcDbMText','AcDbText') or obj['layer'] not in ('PUB_TEXT','A-房间名称'):
            raise ValueError('保留文字替换依据不符 '+h)
        val=obj['geometry']['value'].strip()
        if not val or '\n' in val or len(pos)!=2:
            raise ValueError('需独立排版的混合文字 '+h)
        labels.append(dict(name=val,center=pos,h=h,targetLayer=obj['layer']))
    return labels


def freeze_flights(plan,depth,rows,jobs):
    found=inventory(rows)
    active={r['h'] for r in plan.get('layers',[]) if r.get('layer')=='A-楼梯'}
    claimed=set()
    for a in jobs:
        handles=set(a['members'])
        hits=[k for k in found if (k['kind']==a['kind'] or (k['kind']=='singleRun' and a['kind']=='TRStair' and a.get('reconstructionBasis'))) and set(k['core'])<=handles]
        if len(hits)!=1 or claimed & handles or not handles<=active:
            raise ValueError('梯段未唯一绑定原梯线 '+a['key'])
        item=hits[0]
        keys=('inner','outer') if a['kind']=='TAStair' else ('well','width','going')
        if item['kind']=='singleRun':
            keys=('width','going')
            if a.get('envelope'):
                from daily_fit import check_flight
                a['fit']=check_flight(a)
                if a.get('widthBasis') and abs(a.get('sourceWidth',-1)-item['width'])<.1:
                    keys=('going',)
            n=a['first']+a['second']
            if (min(a['first'],a['second'])<2 or a['well']<2*a['width'] or a['landing']<=0
                    or abs(a['rise']-n*a['riser'])>.01 or a['hand'] not in ('左边','右边')):
                raise ValueError('重建梯段宽度、踏步或方向不符 '+a['key'])
        if any(abs(a[k]-item[k])>.1 for k in keys) or (a['kind']=='TAStair' and math.dist(item['origin'],a['origin'])>.1):
            raise ValueError('梯段与源几何不符 '+a['key'])
        selection={v['handle']:v for v in rows if v['handle'] in handles}
        if len(selection)!=len(handles) or len(handles)!=len(a['members']):
            raise ValueError('原梯线重复或不存在')
        for v in selection.values():
            if v['type'] not in ('AcDbArc','AcDbLine','AcDbPolyline') or not v.get('bounds'):
                raise ValueError('不是已核原梯线')
            if any(point[k]<a['bounds'][0][k]-800 or point[k]>a['bounds'][1][k]+800
                   for point in v['bounds'] for k in (0,1)):
                raise ValueError('源梯线超出梯间 '+v['handle'])
        if a['rise']<=0 or a['direction'] not in ('上','下'):
            raise ValueError('梯段缺少标高或方向')
        if a['kind']=='TRStair' and (item['axis']!=0 or a['level'] not in ('首层','中层','顶层')):
            raise ValueError('该双跑方向需要专项定位')
        if a['kind']=='TRStair':
            from plan_precheck import flight_orientation
            a['turnAtOrigin']=flight_orientation(a)
        claimed.update(handles)
        prior=[v for v in depth.setdefault('stairs',[]) if v.get('key')==a['key'] and str(v['floor'])==str(a['floor'])]
        if len(prior)>1:raise ValueError('梯间编号重复')
        if not prior:
            depth['stairs'].append(dict(key=a['key'],floor=a['floor'],expectedDirections=[a['direction']]))
        (prior or depth['stairs'][-1:])[0].update(bounds=a['bounds'],isTopFloor=a.get('isTopFloor',False),goesToRoof=a.get('goesToRoof',False))
    if jobs:
        depth.pop('noStairsBasis',None)
        plan['nativeFlights']=deepcopy(jobs)
    return found


def measure_doors(rows,caps):
    from rule_geometry import jamb,walls_in
    objects={x['handle']:x for x in rows}
    walls=walls_in(objects)
    result={}
    for c in caps:
        h=c['handle']
        obj=objects.get(h,{})
        if not re.fullmatch(r'M\d{4}', c.get('number') or '') or c.get('kind')!='door' or len(obj.get('grips',[]))<3:
            continue
        ends=[v[:2] for v in obj['grips'][1:3]]
        d=jamb(ends,objects,walls)
        axis=int(abs(ends[0][1]-ends[1][1])>abs(ends[0][0]-ends[1][0]))
        mid=sum(v[axis] for v in ends)/2
        gaps=[min((t['clearMM'] for t in d.get('sides',[]) if (t['edge']<mid)==side),default=None)
              for side in [True,False]]
        d.pop('suggestedDelta',None)
        d.update(axis=axis,gaps=gaps,ends=ends,view=c.get('view'))
        if None not in gaps and d.get('standardMM')==120 and min(gaps)>=0 and 100<=sum(gaps)<120:
            d['limited']=True
            d['target']=100
        elif d.get('standardMM'):
            d['target']=d['standardMM']
        result[h]=d
    return result


def automatic_jambs(plan,rows,measured,requests,evidence):
    """Resolve ordinary corner doors only. Ambiguous or obstructed moves stay pending."""
    from plan_components import _parts,_project,door_check
    door_types=(evidence.get('openings') or {}).get('doors',{})
    removed={x['h'] for x in plan.get('retire',[])}
    live={r['handle']:r for r in rows if r['handle'] not in removed}
    adopted={}
    fixed={m['handle'] for m in plan.get('openingMoves',[])}
    for h,d in measured.items():
        req=requests.get(h,{})
        # Only an explicit project request can extend TL11 to a boundary door.
        # It does not approve the exterior door type, dimensions, or a manual vector.
        if h in fixed or d.get('exterior') and not (
                req.get('applyHingeRule') is True and req.get('reference') and d.get('standardMM')
                and not any(k in req for k in ('side','delta','basis','thinWallTarget'))):continue
        meta=door_types.get(h) or {}
        if (meta.get('type')!='ordinary' or meta.get('locked') or meta.get('protected')
                or h not in live or not d.get('host') or None in d['gaps'] or min(d['gaps'])<0):
            continue
        obj=live[h]
        if obj.get('type')!='TDbOpening' or not obj.get('geometry'):continue
        arcs=[a for a in _parts(obj['geometry']) if a.get('type')=='AcDbArc' and a.get('visibleForPlot',True)]
        if len(arcs)!=1 or 'center' not in arcs[0]:continue
        gaps=d['gaps']
        target=d.get('target') or req.get('thinWallTarget')
        if not target or req.get('locked') or req.get('preserve'):continue
        axis=d['axis']
        u,v=sorted(pt[axis] for pt in d['ends'])
        pin=arcs[0]['center'][axis]
        if min(abs(pin-u),abs(pin-v))>max(1,(v-u)*.12):continue
        hinge=int(pin>(u+v)/2)
        if min(gaps)>d['width'] and not req:
            d.update(midwall=True)
            continue
        side=hinge if abs(gaps[0]-gaps[1])<.01 else int(gaps[1]<gaps[0])
        if req.get('side',side)!=side or not d.get('standardMM') and not req.get('reference'):continue
        delta=[0.,0.]
        delta[axis]=round((target-gaps[side])*(1-2*side),5)
        after=[gaps[0]+delta[axis],gaps[1]-delta[axis]]
        if min(after)<-.01 or abs(delta[axis])>req.get('maxShift',d['width']):continue
        if not any(delta) and not req and not d.get('limited'):continue
        if any(delta):
            try:
                moved=_project(obj,delta,False)
                result=door_check(moved,list(live.values()),host_handle=d['host'])
                if result['host']!=d['host'] or result['obstacles']:
                    d['pending']='移门后宿主或开启范围冲突 '+str(result['obstacles'])
                    continue
            except (ValueError,KeyError,IndexError):
                d['pending']='开启范围无法验证'
                continue
            live[h]=moved
        adopted[h]=dict(req,side=side,maxShift=req.get('maxShift',d['width']),
            reference=req.get('reference') or 'TL11 相邻墙面及原生门扇开启弧',
            basis='TL11-auto',hinge=hinge)
    return adopted


def adopt_jambs(plan,basis,rows,requests,evidence,inventory=None):
    """Freeze both faces and derive permitted native translations from the current rules."""
    projected=deepcopy(rows)
    by_id={x['handle']:x for x in projected}
    doors={c['handle'] for c in plan['captions'] if c.get('kind')=='door'
           and re.fullmatch(r'M\d{4}',c.get('number') or '')}
    updated=set()
    for u in plan.get('openingUpdates',[]):
        h=u['handle']
        if u.get('width') is None or h not in doors:
            continue
        anchor=(u.get('anchor') or 'CENTER').upper()
        if h in updated or anchor not in ('CENTER','START','END') or not 0<u['width']<math.inf:
            raise ValueError('改宽方式或门洞宽度错误 '+h)
        updated.add(h)
        g=by_id[h]['grips']
        start,end=g[1:3]
        length=math.dist(start[:2],end[:2])
        if length<=.01:raise ValueError('门端点重合 '+h)
        shift=[(end[k]-start[k])*(u['width']/length-1) for k in (0,1)]
        t={'START':0,'CENTER':.5,'END':1}[anchor]
        from plan_components import _parts
        arcs=[q for q in _parts(by_id[h].get('geometry') or {}) if q.get('type')=='AcDbArc']
        if len(arcs)==1 and all(k in arcs[0] for k in ('a','b','center','radius')):
            arc=arcs[0]
            pivot=[start[k]+t*(end[k]-start[k]) for k in (0,1)]
            ratio=u['width']/length
            for key in ('a','b','center','middle'):
                if key in arc:
                    arc[key][:2]=[pivot[k]+(arc[key][k]-pivot[k])*ratio for k in (0,1)]
            arc['radius']*=ratio
        for pt,factor in [(start,-t),(end,1-t),(g[0],.5-t)]:
            pt[:2]=[round(pt[k]+factor*shift[k],9) for k in (0,1)]
    measured=measure_doors(projected,plan['captions'])
    from plan_components import _parts
    kinds=(evidence.get('openings') or {}).get('doors',{})
    for h,d in measured.items():
        if ((kinds.get(h) or {}).get('type')=='sliding' and by_id[h].get('geometry')
                and not any(a.get('type')=='AcDbArc' for a in _parts(by_id[h]['geometry']))):
            d['sliding']=True
    for h,d in measured.items():
        if ((inventory or {}).get(h,{}).get('side')=='exterior' or
                (evidence.get('openings',{}).get('locations',{}).get(h) or {}).get('side')=='exterior'):
            d['exterior']=True
    used={m['handle'] for m in plan.get('openingMoves',[])}
    for h in updated:
        d=measured.get(h,{})
        gaps=d.get('gaps',[None,None])
        if None in gaps or min(gaps)<-.01:
            raise ValueError('改宽后两侧墙面不明或与邻墙重叠 '+h)
        d['widthUpdated']=True
    automatic={} if basis.get('sourceGuard') else automatic_jambs(plan,projected,measured,requests,evidence)
    for h,req in {**requests,**automatic}.items():
        meta=(evidence.get('openings') or {}).get('doors',{}).get(h) or {}
        if req.get('locked') or req.get('preserve') or meta.get('locked') or meta.get('protected'):continue
        d=measured[h]
        if d.get('exterior') and h not in automatic and req.get('basis') not in ('user-confirmed','project-document'):continue
        if h in used:
            if req.get('side') in (0,1) and req.get('reference') and (d.get('target') or req.get('thinWallTarget')):
                d.update(side=req['side'],target=d.get('target') or req['thinWallTarget'],reference=req['reference'])
            continue
        if d.get('pending'):continue
        if h in automatic:
            d.update(autoTL11=True,hinge=req['hinge'])
            if d.get('exterior'):d['jambScope']=req['reference']
        i=req['side']
        g=d['gaps']
        if (type(i) is not int or i not in (0,1) or None in g or not req.get('reference')
            or (evidence['openings']['doors'].get(h) or {}).get('type')!='ordinary'):
            raise ValueError('门垛采用条件不完整 '+h)
        target=d.get('target') or req.get('thinWallTarget')
        if not target or target<100 or (not d.get('target') and d.get('width') not in (120,140)):
            raise ValueError('墙厚或门垛目标不明 '+h)
        delta=[0.,0.]
        delta[d['axis']]=round((target-g[i])*(1-2*i),5)
        after=[g[0]+delta[d['axis']],g[1]-delta[d['axis']]]
        if min(after)<-.01 or abs(delta[d['axis']])>req['maxShift']:
            raise ValueError('两侧墙面净长不足或超出本次调整范围 '+h)
        if not any(delta):
            if d.get('limited') or not d.get('standardMM'):
                if h not in automatic and not req.get('basis') in ('user-confirmed','project-document'):
                    d['pending']='薄墙或短墙缺逐门采用依据'
                    continue
            d.update(side=i,target=target,expectedGaps=after,reference=req['reference'])
            continue
        ends=[[v[0]+delta[0],v[1]+delta[1]] for v in d['ends']]
        from plan_precheck import check_adoption
        try:
            if h not in automatic:check_adoption(h,delta,req,basis,evidence)
        except ValueError as err:
            d.update(pending=str(err),proposedSide=i,proposedDelta=delta)
            evidence.setdefault('pendingDecisions',[]).append(dict(object=h,question=str(err)+'，保留未移门位置'))
            continue
        d.update(side=i,target=target,expectedGaps=after,reference=req['reference'])
        d['finalEnds']=ends
        if d.get('exterior') and inventory:
            from plan_grid import move_opening_stations
            move_opening_stations(plan,basis,d,inventory.get(h,{}).get('exteriorNormal'))
        plan.setdefault('openingMoves',[]).append(dict(handle=h,delta=delta))
        data=evidence['openings'].setdefault('dimensions',{}).setdefault(h,{})
        # A project request concerns scope. Source geometry is independently
        # measured, even when the door's exterior specification remains open.
        measured_only=h in automatic and h not in updated and d.get('jambScope')
        data.setdefault('source',f"原图洞口 {h}、宿主 {d['host']} 及开启弧实测" if measured_only else req['reference'])
        if h in automatic:
            # Geometry-derived only. A separate width/height adoption retains its own evidence.
            if h not in updated and not any(k in data for k in ('recordFile','evidenceRef','openingHeight','openingWidth')):
                data.setdefault('basis','source-dwg')
                data.setdefault('sourceHandle',h)
            data['moveAuthorization']=dict(basis='TL11-auto',host=d['host'],side=i,target=target,
                sourceSHA256=basis['sourceSHA256'],gaps=g,expectedGaps=after)
        else:
            data['moveAuthorization']={key:req[key] for key in ('basis','recordFile','recordSHA256','quote')}
        data.update(reference=req['reference'],delta=delta,endpoints=ends,
                    **{key:req[key] for key in ('recordFile','recordSHA256','quote') if key in req and key not in data})
        for collection in (plan,basis):
            next(t for t in collection['captions'] if t['handle']==h)['endpoints']=ends
    return measured

def arrange_groups(plan,basis,rows):
    from plan_door_pair_trial import _estimate
    from plan_joint_captions import _solve
    from plan_label_clearance import _scene,_line_boxes,_room_box
    from shapely import STRtree
    from shapely.geometry import LineString
    from shapely.affinity import translate
    objects={r['handle']:r for r in rows}
    walls=[o for o in rows if o['type']=='TDbWall']
    shapes={}
    eligible=[]
    for c in plan['captions']:
        h=c['handle']
        if h not in objects or not c.get('number') or len(c.get('endpoints',[]))!=2:
            continue
        spec=_estimate(c,objects[h],walls)
        if not spec:
            continue
        shapes[h]=spec
        if (c.get('kind')=='door' and re.fullmatch(r'M\d{4}',c['number'])
            and not any(c.get(k) for k in ['approvedAlong','collisionReview','collision','verifiedFlipSide'])):
            eligible.append(h)
    used=set()
    groups=[]
    threshold=max(1.,float(basis['constructionDepth'].get('minClearanceMM',1)))*100
    # Build only neighbouring triples, not all triples in the building.
    neighbours=defaultdict(set)
    for h,k in combinations(sorted(eligible),2):
        if shapes[h][1]!=shapes[k][1] and shapes[h][0].distance(shapes[k][0])<=max(shapes[h][2],shapes[k][2]):
            neighbours[h].add(k)
            neighbours[k].add(h)
    triples=sorted({tuple(sorted((h,a,b))) for h in neighbours for a,b in combinations(neighbours[h],2)})
    for ids in triples:
        if used.intersection(ids):
            continue
        specs=[shapes[h] for h in ids]
        axes=[v[1] for v in specs]
        if len(set(axes))!=2:
            continue
        i=next(i for i,axis in enumerate(axes) if axes.count(axis)==1)
        edges=[j for j in range(3) if j!=i]
        gaps=[specs[i][0].distance(specs[j][0]) for j in edges]
        if min(gaps)>=threshold or max(gaps)>max(v[2] for v in specs):
            continue
        row=dict(handles=ids,minimumMM=threshold,status='pending')
        groups.append(row)
        fixed=STRtree([v[0] for h,v in shapes.items() if h not in ids])
        obstacles=STRtree([*_scene(plan,rows,basis).geometries,*_line_boxes(plan),
            *(LineString([v['a'],v['b']]) for v in plan.get('lines',())),
            *(_room_box(v['center'],v['name']) for v in plan.get('rooms',()))])
        solution=_solve(specs,fixed,obstacles,threshold+5)
        if not solution or min(solution[4])<threshold:
            # A DOTE centreline is not a solid wall. Keep the full obstacle set,
            # including doors and furniture, except for separately drawn axes.
            solid=STRtree([*_scene(plan,rows,basis).geometries,*_line_boxes(plan),
                *(_room_box(v['center'],v['name']) for v in plan.get('rooms',()))])
            solution=_solve(specs,fixed,solid,threshold+15)
            row['reviewAxisInk']=True
        if not solution or min(solution[4])<threshold:
            continue
        _,offsets,center,peers,actual=solution
        for j,(h,shift) in enumerate(zip(ids,offsets)):
            if shift:
                x,t,length=specs[j]
                shapes[h]=(translate(x,xoff=shift if not t else 0,yoff=shift if t else 0),t,length)
                other=ids[center if j!=center else peers[gaps.index(min(gaps))]]
                for obj in (plan,basis):
                    item=next(c for c in obj['captions'] if c['handle']==h)
                    item['approvedAlong']=dict(other=other,forHandle=h,modelUnits=shift,
                        rootSourceSHA256=basis['sourceSHA256'],reason='三门号同组排版，保持洞口与开启方向、可见边净距，编号中心限在本门洞内')
        row.update(status='placed',offsets=offsets,gaps=actual)
        used.update(ids)
    return groups


def prepare(plan,basis,rows,dec,evidence):
    depth=basis['constructionDepth']
    cfg=dec.get('nativeDetails',{})
    measured=plan.pop('_jambProjection',None)
    if measured is None:
        measured=adopt_jambs(plan,basis,rows,cfg.get('jambs',{}),evidence)
    flights=cfg.get('flights',[])
    from daily_space import flight_limits, protect_backings
    protect_backings(plan,rows)
    for f in flights:flight_limits(f)
    candidates=freeze_flights(plan,depth,rows,flights)
    from daily_space import measured_level_change,stair_stack
    source_rows={r['handle']:r for r in rows}
    changes=[measured_level_change(item,source_rows) for item in cfg.get('levelChanges',[])]
    occupied={h for task in flights for h in task['members']}
    for item in changes:
        if occupied.intersection(item['geometry']):raise ValueError('局部踏步不能与其他梯重复登记')
        occupied.update(item['geometry'])
    groups=arrange_groups(plan,basis,rows) if plan.get('captions') and not basis.get('sourceGuard') else []
    labels=lettering(plan,rows,cfg.get('partNames',{}))
    for a in flights:
        if a['kind']=='TAStair' and a.get('directionAt'):
            labels.append(dict(name=a['direction'],center=a['directionAt'],targetLayer='DIM_SYMB'))
    if labels:
        plan['nativeLabels']=labels
    basis['dailyDetails']=dict(levelChanges=changes,stairStack=stair_stack(flights,dec.get('floors',[])),rooms=deepcopy(plan.get('rooms',[])),flights=deepcopy(flights),inventory=candidates,
        labels=deepcopy(labels),doors=measured,groups=groups,spaceChecks=deepcopy(cfg.get('spaceChecks',{})))


def _text_island_ok(hatch,active,center):
    gap=hatch.get('textIsland',[])
    names=[t['bounds'] for t in active if t['type']=='TDbText' and t['layer']=='A-房间名称' and t.get('bounds')
           and math.dist([sum(v)/2 for v in zip(*t['bounds'])][:2],center)<=2]
    return not (len(gap)!=4 or len(names)!=1 or hatch.get('hatchStyle')=='Ignore' or not hatch.get('visibleForPlot')
        or any(abs(gap[side*2+i]-names[0][side][i]-(200*side-100))>2 for side in (0,1) for i in (0,1)))


def _off_sheet(bounds,views,layouts):
    """Require the full independent viewport inventory before classifying an archive."""
    if not bounds or not layouts or not views:return False
    for layout in layouts:
        windows=[v for v in views.get(layout,[]) if v.get('on') and not v.get('paperSpace')]
        if not windows:return False
        for v in windows:
            if (v.get('twist') or v.get('perspective') or v.get('directionZ')!=1 or
                    v.get('target')!=[0,0] or not v.get('scale',0)>0):return False
            if all(bounds[0][i]<=v['centre'][i]+v[a]/(2*v['scale']) and
                   bounds[1][i]>=v['centre'][i]-v[a]/(2*v['scale']) for i,a in enumerate(('width','height'))):
                return False
    return True


def inspect(model,basis,source,issues,views=None):
    from shapely.geometry import box
    def fail(code,h,reason):
        issues.append(dict(check=code,object=h,detail=reason))
    d=basis.get('dailyDetails') or {}
    current={r['handle']:r for r in model}
    active=[r for r in model if r.get('visibleForPlot') is not False]
    from plan_source_graphics import rail_missing
    from ac_room_coverage import required_room
    rails=[(r['handle'],r.get('vertices') or []) for r in active if r.get('layer')=='A-栏杆']
    axes=[r['vertices'] for r in active if r.get('layer')=='A-DOTE' and len(r.get('vertices',[]))==2]
    for room in d.get('rooms',[]):
        if '挑空' in room['name'] and rail_missing(room['center'],rails,axes):
            fail('void-axis-readback',room['h'],'挑空栏杆中心轴未覆盖')
        if required_room(room['name']) and any(k in room['name'] for k in ('主卧','书房')):
            match=[sys for sys in (basis.get('indoorAC') or {}).get('systems',[])
                   if any(r.get('handle')==room['h'] and str(r.get('floor'))==str(room.get('floor')) for r in sys['rooms'])]
            if len(match)!=1 or not match[0].get('candidates') or (len(match[0]['rooms'])>1 and not match[0].get('capacityConfirmation')):
                fail('independent-bedroom-ac',room['h'],'主卧或书房缺少独立机位或共用容量依据')
    for obj in active:
        if obj.get('type')!='TDbDimension2':continue
        g=obj.get('grips') or []
        if len(g)<2:continue
        dx,dy=(g[1][i]-g[0][i] for i in (0,1))
        sides=[(p[1]-g[0][1])*dx-(p[0]-g[0][0])*dy for seg in obj.get('dimensionSegments',[]) for p in [seg.get('textPosition')] if p]
        if sides and min(sides)<-.1 and max(sides)>.1:
            fail('dimension-text-mixed',obj['handle'],'重开实测同链文字分居两侧，指定字位仍须遵守 D17')
    measured=measure_doors(model,basis.get('captions',[]))
    audit=dict(doors=measured,labels=[],flights=[],groups=[],outdoor={})
    roles={r['handle']:r['layer'] for r in basis.get('layers',[]) if r['layer'] in ('A-栏杆','A-室外构件','A-楼板留洞')}
    for raw in source:
        h=raw['handle']
        low=raw.get('type')=='TDbWall' and raw.get('wallUsage')=='矮墙'
        if not low and h not in roles:continue
        obj=current.get(h,{})
        target='A-WALL' if low else roles[h]
        ok=obj.get('layer')==target and obj.get('type')==raw['type'] and obj.get('aci')==256
        if low:
            ok=ok and obj.get('layerACI')==4 and obj.get('wallUsage')=='矮墙' and all(
                isinstance(obj.get(k), (float,int)) and abs(raw[k]-obj[k])<.1
                for k in ('wallHeight','wallBase','wallLeft','wallRight') if raw.get(k) is not None)
        if raw.get('bounds') and raw['type'] in ('AcDbLine','AcDbPolyline','TDbWall'):
            ok=ok and bool(obj.get('bounds')) and all(math.dist(a[:2],b[:2])<.1 for a,b in zip(raw['bounds'],obj['bounds']))
        audit['outdoor'][h]=dict(target=target,actual=obj.get('layer'),verified=ok)
        if not ok:fail('outdoor-use',h,'室外构件类型、用途层、属性或边界偏离源图 '+target)
    from plan_precheck import frame_conflicts,crossings
    for pair in frame_conflicts(basis):
        fail('model-frame-overlap','/'.join(pair['layouts']),'模型图框重叠 '+str(pair['overlap']))
    for a,b in crossings(model):
        fail('leader-crossing',a+'/'+b,'重开引线交叉或重叠')
    for n in d.get('originalNotes',[]):
        if current.get(n['handle'],{}).get('type')!=n['type']:
            fail('source-note-missing',n['handle'],'源说明或表格未保留')
        elif n.get('placedBounds'):
            r=current[n['handle']]
            if (r['layer']!='A-表格' or not r.get('bounds') or any(math.dist(a[:2],b)>.1
                    for a,b in zip(r['bounds'],n['placedBounds'],strict=True))):
                fail('source-table-placement',n['handle'],'原表整块重开边界不符')
    for h,ref in d.get('doors',{}).items():
        z=measured.get(h,{})
        ends=ref.get('finalEnds',ref['ends'])
        along=lambda p:p[ref['axis']]
        if z and 'side' in ref and None not in z['gaps']:
            side=ref['side']
            clear=z['gaps'][side]
            z.update(nearestMatches=z.get('matches'),targetSide=side,targetClearMM=clear,
                     target=ref['target'],matches=abs(clear-ref['target'])<=.1)
        if (not z or not z.get('host') or z.get('host')!=ref.get('host') or z.get('width')!=ref.get('width')
            or {(s['wall'],round(s['face'],3)) for s in z.get('sides',[])}!={(s['wall'],round(s['face'],3)) for s in ref.get('sides',[])}
            or any(math.dist(a,b)>.1 for a,b in zip(sorted(z['ends'],key=along),sorted(ends,key=along),strict=True))
            or any(a!=b and (a is None or b is None or abs(a-b)>.1)
                for a,b in zip(z['gaps'],ref.get('expectedGaps',ref['gaps'])))):
            fail('daily-jamb-position',h,'门洞端点或两侧真实墙面净距与冻结依据不符')
        elif ref.get('pending'):
            fail('daily-jamb-adoption',h,ref['pending'])
        elif None in z['gaps'] or min(z['gaps'])<-.01:
            fail('daily-jamb-incomplete',h,'两侧实际墙面缺失或洞口侵入邻墙')
        elif ref.get('sliding') and 'side' not in ref and not any(
                x.get('kind')=='arc' for x in current[h].get('parts',[])):
            z['sliding']=True
        elif ref.get('exterior') and 'side' not in ref:
            z['exterior']=True
        elif 'side' not in ref and (not z.get('target') or z.get('limited')):
            fail('daily-jamb-adoption',h,'薄墙或短墙缺逐门依据和指定侧 '+str(z['gaps']))
        elif 'side' in ref and not z['matches']:
            fail('daily-jamb-target',h,'未达到门垛目标')
        elif 'side' not in ref and z.get('target') and abs(min(z['gaps'])-z['target'])>.1:
            if not (ref.get('midwall') and min(z['gaps'])>z['width']):
                fail('daily-jamb-review',h,'靠墙侧净垛偏差，保留原位并核定 '+str(z['gaps']))
    from plan_detail_checks import same_geometry
    archive={a['handle']:a for a in basis.get('sourceGuard',{}).get('changes',[])
             if a.get('approved') is True and a.get('operation')=='modify' and a.get('evidence')
             and '旧框' in a.get('purpose','') and '留档' in a['purpose'] and a.get('type')=='AcDbMText'}
    for h,r in current.items():
        if r.get('layer')=='A-房间名称' and r['type'] in ('AcDbText','AcDbMText'):
            fail('non-native-room',h,'房名仍为普通文字')
        if r['type'] in ('AcDbText','AcDbMText') and r.get('layer')=='PUB_TEXT' and r.get('visibleForPlot') is not False:
            move=archive.get(h)
            if (move and move['type']==r['type'] and same_geometry(r.get('bounds'),move['expected'].get('bounds'))
                    and _off_sheet(r.get('bounds'),views,basis.get('layouts'))):
                audit.setdefault('archivedNotes',[]).append(dict(handle=h,bounds=r['bounds'],purpose=move['purpose']))
                continue
            if any(t.get('kind')=='text' and (t.get('style')!='FY_HZ' or abs(t.get('height',0)-400)>.1
                   or abs(t.get('width',0)-.7)>.001) for t in r.get('parts',[])):
                fail('unconverted-note',h,'原标注文字样式、宽度或字高未更新')
    used=set()
    expected=list(d.get('labels',[]))
    for job in d.get('rooms',()):
        if job.get('indexAt'):
            for text,pos in ((job['name'][:-3],job['center']),(job['name'][-3:],job['indexAt'])):
                expected.append(dict(name=text,center=pos,h=job['h'],targetLayer='A-房间名称',pair=job['h']))
        if job.get('hatchGap'):
            hatch=current.get(job['hatchGap'],{})
            if not _text_island_ok(hatch,active,job['center']):
                fail('native-text-island',job['h'],'原填充未能安全留白，复查实打字形')
    pairs={}
    for spec in expected:
        matches=[]
        for t in active:
            if t['type']!='TDbText' or t['layer']!=spec['targetLayer'] or not t.get('bounds'):
                continue
            mid=[sum(v)/2 for v in zip(*t['bounds'])]
            if math.dist(mid[:2],spec['center'])>2:
                continue
            parts=[p for p in t.get('parts',[]) if p['kind']=='text']
            if (''.join(p['value'] for p in parts)==spec['name'] and
                all(p['style']=='FY_HZ' and abs(p['height']-400)<.1 and abs(p['width']-.7)<.001 for p in parts)):
                matches.append(t['handle'])
        if len(matches)!=1 or used.intersection(matches) or spec.get('h') in current:
            fail('native-text-missing',spec['name'],'源文字未退出或天正文字数量、位置、样式错误 '+str(spec['center']))
        used.update(matches)
        audit['labels'].append(dict(name=spec['name'],matches=matches))
        if spec.get('pair') and len(matches)==1:
            group=set(current[matches[0]].get('textGroups',()))
            if not group.intersection(pairs.setdefault(spec['pair'],group)):
                fail('native-text-group',spec['pair'],'紧排房名和序号没有共同的原生组')
    flights=d.get('flights',[])
    for item in (inventory(source) if source else d.get('inventory',[])):
        if not any(set(item['core'])<=set(a['members']) for a in flights) and any(h in current for h in item['core']):
            fail('line-stair-unresolved',item['core'][0],'源图连续踏步线仍在，缺少对应原生楼梯替换')
    assigned=set()
    for a in flights:
        arc=a['kind']=='TAStair'
        found=[x for x in active if x['type']==('TDbArcStair' if arc else 'TDbRectStair')
               and x.get('flightGrips') and math.dist(x['flightGrips'][0][:2],a['origin'])<.1]
        ok=len(found)==1 and not any(h in current for h in a['members'])
        if len(found)==1:
            obj=found[0]
            g=obj['flightGrips']
            ok=ok and obj['handle'] not in assigned and obj['layer']=='A-楼梯'
            assigned.add(obj['handle'])
            if arc:
                ok=ok and len(g)>=5 and abs(g[3][2]-g[0][2]-a['rise'])<.2 and all(
                    abs(math.dist(g[0][:2],g[i][:2])-a[k])<.1 for i,k in [(1,'inner'),(2,'outer')])
            else:
                sign=-1 if a.get('turnAtOrigin') else 1
                ok=(ok and len(g)>=11 and abs(sign*(g[1][0]-g[0][0])-a['well'])<.1
                    and abs(sign*(g[0][1]-g[7][1])-a['landing'])<.1
                    and (a['first']!=a['second'] or abs(2*abs(g[2][1]-g[7][1])-(a['first']-1)*a['going'])<.2)
                    and abs(sign*(g[4][0]-g[0][0])-a['width'])<.1
                    and abs(sign*(g[1][0]-g[5][0])-a['width'])<.1
                    and all(a['bounds'][0][k]-.1<=p[k]<=a['bounds'][1][k]+.1
                            for p in obj['bounds'] for k in (0,1)))
        if not ok:
            fail('native-flight-readback',a['key'],'重开梯型、原点、梯宽、标高或原散线清退不符')
        audit['flights'].append(dict(key=a['key'],matches=[x['handle'] for x in found],geometry=ok))
    for group in d.get('groups',[]):
        rects={}
        for h in group['handles']:
            parts=[t for t in current.get(h,{}).get('parts',[]) if t['kind']=='text' and t.get('bounds')]
            if len(parts)==1:
                rects[h]=box(*parts[0]['bounds'][0],*parts[0]['bounds'][1])
        gaps=[x.distance(y) for x,y in combinations(rects.values(),2)]
        if len(gaps)!=3 or min(gaps)+.01<group['minimumMM']:
            fail('door-group-clearance','/'.join(group['handles']),'相邻三门号重开净距不足 1 mm')
        audit['groups'].append(dict(handles=group['handles'],gapsMM=gaps))
    from daily_space import inspect_spaces
    inspect_spaces(audit,d,current,fail,basis.get('furnitureSets',()))
    return audit


def flight_members(model,basis):
    """Accept an old-to-new group only with a single native object at the frozen origin."""
    seen=set()
    accepted={}
    for a in basis.get('dailyDetails',{}).get('flights',[]):
        kind={'TAStair':'TDbArcStair','TRStair':'TDbRectStair'}[a['kind']]
        matches=[r for r in model.values() if r.get('type')==kind and r.get('layer')=='A-楼梯'
                and r.get('visibleForPlot') and r.get('flightGrips')
                and math.dist(r['flightGrips'][0][:2],a['origin'])<.1]
        if (len(matches)!=1 or matches[0]['handle'] in seen or any(h in model or h in accepted for h in a['members'])):
            continue
        h=matches[0]['handle']
        seen.add(h)
        accepted.update({source:h for source in a['members']})
    return accepted


def read_flights(workspace,current,folder,basis,report,issues,paired=None):
    """Re-open the selected DWG with Tianzheng LIST; do not infer stair counts from graphical breaks."""
    from source_plan_host import SourcePlanSession
    from plan_runtime_identity import read,digest
    import shutil
    items=report['flights']
    handles=[f['matches'][0] for f in items if len(f['matches'])==1]
    if not handles:
        return
    if paired is not None:
        target=paired
        receipt=read(target/'result.json')
        if not receipt.get('layouts') or receipt['layouts']!=basis['layouts'] or 'flight-error.txt' in receipt['products']:
            raise ValueError('独立重开精确 LIST 未完成，请查实打回执')
    else:
        request=folder/'survey-handles.txt'
        request.write_text('\n'.join(handles)+'\n','ascii')
        target=folder/'daily-flight-check'
        with SourcePlanSession(workspace) as session:
            session.execute('survey',current,target,extra=[request])
        for name in ('isolation-final.json','isolation-host-receipt.json'):
            shutil.copyfile(session.session/name,target/name)
        receipt=read(target/'receipt.json')
    if receipt['sourceSHA256']!=digest(current):
        raise ValueError('楼梯读回与成图指纹不符')
    for a,f in zip(basis['dailyDetails']['flights'],items,strict=True):
        if len(f['matches'])!=1:
            continue
        h=f['matches'][0]
        path=target/('list-precise-'+h+'.txt')
        if receipt['products'].get(path.name)!=digest(path):
            raise ValueError('楼梯业务文件与重开回执不符 '+h)
        text=path.read_text('utf-8-sig')
        fields=dict(re.findall(r'(?m)^\s*(\S+?)\s*[:：]\s*([^\r\n]+)',text))
        if a['kind']=='TAStair':
            numeric={'踏步数目':a['count'],'内半径':a['inner'],'外半径':a['outer'],'梯段高度':a['rise'],
                     '起始角度':a['startAngle'],'圆心角':a['sweep'],'梯段宽度':a['outer']-a['inner'],
                     '踏步高度':a['rise']/a['count'],'起始标高':0}
            literal={'对象类型':'圆弧梯段','需要2D':'是','需要3D':'是'}
        else:
            numeric={'一跑步数':a['first'],'二跑步数':a['second'],'踏步高':a['rise']/(a['first']+a['second']),
                     '楼梯高':a['rise'],'踏步宽':a['going'],'梯间宽':a['well'],'梯段宽':a['width'],
                     '平台宽':a['landing'],'底标高':0}
            literal={'对象类型':'双跑楼梯','上楼位置':a['hand'],'楼层标记':('中间层' if a['level']=='中层' else a['level'])}
        numeric['比例']=100
        literal['对象句柄']=h
        bad=[k for k,v in literal.items() if fields.get(k,'').strip()!=v]
        for key,v in numeric.items():
            try:
                match=abs(float(fields[key])-v)<.011
            except (ValueError,KeyError):
                match=False
            if not match:
                bad.append(key)
        f.update(listSHA256=digest(path),listFields=fields,failedFields=bad,parametersVerified=not bad)
        if bad:
            issues.append(dict(check='native-flight-properties',object=h,detail='原生楼梯重开业务参数不符 '+','.join(bad)))
