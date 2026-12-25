"""One joint door trial per actual same-sheet collision. Never change a reviewed file."""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess

from shapely.geometry import box, LineString

from caption_clearance import face_offset
from door_flip import _standard, verified_peer, writer_captions
from plan_label_clearance import _strokes
from plan_runtime_identity import read, write_new, digest


def _flip_geometry(row, source, record, walls):
    # Reconstruct the arc from the current source and verify it against plotted midpoints.
    side,(lo,hi) = _standard(row,record,walls)
    a,b = record['endpoints']
    k = int(abs(a[0]-b[0])>abs(a[1]-b[1]))
    mid = [(x+y)/2 for x,y in zip(a,b)]
    half = (hi[k]-lo[k])/2
    goal = mid[k]-side*(face_offset(row,walls,mid,1-k,-side)+120+half)
    low,high = list(lo),list(hi)
    low[k],high[k] = goal-half,goal+half
    area = box(*low[:2],*high[:2])
    strokes = list(_strokes(source['geometry']))
    arcs = [s for s in strokes if s.geom_type=='LineString' and len(s.coords)>2]
    middle = [p['middle'] for p in row['parts'] if p['kind']=='arc']
    reasons = []
    if not middle or len(middle)!=len(arcs) or any(
            not any(math.dist(pt[:2],curve.interpolate(.5,normalized=True).coords[0])<3
                    for curve in arcs) for pt in middle):
        reasons.append('开启弧无法同源复核')
    if any(curve.distance(area)<10 for curve in arcs):
        reasons.append('开启弧')
    if any(LineString([p['a'][:2],p['b'][:2]]).distance(area)<10 for p in row['parts']
           if p['kind']=='line' and p.get('visibleForPlot')):
        reasons.append('门扇或门框')
    return -side,area,reasons


def _nearby(model, original, h, area):
    found = []
    for handle,r in model.items():
        if h==handle or not r.get('visibleForPlot') or not r.get('bounds'):
            continue
        if r.get('layer') in ('PUB_TITLE','SHEET_TEMPLATE','Defpoints','参考-原图框'):
            continue
        lo,hi = r['bounds']
        if area.distance(box(*lo[:2],*hi[:2]))>=100:
            continue
        if r['type']=='AcDbBlockReference' and handle in original:
            outline = list(_strokes(original[handle].get('geometry') or {}))
            if not outline or any(g.distance(area)<30 for g in outline):
                found.append(handle)
        elif r['type'] in ('TDbOpening','TDbCornerWin','TDbWall','TDbColumn','TDbText',
                          'AcDbText','TDbSymbElevation','TDbSymbComposing','AcDbBlockReference'):
            found.append(handle)
        elif r.get('vertices') and len(r['vertices'])>=2 and LineString(
                [p[:2] for p in r['vertices']]).distance(area)<30:
            found.append(handle)
    return found


