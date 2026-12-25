"""Adopt previously reviewed plan positions only. No authorization to issue for construction."""
import json
import re
from decimal import Decimal
from pathlib import Path

from plan_runtime_identity import digest, read


def require(ok, message):
    if not ok:
        raise ValueError('平面采用记录不符：'+message)


def checked(path, sha):
    path=Path(path)
    require(path.is_absolute() and digest(path)==sha, path.name)
    return path


def reference(ref, source):
    record=read(checked(ref['recordFile'],ref['recordSHA256']))
    audit=checked(record['reviewFile'],record['reviewSHA256'])
    prior=read(audit)
    require(record['scope']=='plan-review-only' and source and
            source==record['sourceSHA256']==prior['sourceSHA256'] and
            prior['auditScope']=='full-final','原图及核对稿范围')
    checked(prior['drawing'],record['drawingSHA256'])
    require(prior['drawingSHA256']==record['drawingSHA256'],'上轮成图')
    basis=read(checked(record['basisFile'],prior['basisSHA256']))
    p0ref=basis['p0Evidence']
    old_evidence=read(checked(Path(record['basisFile']).parent/p0ref['path'],p0ref['sha256']))
    require(old_evidence['pendingDecisions']==record['pending'],'冻结的三项决定')
    record['levels']=old_evidence['datums']
    p0=read(checked(audit.parent/'p0-independent.json',prior['evidenceDigests']['p0-independent.json']))
    require(p0['drawingSHA256']==prior['drawingSHA256'] and p0['sourceSHA256']==source,'上轮重开')
    path=checked(audit.parent/'read-0/model.jsonl',p0['modelSHA256'])
    model=[json.loads(line) for line in path.read_text('utf-8-sig').splitlines()]
    require(prior['issues']==p0['issues'] and len(prior['issues'])==3
            and all(t['check']=='p0-design-decision-pending' for t in prior['issues'])
            and record['pending']==[dict(object=t['object'],question=t['detail']) for t in prior['issues']]
            and {t['object'] for t in record['pending']}=={'原图','设备','构件'},'上轮待核内容')
    validate(record,basis,model)
    return record,basis,model


def validate(record,basis,model):
    ans=record['answers']
    require(set(ans)=={'原图','设备','构件','墙高','图签'}
            and ans['图签']=='保留项目编号待核，只出核对稿'
            and ans['原图']=='确认本次平面采用原图三层面积及合计，报建面积另核'
            and ans['构件']=='确认六柱、双跑楼梯及现有平面边线，四段墙保留原高，栏板构造和屋面另核',
            '完整确认原文及适用范围')
    depth=basis['constructionDepth']
    sheets=depth['titleAndArea']['sheets']
    require(len(sheets)==len(record['areas'])==3 and
            sum(Decimal(x) for x in record['areas'])==Decimal(record['total']),'面积合计')
    for i,(sheet,area) in enumerate(zip(sheets,record['areas'])):
        expected=['本层建筑面积：'+area+'㎡']
        if i==0:
            expected.append('总建筑面积：'+record['total']+'㎡')
        require(sheet['areaTexts']==expected and sheet['titleblockAttributes']['工程名称']==record['project']
                and sheet['titleblockAttributes']['项目编号值']=='待核','图名与面积')
    match=re.fullmatch(r'确认\s*(\d+)\s*组空调含客厅正面机位、\s*(\d+)\s*个厨卫孔和\s*Y1、Y2\s*坡向的平面定位，机型、检修、支承、冷凝水、梁底及屋面另核',ans['设备'])
    ac=basis['indoorAC']
    require(match and int(match[1])==len(ac['systems'])==len(ac['slots'])
            and int(match[2])==len(depth['kitchenBathHoles'])
            and {r['outlet'] for r in depth['drainageZones']}=={'Y1','Y2'}
            and len(ac['frontTrials'])==1 and ac['frontTrials'][0]['name']=='客厅'
            and ac['frontTrials'][0]['floor']==1,'设备定位范围')
    heights=re.fullmatch(r'保留上轮深化图二层\s*(\d+)\s*mm，三层\s*(\d+)\s*mm',ans['墙高'])
    walls=record['walls']
    require(heights and len({r['handle'] for r in walls})==len(walls)==4
            and sorted(r['floor'] for r in walls)==[2,2,3,3],'四段墙范围')
    rows={r['handle']:r for r in model}
    for wall in walls:
        row=rows[wall['handle']]
        floor=wall['floor']
        require(row['type']=='TDbWall' and row['wallHeight']==wall['height']==int(heights[floor-1])
                and any(int(f['floor'])==floor and any(w['handle']==row['handle'] for w in f['walls'])
                        for f in basis['wallHeights']['floors']),'墙高 '+row['handle'])
    require(sum(r['type']=='TDbColumn' for r in model)==6 and len(depth['stairs'])==3
            and depth['topFloorStairToRoof'],'柱与楼梯')


