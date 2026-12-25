"""Propose local native grip edits from a reopened drawing and its own CAD print.
The output is input to Invoke-PlanLocalRepair -PlotCheck, never a release decision.
"""
from pathlib import Path
import argparse
import json
import math
import re

import pymupdf
from shapely import STRtree
from shapely.geometry import LineString
from shapely.affinity import translate

from plan_depth_paper_audit import _paper_objects
from plan_dimension_ink import DimensionInk
from plan_pdf_ink import PaperInk, MM_PER_POINT
from plan_runtime_identity import digest, read, write_new
from plotted_caption_heights import active_views, project_shape, _viewport_clip

TARGETS = {'elevation': 'elevationTextMoves', 'dim_segment_text': 'shortValuePlacements',
           'callout_leader': 'calloutElbows'}
LABELS = {'hole_label', 'rainwater', 'slope', 'room_name', 'dim_segment_text', 'elevation',
          'opening', 'stair_direction', 'step_note', 'ac_label', 'step_arrow_text', 'outdoor_frame', 'column'}


def _dim_trials(row, index):
    grips = row['grips']
    count = len(row['dimensionSegments'])
    slot = count + 3 + index
    if len(grips) not in (2*count+3, 2*count+6) or not 0 <= index < count:
        return
    seg = row['dimensionSegments'][index]
    point = grips[slot]
    if (seg['segIndex'] != index or len(seg['textParts']) != 1 or seg.get('textOverride')
            or math.dist(point, seg['textPosition']) > .05):
        return
    a, b = grips[:2]
    i = int(abs(b[1]-a[1]) > abs(b[0]-a[0]))
    j = 1-i
    if abs(a[j]-b[j]) > .05 or abs(a[i]-b[i]) < 1:
        return
    lo, hi = sorted(g[i] for g in grips[index+2:index+4])
    if not lo < point[i] < hi or abs(hi-lo-seg['measurement']) > .05:
        return
    direction = 1 if point[j] > a[j] else -1
    for side in (direction, -direction):
        for gap in (240, 200, 300, 360, 400, 440, 470):
            for shift in range(-500, 501, 25):
                dest = list(point)
                dest[i] += shift
                dest[j] = a[j] + gap*side
                if lo+60 <= dest[i] <= hi-60 and math.dist(point, dest) > .05:
                    yield (dest[0]-point[0], dest[1]-point[1],
                           dict(handle=row['handle'], index=slot, to=dest, **{'from': point}))


def _supported_mark(row):
    pts = row.get('grips', [])
    if len(pts)!=4 or row['type']!='TDbSymbElevation':
        return False
    anchor, elbow, tail, point = pts
    return (abs(elbow[1]-tail[1]) <= .025 and point[1] >= tail[1]
            and tail[0] > elbow[0] > anchor[0] and elbow[1] > anchor[1])


def _mark_trials(row, value):
    points = row.get('grips', [])
    if not _supported_mark(row):
        return
    anchor, elbow, tail, point = points
    # Keep text above its native shelf. Do not shift the triangle, tail or measurement.
    for y in range(0, 501, 25):
        for x in range(-800, 1001, 25):
            if (not x and not y) or point[0]+x < anchor[0]+400:
                continue
            yield x, y, dict(handle=row['handle'], value=value.replace('%%P', '±'),
                             anchor=anchor, textOffsetX=x, textOffsetY=y, **{'from': point})


def _leader_trials(row, code):
    if (row['type'] != 'TDbSymbComposing' or len(row.get('grips', [])) < 3
            or not re.fullmatch(r'PD[123]|Y[1-9][0-9]*|KD[123]', code)):
        return
    anchor, point = row['grips'][:2]
    for dx in range(-800, 801, 50):
        for dy in range(-800, 801, 50):
            dest = [point[0]+dx, point[1]+dy]
            if not 0 < math.hypot(dx, dy) <= 900:
                continue
            if any((dest[i]-anchor[i])*(point[i]-anchor[i]) <= 0 for i in (0, 1)):
                continue
            yield dx, dy, dict(handle=row['handle'], code=code, anchor=anchor, to=dest,
                               **{'from': point})


def _words(row):
    return [p for p in row.get('parts', []) if p.get('kind') == 'text' and p.get('visibleForPlot', True)]


def _bounds_ok(a, b):
    return len(a) == len(b) == 4 and all(abs(x-y) < .02 for x, y in zip(a, b))