def evaluate_pairs(audit, review, basis):
    context = review['finalReviewContext']
    survey = Path(context['sourceSurvey'])
    if digest(survey)!=context['surveyInputs']['survey'] or digest(audit/'source-basis.json')!=review['basisSHA256']:
        raise ValueError('原图读取或复核依据指纹变化')
    original = {r['handle']:r for r in read(survey)['objects']}
    plots = audit/'plots'
    receipt = read(plots/'result.json')
    if (digest(plots/'result.json')!=review['evidenceDigests']['plots/result.json']
            or digest(plots/'model.jsonl')!=receipt['products']['model.jsonl']):
        raise ValueError('实打读回指纹变化')
    with (plots/'model.jsonl').open(encoding='utf-8-sig') as f:
        model = {r['handle']:r for r in map(json.loads,f)}
    walls = [r for r in model.values() if r['type']=='TDbWall']
    caps = {r['handle']:r for r in basis['captions']}
    ref = dict(path=str((audit/'review.json').resolve()),sha256=digest(audit/'review.json'),
               drawing=review['drawing'])
    pairs = []
    picked = []
    reserved = []
    used = set()
    for issue in review['issues']:
        if issue['check']!='construction-depth-print':
            continue
        ids = [s.strip() for s in (issue.get('object') or '').split(',')]
        if len(ids)!=2 or len(set(ids))!=2 or any(caps.get(h,{}).get('kind')!='door' for h in ids):
            continue
        if any(caps[h].get('collisionReview') or caps[h].get('approvedAlong') for h in ids):
            continue
        alternatives = []
        record = dict(handles=ids,view=issue['view'],alternatives=alternatives,selected=None)
        pairs.append(record)
        for h,peer in (ids,ids[::-1]):
            option = dict(handle=h,blockedBy=[])
            alternatives.append(option)
            try:
                side,area,reason = _flip_geometry(model[h],original[h],caps[h],walls)
                entry = dict(caps[h],side=side,collisionReview=ref,
                             collision={k:issue[k] for k in ('check','object','view')},
                             sourceDrawingSHA256=review['drawingSHA256'],reason='本单同图幅原生门号实打互压，联合排位')
                if verified_peer(entry,basis)!=peer:
                    reason.append('缺少同版成对碰撞依据')
                reason.extend(_nearby(model,original,h,area))
                if used.intersection(ids) or any(area.distance(g)<100 for g in reserved):
                    reason.append('与已选门号冲突')
                option.update(side=side,bounds=list(area.bounds),blockedBy=reason)
                if not reason and record['selected'] is None:
                    record['selected'] = h
                    picked.append(entry)
            except (KeyError,IndexError,ValueError,TypeError) as exc:
                option['blockedBy'].append('无法确认原生对应关系 '+str(exc))
        if record['selected']:
            used.update(ids)
            reserved.append(box(*next(o['bounds'] for o in alternatives if o['handle']==record['selected'])))
    return pairs,picked


def process(audit, source, workspace, repair):
    report = read(audit/'review.json')
    if report.get('auditScope')!='full-final':
        return
    basis = read(audit/'source-basis.json')
    if not basis.get('automaticDoorPairs') or basis.get('sourceGuard'):
        return
    pairs,selected = evaluate_pairs(audit,report,basis)
    result = dict(source=report['sourceSHA256'],drawing=report['drawingSHA256'],
                  reviewSHA256=digest(audit/'review.json'),pairs=pairs,canTry=len(selected))
    write_new(audit/'opening-clearance.json',result)
    if not selected or not repair:
        return
    # One new candidate, one separate read-only review. Original report and release
    # admission stay bound to the original DWG. Never recurse with repair enabled.
    dest = audit/'door-candidate'
    dest.mkdir()
    corrected = deepcopy(basis)
    corrected['automaticDoorPairs'] = False
    for row in corrected['captions']:
        for entry in selected:
            if row['handle']==entry['handle']:
                row.update(entry)
    writer_captions(selected,corrected)
    ref = corrected.get('p0Evidence')
    if ref:
        file = (Path(report['finalReviewContext']['basisDirectory'])/ref['path']).resolve(strict=True)
        if digest(file)!=ref['sha256']:
            raise ValueError('P0 指纹不一致')
        ref['path'] = str(file)
    cfg = dest/'review-basis.json'
    spec = dest/'repair.json'
    output = dest/'candidate.dwg'
    write_new(cfg,corrected)
    write_new(spec,dict(originalSHA256=report['sourceSHA256'],inputSHA256=report['drawingSHA256'],captions=selected))
    scripts = Path(__file__).resolve().parents[1]/'tools'
    common = ['-Source',str(source),'-WorkspaceRoot',str(workspace),'-Basis',str(cfg)]
    def run(name,args):
        return subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(scripts/name),
                               *common,*map(str,args)],check=False).returncode
    changed = run('Invoke-PlanLocalRepair.ps1',['-Drawing',report['drawing'],'-RepairSpec',spec,
                                             '-Output',output,'-WorkDirectory',dest/'work'])
    if changed or not output.is_file():
        raise ValueError('门号局部修正未完成，保留原候选')
    status = run('Invoke-PlanReview.ps1',['-Drawing',output,'-WorkDirectory',dest/'review','-Final'])
    final, = (dest/'review').glob('audit-*/review.json')
    data = read(final)
    if data.get('auditScope')!='full-final' or data['drawingSHA256']!=digest(output):
        raise ValueError('门号新候选独立复核未完成')
    write_new(dest/'result.json',dict(recheck=str(final),exitCode=status,drawing=digest(output),
                                     canPublish=data['releaseAdmission']['canPublish']))
