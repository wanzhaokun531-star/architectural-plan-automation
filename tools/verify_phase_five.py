"""Read-only verification for the fifth stage. All illustrations use original CAD plot vectors."""
import argparse
import csv
import json
import math
import re
from contextlib import ExitStack
from pathlib import Path
from decimal import Decimal
from collections import Counter
import pymupdf as pdf
from shapely.geometry import LineString, Polygon, box
from shapely.ops import polygonize, unary_union
from verify_phase_one import require, read, digest, capture, verify_bundle, SKILL
from verify_phase_two import table, row_text, MM
from verify_phase_three import rows
from native_title import inserted_title, parts, title_ok, area_ok, area_value, audit_frame


def outline_check(dest,survey,floors,depth):
    results=[]
    original=Decimal(0)
    for floor,sheet in zip(floors,depth['titleAndArea']['sheets'],strict=True):
        lo,hi=floor['bounds']
        origin=floor['origin']
        walls=[r for r in survey.values() if r['type']=='TDbWall' and
               all(lo[i]<=r['wallStart'][i]<=hi[i] for i in range(2))]
        thickness={r['wallTotalWidth'] for r in walls}
        require(len(thickness)==1 and all(r['wallLeft']==r['wallRight'] for r in walls),'offset wall')
        def rel(pt):
            return [round(x-y,4) for x,y in zip(pt,origin)]
        lines=[LineString([rel(w['wallStart']),rel(w['wallEnd'])]) for w in walls]
        hull=unary_union(list(polygonize(unary_union(lines)))).simplify(.01)
        require(not hull.is_empty and hull.is_valid,'no enclosure')
        boundary=hull.buffer(next(iter(thickness))/2,join_style=2)
        extra=[r['handle'] for r,l in zip(walls,lines) if not hull.buffer(.1).covers(l)]
        def texts(g):
            yield g.get('value') or ''
            for c in g.get('children') or ():
                yield from texts(c)
        label=''.join(texts(survey[floor['area']]['geometry']))
        source=Decimal(re.search(r'面积[：:]\s*([0-9.]+)',label)[1])
        original+=source
        require(f'{source:.2f}㎡' in sheet['areaTexts'][0],'floor value')
        zones=[z for z in depth.get('drainageZones',[]) if str(z['floor'])==str(floor['floor'])]
        detail=[]
        for z in zones:
            region=box(*rel(z['bounds'][0]),*rel(z['bounds'][1]))
            detail.append([z['name']+'试排区',region])
        for step in depth.get('outdoorSteps',[]):
            if str(step['floor'])==str(floor['floor']):
                landing=survey[step['landingOutline']]['geometry']
                detail.append(['门廊平台',Polygon([rel(p) for p in landing['vertices']])])
        checks=' / '.join(f'{key} {reg.area/1e6:.3f}，交叠 {reg.intersection(boundary).area/1e6:.3f}'
                           for key,reg in detail)
        results.append([floor['floor'],floor['area'],source,len(walls),round(boundary.area/1e6,4),
                        round(float(source)-boundary.area/1e6,4),row_text(extra),checks,
                        '附属空间边界及计量系数待核，不据此替换源值',boundary.wkt])
    require(f'{original:.2f}㎡' in depth['titleAndArea']['sheets'][0]['areaTexts'][1],'source total')
    table(dest,'面积复算.csv','层 面积源 原图㎡ 墙数 闭合墙外轮廓㎡ 原图减轮廓㎡ 未入闭合墙 附属区及轮廓交叠㎡ 处置 层内相对外轮廓mm',results)
    return dict(sumSource=str(original),sumOutline=round(sum(x[4] for x in results),4))


