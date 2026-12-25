"""Per-rule observations for the active plan contract. No publication authority."""
from pathlib import Path
from collections import Counter
import math
import re
import json
from plan_runtime_identity import read,digest
from rule_execution_contract import load_rule_contract

SKILL=Path(__file__).resolve().parents[1]


def parts(row):
    return [p for p in row.get('parts',()) if p.get('kind')=='text' and p.get('visibleForPlot',True)]


def values(row):
    return [str(p.get('value','')) for p in parts(row)]


def read_rows(directory, sha):
    result=read(directory/'result.json')
    if result['sourceSHA256']!=sha:
        raise ValueError('独立重开或打印绑定了不同图纸')
    for name,value in result['products'].items():
        if digest(directory/name)!=value:
            raise ValueError('复核产物已变化 '+name)
    return {r['handle']:r for r in map(json.loads,(directory/'model.jsonl').read_text('utf-8-sig').splitlines()) if r.get('handle')}


def observation(handles=(), fail=(), reason='', **facts):
    handles=sorted(set(str(x) for x in handles))
    errors=list(fail)
    return dict(objects=handles, checks=facts, errors=errors,
                status='failed' if errors else 'partial' if handles or facts else 'unverified',
                limitation=reason or '仅对列出的对象和条件取证，未覆盖条文全部前提。')


def compare_fields(row, keys):
    return all(row.get(k)==v for k,v in keys.items())


