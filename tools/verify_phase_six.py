"""Read-only CAD comparison. No publishing, editing, or drawing APIs."""
from pathlib import Path
from statistics import median
from collections import Counter
import argparse
import hashlib
import json
import pymupdf
from verify_phase_one import read, require, digest, capture, verify_bundle, SKILL
from verify_phase_two import table
from verify_phase_three import rows
from plan_release_admission import evaluate_publish_gate


def host(stage):
    session=Path((stage/'session.txt').read_text('utf-8-sig').strip())
    launch=read(session/'isolation-host-receipt.json')
    close=read(session/'isolation-final.json')
    require(all(launch[k]==close[k] for k in ('processId','nonce','session')),'identity')
    require(close['workerExitCode']==0 and close['workerExited'] and close['nativeQuitConfirmed']
            and not any(close[k] for k in ('workerForegroundEvents','workerUserDesktopShowEvents',
                'inputDesktopChanged','timedOut','forcedTermination','stillRunningOwnedWorker')),'exit')
    return session.name,round((session/'session-ready.json').stat().st_mtime-
                              (session/'isolation-host-receipt.json').stat().st_mtime,3)


def display_state(folder):
    # Only local4/5 compare different reader schemas. Match common fields.
    obj=rows(folder)
    for item in obj.values():
        for k in ('titleProbe','inheritance'):
            item.pop(k,None)
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest(),len(obj)


def pixel(path):
    with pymupdf.open(path) as doc:
        require(len(doc)==1 and doc[0].get_drawings(),'blank')
        return hashlib.sha256(doc[0].get_pixmap(matrix=pymupdf.Matrix(2,2)).samples).hexdigest()


def preview(folder,dwg):
    index=read(folder/'diagnostic-index.json')
    path=folder/'diagnostic-unverified.pdf'
    require(not index['verified'] and not index['publishable'] and digest(dwg)==index['drawingSHA256']
            and digest(path)==index['pdfSHA256'],'diagnostic binding')
    with pymupdf.open(path) as doc:
        require(len(doc)==len(index['pages']),'count')
        for page,info in zip(doc,index['pages']):
            require(''.join(page.get_text().split()).find('禁止施工')>=0 and page.get_drawings(),'warning')
            require(info['originalSHA256']==digest(folder/'plots'/f"sheet-{info['page']}.pdf"),'page')
    return str(path)


def bench(root,dest):
    records=[];stats=[];states={};jobs={};pages={};sessions=set()
    for variant in ['old','new']:
        for trial in [4,5]:
            elapsed=[];shown=[]
            for n in range(1,4):
                d=root/f'{variant}-{trial}-{n}'
                lock=read(next(d.glob('release-*.json')))
                identity=[lock['sourceSHA256']]+[lock['inputs'][k]['sha256'] for k in ('repairSpec','drawing','reviewBasis')]
                job=next(d.glob('local-repair-*'))
                report=read(job/'local-repair-report.json')
                candidate=job/'repair/candidate.dwg'
                require(report['outputSHA256']==digest(candidate) and not Path(report['output']).exists(),'candidate')
                require(report['inputSHA256']==identity[2] and report['sourceSHA256']==identity[0],'inputs')
                identity.append(report['repairSummary'])
                require(jobs.setdefault(trial,identity)==identity,'mixed workload')
                check=report['plotCheck']
                require(not check['verified'] and not check['pdf'] and not check['layouts'] and
                        any('2388' in i['detail'] and '冲突' in i['detail'] for i in check['issues']),'AC')
                screen=job/'plot-check'
                capture(screen/'read-0',candidate)
                model,count=display_state(screen/'read-0')
                require(states.setdefault(trial,model)==model,'readback')
                writer,cold=host(job/'repair')
                reader,boot=host(screen/'read-0')
                require(not {writer,reader}&sessions and writer!=reader,'repeated host')
                sessions.update([writer,reader])
                seconds=read(d.with_suffix('.json'))['elapsedMS']/1000
                elapsed.append(seconds)
                visible=bool(check.get('diagnosticPDF'))
                url='';plot=''
                if visible:
                    url=preview(screen,candidate)
                    capture(screen/'plots',candidate)
                    require(check['diagnosticLayouts']==['建施-B01'],'wrong plot')
                    raw=pixel(screen/'plots/sheet-1.pdf')
                    require(pages.setdefault(trial,raw)==raw,'diagnostic pixels')
                    shown.append(report['firstPreviewSec'])
                    plot=read(screen/'plots/result.json')['seconds']
                require(visible==(variant=='new'),'preview regression')
                records.append([d.name,seconds,report['seconds'],cold,boot,read(job/'repair/receipt.json')['seconds'],
                                read(screen/'read-0/result.json')['seconds'],plot,report.get('firstPreviewSec'),
                                len(check['issues']),count,'拒绝','正常',report['outputSHA256'],url])
            stats.append([variant,'local'+str(trial),3,median(elapsed),max(elapsed),len(shown),3-len(shown),
                          median(shown) if shown else '',max(shown) if shown else '',3])
    table(dest,'快图明细.csv','试次 入口秒 内部秒 写宿主启动秒 读宿主启动秒 局修秒 重开秒 实打秒 首图秒 原始报警 模型数 判定 退出 DWG指纹 诊断PDF',records)
    table(dest,'快图对比.csv','版本 输入 次数 入口中位秒 入口最长秒 出图次数 无图次数 首图中位秒 首图最长秒 业务拒绝次数',stats)
    return dict(results=stats,hosts=len(sessions),model=states,pixels=pages)

