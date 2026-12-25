"""Read-only comparison of actual AutoCAD runs, with stage-four evidence tables."""
import argparse
from collections import Counter
import math
from pathlib import Path
import json
from shapely.geometry import Polygon, box, LineString, Point
from verify_phase_one import require, digest, read, capture, verify_bundle, SKILL
from verify_phase_two import table, row_text, MM
from verify_phase_three import rows
from p0_equipment import cabinet_sections
from p0_holes import _installed_symbols
from plan_depth_rainwater import extract_rainwater_pipes, _physical_pipes, _iter_model_texts, _norm, _center


def furniture(a,model,original,derivation):
    lines=[]
    for obj in derivation['layerSources']:
        h,layer=obj['handle'],obj['layer']
        if layer not in ('A-家具','A-洁具、厨具'):
            continue
        old,new=original[h],model[h]
        inherit=new.get('inheritance') or {}
        def base(row):
            return (row.get('effectiveBlockName') or row.get('blockName') or '').split('$Y09')[0]
        # Reopened static blocks expose survey geometry as lineworkProfile.
        # A normalized dynamic variant gets a distinct definition and anonymous name.
        fixed=(base(old)==base(new) and old.get('geometry')==(new.get('lineworkProfile') or new.get('geometry'))
               and all(old.get(k)==new.get(k) for k in ('type','blockPosition','blockScale','dynamicParameters',
                        'dynamicProperties','isDynamicBlock','blockRotation','vertices','bounds')))
        valid=new['layer']==layer and new['aci']==256 and new['layerACI']==(254 if layer=='A-家具' else 165)
        lines.append([h,new.get('blockName',new['type']),obj['original'],new['layer'],new['layerACI'],
                      new['aci'],new.get('isDynamicBlock',''),inherit.get('total'),inherit.get('bad'),
                      fixed,valid,obj['reason']])
    table(a.dest,'家具洁厨归层.csv','句柄 名称 源层 成图层 层色 对象色 动态块 可见成员 不继承成员 原位及图形保持 归层正确 依据',lines)
    return dict(layers=Counter(r[3] for r in lines),dynamic=sum(bool(r[6]) for r in lines),
                movedOrChanged=[r[0] for r in lines if not r[9]],wrong=[r[0] for r in lines if not r[10]],
                inheritanceReview=[r[0] for r in lines if r[8] or r[6]!='' and not r[7]])


def machines(a,model,basis,d,prior,report):
    trials,groups,panels=[],[],[]
    sheet=a.audit/'indoor-ac-print.json'
    prints=read(sheet) if sheet.exists() else []
    paper=[]
    for entry in d['equipment']['systems']:
        idx=entry['index']
        h=entry['room']
        sys=basis['indoorAC']['systems'][idx]
        name=sys['rooms'][0]['name']
        key=entry.get('selected')
        ins=[r for r in report['rooms'] if r['slot']==key]
        installed=ins[0] if len(ins)==1 else {}
        candidate=next((c for c in sys['candidates'] if c['slot']==key),{})
        if installed:
            ink=next((r for r in prints if r['block']==installed['block'] and r['pipe']==installed['pipe']),{})
            p=model[installed['pipe']]
            conduit=LineString(p['vertices'])
            leader=model[installed['leader']]
            pin=candidate['hole']
            label=(ink.get('letterInk') or {})
            paper.append([entry['floor'],h,name,candidate['kd'],installed['pipe'],
                          len(p['vertices']),round(conduit.length,3),round(conduit.distance(Point(pin)),3),
                          round(math.dist(leader['grips'][0][:2],pin),3),
                          ink.get('pipePrintVerification','缺纸面实测'),ink.get('kdVerified'),
                          *[label.get(k,{}).get('visibleOtherLayerPixels') for k in ('AC','KD')]])
        groups.append([entry['floor'],h,name,len(entry['trials']),key,candidate.get('kd'),
                       candidate.get('wall'),candidate.get('hole'),*[installed.get(k) for k in
                       ('indoor','sleeve','pipe','block','leader','crossings','bends','pipeVerification')],
                       installed.get('air'),installed.get('gapMM'),installed.get('wallGapMM'),(entry.get('error') or {}).get('reason')])
        for c in entry['trials']:
            trials.append([entry['floor'],h,name,c.get('slot'),c.get('wall'),c.get('hole'),
                           c.get('status'),key is not None and key==c.get('slot'),c.get('reason')])
        old=next(s for s in prior['indoorAC']['systems'] if s['rooms'][0]['handle']==h)
        for section in entry.get('cabinetSections',[]):
            cabinet=Polygon(section['outline'])
            hits=cabinet_sections(model[section['handle']],cabinet.envelope.buffer(1))
            matched=any(cabinet.hausdorff_distance(p)<.1 for p,_ in hits)
            area=lambda choices: round(max((cabinet.intersection(Polygon(c['body'])).area for c in choices),default=0),2)
            panels.append([entry['floor'],h,section['member'],section['evidence']['depthMM'],
                           section['evidence']['heightKnown'],matched,area(old['candidates']),area([candidate] if candidate else [])])
    table(a.dest,'直管与纸面.csv','层 房名句柄 房间 孔号 直管 顶点 长mm 管线偏孔心mm 引注偏孔心mm 纸面 孔号实测 AC其他层像素 KD其他层像素',paper)
    table(a.dest,'逐房机位.csv','层 房名句柄 房名 试排次数 采用方案 孔号 穿墙 室内墙轴孔位 内机 孔实体 管线 外机 引注 穿墙数 弯折数 核验方式 出风向量 接管至孔mm 离内墙面mm 未采用原因',groups)
    table(a.dest,'备选与冲突.csv','层 房名句柄 房名 候选 墙 孔位 状态 采用 说明',trials)
    table(a.dest,'组合柜段.csv','层 房名句柄 柜段路径 深度mm 已知高度 重开轮廓一致 上版相交mm² 本版相交mm²',panels)
    placement=report['outdoorPlacement']
    table(a.dest,'室外机检修净距.csv','层 室外机一 室外机二 最短净距mm 要求mm 合格',
          [[p['floor'],*p['blocks'],round(p['clearanceMM'],3),placement['minimumMM'],p['passed']]
           for p in placement['pairs']])
    return dict(paperVerified=sum(r[9]=='measured_pdf_strokes' and r[10] and r[11:]==[0,0] for r in paper),
                attempts=len(trials),groups=len(groups),units=len(report['rooms']),
                pipes=sum(bool(r['pipe']) for r in report['rooms']),held=[r[1] for r in groups if not r[4]],
                cabinets=panels,minimumGap=min(p['clearanceMM'] for p in placement['pairs']),
                pairs=len(placement['pairs']),outdoors=placement['verified'])