class Audit:
    def __init__(self, path, drawing, basis, result, capture):
        self.path=Path(path)
        self.sha=digest(drawing)
        self.b=basis
        self.result=result
        self.guard=basis.get('sourceGuard') or {}
        self.ref=set(self.guard.get('referenceHandles',[]))
        self.raw=read_rows(Path(capture),self.sha)
        self.model={h:r for h,r in self.raw.items() if h not in self.ref and r.get('visibleForPlot',True)}
        self.sheets=(basis.get('constructionDepth') or {}).get('titleAndArea',{}).get('sheets',[])
        self.plots=self.path/'plots'
        self.pdf={}
        self.paper={}
        if (self.plots/'result.json').is_file():
            read_rows(self.plots,self.sha)
            self.pdf={k:v for k,v in read(self.plots/'result.json')['products'].items() if k.endswith('.pdf')}
            self.paper=read(self.plots/'paper.json')
        self.p0=self.art('p0-independent.json')
        self.account=self.art('source-accounting.json')
        self.outer=self.art('outer-dims-independent.json')
        self.depth=self.art('construction-depth-check.json')
        self.ink=self.art('construction-depth-print.json')
        self.dims={h:r for h,r in self.model.items() if r['type']=='TDbDimension2'}

    def art(self,name):
        f=self.path/name
        if not f.exists():
            return {}
        o=read(f)
        if o.get('drawingSHA256')!=self.sha:
            raise ValueError(name+' 未绑定终图')
        return o

    def axis(self,key):
        groups={h:r for h,r in self.model.items() if r['type']=='TDbAxisLabelSet'}
        axes={h:r for h,r in self.model.items() if r.get('layer')=='A-DOTE' and r['type']=='AcDbLine'}
        if key=='A07':
            missing=[]
            for a in self.b.get('axes',[]):
                if not any(str(a['number']) in values(o) and any(p.get('kind')=='circle' and
                        math.dist(p['center'][:2],a['centre'][:2])<.5 for p in o['parts']) for o in groups.values()):
                    missing.append(a['key'])
            return observation(groups,missing,'读回原生轴圈和号码。复制来源还需创建回执。',expected=len(self.b.get('axes',[])))
        lines=[r for r in axes.values() if len(r.get('vertices',[]))==2]
        linked=[]
        for h,o in groups.items():
            for r in lines:
                a,b=r['vertices']
                if o.get('grips') and min(math.dist(o['grips'][0][:2],p[:2]) for p in (a,b))<1:
                    linked.append([h,r['handle']])
        return observation(axes,reason='登记轴线与引线连接，主次轴服务范围及无号轴不可只按端点推断。',connections=linked)

    def columns(self,key):
        ids=[h for h,r in self.model.items() if r['type']=='TDbColumn']
        confirmed=[r['handle'] for r in self.b.get('columns',[]) if r.get('handle')]
        return observation(ids,[h for h in confirmed if h not in ids],
            '无原生柱不能证明普通轮廓或块不含柱。',expected=confirmed,componentReview=self.p0.get('componentAudit',{}))

    def perimeter(self,key):
        sides=[]
        failures=[]
        for p in self.outer.get('panels',[]):
            for side,obj in p['result']['sides'].items():
                ids=[c['handle'] for c in obj.get('paperChains',[])]
                missing=obj.get('missingRoles',[])
                stations=obj.get('missingTier2Stations',[])+obj.get('missingOpeningStations',[])
                sides.append(dict(panel=p['panel'],side=side,chains=ids,missing=missing,
                                  missingStations=stations,expectedTotalMM=obj.get('expectedTotalMM'),
                                  observedTotalsMM=obj.get('validTotalsMM')))
                conflicts = obj.get('stationConflicts', [])
                sides[-1]['stationConflicts'] = conflicts
                if missing or stations or conflicts or any(h not in self.dims for h in ids):
                    failures.append([p['panel'],side])
        return observation((h for s in sides for h in s['chains']),failures,
              '调用外围独立检查的实测站点。侧别省略依据须另核。',sides=sides,outerVerified=self.outer.get('verified'))

    def indoor(self,key):
        from shapely.geometry import box
        floors=[box(*f['bounds'][0],*f['bounds'][1]) for f in self.guard.get('floors',[]) if f.get('bounds')]
        plain=[]
        for h,r in self.model.items():
            if 'Dimension' in r['type'] and h not in self.dims and r.get('bounds'):
                if any(region.intersects(box(*r['bounds'][0],*r['bounds'][1])) for region in floors):
                    plain.append(h)
        retired={h:r for h,r in self.account.get('ledger',{}).items() if 'Dimension' in r.get('type','')
                 and r.get('operation') in ('retire','remove','delete')}
        extra=sorted(set(self.dims)-{c['handle'] for p in self.outer.get('panels',[])
                 for o in p['result']['sides'].values() for c in o.get('paperChains',[])})
        return observation(list(retired)+plain+list(self.dims),[h for h in retired if h in self.raw],
              '图幅内普通尺寸及未归主链对象须区分室外细部。未展开块内线文时不判零残留。',
              plainInSheets=plain,unclassifiedNative=extra,retired=list(retired))

    def dimensions(self,key):
        bad=[]
        detail={}
        if key=='TL03' and not any('step' in str(d.get('role','')).lower() or
                '台阶' in str(d.get('role','')) for d in self.b.get('dimensions',[])):
            return observation(reason='无明确台阶尺寸清单，不能以外围尺寸推定本项适用或通过。')
        for h,o in self.dims.items():
            seg=o.get('dimensionSegments') or []
            g=o.get('grips') or []
            if not seg or len(g)<2:
                bad.append(h)
                continue
            dx,dy=(g[1][i]-g[0][i] for i in (0,1))
            side=set()
            for item in seg:
                point=item.get('textPosition')
                if point:
                    d=dx*(point[1]-g[0][1])-dy*(point[0]-g[0][0])
                    side.add(1 if d>0 else -1 if d<0 else 0)
            length=math.hypot(dx,dy)
            measured=sum(float(t['measurement']) for t in seg)
            detail[h]=dict(segments=len(seg),closureMM=round(measured-length,4),
                           textSides=sorted(side),style=o.get('dimensionRootStyle'))
            if key=='D17' and len(side)>1:
                bad.append(h)
            if key in ('Q03','D22','TL10') and (abs(length-measured)>.1 or not o.get('dimensionRootStyle')):
                bad.append(h)
        return observation(detail,bad,'测值与基线、文字侧别逐链核。未以重开代替共享节点编辑试验。',chains=detail)

    def openings(self,key):
        errors=[]
        details={}
        for c in self.b.get('captions',[]):
            h=c['handle']
            o=self.model.get(h,{})
            number=o.get('openingLabel')
            texts=[p for p in parts(o) if p.get('value')==number]
            w=o.get('openingWidth')
            height=o.get('openingHeight')
            details[h]=dict(approved=c.get('number'),observed=number,width=w,height=height)
            if not number or number!=c.get('number'):
                errors.append(h)
            elif key in ('TL04','L08'):
                if (o.get('openingTextHeight')!=2.5 or len(texts)!=1 or
                    not compare_fields(texts[0],dict(style='_TCH_WINDOW',width=.65)) or
                    [texts[0].get(k,'').lower() for k in ('font','bigfont')]!=['simplex','gbcbig']):
                    errors.append(h)
            elif key=='O01' and re.search(r'\d{4}$',number) and w and height:
                details[h]['nominalCode']='%02d%02d'%(round(w/100),round(height/100))
        return observation(details,errors,'逐樘对照采用号与重开值。非标编码与来源冲突不得按名义值改号。',openings=details)

    def rooms(self,key):
        bad=[]
        result={}
        for h,entry in self.account.get('ledger',{}).items():
            if entry.get('operation')!='room':
                continue
            expected=next((x.get('name') for x in self.guard.get('changes',[]) if x['handle']==h),None)
            found=[self.model[k] for k in entry.get('replacements',[]) if k in self.model]
            result[h]=[o['handle'] for o in found]
            if not any(o['type']=='TDbText' and o['layer']=='A-房间名称' and
                       any(p.get('value')==expected and p.get('style')=='FY_HZ' and p.get('width')==.7
                           for p in parts(o)) for o in found):
                bad.append(h)
        return observation(result,bad,'按原房名替换关系查实际样式与名称。未证明所有嵌套属性均已清点。',links=result)
    def collision(self,key):
        hits=self.ink.get('collisions',[])
        related=[c for c in hits if 'stair_direction' not in c['pair'] and
                 any(k in ('room_name','opening','elevation','dim_segment_text') for k in c['pair'])]
        return observation((h for c in related for h in c['objects']),related,
               '保留实际打印报警，按 L06 逐处核同版实打可读性。报警数不代表必须修正的位置数。',layouts=self.ink.get('checkedLayouts',[]))

    def topology(self,key):
        rooms=(self.p0.get('bathroomTopology') or {}).get('rooms',[])
        invalid=[]
        facts={}
        from shapely.geometry import Polygon
        for room in rooms:
            poly=Polygon(room['polygon'],room.get('interiors',[]))
            facts[room['id']]=dict(floor=room['floor'],doors=room.get('doors',[]),
                                    polygonValid=poly.is_valid,positiveArea=poly.area>0)
            if not poly.is_valid or poly.area<=0:
                invalid.append(room['id'])
        return observation(facts,invalid,'卫生间连通域不代表其他房间均已扣除墙柱。历史净域无指纹不得沿用。',
                           locationDomains=facts,sourceSHA256=self.p0.get('sourceSHA256'))

    def area_removal(self,key):
        hits=[]
        def scan(row,location):
            txt=''.join(values(row)+list(row.get('blockTexts',[])))
            if '建筑面积' not in txt and re.search(r'\d+(?:\.\d+)?\s*(?:㎡|m²|m2|平方米)',txt,re.I):
                hits.append(dict(instance=location,content=txt[:120]))
        for h,r in self.model.items():
            scan(r,h)
        for layout,data in self.paper.items():
            for r in data.get('texts',[])+data.get('blocks',[]):
                scan(r,layout+'/'+r['handle'])
        removed={h:r for h,r in self.account.get('ledger',{}).items() if 'area' in r.get('operation','').lower()}
        return observation(removed,[h for h in removed if h in self.raw],
              '候选文本需区分指标表、房间面积和分离上标。未采集的嵌套属性仍未验证。',
              candidates=hits,retirementLedger=removed,referenceSpaces=[h for h in self.ref if self.raw.get(h,{}).get('type')=='TDbSpace'])

    def area(self,key):
        amounts={}
        totals=[]
        bad=[]
        handles=[]
        for layout,data in self.paper.items():
            for obj in data.get('texts',[]):
                title=''.join(values(obj))
                if '建筑面积' not in title:
                    continue
                handles.append(obj['handle'])
                num=re.search(r'(\d+\.\d{2})\s*(?:m|㎡)',title,re.I)
                if not num:
                    bad.append(obj['handle'])
                    continue
                if '总建筑面积' in title:
                    totals.append(float(num[1]))
                elif '本层' in title:
                    amounts[layout]=float(num[1])
                if key=='P05' and any(t.get('style')!='FY_HZ' or abs(t['height']-(2 if t['value']=='2' else 4))>.01 for t in parts(obj)):
                    bad.append(obj['handle'])
        return observation(handles,bad,'核图名组实值、两位小数及合计差。外轮廓重算和面积范围须独立取证。',
                           storeys=amounts,totals=totals,delta=[round(n-sum(amounts.values()),2) for n in totals])

    def print(self,key):
        f=self.plots/'plots.tsv'
        sheets=[l.split('\t') for l in f.read_text('utf-8-sig').splitlines()] if f.is_file() else []
        items={r[0]:dict(file=r[1],media=r[2],ctb=r[3],sha256=self.pdf.get(r[1])) for r in sheets if len(r)>=4}
        bad=[s['layout'] for s in self.sheets if not items.get(s['layout'],{}).get('sha256')]
        vp=read(self.plots/'viewports.json') if (self.plots/'viewports.json').exists() else {}
        for layout,item in items.items():
            item['scales']=[r['scale'] for r in vp.get(layout,[]) if not r['paperSpace'] and r.get('on')]
        return observation(items,bad,'实打介质、视口比例与打印表已取证。未核逐用途实际线宽。',plots=items)

    def title(self,key):
        from native_title import heights
        body,scale,_=heights()
        seen=[]
        bad=[]
        for sheet in self.sheets:
            layout=sheet['layout']
            actual=[x for x in self.paper.get(layout,{}).get('texts',[]) if x['type']=='TDbDrawingName'
                    and sheet.get('drawingTitle') in values(x)]
            if len(actual)!=1:
                bad.append(layout)
                continue
            row=actual[0]
            seen.append(row['handle'])
            from native_title import title_ok
            if not self.pdf or not title_ok(row,sheet['drawingTitle'],sheet.get('drawingScale') or '1:100',1):
                bad.append(layout)
        return observation(seen,bad,'核布局内天正原生图名及比例，打印笔画仍取专项检查。',paperHeightMM=[body,scale])

    def pending(self,key):
        entries=[]
        for e in self.p0.get('issues',[]):
            code=e['check']
            reason=('参数缺失' if 'pending' in code or 'unresolved' in code else
                    '输入冲突' if 'conflict' in code else '待归类')
            entries.append(dict(code=code,kind=reason,object=e.get('object'),floor=e.get('floor'),
                                reason=e.get('detail'),source='p0-independent.json'))
        return observation((e['object'] for e in entries),reason='依原始问题分类，未核定原因不自动猜测。',items=entries)

    def furniture(self,key):
        items={h:r['inheritance'] for h,r in self.model.items() if 'inheritance' in r
               and r['layer'] in ('A-家具','A-洁具、厨具')}
        return observation(items,[h for h,r in items.items() if r.get('bad',0)>0],
               '实测嵌套继承。共享块内部用途及碰撞仍须逐件判断。',members=items)

    def stairs(self,key):
        stairs=self.depth.get('returnStairAudit',[])
        links={h:r for h,r in self.account.get('ledger',{}).items() if 'Stair' in r.get('type','')}
        if key in ('SE06','SE13'):
            removed=[h for h,r in links.items() if r.get('operation') in ('retire','delete','stairs')]
            return observation(links,[h for h in removed if h in self.raw],
                '须有替换后重开、清理前后对应关系，原位编辑不等于已清除旧梯描线。',changes=links)
        blockers=[h for st in stairs for door in st.get('connections',[]) for t in door['traces'] for h in t['obstacles']]
        return observation(links,blockers,'路径证据限可核的楼层平台。墙体是否误设须经确认。',
                          directions=self.ink.get('stairDirectionAudit',[]),coveredFloors=[s['floor'] for s in stairs])

