"""Storey-specific proof for existing native return stairs. No design inference."""
from collections import Counter, defaultdict
from math import dist, isclose
from shapely.geometry import LineString
from plan_runtime_identity import digest, read
from return_stairs import dimensions, enclosure, height_precision, midpoint
from rule_geometry import strokes

SCOPES = {
    'SE01': ('stair-expression','按梯位核原生类型、楼层表达、方向及平台衔接。未据此批准替换。'),
    'SE03': ('flight-calculation','按采用高差和重开墙面重新求解两跑，不以旧踏步数或参考间距设计。'),
    'SE07': ('stair-write-fields','核写入任务、公开面板和整梯业务读回，计算器的命令名不能代替实际回执。'),
    'SE10': ('stair-enclosure','核四面墙、梯段、井宽、平台和占用。辅助转折梯只核登记方案。'),
    'SE14': ('existing-native-stair','仅核批准原位编辑的既有整梯及读回，不推定单跑可编辑性或电梯验收。'),
    'SE16': ('stair-sheet-evidence','逐层关联独立重开、实际方向字和对应图幅，通行另列。'),
    'SE18': ('flight-orientation','按夹点、首跑、方向箭头及上下层平台端核验，未重复镜像。'),
    'SE19': ('rail-route','核门扇闭合边、全开间距、扫掠包络、扶手及平台通行线。无净宽依据不能确认通行。'),
    'SE23': ('stair-inventory','核应有清单、每跑参数和可见踏步。缺剖断、逐跑编辑或底标高基准时保留待核。')
}


def survey_objects(audit):
    folder=audit.path/'stair-reopen'
    if not (folder/'receipt.json').is_file():
        return {}
    receipt=read(folder/'receipt.json')
    if receipt.get('sourceSHA256')!=audit.sha or receipt.get('mode')!='survey':
        raise ValueError('楼梯重开未绑定同版终图')
    proofs=audit.runtime_inputs[2]
    proofs['stair-reopen/receipt.json']=digest(folder/'receipt.json')
    def bind(name):
        actual=digest(folder/name)
        if receipt['products'].get(name)!=actual:
            raise ValueError('楼梯重开凭据已变化 '+name)
        proofs['stair-reopen/'+name]=actual
        return actual
    bind('survey.json')
    data=read(folder/'survey.json')
    objects={}
    for x in data['objects']:
        if x['type']!='TDbRectStair':
            continue
        h=x['handle']
        if h in objects:
            raise ValueError('楼梯重开句柄重复 '+h)
        name='stair-controls-'+h+'.json'
        controls=[]
        if name in receipt['products']:
            bind(name)
            controls=read(folder/name)
        objects[h]=dict(x,fields=data.get('stairs',{}).get(h),module=receipt['workerSHA256'],
                        controls=controls,controlsSHA256=receipt['products'].get(name))
    for row in audit.depth.get('returnStairAudit',[]):
        native=row.get('native')
        h=row.get('handle')
        if native and h in objects:
            if (native.get('drawingSHA256')!=audit.sha or
                bind('list-'+h+'.txt')!=native.get('listingSHA256') or
                bind('list-precise-'+h+'.txt')!=native.get('preciseSHA256')):
                raise ValueError('楼梯业务读回指纹不符 '+h)
    return objects


def flight_lines(children,calc,bounds):
    """Measure within each native flight. A cut flight exposes only a prefix."""
    result=[]
    for child in children:
        if child['type']!='TDbLineStair' or not child.get('visibleForPlot',True):
            continue
        ys=set()
        xs=[]
        for _,_,a,b in strokes(child,'flight'):
            if abs(a[1]-b[1])<.01 and abs(a[0]-b[0])>.01:
                ys.add(round(a[1],3))
                xs.extend([a[0],b[0]])
        levels=sorted(ys)
        intervals=[b-a for a,b in zip(levels,levels[1:])]
        east=bool(xs and min(xs)+max(xs)>bounds[0][0]+bounds[1][0])
        first=east==((calc['hand']=='右')!=(calc['rotationDeg']==180))
        run=0 if first else 1
        cut=calc['expression']=='首层'
        count=calc['flightRisers'][run]
        ok=(bool(intervals) and all(abs(i-calc['goingMM'])<.1 for i in intervals)
            and abs(max(xs)-min(xs)-calc['widthMM'])<.1
            and (first and len(levels)<=count if cut else len(levels)==count))
        result.append(dict(run=run+1,levelsMM=levels,intervalsMM=intervals,cutView=cut,matched=ok))
    expected=[1] if calc['expression']=='首层' else [1,2]
    return result,sorted(x['run'] for x in result)==expected and all(x['matched'] for x in result)