def audit_sheets(dest,q,model,prior,depth):
    paper=read(q/'read-0/paper.json')
    views=read(q/'plots/viewports.json')
    records=[];frames=[];old_errors=[]
    def fmt(p):
        return f"{p['style']} {p['height']:g} × {p['width']:g}"
    for spec in depth['titleAndArea']['sheets']:
        name=spec['layout']
        vp,=[r for r in views[name] if not r['paperSpace'] and r['on']]
        page=paper[name]
        require(abs(vp['paper'][0]-spec['titleCenterX'])<.05,'viewport')
        old_paper=read(prior/'read-0/paper.json')[name]
        before=rows(prior/'read-0')
        audit_frame(spec,old_paper,list(before.values()),lambda *x:old_errors.append(x))
        with pdf.open(q/'plots'/f"sheet-{spec['layout'][-1]}.pdf") as doc:
            pg=doc[0]
            vectors=pg.get_drawings()
            sizes=[round(v/MM,2) for v in (pg.rect.width,pg.rect.height)]
            for space,items,u,o in [('模型',list(model.values()),spec['titleModelUnitsPerPaperMM'],spec['modelOrigin']),
                                   ('布局',page['texts'],1,[0,0])]:
                def norm(r):
                    return [(r['bounds'][j][k]-o[k])/u for j in range(2) for k in range(2)]
                title=(inserted_title(spec,items) if space=='模型' else
                       next(r for r in items if r['type']=='TDbDrawingName'))
                require(title and title_ok(title,spec['drawingTitle'],'1:100',u),'native title')
                probes=title.get('titleProbe') or {}
                tt=norm(title)
                x=(tt[0]+tt[2])/2
                require(probes.get('verified') and abs(x-vp['paper'][0])<.1,'edit or centering')
                lines=[d['rect'] for d in vectors if abs(d['rect'].x0/MM-tt[0])<.2 and
                       abs((pg.rect.height-(d['rect'].y0+d['rect'].y1)/2)/MM-tt[1])<.2 and
                       10<d['rect'].width/MM<tt[2]-tt[0] and .2<d['rect'].height/MM<1.2]
                require(len(lines)==1,'plotted native underline')
                groups=[title]
                for txt in spec['areaTexts']:
                    row,=[r for r in items if r['type']=='TDbText' and r.get('bounds')
                          and area_value(r)==txt and abs(norm(r)[1]-tt[1])<20]
                    require(area_ok(row,u),'font or superscript')
                    groups.append(row)
                for i,r in enumerate(groups):
                    x0,y0,x1,y1=norm(r)
                    rect=pdf.Rect(x0*MM,pg.rect.height-y1*MM,x1*MM,pg.rect.height-y0*MM)
                    paths=[p for p in vectors if rect.intersects(p['rect']) and 'PUB_DIM' not in (p.get('layer') or '')]
                    require(paths and abs((x0+x1)/2-x)<.1,'paper or center')
                    records.append([name,space,r['handle'],r['type'],area_value(r) if i else spec['drawingTitle'],
                                    ' / '.join(fmt(dict(p,height=p['height']/u)) for p in parts(r)),
                                    round((x0+x1)/2,3),round(x-vp['paper'][0],4),round(y1-y0,3),
                                    probes.get('verified') if not i else '实测上标',len(paths),
                                    round(lines[0].width/MM,3) if not i else ''])
                blocks=list(model.values()) if space=='模型' else page['blocks']
                for prefix in ('PLAN_TITLEBLOCK_','PLAN_DEPTH_STRIP_'):
                    r,=[r for r in blocks if (r.get('blockName') or '').startswith(prefix)
                        and -1<=norm(r)[1]<8]
                    fields=r.get('blockTexts') or r.get('texts',[])
                    green=''.join(p['value'] for p in r.get('blockParts',r.get('parts',[])) if p.get('aci')==3 and p.get('value'))
                    if prefix=='PLAN_TITLEBLOCK_':
                        require(any('原图合计' in field and '待核' in field for field in fields),'pending total')
                    frames.append([name,space,r['handle'],r.get('blockName'),r['layer'],sizes,
                                   [round(v,3) for v in norm(r)],green,
                                   ' / '.join(s for s in fields if '120' in s or '合计' in s or '面积' in s),
                                   row_text([s for s in fields if s in [name,spec['drawingTitle'],'1:100','待核']])])
    require(len(records)==14 and len(frames)==12,'sheet coverage')
    table(dest,'图名与建筑面积.csv','图号 空间 句柄 类型 内容 字体字高及宽度 中心Xmm 图名偏主视口mm 组元外框高mm 试改或上标 纸面对应区域路径数 实打下划线宽mm',records)
    table(dest,'图框说明栏.csv','图号 空间 句柄 块名 图层 纸张mm 归一化边界mm 绿色字段 孔径或面积 图签字段',frames)
    return dict(titleEdits=sum(r[9] is True for r in records),groups=len(records),priorIssues=old_errors)

def value(r):
    return ''.join(p.get('value') or '' for p in r.get('parts',[]))


