"""Reconcile source, original CAD, final CAD and same-revision plots. Read only."""
import argparse
import csv
import json
import math
from pathlib import Path
from verify_phase_one import require, digest, read, capture, verify_bundle, SKILL
from verify_phase_two import table, row_text
from plan_component_review import column_witnesses
from plotted_caption_heights import check
from p0_datums import _value
from plan_drawing_scope import dimension_matches


def rows(q):
    return {r['handle']:r for r in map(json.loads,(q/'model.jsonl').read_text('utf-8-sig').splitlines())}


def details(a,sha,plan,ev):
    import pymupdf as pdf
    from verify_phase_two import MM
    with pdf.open() as doc:
        for floor in (1,2,3):
            page=doc.new_page(width=1191,height=842)
            page.insert_text((36,38),f'平面核对    {floor} 层    门窗、标高及柱截面    同版实打局部放大    仅供核对    {sha[:16]}',
                             fontsize=16,fontname='china-s',color=(.64,.09,.05))
            q=a.audit/'plots'
            name=read(q/'result.json')['layouts'][floor-1]
            vp,=[r for r in read(q/'viewports.json')[name] if not r['paperSpace'] and r['on']]
            cols=[c for c in ev['confirmedComponents']['columns'] if c['floor']==floor]
            cx,cy=[sum(r['center'][i] for r in cols)/len(cols) for i in range(2)]
            with pdf.open(q/f'sheet-{floor}.pdf') as src:
                def point(x,y):
                    return ((vp['paper'][0]+(x-vp['centre'][0])*vp['scale'])*MM,
                            src[0].rect.height-(vp['paper'][1]+(y-vp['centre'][1])*vp['scale'])*MM)
                def show(area,rect):
                    x,y,u,v=area
                    page.show_pdf_page(pdf.Rect(*rect),src,0,clip=pdf.Rect(*point(cx+x,cy+v),*point(cx+u,cy+y)))
                show((-6650,-1300,7900,12300),(22,65,798,820))
                show((-2900,-1970,2800,1570),(800,580,1170,816))
                if floor==1:
                    show((-4300,4610,-360,9500),(804,74,1164,363))
                    show((3390,4900,6870,7210),(804,376,1164,551))
                else:
                    show((2250,5150,7000,11600),(804,76,1160,555))
        doc.save(a.dest/'三层门窗与柱截面实打局部.pdf',garbage=4,deflate=True)