def compare_rules(dest,base,q):
    older=read(base/'rule-observations.json')['records']
    current=read(q/'rule-observations.json')['records']
    require(older.keys()==current.keys(),'scope')
    notes={
        'D17':'新链实测文字侧别、基线及闭合，未报差异。另有 24 链 106 个共享节点试改，未扩大到所有局部链。',
        'L05':'邻门开启线压住二、三层 M0824。原始对象报警和实打报警均保留。',
        'L06':'同位置双记录，共两处。按 L06 一级列项，局修没有符合定位规则的候选。',
        'N02':'本版冲突明细未再命中该用途，保留逐件覆盖限制。',
        'Y09':'核了用途层和嵌套继承。共享块内部用途没有逐一签认。',
        'B04':'82 道墙逐墙复核通过。9 个标高点中仍有 6 个测点缺少唯一来源，维持部分验证。',
        'B11':'厨卫孔按本室、墙和窗追溯。设备和孔位仍为项目试排。',
        'P04':'已有三幅同版打印，但门号压线未消除，整图拒绝签发。',
        'NC09':'六柱来源和成图逐件对应。构件清单之外不计覆盖。',
        'NC10':'按成图柱实测截面核两个方向尺寸。结构设计另核。',
        'NC20':'保留原对象组织。嵌套用层有实测，非全部共享定义用途验证。'}
    require({k for k in older if older[k]['status']=='failed'}==notes.keys(),'original failures')
    data=[[k,older[k]['status'],current[k]['status'],current[k].get('reason'),
           notes.get(k,''),current[k].get('handler'),current[k].get('textSHA256')==older[k].get('textSHA256')]
          for k in current]
    table(dest,'258条规则对账.csv','编号 原第五稿 本次 当次依据及限制 原失败说明 核查入口 条文指纹一致',data)
    table(dest,'原11条失败复查.csv','编号 原第五稿 本次 当次依据及限制 原失败说明 核查入口 条文指纹一致',
          [r for r in data if r[0] in notes])
    return dict(before=Counter(r[1] for r in data),after=Counter(r[2] for r in data))


def full(root,previous,base,dest):
    q=next((root/'qa1').glob('audit-*'))
    prior=next((previous/'qa3').glob('audit-*'))
    doc=read(q/'review.json')
    dwg=Path(doc['drawing'])
    require(digest(dwg)==doc['drawingSHA256'],'dwg')
    bundle=root/'bundle1'
    require(verify_bundle(read(bundle/'plan.json'),read(bundle/'review-basis.json'),bundle,SKILL),'bundle')
    require(not doc['deliveryFiles'] and not doc['releaseAdmission']['canPublish'],'unapproved release')
    require(read(q/'walls/storey-wall-height-readback.json')['outputSHA256']==digest(dwg),'wall revision')
    for case in [q,prior]:
        d=Path(read(case/'review.json')['drawing'])
        for step in ['read-0','plots']:
            capture(case/step,d)
    diagnostics=preview(q,dwg)
    require(digest(diagnostics)==doc['diagnosticPreview']['sha256'],'preview')
    require(not evaluate_publish_gate(q/'review.json',dwg)['canPublish'],'gate')
    for local in (root.parent/'bench').glob('new-*/*/local-repair-report.json'):
        require(not evaluate_publish_gate(local,local.parent/'repair/candidate.dwg')['canPublish'],'quick gate')
    table(dest,'设计待核.csv','图签或部位 项目 说明',
          [[x.get('room'),x.get('code'),x.get('reason')] for x in doc.get('pendingItems',[])])
    compare=[]
    now=rows(q/'read-0')
    before=rows(prior/'read-0')
    for h in sorted(now.keys()|before.keys()):
        a=now.get(h,{})
        b=before.get(h,{})
        if a!=b:
            compare.append([h,a.get('type'),','.join(k for k in sorted(a.keys()|b.keys()) if a.get(k)!=b.get(k))])
    table(dest,'模型读回差异.csv','句柄 类别 差异字段',compare)
    plots=[]
    for idx in range(1,4):
        first,second=[pixel(a/'plots'/f'sheet-{idx}.pdf') for a in (prior,q)]
        plots.append([idx,first,second,first==second])
    table(dest,'同尺度像素对比.csv','图幅 上阶段144dpi 本阶段144dpi 一致',plots)
    results=[]
    for folder,variant in [(previous/'write3','阶段五'),(root/'write1','阶段六')]:
        run=next(folder.glob('plan-*'))
        timing=read(run/'timing-breakdown.json')
        phases={i['phase']:i['elapsedSec'] for i in timing['phases']}
        jobs=[run/'writer',*sorted((run/'opening-numbers').glob('batch-*')),run/'native-columns']
        hosts=[host(z) for z in jobs]
        times=[read(z/'receipt.json')['seconds'] for z in jobs]
        results.append([variant,timing['totalElapsedSec'],phases['cad_build'],phases['cad_captions'],
                        phases['cad_columns'],len(set(hosts)),*[x[1] for x in dict.fromkeys(hosts)],*(['']*(4-len(set(hosts)))),
                        *times])
    table(dest,'整图耗时观察.csv','版本 总秒 写图秒 门窗秒 柱秒 宿主数 启动1 启动2 启动3 启动4 净写图 净首批 净次批 净柱',results)
    return dict(drawing=str(dwg),sha=digest(dwg),audit=str(q),diagnostic=diagnostics,
                reviewSeconds=read(q/'timing-breakdown.json')['totalElapsedSec'],
                pending=len(doc.get('pendingItems',[])),rules=compare_rules(dest,base,q),issues=doc['counts'],release=doc['releaseState'],
                model=len(now),objectDifferences=len(compare),pixelMatches=[r[-1] for r in plots],
                hostExits=read(q/'host-exit-events.json')['summary'],generation=results)