# Dispatch is pinned to each reviewed text SHA in the master; never map by prefix alone.
CHECKS = {
    "columns": "A25 A30 D28",
    "axis": "A07 A09 A31",
    "perimeter": "D05 D24 D27 TL06 QA10",
    "indoor": "D12 D13 D15 D16 D21 D25 TL08 QA09",
    "dimensions": "D17 D22 D26 D30 Y04 Q03 TL03 TL09 TL10",
    "openings": "O01 O05 TL04",
    "collision": "L06",
    "rooms": "N04 N05 TL05",
    "topology": "S02 S03 S09",
    "area_removal": "S04 S05 S10",
    "area": "S06 S08 P05",
    "print": "Y05 P03",
    "title": "P01",
    "pending": "Q07",
    "furniture": "NC20",
    "stairs": "D20 SE06 SE13 SE21"
}
BY_ID = {code:name for name,codes in CHECKS.items() for code in codes.split()}


def registered(code,source):
    action=BY_ID.get(code)
    if (action and source.get('skillAudit')==action and callable(getattr(Audit,action,None))
            and source.get('skillTextSHA256')==source['textSHA256']):
        return 'rule_observations.Audit.'+action


def generation_inputs(plan):
    """Object identities of planned work. These are not generation receipts."""
    def ids(name):
        return [r.get('handle') or r.get('h') or r.get('key') for r in plan.get(name,[])]
    return dict(axes=ids('axes'),dimensions=ids('dimensions'),captions=ids('captions'),
                rooms=ids('rooms'),stairs=ids('stairJobs'),retire=ids('retire'))