def _stroke_width(path):
    return max(.015, (getattr(path,'drawing',{}).get('width') or 0)*MM_PER_POINT/2)


def _glyph_trial(row, item, rect, scene, reserved):
    """Second strategy for tight spaces. Keep every observed stroke as an obstacle.
    Only uniquely recognized plotted simplex runs may use this fallback. A glyph
    proposal can still trigger the rectangular print gate. Never waive that gate.
    """
    from shapely.ops import unary_union
    ink, projected, clip, gap, dim, view, height = scene
    _, ref, value, layers = item[:4]
    mine = {s.casefold() for s in layers if s}
    run = dim.identify(value, rect, list(ink.near(rect,.65)), mine)
    if not run or not all(getattr(s,'stroke',False) for s in run):
        return None
    footprint = unary_union([s.shape.buffer(_stroke_width(s)) for s in run])
    if value.startswith(('-', '+')):
        # No foreign line may separate the sign from its first digit.
        left, right = run[0].shape.centroid, run[1].shape.centroid
        if left.x >= right.x:
            return None
        footprint = footprint.union(LineString([left,right]).buffer(.05))
    region = rect.buffer(6).envelope
    obstacles = [s.shape.buffer(_stroke_width(s)) for s in ink.near(region) if s not in run]
    obstacles.extend(area for _,area in ink.images_near(region))
    if not obstacles or not any(g.intersects(footprint) for g in obstacles):
        return None
    tree = STRtree(obstacles)
    labels = list(reserved)
    for it,shape in projected:
        if it[1] != ref and it[0] in LABELS and region.intersects(shape):
            labels.append(shape if it[0]=='room_name' else shape.buffer(gap))
    excluded = STRtree(labels)
    points = row['grips']
    best = None
    def search(dx, dy):
        nonlocal best
        if not (0 <= dy <= 500 and 0 < math.hypot(dx,dy) <= 500):
            return
        if points[3][0]+dx < points[0][0]+400:
            return
        target = translate(rect, xoff=dx*.01, yoff=-dy*.01)
        if not clip.covers(target) or len(excluded.query(target,predicate='intersects')):
            return
        shape = translate(footprint, xoff=dx*.01, yoff=-dy*.01)
        free = float(min(tree.query_nearest(shape, return_distance=True)[1],default=0))
        score = (min(free,.45), -math.hypot(dx,dy))
        if best is None or score > best[0]:
            best = (score, dx, dy, target, free)
    for x in range(-500,501,25):
        for y in range(0,501,25):
            search(x,y)
    if not best or best[4] < .05:
        return None
    _, x, y, _, _ = best
    for xx in range(x-25,x+26,5):
        for yy in range(y-25,y+26,5):
            search(xx,yy)
    _, dx, dy, target, free = best
    # Candidate screening distance in paper mm, not an acceptance threshold.
    if free < .18:
        return None
    job = dict(handle=row['handle'], value=value.replace('%%P','±'), anchor=points[0],
               textOffsetX=dx, textOffsetY=dy, **{'from':points[3]})
    return 0, job, [target.buffer(gap)], round(free,3)


