"""Object-bound, deterministic plan actions. No session management or publication."""
from collections import Counter
from plan_detail_checks import same_geometry
import math
import re

FURNITURE = {'A-家具','A-洁具、厨具'}
TEXT = {'AcDbText','AcDbMText','TDbText','AcDbAttribute','AcDbAttributeDefinition'}
PROTECTED = TEXT | {'TDbWall','TDbColumn','TDbOpening','TDbCornerWin','TDbAxisLabelSet',
    'TDbSymbElevation','TDbRectStair','TDbMultiStair','TDbDrawingName','AcDbWipeout'}


def incompatible(kind):
    return kind in PROTECTED or 'Dimension' in kind


def stage_actions(plan,basis,source):
    """Apply NC13 in the frozen derivative only. Never edit the decision document."""
    retained=[]
    held={}
    for item in plan.get('layers',[]):
        h=item['h'].upper()
        row=source[h]
        if item['layer'] in FURNITURE and incompatible(row['type']):
            held[h]=dict(requested=item['layer'],sourceLayer=row['layer'],type=row['type'],
                         view=item.get('view'),strategy='keep-source-out-of-furniture')
        else:
            retained.append(item)
    if held:
        if set(held).intersection(i['h'].upper() for i in retained):
            raise ValueError('同一对象同时指定家具层及其他用途，须核对')
        plan['layers']=retained
        basis['layers']=[i for i in basis.get('layers',[]) if i['handle'].upper() not in held]
    return held


def suffix(width,height):
    # O03 has no general rule for fractional codes. Do not truncate.
    if not all(type(x) in (int,float) and math.isfinite(x) and 0<x<10000
               and abs(x-round(x/100)*100)<1e-6 for x in (width,height)):
        return None
    return '%02d%02d'%(round(width/100),round(height/100))


def positions(row):
    return [p.get('value') for p in row.get('parts',[]) if p.get('kind')=='text'
            and p.get('visibleForPlot',True)]


def backed_source(audit):
    from rule_observations import read_rows
    folder=audit.path/'p0-original'
    sha=audit.guard.get('rootSourceSHA256')
    if not sha or not (folder/'result.json').exists():
        return {}
    if audit.p0 and audit.p0.get('sourceSHA256')!=sha:
        raise ValueError('逐条终核原图证据不匹配')
    return read_rows(folder,sha)


def check_openings(audit,src,emit):
    guard=audit.guard
    approved={r['handle']:r for r in guard.get('changes',[]) if r.get('operation')=='modify'
              and r.get('approved') is True and r.get('type')=='TDbOpening'}
    records={};codes={};dimensions={};offsets={}
    unit=guard.get('mmPerUnit')
    if not unit or not src:
        return
    for cap in audit.b.get('captions',[]):
        h=cap['handle']
        before=src.get(h,{})
        if before.get('type')!='TDbOpening':
            continue
        after=audit.raw.get(h,{})
        change=approved.get(h,{})
        exp=change.get('expected',{})
        old=[before.get(k) for k in ('openingWidth','openingHeight')]
        wanted=[exp.get(k,before.get(k)) for k in ('openingWidth','openingHeight')]
        actual=[after.get(k) for k in ('openingWidth','openingHeight')]
        if None in wanted:
            continue
        ok=after.get('type')=='TDbOpening' and all(x is not None and abs(x-y)*unit<=.01 for x,y in zip(actual,wanted))
        label=after.get('openingLabel')
        visible=positions(after)
        dimensions[h]=dict(floor=cap.get('view'),expected=wanted,source=old,actual=actual,
            basis=change.get('evidence','原洞口'),matches=ok)
        records[h]=dict(dimensions[h],label=label,expectedLabel=cap.get('number'),visible=visible,
            linked=ok and bool(label) and label==cap.get('number') and label in visible)
        if None in actual:
            continue
        code=suffix(*(x*unit for x in actual))
        if code:
            codes[h]=dict(expectedSuffix=code,label=label,matched=bool(re.fullmatch('[A-Za-z]+'+code,label or '')))
        if len(after.get('grips',[]))>=3 and len(cap.get('endpoints',[]))==2:
            pts=after['grips'][1:3]
            bound=cap['endpoints']
            offsets[h]=dict(ends=pts,expected=bound,agrees=any(
                all(math.dist(a[:2],b[:2])*unit<.1 for a,b in zip(ends,bound)) for ends in (pts,pts[::-1])))
    emit('O02','whole-hundred-codes',codes,[h for h,x in codes.items() if not x['matched']],
         '按整百实读宽高核原生编号后缀，非整百不取整。')
    emit('R04','opening-size-protection',dimensions,[h for h,x in dimensions.items() if not x['matches']],
         '逐樘原宽高或批准目标值与成图比较。柱偏心及其他约束另核。')
    emit('O09 QA11','opening-source-link',records,[h for h,x in records.items() if not x['linked']],
         '核原生洞口、逐樘本单采用值、自身号和显示文字。不证明外部模型资料完备或围墙已另核。')
    emit('G03','unit-anchor',offsets,[h for h,x in offsets.items() if not x['agrees']],
         '本单毫米单位下复核已冻结洞口两端与实际夹点，面积单位另核。')
    return records