def generation_record(entry,plan,drawing,writer,updated,extra=()):
    changes=read(writer/'written.json')
    receipt=read(writer/'receipt.json')
    project=writer.parent
    if (receipt['products']['written.json']!=digest(writer/'written.json') or
            receipt['resourceSHA256']['plan.json']!=digest(project/'prepared-plan.json') or
            plan!=read(project/'prepared-plan.json') or
            json.loads(json.dumps(entry))!=read(project/'rule-entry.json')):
        raise ValueError('生成对象清单指纹不符')
    stages=[]
    prev=None
    for folder in [writer]+([updated] if updated else [])+list(extra):
        r=read(folder/'receipt.json')
        if ((prev and r['sourceSHA256']!=prev) or r['workerSHA256']!=receipt['workerSHA256'] or
                r['products']['candidate.dwg']!=digest(folder/'candidate.dwg')):
            raise ValueError('生成阶段图纸或执行模块不一致')
        prev=r['products']['candidate.dwg']
        stages.append(dict(mode=r['mode'],receiptSHA256=digest(folder/'receipt.json'),drawingSHA256=prev))
    if prev!=digest(drawing):
        raise ValueError('生成结果与归档图不一致')
    obj=generation_inputs(plan)
    native={}
    stair_writes={}
    for name in ('axes','dimensions'):
        native[name]=[changes[k] for k in obj[name] if k in changes]
    native['stairs']=[]
    for h in obj['stairs']:
        name='stair-write-'+h+'.json'
        if name in receipt['products']:
            if digest(writer/name)!=receipt['products'][name] or read(writer/name)['job']['handle']!=h:
                raise ValueError('楼梯写入回执不一致')
            native['stairs'].append(h)
            stair_writes[h]=dict(fields=read(writer/name)['fields'],proof=receipt['products'][name],
                                 attempts=read(writer/name).get('attempts',[]))
    if updated and read(updated/'receipt.json')['products']['renumbered.json']!=digest(updated/'renumbered.json'):
        raise ValueError('门窗编号回执不一致')
    native['captions']=sorted(read(updated/'renumbered.json')) if updated else []
    from rule_events import write_facts
    return dict(stage='generated',drawingSHA256=digest(drawing),sourceSHA256=receipt['sourceSHA256'],
                facts=write_facts(plan,changes,writer,receipt,updated,native),
                stages=stages,workerSHA256=receipt['workerSHA256'],entrySHA256=digest(project/'rule-entry.json'),
                masterSHA256=entry['masterSHA256'],writerReceiptSHA256=digest(writer/'receipt.json'),
                objects=native,stairWrites=stair_writes,planned=obj,allRulesPassed=None,ruleIds=list(entry['rules']))


def repair_and_generation(drawing,replay=False):
    """Use only hash-linked local fixes. No count inferred from a clean final drawing."""
    current=Path(drawing)
    seen=set()
    history=[]
    original=None
    while current not in seen:
        seen.add(current)
        side=Path(str(current)+'.origin.json')
        assembly=Path(str(current)+'.assembly.json')
        if not side.exists() and assembly.is_file():
            side=assembly
            link=read(side)
            generated_path=Path(link['steps'][0]['path']).parent.parent/'rule-generation.json'
            if link.get('contract')!='plan.source-generation.v1' or link['generationSHA256']!=digest(generated_path):
                raise ValueError('装配与生成回执不一致')
        if not side.is_file():
            break
        rec=read(side)
        if rec['drawingSHA256']!=digest(current):
            raise ValueError('局修图指纹不符')
        for item in rec.get('steps',[]):
            if digest(item['path'])!=item['sha']:
                raise ValueError('原生阶段凭据指纹不符')
        if not rec.get('parent'):
            original=rec
            break
        parent=Path(rec['parent'])
        if (rec['repairSHA256']!=digest(rec['repairPath']) or
                rec['parentSHA256']!=digest(str(parent)+'.origin.json')):
            raise ValueError('局修来源指纹不符')
        fix=read(rec['repairPath'])
        if fix.get('inputSHA256')!=digest(parent):
            raise ValueError('局修前图不一致')
        history.append(dict(objects=fix.get('targetHandles',[]),strategy=fix.get('strategy'),
                            elevationMoves=fix.get('elevationTextMoves',[]),
                            origin='approved-local-repair',attemptReceipts=rec.get('steps',[]),
                            before=digest(parent),after=digest(current),evidence=rec['repairSHA256'],
                            kind=[k for k,v in fix.items() if isinstance(v,list) and v and k!='targetHandles']))
        current=parent
    if not original:
        return history,{},None
    step=original['steps'][0]
    writer=Path(step['path']).parent
    if digest(step['path'])!=step['sha']:
        raise ValueError('写入回执不一致')
    gen=writer.parent/'rule-generation.json'
    if gen.exists():
        generated=read(gen)
        if (generated.get('drawingSHA256')!=digest(current) or generated['writerReceiptSHA256']!=step['sha'] or
                generated['entrySHA256']!=digest(writer.parent/'rule-entry.json') or
                [x['receiptSHA256'] for x in generated['stages']]!=[x['sha'] for x in original['steps']]):
            raise ValueError('规则生成凭据不一致')
        # A generation-time repair has no parent DWG sidecar. Link its own input and receipt.
        for i,item in enumerate(original['steps'][1:],1):
            folder=Path(item['path']).parent
            if folder.name!='native-elevations':
                continue
            spec=writer.parent/'elevation-repair.json'
            fix=read(spec)
            jobs=fix.get('elevationTextMoves',[])
            receipt=read(item['path'])
            summary=folder/'repair-summary.json'
            stages=generated['stages']
            if (not jobs or receipt['mode']!='repair' or fix['originalSHA256']!=generated['sourceSHA256']
                    or receipt['resourceSHA256']['project-repair.json']!=digest(spec)
                    or receipt['products']['repair-summary.json']!=digest(summary)
                    or read(summary)['elevationTextMoves']!=len(jobs)
                    or receipt['sourceSHA256']!=fix['inputSHA256']
                    or fix['inputSHA256']!=stages[i-1]['drawingSHA256']
                    or receipt['products']['candidate.dwg']!=stages[i]['drawingSHA256']):
                raise ValueError('生成内标高返修的输入、作业或回执不一致')
            history.append(dict(objects=[m['handle'] for m in jobs],strategy='text-grip',
                           elevationMoves=jobs,origin='generation-elevation-text',attemptReceipts=[item],
                           guarded=bool(fix.get('rootSourceSHA256')),before=fix['inputSHA256'],
                           after=stages[i]['drawingSHA256'],evidence=digest(spec),kind=['elevationTextMoves']))
        return history,generated,writer
    if replay:
        stages=[Path(x['path']).parent for x in original['steps'][1:]]
        updated=stages.pop(0) if stages and read(stages[0]/'receipt.json')['mode']=='captions' else None
        generated=generation_record(read(writer.parent/'rule-entry.json'),read(writer.parent/'prepared-plan.json'),
                                    current,writer,updated,stages)
        generated['reconstructedFromReceipts']=True
        return history,generated,writer
    return history,{},writer


