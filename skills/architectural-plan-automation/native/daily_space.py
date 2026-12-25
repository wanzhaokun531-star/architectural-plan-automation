"""Physical space checks in millimetres. Dimensions are measured, not inferred from label positions."""
from math import dist
from shapely.geometry import box, LineString, Polygon


def flight_limits(f):
    cfg=f.get('envelope')
    if not cfg or f.get('kind')!='TRStair':
        return
    remaining=f['bounds'][1][0]-f['bounds'][0][0]-f['well']
    if remaining < -.1 or (remaining>100 and not cfg.get('sideAccessEvidence')):
        raise ValueError('梯间侧带缺真实通路依据，按墙内净宽复排 '+f['key'])
    if cfg.get('sideAccessEvidence') and not (cfg['sidePassage']>0 and
            isinstance(cfg['sideAccessEvidence'],dict) and cfg['sideAccessEvidence'].get('route')
            and cfg['sideAccessEvidence'].get('destination')):
        raise ValueError('保留侧廊需要实际通路及目的地')
    if remaining < cfg.get('sidePassage',0)-.1:
        raise ValueError('梯间占用已核通路')


def stair_stack(flights,floors):
    """Tie a standard return flight to the storey it actually climbs from."""
    levels={str(f['floor']):f for f in floors if f.get('origin') and f.get('heightMM')}
    if not levels:return {}
    keys=list(levels)
    if all(k.lstrip('-').isdigit() for k in keys):keys.sort(key=int)
    def relative(f):
        o=levels[str(f['floor'])]['origin']
        return [p[k]-o[k] for p in f['bounds'] for k in (0,1)]
    stack={}
    for f in flights:
        key=str(f['floor'])
        if key not in levels or f['kind']!='TRStair' or f.get('goesToRoof'):continue
        n=f['first']+f['second']
        if min(f['first'],f['second'])<2 or abs(f['rise']-n*f['riser'])>.1:
            raise ValueError('双跑踏步合计与梯段升高不符 '+f['key'])
        down=f.get('isTopFloor') and f['direction']=='下'
        if down and not keys.index(key):continue
        lower=keys[keys.index(key)-1] if down else key
        if down:
            below=[g for g in flights if g['kind']=='TRStair' and str(g['floor'])==lower
                   and dist(relative(f),relative(g))<.1 and g['direction']=='上']
            if len(below)!=1:
                stack[f['key']]=dict(pending='顶层下行梯无法按各层原点唯一绑定下层梯间')
                continue
            run=below[0]
        else:run=f
        height=levels[lower]['heightMM']
        entry=dict(fromFloor=lower,riseMM=height,flight=run['key'],
                   landingZ=run['first']*run['riser']-(height if down else 0))
        if abs(f['rise']-height)>.1 or abs(run['rise']-height)>.1:
            entry['pending']='上下层楼梯总升高与所跨楼层层高不符，须核错层或平台'
        stack[f['key']]=entry
    return stack


def protect_backings(plan,rows):
    protected={str(r['handle']).upper() for r in rows if (r.get('layer') or '').upper()=='A-AC-SUPPORT'}
    changes=set()
    for key in ('columnReplacements','retire','layers'):
        for item in plan.get(key) or []:
            if key=='layers' and item.get('layer')=='A-AC-SUPPORT':continue
            changes.add(str(item.get('handle') or item.get('h')).upper())
    if protected & changes:
        raise ValueError('机背支承投影不可转柱、退出或改层 '+','.join(sorted(protected & changes)))


def obstruction(pipe,records,handles):
    hits=[]
    for h,r in records.items():
        name=' '.join(str(r.get(k,'') or '') for k in ('layer','blockName','effectiveBlockName'))
        if h not in handles and not any(t in name for t in ('衣柜','通高柜','高柜','壁柜','WARDROBE','PLAN_CABINET_')):
            continue
        if not r.get('bounds') or r.get('visibleForPlot') is False:
            continue
        points=r.get('vertices') or (r.get('geometry') or {}).get('vertices',[])
        outline=Polygon([p[:2] for p in points]) if len(points)>=3 and (r.get('closed') or (r.get('geometry') or {}).get('closed')) else None
        if outline is None or not outline.is_valid:
            a,b=r['bounds']
            outline=box(*a[:2],*b[:2])
        overlap=pipe.intersection(outline)
        if (overlap.area>1 if pipe.area else overlap.length>.1):
            hits.append(h)
    return hits


def route_clear(path,records):
    route=LineString(path)
    if route.length<1:raise ValueError('缺有效通路')
    blocked=[]
    for h,r in records.items():
        if r['type']!='TDbWall' or not r.get('wallStart') or not r.get('wallEnd'):continue
        wall=LineString([r['wallStart'][:2],r['wallEnd'][:2]])
        if route.distance(wall)<max(r.get('wallRight',0),r.get('wallLeft',0),.1):
            blocked.append(h)
    return blocked


