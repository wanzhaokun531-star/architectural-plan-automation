"""Storey-bound rectangular return stairs. Dimensions are in model mm."""
import math
from pathlib import Path
from copy import deepcopy
from stair_design import solve


def enclosure(rows, point):
    """Intersect the two centrelines with actual wall faces. Do not use wall axes as clear faces."""
    caps = [[], [], [], []]
    for w in rows:
        if w.get('type') != 'TDbWall':
            continue
        a, b = w['wallStart'], w['wallEnd']
        for axis in (0, 1):
            t = 1-axis
            if abs(a[axis]-b[axis]) > .05 or not min(a[t], b[t]) <= point[t] <= max(a[t], b[t]):
                continue
            sign = 1 if a[axis] < point[axis] else -1
            left = (b[t]-a[t]) * (1 if axis else -1)
            offset = w['wallLeft' if left*sign > 0 else 'wallRight']
            face = a[axis]+sign*offset
            caps[2*axis+(sign < 0)].append((abs(point[axis]-face), face, w['handle']))
    if not all(caps):
        raise ValueError('横纵两向没有完整墙面依据')
    ids = [min(z) for z in caps]
    west, east, south, north = [v for _,v,_ in ids]
    return [[west,south],[east,north]], [h for _,_,h in ids]


def midpoint(bounds):
    return [(u+v)/2 for u,v in zip(*bounds)][:2]