def links(key):
    if key in BY_ID:
        return BY_ID[key]
    return {'A':'axis','D':'dimensions','O':'openings','N':'rooms','SE':'stairs',
            'S':'area','P':'print','L':'collision'}.get(key.rstrip('0123456789'))


def room_preflight(audit):
    results=[]
    for stair in (audit.b.get('constructionDepth') or {}).get('stairs',[]):
        for move in (stair.get('execution') or {}).get('roomAdjustments',[]):
            if math.dist(move['before'],move['after'])<.001:
                continue
            entry=audit.account.get('ledger',{}).get(move['handle'],{})
            targets=entry.get('replacements',[])
            row=audit.raw.get(targets[0],{}) if len(targets)==1 else {}
            bounds=row.get('bounds')
            actual=[(x+y)/2 for x,y in zip(*bounds)][:2] if bounds else None
            results.append(dict(move,origin='automatic-before-write',floor=stair['floor'],
                    targets=targets,measuredCenter=actual,
                    positionMatched=bool(actual and math.dist(actual,move['after'])<.5),
                    printHits=[i for i in audit.ink.get('collisions',[]) if set(i['objects']) & set(targets)]
                              if audit.ink and audit.pdf else None))
    return results


def elevation_recheck(audit,op):
    checked=[]
    for move in op['elevationMoves']:
        h=move['handle']
        row=audit.raw.get(h,{})
        grips=row.get('grips',[])
        expected=[move['from'][0]+move['textOffsetX'],move['from'][1]+move.get('textOffsetY',0)]
        matched=(row.get('type')=='TDbSymbElevation' and len(grips)>=4 and
                 math.dist(grips[0][:2],move['anchor'])<.5 and math.dist(grips[3][:2],expected)<.5)
        if op.get('guarded'):
            proof=audit.account.get('ledger',{}).get(h,{}).get('elevationTextCheck',{})
            matched=matched and proof.get('verified') is True and proof.get('value')==move['value']
        checked.append(dict(handle=h,original=move['from'],expected=expected,
                           observed=grips[3] if len(grips)>=4 else None,positionAndAnchorMatched=matched,
                           printHits=[i for i in audit.ink.get('collisions',[]) if h in i['objects']]
                                      if audit.ink and audit.pdf else None))
    return checked


