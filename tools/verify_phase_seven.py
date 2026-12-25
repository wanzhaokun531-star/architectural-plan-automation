"""Compare locked native door and stair readbacks with prior plots. No CAD writes."""
import argparse
from collections import Counter
from pathlib import Path
from verify_phase_one import require, read, digest, capture
from verify_phase_two import table, MM
from verify_phase_three import rows
from return_stairs import inspect_survey
import pymupdf as pdf


def review(path):
    r = read(path/'review.json')
    dwg = Path(r['drawing'])
    require(r['drawingSHA256']==digest(dwg),'DWG mismatch')
    for part in ('read-0','plots'):
        capture(path/part,dwg)
    return r


def identity(item, model):
    kind = item['check']
    if kind=='p0-datum-source':
        marker=model[item['object']]
        require(marker['type']=='TDbSymbElevation','Expected a native elevation')
        return kind,tuple(round(n,3) for n in marker['grips'][0][:2]),item['detail']
    return kind, item['detail'] if kind=='indoor-ac' else item['object'], item.get('view')


def compare(old, new, dest, bundle, *, compact=False):
    prior, now = review(old),review(new)
    require(prior['sourceSHA256']==now['sourceSHA256'],'Source changed')
    dest.mkdir(parents=True,exist_ok=True)
    comp = read(new/'component-readback.json')
    stairs = read(new/'construction-depth-check.json')
    for doc in (comp,stairs,read(new/'construction-depth-print.json')):
        require(doc['drawingSHA256']==now['drawingSHA256'],'Audit mismatch')
    require(not comp['issues'] and all(r['verified'] for r in comp['openings']),'Door checks failed')
    require(len(comp['openings'])==len(read(old/'component-readback.json')['openings']),'Opening count changed')
    assembly=read(bundle/'assembly-receipt.json')
    dwg=Path(now['drawing'])
    run=read(Path(str(dwg)+'.assembly.json'))
    require(run['drawingSHA256']==digest(dwg) and run['sourceSHA256']==now['sourceSHA256']
            and run['basisSHA256']==assembly['reviewBasisSHA256']==digest(bundle/'review-basis.json')
            and all(digest(Path(s['path']))==s['sha'] for s in run['steps']),'CAD assembly mismatch')
    report=assembly['sourceDerivation']
    path=bundle/report['path']
    require(digest(path)==report['sha256'],'Placement options changed')
    systems=read(path)['equipment']['systems']
    table(dest,'空调候选.csv','楼层 房间 孔位编号 墙体 孔心 状态 原因',
          [[r['floor'],r['room'],trial['slot'],trial['wall'],trial['hole'],trial['status'],trial.get('reason')]
           for r in systems for trial in r['trials']])
    table(dest,'空调墙段.csv','楼层 房间 墙体 区间 正面排除',
          [[r['floor'],r['room'],w['wall'],w['interval'],w.get('excluded')] for r in systems for w in r['walls']])
    native = inspect_survey(Path(now['drawing']),new/'stair-reopen')
    clear=read(new/'opening-clearance.json')
    require(clear['drawing']==now['drawingSHA256'],'Door clearance mismatch')
    table(dest,'门号换侧检查.csv','图幅 压线门 被压编号对应门 换侧对象 阻碍 换侧字框',
          [[pair['view'],*pair['handles'],alt['handle'],'、'.join(alt['blockedBy']),alt['bounds']]
           for pair in clear['pairs'] for alt in pair['alternatives']])
    original=rows(old/'read-0')
    current=rows(new/'read-0')
    delta=[]
    for h in sorted(set(original)|set(current)):
        a=original.get(h,{})
        b=current.get(h,{})
        fields=[k for k in sorted(set(a)|set(b)) if a.get(k)!=b.get(k)]
        if fields:
            delta.append([h,a.get('type'),b.get('type'),','.join(fields)])
    table(dest,'重开模型差异.csv','句柄 原类型 本轮类型 变动字段',delta)
    flights=[]
    for entry in stairs['returnStairAudit']:
        h=entry['handle']
        obs=native[h]
        require(obs==entry['native'],'Stair mismatch '+h)
        vals=obs['precise']
        link=entry.get('linkToNext') or {}
        flights.append([entry['floor'],h,entry['verified'],entry['dimensions']['riseMM'],
                        vals['楼梯高'],vals['一跑步数'],vals['二跑步数'],vals['踏步高'],vals['踏步宽'],
                        vals['一跑梯段宽'],vals['二跑梯段宽'],vals['梯间宽'],vals['平台宽'],
                        entry['frontDepthMM'],link.get('arrowStartDeltaYMM'),entry['problems']])
    table(dest,'楼梯分跑读回.csv','层 句柄 通过 计算高差 天正总高 一跑级数 二跑级数 实际踏高 踏宽 一跑宽 二跑宽 净宽 休息平台 楼层端深 上下层起步端差 问题',flights)
    table(dest,'逐樘门窗.csv','句柄 编号 字高 宽度因子 净距 洞宽 洞高 原开向 终开向 净垛 扫掠待核 关联核验',
          [[r['handle'],r['number'],r['height'],r['widthFactor'],round(r['clearance'],3),
            r['properties']['openingWidth'],r['properties']['openingHeight'],
            r.get('before',{}).get('openTo'),r.get('after',{}).get('openTo'),
            r.get('after',{}).get('jambMM'),r.get('after',{}).get('obstacles'),r['verified']]
           for r in comp['openings']])
    active=Counter(identity(i,current) for i in now['issues'])
    log=[]
    for issue in prior['issues']:
        key=identity(issue,original)
        status='保留' if active[key] else '本轮未报'
        if active[key]:
            active[key]-=1
        log.append([status,issue['check'],issue['object'],issue.get('view'),issue['detail']])
    for issue in now['issues']:
        key=identity(issue,current)
        if active[key]:
            log.append(['新增',issue['check'],issue['object'],issue.get('view'),issue['detail']])
            active[key]-=1
    table(dest,'前后逐条对账.csv','状态 检查 对象 图幅 原报错或新增原因',log)
    table(dest,'本轮终核.csv','检查 对象 图幅 详情',
          [[r['check'],r['object'],r.get('view'),r['detail']] for r in now['issues']])
    clips=[(2,'EEC',5800,3700),(3,'1238',5800,3700)]
    if compact:
        clips.extend([(2,'2710',4500,5900),(3,'288C',4500,5900)])
    else:
        clips.extend([(1,'2E72',5300,6600),(2,'2E75',5300,6600),(3,'2E76',5300,6600)])
    with pdf.open() as out:
        for floor,h,w,depth in clips:
            height=480 if floor>1 and w>depth else 735
            page=out.new_page(width=1040,height=height)
            for i,(q,r) in enumerate([(old,prior),(new,now)]):
                plots=q/'plots'
                layout=read(plots/'result.json')['layouts'][floor-1]
                vp,=[t for t in read(plots/'viewports.json')[layout] if not t['paperSpace'] and t['on']]
                if h in ('2710','288C'):
                    a=b=next(t['center'] for t in read(bundle/'plan.json')['rooms'] if t['h']==h)
                else:
                    a,b=original[h]['bounds']
                cx,cy=[(x+y)/2 for x,y in zip(a,b)][:2]
                if h in ('2710','288C'):
                    cy+=800
                elif h.startswith('2E'):
                    cy-=700
                else:
                    cy+=180
                x=18+520*i
                page.insert_text((x,26),('上轮' if i==0 else '本轮')+'实打    '+layout+'    '+h,
                                 fontname='china-s',fontsize=14)
                page.insert_text((x,45),r['drawingSHA256'],fontsize=8,fontname='cour')
                with pdf.open(plots/f'sheet-{floor}.pdf') as src:
                    px=(vp['paper'][0]+(cx-vp['centre'][0])*vp['scale'])*MM
                    py=src[0].rect.height-(vp['paper'][1]+(cy-vp['centre'][1])*vp['scale'])*MM
                    dx,dy=[v*MM*vp['scale']/2 for v in (w,depth)]
                    page.show_pdf_page(pdf.Rect(x,55,x+484,height-31),src,0,
                                       clip=pdf.Rect(px-dx,py-dy,px+dx,py+dy))
            page.insert_text((18,height-13),'核对稿  ·  实打局部放大，仅供核查，不能据此量图施工。',fontname='china-s',fontsize=10)
        out.save(dest/('门号和书房机位实打对照.pdf' if compact else '门号和楼梯实打对照.pdf'),garbage=4,deflate=True)
    print(now['drawingSHA256'],len(now['issues']),Counter(x[0] for x in log))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('old','new','dest','bundle'):
        parser.add_argument(name,type=Path)
    compare(**vars(parser.parse_args()))