def check_dimensions(audit,src,links,emit):
    dims=audit.dims
    observed={}
    for h,obj in dims.items():
        seg=obj.get('dimensionSegments') or []
        if not seg:
            continue
        observed[h]=[dict(index=i,measurement=x.get('measurement'),override=x.get('textOverride'))
                     for i,x in enumerate(seg)]
    def numerical_override(segment):
        raw=segment['override']
        return raw and '<>' not in raw and bool(re.search(r'[0-9]',raw))
    emit('R02','dimension-overrides',observed,
         [h for h,items in observed.items() if any(numerical_override(x) for x in items)],
         '检查连续链尺寸段固定数字覆盖，文字位置和门窗平移另核。')
    retired={x['handle']:x for x in audit.guard.get('changes',[]) if x.get('purpose')=='oldDimension'
             and x.get('operation')=='retire' and x.get('approved') is True}
    if retired and src:
        remaining={h:dict(source=src.get(h,{}).get('type'),floor=r['floor'],retained=h in audit.raw)
                   for h,r in retired.items()}
        emit('D23 Y06','retire-approved-dimensions',remaining,
             [h for h,x in remaining.items() if x['retained'] or x['source']!=retired[h]['type']],
             '查原图逐件登记退出的尺寸是否仍在模型，其他散线及旧框另核。')
    ext={};covered={}
    for panel in audit.outer.get('panels',[]):
        for side,r in panel['result']['sides'].items():
            key=str(panel['panel'])+'/'+side
            if not r.get('expectedTotalMM') or not r.get('paperChains'):
                continue
            totals={x['handle']:sum(dims.get(x['handle'],{}).get('dimensionValues') or [])
                    for x in r['paperChains'] if x['role'] in ('axes','total')}
            if totals:
                ext[key]=dict(totals=totals,expected=r.get('validTotalsMM') or [r['expectedTotalMM']])
            if r.get('exteriorOpeningCount'):
                covered[key]=dict(openings=r['exteriorOpeningCount'],missing=r.get('missingOpeningStations',[]),
                    chains=[x['handle']for x in r['paperChains'] if x['role']=='opening'])
    if audit.guard.get('mmPerUnit')==1:
        emit('D04','outer-axis-span',ext,[k for k,x in ext.items() if any(
            not any(abs(value-z)<.1 for z in x['expected']) for value in x['totals'].values())],
             '核总尺寸和轴间尺寸有无伸出有效边界，局部端腿及各转折另核。')
    emit('D06','exterior-openings',covered,[k for k,x in covered.items() if x['missing']],
         '逐侧检查有洞口的墙段实际缺失测站，不凭无洞口侧缺链报错。')
    chain={}
    for x in audit.b.get('dimensions',[]):
        h=links.get(x['key'])
        if h and x.get('role')=='opening' and h in dims:
            chain[h]=dict(floor=x.get('floor'),stations=x.get('points'),values=dims[h].get('dimensionValues'))
    return chain

def retained_extent(before,after,restyled):
    if not before.get('bounds') or not after.get('bounds'):return False
    if not restyled:return same_geometry(before['bounds'],after['bounds'])
    # Reflow changes glyph extents. Require the original anchored note and final typography.
    text=[p for p in after.get('parts',[]) if p.get('kind')=='text']
    prior=[p for p in before.get('parts',[]) if p.get('kind')=='text']
    return (before['type']=='AcDbMText' and before['layer']=='PUB_TEXT' and len(text)==len(prior)==1
            and bool(before.get('textInsertion')) and same_geometry(before['textInsertion'],after.get('textInsertion'))
            and same_geometry(prior[0].get('rotation'),text[0].get('rotation'))
            and same_geometry(400,text[0].get('height')) and same_geometry(.7,text[0].get('width')))