def rail_routes(children,connections):
    rails=[c for c in children if c['type']=='TDbHandRail' and c.get('visibleForPlot',True)]
    lines=[(a,b) for rail in rails for _,_,a,b in strokes(rail,'rail')]
    paths=[]
    for door in connections:
        for trace in door.get('traces',[]):
            path=LineString(trace['points'])
            hits=[i for i,(a,b) in enumerate(lines) if path.intersects(LineString([a,b]))]
            paths.append(dict(door=door['door'],direction=trace['direction'],railSegments=hits,
                              obstacles=trace.get('obstacles'),swingLabelCaution=door.get('swingLabelCaution'),
                              dynamicClearanceVerified=door.get('dynamicClearanceVerified')))
    return dict(rails=len(rails),segments=lines,traces=paths)


def check_fields(calc,native,write):
    one,two=calc['flightRisers']
    wanted={'5030':one+two,'5107':one,'6034':two,'5028':calc['goingMM'],
            '6033':2*calc['widthMM']+calc['wellGapMM'],'5027':calc['widthMM'],'5051':calc['landingMM']}
    for key,label in [('5066','首层'),('5067','中间层'),('5068','顶层')]:
        wanted[key]=int(calc['expression']==label)
    wanted.update({'5076':int(calc['hand']=='左'),'5077':int(calc['hand']=='右')})
    def mismatches(fields,values):
        errors=[]
        for k,v in values.items():
            try:
                if not isclose(float(fields[k]),v,abs_tol=.001):
                    errors.append(k)
            except (TypeError,KeyError,ValueError):
                errors.append(k)
        return errors
    written=mismatches(write.get('fields'),dict(wanted,**{'5113':calc['riseMM'],'5029':calc['riserMM']}))
    actual=mismatches(native['fields'],wanted)
    precision=height_precision(native,calc['riseMM'],one,two)
    props=native['precise']
    actual+=mismatches(props,{'踏步宽':wanted['5028'],'平台宽':wanted['5051'],'梯间宽':wanted['6033'],
            '一跑梯段宽':wanted['5027'],'二跑梯段宽':wanted['5027']})
    for code,name,tolerance in [('5113','楼梯高',.001),('5029','踏步高',.005)]:
        if not isclose(float(native['fields'][code]),float(props[name]),abs_tol=tolerance):
            actual.append(code)
    for name,val in [('对象句柄',calc['id']),('对象类型','双跑楼梯'),('上楼位置',calc['hand']+'边'),
                     ('楼层标记',calc['expression'])]:
        if props.get(name)!=val:
            actual.append(name)
    return dict(writtenDifferences=written,reopenedDifferences=actual,precision=precision,
                first=one,second=two,readback=native['fields'],write=write.get('fields'))


def print_check(audit,st,h,labels):
    items=[x for x in audit.ink.get('stairDirectionAudit',[]) if x['handle']==h]
    layout=st.get('layout')
    ok=bool(audit.pdf and audit.ink.get('verified') and layout in audit.ink.get('checkedLayouts',[])
            and Counter(x['direction'] for x in items)==Counter(labels) and
            all(x['layout']==layout and x.get('view') and x.get('collisionIndices')==[] for x in items))
    return dict(layout=layout,directions=items,matched=ok)


def attempt_ok(attempt,proof):
    """Do not credit an earlier failed retry for a later success."""
    if attempt.get('cancelled') or attempt.get('missing') or not attempt.get('split'):
        return False
    if not proof:
        return None
    notice=proof['precision']['result']=='precision-notice'
    return bool(proof['targetVerified'] and (attempt.get('matches') or notice and attempt.get('precisionNotice'))
                and str(attempt.get('first'))==str(proof['first'])
                and str(attempt.get('second'))==str(proof['second'])
                and isclose(float(attempt.get('measured',-1)),float(proof['precision']['listTotal']),abs_tol=.001)
                and isclose(float(attempt.get('riser',-1)),float(proof['precision']['listRiser']),abs_tol=.001))


