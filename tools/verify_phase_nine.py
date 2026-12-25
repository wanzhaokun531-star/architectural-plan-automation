"""Reconcile a living-room front trial from the actual CAD model and plotted strokes."""
from argparse import ArgumentParser
from pathlib import Path
import csv
from math import dist
from shapely.geometry import LineString, Polygon
import pymupdf as pdf

from verify_phase_seven import compare, read, rows, require, table, digest, MM
from verify_phase_eight import rectangle


def crops(dest,old,new,room,window):
    with pdf.open() as out:
        for label,anchor,width,height in [('客厅及入口',room,9000,6800),('南窗东端',window,3600,2940)]:
            page=out.new_page(width=1130,height=545)
            for k,q in enumerate([old,new]):
                x=18+565*k
                plots=q/'plots'
                meta=read(plots/'result.json')
                sheet=meta['layouts'][0]
                vp,=[t for t in read(plots/'viewports.json')[sheet] if t['on'] and not t['paperSpace']]
                page.insert_text((x,25),('上轮' if not k else '本轮')+'实打    '+sheet+'    '+label,
                                 fontname='china-s',fontsize=14)
                page.insert_text((x,43),meta['sourceSHA256'],fontname='cour',fontsize=8)
                with pdf.open(plots/'sheet-1.pdf') as src:
                    a,b=anchor
                    px=(vp['paper'][0]+(a-vp['centre'][0])*vp['scale'])*MM
                    py=src[0].rect.height-(vp['paper'][1]+(b-vp['centre'][1])*vp['scale'])*MM
                    dx,dy=[dim*vp['scale']*MM/2 for dim in [width,height]]
                    page.show_pdf_page(pdf.Rect(x,53,x+529,504),src,0,
                                       clip=pdf.Rect(px-dx,py-dy,px+dx,py+dy))
            page.insert_text((18,527),'核对稿    正面机位仅供试排，立面、支承、检修及冷凝水另核。局部放大不可量图施工。',
                             fontname='china-s',fontsize=11)
        out.save(dest/'客厅机位实打对照.pdf',garbage=4,deflate=True)


def check_openings(path,model,dest):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        baseline=list(csv.DictReader(stream))
    actual={h for h,t in model.items() if t.get('openingLabel')}
    require(len(actual)==len(baseline)==46 and actual=={t['原图句柄'] for t in baseline},'Opening scope')
    result=[]
    for t in baseline:
        h=t['原图句柄']
        r=model[h]
        w,height=float(t['原洞宽(mm)']),float(t['原洞高(mm)'])
        note=t['图旁说明高度(mm)']
        offset='有差异' if note and float(note)!=height else '相同' if note else '无旁注'
        require(abs(r['openingWidth']-w)<.05 and abs(r['openingHeight']-height)<.05
                and r['openingLabel']==t['核对稿编号'] and r['openingTextHeight']==2.5,h)
        result.append([t['楼层'],h,w,height,note,offset,r['openingWidth'],r['openingHeight'],r['openingLabel']])
    table(dest,'旁注与原洞口.csv','层 源句柄 原宽 原高 旁注高 旁注比较 重开宽 重开高 重开编号',result)
    print('Opening register',digest(path),len(result),sum(r[5]=='有差异' for r in result))