def check_layers(rows,audit,src,links,emit):
    proposed=audit.guard.get('details',{}).get('layers',{})
    decisions=audit.guard.get('furnitureExclusions',{})
    targets={h:item for h,item in proposed.items() if item['layer'] in FURNITURE}
    types={};studied={};anchors={}
    for h,item in targets.items():
        row=src.get(h)
        if not row:
            continue
        types[h]=dict(kind=row['type'],source=row.get('layer'),target=item['layer'],excluded=False)
        if row['type']=='AcDbBlockReference':
            final=audit.raw.get(h,{})
            studied[h]=dict(original=row.get('blockName'),actual=final.get('blockName'),
                originalLayer=row.get('layer'),originalType=row['type'],resultType=final.get('type'))
            fields=('blockRotation','blockScale')
            if all(row.get(k) is not None for k in fields):
                anchors[h]=dict(source=[row[k] for k in fields],actual=[final.get(k) for k in fields])
    emit('NC12','source-block-inventory',studied,
         [h for h,x in studied.items() if x['resultType']!=x['originalType']],
         '核已选块的原图来源及类型，未识别的散线不计覆盖。')
    emit('NC16','block-transform',anchors,[h for h,x in anchors.items() if not same_geometry(x['source'],x['actual'])],
         '原块旋转和比例含镜像；批准平移由原图核账复核。')
    errors=[h for h,x in types.items() if incompatible(x['kind'])]
    for h,decision in decisions.items():
        before=src.get(h,{});after=audit.raw.get(h,{})
        ok=(before.get('type')==after.get('type')==decision['type'] and
            before.get('layer')==after.get('layer')==decision['sourceLayer'] and
            before.get('aci')==after.get('aci') and positions(before)==positions(after)
            and retained_extent(before,after,h in audit.guard.get('plainNotes',[])))
        types[h]=dict(decision,excluded=True,verified=ok,actual=after.get('layer'))
        if not ok:
            errors.append(h)
        rows['NC13']['repairs'].append(dict(origin='automatic-before-write',strategy=decision['strategy'],
            objects=[h],before=decision['requested'],after=after.get('layer'),expected=decision['sourceLayer'],
            rechecked=ok,finalDrawingSHA256=audit.sha))
    if decisions:
        rows['NC13']['repairState']='automatic-unresolved' if errors else 'automatic-rechecked'
    emit('NC13','furniture-exclusions',types,errors,'按独立对象类型排除误入家具层的文字和构件，源描线窗框另核。')
    expected={h:(x['layer'],x['aci'])for h,x in proposed.items()}
    for x in audit.b.get('captions',[]):
        if x.get('kind') in ('door','window') and x['handle'] in src and src[x['handle']]['type']=='TDbOpening':
            expected[x['handle']]=('A-WINDOW',2)
    for x in audit.b.get('axes',[]):
        if links.get(x['key']):
            expected[links[x['key']]]=('A-AXIS',3)
    for h,obj in audit.model.items():
        if obj.get('type')=='AcDbLine' and obj.get('layer')=='A-DOTE':
            expected[h]=('A-DOTE',1)
    for x in audit.b.get('dimensions',[]):
        if links.get(x['key']) and x.get('layer') in ('A-AXIS','PUB_DIM'):
            expected[links[x['key']]]=(x['layer'],3 if x['layer']=='A-AXIS' else 25)
    layer={h:dict(expected=list(pair),actual=[audit.raw.get(h,{}).get(k) for k in ('layer','layerACI')])
           for h,pair in expected.items()}
    emit('Y01','layer-and-color',layer,[h for h,x in layer.items() if x['actual']!=x['expected']],
         '核已绑定对象的实际用途层和层色，线宽另核。')
    bylayer={h:audit.raw[h]['aci'] for h in set(links.values()) & audit.raw.keys() if 'aci' in audit.raw[h]}
    emit('Y02','new-annotation-aci',bylayer,[h for h,x in bylayer.items() if x!=256],
         '查新轴号和尺寸根对象的 ByLayer 颜色，内部模板覆盖另核。')