def landing_section(g,edge,at_min,r,z):
    """Intersect the landing width with the physical opening, excluding caption extents."""
    sill=r.get('openingWinSill')
    if sill is None or not r.get('openingHeight') or not r.get('bounds'):return
    head=sill+r['openingHeight']
    if not sill<=z<=head:return
    left,right=sorted([g[0][0],g[1][0]])
    a,b=r['bounds']
    ends=(r.get('grips') or [])[1:3]
    face=b[1] if at_min else a[1]
    if len(ends)==2:
        if abs(ends[0][1]-ends[1][1])>.1:return
        start,end=sorted(p[0] for p in ends)
        faces=[p['a'][1] for p in r.get('parts',()) if p.get('kind')=='line'
               and p.get('visibleForPlot') is not False and abs(p['a'][1]-p['b'][1])<.1
               and abs(p['a'][0]-p['b'][0])>=(end-start)*.9]
        if faces:face=(max if at_min else min)(faces)
    else:start,end=a[0],b[0]
    overlap=min(right,end)-max(left,start)
    if overlap<=1 or abs(face-edge)>=1:return
    return dict(sillMM=sill,headMM=head,landingMM=z,overlapMM=round(overlap,2),
                belowMM=round(z-sill,2),aboveMM=round(head-z,2),
                leftPierMM=round(start-left,2),rightPierMM=round(right-end,2),
                contact='边界相接' if z in (sill,head) else '平台顶落在窗洞高度内')


def window_margins(section, rise):
    # Horizontal assembly and structural build-up still require a section.
    height = section['headMM'] - section['sillMM']
    z = section['landingMM']
    return dict(overLandingMM=round(rise-z-height, 2), underLandingMM=round(z-height, 2))


def inspect_spaces(audit,details,records,fail,sets=()):
    spec=details.get('spaceChecks') or {}
    proof=dict(stair=[],access=[],pipes=[],jambs=[])
    audit['spaceReview']=proof
    for item in details.get('levelChanges',[]):
        if not level_change_matches(item,records):
            fail('level-change',item['location'],'局部踏步或方向线与原件不一致')
    for task in details.get('flights',[]):
        if task['kind']!='TRStair':continue
        cfg=task.get('envelope')
        if not cfg:
            fail('flight-space-missing',task['key'],'缺已量测梯间、落步边界与通行依据')
            continue
        matches=[v for v in records.values() if v['type']=='TDbRectStair' and v.get('flightGrips')
                 and dist(v['flightGrips'][0][:2],task['origin'])<.1]
        if len(matches)!=1:continue
        stair=matches[0];g=stair['flightGrips']
        (x,y),(u,v)=task['bounds']
        left=min(g[0][0],g[1][0])-x;right=u-max(g[0][0],g[1][0])
        rem=(v-stair['bounds'][1][1] if task.get('turnAtOrigin') else stair['bounds'][0][1]-y)
        corridor=cfg.get('sideAccessEvidence')
        if min(left,right)<-.1 or rem<cfg['clearApproach']-.1 or (max(left,right)>100 and not corridor):
            fail('flight-limit',task['key'],'重开楼梯侧边超限或落步区不足')
        if corridor and route_clear(corridor['route'],records):
            fail('flight-side-path',task['key'],'侧向通道存在实体墙阻断')
        link=details.get('stairStack',{}).get(task['key'],{})
        if link.get('pending'):fail('flight-stack',task['key'],link['pending'])
        z=link.get('landingZ',task['first']*task['riser'])
        if task.get('isTopFloor') and task['direction']=='下' and 'landingZ' not in link:
            z=-task['second']*task['riser']
        windows=[];sections=[]
        for h,r in records.items():
            if r['type']!='TDbOpening':continue
            start=bool(task.get('turnAtOrigin'))
            section=landing_section(g,y if start else v,start,r,z)
            if section:
                windows.append(h)
                if task.get('direction')=='上' and not link.get('pending') and link.get('riseMM'):
                    section.update(window_margins(section,link['riseMM']))
                sections.append(dict(handle=h,**section))
        proof['stair'].append(dict(handle=stair['handle'],sides=[left,right],approach=rem,landingZ=z,storey=link,windowOverlap=windows,sections=sections))
        if windows:
            spans=[f"{s['handle']} {s['contact']}，水平重合{s['overlapMM']:g}，距窗台{s['belowMM']:g}、窗顶{s['aboveMM']:g} mm" for s in sections]
            fail('stair-window-section',task['key'],'。'.join(spans)+'。须核窗分格、支承及梁板剖面')
        if task.get('goesToRoof') and not spec.get('atticSectionEvidence'):
            fail('attic-arrival',task['key'],'缺到达面及屋面梁底净空证据')
    for entry in spec.get('access',[]):
        blocked=route_clear(entry['route'],records)
        proof['access'].append(dict(key=entry['key'],walls=blocked))
        if blocked:fail('room-access',entry['key'],'门外走道有墙阻断 '+','.join(blocked))
    for key in spec.get('reviewThinDoors',[]):
        d=audit['doors'].get(key,{})
        proof['jambs'].append(dict(door=key,host=d.get('host'),gaps=d.get('gaps')))
        if not d.get('gaps') or None in d['gaps'] or min(d['gaps'])<spec.get('thinTarget',0)-.1:
            fail('short-jamb',key,'原生门洞边至实际墙面净垛不足')
    if spec.get('reviewThinDoors') and not spec.get('jambDetailEvidence'):
        fail('jamb-buildability','薄墙','净垛几何单独核验，门套包边宽度、固定基层及安装余量尚未核定')
    from plan_precheck import bind_furniture
    links=bind_furniture(records,sets)
    grouped={m['h'] for group in sets for m in group['members']}
    cabinets=proof['cabinets']={}
    for h in sorted(set(spec.get('fullHeightCabinets',[]))):
        target=links.get(h) if h in grouped else h
        obj=records.get(target,{})
        if not obj.get('bounds') or obj.get('visibleForPlot') is False:
            fail('cabinet-missing',h,'重开缺少已登记柜体或不能唯一对应原成员')
        else:
            cabinets[h]=target
            if str(obj.get('blockName','')).startswith('PLAN_CABINET_') and (
                    obj.get('layer')!='A-家具' or obj.get('layerACI')!=254 or obj.get('aci')!=256
                    or (obj.get('inheritance') or {}).get('bad')!=0):
                fail('cabinet-use',h,'已成块柜体用途层或继承有误 '+target)
    proof['bodies']=[]
    for r in records.values():
        if r.get('layer')!='J-空调机位':continue
        if r.get('type')=='AcDbPolyline' and len(r.get('vertices',[]))>=2:
            p=LineString([v[:2] for v in r['vertices']])
            hits=obstruction(p,records,cabinets.values())
            proof['pipes'].append(dict(handle=r['handle'],length=p.length,blocked=hits))
            if hits:fail('ac-cross-cabinet',r['handle'],'管线穿柜 '+','.join(hits))
        if (r.get('type')=='AcDbBlockReference' and r.get('bounds') and
                any(word in str(r.get('blockName')) for word in ('挂机','柜机','室内机'))):
            solid=box(*r['bounds'][0][:2],*r['bounds'][1][:2])
            hits=obstruction(solid,records,cabinets.values())
            proof['bodies'].append(dict(handle=r['handle'],blocked=hits))
            if hits:fail('ac-body-cabinet',r['handle'],'机身与柜体相交 '+','.join(hits))
    if any(r.get('layer')=='A-AC-SUPPORT' for r in records.values()):
        fail('ac-support-review','高位安装支承','图中仅为平面支承投影。需核支承标高、荷载、实际机型和检修净距。')