def cross(root,dest):
    """Use actual independent CAD surveys, transforming numeric test inputs only."""
    from plan_grid import level_grid, _extract_orthogonal_walls, _derive_side_profile
    from copy import deepcopy
    from bisect import bisect
    def rotate(r):
        t=deepcopy(r)
        def change(p):
            return [-p[1],p[0],*p[2:]]
        if t['type']=='TDbWall':
            for key in ['wallStart','wallEnd']:
                t[key]=change(t[key])
        a,b=map(change,t['bounds'])
        t['bounds']=[list(map(min,a,b)),list(map(max,a,b))]
        return t
    evidence=[]
    for prefix,cuts in [('常德',[304000]),('百塘',[28000,71000])]:
        folder,=root.glob(prefix+'*/intake-summary.json')
        meta=read(folder)
        p,=folder.parent.glob('survey-*/survey.json')
        raw=read(p.parent/'receipt.json')
        require(raw['products']['survey.json']==digest(p) and raw['sourceSHA256']==meta['sourceSHA256'],'survey')
        require(digest(raw['source'])==meta['sourceSHA256'],'cross input')
        session,cold=host(p.parent)
        members=[r for r in read(p)['objects'] if r['type'] in ('TDbColumn','TDbWall')]
        for floor in range(1,len(cuts)+2):
            items=[r for r in members if 1+bisect(cuts,sum(pt[0] for pt in r['bounds'])/2)==floor]
            def grid(records):
                return level_grid(records,dict(origin=[0,0],floor=floor,layout=str(floor)),
                                  dict(columnOutlines=[],construction={}))
            first=grid(items)
            walls=_extract_orthogonal_walls(items)
            envelope={t+s:fn(w[t+i] for w in walls) for t in 'xy' for s,fn,i in [('min',min,'0'),('max',max,'1')]}
            profiles=_derive_side_profile(walls,[],env=envelope)
            after=grid([rotate(r) for r in items])
            for a,b in [('south','east'),('east','north'),('north','west'),('west','south')]:
                old=first['sides'][a]['axes']
                new=after['sides'][b]['axes']
                want=sorted((1 if a in ('south','north') else -1)*x for x in old)
                match=len(new)==len(want) and all(abs(x-y)<.01 for x,y in zip(want,new))
                key={'east':'xmax','west':'xmin','north':'ymax','south':'ymin'}[a]
                returns=[round(abs(t['coord']-envelope[key]),3) for t in profiles[a]['facadeSegments']
                         if abs(t['coord']-envelope[key])>1]
                evidence.append([prefix,floor,a,b,len(items),len(first['junctions']),len(first['merges']),
                                 ' / '.join(str(round(t['offset'],2)) for t in first['merges']),
                                 len(old),match,old,new,meta['sourceSHA256'],session,sorted(set(returns))])
    table(dest,'跨项目墙柱旋转复核.csv','项目 层 原边 旋转后 墙柱数 墙交点数 偏心记录 偏心mm 测站数 旋转一致 原站mm 旋转后mm 原图SHA256 读取会话 墙外轮廓内退mm',evidence)
    return dict(checked=len(evidence),matched=sum(r[9] for r in evidence),failed=[r[:4] for r in evidence if not r[9]])