def _choose(row, item, rect, scene, trials, reserved):
    # All comparisons below are on the same printed sheet in paper millimetres.
    ink, projected, clip, gap, dim, view, height = scene
    kind, ref, value, layers = item[:4]
    nearby = rect.buffer(13).envelope
    mine = {s.casefold() for s in layers if s}
    strokes = list(ink.near(nearby))
    if kind == 'dim_segment_text':
        own = dim.identify(value, rect, list(ink.near(rect, .65)), mine)
    else:
        own = [s for s in strokes if s.layer.casefold() in mine and
               rect.buffer(.14).covers(s.shape) and s.shape.intersects(rect)]
    if not own:
        return None
    obstacles = [s.shape.buffer(_stroke_width(s))
                 for s in strokes if s not in own and not s.shape.is_empty]
    obstacles.extend(area for _, area in ink.images_near(nearby))
    obstacles.extend(reserved)
    # Keep all other labels, including same-layer text. Protect linework even
    # when a dashed line happens to have a plotted gap behind a trial.
    words = []
    for it, shape in projected:
        if not nearby.intersects(shape) or (it[1] == ref and it[0] == kind):
            continue
        if it[0] in LABELS:
            margin = 0 if 'dim_segment_text' in {kind, it[0]} or it[0] == 'room_name' else gap
            obstacles.append(shape.buffer(margin) if margin else shape)
            words.append(shape)
        elif it[0] in ('axis_line', 'elevation_line', 'callout_leader') and it[1] != ref:
            obstacles.append(shape)
    tree = STRtree(obstacles)
    leader = row['type'] == 'TDbSymbComposing'
    if leader:
        word_tree = STRtree(words + reserved)
        anchor, elbow, end = row['grips'][:3]
    best = None
    if kind == 'elevation':
        stem = project_shape(row['grips'][1:3], view, height, closed=False)
        if stem.is_empty:
            return None
    for dx, dy, job in sorted(trials, key=lambda x: math.hypot(*x[:2])):
        travel = math.hypot(dx, dy)*.01
        if best and travel > best[0]:
            break
        target = translate(rect, xoff=dx*.01, yoff=-dy*.01)
        if not clip.covers(target) or not nearby.covers(target):
            continue
        if kind == 'elevation':
            # Avoid a detached label or passing through a wall to an adjacent room.
            if min(stem.bounds[2],target.bounds[2])-max(stem.bounds[0],target.bounds[0]) < 2:
                continue
            if any('wall' in s.layer.lower() and s.shape.intersects(rect.union(target).convex_hull)
                   and not s.shape.intersects(rect) for s in strokes):
                continue
        distance = tree.query_nearest(target, return_distance=True)[1]
        free = min(distance, default=20.)
        if free < (.10 if kind == 'dim_segment_text' else .23):
            continue
        keep = [target.buffer(gap if kind != 'dim_segment_text' else .12)]
        if leader:
            line = project_shape([anchor,job['to'], [end[0]+dx,end[1]+dy]], view, height, closed=False)
            if (line.is_empty or not clip.covers(line) or
                    len(word_tree.query(line.buffer(.22), predicate='intersects'))):
                continue
            keep.append(line.buffer(.22))
        cost = travel + 2.5*max(0., .5-free)
        if best is None or cost < best[0]:
            best = cost, job, keep, round(float(free), 3)
    return best


def _plan_sheet(page, view, rows, hits, gap, dim, spec, log):
    height = page.rect.height*MM_PER_POINT
    clip = _viewport_clip(view, height)
    projected = []
    for item in _paper_objects(rows.values()):
        shape = project_shape(item[4], view, height, item[3], closed=item[5])
        if not shape.is_empty:
            projected.append((item,shape))
    scene = PaperInk(page), projected, clip, gap, dim, view, height
    reserved = []
    done = set()
    for hit in hits:
        for kind, ref in zip(hit['pair'], hit['objects']):
            if kind not in TARGETS or ref in done:
                continue
            h, _, index = ref.partition('#')
            row = rows.get(h)
            if not row or (kind == 'callout_leader' and row['type'] != 'TDbSymbComposing'):
                continue
            done.add(ref)
            rec = dict(ref=ref, layout=hit['layout'], kind=kind, status='pending')
            log.append(rec)
            eligible = [(item,shape) for item,shape in projected if item[1]==ref and
                        (item[0]==kind if kind!='callout_leader' else item[0] in LABELS)]
            if len(eligible)!=1 or view['handle'] not in hit.get('viewports',[]):
                rec['reason']='未唯一对应可见对象'
                continue
            item, rect = eligible[0]
            if not clip.buffer(-.01).covers(rect) or not rect.equals(rect.envelope):
                rec['reason']='字框被裁切或旋转'
                continue
            if kind == 'callout_leader':
                if len(_words(row))!=1:
                    rec['reason']='复合引注'
                    continue
                trials = _leader_trials(row,item[2])
            else:
                if not _bounds_ok(rect.bounds,hit.get('paperBoundsMM',[])):
                    rec['reason']='实打碰撞与读回字框不对应'
                    continue
                if kind=='elevation':
                    if len(_words(row))!=1 or abs(_words(row)[0].get('rotation',0))>.001:
                        rec['reason']='复合标高'
                        continue
                    trials = _mark_trials(row,item[2])
                else:
                    trials = _dim_trials(row,int(index))
            result = _choose(row,item,rect,scene,trials,reserved)
            rec['strategy']='box'
            if result is None and kind=='elevation' and _supported_mark(row):
                rec['strategy']='glyph-trial'
                result = _glyph_trial(row,item,rect,scene,reserved)
            if result is None:
                rec['reason']='无可核实的安全局部排位，保留原位'
                continue
            _, job, keep, free = result
            reserved.extend(keep)
            spec.setdefault(TARGETS[kind],[]).append(job)
            rec.update(status='proposed', marginMM=free, job=job)