def history_plots(dest,edits,base,q):
    """Compare the same model window in both real plot sets, 4 cases per page."""
    with pdf.open() as doc, ExitStack() as stack:
        pages={p:stack.enter_context(pdf.open(p)) for root in (base,q)
               for p in (root/'plots').glob('sheet-*.pdf')}
        for i,e in enumerate(edits):
            if i%4==0:
                page=doc.new_page(width=1191,height=842)
                page.insert_text((32,34),'原第五稿    局修位置回放',fontsize=16,fontname='china-s')
                page.insert_text((609,34),'第五阶段    同一测区实打    仅供核对',fontsize=16,fontname='china-s')
            y=53+i%4*193
            x0,y0=map(float,e[6].split(','))
            page.insert_text((32,y+10),f'{e[0]}    {e[2]}    {e[3]}    →    {e[7]}      {e[-1]}',
                             fontsize=12,fontname='china-s',color=(.56,.22,.12))
            for left,folder in [(32,base),(609,q)]:
                vs=read(folder/'plots/viewports.json')
                candidates=[(k,r) for k,items in vs.items() for r in items if r['on'] and not r['paperSpace']]
                k,v=min(candidates,key=lambda t:math.dist(t[1]['centre'],[x0,y0]))
                require(v['twist']==0 and abs(v['scale']-.01)<1e-8,'plan view')
                src=pages[folder/'plots'/f'sheet-{k[-1]}.pdf']
                x,z=[(p+(a-b)*v['scale'])*MM for p,a,b in zip(v['paper'],[x0,y0],v['centre'])]
                t=src[0].rect.height-z
                area=pdf.Rect(x-83,t-24.6,x+83,t+24.6)
                page.show_pdf_page(pdf.Rect(left,y+17,left+545,y+179),src,0,clip=area)
        doc.save(dest/'局修实打回放.pdf',deflate=True,garbage=4)


def history(dest,records,base,model,basis,plan,src,depth,q):
    from plan_drawing_scope import dimension_matches
    old=rows(base/'read-0')
    old_dims=read(base/'source-basis.json')['dimensions']
    dims={d['key']:d for d in basis['dimensions']}
    edits=[]
    def center(row):
        return [sum(z)/2 for z in zip(*row['bounds'])]
    def coords(pt):
        return ','.join(str(round(v,2)) for v in pt)
    for line in records:
        if not line[5].startswith('局修'):
            continue
        job=json.loads(line[11])
        prev=old[job['handle']]
        cat=line[8]
        anchor=''
        if cat=='shortValuePlacements':
            spec,=[d for d in old_dims if dimension_matches(prev,d)]
            key=spec['key']
            new=dims['1-step-1-depth' if key=='entry-depth' else key]
            row,=[r for r in model.values() if r['type']=='TDbDimension2' and dimension_matches(r,new)]
            k=int(spec['orientation']=='vertical')
            def segments(r):
                n=len(r['dimensionValues'])
                g=r['grips']
                return [(*sorted([g[i+2][k],g[i+3][k]]),g[n+3+i]) for i in range(n)]
            a,b,prior=segments(prev)[job['index']-len(prev['dimensionValues'])-3]
            current=[(lo,hi,pt) for lo,hi,pt in segments(row) if min(b,hi)-max(a,lo)>.5]
            require(current,'no current segment')
            same=len(current)==1 and abs(current[0][0]-a)<.5 and abs(current[0][1]-b)<.5
            status='原测段重排' if same else '测站变化，按新链重排'
            name=key+' '+coords([a,b])
            now=' / '.join(coords(pt) for _,_,pt in current)
            anchor=' / '.join(coords([lo,hi]) for lo,hi,_ in current)
        elif cat=='rooms':
            name=job['name']
            prior=center(prev)
            row=min((r for r in model.values() if r['layer']=='A-房间名称' and value(r)==name),
                    key=lambda r:math.dist(prior,center(r)))
            require(math.dist(prior,center(row))<2500,'room')
            now=coords(center(row))
            status='按本房重新定位'
        else:
            require(cat=='elevationTextMoves','job')
            name=job['value']
            prior=prev['grips'][3]
            row=min((r for r in model.values() if r['type']=='TDbSymbElevation' and value(r)==name),
                    key=lambda r:math.dist(r['grips'][0],job['anchor']))
            require(math.dist(row['grips'][0],job['anchor'])<500,'datum')
            anchor=coords(job['anchor'])+' → '+coords(row['grips'][0])
            now=coords(row['grips'][3])
            status='按现标高点复核文字'
        edits.append([line[0],line[5],line[6],job['handle'],name,coords(job['from']),coords(prior),
                      row['handle'],anchor,now,status])
    table(dest,'局修回放.csv','序号 来源 项目 旧句柄 对象或测段 局修前 旧稿实测 新句柄 新测段或标高点变化 新稿文字实测 处理',edits)
    authorized={r['h'] for r in plan['retire']+plan['rooms']}|{r['handle'] for r in plan['columnReplacements']}
    for sheet in depth['titleAndArea']['sheets']:
        authorized.update([sheet['titleSourceHandle'],sheet['areaSourceHandle']])
    missing=src.keys()-model.keys()
    require(missing==authorized,f'source difference {missing^authorized}')
    retired=[[line[0],line[10],src[line[10]]['type'],src[line[10]]['layer'],line[10] in missing]
             for line in records if line[1]=='5.3']
    table(dest,'旧图退出.csv','序号 源句柄 类型 原图层 已授权且已退出',retired)
    history_plots(dest,edits,base,q)
    groups=Counter(item[1] for item in edits)
    require(groups=={'局修自动建议':7,'局修额外指定':21} and len(retired)==34 and all(x[-1] for x in retired),'history')
    return dict(origins=groups,placement=Counter(e[-1] for e in edits),retired=len(retired),authorized=len(missing))