def check_stairs(audit,emit):
    stair={}
    for x in audit.depth.get('returnStairAudit',[]):
        h=x.get('handle')
        if not h or not x.get('levels'):
            continue
        lvl=x['levels'];dim=x.get('dimensions',{})
        stair[h]=dict(floor=x.get('floor'),adopted=lvl.get('adoptedMM'),calculated=lvl.get('calculatedRiseMM'),
                      listTotal=lvl.get('listRiseMM'),nativeBase=lvl.get('nativeBaseMM'),hosts=x.get('wallHandles'),
                      hand=dim.get('hand'),precision=x.get('precision'))
    if not stair:
        return
    emit('SE08','local-stair-input',stair,[h for h,x in stair.items() if not x['hosts'] or not x['hand']],
         '按本单墙面、构件、方向和层对重新匹配，不推断其他户型。')
    datums={}
    for h,row in audit.model.items():
        if row['type']=='TDbSymbElevation':
            datums[h]=positions(row)
    if datums:
        emit('SE02','level-vs-rise',dict(datums=datums,stairs=stair),
             [h for h,x in stair.items() if x['adopted'] and
              abs(x['adopted'][1]-x['adopted'][0]-x['calculated'])>.001],
             '分列楼面标高、采用层对和计算高差；原生存值见 SE11。未判定所有标高语义。',
             objects=list(datums)+list(stair))


def check_steps(audit,src,chain,emit,rows=None):
    unit=audit.guard.get('mmPerUnit')
    if unit!=1 or not src:
        return
    # Match only registered thresholds with a unique opening along the arrow.
    entries={};widths={};movement={};linked={}
    for i,step in enumerate(audit.b.get('constructionDepth',{}).get('outdoorSteps',[])):
        p=step.get('point');q=step.get('endPoint')
        if step.get('risers')!=1 or not p or not q:
            continue
        choices=[]
        for item in audit.b.get('captions',[]):
            ends=item.get('endpoints',[])
            if (item.get('kind')!='door' or str(step.get('floor'))!=str(item.get('view')) or
                    len(ends)!=2 or item.get('handle') not in src):
                continue
            a,b=ends
            for j in (0,1):
                k=1-j
                if (abs(a[j]-b[j])<.01 and abs(p[k]-q[k])<.01 and
                        min(a[k],b[k])<=q[k]<=max(a[k],b[k]) and abs(q[j]-a[j])<abs(p[j]-a[j])
                        and abs(q[j]-a[j])<math.dist(p[:2],q[:2])):
                    choices.append((item,j))
        if len(choices)!=1:
            continue
        item,j=choices[0];h=item['handle'];a,b=item['endpoints'];k=1-j
        linked[str(i)]=h
        entries[h]=dict(floor=step['floor'],location=step.get('location'),ends=[a,b],arrow=[p,q],
                        basis=step.get('basis'),oneRise=step['risers'])
        actual=audit.raw.get(h,{})
        if src[h].get('grips') and actual.get('grips'):
            movement[h]=dict(original=src[h]['grips'][0],position=actual['grips'][0])
        matched=[]
        for dh,dim in chain.items():
            if str(dim['floor'])!=str(step['floor']):
                continue
            pts=dim['stations'] or []
            for idx,(u,w) in enumerate(zip(pts,pts[1:])):
                if (abs(u[j]-a[j])<.1 and abs(w[j]-b[j])<.1 and
                    all(abs(x-y)<.1 for x,y in zip(sorted([u[k],w[k]]),sorted([a[k],b[k]]))) and
                    idx<len(dim['values'] or []) and abs(dim['values'][idx]-abs(b[k]-a[k]))<.1):
                    matched.append(dh)
        if matched:
            widths[h]=dict(floor=step['floor'],chains=matched,width=abs(b[k]-a[k]))
    emit('C01','entrance-opening-link',entries,[],
         '按单级箭头位置唯一匹配对应入口，未登记出入口不计覆盖。')
    emit('C07','threshold-width-reuse',widths,[],
         '已核洞口同宽尺寸的原生链和实测段值，门槛进深及节点仍需设计依据。')
    emit('C11','entrance-position',movement,[],
         '登记单级入口洞口原位与成图位置，授权差异另由逐件核账判断。')

    if rows is not None:
        from rule_entry_evidence import single_entries
        single_entries(rows,audit,src,linked,widths,emit)


