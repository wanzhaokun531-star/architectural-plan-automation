"""Read-only comparison of the signed project decisions against native models and plots."""
from argparse import ArgumentParser
from collections import Counter
from math import dist
from pathlib import Path

import pymupdf as pdf
from shapely.geometry import box
from verify_phase_seven import compare, read, rows, require, table, digest, MM


def middle(bounds):
    return [(x+y)/2 for x,y in zip(*bounds)][:2]


def texts(r):
    return [t['value'] for t in r.get('parts',[]) if t.get('value') and t.get('visibleForPlot',True)]


def one(items,why):
    items=list(items)
    require(len(items)==1,why)
    return items[0]


def project_geometry(dest,model,source,depth,project):
    cols=[r for r in model.values() if r['type']=='TDbColumn']
    out=[]
    for h in project['sourcePolicy']['columnOutlines']:
        a=source[h]['bounds']
        col=one((r for r in cols if dist(middle(a),middle(r['bounds']))<.05),h)
        require(all(dist(x[:2],y[:2])<.05 for x,y in zip(a,col['bounds'])),h)
        out.append([h,col['handle'],*[round(v-u,3) for u,v in zip(*a)][:2]])
    table(dest,'柱截面.csv','源轮廓 成图柱 宽mm 深mm',out)
    require(len(out)==len(cols)==6,'column scope')
    circles=[r for r in model.values() if r['type']=='AcDbCircle']
    arrows=[r for r in model.values() if r['type']=='TDbSymbArrow']
    origins={int(f['floor']):f['origin'] for f in project['floors']}
    pipes={}
    for item in depth['rainwaterPipes']:
        f=int(item['floor'])
        c=one((r for r in circles if dist(r['center'][:2],item['point'])<.05),'rainwater')
        pipes[f,item['tag']]=c
    require(len(pipes)==6,'rainwater scope')
    out=[]
    for z in depth['drainageZones']:
        floor=int(z['floor'])
        tag=z['outlet']
        c=pipes[floor,tag]
        pt=c['center'][:2]
        rel=[x-y for x,y in zip(pt,origins[floor])]
        ref=[x-y for x,y in zip(pipes[1,tag]['center'],origins[1])]
        arrow=one((r for r in arrows if dist(r['grips'][0][:2],z['arrowStart'])<.05),'slope')
        start,end=[g[:2] for g in arrow['grips'][:2]]
        require(texts(arrow)==[z['slope']] and dist(rel,ref)<.05 and dist(end,pt)<dist(start,pt)
                and dist(end,z['arrowEnd'])<.05,'outlet or slope')
        out.append([floor,z['name'],tag,c['handle'],*rel,arrow['handle'],z['slope'],
                    round(dist(start,pt)),round(dist(end,pt))])
    table(dest,'立管与坡向.csv','层 部位 管号 管柄 相对X 相对Y 箭头 坡率 起点至管mm 终点至管mm',out)
    out=[]
    for hole in depth['kitchenBathHoles']:
        p=hole['point']
        code=hole['code']
        lead=one((r for r in model.values() if r['type']=='TDbSymbComposing' and texts(r)==[code]
                  and dist(r['grips'][0][:2],p)<.1),code)
        block=one((r for r in model.values() if r['type']=='AcDbBlockReference'
                   and 'A$C17957AA0' in r.get('blockName','') and dist(middle(r['bounds']),p)<.1),code)
        wall=model[hole['wallHandle']]
        along=int(abs(wall['wallStart'][0]-wall['wallEnd'][0])<.05)
        if code=='PD1':
            label=hole['windowHandle']
            win=model[label]
            axis=middle(win['grips'][1:3])
            top=win['openingWinSill']+win['openingHeight']
        elif code=='PD2':
            label='热水器'
            axis=depth['waterHeaters'][0]['center']
            top=''
        else:
            label='灶台 1D0C'
            axis=middle(model['1D0C']['bounds'])
            top=''
        delta=abs(axis[along]-middle(block['bounds'])[along])
        require(delta<1 and abs(wall['wallStart'][1-along]-p[1-along])<.05,'Hole axis')
        out.append([hole['floor'],code,block['handle'],lead['handle'],hole['wallHandle'],label,round(delta,3),top])
    require(Counter(r[1] for r in out)==Counter(PD1=5,PD2=1,PD3=1),'PD scope')
    table(dest,'厨卫孔位.csv','层 孔号 孔块 引注 墙 定位对象 沿墙偏差mm 窗顶距本层地面mm',out)
    # These are measured projections, not adopted area coefficients.
    out=[]
    for f,h in zip(project['floors'],['1885','270D','2889']):
        walls=[r for r in source.values() if r['type']=='TDbWall'
               and all(lo<=x<=hi for lo,x,hi in zip(f['bounds'][0],r['wallStart'],f['bounds'][1]))]
        pts=[r[k] for r in walls for k in ('wallStart','wallEnd')]
        require({r['wallTotalWidth'] for r in walls}=={200},'wall width')
        span=[max(p[k] for p in pts)-min(p[k] for p in pts)+200 for k in range(2)]
        raw=source[h]['bounds']
        platform=box(*raw[0][:2],*raw[1][:2])
        figure=float(depth['titleAndArea']['sheets'][int(f['floor'])-1]['areaTexts'][0].split('：')[1].rstrip('㎡'))
        total=(span[0]*span[1]+platform.area)/1e6
        out.append([f['floor'],*span,h,round(platform.area/1e6,3),round(total,3),figure,round(total-figure,3)])
    table(dest,'外包矩形对照.csv','层 外包宽mm 外包深mm 外挑轮廓 外挑矩形㎡ 两矩形之和㎡ 图载㎡ 矩形和减图载㎡',out)