def verify(a):
    b=read(a.bundle/'review-basis.json')
    plan=read(a.bundle/'plan.json')
    require(verify_bundle(plan,b,a.bundle,SKILL),'bundle')
    q,out=a.audit,a.dest
    out.mkdir(exist_ok=True,parents=True)
    doc=read(q/'review.json')
    sha=doc['drawingSHA256']
    dwg=Path(doc['drawing'])
    require(sha==digest(dwg),'DWG changed')
    capture(q/'read-0',dwg)
    capture(q/'plots',dwg)
    model=rows(q/'read-0')
    orig=rows(q/'p0-original')
    legacy=rows(a.prior/'read-0')
    ev=read(a.bundle/'p0-evidence.json')
    comps=read(q/'component-readback.json')
    wall=read(q/'walls/storey-wall-height-readback.json')
    require(wall['outputSHA256']==sha==comps['drawingSHA256'],'readbacks differ')
    require(doc['sourceSHA256']==b['sourceSHA256']==comps['sourceSHA256'],'source changed')
    plots=check(q/'plots',b,b['layouts'],diagnostics=[])
    (out/'编号笔画.json').write_text(json.dumps(plots,ensure_ascii=False,indent=2),encoding='utf8')
    heights={r['handle']:r['glyphHeightsMM'][0] for r in plots['captions']}
    with a.notes.open(encoding='utf-8-sig',newline='') as f:
        notes={r['原图句柄']:r for r in csv.DictReader(f)}
    adopted={r['handle']:r for r in plan.get('openingMoves',[])}
    prefix=read(q/'p0-independent.json')['openingPrefixAudit']
    from plan_components import door_check, _project
    original_rows=read(b['sourceSurvey'])['objects']
    from p0_openings import inventory
    topology=inventory(original_rows)
    live=[r for r in original_rows if r['handle'] in model]
    by={r['handle']:r for r in live}
    direction={'west':'西','east':'东','north':'北','south':'南'}
    opening,doors=[],[]
    conflicts=[]
    require({r['handle'] for r in comps['openings']}==set(notes)==
            {h for h,r in model.items() if r['type']=='TDbOpening'},'opening coverage')
    for r in comps['openings']:
        h=r['handle']
        n=notes[h]
        old,act=orig[h],model[h]
        fields=['openingWidth','openingHeight','openingDoorSill' if n['类型']=='门' else 'openingWinSill']
        vals=[old[key] for key in fields]
        require(vals==[act[key] for key in fields] and vals==[float(n[k]) for k in
                ('原洞宽(mm)','原洞高(mm)','原底高(mm)')],h+' original properties')
        note=n['图旁说明高度(mm)']
        if note and float(note)!=vals[1]:
            conflicts.append(h)
        p=prefix.get(h,topology[h])
        info=[n['楼层'],h,r['host'],n['类型'],r['number']]
        opening.append(info+[{'interior':'室内','exterior':'室外'}.get(p.get('side'),'待核'),*vals,note,'按原洞口' if h in conflicts else '一致',
                r['height'],r['widthFactor'],r['font'],r['bigfont'],round(r['clearance'],2),
                row_text(heights[h]) if h in heights else '未量得',r['verified'],
                ' / '.join(t['detail'] for t in doc['issues'] if t.get('object')==h)])
        if 'before' in r:
            before,end=r['before'],r['after']
            change=adopted.get(h)
            action='保留，按实际门位核空间用途'
            if change:
                action='已按确认沿墙移动并翻转门扇'
            elif end['obstacles']:
                action='保留，复核扫掠与相邻对象，评估换铰侧'
            elif p.get('side')=='exterior':
                action='保留，通露台门型另核'
            elif end['jambMM']<end['standardMM']:
                action='保留，建议复核增垛条件'
            move=''; trial=''; flip=''
            if p.get('side')=='exterior' and not change:
                action='保留，通露台门型另核，不按室内门套用净垛'
            if not change and p.get('side')=='interior':
                span=end['endpoints']
                j=int(abs(span[0][1]-span[1][1])>abs(span[0][0]-span[1][0]))
                offset=[0,0]
                offset[j]=(end['standardMM']-end['jambMM'])*(1 if end['face']<sum(t[j] for t in span)/2 else -1)
                move=row_text(offset)
                results=[]
                for mirror in (False,True):
                    try:
                        opt=door_check(_project(by[h],offset,mirror),live)
                        hits=','.join(opt['obstacles'])
                        check_ok=(opt['host']==before['host'] and abs(opt['jambMM']-opt['standardMM'])<.01)
                        results.append((direction[opt['openTo']]+' '+(hits or '未见包络干涉')) if check_ok else '需另核门位')
                    except ValueError:
                        results.append('无唯一宿主')
                trial,flip=results
                if abs(offset[j])>200:
                    action='保留，调整距离较大，复核空间及通道用途'
                elif end['obstacles'] and '未见包络干涉' in flip:
                    action='保留，建议复核移洞并翻转开向'
            doors.append(info+[end['wall'],before['jambMM'] or 0,end['jambMM'],end['standardMM'],
                direction[before['openTo']],direction[end['openTo']],row_text(end['hinge']),
                row_text(change['delta']) if change else '0',','.join(end['obstacles']) or '无',action,move,trial,flip])
    table(out,'逐樘门窗.csv','层 句柄 宿主 类别 自身号 内外 洞宽 洞高 底高 历史核对表旁注高度 采用 纸面字高 宽因子 字体 大字体 离墙面mm 实打字高mm 原生复核 关联提醒',opening)
    table(out,'平开门净垛与开向.csv','层 句柄 宿主 类别 编号 相邻墙 原净垛mm 终净垛mm 半墙厚mm 原开向 终开向 预测铰点xy 位移xy 扫掠包络预警 建议 仅推演位移xy 原向试算 翻向试算',doors)
    table(out,'逐墙.csv','层 句柄 原高 目标高 实测高 底标高 左厚 右厚 受保护字段 问题',[
        [r['floor'],h,orig[h]['wallHeight'],r['targetHeight'],r['actualHeight'],r['actualBase'],
         model[h]['wallLeft'],model[h]['wallRight'],all(t=='verified' for t in r['protectedFields'].values()),r['issue']]
        for r in wall['walls'] for h in [r['object']]])
    col=ev['confirmedComponents']['columns']
    witnesses=column_witnesses(col,list(model.values()),b['dimensions'])
    require(witnesses==comps['columns'],'column readbacks')
    missing=[]
    for t in witnesses:
        if not t['verified']:
            continue
        test=column_witnesses(col,[r for h,r in model.items() if h!=t['dimension']],b['dimensions'])
        require(any(not u['verified'] and u['source']==t['source'] and u['axis']==t['axis'] for u in test),'removed axis missed')
        missing.append(t['dimension'])
    table(out,'柱截面.csv','原轮廓 原生柱 方向 实测截面mm 尺寸句柄 天正读值mm 测点 校核',[
        [c['source'],c.get('column'),'XY'[c['axis']],c.get('extent'),c.get('dimension'),c.get('values'),c.get('points'),c['verified']]
        for c in witnesses])
    def markers(data):
        return [r for r in data.values() if r['type']=='TDbSymbElevation']
    levels=[]
    for t in ev['datums']:
        pt=t['point']
        now,=[r for r in markers(model) if math.dist(pt,r['grips'][0])<.01]
        value,=[part['value'] for part in now['parts'] if part['kind']=='text']
        require(_value(value)==_value(t['value']),'level changed')
        old=min(markers(legacy),key=lambda r:math.dist(pt,r['grips'][0]))
        op=old['grips'][0]
        levels.append([t['floor'],t['location'],now['handle'],value.replace('%%P','±'),row_text(pt),old['handle'],row_text(op),
                     round(math.dist(pt,op),2),','.join(t['heightRefs']),t['offsetMM'],
                     '按室内零点及逐层层高' if t['location'].endswith('室内') else '暂定，需核位置及完成面'])
    table(out,'标高.csv','层 位置 本版句柄 标高m 本版定位mm 历史句柄 历史核对稿定位mm 移距mm 层高来源 局部高差mm 依据',levels)
    require(read(a.intake)['sourceSHA256']==doc['sourceSHA256'],'stair source')
    stairs=read(a.intake)['stairs']
    directions=read(q/'construction-depth-print.json')['stairDirectionAudit']
    lines=[]
    for t in b['constructionDepth']['stairs']:
        h=t['handle']
        z=stairs[h]
        require(model[h]['type']==orig[h]['type']=='TDbRectStair','stair class')
        def segments(r):
            return [(p['a'],p['b']) for p in r['parts'] if p['kind']=='line']
        require(segments(model[h])==segments(orig[h]),'stair segments changed '+h)
        lo,hi=model[h]['bounds']
        run=(int(z['5107'])-1)*float(z['5028'])
        depth=hi[1]-lo[1]-run
        require(abs(depth-float(z['5051']))<.02 and abs(float(z['5113'])-int(z['5030'])*float(z['5029']))<.12,
                'stair arithmetic '+h)
        tread=sorted(set(round(p[1]-lo[1],2) for p,r in segments(model[h])
                         if abs(p[1]-r[1])<.02 and abs(p[0]-r[0])>=300 and p[1]-lo[1]<=run+.02))
        require(len(tread)>=3 and all(abs(v/float(z['5028'])-round(v/float(z['5028'])))<.001
                                          for v in tread),'stair treads '+h)
        obs=[x['direction'] for x in directions if x['handle']==h]
        require(sorted(obs)==sorted(t['expectedDirections']),'stair direction '+h)
        lines.append([t['floor'],h,z['5113'],z['5107'],z['6034'],z['5030'],z['5029'],z['5028'],z['5027'],z['5051'],
                 ''.join(obs),model[h]['bounds'],run,depth,row_text(tread),len(segments(model[h])),
                 '保留原梯，平台衔接及净高待核'])
    table(out,'楼梯.csv','层 原生梯 源层高 首跑级数 次跑级数 总级数 级高 踏宽 原生5027 原生5051 实打方向 重开边界 梯段水平长 平台推算深度 重开可见踏步线mm 实测一致线段数 处理',lines)
    local=[]
    for dim in plan['dimensions']:
        if dim.get('role')=='local' and not dim['key'].startswith('column-'):
            obj,=[r for r in model.values() if r['type']=='TDbDimension2' and dimension_matches(r,dim)]
            local.append([dim['key'],obj['handle'],obj['dimensionScale'],row_text(obj['dimensionValues']),obj['grips'][2:3+len(obj['dimensionValues'])]])
    table(out,'入口尺寸.csv','用途 重开句柄 比例 实际各段mm 实际测站',local)
    report=dict(sourceSHA256=doc['sourceSHA256'],drawingSHA256=sha,release=doc['releaseState'],
                notesSHA256=digest(a.notes),intakeSHA256=digest(a.intake),
                priorSHA256=read(a.prior/'read-0/result.json')['sourceSHA256'],
                measured=len(heights),missingPaper=plots['unverified'],conflicts=conflicts,
                changed=list(adopted),doors=len(doors),openings=len(opening),componentIssues=comps['issues'],
                walls=len(wall['walls']),wallsVerified=wall['verified'],levels=len(levels),previousShifts=sum(r[7]>0 for r in levels),
                removedAxisDetected=missing,stairs=len(lines),unresolved=doc['counts'])
    (out/'复验.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    details(a,sha,plan,ev)
    print(report)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for option in ('bundle','audit','dest','prior','notes','intake'):
        parser.add_argument('--'+option,required=True,type=Path)
    verify(parser.parse_args())