def changes(record):
    total=record['total']
    levels=record['levels']
    outdoor,=[d['value'] for d in levels if d['location']=='室外地坪']
    drop,={-d['offsetMM'] for d in levels if d['location'].endswith(('阳台','露台'))}
    return {f'原图合计 {total}㎡（待核）':f'原图合计 {total}㎡',
            f'室外地坪暂按   {outdoor}':f'室外地坪   {outdoor}',
            f'阳台及露台完成面暂降 {drop}':f'阳台及露台完成面降 {drop}'}


def ac_changes(record, previous, actual, instruction, floors):
    """Limit an adopted layout revision to strictly closer paired upper units."""
    from copy import deepcopy
    from math import dist
    original = deepcopy(previous)
    old, new = original['systems'], actual['systems']
    ids = {s['rooms'][0]['handle']:i for i,s in enumerate(old)}
    origins = {str(f['floor']):f['origin'] for f in floors}
    def centre(ac,c):
        slot = ac['slots'][c['slot']]
        return [sum(p[k] for p in slot['frame'])/len(slot['frame'])-base
                for k,base in enumerate(origins[str(slot['floor'])])]
    audit = checked(record['reviewFile'],record['reviewSHA256'])
    check = read(checked(audit.parent/'indoor-ac-check.json',read(audit)['evidenceDigests']['indoor-ac-check.json']))
    require(check['drawingSHA256']==record['drawingSHA256'] and check['verified'],'空调复核来源')
    moves = []
    require(instruction.get('request') and instruction.get('pairs'),'空调变更依据')
    for lower, upper in instruction['pairs']:
        i,j = ids[lower],ids[upper]
        a, = old[j]['candidates']
        b, = new[j]['candidates']
        if a == b:
            continue
        anchor, = new[i]['candidates']
        require(all(a[k]==b[k] for k in ('wall','normal','kd','sleeveLength'))
                and b['normal']==anchor['normal'] and a['slot']!=b['slot'],'机位墙段或孔型变化')
        prior, = [t for t in check['rooms'] if t['slot']==a['slot'] and t['roomList'][0]['handle']==upper]
        fixed = centre(actual,anchor)
        was,now = centre(previous,a),centre(actual,b)
        require(dist(fixed,now)+.01<dist(fixed,was),'机位未靠拢')
        original['slots'].pop(a['slot'])
        original['slots'][b['slot']] = actual['slots'][b['slot']]
        old[j]['candidates'] = new[j]['candidates']
        moves.append(dict(room=upper,lower=lower,anchor=fixed,before=was,after=now,
                          origin=origins[str(old[j]['rooms'][0]['floor'])],
                          handles={k:prior[k] for k in ('indoor','block','sleeve','leader','pipe')}))
    require(original==actual,'指定空调以外的采用位置变化')
    return dict(request=instruction['request'],moves=moves)


def retain_callouts(ref,source,ac):
    """Only carry a confirmed elbow when the whole installation and slot match."""
    _,basis,_=reference(ref,source)
    old=basis['indoorAC']
    by_room={tuple(r['handle'] for r in s['rooms']):s for s in old['systems']}
    for system in ac['systems']:
        prior=by_room.get(tuple(r['handle'] for r in system['rooms']),{})
        for c in system.get('candidates',[]):
            if c.get('leader') or c.get('labelAt'):
                continue
            for prev in prior.get('candidates',[]):
                if (c=={k:v for k,v in prev.items() if k not in ('leader','labelAt')}
                        and old['slots'][c['slot']]==ac['slots'][c['slot']] and prev.get('leader')):
                    c.update({k:prev[k] for k in ('leader','labelAt') if k in prev})