def check(old,new,bundle,source,dest):
    compare(old,new,dest,bundle)
    report=read(new/'review.json')
    p0=read(new/'p0-independent.json')
    model=rows(new/'read-0')
    originals={r['handle']:r for r in read(source)['objects']}
    require(digest(source)==p0['surveySHA256'] and report['drawingSHA256']==p0['drawingSHA256'],'survey')
    require(report['counts']=={'p0-design-decision-pending':3}
            and {t['object'] for t in report['issues']}=={'原图','构件','设备'}
            and not report['diagnosticPreview']['publishable'] and not report['verified'],'approval gate')
    evidence=read(bundle/'p0-evidence.json')
    adopted=p0['openingPrefixAudit']['1652']
    require(adopted['side']=='exterior' and adopted['adopted'] and adopted['ordinaryApproval']=='M0924'
            and adopted['native']=='M0924' and adopted['labels']==['M0924'],'door')
    before=rows(old/'read-0')
    require(before==model,'Geometry changed in a confirmation-only run')
    require(len([t for t in model.values() if t['type']=='TDbOpening'])==46,'opening count')
    require(report['paperCollision']['status']=='已通过','paper collisions')
    require(len(read(new/'indoor-ac-print.json'))==11,'AC print scope')
    require(digest(Path(report['diagnosticPreview']['path']))==report['diagnosticPreview']['sha256'],'PDF hash')
    require(read(new/'host-exit-events.json')['summary']['normalExits']==4,'review sessions')
    frames=[]
    for i in range(1,4):
        name=f'sheet-{i}.pdf'
        with pdf.open(old/'plots'/name) as left, pdf.open(new/'plots'/name) as right:
            a,b=[doc[0].get_pixmap(dpi=300,colorspace=pdf.csGRAY) for doc in (left,right)]
            require((a.width,a.height)==(b.width,b.height),'sheet size')
            changed=0 if a.samples==b.samples else sum(x!=y for x,y in zip(a.samples,b.samples))
            frames.append([name,a.width,a.height,changed,digest(new/'plots'/name)])
    table(dest,'三幅实打复核.csv','文件 300dpi宽 300dpi高 变化像素数 本轮PDF摘要',frames)
    print('Pixel changes',[r[3] for r in frames])
    depth=read(bundle/'review-basis.json')['constructionDepth']
    project=read(bundle.parent/'project10'/'inputs.json')
    project_geometry(dest,model,originals,depth,project)
    levels=[]
    markers=[r for r in model.values() if r['type']=='TDbSymbElevation']
    for item in evidence['datums']:
        r=one((t for t in markers if dist(t['grips'][0][:2],item['point'])<.05),item['location'])
        val=float(item['value'])
        require(len(texts(r))==1 and float(texts(r)[0].replace('%%P','').replace('±',''))==val,'datum')
        if not item['location'].endswith('室内'):
            require(item['basis']=='user-confirmed' and digest(Path(item['recordFile']))==item['recordSHA256'],'decision')
        levels.append([item['floor'],item['location'],r['handle'],*item['point'],item['offsetMM'],
                       texts(r)[0].replace('%%P','±'),item['basis']])
    require(len(levels)==len(markers)==9,'datum count')
    table(dest,'完成面重开.csv','层 位置 图元 X Y 相对本层mm 重开文字 依据',levels)
    step,=depth['outdoorSteps']
    points={row[1]:float(row[6].replace('±','')) for row in levels}
    rise=(points['门廊']-points['室外地坪'])*1000
    require(step['risers']==3 and rise==450 and step['treadLines']==2,'step')
    table(dest,'门廊台阶.csv','门廊m 室外m 总高mm 级数 等分高mm 踏面宽mm 平台进深mm',
          [[points['门廊'],points['室外地坪'],rise,step['risers'],rise/step['risers'],
            step['treadWidthMM'],round(step['landingDepthMM'],2)]])
    plots=new/'plots'
    layouts=read(plots/'result.json')['layouts']
    with pdf.open() as out:
        for floor,caption,centre,size in [(1,'门廊和室外地坪',[245800,-20450],(14800,6250)),
                (2,'二层两处阳台',[243800,-53600],(9700,5500)),
                (3,'三层两处露台和外门 1652',[243800,-86100],(9700,8100))]:
            sheet=layouts[floor-1]
            vp=one((t for t in read(plots/'viewports.json')[sheet] if not t['paperSpace'] and t['on']),sheet)
            with pdf.open(plots/f'sheet-{floor}.pdf') as original:
                page=out.new_page(width=840,height=60+800*size[1]/size[0])
                x,y=[(b+(u-v)*vp['scale'])*MM for u,v,b in zip(centre,vp['centre'],vp['paper'])]
                y=original[0].rect.height-y
                w,h=[n*vp['scale']*MM/2 for n in size]
                page.show_pdf_page(pdf.Rect(20,42,820,page.rect.height-18),original,0,clip=pdf.Rect(x-w,y-h,x+w,y+h))
                page.insert_text((20,26),sheet+'  '+caption+'  核对稿局部',fontname='china-s',fontsize=14)
                page.insert_text((507,26),report['drawingSHA256'],fontname='cour',fontsize=8)
        out.save(dest/'本轮确认部位实打.pdf',garbage=4,deflate=True)
    print(report['counts'],len(model),len(markers),report['drawingSHA256'])


if __name__=='__main__':
    ap=ArgumentParser()
    for name in ('old','new','bundle','source','dest'):
        ap.add_argument(name,type=Path)
    check(**vars(ap.parse_args()))