def source_stack_edits(audit):
    """Rebuild the source-policy job ledger from its immutable pre-generation inputs."""
    from pathlib import Path
    from source_requirements import verify_bundle
    from return_stairs import configure_stack,bind
    root=getattr(audit,'source_bundle',None)
    if not root or audit.guard or not audit.b.get('sourceExpectationsSHA256'):
        return {}
    root=Path(root)
    plan=read(root/'plan.json')
    if not verify_bundle(plan,audit.b,root,Path(__file__).resolve().parents[1]):
        return {}
    dec=read(root/'source-decisions.json')
    policy=dec.get('sourcePolicy') or {}
    if not policy.get('stairFit') or policy.get('sourceSHA256')!=audit.b['sourceSHA256']:
        return {}
    survey=read(audit.b['sourceSurvey'])
    rows={r['handle']:r for r in survey['objects']}
    stairs=[dict(handle=h,floor=int(f['floor'])) for f in dec['floors'] for h in f['stairs']]
    if not stairs or any(rows[t['handle']]['type']!='TDbRectStair' for t in stairs):
        return {}
    depth=dict(topFloorStairToRoof=policy['construction']['topFloorStairToRoof'],stairs=stairs)
    dec.update(constructionDepth=depth,rooms=[])
    configure_stack(depth,dec,rows,policy)
    predicted={}
    bind(predicted,dict(constructionDepth=depth),dec,survey)
    frozen=audit.b['constructionDepth']
    if (depth['returnStairDesign']!=frozen['returnStairDesign']
            or predicted['stairJobs']!=plan['stairJobs'] or len(stairs)!=len(predicted['stairJobs'])
            or {s['handle']:s['execution'] for s in stairs}!=
               {s['handle']:s['execution'] for s in frozen['stairs']}):
        return {}
    for file in ('source-decisions.json','source-expectations.json','plan.json','assembly-receipt.json'):
        audit.runtime_inputs[2][str(root/file)]=digest(root/file)
    return {j['handle']:j for j in predicted['stairJobs']}


