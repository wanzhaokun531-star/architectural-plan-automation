"""Export read-only Stage 2 evidence from real CAD outputs. Never edits DWG or plan files."""
import argparse
import csv
import json
from pathlib import Path
from statistics import median
import pymupdf as pdf
from verify_phase_one import (SKILL, capture, read, digest, inspect, measurements, verify_bundle,
                              repair_and_generation, require)
from grid_audit import audit_grid, verify_nodes

MM=72/25.4
SIDES={'north':'北','south':'南','west':'西','east':'东'}


def row_text(xs):
    return ' / '.join(str(round(v,3)) if type(v) is float else str(v) for v in xs)


def table(dest,name,header,rows):
    with (dest/name).open('w',encoding='utf-8-sig',newline='') as fh:
        writer=csv.writer(fh)
        writer.writerow(header.split())
        writer.writerows(rows)


def plot_metrics(pg,viewport,grid):
    # A vector PDF can contain short dots as well as long dashes. Measure
    # start-to-start spacing of interior dashes on the leftmost full-height axis.
    x=grid['sides']['west']['edge']
    target=(viewport['paper'][0]+(x-viewport['centre'][0])*viewport['scale'])*MM
    paths=[p['rect'] for p in pg.get_drawings() if p.get('width') and p['width']<.18
           and abs(p['rect'].x0-target)<.5 and p['rect'].width<.1 and p['rect'].height>5*MM]
    paths.sort(key=lambda r:r.y0)
    steps=[(b.y0-a.y0)/MM for a,b in zip(paths[1:-1],paths[2:-1])]
    return dict(paperX=target/MM,dashCount=len(paths),intervals=steps,
                typicalMM=median(steps) if steps else None)


def details(plots,ledger,dest,sha):
    viewports=read(plots/'viewports.json')
    receipts=read(plots/'result.json')
    checks={}
    with pdf.open() as doc:
        for level,g in ledger['levels'].items():
            name=g['layout']
            index=receipts['layouts'].index(name)+1
            source=plots/f'sheet-{index}.pdf'
            vp=next(v for v in viewports[name] if not v['paperSpace'] and v['on'])
            def point(x,y):
                return ((vp['paper'][0]+(x-vp['centre'][0])*vp['scale'])*MM,
                        pg.rect.height-(vp['paper'][1]+(y-vp['centre'][1])*vp['scale'])*MM)
            with pdf.open(source) as sheet:
                pg=sheet[0]
                checks[name]=plot_metrics(pg,vp,g)
                west,south,east,north=[g['sides'][key]['edge'] for key in ('west','south','east','north')]
                bounds=[(west-1150,north-1200,east+1150,north+6250),
                        (west-1150,south-6250,east+1150,south+1250),
                        (west-6250,south-1100,west+1450,north+1100),
                        (east-1450,south-1100,east+6250,north+1100)]
                for i in range(2):
                    page=doc.new_page(width=1191,height=842)
                    page.insert_text((30,26),name+'   轴网及三道尺寸    实打放大核对    未签发    '+sha[:12],
                                     fontsize=14,fontname='china-s',color=(.65,.08,.06))
                    for j in range(2):
                        a,b,c,d=bounds[2*i+j]
                        clip=pdf.Rect(*point(a,d),*point(c,b))
                        target=(pdf.Rect(38,63+392*j,1153,428+392*j) if i==0 else
                                pdf.Rect(24+j*579,60,585+j*579,822))
                        page.insert_text((target.x0,target.y0-8),('北侧','南侧','西侧','东侧')[2*i+j],
                                         fontsize=12,fontname='china-s')
                        page.show_pdf_page(target,sheet,0,clip=clip)
        doc.save(dest/'三层四侧实打局部.pdf',garbage=4,deflate=True)
    return checks


def main():
    parser=argparse.ArgumentParser()
    for arg in ('bundle','prior','audit','dest'):
        parser.add_argument('--'+arg,type=Path,required=True)
    a=parser.parse_args()
    a.dest.mkdir(parents=True,exist_ok=True)
    basis=read(a.bundle/'review-basis.json')
    plan=read(a.bundle/'plan.json')
    require(verify_bundle(plan,basis,a.bundle,SKILL),'bundle')
    grid=read(a.bundle/'source-expectations.json')['grid']
    source=read(basis['sourceSurvey'])
    source['sourceSHA256']=basis['sourceSHA256']
    old,_=inspect(a.prior,source)
    new,model=inspect(a.audit,source)
    result=audit_grid(grid,list(model.values()))
    original=read(a.audit/'grid-readback.json')
    require(original['drawingSHA256']==new['sha'] and original['issues']==result['issues'],'different readback')
    drawing=Path(new['drawing'])
    _,generation,writer=repair_and_generation(drawing)
    require(generation['drawingSHA256']==new['sha'],'drawing mismatch')
    receipt=read(writer/'receipt.json')
    require(digest(writer/'node-tests.json')==receipt['products']['node-tests.json'],'node test identity')
    require(receipt['workerSHA256']==digest(SKILL/'tools/SourcePlan.dll'),'module')
    node=verify_nodes(read(writer/'node-tests.json'),result['dimensions'])
    raw=measurements(plan['dimensions'],model,read(writer/'written.json'))
    table(a.dest,'三层四侧轴位.csv','图幅 侧别 轴号 定位角色 轴位mm 依据句柄 构件服务范围 轴线起止 本侧显号 本侧第二道 圈心距前圈mm 侧移mm 圈号句柄 轴线句柄',[
        [x['layout'],SIDES[side],g.get('number','无号'),g['role'],g['station'],row_text(g['handles']),
         row_text(g['service']),row_text(x['ends']),'是' if side in g['visible'] else '否',
         '是' if side in g['measured'] else '否',lab.get('spacing'),lab.get('shift'),lab.get('handle'),
         row_text(r['handle'] for r in x['actual'])]
        for x in result['axes'] for g in [x['expected']]
        for side in (('south','north'),('west','east'))[g['dim']]
        for lab in [next((r for r in result['labels'] if r['layout']==x['layout'] and
                     r['side']==side and r['station']==g['station']),{})]])
    table(a.dest,'测站差异.csv','图幅 侧别 道次 句柄 基线mm 应有测站mm 重开测站mm 缺少 多出 实测各段mm 闭合合计mm',[
        [d['layout'],SIDES[d['side']],d['tier'],d['handle'],d['baseline'],
         *[row_text(d[k]) for k in ('expected','actual','missing','extra','values')],round(sum(d['values']),3)]
        for d in result['dimensions']])
    table(a.dest,'DOTE属性.csv','图幅 句柄 图层 轴号 比例 全局比例 模式长度 模型节距mm 层色 实体颜色 起点 终点',[
        [a['layout'],r['handle'],r['layer'],a['expected'].get('number','无号'),r['linetypeScale'],
         r['dbLtscale'],r['linetypePatternLength'],r['linetypeScale']*r['dbLtscale']*r['linetypePatternLength'],
         r['layerACI'],r['aci'],*[row_text(p) for p in r['vertices']]]
        for a in result['axes'] for r in a['actual']])
    paper=details(a.audit/'plots',grid,a.dest,new['sha'])
    data=dict(old=old,current=new,sharedNodes=node,measurements=raw,paper=paper,
              program=receipt['workerSHA256'],registration=grid['registration'],
              columns=grid['columnPairs'],readback=result)
    (a.dest/'轴网复验.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    print(old['checks'],new['checks'],node, result['issues'],paper)


if __name__=='__main__':
    main()