def check(old,new,dest,bundle,register):
    compare(old,new,dest,bundle)
    now=read(new/'review.json')
    preview=now['diagnosticPreview']
    require(now['counts']=={'p0-design-decision-pending':4,'p0-opening-type-unverified':1,'p0-datum-source':1}
            and now['paperCollision']['status']=='已通过' and now['releaseState']=='rejected'
            and preview['publishable'] is False and digest(Path(preview['path']))==preview['sha256'],
            'Unexpected open issues or release status')
    with pdf.open(preview['path']) as doc:
        require(len(doc)==3,'Missing diagnostic sheet')
    ac=read(new/'indoor-ac-check.json')
    require(ac['drawingSHA256']==now['drawingSHA256'],'Wrong indoor readback')
    before,model=rows(old/'read-0'),rows(new/'read-0')
    check_openings(register,model,dest)
    require(all(model[h]==t for h,t in before.items() if t.get('openingLabel')),'Existing opening changed')
    def pairs(data):
        return {tuple(r['handle'] for r in t['roomList']):t for t in data['rooms']}
    old_pairs=pairs(read(old/'indoor-ac-check.json'))
    new_pairs=pairs(ac)
    require(len(old_pairs)==10 and len(ac['rooms'])==len(new_pairs)==11
            and set(new_pairs)-set(old_pairs)=={('2388',)},'Equipment scope')
    for key,prior in old_pairs.items():
        for part in ('indoor','block','sleeve','pipe','leader'):
            left,right=before[prior[part]],model[new_pairs[key][part]]
            require(all(left.get(k)==right.get(k) for k in (set(left)|set(right))-{'handle','authoringHandle'}),
                    f'Existing AC changed {key} {part}')
    for h in ('238A','2297','228A','2ED0','2E9B','99','EEC','1238','5E','5D'):
        a,b=before[h],model[h]
        require(all(a.get(k)==b.get(k) for k in (set(a)|set(b))-{'authoringHandle'}),'Unplanned change '+h)
    basis=read(bundle/'review-basis.json')
    policy=basis['indoorAC']
    trial,=policy['frontTrials']
    require(trial['scope']=='candidate' and trial['rootSourceSHA256']==now['sourceSHA256']
            and any(t['code']=='front-trial' and t['handle']==trial['handle'] for t in now['pendingItems']),
            'Missing front-trial disclosure')
    room=trial['handle']
    row,=[t for t in ac['rooms'] if room in [r['handle'] for r in t['roomList']]]
    diag,=[t for t in ac['roomDiagnostics'] if room in [r['handle'] for r in t['rooms']]]
    require(diag['status']=='verified' and not row['unverifiedParts'] and row['section2Native']
            and row['wall']==trial['wall'] and row['hole']=='KD2' and row['crossings']==1
            and row['bends']==0 and row['pipeVerification']=='measured_entity','Unverified room')
    stamp,=[t for t in read(new/'indoor-ac-print.json') if t['indoor']==row['indoor']]
    require(stamp['pipe']==row['pipe'] and stamp['block']==row['block'] and stamp['leader']==row['leader']
            and stamp['pdfSHA256']==digest(new/'plots/sheet-1.pdf') and stamp['kdVerified']
            and stamp['pipePrintVerification']=='measured_pdf_strokes'
            and all(stamp['letterInk'][k]['coverage']=='measured'
                    and not stamp['letterInk'][k]['visibleOtherLayerPixels'] for k in ('AC','KD')),
            'Unverified strokes')
    indoor=rectangle(model[row['indoor']])
    outside=rectangle(model[row['block']])
    wall,window=model[row['wall']],model[trial['window']]
    chair,cabinet=rectangle(model['2297']),rectangle(model['238A'])
    opening=rectangle(window)
    pipe=LineString(model[row['pipe']]['vertices'])
    axis=LineString([wall['wallStart'][:2],wall['wallEnd'][:2]])
    cross=axis.intersection(pipe)
    require(cross.geom_type=='Point' and len(pipe.coords)==2 and
            abs(pipe.distance(indoor))<.05 and abs(pipe.distance(outside))<.05
            and rectangle(model[row['sleeve']]).contains(cross),'Broken straight pipe')
    edge=max(window['grips'][1:3],key=lambda p:p[0])
    require(abs(dist(edge[:2],cross.coords[0])-200)<.05 and cross.x>edge[0],'Jamb offset')
    require(row['air'][1]>.999 and abs(row['air'][0])<.001,'Expected north discharge')
    jet=LineString([(indoor.centroid.x,indoor.centroid.y),(indoor.centroid.x,chair.bounds[3])])
    label,=[r for r in window['parts'] if r.get('kind')=='text' and r.get('value')==window['openingLabel']]
    circle,=[obj for obj in model.values() if obj['type']=='AcDbCircle' and
             dist(obj['center'][:2],[247650,-19808])<.1]
    porch=Polygon(policy['porchForbiddenZones'][0])
    leaders=[LineString([r['a'][:2],r['b'][:2]]) for r in model[row['leader']]['parts']
             if r.get('kind')=='line' and r.get('visibleForPlot',True) and r['a']!=r['b']]
    gap=min(s.distance(outside) for s in leaders)
    require(gap>=40 and min(s.distance(rectangle(label)) for s in leaders)>45,'Leader clearance')
    values=[('机身至电视柜端',indoor.distance(cabinet)),('柜机至窗边水平净距',indoor.bounds[0]-edge[0]),
            ('机身至窗洞包围盒最短距离',indoor.distance(opening)),('KD2引线至外机框',gap),
            ('KD2引线至窗号',min(s.distance(rectangle(label)) for s in leaders)),
            ('机身至电视块包围盒',indoor.distance(rectangle(model['228A']))),
            ('出风中心线至座位包围盒',jet.distance(chair)),('外机框至窗号',outside.distance(rectangle(label))),
            ('外机框至门廊禁放区',outside.distance(porch)),('外机框至Y2外包框',outside.distance(rectangle(circle))),
            ('孔心距窗边',dist(edge[:2],cross.coords[0])),('连接管长度',pipe.length)]
    require(all(v>0 for _,v in values) and pipe.distance(opening)>60 and outside.distance(rectangle(label))>=100,
            'Physical or text interference')
    table(dest,'客厅实测.csv','项目 距离mm',[[k,round(v,3)] for k,v in values])
    table(dest,'全屋空调读回.csv','层 房间 内机 外机 孔号 套管 引注 管线 穿墙 穿墙次数 弯折数',
          [[t['roomList'][0]['floor'],t['roomList'][0]['name'],t['indoor'],t['block'],t['hole'],
            t['sleeve'],t['leader'],t['pipe'],t['wall'],t['crossings'],t['bends']] for t in ac['rooms']])
    crops(dest,old,new,[chair.bounds[0]+1200,edge[1]+1350],[cross.x-350,cross.y])
    print(values)


if __name__=='__main__':
    ap=ArgumentParser()
    for name in ('old','new','dest','bundle','register'):
        ap.add_argument(name,type=Path)
    check(**vars(ap.parse_args()))