def wet(a,model,depth):
    issues=[]
    symbols,labels=_installed_symbols(list(model.values()),issues)
    lines=[]
    for item in depth['kitchenBathHoles']:
        at=item['point']
        refs=[r['handle'] for r in labels if r['p'] and r['code']==item['code'] and math.dist(r['p'],at)<1]
        actual=[r['handle'] for r in symbols if r['p'] and math.dist(r['p'],at)<1]
        lines.append([item['floor'],item['room'],item['code'],item['wallHandle'],item.get('windowHandle'),
                      at,row_text(actual),row_text(refs),len(refs)==len(actual)==1])
    table(a.dest,'厨卫孔墙窗配对.csv','层 房间 孔号 墙 窗 轴点 实体 引注 唯一匹配',lines)
    heaters=[]
    for unit in depth['waterHeaters']:
        hits=[r['handle'] for r in model.values() if r['layer']=='A-电气专业设备' and r['type']=='AcDbPolyline'
              and r.get('bounds') and math.dist(_center(r['bounds']),unit['center'])<1]
        heaters.append(dict(native=hits,location=unit))
    bath=read(a.audit/'p0-independent.json')['bathroomTopology']
    table(a.dest,'卫生间逐间复核.csv','层 区域 房名句柄 洁具 窗及宿主 孔和引注',
          [[room['floor'],room['id'],row_text(room['sourceLabels']),row_text(room['fixtures']),
            [[w['handle'],w['wall']] for w in room['windows']],room['observedPD1']] for room in bath['rooms']])
    return dict(bathrooms=len(bath['rooms']),bathVerified=bath['verified'],holes=Counter(r[2] for r in lines),unmatched=[r for r in lines if not r[-1]],
                errors=issues,heaters=heaters)