def generation_stats(root,previous,dest):
    source=read(root/'bundle1/plan.json')
    old=read(previous/'bundle3/plan.json')
    require({k for k in old.keys()|source.keys() if old.get(k)!=source.get(k)}<={'sourceExpectationsSHA256'},'plan changed')
    runs=root.parent/'generation'
    data=[];summary=[];display=[];sessions=set()
    for variant,ref,idx in [('old',previous,3),('new',root,1)]:
        values=[]
        for i in range(1,4):
            tag=variant+str(i)
            if i==1:
                directory=next((ref/f'write{idx}').glob('plan-*'))
                q=next((ref/f'qa{idx}').glob('audit-*'))
                plots=q/'plots'
                dwg=Path(read(q/'review.json')['drawing'])
            else:
                directory=next((runs/tag).glob('plan-*'))
                plots=runs/(tag+'-plots')
                dwg=runs/(tag+'.dwg')
            proof=capture(plots,dwg)
            require(proof['layouts']==['建施-B01','建施-B02','建施-B03'],'layouts')
            require(proof['moduleSHA256']==digest(SKILL/'tools/PlanDrawingReview.dll'),'review module')
            timing=read(directory/'timing-breakdown.json')
            phases={r['phase']:r['elapsedSec'] for r in timing['phases']}
            steps=[directory/'writer',*sorted((directory/'opening-numbers').glob('batch-*')),directory/'native-columns']
            require(len(steps)==4,'steps')
            chain=source['sourceSHA256']
            for stage in steps:
                receipt=read(stage/'receipt.json')
                require(chain==receipt['sourceSHA256'] and receipt['products']['candidate.dwg']==digest(stage/'candidate.dwg'),'chain')
                chain=receipt['products']['candidate.dwg']
                require(receipt['workerSHA256']==digest(SKILL/'tools/SourcePlan.dll'),'writer')
            require(chain==digest(dwg),'final candidate')
            hosts=[host(z) for z in steps]
            names=set(h[0] for h in hosts)
            require(len(names)==(4 if variant=='old' else 3),'writer sessions')
            require(host(plots)[0] not in names,'independent plots')
            names.add(host(plots)[0])
            require(not names&sessions,'reused receipt')
            sessions.update(names)
            # The two generation branches use the same reader schema. Compare
            # the full object state here, including inheritance and edit trials.
            objects=rows(plots)
            require(len(objects)==503,'unexpected object coverage')
            state=(hashlib.sha256(json.dumps(objects,sort_keys=True).encode()).hexdigest(),len(objects))
            sheets=[read(plots/k) for k in ('layouts.json','paper.json','viewports.json','textstyles.json')]
            sheet_sha=hashlib.sha256(json.dumps(sheets,sort_keys=True).encode()).hexdigest()
            imgs=[pixel(plots/f'sheet-{j}.pdf') for j in range(1,4)]
            display.append([tag,*state,sheet_sha,*imgs])
            t=timing['totalElapsedSec']
            values.append((t,phases['cad_captions'],phases['cad_build']+phases['cad_captions']))
            data.append([tag,t,phases['cad_build'],phases['cad_captions'],phases['cad_columns'],len(names)-1,
                         sum(s[1] for s in set(hosts)),proof['seconds'],digest(dwg),str(plots)])
        summary.append([variant,len(values),*sum(([round(median(seq),3),round(max(seq),3)] for seq in zip(*values)),[]),0])
    table(dest,'整图三轮.csv','轮次 总秒 写图秒 门窗秒 转柱秒 生成宿主数 启动合计秒 实打命令秒 图纸SHA256 实打目录',data)
    table(dest,'整图等价.csv','轮次 模型比较指纹 根数 布局视口字样式指纹 首层像素 二层像素 三层像素',display)
    table(dest,'整图对比.csv','版本 轮次 总中位秒 总最长秒 门窗中位秒 门窗最长秒 写图加门窗中位秒 写图加门窗最长秒 生成失败',summary)
    return dict(equivalent=all(row[1:]==display[0][1:] for row in display),summary=summary,hosts=len(sessions))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for field in ['root','previous','base','dest']:
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    results=dict(quick=bench(args.root.parent/'bench',args.dest),
                 final=full(args.root,args.previous,args.base,args.dest))
    results['cross']=cross(args.root,args.dest)
    if (args.root.parent/'generation/old3-plots/result.json').exists():
        results['repeat']=generation_stats(args.root,args.previous,args.dest)
    (args.dest/'第六阶段实测.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),'utf8')
    print(results['final'])