def leaders(dest,base,model,bounds):
    data=[]
    lo,hi=bounds
    for title,items in [('原第五稿',rows(base/'read-0')),('第五阶段',model)]:
        for h,r in items.items():
            if r['type'] not in ('TDbSymbComposing','TDbSymbMultiLeader'):
                continue
            s=value(r)
            if not re.search('^(PD|KD|Y)[1-9]|踏步',s):
                continue
            g=r['grips']
            a,b,c=g[:3]
            if '踏步' in s:
                a,b,c=c,a,b
            if not all(lo[i]<=a[i]<=hi[i] for i in range(2)):
                continue
            data.append([title,h,s,row_text(a),row_text(b),row_text(c),round(math.dist(a,b)/100,2),
                         round((math.dist(a,b)+math.dist(b,c))/100,2)])
    table(dest,'首层引线.csv','稿次 句柄 名称 起点 转点 横段端 斜段mm 折线至横段端mm',data)


def clips(dest,base,q):
    with pdf.open() as doc:
        for i,area,name in [
                (1,(580,243,714,446),'东侧厨卫及客厅'),
                (1,(394,184,541,310),'北侧餐厅'),
                (1,(355,474,631,625),'南侧雨水、台阶及门廊'),
                (1,(350,731,570,820),'图名及建筑面积'),
                (1,(868,548,1012,692),'图例说明栏'),
                (1,(994,77,1185,353),'图框及指标栏'),
                (2,(519,376,602,432),'卫生间门号与邻门线条，仍需处理'),
                (3,(519,376,602,432),'卫生间门号与邻门线条，仍需处理')]:
            page=doc.new_page(width=1191,height=842)
            page.insert_text((38,47),f'平面核对    {i} 层    {name}    同尺度实打对照    仅供核对',
                             fontsize=18,fontname='china-s')
            for x,label,folder in [(38,'原第五稿',base),(614,'第五阶段',q)]:
                page.insert_text((x,85),label,fontsize=15,fontname='china-s',color=(.53,.16,.08))
                with pdf.open(folder/'plots'/f'sheet-{i}.pdf') as src:
                    page.show_pdf_page(pdf.Rect(x,104,x+540,805),src,0,clip=pdf.Rect(*area))
        doc.save(dest/'同尺度实打对照.pdf',garbage=4,deflate=True)


def main():
    parser=argparse.ArgumentParser()
    for name in ['audit','prior','base','bundle','csv','survey','inputs','dest']:
        parser.add_argument('--'+name,type=Path,required=True)
    a=parser.parse_args()
    dest=a.dest
    dest.mkdir(exist_ok=True,parents=True)
    q=a.audit
    review=read(q/'review.json')
    dwg=Path(review['drawing'])
    require(digest(dwg).upper()==review['drawingSHA256'].upper(),'sha')
    capture(q/'read-0',dwg)
    capture(q/'plots',dwg)
    plan=read(a.bundle/'plan.json')
    b=read(a.bundle/'review-basis.json')
    require(verify_bundle(plan,b,a.bundle,SKILL),'bundle')
    depth=b['constructionDepth']
    floors=read(a.inputs)['floors']
    model=rows(q/'read-0')
    report=dict(drawing=dwg.name,sha256=digest(dwg),audit=str(q),release=review['releaseState'])
    report['sheets']=audit_sheets(dest,q,model,a.prior,depth)
    survey={r['handle']:r for r in read(a.survey)['objects']}
    report['area']=outline_check(dest,survey,floors,depth)
    with a.csv.open(encoding='utf-8-sig',newline='') as fh:
        records=list(csv.reader(fh))[1:]
    report['history']=history(dest,records,a.base,model,b,plan,rows(q/'p0-original'),depth,q)
    leaders(dest,a.base,model,floors[0]['bounds'])
    clips(dest,a.base,q)
    (dest/'实测.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(report)


if __name__=='__main__':
    main()