def drainage(a,model,depth,legacy,ac):
    counts={}
    lines=[]
    for version,objects in [('上一阶段',legacy),('本阶段',model)]:
        records=list(objects.values())
        labels=extract_rainwater_pipes(records)
        errors=_physical_pipes(records,labels,depth)
        annotations={p['handle'] for p in labels}
        excluded=[(r['handle'],r['layer'],t) for r,t,*_ in _iter_model_texts(records)
                  if _norm(t) in ('Y1','Y2') and r['handle'] not in annotations]
        circles=[r for r in records if r['type']=='AcDbCircle' and r['layer']=='A-雨水立管']
        remove=circles[0]['handle']
        missing=_physical_pipes([r for r in records if r['handle']!=remove],labels,depth)
        counts[version]=dict(tags=len(labels),circles=len(circles),excluded=len(excluded),errors=errors,
                            deletedInMemory=remove,negativeTest=missing)
        for ph,layer,t in excluded:
            lines.append([version,'排除',None,t,None,None,ph,layer])
        for pipe in depth['rainwaterPipes']:
            pt=pipe['point']
            x,y=depth['floorOrigins'][str(pipe['floor'])]
            refs=[r['handle'] for r in labels if r['tag']==pipe['tag'] and r['anchor'] and math.dist(r['anchor'][:2],pt)<1]
            hits=[r['handle'] for r in circles if math.dist(_center(r['bounds']),pt)<1]
            lines.append([version,'实物核对',pipe['floor'],pipe['tag'],[pt[0]-x,pt[1]-y],
                          row_text(hits),row_text(refs),'A-雨水立管'])
    table(a.dest,'立管实物和图例.csv','版本 分类 层 编号 相对坐标 管圆 引注或表格 图层',lines)
    checks=[]
    for z in depth['drainageZones']:
        pipe,=[r for r in depth['rainwaterPipes'] if r['tag']==z['outlet'] and r['floor']==z['floor']]
        hits=[r for r in model.values() if r['type']=='TDbSymbArrow' and len(r.get('grips',[]))>=2
              and math.dist(r['grips'][0][:2],z['arrowStart'])<1 and math.dist(r['grips'][1][:2],z['arrowEnd'])<1]
        for r in hits:
            p,q=[v[:2] for v in r['grips'][:2]]
            zone=box(*z['bounds'][0],*z['bounds'][1])
            endpoint=pipe['point']
            obstacles=[Polygon(frame['points']) for frame in ac['outdoorPlacement']['frames']]
            axis=LineString([p,q])
            checks.append([z['floor'],z['name'],z['slope'],z['outlet'],r['handle'],p,q,zone.covers(axis),
                           math.dist(p,endpoint)>math.dist(q,endpoint),round(math.dist(q,endpoint),1),
                           any(axis.intersects(o) or o.distance(Point(endpoint))<=55 for o in obstacles),'试排'])
    table(a.dest,'排水分区.csv','层 区 试排坡度 立管 箭头 起点 终点 在分区内 指向立管侧 终点距管心mm 碰外机 状态',checks)
    counts['zones']=len(checks)
    return counts


def details(a,sha,depth):
    """Embed vector clips of the plotted pages, never draw model content."""
    import pymupdf as pdf
    q=a.audit/'plots'
    views=read(q/'viewports.json')
    layouts=read(q/'result.json')['layouts']
    with pdf.open() as target:
        for floor,name in enumerate(layouts,1):
            vp,=[v for v in views[name] if not v['paperSpace'] and v['on']]
            x,y=depth['floorOrigins'][str(floor)]
            page=target.new_page(width=1191,height=842)
            page.insert_text((32,36),f'平面核对    {floor} 层    设备与留洞核对    同版实打局部    未签发    {sha[:16]}',
                             fontsize=16,fontname='china-s',color=(.6,.12,.08))
            with pdf.open(q/f'sheet-{floor}.pdf') as doc:
                def point(u,v):
                    return ((vp['paper'][0]+(x+u-vp['centre'][0])*vp['scale'])*MM,
                            doc[0].rect.height-(vp['paper'][1]+(y+v-vp['centre'][1])*vp['scale'])*MM)
                def show(bounds,area):
                    l,b,r,t=bounds
                    page.show_pdf_page(pdf.Rect(*area),doc,0,clip=pdf.Rect(*point(l,t),*point(r,b)))
                show((-1750,-1700,13950,11550),(16,56,780,766))
                if floor==1:
                    show((9350,3300,13950,10300),(785,58,1175,598))
                    show((5550,7700,7750,11250),(818,605,1150,822))
                else:
                    show((9650,3550,13950,10850),(786,58,1172,604))
                    show((-1100,-970,3880,1230),(790,625,1165,820))
                page.insert_text((32,794),'左图为整层设备位置，右图为实打放大。未排机位保留原家具，屋面及安装净高另核。',
                                 fontsize=12,fontname='china-s')
        target.save(a.dest/'设备与留洞实打放大.pdf',garbage=4,deflate=True)


def verify(a):
    a.dest.mkdir(exist_ok=True,parents=True)
    b=read(a.bundle/'review-basis.json')
    require(verify_bundle(read(a.bundle/'plan.json'),b,a.bundle,SKILL),'bundle')
    q=a.audit
    doc=read(q/'review.json')
    sha=doc['drawingSHA256']
    dwg=Path(doc['drawing'])
    require(sha==digest(dwg),'DWG changed')
    capture(q/'read-0',dwg)
    capture(q/'plots',dwg)
    m=rows(q/'read-0')
    legacy=rows(a.prior/'read-0')
    old=read(a.prior/'source-basis.json')
    require(old['sourceSHA256']==b['sourceSHA256']==doc['sourceSHA256'],'source')
    d=read(a.bundle/'source-derivation.json')
    ac=read(q/'indoor-ac-check.json')
    depth=b['constructionDepth']
    require(ac['drawingSHA256']==sha==read(q/'construction-depth-check.json')['drawingSHA256'],'stale')
    details(a,sha,depth)
    result=dict(drawingSHA256=sha,release=doc['releaseState'],issues=len(doc['issues']),
                furniture=furniture(a,m,rows(q/'p0-original'),d),machines=machines(a,m,b,d,old,ac),
                wet=wet(a,m,depth),rain=drainage(a,m,depth,legacy,ac))
    (a.dest/'设备复核.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for arg in ('audit','prior','bundle','dest'):
        parser.add_argument('--'+arg,required=True,type=Path)
    verify(parser.parse_args())