def automatic_repairs(directory,drawing,initial):
    """Track only actual corrective steps with a saved output and independent after-read."""
    first=Path(initial or drawing)
    before=first
    before_check=directory/'checks-0.json'
    before_capture=directory/'read-0'
    attempts=[]
    for kind,folder,output,after,checks in (
            ('typography','typography-repair','candidate.dwg','after-typography','checks-after-typography.json'),
            ('opening-width','opening-font','repaired.dwg','after-font','checks-after-font.json'),
            ('local','repair','repaired.dwg','read-1','checks-1.json')):
        out=directory/folder/output
        if not out.is_file():
            continue
        previous,following=read(before_check),read(directory/checks)
        capture=directory/after
        a,b=digest(before),digest(out)
        if (previous.get('drawingSHA256')!=a or following.get('drawingSHA256')!=b or
                read(capture/'result.json')['sourceSHA256']!=b):
            raise ValueError('自动修正前后文件或重开记录不一致')
        scoped={'P04','P06'}
        targets=set()
        if kind=='local':
            for row in previous['repairs']:
                targets.add(row[1])
                scoped.update({'caption':['L06','L07'],'column-axis':['A25'],'layer':['Y01']}.get(row[0],[]))
        else:
            for i in previous['issues']:
                if i['check'] in (('opening-width',) if kind=='opening-width' else
                        ('opening-property-height','opening-paper-height','dimension-text-style-width')):
                    scoped.update(['N06'] if i['check'].startswith('dimension') else ['L08','TL04'])
                    targets.add(str(i.get('object','')))
        affected=[i for i in following['issues'] if
                  set(str(i.get('object','')).split(',')) & targets]
        repeat=[x for x in following.get('repairs',[]) if x[1] in targets]
        after_rows=read_rows(capture,b)
        still_present=set(after_rows)
        verified=(not affected and not repeat) if targets and targets<=still_present else None
        details={}
        for h in sorted(targets):
            details[h]=dict(reopened=h in still_present,
                remaining=[i for i in affected if h in str(i.get('object','')).split(',')],
                proposedAgain=[x for x in repeat if x[1]==h])
        if kind=='local':
            from plan_drawing_scope import local_result
            before_rows=read_rows(before_capture,a)
            for op in previous['repairs']:
                h=op[1]
                matched=local_result(op,before_rows,after_rows)
                details[h].setdefault('operationMatches',[]).append(matched)
                if not matched:
                    verified=False
                details[h].setdefault('operations',[]).append(op)
                if op[0]=='caption':
                    # Opening swing preference is door-only, not every window correction.
                    if any(c.get('handle')==h and c.get('kind')=='door'
                           for c in (read(directory/'source-basis.json').get('captions',[])
                                     if (directory/'source-basis.json').exists() else [])):
                        scoped.add('L02')
        attempts.append(dict(origin='automatic-after-review',strategy=kind,attempt=len(attempts)+1,
                      targetsVerified=verified,remainingTargetIssues=affected,repeatTargets=repeat,
                      objectRechecks=details,
                      rules=sorted(scoped),objects=sorted(targets),before=a,after=b,
                      beforeCheckSHA256=digest(before_check),afterCheckSHA256=digest(directory/checks),
                      reopenSHA256=digest(capture/'result.json'),remainingIssues=following['issues'],
                      remainingRepairs=following.get('repairs',[])))
        before,before_check,before_capture=out,directory/checks,capture
    if digest(before)!=digest(drawing):
        raise ValueError('返修末次独立重开与终图不一致')
    return first,attempts


def review_entry(policy, generated, writer, entry=None, replay=False):
    """Retain generation witnesses on a same-policy replay. Never grant write authority."""
    import rule_action_plan as scheduler
    origin = 'supplied' if entry is not None else 'review-only'
    linked = None
    if entry is None and generated:
        path = writer.parent/'rule-entry.json'
        linked = digest(path)
        if linked != generated.get('entrySHA256'):
            raise ValueError('原生成入口与生成凭据指纹不符')
        saved = read(path)
        compatible = (saved.get('masterSHA256')==generated.get('masterSHA256')==policy['masterSHA256']
                      and saved.get('catalogSHA256')==policy['catalogSHA256'])
        if compatible or not replay:
            entry,origin = saved,'generation-receipt'
        else:
            # Old policy receipts can supply object evidence, not today's dispatch.
            origin = 'historical-policy-review-only'
    if entry is None:
        entry = scheduler.mode_action_plan('revise',policy)
    if entry['masterSHA256']!=policy['masterSHA256'] or entry['catalogSHA256']!=policy['catalogSHA256']:
        raise ValueError('入口与终核规则版本不同')
    if set(entry['rules'])!=set(policy['rules']):
        raise ValueError('入口与终核规则集合不同')
    return entry,dict(origin=origin,mode=entry.get('mode'),linkedEntrySHA256=linked,
                      replay=replay,writeAuthorized=False)