def _checked_inputs(source, drawing, basis_path, audit):
    basis = read(basis_path)
    sha = digest(drawing)
    if basis.get('sourceSHA256') != digest(source):
        raise ValueError('原图与项目依据不匹配')
    import p0_lineage
    if p0_lineage.requested(basis) or basis.get('sourceGuard') or Path(str(drawing)+'.origin.json').exists():
        raise ValueError('受保护实例按原签认路径处理，不自动推定移位')
    evidence = read(audit/'construction-depth-print.json')
    if evidence.get('drawingSHA256') != sha:
        raise ValueError('碰撞记录与候选不匹配')
    for folder in ('read-0','plots'):
        directory = audit/folder
        receipt = read(directory/'result.json')
        if receipt.get('sourceSHA256') != sha:
            raise ValueError('独立读回或打印与候选不匹配')
        names = ['model.jsonl']
        if folder == 'plots':
            if receipt['layouts'] != basis['layouts'] or len(set(receipt['layouts'])) != len(receipt['layouts']):
                raise ValueError('必须使用同版全套布局实打')
            names += ['viewports.json','paper.json']+['sheet-%d.pdf'%i for i in range(1,len(receipt['layouts'])+1)]
        for name in names:
            if digest(directory/name)!=receipt['products'].get(name):
                raise ValueError('读回或实打产品指纹不匹配 '+name)
    if digest(audit/'read-0/model.jsonl') != digest(audit/'plots/model.jsonl'):
        raise ValueError('两次读回模型不一致')
    return basis, evidence, receipt


def propose(source, drawing, basis_path, audit):
    audit = Path(audit)
    basis, evidence, receipt = _checked_inputs(source,drawing,basis_path,audit)
    plots = audit/'plots'
    model = [json.loads(t) for t in (plots/'model.jsonl').read_text('utf-8-sig').splitlines()]
    rows = {r['handle']:r for r in model}
    if len(rows)!=len(model):
        raise ValueError('重复模型句柄')
    views = read(plots/'viewports.json')
    gap = float(basis['constructionDepth']['minClearanceMM'])
    if not math.isfinite(gap) or gap < 0:
        raise ValueError('净距无效')
    dim = DimensionInk(receipt['resources']['simplex.shx'])
    spec = dict(inputSHA256=digest(drawing), originalSHA256=digest(source))
    log = []
    for i, layout in enumerate(receipt['layouts'],1):
        hits = [h for h in evidence['collisions'] if h['layout']==layout]
        if not hits:
            continue
        with pymupdf.open(plots/f'sheet-{i}.pdf') as doc:
            active = active_views(views, layout, doc[0].rect.width*MM_PER_POINT)
            if (len(doc)!=1 or len(active)!=1 or abs(active[0]['scale']-.01)>1e-9
                    or active[0]['twist']!=0 or active[0]['nonRectClip']):
                raise ValueError('仅支持每张单一正向矩形 1:100 模型视口')
            _plan_sheet(doc[0],active[0],rows,hits,gap,dim,spec,log)
    handles = [job['handle'] for key in TARGETS.values() for job in spec.get(key,())]
    for handle in set(handles):
        if any(sum(j['handle']==handle for j in spec.get(k,()))>1 for k in
               ('elevationTextMoves','calloutElbows')):
            raise ValueError('同一标注出现在多个图幅，不自动移位 '+handle)
    return spec, dict(inputSHA256=spec['inputSHA256'],basisSHA256=digest(basis_path),
                      printSHA256=digest(audit/'construction-depth-print.json'),
                      proposals=log, collisions=evidence['collisions'], canPublish=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source','drawing','basis','audit','out'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    repair, report = propose(args.source,args.drawing,args.basis,args.audit)
    args.out.mkdir(parents=True,exist_ok=False)
    write_new(args.out/'placement-report.json',report)
    if report['proposals'] and any(x['status']=='proposed' for x in report['proposals']):
        write_new(args.out/'repair.json',repair)