def dimensions(record, enclosure_box):
    (x,y),(xx,yy) = enclosure_box
    par = record['parameters']
    levels = record['levelsMM']
    if not par.get('basis') or not record.get('levelBasis') or len(levels)!=2:
        raise ValueError('层高或梯段采用依据不明')
    width, platform, gap = (par[k] for k in ('flightMM','landingMM','gapMM'))
    lo, hi = par['riserRangeMM']
    pitch = par['goingMM']
    length = yy-y-platform-par['floorLandingMM']
    if length <= 0 or pitch <= 0:
        raise ValueError('扣除楼层平台和休息平台后无可用进深')
    limits = dict(minRiserMM=lo,maxRiserMM=hi,targetRiserMM=(lo+hi)/2,
                  minGoingMM=pitch,maxGoingMM=pitch,targetGoingMM=pitch,
                  minRisersPerFlight=par.get('minimumCount',2),
                  maxRisersPerFlight=par.get('maximumCount',min(200,1+int(length//pitch))),
                  minWidthMM=width,minLandingMM=platform)
    return solve(dict(id=record['handle'],floor=str(record['floor']),heightBasis=record['levelBasis'],
                      type='双跑楼梯',fromLevelMM=levels[0],toLevelMM=levels[1],
                      geometryBasis=par['basis'],runsMM=[length,length],widthMM=width,
                      landingMM=platform,wellGapMM=gap,clearWellWidthMM=xx-x,originMM=[x,y],
                      rotationDeg=180 if record['accessNorth'] else 0,hand=record['hand'],
                      expression=record['expression']),limits)


def placement(record, walls, result, rooms, doors, clearance):
    """Preserve native arrows. Select the floor landing together with its room label."""
    (x,y),(xx,yy) = walls
    north = record['accessNorth']
    sign = 1 if north else -1
    front = yy if north else y
    length = max(result['usedRunMM']) + result['landingMM']
    upper = yy-y-length
    lower = record['parameters']['floorLandingMM']
    if upper < lower or abs(xx-x-2*result['widthMM']-result['wellGapMM'])>.1:
        raise ValueError('梯体与现有梯间不匹配')
    # The source floor edge is tied to the transverse landing grip, not the old tread count.
    default = record['landingAnchorY']
    if record.get('alignBackFace'):
        if not record.get('trialBasis') or record['accessNorth']!=record['sourceNorth']:
            raise ValueError('无同向贴墙试排依据')
        default = y if north else yy
    if not record.get('trial') or record.get('alignBackFace'):
        edge = default+sign*length
        if not lower-.1 <= sign*(front-edge) <= upper+.1:
            raise ValueError('原位起步平台空间不足')
        return [[x,min(default,edge)],[xx,max(default,edge)]], []
    if not record.get('trialBasis'):
        raise ValueError('改变到达方向缺少项目授权')
    if record.get('keepSourceSpan'):
        # A door at the far end of an open hall must not pull the stair
        # past its original shaft. Apply to authorised trials only.
        a,b = sorted(record['sourceSpanY'])
        upper = min(upper, sign*(front-(a if north else b))-length)
        lower = max(lower, sign*(front-(b if north else a)))
        if upper < lower:
            raise ValueError('原梯洞口范围不足，保留原梯待核')
    # T20 1:100 native arrow text envelope. Only a planning reserve, never print evidence.
    name = next((r for r in rooms if str(r['floor'])==str(record['floor']) and r['name']=='楼梯间'
                 and x < r['center'][0] < xx and y < r['center'][1] < yy),None)
    leaf = [p for d in doors for p in d['grips'][1:3] if x-250<=p[0]<=xx+250 and y<=p[1]<=yy]
    choices=[]
    for depth in sorted({lower,upper, *range(math.ceil(lower),math.floor(upper)+1,10)}):
        # Keep the swing leaf out of the text zone and keep the full aperture clear.
        if leaf and depth < max(sign*(front-p[1]) for p in leaf)+clearance:
            continue
        edge = front-sign*depth
        back = edge-sign*length
        cost=0
        # Reserve the 1:100 native arrow envelope clear of an open side leaf.
        for p in leaf:
            if min(abs(p[0]-x),abs(p[0]-xx))<250:
                distance=sign*(p[1]-edge)
                if record.get('keepSourceSpan') and 275-clearance <= distance <= 600+clearance:
                    cost+=1000
                cost+=max(0,clearance+50-abs(distance-275)) if distance<275 else 1000
        shifts=[]
        if name:
            old_y = name['center'][1]
            # Reserve the actual full 4 mm high room name, and a 6 mm band for the direction label.
            available = depth-600-400-2*clearance
            if available<0:
                continue
            target = min(depth-600-200-clearance,max(200+clearance,sign*(front-old_y)))
            shifts=[(name,front-sign*target)]
        if record.get('arrivalDepthMM') is not None and abs(depth-record['arrivalDepthMM'])>.1:
            continue
        choices.append((cost, -depth, [[x,min(edge,back)],[xx,max(edge,back)]], shifts))
    if not choices:
        raise ValueError('门前平台、标注和梯段不能同时放入核定区域')
    _,_,bounds,shifts=min(choices,key=lambda item:item[:2])
    return bounds,shifts


def configure_stack(depth, dec, rows, policy):
    """Calculate an aligned double flight from adopted rises and measured clear faces."""
    floors = sorted(dec['floors'], key=lambda f:int(f['floor']))
    opts = policy['stairFit']
    if not depth.get('topFloorStairToRoof') or not opts.get('basis'):
        raise ValueError('缺少上屋面或双跑梯试排依据')
    par = dict(opts['parameters'], basis=opts['basis'])
    lo,hi = par['riserRangeMM']
    min_count = max(math.ceil(f['heightMM']/(2*hi)) for f in floors)
    max_count = min(math.floor(f['heightMM']/(2*lo)) for f in floors)
    if min_count>max_count or min_count<2:
        raise ValueError('各层高差无法按等跑对位')
    jobs,changes=[],[]
    base=0
    for f in floors:
        h, = f['stairs']
        obj=rows[h]
        walls, _ = enclosure(rows.values(),midpoint(obj['bounds']))
        (x,y),(xx,yy)=walls
        width=(xx-x-par['gapMM'])/2
        if width<=0 or width!=par.setdefault('flightMM',width):
            raise ValueError('梯间净宽不一致 '+h)
        max_count=min(max_count,1+math.floor((yy-y-par['landingMM']-par['floorLandingMM'])/par['goingMM']))
        if max_count<min_count:
            raise ValueError('梯间净深不能同时容纳梯跑和平台 '+h)
        access=opts['access'][h]
        if not access['doors'] or any(rows[k]['type']!='TDbOpening' for k in access['doors']):
            raise ValueError('缺通行门 '+h)
        top=base+f['heightMM']
        jobs.append(dict(handle=h,levelsMM=[base,top],levelBasis=f['heightSource'],
                         hand=opts['hand'],expression='中间层' if base else '首层',
                         accessNorth=obj['grips'][10][1]>obj['grips'][6][1],
                         accessDoors=access['doors'],sideLobby=access.get('sideLobby',False),
                         trial=True,trialBasis=opts['basis'],alignBackFace=True))
        changes.append(dict(handle=h,operation='modify',approved=True,reason=opts['basis']))
        base=top
    par.update(minimumCount=min_count,maximumCount=min_count)
    depth['returnStairDesign']=dict(parameters=par,storeys=jobs)
    depth['floorOrigins']={str(f['floor']):f['origin'] for f in floors}
    depth['returnStairDesign']['stackChanges']=changes


def bind(plan,basis,dec,source):
    depth=basis['constructionDepth']
    config=depth.get('returnStairDesign')
    if not config:
        return
    by_id={s['handle']:s for s in depth['stairs'] if s.get('handle')}
    rows={r['handle']:r for r in source['objects']}
    changes={r['handle']:r for r in (dec.get('sourceChanges') or config.get('stackChanges',[]))}
    planned={j['handle']:j for j in plan.get('stairJobs',[])}
    rooms={r.get('h'):r for r in plan.get('rooms',[]) if r.get('h')}
    jobs=[]
    for inp in config['storeys']:
        h=inp['handle']
        if h in [r['handle'] for r in jobs] or h not in by_id:
            raise ValueError('应有梯位重复或不匹配 '+h)
        st=by_id[h]
        st['layout']=next((f['layout'] for f in dec['floors'] if str(f['floor'])==str(st['floor'])),None)
        rec=dict(deepcopy(inp),floor=st['floor'],parameters=config['parameters'])
        st['execution']=rec
        planned.pop(h,None)
        try:
            row=rows[h]
            if (dec.get('mmPerUnit',1)!=1 or row['type']!='TDbRectStair' or
                    not changes[h].get('approved') or changes[h]['operation']!='modify'):
                raise ValueError('缺少可编辑整梯或批准的修改范围')
            gp=row['grips']
            if abs(gp[0][1]-gp[1][1])>.1 or abs(gp[10][1]-gp[6][1])<1:
                raise ValueError('原生梯向未能定位')
            rec['landingAnchorY']=gp[6][1]
            if rec.get('keepSourceSpan'):
                rec['sourceSpanY']=[v[1] for v in row['bounds']]
            rec['sourceNorth']=gp[10][1]>gp[6][1]
            if rec['accessNorth']!=rec['sourceNorth'] and not rec.get('trial'):
                raise ValueError('原起步方向与目标不同且未授权')
            box, hosts=enclosure(rows.values(),midpoint(row['bounds']))
            result=dimensions(rec,box)
            rec.update(enclosure=box,walls=hosts,calculation=result)
            doors=[rows[k] for k in rec['accessDoors']]
            if any(d['type']!='TDbOpening' for d in doors):
                raise ValueError('通行门未关联原生洞口')
            if rec['expression']=='顶层' and jobs and jobs[-1].get('levelsMM')==rec['levelsMM']:
                rec['arrivalDepthMM']=jobs[-1].get('frontDepthMM')
            target,shifts=placement(rec,box,result,dec['rooms'],doors,depth.get('minClearanceMM',1)*100)
            rec['frontDepthMM']=box[1][1]-target[1][1] if rec['accessNorth'] else target[0][1]-box[0][1]
            change=changes[h]
            if not rec.get('trial') and change.get('expected',{}).get('bounds') not in (None,target):
                raise ValueError('计算梯位与已核定位置不符')
            rec['roomAdjustments']=[]
            for name,new_y in shifts:
                if name['h'] not in rooms:
                    raise ValueError('未能关联同层梯间房名')
                center=[name['center'][0],new_y]
                rec['roomAdjustments'].append(dict(handle=name['h'],before=name['center'],after=center))
                name['center']=center
                rooms[name['h']]['center']=center
            rec['target']=target
            change.setdefault('expected',{})['bounds']=target
            if rec.get('trial'):
                change.update(reason=rec['trialBasis'],evidence=rec['trialBasis'])
            st['bounds']=target
            a,b=result['flightRisers']
            planned[h]=dict(handle=h,hand=result['hand']+'边',floor=result['expression'].replace('中间层','中层'),
                            rise=result['riseMM'],going=result['goingMM'],first=a,second=b,
                            well=2*result['widthMM']+result['wellGapMM'],flight=result['widthMM'],
                            landing=result['landingMM'],stairTarget=target,accessNorth=rec['accessNorth'])
        except (IndexError,KeyError,ValueError,TypeError) as err:
            rec['unresolved']=str(err)
        jobs.append(rec)
    plan['stairJobs']=list(planned.values())


def read_native(workspace, drawing, folder, *, survey_step=None):
    """Use the owned survey workflow only for the final candidate, never the active editor."""
    # A survey has LIST evidence and survey.json, without a replacement DWG.
    from stair_design import load, digest
    target = folder/'stair-reopen'
    if survey_step is not None:
        survey_step('survey',drawing,target)
    else:
        from source_plan_host import SourcePlanSession
        import shutil
        with SourcePlanSession(workspace) as session:
            session.execute('survey',drawing,target)
        for name in ('isolation-final.json','isolation-host-receipt.json'):
            shutil.copyfile(session.session/name, target/name)
    return inspect_survey(drawing,target)


def _stair_key(drawing, capture, lock):
    """Only after an independent model read of the current, unmodified candidate."""
    from plan_runtime_identity import digest, read, verify
    from plan_review_equivalence import _canonical_sha256
    from rule_runtime_evidence import owned_receipt
    binding = verify(lock)
    model = owned_receipt(capture, 'result.json', {})
    sha = digest(drawing)
    if (not model or not model['normal'] or model['source'] != sha or model['release'] != digest(lock)
            or binding['mode'] != 'audit' or binding['inputs']['drawing']['sha256'] != sha
            or binding.get('entryFiles') or not binding['inputs']['reviewBasis']['sha256']):
        return None
    result = read(capture / 'result.json')
    model_sha = digest(capture / 'model.jsonl')
    if (result['sourceSHA256'] != sha or result['products']['model.jsonl'] != model_sha
            or result['moduleSHA256'] != binding['files']['tools/PlanDrawingReview.dll']):
        return None
    # Include the active Tianzheng survey dependencies as well as the normal review lock.
    base = Path(binding['host']['tianzheng']['path']).parent
    modules = {name: digest(base / name) for name in ('tch_kerncmd.arx', 'tch_annotate.arx', 'tch_public.arx')}
    stair_module = base / 'tch_stair.arx'
    modules[stair_module.name] = digest(stair_module) if stair_module.is_file() else None
    return _canonical_sha256(dict(lock={k: v for k, v in binding.items() if k != 'started'},
                                  model=model_sha, dependencies=modules))


def _stair_files(handles):
    names = ['survey.json']
    for h in sorted(handles):
        if not h or any(c not in '0123456789ABCDEF' for c in h.upper()):
            raise ValueError('楼梯句柄无效')
        names.extend(['list-'+h+'.txt', 'list-precise-'+h+'.txt', 'stair-controls-'+h+'.json'])
    return names


def _stair_proof(target, drawing, handles):
    from plan_runtime_identity import digest, read
    owner = read(target / 'isolation-host-receipt.json')
    close = read(target / 'isolation-final.json')
    receipt = read(target / 'receipt.json')
    if (not handles or Path(receipt['source']).resolve() != Path(drawing).resolve()
            or receipt['sourceSHA256'] != digest(drawing) or receipt['mode'] != 'survey'
            or receipt['session'] != owner['session']
            or any(not owner[k] or owner[k] != close[k] for k in ('nonce', 'session', 'processId'))
            or close['workerExitCode'] != 0 or close['supervisorErrors']
            or any(close[k] is not True for k in ('nativeQuitConfirmed', 'workerExited'))
            or any(close[k] is not False for k in ('forcedTermination', 'timedOut', 'userCadTouched',
                                                   'inputDesktopChanged', 'stillRunningOwnedWorker'))
            or close['workerForegroundEvents'] or close['workerUserDesktopShowEvents']):
        raise ValueError('楼梯业务读回缺少正常退出凭据')
    tools = Path(__file__).resolve().parents[1] / 'tools'
    if (receipt['workerSHA256'] != digest(tools / 'SourcePlan.dll')
            or receipt['levelWorkerSHA256'] != digest(tools / 'SourcePlanLevel.arx')):
        raise ValueError('楼梯业务模块变化')
    if any(receipt['products'][name] != digest(target/name) for name in _stair_files(handles)):
        raise ValueError('楼梯业务读回文件变化')
    return {name: digest(target/name) for name in
            ('receipt.json', 'isolation-host-receipt.json', 'isolation-final.json')}


def read_for_review(workspace, drawing, folder, capture, model_rows):
    """Reuse native inputs only. All business checks run again on the current model."""
    import os
    import shutil
    import tempfile
    from plan_runtime_identity import read, write_new
    lock = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    target = folder / 'stair-reopen'
    handles = {r['handle'] for r in model_rows if r.get('type') == 'TDbRectStair'}
    invalid = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError)
    try:
        key = _stair_key(drawing, capture, lock) if lock and handles else None
    except invalid:
        key = None
    if not key:
        return read_native(workspace, drawing, folder)
    # Only sibling audits in the same work directory, never a second-hand copy.
    marker = 'native-stair-' + key + '.json'
    for stamp in folder.parent.glob('audit-*/stair-reopen/' + marker):
        prior = stamp.parent
        try:
            if prior.resolve().parent.parent != folder.parent.resolve() or prior == target:
                continue
            manifest = read(stamp)
            if manifest['key'] != key:
                continue
            hashes = manifest['hashes']
            if (hashes != _stair_proof(prior, drawing, handles)
                    or read(prior/'isolation-final.json')['nonce'] == read(capture/'isolation-final.json')['nonce']):
                continue
            with tempfile.TemporaryDirectory(dir=folder, prefix='.stair-') as tmp:
                stage = Path(tmp) / 'read'
                stage.mkdir()
                for name in list(hashes) + _stair_files(handles):
                    shutil.copyfile(prior/name, stage/name)
                if hashes != _stair_proof(stage, drawing, handles):
                    continue
                native = inspect_survey(drawing, stage)
                if set(native) != handles:
                    continue
                # Historical receipts must not count as fresh CAD launches in telemetry.
                for name in ('isolation-host-receipt.json', 'isolation-final.json'):
                    (stage/name).rename(stage/('prior-' + name))
                write_new(stage/'reused-stair.json', dict(key=key, prior=str(prior), hashes=hashes))
                stage.rename(target)
                return native
        except invalid:
            continue

    native = read_native(workspace, drawing, folder)
    if set(native) == handles:
        try:
            if key == _stair_key(drawing, capture, lock):
                write_new(target/marker, dict(key=key, hashes=_stair_proof(target, drawing, handles)))
        except invalid:
            pass  # Never invalidate a fresh survey just because it cannot be reused.
    return native


def inspect_survey(drawing,target):
    """Validate the saved native survey without launching another host."""
    from stair_design import load,digest
    rec=load(target/'receipt.json')
    if (rec['sourceSHA256']!=digest(drawing) or rec['mode']!='survey' or
            rec['workerSHA256']!=digest(Path(__file__).parent.parent/'tools/SourcePlan.dll') or
            rec['products']['survey.json']!=digest(target/'survey.json')):
        raise ValueError('楼梯重开凭据不匹配')
    data=load(target/'survey.json')
    result={}
    for o in data['objects']:
        if o['type']!='TDbRectStair':
            continue
        h=o['handle']
        listing=target/('list-'+h+'.txt')
        if not listing.exists() or rec['products'].get(listing.name)!=digest(listing):
            continue
        props={k.strip():v.strip() for line in listing.read_text(encoding='utf-8-sig').splitlines()
               if ':' in line for k,v in [line.split(':',1)]}
        strokes=[]
        for arrow in o['geometry'].get('children',[]):
            if arrow['type']=='TDbSymbArrow' and arrow.get('visibleForPlot',True):
                strokes.extend(c['vertices'] for c in arrow.get('children',[])
                               if c.get('type')=='AcDbPolyline' and c.get('vertices'))
        result[h]=dict(grips=o.get('grips',[]),arrows=strokes,fields=data['stairs'].get(h),
                       properties=props,listingSHA256=digest(listing),drawingSHA256=rec['sourceSHA256'])
        precise=target/('list-precise-'+h+'.txt')
        if rec['products'].get(precise.name)!=digest(precise):
            raise ValueError('精度复读凭据不一致 '+h)
        values={k.strip():v.strip() for line in precise.read_text(encoding='utf-8-sig').splitlines()
                if ':' in line for k,v in [line.split(':',1)]}
        if any(x.get('对象句柄','').upper()!=h.upper() for x in (props,values)):
            raise ValueError('两次业务读回的对象与楼梯不符 '+h)
        result[h].update(precise=values,preciseSHA256=digest(precise))
    return result


def height_precision(native, rise, first, second):
    """Classify by public business values. Never infer a private storage format."""
    p=native['precise']
    fields=native['fields']
    if fields.get('sourcePrecision') is None or fields['sourcePrecision']!=fields.get('restoredPrecision'):
        raise ValueError('原图精度恢复未核实')
    if [int(p[k]) for k in ('一跑步数','二跑步数')]!=[first,second]:
        raise ValueError('高精度复读分跑与采用值不一致')
    def measure(key):
        raw=p[key]
        if not math.isfinite(float(raw)) or len(raw.partition('.')[2])<8:
            raise ValueError('天正高精度读回不足八位 '+key)
        return float(raw)
    total,step=measure('楼梯高'),measure('踏步高')
    count=first+second
    delta=total-rise
    mismatch=abs(delta)>.001 or abs(step*count-rise)>.01 or abs(step-rise/count)>.001
    rounded=round(rise/count,2)
    notice=(mismatch and first>0 and second>0 and step>0 and abs(delta)<=.100000001
            and abs(total-step*count)<1e-7 and abs(step*100-round(step*100))<1e-7
            and abs(step-rise/count)<=.005000001)
    return dict(listTotal=p['楼梯高'],listRiser=p['踏步高'],panelRiser=fields['5029'],
                designMM=rise,designRiserMM=rise/count,deltaMM=round(delta,8),
                internalDeltaMM=round(step*count-total,8),matchesTwoDecimalProduct=abs(total-rounded*count)<1e-6,
                preciseSHA256=native['preciseSHA256'],sourcePrecision=fields['sourcePrecision'],
                result='precision-notice' if notice else 'business-mismatch' if mismatch else 'business-match')


def swing_labels(door,labels):
    """Conservative warning for a single leaf with a visible radial edge and arc."""
    parts=[p for p in door.get('parts',[]) if p.get('visibleForPlot',True)]
    arcs=[p['middle'] for p in parts if p.get('kind')=='arc' and p.get('middle')]
    if len(arcs)!=1:
        return None
    a,b=door['grips'][1:3]
    for hinge,other in ((a,b),(b,a)):
        width=math.dist(a[:2],b[:2])
        if width<=0:
            return None
        axis=[(other[i]-hinge[i])/width for i in range(2)]
        for p in parts:
            if p.get('kind')!='line' or not p.get('a') or not p.get('b'):
                continue
            start,end=sorted([p['a'],p['b']],key=lambda z:math.dist(z[:2],hinge[:2]))
            radius=math.dist(end[:2],hinge[:2])
            if math.dist(start[:2],hinge[:2])>1 or not .8*width<=radius<=1.05*width:
                continue
            arm=[(end[i]-hinge[i])/radius for i in range(2)]
            if abs(sum(x*y for x,y in zip(axis,arm)))>.01:
                continue
            def inside(z):
                return (math.dist(z[:2],hinge[:2])<=width+1 and
                        all(sum((z[i]-hinge[i])*u[i] for i in range(2))>=0 for u in (axis,arm)))
            if inside(arcs[0]):
                return [p['value'] for p in labels if inside(midpoint(p['bounds']))]
    return None


def route_check(rows, obj, rec, enclosure_box, dims, native, problems, *, geometric_doors=()):
    from shapely.geometry import LineString, box
    (x,y),(xx,yy)=enclosure_box
    a,b=obj['bounds']
    if any(abs(u-v)>.5 for p,q in zip(rec['target'],[a,b]) for u,v in zip(p,q)):
        problems.append('整梯位置或外廓偏离核定值')
    gp=native['grips']
    north=gp[10][1]>gp[6][1]
    front=yy if north else y
    edge=b[1] if north else a[1]
    sign=1 if north else -1
    flight=dims['widthMM']
    depth=abs(front-edge)
    if (north!=rec['accessNorth'] or depth<rec['parameters']['floorLandingMM']-.1 or
            x>a[0]+.1 or xx<b[0]-.1 or y>a[1]+.1 or yy<b[1]-.1):
        problems.append('实际起步端、梯间或楼层平台不符')
    if abs(abs(gp[7][1]-gp[6][1])-dims['landingMM'])>.5:
        problems.append('平台夹点实测深度不符')
    labels=[p for p in obj['parts'] if p.get('value') in ('上','下') and p.get('visibleForPlot',True)]
    labels_by_side={}
    for label in labels:
        px,py=midpoint(label['bounds'])
        side=1 if px>gp[6][0] else -1
        if not 0 < (py-edge)*sign < depth or side in labels_by_side:
            problems.append('方向字未在实际起步或到达端')
        labels_by_side[side]=label['value']
    actual=[]
    for path in native['arrows']:
        if len(path)<3:
            problems.append('箭头路径不完整')
            continue
        side=1 if path[0][0]>gp[6][0] else -1
        label=labels_by_side.get(side)
        expected_side=(1 if rec['hand']=='右' else -1)*(-sign)*(1 if label=='上' else -1)
        if (not label or side!=expected_side or (path[1][1]-path[0][1])*sign>=0 or
                abs(path[0][0]-(xx-flight/2 if side>0 else x+flight/2))>1 or
                abs(path[0][1]-edge)>flight/2):
            problems.append('原生箭头起点、首跑或行进方向不符')
        actual.append(dict(label=label,side='东' if side>0 else '西',path=path))
    expected={'首层':['上'],'中间层':['上','下'],'顶层':['下']}[rec['expression']]
    if sorted(p['label'] or '?' for p in actual)!=sorted(expected) or len(labels)!=len(expected):
        problems.append('原生方向箭头或首中顶层表达不完整')
    # The clear landing must connect a real door with each active flight.
    connections=[]
    landing=box(x+.5,min(edge,front)+.5,xx-.5,max(edge,front)-.5)
    for h in rec['accessDoors']:
        door=rows.get(h,{})
        if (door.get('type')!='TDbOpening' or door.get('visibleForPlot') is False or
                (not door.get('openingLabel') and h not in geometric_doors) or door.get('openingWinSill',0)>0):
            problems.append('通行门未读回 '+h)
            continue
        center,p,q=door['grips'][:3]
        along=abs(p[0]-q[0])>abs(p[1]-q[1])
        width=math.dist(p[:2],q[:2])
        face=front if along else min((x,xx),key=lambda j:abs(j-center[0]))
        if rec.get('sideLobby') and along and (max(p[0],q[0])<x or min(p[0],q[0])>xx):
            # A real door off a side lobby. Verify both the aperture host and the
            # unobstructed path through the open side of this landing.
            hosts = [w for w in rows.values() if w['type']=='TDbWall'
                     and all(abs(w[k][1]-center[1])<.1 for k in ('wallStart','wallEnd'))
                     and min(w['wallStart'][0],w['wallEnd'][0])<=min(p[0],q[0])
                     and max(w['wallStart'][0],w['wallEnd'][0])>=max(p[0],q[0])]
            mid=edge+sign*min(depth/2,flight/2)
            if (len(hosts)!=1 or width<1 or not 0<=(center[1]-edge)*sign<=depth
                    or min(abs(center[0]-x),abs(center[0]-xx))>flight):
                problems.append('侧厅通行门定位不符 '+h)
                continue
            host=hosts[0]
            start=[center[0],host['bounds'][int(mid>center[1])][1]+(1 if mid>center[1] else -1)]
            traces=[]
            for arrow in actual:
                stop=[arrow['path'][0][0],edge+sign]
                line=LineString([start,[start[0],mid],[stop[0],mid],stop])
                blocked=[k for k,w in rows.items() if w['type'] in ('TDbWall','TDbColumn')
                         and w.get('bounds') and box(*w['bounds'][0][:2],*w['bounds'][1][:2]).intersects(line)]
                if blocked or not landing.covers(line.interpolate(line.length)):
                    problems.append('侧厅到梯段中心线受阻 '+str(blocked))
                traces.append(dict(direction=arrow['label'],points=list(line.coords),obstacles=blocked))
            connections.append(dict(door=h,widthMM=width,traces=traces,via='sideLobby',
                                    swingLabelCaution=swing_labels(door,labels),dynamicClearanceVerified=None))
            continue
        if (abs(center[1 if along else 0]-face)>max(w.get('wallTotalWidth',0) for w in rows.values() if w['type']=='TDbWall') or
                any(not (-.5 <= (z[1]-edge)*sign <= depth+.5) for z in [p,q]) and not along or
                along and not all(x<=z[0]<=xx for z in [p,q]) or width<1):
            problems.append('门洞未直接通向楼层平台 '+h)
            continue
        start=[center[0],front-sign] if along else [face+(1 if face==x else -1),center[1]]
        traces=[]
        for arrow in actual:
            stop=[arrow['path'][0][0],edge+sign]
            mid=(front+edge)/2
            line=LineString([start,[start[0],mid],[stop[0],mid],stop])
            obstacles=[k for k,w in rows.items() if w['type'] in ('TDbWall','TDbColumn') and w.get('bounds')
                       and w.get('visibleForPlot') is not False and
                       box(*w['bounds'][0][:2],*w['bounds'][1][:2]).intersection(landing).intersects(line)]
            if obstacles or not landing.covers(line):
                problems.append('门与梯段的通行中心线受阻 '+str(obstacles))
            traces.append(dict(direction=arrow['label'],points=list(line.coords),obstacles=obstacles))
        connections.append(dict(door=h,widthMM=width,traces=traces,
                                swingLabelCaution=swing_labels(door,labels),dynamicClearanceVerified=None))
    if not connections:
        problems.append('缺少可核的住宅通行门')
    return dict(frontDepthMM=depth,accessNorth=north,arrows=actual,connections=connections,
                scope='楼层平台与各跑中心线。门扇动态净宽、净高及栏杆放样未据此认定。')


def check_links(results,origins,issue):
    """Compare arrival and departure using local centres of the same stacked well."""
    for lower in results:
        floor=lower['floor']
        if not isinstance(floor,int) or 'arrows' not in lower:
            continue
        a,b=(origins.get(str(k)) for k in (floor,floor+1))
        if not a or not b:
            continue
        candidates=[r for r in results if r['floor']==floor+1 and 'arrows' in r and
                    abs(midpoint(lower['wallFaces'])[0]-a[0]-midpoint(r['wallFaces'])[0]+b[0])<1]
        if len(candidates)!=1:
            continue
        upper=candidates[0]
        up=[z['path'][0] for z in lower['arrows'] if z['label']=='上']
        down=[z['path'][0] for z in upper['arrows'] if z['label']=='下']
        if len(up)!=1 or len(down)!=1:
            continue
        dy=round((up[0][1]-a[1])-(down[0][1]-b[1]),3)
        same=lower['accessNorth']==upper['accessNorth']
        lower['linkToNext']=dict(handle=upper['handle'],sameEnd=same,arrowStartDeltaYMM=dy,
                                 scope='按同井位上下行起点核对平台端，未认定楼板、净高或构造贯通')
        if not same:
            msg='实测相邻楼层上下行平台异端 '+upper['handle']
            lower['problems'].append(msg)
            lower['verified']=False
            issue('stair-route-or-design',lower['handle'],msg)


def audit(spec, model, issue, strict):
    config=spec.get('returnStairDesign') or {}
    rows={r['handle']:r for r in model if r.get('handle')}
    results=[]
    native=spec.get('_stairReopen') or {}
    for st in spec.get('stairs',[]):
        rec=st.get('execution')
        h=st.get('handle')
        if not rec:
            if strict and rows.get(h,{}).get('type')=='TDbRectStair':
                issue('stair-input-unverified',h,'缺楼层高差、平台或方向采用依据，未按梯段计算验收')
            continue
        problems=[]
        out=dict(handle=h,floor=st['floor'],problems=problems)
        results.append(out)
        if rec.get('linkPending'):
            problems.append(rec['linkPending'])
        try:
            if rec.get('unresolved'):
                raise ValueError(rec['unresolved'])
            obj=rows[h]
            if obj['type']!='TDbRectStair':
                raise ValueError('非天正原生矩形双跑梯')
            walls,hosts=enclosure(rows.values(),midpoint(obj['bounds']))
            calc=dimensions(rec,walls)
            out.update(dimensions=calc,wallFaces=walls,wallHandles=hosts)
            if strict and h not in native:
                raise ValueError(spec.get('_stairReadError') or '无同版原生楼梯重开数据')
            if h in native:
                observed=native[h]
                out['native']=observed
                one,two=calc['flightRisers']
                expected={'一跑步数':one,'二跑步数':two,'踏步高':calc['riserMM'],'踏步宽':calc['goingMM'],
                          '楼梯高':calc['riseMM'],'平台宽':calc['landingMM'],'一跑梯段宽':calc['widthMM'],
                          '二跑梯段宽':calc['widthMM'],'梯间宽':calc['widthMM']*2+calc['wellGapMM']}
                props=observed['properties']
                if observed.get('precise'):
                    out['precision']=height_precision(observed,calc['riseMM'],one,two)
                    props=dict(props,**observed['precise'])
                out['levels']=dict(adoptedMM=rec['levelsMM'],nativeBaseMM=float(props['底标高']),
                                   panelRiseMM=float(observed['fields']['5113']),
                                   panelRiserMM=float(observed['fields']['5029']),
                                   listRiseMM=float(props['楼梯高']),listRiserMM=float(props['踏步高']),
                                   calculatedRiseMM=calc['riseMM'],calculatedRiserMM=calc['riserMM'])
                if (abs(out['levels']['panelRiseMM']-out['levels']['listRiseMM'])>.001 or
                        abs(out['levels']['panelRiserMM']-out['levels']['listRiserMM'])>.005):
                    problems.append('重开面板与整梯业务读数不一致')
                notice=out.get('precision',{}).get('result')=='precision-notice'
                if notice:
                    out['precisionNotice']=dict(rule='SE11',handle=h,floor=st['floor'],
                        deltaMM=out['precision']['deltaMM'],limitMM=.1,blocking=False,
                        reason='天正双跑梯两位踏高累计差，保留设计值及八位读数，不重复返修。')
                for key,value in expected.items():
                    if notice and key in ('踏步高','楼梯高'):
                        continue
                    if not math.isclose(float(props[key]),value,abs_tol=.001):
                        problems.append(key+'与分跑计算不符')
                if (props['上楼位置']!=rec['hand']+'边' or props['楼层标记']!=rec['expression'] or
                        props['对象类型']!='双跑楼梯' or not observed['fields']):
                    problems.append('原生业务类型、编辑字段、上楼位置或楼层标记不符')
                out['closureErrorMM']=float(props['踏步高'])*(one+two)-calc['riseMM']
                if not notice and abs(out['closureErrorMM'])>.01:
                    problems.append('全高不闭合')
                out.update(route_check(rows,obj,rec,walls,calc,observed,problems))
        except (ValueError,TypeError,KeyError,IndexError) as error:
            problems.append('缺少实测或条件不符 '+str(error))
        for problem in problems:
            issue('stair-route-or-design',h,problem)
        out['verified']=not problems and h in native
        out['verifiedScope']='仅本层双跑梯已检查的业务字段、位置、方向和平台中心线。门扇动态净宽及整梯签发另核。'
    check_links(results,spec.get('floorOrigins') or {},issue)
    for extra in config.get('auxiliary',[]):
        try:
            a,b=[rows[k] for k in extra['wallPair']]
            if any(w['type']!='TDbWall' or abs(w['wallStart'][1]-w['wallEnd'][1])>.1 for w in (a,b)):
                raise ValueError('转折梯墙对不符')
            north,south=sorted((a,b),key=lambda w:w['wallStart'][1],reverse=True)
            clear=north['bounds'][0][1]-south['bounds'][1][1]
            need=sum(extra['landingsMM'])+config['parameters']['goingMM']*extra['referenceIntervals']
            results.append(dict(floor=extra['floor'],clearMM=clear,referenceMM=need,
                                shortfallMM=max(0,need-clear),verified=False,basis=extra['reason']))
            why='原参考方案净长 %.1f，需 %.1f。%s'%(clear,need,extra['reason'])
        except (IndexError,KeyError,ValueError) as exc:
            why=str(exc)
        issue('stair-auxiliary-unresolved',str(extra['floor']),why)
    return results
