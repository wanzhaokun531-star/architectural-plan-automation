"""Link source-bound generation events to independent checks. No CAD lifecycle here."""
from collections import Counter
import math
from plan_runtime_identity import read,digest


def write_facts(plan,changes,writer,receipt,updated,objects):
    def artifact(name):
        if name not in receipt['products']:
            return {}
        if digest(writer/name)!=receipt['products'][name]:
            raise ValueError('原生回执与文件不一致 '+name)
        return read(writer/name)

    exits={}
    for folder in (writer,updated):
        if folder and (folder/'isolation-final.json').is_file():
            path=folder/'isolation-final.json'
            x=read(path)
            exits[folder.name]=dict(sha256=digest(path),nativeQuit=x.get('nativeQuitConfirmed'),
                exitCode=x.get('workerExitCode'),forced=x.get('forcedTermination'),
                shows=x.get('workerUserDesktopShowEvents'),foreground=x.get('workerForegroundEvents'),
                userCadTouched=x.get('userCadTouched'))
    return dict(project=plan.get('project'),exits=exits,byKey={r['key']:changes.get(r['key']) for k in ('dimensions','axes')
                    for r in plan.get(k,[]) if r.get('key')},furniture=artifact('furniture.json'),
                coincidentLines=artifact('coincident-lines.json'),
                numbering=read(updated/'renumbered.json') if updated else {},
                requestedFrames=plan.get('frames',[]),requestedAxes=plan.get('lines',[]),
                requestedVents=[r['point'] for r in plan.get('kitchenBathHoles',[])
                                if r.get('code')=='PD1' and r.get('point')],
                requestedRooms={r['h']:r.get('name') for r in plan.get('rooms',[]) if r.get('h')},
                roomCenters={r['h']:r['center'] for r in plan.get('rooms',[]) if r.get('h') and r.get('center')},
                receiptSHA256=digest(writer/'receipt.json'))


def _room_readback(model,name,centre,index=None):
    # A native glyph run may end at a space or at a change of font.
    specs=[(name,centre)] if index is None else [(name[:-3],centre),(name[-3:],index)]
    hits=[];text=[]
    for word,pos in specs:
        found=[]
        for h,r in model.items():
            if (r.get('type')!='TDbText' or r.get('layer')!='A-房间名称' or
                r.get('visibleForPlot') is False or not r.get('bounds') or
                math.dist(pos[:2],[sum(v)*.5 for v in zip(*r['bounds'])][:2])>2):
                continue
            parts=[v for v in r.get('parts',[]) if v.get('kind')=='text']
            if not parts or not all(v.get('style')=='FY_HZ' and abs(v.get('width',0)-.7)<.001 and
                                    abs(v.get('height',0)-400)<.1 for v in parts):
                continue
            runs=[v.get('value','') for v in parts]
            s=(' ' if len(runs)>1 and runs==word.split(' ') else '').join(runs)
            if s==word:
                found.append((h,s))
        if len(found)!=1:
            return [],[]
        hits.append(found[0][0]);text.append(found[0][1])
    if index is not None and (hits[0]==hits[1] or not set(model[hits[0]].get('textGroups',())).intersection(
            model[hits[1]].get('textGroups',()))):
        return [],[]
    return hits,[''.join(text)]