def check_one(audit,st,x,survey,generated):
    from return_stairs import route_check
    h=st['handle']
    rec=st['execution']
    obj=audit.model[h]
    native=x['native']
    if (obj['type']!='TDbRectStair' or survey['type']!=obj['type'] or x['floor']!=st['floor']
            or survey['fields']!=native['fields'] or survey['grips']!=native['grips']):
        raise ValueError('整梯类型、所在层、面板或夹点读回不一致')
    box,hosts=enclosure(audit.model.values(),midpoint(obj['bounds']))
    calc=dimensions(rec,box)
    children=survey['geometry']['children']
    paths=[p['vertices'] for arrow in children if arrow['type']=='TDbSymbArrow' and arrow.get('visibleForPlot',True)
           for p in arrow.get('children',[]) if p['type']=='AcDbPolyline' and p.get('vertices')]
    faults=[]
    from rule_stair_geometry import leaf_set, landing_mouth, control_evidence
    # A bound opening may be measured before numbering. Never substitute a number.
    unnumbered=[]
    for door in rec['accessDoors']:
        opening=audit.model.get(door,{})
        if opening.get('openingLabel') or not leaf_set(opening):
            continue
        ends=[p[:2] for p in opening['grips'][1:3]]
        declarations=[c for c in audit.b.get('captions',[]) if c.get('handle')==door and c.get('kind')=='door']
        if len(declarations)==1 and len(declarations[0].get('endpoints',[]))==2 and any(
                all(dist(p,q[:2])<.1 for p,q in zip(order,declarations[0]['endpoints'])) for order in (ends,ends[::-1])):
            unnumbered.append(door)
    route=route_check(audit.model,obj,rec,box,calc,dict(native,arrows=paths),faults,geometric_doors=unnumbered)
    flights,geometry=flight_lines(children,calc,obj['bounds'])
    rails=rail_routes(children,route['connections'])
    from rule_stair_geometry import check_swing, flight_evidence
    check_swing(rails,route['connections'],audit.model)
    rails['unnumbered']=unnumbered
    rails['mouths']=landing_mouth(rails,route,obj['bounds'],calc['widthMM'],route['connections'],audit.model)
    write=generated.get('stairWrites',{}).get(h,{})
    proof=check_fields(calc,native,write)
    writer=audit.runtime_inputs[0]
    job={}
    if writer and write:
        path=writer/('stair-write-'+h+'.json')
        if digest(path)!=write['proof'] or read(writer/'receipt.json')['products'][path.name]!=write['proof']:
            raise ValueError('原生写入凭据不符')
        job=read(path)
        if job['fields']!=write['fields'] or job['attempts']!=write['attempts']:
            raise ValueError('逐梯写入字段或返修历史不符')
        audit.runtime_inputs[2][str(path)]=write['proof']
    expected=dict(handle=h,floor=rec['expression'].replace('中间层','中层'),hand=rec['hand']+'边',
        rise=calc['riseMM'],going=calc['goingMM'],first=proof['first'],second=proof['second'],
        well=2*calc['widthMM']+calc['wellGapMM'],flight=calc['widthMM'],landing=calc['landingMM'],
        stairTarget=rec['target'],accessNorth=rec['accessNorth'])
    fixed=rec['calculation']==calc and calc==x['dimensions'] and rec['levelsMM']==x['levels']['adoptedMM']
    walls=hosts==rec['walls'] and box==rec['enclosure']
    bounds=all(dist(p[:2],q[:2])<.5 for p,q in zip(obj['bounds'],rec['target']))
    labels=st['expectedDirections']
    directions=(Counter(z['label'] for z in route['arrows'])==Counter(labels)
        and route['accessNorth']==rec['accessNorth'] and not [f for f in faults if '方向' in f or '箭头' in f])
    valid=(not proof['reopenedDifferences'] and proof['precision']['result']!='business-mismatch')
    authorized=any(r.get('handle')==h and r.get('approved') is True and r.get('operation')=='modify'
        and r.get('expected',{}).get('bounds')==rec['target'] for r in audit.guard.get('changes',[]))
    edited=(audit.account.get('ledger',{}).get(h,{}).get('operation')=='modify' and authorized)
    if not audit.guard and audit.b.get('sourceExpectationsSHA256') and write:
        if not hasattr(audit,'stackLedger'):
            audit.stackLedger=source_stack_edits(audit)
        edited=audit.stackLedger.get(h)==expected and job.get('job')==expected
        proof['sourceStackJobMatched']=edited
    placement=(walls and bounds and not any('平台' in msg or '起步端' in msg for msg in faults))
    proof.update(jobMatched=job.get('job')==expected,writeSHA256=write.get('proof'),command=job.get('command'),
        targetClass=job.get('targetClass'),targetVerified=bool(valid and fixed and placement and directions
        and geometry and edited and job.get('job')==expected and not proof['writtenDifferences']))
    steps=write.get('attempts',[])
    proof['lastAttemptOK']=attempt_ok(steps[-1],proof) if steps else None
    proof['lastAttempt']=steps[-1] if steps else None
    printout=print_check(audit,st,h,labels)
    link=x.get('linkToNext')
    concerns=[msg for msg in [rec.get('linkPending'),*faults] if msg]
    if rec['expression']!='顶层' and (not link or not link.get('sameEnd') or
            abs(link.get('arrowStartDeltaYMM',0))>.5):
        concerns.append('相邻层平台端未核齐')
    evidence=dict(SE01=dict(expression=calc['expression'],directions=labels,link=link),
        SE03=dict(calculation=calc,adopted=rec['levelsMM'],verified=fixed,precision=proof['precision']),
        SE07=proof,SE10=dict(walls=hosts,faces=box,frontMM=route['frontDepthMM'],target=rec['target'],
            actual=obj['bounds'],matched=placement,usedRunMM=calc['usedRunMM']),
        SE14=dict(approvedEdit=edited,actualClass=obj['type'],nativeFields=valid,geometry=geometry,flightLines=flights),
        SE16=dict(sheet=printout,drawingSHA256=audit.sha,surveyModule=survey['module'],walls=hosts,
            expression=calc['expression'],bounds=obj['bounds'],arrows=route['arrows']),
        SE18=dict(sourceNorth=rec['sourceNorth'],adoptedNorth=rec['accessNorth'],actualNorth=route['accessNorth'],
            arrows=route['arrows'],link=link),SE19=rails,SE23=dict(flights=flights,matched=geometry,
            nativeBaseMM=x['levels']['nativeBaseMM'],adopted=rec['levelsMM'],singleFlightEditVerified=None))
    detail=flight_evidence(audit,st,rec,children,native,flights,proof)
    control_evidence(survey.get('controls',[]),detail['runs'])
    evidence['SE23'].update(detail,controlsSHA256=survey.get('controlsSHA256'))
    issues=defaultdict(list)
    if unnumbered:
        for key in ('SE01','SE16','SE18','SE19','SE23'):
            issues[key].append('仅核冻结洞口及实际门扇，通行门未读回编号 '+','.join(unnumbered))
    if any(m['railCrossesCenter'] for m in rails['mouths']):
        issues['SE19'].append('扶手穿过梯段入口中心，核原生连接段')
    if not all(run['controlEnabled'] and run['countMatched'] for run in detail['runs']):
        issues['SE23'].append('缺逐跑步数控件或控件值不一致')
    for k in ('SE01','SE16','SE18','SE23'):
        issues[k].extend(concerns)
    if not proof.get('command') or not proof.get('targetClass'):
        issues['SE07'].append('历史写入未逐梯记录实际命令名和目标类')
    if not write:
        issues['SE07'].append('无写入回执')
    if not edited:
        issues['SE14'].append('原件修改范围或核账未核实')
    if not printout['matched']:
        issues['SE16'].append('未核回同版各方向字及图幅')
    if (not rails['segments'] or not rails['traces'] or
            Counter((t['door'],t['direction']) for t in rails['traces'])!=
            Counter((d,label) for d in rec['accessDoors'] for label in labels)):
        issues['SE19'].append('扶手线或通行门路径未核实')
    if any(t['railSegments'] or t['obstacles'] for t in rails['traces']):
        issues['SE19'].append('通行中心线与构件相交，需核实构造')
    if any(t['dynamicClearanceVerified'] is not True for t in rails['traces']):
        issues['SE19'].append('门扇开启净宽及连接段未核实')
    for door,check in rails['doors'].items():
        if check.get('railSweepHits'):
            issues['SE19'].append(door+' 门扇扫掠包络碰扶手，核实际连接段')
        if not check.get('leafCount') or 'openLeafGapMM' not in check:
            issues['SE19'].append(door+' '+check['reason'])
    for trace in rails['traces']:
        if trace.get('openLeafHitsPath'):
            issues['SE19'].append(trace['door']+' 全开扇与'+trace['direction']+'行检查线相交，核实际净宽')
    if not detail['levelPairMatched']:
        issues['SE23'].append('未唯一核回对应图幅的起止标高')
    if detail['cutTraceVerified'] is False:
        issues['SE23'].append('首层缺与夹点相连的实际剖断折线')
    if not detail['command'] or not detail['targetClass']:
        issues['SE23'].append('缺同版实际命令和对象类')
    if not detail['baseReferenceVerified'] or not all(r['editVerified'] for r in detail['runs']):
        issues['SE23'].append('缺逐跑编辑及底标高基准独立证据')
    errors={}
    if not fixed or not valid:
        errors.update(dict.fromkeys(['SE03','SE07','SE14','SE23'],'计算或重开业务参数不符'))
    if not directions:
        errors.update(dict.fromkeys(['SE01','SE18','SE23'],'方向或箭头位置不符'))
    if not placement:
        errors.update(dict.fromkeys(['SE10','SE23'],'梯间、边界或平台不符'))
    if not geometry:
        errors.update(dict.fromkeys(['SE14','SE23'],'可见跑段间距或梯宽不符'))
    if write and (proof['writtenDifferences'] or not proof['jobMatched'] or
            job.get('command','TObjEdit')!='TObjEdit' or job.get('targetClass','TDbRectStair')!='TDbRectStair'
            or not steps or steps[-1].get('cancelled') or steps[-1].get('missing')):
        errors['SE07']='写入目标、字段或末次回执不符'
    if steps and (len(steps)>3 or any(t.get('matches') or t.get('precisionNotice') for t in steps[:-1]) or any(t.get('attempt')!=i or t.get('method')!=method
            for i,(t,method) in enumerate(zip(steps,('apply','restore-total','restore-riser'))))
            or not proof['lastAttemptOK']):
        errors['SE07']='返修顺序、末次操作与独立重开目标不一致'
    return evidence,issues,errors