def measured_level_change(item,records):
    """Bind a short equal-pitch floor transition and its direction mark to real lines."""
    keys=item['treads']+item['arrow']
    if not (item.get('location') and 2<=len(item['treads'])<=5 and len(item['arrow'])==2
            and len(keys)==len(set(keys))):raise ValueError('局部踏步登记不完整')
    pts={}
    for h in keys:
        row=records.get(h,{})
        g=row.get('geometry') or {}
        pair=row.get('vertices') or [g.get('a'),g.get('b')]
        if (row.get('type')!='AcDbLine' or row.get('visibleForPlot') is False or len(pair)!=2
                or not all(pair)):raise ValueError('局部踏步缺线 '+h)
        pts[h]=[p[:2] for p in pair]
    ends=[pts[h] for h in item['treads']]
    a,b=ends[0];k=int(abs(a[1]-b[1])>abs(a[0]-b[0]));j=1-k
    width=abs(a[k]-b[k])
    stations=sorted(p[j] for p,q in ends)
    pitch=stations[1]-stations[0]
    if (not 150<=pitch<=600 or width<600 or
            any(abs(t-stations[0]-i*pitch)>.05 for i,t in enumerate(stations)) or
            any(abs(p[j]-q[j])>.05 or abs(min(p[k],q[k])-min(a[k],b[k]))>.05 or
                abs(max(p[k],q[k])-max(a[k],b[k]))>.05 for p,q in ends)):
        raise ValueError('局部踏步边线不等距或端点不齐')
    stem,head=[pts[h] for h in item['arrow']]
    tip,tail=min(((p,q) for p,q in (stem,stem[::-1])),key=lambda pq:min(dist(pq[0],v) for v in head))
    wing=max(head,key=lambda q:dist(q,tip))
    if (not min(tip[j],tail[j])<wing[j]<max(tip[j],tail[j]) or abs(wing[k]-tip[k])<.05
            or not min(a[k],b[k])<wing[k]<max(a[k],b[k])
            or abs(stem[0][k]-stem[1][k])>.05 or not min(a[k],b[k])<stem[0][k]<max(a[k],b[k])
            or min(dist(p,q) for p in stem for q in head)>.05
            or sum(min(p[j] for p in stem)<t<max(p[j] for p in stem) for t in stations)<2):
        raise ValueError('局部踏步方向线未对应')
    return dict(item,geometry=pts,pitchMM=pitch,widthMM=width,arrowTip=tip)


def level_change_matches(item,records):
    try:
        now=measured_level_change(item,records)
        return all(records[h].get('layer')=='A-楼梯' and all(dist(p,q)<.05
                   for p,q in zip(pair,item['geometry'][h])) for h,pair in now['geometry'].items())
    except (KeyError,TypeError,ValueError):
        return False