def attach(rows,audit,generated,policy):
    """Use only the current job's receipts. A shared scope gives no blanket acceptance."""
    from plan_drawing_scope import dimension_matches,dimension_style_error,visible_extension_error,caption_span
    facts=generated.get('facts',{})
    links=facts.get('byKey',{})
    model=audit.model
    def emit(keys,scope,measured,errors,limit,*,receipt=False,objects=None):
        if not measured and not errors:
            return
        ids=sorted(set(str(h) for h in (objects if objects is not None else measured)))
        for key in keys.split():
            r=rows[key]
            if r['status'] in ('paused','retired'):
                continue
            event=dict(check=scope,objects=ids,errors=errors,limitation=limit,measurement=measured)
            r.setdefault('events',[]).append(event)
            if receipt and facts:
                event['receiptSHA256']=facts['receiptSHA256']
                r['generation']['linkedStage']=scope
                r['generation']['observedHandles']=ids
                r['generation']['writerEvidence']=facts['receiptSHA256']
            if ids and r['applicability']=='unknown':
                r['applicability']='observed'
            if not r['executed'] or r['status']=='unverified':
                r.update(executed=True,executionScope=scope,terminalCheck=dict(objects=ids,errors=errors),
                         status='partial',reason=limit)
            if errors:
                r.update(status='failed',reason=scope+' 检出差异。'+limit)
    # Bind actual handles, not just totals from the writer.
    dims={}; axes={}; groups={}
    for d in audit.b.get('dimensions',[]):
        h=links.get(d['key'])
        if not h:
            continue
        row=model.get(h,{})
        valid=row.get('type')=='TDbDimension2' and dimension_matches(row,d)
        style=dimension_style_error(row,d,groups) if valid else '缺少有效的整链'
        extension=visible_extension_error(row,d) if valid and d.get('visibleExtensionStartMM') is not None else None
        dims[h]=dict(key=d['key'],role=d.get('role'),side=d.get('side'),floor=d.get('floor'),
                     stationMatch=bool(valid),styleError=style,extensionError=extension,
                     actualValues=row.get('dimensionValues'),rootStyle=row.get('dimensionRootStyle'))
    for role,keys in [('total','D02'),('axes','D03'),('opening','D05')]:
        part={h:d for h,d in dims.items() if d['role']==role}
        emit(keys,'dimension-'+role,part,[h for h,d in part.items() if not d['stationMatch']],
             '按写入句柄复核该道测站，设计范围另核。',receipt=True)
    emit('D01 D08 D10 D11 D24 D30 Q03','chain-stations',dims,
         [h for h,d in dims.items() if not d['stationMatch'] or d['styleError']],
         '核测站和原生整链样式，未执行节点拖动试验。',receipt=True)
    ext={h:d for h,d in dims.items() if d['role'] in ('total','axes','opening')}
    emit('D09 A14','visible-witness',ext,[h for h,d in ext.items() if d['extensionError']],
         '按每个实测站核原生可见起笔，纸面另核。',receipt=True)
    text={h:dict(styles=r.get('dimensionStyles'),widths=r.get('dimensionWidths')) for h,r in audit.dims.items()}
    emit('Y10 N06','dimension-typeface',text,[h for h,t in text.items() if not t['styles'] or
         len(t['styles'])!=len(t['widths'] or []) or set(t['styles'])!={'_TCH_DIM'} or
         any(abs(x-.7)>.001 for x in t['widths'])],'逐段文字样式和宽度因子。')
    for a in audit.b.get('axes',[]):
        h=links.get(a['key'])
        if not h:
            continue
        root=model.get(h,{})
        parts=root.get('parts',[])
        circles=[p for p in parts if p['kind']=='circle' and math.dist(p['center'][:2],a['centre'][:2])<.1]
        axes[h]=dict(key=a['key'],number=a['number'],native=root.get('type')=='TDbAxisLabelSet',
                     circle=len(circles)==1 and abs(2*circles[0]['radius']-a.get('diameter',800))<.1,
                     numberMatched=any(p.get('value')==str(a['number']) for p in parts))
    emit('A02 A03 A07 A13 A28','axis-circles',axes,[h for h,a in axes.items() if not
         (a['circle'] and a['native'] and a['numberMatched'])],
         '核应有端、号码、位置及圈径。主次轴设计取舍另核。',receipt=True)
    lines={h:r['vertices'] for h,r in model.items() if r.get('layer')=='A-DOTE' and
           r['type']=='AcDbLine' and len(r.get('vertices',[]))==2}
    runs={}
    for i,job in enumerate(facts.get('requestedAxes',[])):
        if job.get('a') and job.get('b'):
            runs[str(i)]=[h for h,z in lines.items() if any(
                math.dist(job['a'][:2],p[:2])<.1 and math.dist(job['b'][:2],q[:2])<.1
                for p,q in (z,z[::-1]))]
    emit('A10 A11 A12 A16 A17','individual-axis-span',runs,[i for i,z in runs.items() if len(z)!=1],
         '核本单独立轴线实际两端、数量与原生类型。不能证明尚未识别的轴位均已补齐。',objects=lines)
    frames={h:r for h,r in audit.raw.items() if h not in audit.ref and r.get('layer','').lower()=='defpoints'}
    matches={}
    for i,box in enumerate(facts.get('requestedFrames',[])):
        if not isinstance(box,list) or len(box)!=4:
            continue
        matches[str(i)]=[h for h,r in frames.items() if r.get('closed') and r.get('layerACI')==8 and
                         r.get('visibleForPlot') is False and len(r.get('vertices',[]))==4 and
                         r.get('bounds') and all(abs(x-y)<.1 for x,y in zip(box,r['bounds'][0][:2]+r['bounds'][1][:2]))]
    emit('Y07 Y08','defpoints',matches,[k for k,v in matches.items() if len(v)!=1],
         '核冻结四框的位置、闭合、颜色与不可打印属性。线型另核。',objects=frames)
    holes={}; numbered=facts.get('numbering',{})
    for c in audit.b.get('captions',[]):
        h=c['handle']; obj=model.get(h,{})
        text=[p for p in obj.get('parts',[]) if p.get('value')==c.get('number') and p.get('kind')=='text']
        consistent=obj.get('openingLabel')==c.get('number') and (not numbered or numbered.get(h)==c['number'])
        item=holes[h]=dict(number=obj.get('openingLabel'),kind=c.get('kind'),matched=consistent,parallel=False)
        if len(text)!=1 or not c.get('endpoints'):
            continue
        try:
            t=text[0];a,b=caption_span(obj,c['endpoints'],t)
            item['parallel']=abs(math.sin(t['rotation']-math.atan2(b[1]-a[1],b[0]-a[0])))<.001
        except (ValueError,KeyError,IndexError):
            item['parallel']=False
    emit('O06 O07 Q04 TL02 NC04','native-caption',holes,[h for h,z in holes.items() if not z['matched']],
         '核采用号、逐樘写入回执和天正对象自身编号，外部资料来源另核。',receipt=bool(numbered))
    for kind,keys in [('door','L01 L04'),('window','L03')]:
        items={h:z for h,z in holes.items() if z['kind']==kind}
        emit(keys,'opening-span',items,[h for h,z in items.items() if not z['parallel']],
             '核原生洞口两端及文字方向，偏移与换侧许可另核。')
    ledger=audit.account.get('ledger',{})
    retired={h:z['type'] for h,z in ledger.items() if z.get('operation') in ('remove','retire','delete')}
    emit('G05 QA05','source-retirement',retired,[h for h in retired if h in audit.raw],
         '逐件核原件退出。是否应退出须结合本次授权。')
    rooms=facts.get('requestedRooms',{})
    labels={}
    pairs={r['h']:r for r in (getattr(audit,'b',{}).get('dailyDetails') or {}).get('rooms',()) if r.get('indexAt')}
    for h,name in rooms.items():
        repl=ledger.get(h,{}).get('replacements',[])
        if not audit.guard and h not in ledger and h in facts.get('roomCenters',{}):
            # The direct source path has no retirement ledger. Match the final native
            # text by the frozen placement, not by a same-name room on another floor.
            centre=facts['roomCenters'][h][:2]
            pair=pairs.get(h,{})
            repl,actual=_room_readback(model,name,centre,pair.get('indexAt'))
            if h in model or pair and (pair['name']!=name or pair['center'][:2]!=centre):
                repl,actual=[],[]
        else:
            actual=[t.get('value') for k in repl for t in model.get(k,{}).get('parts',[]) if t.get('kind')=='text']
        labels[h]=dict(expected=name,targets=repl,actual=actual)
    emit('N01 N04','room-text',labels,[h for h,d in labels.items() if d['expected'] not in d['actual']],
         '按房名替换清单核原生正文。独立位置合理性另核。')
    for key in ('NC08','NC11','NC15','NC17','QA04','Y09','NC20'):
        planned={h:e for h,e in audit.guard.get('details',{}).get('layers',{}).items()
                 if e['layer'] in ('A-家具','A-洁具、厨具')}
        bad=[]; furniture={}
        for h,e in planned.items():
            r=model.get(h,{})
            block=r.get('type')=='AcDbBlockReference'
            inh=r.get('inheritance') or {}
            issues=[x['detail'] for x in audit.account.get('issues',[]) if x.get('object')==h]
            if (r.get('layer')!=e['layer'] or r.get('layerACI')!=e['aci'] or r.get('aci')!=256 or issues or
                    block and (not inh.get('total') or inh.get('bad')!=0)):
                bad.append(h)
            furniture[h]=dict(target=e['layer'],actual=r.get('layer'),inheritance=inh,issues=issues,
                              dynamic=r.get('isDynamicBlock'),family=r.get('effectiveBlockName'))
        emit(key,'furniture-inheritance',furniture,bad,'核已确认原件、归层、继承和源图核账。未登记候选不推为已覆盖。')
    from wall_height_pipeline import wall_height_target
    walls={}
    for floor in (audit.b.get('wallHeights') or {}).get('floors',[]):
        for wall in floor.get('walls',[]):
            h=wall['handle']; r=audit.raw.get(h,{})
            target=audit.guard.get('wallHeights',{}).get(h,wall_height_target(floor,wall)[0])
            if target is not None and r.get('type')=='TDbWall':
                walls[h]=dict(actual=r.get('wallHeight'),expected=target,floor=floor.get('floor'))
    emit('B04','wall-readback',walls,[h for h,d in walls.items() if d['actual'] is None or
         abs(d['actual']-d['expected'])>.01],'逐墙核账，保留原逐墙专用流程及正式准入条件。')
    wet={}
    trials=[h for h in (audit.b.get('constructionDepth') or {}).get('kitchenBathHoles',())
            if h.get('trialSolidSegment') is True and h.get('trialReason') and h.get('code')=='PD1']
    for room in (audit.p0.get('bathroomTopology') or {}).get('rooms',[]):
        expected=room.get('expectedPlacements',[])
        actual=room.get('observedPD1',[])
        wet[room['id']]=dict(expected=expected,observed=actual,
            matched=len(actual)==1 and any(math.dist(actual[0]['point'],x['point'])<.5 for x in expected))
        host=room.get('measuredSolidHost')
        if host and not expected and len(actual)==1:
            linked=[t for t in trials if t.get('roomId')==room['id'] and t.get('wallHandle')==host
                    and t.get('doorHandle') in room['doors'] and str(t.get('floor'))==str(room['floor'])
                    and t.get('point') and math.dist(t['point'][:2],actual[0]['point'][:2])<.5]
            if len(linked)==1:
                wet[room['id']]['trialHost']=host
    emit('B11','PD1-room-host',wet,[k for k,z in wet.items() if not z['matched'] and not z.get('trialHost')],
         '仅核本室原图宿主、成图孔及引注。实墙试排不作设计采用。')
    if rows['B11']['status']=='partial' and any(z.get('trialHost') for z in wet.values()):
        rows['B11'].update(status='pending',reason='已按独立重开实测核回试排孔，排气位置和做法未确认。')
    plots={sheet['layout']:sheet for sheet in audit.sheets if sheet.get('layout')}
    if plots and audit.pdf:
        status=audit.print('P03')
        emit('A32 P02 P04','plotted-sheets',status['checks']['plots'],status['errors'],
             '核应有布局到实打文件的对应关系，各图幅构件完整性另核。')
    for key,kind in [('D18','dim_segment_text'),('L05','opening'),('N02','room_name'),('B10','leader')]:
        if not audit.pdf or not audit.ink.get('checkedLayouts'):
            continue
        hits=[hit for hit in audit.ink.get('collisions',[]) if kind in hit.get('pair',[])]
        emit(key,'printed-overlap-query',dict(layouts=audit.ink['checkedLayouts'],kind=kind),
             hits,'查询同版碰撞明细。没有命中不证明该用途已逐件覆盖。',objects=audit.ink['checkedLayouts'])
    if generated:
        emit('G02 G09 Q01 T07','source-binding',dict(source=generated['sourceSHA256'],
             master=generated['masterSHA256'],drawing=audit.sha),[],
             '检查源图、写入回执与成图关联，旧版回放保留版本差异。',objects=[audit.sha])
    exits=facts.get('exits',{})
    emit('Q09','owned-quit',exits,[k for k,e in exits.items() if not e['nativeQuit'] or
         e['exitCode']!=0 or e['forced'] is not False],'仅核本次生成、编号作业退出。终核宿主退出另记。')
    emit('T03','owned-desktop',exits,[k for k,e in exits.items() if e['userCadTouched'] is not False
         or e['shows']!=0 or e['foreground']!=0],'仅核本次写入、编号的自有宿主事件。')
    component=audit.p0.get('componentAudit') or {}
    if component.get('sourceCandidateHandles'):
        emit('NC09 NC10','component-inventory',component,component.get('missingCandidateHandles',[]),
             '按原图候选构件查处置覆盖。',objects=component['sourceCandidateHandles'])
    steps={}
    for i,step in enumerate((audit.b.get('constructionDepth') or {}).get('outdoorSteps',[])):
        if step.get('point') and step.get('endPoint') and step.get('risers')==1:
            steps[str(i)]=dict(location=step.get('location'),floor=step.get('floor'),
                treads=step.get('treadLines'),arrows=[h for h,x in model.items() if x['type']=='TDbSymbArrow'
                and len(x.get('grips',[]))>=2 and all(math.dist(x['grips'][j][:2],step[k][:2])<.1
                for j,k in enumerate(('point','endPoint')))])
    emit('C03 SE22','entrance-step',steps,[k for k,x in steps.items() if x['treads']!=0 or len(x['arrows'])!=1],
         '核已登记单级入口的踏面数及原生箭头两端，平台与室内高差另核。')
    if audit.account:
        emit('Q02 Q06 QA05','independent-inventory',dict(sources=len(ledger),created=len(audit.account.get('created',{}))),
             [e['object'] for e in audit.account.get('issues',[]) if e.get('object')],
             '绑定实际原图和成图重开后的逐件核账，文本及专业要求另核。',objects=ledger)
    corrections={h:x['attempts'] for h,x in generated.get('stairWrites',{}).items() if len(x.get('attempts',[]))>1}
    notices={x['handle']:x['precisionNotice'] for x in audit.depth.get('returnStairAudit',[]) if x.get('precisionNotice')}
    if notices:
        emit('P06 QA06','precision-followup',notices,[],
             '逐梯核两位踏高累计差与原生总高。仅保留符合条件的精度提示，通行及其他问题另核。')
    if corrections:
        emit('P06 QA06','repair-followup',corrections,
             [h for h,z in corrections.items() if h not in notices and not z[-1].get('matches')],
             '只复核本次原生楼梯返修。重开业务值见 SE11。')
    if audit.pdf and audit.account:
        emit('Q10','evidence-separation',dict(pdfCount=len(audit.pdf),sourceVerified=audit.account.get('verified'),
             publication=None),[],'保存实打和源图核账状态，正式签发交由独立准入流程。',objects=audit.pdf)
    from rule_operations import check_objects,action_summary
    check_objects(rows,audit,generated,emit)
    daily=getattr(audit,'depth',{}).get('dailyDetails',{})
    for items,key,scope,prefixes in ((daily.get('labels',[]),'N06','native-labels',('native-text','unconverted-note','non-native-room')),
                                     (daily.get('flights',[]),'SE01','native-flight-properties',('native-flight','line-stair'))):
        if items:
            faults=[v for v in audit.depth.get('issues',[]) if v['check'].startswith(prefixes)]
            emit(key,scope,items,faults,'原生写入、位置及独立读回，不替代工程设计核定。',objects=[h for item in items for h in item['matches']])
    from rule_stair_review import inspect_stairs
    inspect_stairs(rows,audit,generated,emit)
    for key,r in rows.items():
        r['ruleState']=policy['rules'][key]['state']
        if r['status']=='paused':
            continue
        if key in ('G07','G08','P08','P09','P10') and r['executed'] is None:
            r.update(status='not-applicable',executed=False,applicability='not-applicable',
                     reason='本次为 Skill 制图核验，插件命令、安装与 Git 发布未触发。')
        if r['executed'] is None:
            r['reason']='尚无本条专属执行回执。'+str(r.get('handler') or '待核触发条件')
        r['repairDecision']=('rechecked' if r['repairs'] else 'requires-resolution' if r['status'] in
                             ('failed','pending') else 'no-trigger-evidence')
    attempts=action_summary(rows,audit,emit)
    return dict(measuredRules=sum(bool(r.get('events')) for r in rows.values()),rooms=wet,
                repairActions=attempts)