def axis_ends(audit,links,emit):
    lines={h:r['vertices'] for h,r in audit.model.items() if r.get('layer')=='A-DOTE'
           and r.get('type')=='AcDbLine' and len(r.get('vertices',[]))==2}
    if not lines or not links:
        return
    ends={};numbers={};duplicates=[];conflicts=[]
    for axis in audit.b.get('axes',[]):
        h=links.get(axis['key'])
        if not h or not axis.get('anchor'):
            continue
        anchor=axis['anchor'][:2]
        obj=audit.model.get(h,{})
        matches=[k for k,pts in lines.items() if any(math.dist(anchor,p[:2])<.01 for p in pts)]
        ends[h]=dict(view=axis.get('view'),anchor=anchor,lines=matches,
                     expected=str(axis['number']),actual=positions(obj))
        if len(matches)!=1:
            duplicates.append(h)
            continue
        k=matches[0]
        a,b=lines[k]
        coord=0 if abs(a[0]-b[0])<.01 else 1 if abs(a[1]-b[1])<.01 else None
        if coord is None:
            continue
        label=str(axis['number'])
        prior=numbers.setdefault((axis.get('view'),coord,label),anchor[coord])
        if abs(prior-anchor[coord])>.01 or label not in positions(obj):
            conflicts.append(h)
    emit('A23','number-to-local-axis',ends,conflicts,
         '逐幅核同向编号的实际文字及采用轴位，核单侧轴号，未判定未登记墙柱。')
    emit('A24','axis-end-uniqueness',ends,duplicates,
         '检查冻结轴号挂接端是否唯一命中真实独立轴线，交点多解仅提示核查。')


def check_objects(rows,audit,generated,emit):
    src=backed_source(audit)
    links=generated.get('facts',{}).get('byKey',{})
    from rule_geometry import inspect
    inspect(rows,audit,src,links,emit,generated.get('facts',{}))
    if src and generated.get('stages') and audit.pdf:
        phases=dict(source=generated['sourceSHA256'],stages=generated['stages'],
                    savedGeneration=generated['drawingSHA256'],reopened=audit.sha,
                    checkedLayouts=audit.ink.get('checkedLayouts',[]),plots=audit.pdf)
        emit('T05','generation-and-review-chain',phases,[],
             '分列生成、保存、独立重开和实际打印文件。业务编辑以本次独立回执为准，未涉及插件安装。',
             objects=list(audit.pdf))
    check_openings(audit,src,emit)
    if getattr(audit,'runtime_inputs',None):
        from rule_runtime_evidence import check_runtime
        check_runtime(rows,audit,generated,src,emit)
    axis_ends(audit,links,emit)
    from rule_axis_scope import inspect_scope
    inspect_scope(rows,audit,src,generated.get('facts',{}),emit)
    from rule_plan_labels import check_labels
    check_labels(rows,audit,src,generated,emit)
    from rule_sheet_evidence import check_sheets
    check_sheets(rows,audit,src,links,emit)
    chain=check_dimensions(audit,src,links,emit)
    check_layers(rows,audit,src,links,emit)
    check_stairs(audit,emit)
    check_steps(audit,src,chain,emit,rows)
    if src and audit.guard.get('mmPerUnit')==1:
        from rule_entry_evidence import wet_rooms
        wet_rooms(rows,audit,src,emit)
        from rule_section_index import check_section_index
        check_section_index(rows,audit,src,emit)
    if audit.model:
        masks=[h for h,x in audit.model.items() if x['type']=='AcDbWipeout']
        emit('D19','visible-wipeout',dict(roots=len(audit.model),masks=masks),
             [h for h in masks if h in audit.account.get('created',{})],
             '核成图模型可见根对象新增遮罩，嵌套遮罩与来源不明者另核。',objects=masks)
    if audit.account and audit.model:
        summary=audit.area_removal('S01')
        summary['checks']['modelRoots']=len(audit.model)
        summary['checks']['layouts']=sorted(audit.paper)
        emit('S01','room-area-candidates',summary['checks'],summary['errors'],
             summary['limitation'],objects=summary['objects'])
    if src:
        old={h:x['type'] for h,x in src.items() if h not in audit.ref and
             (x['type'] in TEXT or 'Dimension' in x['type'] or positions(x))}
        ledger=audit.account.get('ledger',{})
        if ledger:
            emit('G06','source-text-inventory',{h:dict(type=k,action=ledger.get(h,{}).get('operation'))
                 for h,k in old.items()},[h for h in old if h not in ledger],
                 '仅核原图文字和尺寸根对象的去向，嵌套及拆散线文另查。')
    if audit.guard.get('openDecisions') and audit.p0:
        expected=Counter((str(x['object']),str(x['question'])) for x in audit.guard['openDecisions'])
        actual=Counter((str(x.get('object')),str(x.get('detail'))) for x in audit.p0.get('issues',[])
                       if x.get('check')=='p0-design-decision-pending')
        emit('QA01 QA03','carry-forward-decisions',
             [dict(object=h,question=q,expected=count,retained=actual[(h,q)]) for (h,q),count in expected.items()],
             [h for h,q in expected-actual],
             '装配时冻结本单待定事项，终核逐个匹配部位和原问题；未覆盖未提交的项目决定。',
             objects=[h for h,q in expected])