def assess(directory, drawing, basis, result, capture, *, entry=None, replay=False, supplement=None,initial=None,basis_directory=None):
    """Pure evidence pass. Never opens CAD; accepts the capture from an existing session."""
    policy=load_rule_contract(SKILL)
    first,automatic=automatic_repairs(Path(directory),drawing,initial)
    fixes,generated,writer=repair_and_generation(first,replay)
    entry,entry_evidence=review_entry(policy,generated,writer,entry,replay)
    audit=Audit(directory,drawing,basis,result,capture)
    if not replay and generated and generated['masterSHA256']!=policy['masterSHA256']:
        raise ValueError('生成和终核主汇编不同')
    native=generated.get('objects',{})
    if result.get('drawingSHA256') and result['drawingSHA256']!=audit.sha:
        raise ValueError('终核记录与当前成图不一致')
    if generated and basis.get('sourceSHA256') and generated['sourceSHA256'] not in (
            basis['sourceSHA256'],basis.get('rootSourceSHA256')):
        raise ValueError('生成来源与本次核验依据不符')
    adjusted=room_preflight(audit)
    evidences={}
    stair_source='construction-depth-check.json'
    if supplement:
        supplemental=read(supplement)
        if not replay or supplemental['drawingSHA256']!=audit.sha:
            raise ValueError('补充核验限同图回放')
        for file,expected in supplemental['proofs'].items():
            if digest(file)!=expected:
                raise ValueError('补充楼梯凭据已变化')
        audit.depth=dict(audit.depth,returnStairAudit=supplemental['returnStairAudit'])
        stair_source=str(supplement)
        evidences[stair_source]=digest(supplement)
    for f in ('construction-depth-check.json','construction-depth-print.json','p0-independent.json',
              'source-accounting.json','outer-dims-independent.json','plots/result.json','p0-original/result.json','witness-starts.json'):
        path=Path(directory)/f
        if path.is_file():
            evidences[f]=digest(path)
    evidences[str(Path(capture)/'result.json')]=digest(Path(capture)/'result.json')
    rows={}
    categories={'perimeter':'dimensions','dimensions':'dimensions','indoor':'dimensions',
                'openings':'captions','axis':'axes','stairs':'stairs'}
    for key,source in policy['rules'].items():
        prior=entry['rules'][key]
        checker=registered(key,source)
        group={'D24':'perimeter','D30':'dimensions','L08':'openings','Y09':'furniture',
               'P04':'collision'}.get(key,links(key))
        emitted=native.get(categories.get(group),[])
        row=dict(ruleId=key,applicability=prior['applicability'],textSHA256=source['textSHA256'],
                 mapping=prior['mappingStatus'],handler=prior['handlerIdentity'],steps=prior['steps'],
                 generation=dict(relatedHandles=emitted,confirmedForRule=False),
                 executed=None,terminalCheck=None,repairs=[],repairState='no-linked-receipt',
                 evidence=dict(reopen=str(Path(capture)/'result.json'),drawingSHA256=audit.sha,
                               print='plots/result.json' if audit.pdf else None),
                 status='unverified',reason='无本条完整执行与复核证据。')
        rows[key]=row
        if source['state'] in ('paused','retired'):
            row.update(status=source['state'],reason='按现行主汇编暂停或退役。',executed=False)
            continue
        if key in ('N04','TL05','L06') and adjusted:
            row['automaticLayout']=adjusted
        if key=='TL03' and not any('step' in str(x.get('role','')).lower() or
                '台阶' in str(x.get('role','')) for x in basis.get('dimensions',[])):
            row['generation']['relatedHandles']=[]
        if checker:
            checked=getattr(audit,group)(key)
            row.update(executed=True,executionScope='independent-check',terminalCheck=checked,
                       status=checked['status'],reason=checked['limitation'])
            if checked['objects'] or checked['errors']:
                row['applicability']='observed'
        if not checker and key in ('D24','D30','L08','Y09','P04'):
            checked=getattr(audit,group)(key)
            row.update(executed=True,executionScope='independent-check',terminalCheck=checked,
                       status=checked['status'],reason=checked['limitation'])
        if key in ('SE03','SE18','SE23','D24','D30','L08') and emitted:
            row['generation']['observedHandles']=[h for h in emitted if h in audit.raw]
            row['generation']['missingHandles']=[h for h in emitted if h not in audit.raw]
        # Existing specialised checks expose group-level observations, never proof of every sibling rule.
        if (key=='SE11' or (key in ('SE01','SE03','SE07','SE10','SE14','SE16','SE18','SE19','SE23')
                and not (audit.b.get('constructionDepth') or {}).get('returnStairDesign'))) and audit.depth.get('returnStairAudit'):
            jobs=audit.depth['returnStairAudit']
            problems=[s for s in jobs if not s.get('verified') or any(
                      d.get('swingLabelCaution') for d in s.get('connections',[]))]
            if key=='SE11':
                problems=[st for st in jobs if st.get('handle') and (
                          not st.get('levels') or (not st.get('precisionNotice') and abs(st.get('closureErrorMM',1))>.01))]
            row.update(executed=True,executionScope='storey-readback',status='pending' if problems else 'partial',
                       terminalCheck=dict(objects=[s.get('handle') for s in jobs if s.get('handle')],
                                          affected=[s['floor'] for s in problems],source=stair_source),
                       reason='按实际梯位关联核算与通行证据。未把楼梯间整体结果套作本条通过。')
            if key=='SE11':
                row['terminalCheck']['notices']=[j['precisionNotice'] for j in jobs if j.get('precisionNotice')]
                row['terminalCheck']['levels']={j['handle']:dict(reopened=j.get('levels'),precision=j.get('precision'),
                    written=generated.get('stairWrites',{}).get(j['handle'])) for j in jobs if j.get('handle')}
                row['reason']='分别核对写入值、保存后读数和计算值。原生底标高与建筑标高的基准须独立确认。'
                if row['terminalCheck']['notices']:
                    row['reason']+=' 已确认的原生两位踏高累计差不超过 0.1 mm，仅记提示。'
        if key in ('B04','G09','P04','P06','Y09','L08','N06','D30','QA11','Y10') and not checker:
            related={'B04':'walls/storey-wall-height-readback.json','Y09':'source-accounting.json',
                 'D30':'outer-dims-independent.json','P04':'construction-depth-print.json'}.get(key,'model.jsonl')
            file=(Path(capture) if related=='model.jsonl' else Path(directory))/related
            row['relatedEvidence']=str(file) if file.is_file() else None
        if key in ('P04','P06','L06') and fixes:
            for attempt,op in enumerate(reversed(fixes),1):
                unresolved=[x for x in result.get('issues',[]) if set(str(x.get('object','')).split(',')) & set(op['objects'])]
                row['repairs'].append(dict(op,attempt=attempt,elevationRecheck=elevation_recheck(audit,op),
                                           observedOnReopen=[h for h in op['objects'] if h in audit.raw],
                                           remainingObjectIssues=unresolved,finalDrawingSHA256=audit.sha))
            row['repairState']='linked-local-repair'
        for attempt in automatic:
            if key in attempt['rules']:
                row['repairs'].append(attempt)
                row['repairState']={True:'automatic-rechecked',False:'automatic-unresolved',
                                    None:'reopen-missing'}[attempt.get('targetsVerified')]
        if key=='P04' and audit.ink.get('collisions'):
            row.update(status='failed',reason='同版打印检出图面冲突。',executed=True,
                       executionScope='printed-collision',terminalCheck=dict(source='construction-depth-print.json',
                       hits=len(audit.ink['collisions'])))
    from rule_events import attach
    for handle,item in generated.get('stairWrites',{}).items():
        checks=item.get('attempts',[])
        for attempt in checks[1:]:
            actual=next((x.get('levels') for x in audit.depth.get('returnStairAudit',[])
                         if x.get('handle')==handle),None)
            for key in ('SE03','SE07','SE11','SE23','P06','QA06'):
                rows[key]['repairs'].append(dict(origin='automatic-native',objects=[handle],attempt=attempt,
                       before=checks[checks.index(attempt)-1],reopened=actual,evidence=item['proof'],finalDrawingSHA256=audit.sha))
                rows[key]['repairState']='automatic-rechecked' if actual else 'reopen-missing'
                notice=any(x.get('handle')==handle and x.get('precisionNotice') for x in audit.depth.get('returnStairAudit',[]))
                if actual and not notice and abs(actual['listRiseMM']-actual['calculatedRiseMM'])>.001:
                    rows[key]['repairState']='automatic-unresolved'
                    if key=='SE11':
                        rows[key].update(status='failed',reason='原生返修后重开总高仍与设计高差不符，见逐次回执。')
    if any(x.get('precision',{}).get('result')=='business-mismatch'
           for x in audit.depth.get('returnStairAudit',[])) and rows['SE11']['status']!='paused':
        rows['SE11'].update(status='failed',reason='八位精度读回与设计高差或踏高不符。')
    from rule_plan_labels import collect_inputs
    audit.label_inputs=collect_inputs(audit,writer,basis_directory,replay,evidences)
    audit.runtime_inputs=(writer,Path(capture),evidences)
    audit.source_bundle=basis_directory
    facts=attach(rows,audit,generated,policy)
    if generated and writer and 'D30' in rows and basis.get('sourceExpectationsSHA256'):
        handles=generated['objects'].get('dimensions',[])
        template=digest(SKILL/'assets/annotation-template/平面标注.dwg')
        actual=read(writer/'receipt.json')['resourceSHA256'].get('平面标注.dwg')
        missing=[h for h in handles if audit.raw.get(h,{}).get('type')!='TDbDimension2']
        rows['D30']['nativeOperation']=dict(templateSHA256=actual,templateMatched=actual==template,
            writtenHandles=handles,missingOrWrongType=missing,sharedNodeEditVerified=False)
        if handles and (missing or actual!=template):
            rows['D30'].update(status='failed',executed=True,reason='模板或重开尺寸实体与原生写入凭据不一致')
    grid_file=Path(directory)/'grid-readback.json'
    if grid_file.is_file():
        grid=read(grid_file)
        if grid['drawingSHA256']!=audit.sha:
            raise ValueError('轴网实测与终核图不一致')
        evidences['grid-readback.json']=digest(grid_file)
        if grid['axes'] and rows['Y03'].get('status')=='unverified':
            rows['Y03'].update(executed=True,status='partial',reason='逐根核实体比例和图层，实打节距另核。',
                terminalCheck=dict(source='grid-readback.json',count=len(grid['axes'])))
        if generated and writer and (writer/'node-tests.json').is_file():
            from grid_audit import verify_nodes
            test=writer/'node-tests.json'
            if read(writer/'receipt.json')['products'].get(test.name)!=digest(test):
                raise ValueError('共享节点试验回执指纹不符')
            evidence=verify_nodes(read(test),grid['dimensions'])
            rows['D30']['nativeOperation'].update(sharedNodeEditVerified=evidence['verified'],nodes=evidence)
            if not evidence['verified']:
                rows['D30'].update(status='failed',reason='共享节点试验或恢复后重开不符')
    for finding in audit.outer.get('issues',[]):
        key=finding.get('check','').split('-')[0]
        if key in ('D02','D03','D24','Y03','D30','P01','A10','A14','A28','A31','A32','Y07','Y08') and key in rows:
            rows[key].setdefault('sourceExceptions',[]).append(finding)
            rows[key].update(status='failed',executed=True,reason=finding.get('detail','源图独立核验失败'))
    counts=Counter(x['origin'] for x in facts['repairActions'])
    return dict(contract='plan.rule-observations.v2',masterSHA256=policy['masterSHA256'],
                notices=[x['precisionNotice'] for x in audit.depth.get('returnStairAudit',[]) if x.get('precisionNotice')],
                measured=facts,
                catalogSHA256=policy['catalogSHA256'],sourceSHA256=basis.get('sourceSHA256'),
                drawingSHA256=audit.sha,verifiedPDFs=audit.pdf,proofs=evidences,
                replay=replay,entryEvidence=entry_evidence,
                generationObserved=bool(generated),generationReceipt=generated or None,
                fullRulePass=None,publicationDecision='external-review-only',records=rows,
                statuses=dict(Counter(r['status'] for r in rows.values())),
                releaseEvidence=dict(
                    decision='separate-review-required',
                    executionByStatus={s:dict(Counter('executed' if r['executed'] else 'notExecuted'
                        for r in rows.values() if r['status']==s)) for s in sorted({r['status'] for r in rows.values()})},
                    differences=sorted(k for k,r in rows.items() if r['status']=='failed'),
                    pending=sorted(k for k,r in rows.items() if r['status']=='pending'),
                    designDecisions=[i.get('object') for i in audit.p0.get('issues',())
                                     if i.get('check')=='p0-design-decision-pending'],
                    trialVents=[k for e in rows.get('B11',{}).get('events',()) if e['check']=='PD1-room-host'
                                for k,v in e['measurement'].items() if v.get('trialHost')]),
                coverage=dict(ruleCount=len(rows),boundSpecialChecks=sum(bool(registered(k,s)) for k,s in policy['rules'].items()),
                              observed=sum(x['executed'] is True for x in rows.values()),
                              observedGenerationObjects=native,linkedRepairReceipts=len(fixes),
                              automaticLayoutMoves=len(adjusted),repairCounts=dict(counts),
                              afterReviewAttempts=len(automatic),
                              automaticRepairAttempts=sum(n for k,n in counts.items() if k.startswith('automatic-'))))
