"""Source-bound residential intake for the normal assembler. Only declarative project facts here."""
from copy import deepcopy
import math
from pathlib import Path
from plan_runtime_identity import digest


def center(row):
    a,b=row['bounds']
    return [(a[i]+b[i])/2 for i in (0,1)]


def resolve(dec, summary, rows, by_floor, draft, source_sha):
    if 'sourcePolicy' not in dec:
        return dec
    if set(dec)-{'sourcePolicy','project','floors','pendingDecisions'}:
        raise ValueError('原图推导模式不允许外加绘图计划或复核覆盖')
    data=deepcopy(dec)
    policy=data.pop('sourcePolicy')
    if set(policy['sheetFormat']) - {'titleAt','bottomStripBox','bottomStripOrientation',
                                    'bottomStripExtraNote','bottomStripReplacements'}:
        raise ValueError('图框参数夹带未定义覆盖项')
    if set(policy['construction']) - {'topFloorStairToRoof','roofSuOverlay','noDrainageBasis',
                                     'bottomStrip','waterHeaters','outdoorSteps','drainageZones'}:
        raise ValueError('深化参数夹带未定义覆盖项')
    data['autoSourceRoomLabels']=True
    if policy['sourceSHA256']!=source_sha:
        raise ValueError('项目决定未绑定本次原图')
    by={r['handle']:r for r in rows}
    floors={int(f['floor']):f for f in data['floors']}
    owner={r['handle']:int(i) for i,items in by_floor.items() for r in items}
    def point(i,xy):
        return [a+b for a,b in zip(floors[int(i)]['origin'],xy,strict=True)]
    def member(h,typ,i):
        if by[h]['type']!=typ or owner.get(h)!=i:
            raise ValueError('原图对象类别或楼层不符 '+h)
        return by[h]
    data['semanticObjects']=policy.get('objects',{})
    rooms=[]
    for r in rows:
        h=r['handle']
        if h not in owner or r['type'] not in ('AcDbText','AcDbMText') or r['layer'] not in policy['roomLayers']:
            continue
        name=r['geometry'].get('value','').strip()
        if name and name not in ('上','下'):
            rooms.append(dict(h=h,name=name,floor=owner[h],center=center(r)))
    if not rooms:
        raise ValueError('房名识别为空')
    exterior=deepcopy(policy.get('confirmedExteriorDoors',{}))
    finishes=policy.get('confirmedFinishes')
    if finishes and policy.get('provisionalOffsets'):
        raise ValueError('已确认完成面与暂定高差不能同时采用')
    if finishes or exterior:
        for note in [*exterior.values(),*([finishes] if finishes else [])]:
            if (not isinstance(note,dict) or set(note)!={'recordFile','recordSHA256','quote'}
                    or not Path(note['recordFile']).is_absolute()):
                raise ValueError('确认项只接收原文及已冻结记录引用')
        data['confirmationRecords']=[{k:note[k] for k in ('recordFile','recordSHA256')}
            for note in [*exterior.values(),finishes] if note]
    caps=[]; doors={};entry=[]
    for row in summary['blankOpenings']:
        h=row['handle'];i=owner[h]
        kind=policy['doorUse'].get(h,'ordinary')
        if row['kind']=='窗':
            prefix='LC'
        else:
            prefix,role,note={'entry':('FMD','security','入户防盗门'),
                 'externalSlider':('LM','sliding','阳台或露台外推拉门'),
                 'slider':('M','sliding','室内推拉门'),
                 'ordinary':('M','ordinary','室内普通平开门')}[kind]
            doors[h]=dict(type=role,basis='source-dwg',source=f"{data['project']} {i}层 {h} 原图门扇与空间用途 {note}")
        number=prefix+''.join(f"{round(row[k]/100):02}" for k in ('widthMM','heightMM'))
        if h in exterior:
            import json
            from p0_evidence_verifier import ordinary_exterior_numbers
            note=exterior.pop(h)
            path=Path(note['recordFile'])
            if (kind!='ordinary' or h not in doors or not path.is_absolute()
                    or digest(path)!=note['recordSHA256']
                    or json.loads(path.read_text('utf-8-sig'))!=dict(sourceSHA256=source_sha,
                        floor=i,handle=h,adoptedNumber=number,quote=note['quote'])):
                raise ValueError('外门采用记录与源门、楼层或洞口编号不符 '+h)
            doors[h]=dict(type='ordinary',basis='user-confirmed',source=note['quote'],
                          adoptedNumber=number,**note)
            check=dict(openings=dict(doors={h:doors[h]}),_evidenceDirectory=str(path.parent))
            if ordinary_exterior_numbers(check)!={h:number}:
                raise ValueError('外门原文未逐樘采用当前门号 '+h)
        caps.append(dict(view=floors[i]['view'],handle=h,number=number,needsConfirmation=False))
        if prefix=='FMD':
            entry.append(dict(handle=h,floor=i,number=number))
    if exterior or not set(policy['doorUse'])<=set(doors):
        raise ValueError('采用门未找到原图空号对象')
    columns=[]
    for h in policy['columnOutlines']:
        i=owner[h];r=member(h,'AcDbPolyline',i)
        if h not in {x['handle'] for x in summary['columnOutlineCandidates']}:
            raise ValueError('无已测柱轮廓 '+h)
        a,b=r['bounds']
        columns.append(dict(handle=h,center=center(r),width=b[0]-a[0],deep=b[1]-a[1],
             height=floors[i]['heightMM'],elevation=0,rotation=0,hatchLayer='A-柱子填充',retireSource=True))
    if policy.get('porchColumnSections'):
        data['confirmedComponents']=dict(columns=[
            dict(sourceHandle=c['handle'],disposition='convert_to_native',center=c['center'],
                 widthMM=c['width'],depthMM=c['deep'],floor=owner[c['handle']],
                 basis=f"本项目室外柱轮廓 {c['handle']}，取源闭合轮廓实测截面，转天正矩形柱")
            for c in columns])
    depth=deepcopy(policy['construction'])
    depth['floorOrigins']={str(i):f['origin'] for i,f in floors.items()}
    sheets=[];stairs=[];datums=[]
    frame=Path(policy['frameFile'])
    if digest(frame)!=policy['frameSHA256']:
        raise ValueError('项目图框指纹不符')
    from plan_source_graphics import _text
    from decimal import Decimal
    import re
    areas=[]
    widths={r.get('wallTotalWidth') for r in rows if r.get('type')=='TDbWall' and r.get('handle') in owner}
    for i,f in floors.items():
        title=_text(member(f['title'],'TDbDrawingName',i))
        area=_text(member(f['area'],'TDbText',i))
        htext=_text(member(f['heightSource'],'TDbText',i))
        if str(f['heightMM']) not in htext or '层高' not in htext:
            raise ValueError('源层高不符 '+htext)
        val=Decimal(re.search(r'本层建筑面积[：:]\s*([0-9.]+)',area)[1])
        areas.append(val)
        attrs={'图名值':title,'图纸名称':title,'图号值':f['layout'],'工程名称':data['project'],
               '工程名称值':data['project'],'日期值':policy['date'],'比例值':'1:100','项目编号值':'待核'}
        sheets.append(dict(layout=f['layout'],paperSize='A3',titleblockDwg=str(frame),
                  replaceDefaultBorder=True,titleblockAttributes=attrs,drawingTitle=title,
                  titleblockTitle=title,areaTexts=[f'本层建筑面积：{val:.2f}㎡'],
                  titleSourceHandle=f['title'],areaSourceHandle=f['area'],titleModelUnitsPerPaperMM=100,
                  modelOrigin=point(i,policy['sheetOrigin']),mirrorToModelSpace=True,**policy['sheetFormat']))
        sheet=sheets[-1]
        sheet['insertTitleGroup']=True
        # Only an unambiguous project width can drive the two green note fields.
        if widths=={200} or widths=={240}:
            wall=int(next(iter(widths)))
            sheet['wallNoteMM']=wall
            sheet['jambNoteMM']=wall//2
            changes=dict(sheet.get('bottomStripReplacements') or {})
            changes.update({'240':str(wall),'120':str(wall//2)})
            sheet['bottomStripReplacements']=changes
        for h in f['stairs']:
            stair=member(h,'TDbRectStair',i)
            directions=(['上'] if i<max(floors) or depth.get('topFloorStairToRoof') else [])+(['下'] if i>min(floors) else [])
            stairs.append(dict(floor=i,handle=h,expectedDirections=directions,bounds=[x[:2] for x in stair['bounds']]))
        base=sum(x['heightMM'] for k,x in floors.items() if k<i)
        for name,delta,anchor in f['levels']:
            value=(base+delta)/1000
            datums.append(dict(floor=i,sourceSHA256=source_sha,
                    heightRefs=[floors[n]['heightSource'] for n in range(1,i+1)],offsetMM=delta,value='+0.000' if value==0 else f'{value:.3f}',
                    location=name,point=point(i,anchor),basis='derived',
                    reference="原图层高累计，首层室内为零点，室外及附属部位高差暂定"))
            if finishes and not name.endswith('室内'):
                from p0_datums import _confirmed_finish
                datums[-1].update(basis='user-confirmed',finishSchedule=True,**finishes,
                    reference='项目完成面确认原文及原图逐层层高')
                if not _confirmed_finish(datums[-1],source_sha):
                    raise ValueError('完成面确认不覆盖此测点或取值不符 '+name)
            elif name.endswith('室内') and not delta:
                datums[-1]['reference']='原图层高累计，首层室内为零点'
            elif delta and policy.get('provisionalOffsets'):
                note=policy['provisionalOffsets']
                datums[-1].update(basis='provisional-offset',quote=note['quote'],
                    recordFile=note['recordFile'],recordSHA256=note['recordSHA256'],
                    reference='核对稿暂定高差，层高累计复算，保留设计待核')
    sheets[0]['areaTexts'].append(f'总建筑面积：{sum(areas):.2f}㎡')
    # The ownership of ancillary platforms cannot be established from a room list.
    # Only replace the exact source-area field of this project's own drawing frame.
    for sheet in sheets:
        sheet['titleblockAttributes'][f'各层建筑面积合计   {sum(areas):.2f}㎡']=f'原图合计 {sum(areas):.2f}㎡（待核）'
    depth.update(titleAndArea=dict(sheets=sheets),stairs=stairs)
    if policy.get('stairFit'):
        from return_stairs import configure_stack
        configure_stack(depth,data,by,policy)
    regions=[];holes=[]
    for region in policy['wetRooms']:
        i=region['floor'];hosts=region['walls'];expect={};hostmap={}
        x,y,u,v=region['bounds']
        walls=[]
        for h in hosts:
            obj=by[h]
            if obj['type']=='TDbWall':
                member(h,'TDbWall',i)
                walls.append(h)
            else:
                px,py=center(obj)
                ox,oy=floors[i]['origin']
                if (owner.get(h)!=i or not (x<=px-ox<=u and y<=py-oy<=v)
                        or obj['type'] not in ('AcDbBlockReference','AcDbText')):
                    raise ValueError('区域设备或房名与源图不符 '+region['id']+' '+h)
        for code,wall,loc in region['holes']:
            r=member(wall,'TDbWall',i)
            vert=abs(r['wallStart'][0]-r['wallEnd'][0])<.1
            expect[code]=expect.get(code,0)+1;hostmap.setdefault(code,[]).append(wall)
            item=dict(floor=i,room=region['name'],wallHandle=wall,code=code,
                      point=point(i,loc),rotation=math.pi/2 if vert else 0)
            if region['kind']=='kitchen':
                item['kitchenId']=region['id']
            holes.append(item)
        regions.append(dict(id=region['id'],floor=i,kind=region['kind'],
                 polygon=[point(i,p) for p in ((x,y),(u,y),(u,v),(x,v))],
                 sourceHandles=walls,roomEvidenceHandles=[h for h in hosts if h not in walls],basis=region['name']+'原图房名、外墙和设备边界',
                 expected=expect,hostWallsByCode=hostmap))
    depth['kitchenBathHoles']=holes
    for key in ('outdoorSteps','waterHeaters','drainageZones'):
        for r in depth.get(key,[]):
            for field in ('point','endPoint','center','arrowStart','arrowEnd'):
                if field in r:
                    r[field]=point(r['floor'],r[field])
            if 'bounds' in r:
                r['bounds']=[point(r['floor'],p) for p in r['bounds']]
    for step in depth.get("outdoorSteps",[]):
        if 'treadOutline' in step:
            tread=member(step['treadOutline'],'AcDbPolyline',step['floor'])
            floor=step['floor']
            landing=member(step['landingOutline'],'AcDbPolyline',floor)
            a,b=tread['bounds'];c,d=landing['bounds']
            if (max(abs(c[0]-a[0]),abs(d[0]-b[0]),abs(c[1]-b[1]))>.05
                    or abs(b[0]-a[0]-step['widthMM'])>.05 or abs(d[1]-c[1]-step['landingDepthMM'])>.05
                    or abs(b[1]-a[1]-(step['risers']-1)*step['treadWidthMM'])>.05):
                raise ValueError('平台和踏面轮廓未闭合或尺寸不符')
            x=(a[0]+b[0])/2
            step.update(point=[x,a[1]],endPoint=[x,(d[1]+a[1])/2])
    pipes=[]
    for i in floors:
        for name,coord in policy['pipeTrial'].items():
            pos=point(i,coord)
            sign=-1 if coord[0]<policy['entranceCenterX'] else 1
            pipes.append(dict(tag=name,floor=i,point=pos,labelNormal=[sign,0]))
    depth['rainwaterPipes']=pipes
    ac=deepcopy(draft['indoorAC'])
    ac.update(frontNormal=policy['frontNormal'],entranceEvidence=policy['entranceEvidence'],
              kdTextHeight=250,mmPerUnit=1,useSection2NativeSymbols=True,pipeMode="physical_pipe_required",furnitureReviewRequired=True,
              porchForbiddenZones=[[point(1,p) for p in policy['entranceZone']]])
    for room in rooms:
        if room['name'] in policy['additionalACRooms'] and not any(
                room['h']==x['handle'] for system in ac['systems'] for x in system['rooms']):
            ac['systems'].append(dict(rooms=[dict(name=room['name'],handle=room['h'],point=room['center'])],
                                    target=room['center'],kind='挂',recommendedKD='KD1',noBlow=[],candidates=[]))
    trials=deepcopy(policy.get('frontTrials',[]))
    if trials:
        # No inferred facade permission. Bind an explicit, drawing-specific
        # trial to the room, host, window jamb and protected seat references.
        seen=set()
        for trial in trials:
            h,i=trial['handle'],trial['floor']
            matches=[s for s in ac['systems'] if len(s['rooms'])==1 and s['rooms'][0]['handle']==h]
            if (h in seen or len(matches)!=1 or trial.get('scope')!='candidate'
                    or trial.get('rootSourceSHA256')!=source_sha or trial.get('approved') is not True
                    or not trial.get('evidence') or not trial.get('seatHandles')
                    or not any(r.get('object')=='设备' and '试排' in r.get('question','')
                               for r in data.get('pendingDecisions',[]))):
                raise ValueError('正面机位须逐间绑定试排依据并保留设备待核')
            seen.add(h)
            system=matches[0]
            room=member(h,'AcDbText',i)
            wall=member(trial['wall'],'TDbWall',i)
            opening=member(trial['window'],'TDbOpening',i)
            if (room['geometry']['value'].strip()!=trial['name'] or trial['kind']!=system['kind']
                    or trial['kind']!='柜' or system['recommendedKD']!='KD2'
                    or trial['end'] not in ('min','max') or opening['grips'][0][2]<=0
                    or not any(c['handle']==trial['window'] and c['number'].startswith('LC') for c in caps)
                    or any(abs(pt[axis]-wall['wallStart'][axis])>.05
                           for axis in range(2) if abs(wall['wallStart'][axis]-wall['wallEnd'][axis])<.05
                           for pt in opening['grips'][1:3])):
                raise ValueError('正面试排的房间、柜机或外墙窗不符')
            for seat in trial['seatHandles']:
                obj=member(seat,'AcDbBlockReference',i)
                a,b=obj['bounds']
                system.setdefault('noBlow',[]).append([a[:2],[b[0],a[1]],b[:2],[a[0],b[1]]])
            system['installationNotes']=trial['evidence']
        data['frontTrials']=trials
    compact=dict(policy.get('compactWallUnits',{}))
    for system in ac['systems']:
        if len(system['rooms'])==1 and system['rooms'][0]['handle'] in compact:
            room=system['rooms'][0]
            opt=compact.pop(room['handle'])
            if (system['kind']!='挂' or not opt.get('basis') or not opt.get('seatHandles')
                    or not ac['useSection2NativeSymbols']):
                raise ValueError('紧凑机型缺少房间、尺寸或固定座位依据')
            system['compactWallUnit']=opt
            system['installationNotes']=opt['basis']
            for seat in opt['seatHandles']:
                obj=member(seat,'AcDbBlockReference',owner[room['handle']])
                a,b=obj['bounds']
                system.setdefault('noBlow',[]).append([a[:2],[b[0],a[1]],b[:2],[a[0],b[1]]])
        for room in system['rooms']:
            room['floor']=owner[room['handle']]
        system['furnitureReview']='初选需独立重开核实实际柜体、门扇与送风方向，未作通过判定'
    if compact:
        raise ValueError('紧凑挂机未匹配房间 '+str(list(compact)))
    depth['pendingItems']=[dict(code=p['object'],reason=p['question']) for p in data['pendingDecisions']]
    data.update(layouts=[x['layout'] for x in sheets],constructionDepth=depth,rooms=rooms,
                indoorAC=ac,openings=dict(doors=doors,captions=caps,entryDoorFMD=entry),
                datums=datums,columnReplacements=columns,holeRegions=regions)
    return data