def action_summary(rows,audit,emit):
    """Separate attempts from rule references and retain unresolved outcomes."""
    unique={};by_rule={}
    for key,row in rows.items():
        if not row['repairs']:
            continue
        results=[]
        for step in row['repairs']:
            origin=step['origin']
            if origin=='automatic-native':
                attempt=step['attempt']
                token=(origin,step['objects'][0],attempt['attempt'],attempt.get('method','cancelled'))
                end=step.get('reopened')
                ok=None if not end else abs(end['listRiseMM']-end['calculatedRiseMM'])<=.001 and abs(
                    end['listRiserMM']-end['calculatedRiserMM'])<=.001
                if end and any(x.get('handle')==step['objects'][0] and x.get('precisionNotice')
                               for x in getattr(audit,'depth',{}).get('returnStairAudit',[])):
                    ok=True
                    step['precisionNotice']=True
                if 'targetVerified' in step:
                    ok=step['targetVerified']
                    step['precisionNotice']=bool(ok and attempt.get('precisionNotice'))
                if attempt.get('cancelled') or attempt.get('missing'):
                    ok=False
                    step['precisionNotice']=False
                step['attemptMatched']=attempt.get('matches')
            else:
                token=(origin,step.get('strategy'),step.get('attempt'),tuple(sorted(step['objects'])))
                if origin=='automatic-source-line':
                    ok=step['objectRecheck']['reopened']
                elif origin=='adopted-jamb':
                    ok=step['objectRecheck']['expectedPositionVerified']
                elif origin=='automatic-before-write':
                    ok=step.get('rechecked')
                elif origin=='automatic-after-review':
                    ok=step.get('targetsVerified')
                else:
                    observed=step.get('elevationRecheck',[])
                    ok=None
                    if observed and Counter(x.get('handle') for x in observed)==Counter(step.get('objects',[])):
                        if (not all(x.get('positionAndAnchorMatched') for x in observed)
                                or any(x.get('printHits') for x in observed) or step.get('remainingObjectIssues')):
                            ok=False
                        elif all(x.get('printHits')==[] for x in observed):
                            ok=True
            outcome='precision-notice' if step.get('precisionNotice') else {True:'target-rechecked',False:'unresolved',None:'unverified'}[ok]
            step['outcome']=outcome
            # Retain every attempt, but let only the last one decide each target.
            if origin!='automatic-native' or (step.get('stairTarget') or {}).get('lastAttempt') in (None,step['attempt']):
                results.append(outcome)
            item=unique.setdefault(token,dict(origin=origin,objects=step['objects'],outcome=outcome,
                strategy=token[-1] if origin=='automatic-native' else step.get('strategy'),
                attempt=token[2],rules=[]))
            item['rules'].append(key)
        row['repairDecision']=('unresolved' if 'unresolved' in results else
                               'unverified' if 'unverified' in results else
                               'precision-notice' if 'precision-notice' in results else 'target-rechecked')
        if row['repairDecision']=='target-rechecked' and row['status']=='pending' and row.get('reviewObjects'):
            row['repairDecision']='target-rechecked-with-pending'
        if row['repairDecision']=='unresolved' and row['status'] not in ('paused','retired'):
            if row['status']=='partial':
                row.update(status='pending',reason='返修对象仍有差异，详见逐次复核。')
        by_rule[key]=dict(attempts=len(row['repairs']),state=row['repairDecision'],drawingSHA256=audit.sha,
                          evidence='records/'+key+'/repairs')
    emit('QA02','trace-repairs',by_rule,[],
         '按规则关联返修部位、前后状态及证据，未涉及插件状态及无回执事项。')
    return list(unique.values())
