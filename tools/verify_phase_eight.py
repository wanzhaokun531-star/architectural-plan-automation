"""Project regression using only CAD readbacks and original plotted pages."""
from pathlib import Path
from argparse import ArgumentParser
from shapely.geometry import box, Polygon, LineString
from verify_phase_seven import compare, read, rows, require, table, digest


def rectangle(r):
    a,b = r['bounds']
    return box(*a[:2],*b[:2])


def check(old,new,dest,bundle):
    compare(old,new,dest,bundle,compact=True)
    model = rows(new/'read-0')
    initial = rows(old/'read-0')
    current = read(new/'review.json')
    ac = read(new/'indoor-ac-check.json')
    require(ac['drawingSHA256']==current['drawingSHA256'],'AC revision mismatch')
    apertures={h for h in initial if initial[h]['type']=='TDbOpening'}
    require(apertures=={h for h in model if model[h]['type']=='TDbOpening'},'Opening inventory')
    changed={h for h in apertures if initial[h]!=model[h]}
    require(changed=={'EEC','1238'},'Unexpected door changes '+str(changed))
    doors={r['handle']:r for r in read(new/'component-readback.json')['openings']}
    data=[]
    for floor,h,other in [(2,'EEC','E84'),(3,'1238','11D0')]:
        t=doors[h]
        before,after=t['before'],t['after']
        oldpt=initial[h]['grips'][0]
        dx,dy=[round(x-y,3) for x,y in zip(model[h]['grips'][0],oldpt)][:2]
        require([dx,dy]==[0,70] and after['openTo']=='east' and not after['obstacles'] and
                after['jambMM']==100 and before['host']==after['host'] and
                after['hinge'][1]<model[h]['grips'][0][1],'Door movement '+h)
        require((model[h]['openingWidth'],model[h]['openingHeight'])==(800,2400),'Aperture '+h)
        labels=[]
        for k in (h,other):
            text,=[x for x in model[k]['parts'] if x.get('kind')=='text' and x['value']=='M0824']
            require(doors[k]['verified'] and abs(doors[k]['clearance']-120)<.01
                    and abs(doors[k]['height']-2.5)<.01 and abs(doors[k]['widthFactor']-.65)<.001,'Caption '+k)
            labels.append(rectangle(text))
        gap=labels[0].distance(labels[1])
        require(gap>=100,'Insufficient number gap '+h)
        data.append([floor,h,other,dy,after['openTo'],after['jambMM'],round(gap,2),after['obstacles']])
    table(dest,'公卫门实测.csv','层 公卫门 相邻门 北移mm 开向 净垛mm 两编号净距mm 扫掠障碍',data)
    report=read(bundle/'source-derivation.json')['equipment']['systems']
    data=[]
    ink=read(new/'indoor-ac-print.json')
    require(read(new/'construction-depth-print.json')['verified'],'Print check failed')
    for floor,h,chair,window,door in [(2,'2710','2877','15A4','F53'),(3,'288C','28B5','172D','129F')]:
        record,=[r for r in ac['rooms'] if r['roomList'][0]['handle']==h]
        diag,=[r for r in ac['roomDiagnostics'] if r['rooms'][0]['handle']==h]
        require(diag['status']=='verified' and record['pipeVerification']=='measured_entity'
                and record['crossings']==1 and not record['bends'] and record['air'][0]>.99
                and record['hole']=='KD1' and not record['unverifiedParts'],'AC routing '+h)
        stroke,=[p for p in ink if p['indoor']==record['indoor']]
        require(stroke['pipe']==record['pipe'] and stroke['block']==record['block']
                and stroke['leader']==record['leader'] and stroke['kdVerified']
                and stroke['pipePrintVerification']=='measured_pdf_strokes'
                and stroke['pdfSHA256']==digest(new/'plots'/f'sheet-{floor}.pdf')
                and all(stroke['letterInk'][k]['coverage']=='measured' and
                        stroke['letterInk'][k]['visibleOtherLayerPixels']==0 for k in ['AC','KD']),
                'Same-revision equipment print '+h)
        body=rectangle(model[record['indoor']])
        outside=rectangle(model[record['block']])
        x,y,u,v=body.bounds
        require(abs(u-x-297.5)<.01 and abs(v-y-765)<.01,'Body '+h)
        units,=[r for r in report if r['room']==h]
        sections=units['cabinetSections']
        require(sections and all(model[r['handle']]==initial[r['handle']] for r in sections),'Cabinet changed')
        cabinet=min(body.distance(Polygon(s['outline'])) for s in sections)
        seat=rectangle(model[chair])
        jet=LineString([(u,body.centroid.y),(seat.bounds[2],body.centroid.y)])
        require(cabinet>0 and jet.distance(seat)>0 and seat.disjoint(body),'Seat or cabinet conflict')
        nearby=[(rectangle(t).distance(outside),key) for key in apertures
                for t in model[key]['parts'] if t.get('kind')=='text' and t['value']=='LC1218']
        separation,nearest=min(nearby)
        if window:
            require(window==nearest,'Wrong window')
        require(separation>=100,'Outdoor label gap')
        door_gap=body.distance(rectangle(model[door]))
        require(door_gap>0,'Opening overlap')
        data.append([floor,h,record['indoor'],record['block'],record['sleeve'],record['pipe'],record['wall'],
                     round(cabinet,1),round(jet.distance(seat),1),round(door_gap,1),nearest,round(separation,1),
                     record['crossings'],record['bends']])
    table(dest,'书房空调实测.csv','层 房间 内机 外机 孔 管 穿墙 柜段净距mm 出风中心线距椅mm 距门框包围盒mm 窗 窗号距外机mm 穿墙数 弯折数',data)


if __name__=='__main__':
    parser=ArgumentParser()
    for key in ('old','new','dest','bundle'):
        parser.add_argument(key,type=Path)
    check(**vars(parser.parse_args()))