def adopt(ref,basis,p0,vertical=None,floors=()):
    """Bind only the three decisions in this review to their original layout and source."""
    record,old,_=reference(ref,p0['sourceSHA256'])
    depth=basis['constructionDepth']
    previous=old['constructionDepth']
    # Older records lack a sheet index. Derive it only from the verified floor mapping.
    if floors and all(f.get('view') for f in floors):
        from plan_spec_assembler import bind_equipment_views
        bind_equipment_views(old,floors,[f['view'] for f in floors])
    require(p0['pendingDecisions']==record['pending'],'未逐条匹配原决定')
    require(basis['wallHeights']==old['wallHeights'],'wallHeights')
    if vertical:
        revision=ac_changes(record,old['indoorAC'],basis['indoorAC'],vertical,floors)
        ref=dict(ref,verticalRevision=revision)
    else:
        require(basis['indoorAC']==old['indoorAC'],'indoorAC')
    for key in ('kitchenBathHoles','waterHeaters','rainwaterPipes','drainageZones','titleAndArea',
                'returnStairDesign','stairs','outdoorSteps','pendingItems'):
        require(depth[key]==previous[key],key)
    require(record['levels']==p0['datums'] and all(item['basis']=='user-confirmed' and item.get('finishSchedule')
                for item in p0['datums'] if not item['location'].endswith('室内')),'完成面采用条件')
    edits=changes(record)
    for sheet in depth['titleAndArea']['sheets']:
        attrs=sheet['titleblockAttributes']
        for k,old_text in list(attrs.items()):
            if old_text in edits:
                attrs[k]=edits[old_text]
        attrs.update({k:v for k,v in edits.items() if '合计' not in k})
    ans=record['answers']
    for trial in basis['indoorAC']['frontTrials']:
        trial.update(decisionBy='项目平面确认，仅作核对稿',evidence=ans['设备'])
    for system in basis['indoorAC']['systems']:
        if system.get('compactWallUnit'):
            system['compactWallUnit']['basis']=system['compactWallUnit']['basis'].replace('试排外廓','平面外廓')
            system['installationNotes']=system['compactWallUnit']['basis']
        if any(c.get('frontTrialWindow') for c in system['candidates']):
            system['installationNotes']=ans['设备']
    depth['noDrainageBasis']='阳露台采用本次平面坡向，屋面排水另核。'
    # Retain the independent release gate and explicitly list the separate scopes.
    remains=[dict(code='报建面积',reason='平面沿用原图面积，报建计入范围另核。'),
             dict(code='设备安装',reason='机型、检修、支承、冷凝水、梁底及屋面另核。'),
             dict(code='栏板及屋面',reason='按上轮墙高和边线表达，栏板构造和屋面另核。')]
    keep=[r for r in depth['pendingItems'] if r['code'] not in {'原图','设备','构件','front-trial'}]
    depth['pendingItems']=keep+remains
    basis.setdefault('notes',[]).extend(ans.values())
    p0.update(layoutAdoption=ref,pendingDecisions=[])


def match_rebuilt_columns(before, after):
    """Recreated columns can receive fresh handles after a different caption schedule."""
    paired = {}
    after = after.copy()
    for h in sorted(before.keys()-after.keys()):
        row = before[h]
        require(row['type']=='TDbColumn' and row['layer']=='A-COLUMN','缺少原对象 '+h)
        matches = [key for key in after.keys()-before.keys()
                   if dict(after[key],handle=h)==row]
        require(len(matches)==1,'重建柱无唯一全属性匹配 '+h)
        key = matches[0]
        paired[h] = key
        after[h] = dict(after.pop(key),handle=h)
    return after,paired


def verify(ref,source,model):
    record,_,baseline=reference(ref,source)
    before={r['handle']:r for r in baseline}
    after={r['handle']:r for r in model}
    column_map={}
    if len(before)!=len(after):
        # Handles of generated objects are not stable. Report inventory change before claiming loss.
        from collections import Counter
        types=Counter(r['type'] for r in after.values())
        types.subtract(r['type'] for r in before.values())
        delta='，'.join(f'{k} {v:+}' for k,v in sorted(types.items()) if v)
        require(False,f'模型对象范围 {len(before)} → {len(after)}，按类型净变化 {delta}。不能仅按句柄判定原件丢失')
    if ref.get('verticalRevision') and before.keys()!=after.keys():
        after,column_map=match_rebuilt_columns(before,after)
    require(before.keys()==after.keys() and len(model)==len(baseline)==len(after),'模型对象范围')
    edits=changes(record)
    frames=0
    moved=set()
    revision=ref.get('verticalRevision')
    if revision:
        from math import dist
        require(revision['request'],'空调跨层变更依据')
        audit=checked(record['reviewFile'],record['reviewSHA256'])
        check=read(checked(audit.parent/'indoor-ac-check.json',read(audit)['evidenceDigests']['indoor-ac-check.json']))
        for move in revision['moves']:
            unit,=[t for t in check['rooms'] if t['roomList'][0]['handle']==move['room']]
            require(move['handles']=={k:unit[k] for k in ('indoor','block','sleeve','leader','pipe')},'原空调构件')
            for k,h in move['handles'].items():
                require(before[h]['layer']==after[h]['layer']=='J-空调机位' and
                        before[h]['type']==after[h]['type'] and h not in moved,'空调变更边界')
                moved.add(h)
            def station(data):
                bounds=data[unit['block']]['bounds']
                return [(u+v)/2-base for (u,v),base in zip(zip(*bounds),move['origin'])]
            require(dist(station(before),move['before'])<.01 and dist(station(after),move['after'])<.01
                    and dist(station(after),move['anchor'])<dist(station(before),move['anchor']),'重开外机投影')
    for h,r in before.items():
        current=after[h]
        if r['layer']=='PUB_TITLE' and r['type']=='AcDbBlockReference':
            frames+=1
            require(set(edits)<=set(r['blockTexts']) and
                    current['blockTexts']==[edits.get(t,t) for t in r['blockTexts']]
                    and current['blockPosition']==r['blockPosition'],'图框 '+h)
        else:
            require(h in moved or current==r,'原采用对象变化 '+h)
    require(frames==3,'图框数')
    return dict(answers=record['answers'],baselineSHA256=record['drawingSHA256'],
                recordSHA256=ref['recordSHA256'],retained=len(model)-frames-len(moved),frames=frames,verticalRevision=revision,rebuiltColumnHandles=column_map,
                scope=record['scope'])