def inspect_stairs(rows,audit,generated,emit):
    depth=audit.b.get('constructionDepth') or {}
    config=depth.get('returnStairDesign')
    if not config:
        return
    raw=audit.depth.get('returnStairAudit',[])
    records=defaultdict(list)
    planned=defaultdict(list)
    for x in raw:
        if x.get('handle'):
            records[x['handle']].append(x)
    for x in depth.get('stairs',[]):
        if x.get('execution'):
            planned[x['handle']].append(x)
    expected=Counter(s['handle'] for s in config['storeys'])
    survey=survey_objects(audit)
    buckets={k:{} for k in SCOPES}
    retries={}
    extra={h for h,t in audit.model.items() if t.get('type')=='TDbRectStair'}
    for h in sorted(set(expected)|set(planned)|set(records)|set(survey)|extra):
        try:
            if expected[h]!=1 or len(planned[h])!=1 or len(records[h])!=1:
                raise ValueError('应有、计算或重开清单重复或缺项')
            st=planned[h][0]
            original=next(x for x in config['storeys'] if x['handle']==h)
            if any(st['execution'].get(k)!=v for k,v in original.items()) or st['execution']['parameters']!=config['parameters']:
                raise ValueError('冻结梯位与计算输入不一致')
            data,issues,errors=check_one(audit,st,records[h][0],survey[h],generated)
            retries[h]=data['SE07']
            for k,group in buckets.items():
                group[h]=dict(floor=st['floor'],measurement=data[k],pending=issues[k],error=errors.get(k))
        except (ValueError,KeyError,IndexError,TypeError,ZeroDivisionError) as exc:
            for k,group in buckets.items():
                group[h]=dict(pending=['缺少同版楼梯证据 '+str(exc)],error=None)
            buckets['SE23'][h]['error']='应有楼梯未完整核回 '+str(exc)
    for extra in config.get('auxiliary',[]):
        token=str(extra['floor'])+'层辅助梯 '+('/'.join(extra['wallPair']))
        a,b=[audit.model.get(h,{}) for h in extra['wallPair']]
        clear=None
        if all(x.get('type')=='TDbWall' and x.get('bounds') and
                abs(x['wallStart'][1]-x['wallEnd'][1])<.1 for x in (a,b)):
            south,north=sorted((a,b),key=lambda x:x['bounds'][0][1])
            clear=north['bounds'][0][1]-south['bounds'][1][1]
        need=sum(extra['landingsMM'])+config['parameters']['goingMM']*extra['referenceIntervals']
        for k in ('SE01','SE03','SE10','SE16','SE23'):
            buckets[k][token]=dict(floor=extra['floor'],pending=[extra['reason']],error=None,
                measurement=dict(wallPair=extra['wallPair'],clearMM=clear,referenceMM=need,
                                 shortfallMM=None if clear is None else max(0,need-clear)))
    for h,item in buckets['SE18'].items():
        m=item.get('measurement',{})
        link=m.get('link') or {}
        if not link:
            continue
        upper=buckets['SE18'].get(link.get('handle'),{})
        if (not upper or upper.get('floor')!=item['floor']+1 or not upper.get('measurement')
                or m['actualNorth']!=upper['measurement']['actualNorth']):
            for key in ('SE01','SE16','SE18','SE23'):
                buckets[key][h]['pending'].append('相邻梯位缺失或上下行异端')
    for row in rows.values():
        for step in row.get('repairs',[]):
            if step.get('origin')=='automatic-native':
                h=step['objects'][0]
                step['stairTarget']=retries.get(h)
                step['targetVerified']=attempt_ok(step['attempt'],retries.get(h))
                if buckets['SE07'].get(h,{}).get('error'):
                    step['targetVerified']=False
                if (step.get('stairTarget') or {}).get('lastAttempt')==step['attempt']:
                    row['repairState']='automatic-rechecked' if step['targetVerified'] else 'automatic-unresolved'
    for k,group in buckets.items():
        if not group or rows[k]['status'] in ('paused','retired'):
            continue
        name,reason=SCOPES[k]
        failed=[h for h,r in group.items() if r['error']]
        pending=[h for h,r in group.items() if r['error'] or r['pending']]
        emit(k,name,group,failed,reason)
        rows[k].update(executed=True,executionScope=name,applicability='observed',
            terminalCheck=dict(objects=list(group),affected=pending,errors=failed),
            reviewObjects=pending,status='failed' if failed else 'pending' if pending else 'partial',
            reason=reason+(' 逐梯差异见明细。' if pending else ''))
