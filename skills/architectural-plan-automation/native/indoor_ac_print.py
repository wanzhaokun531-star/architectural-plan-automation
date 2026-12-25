"""Reopen readback, PDF paper-space check, and standalone AC apply_to_copy extracted from indoor_ac."""
import json
import math
import re
import shutil
import uuid
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union


_NOTES_PIPE_CLAIM_RE = re.compile(r'(?:设|配|含|绘制|核对|已核|包含)[^\n。；;]{0,40}(?:冷媒管|直管|铜管|连接管)')


_NOTES_PIPE_NEGATION_RE = re.compile(r'(?:无|不设|未绘|不含|未设|跳过|纯符号)[^\n。；;]{0,12}(?:冷媒管|直管|铜管|连接管)')


def check_notes_contradiction(notes, ac_report):
    """Detect contradiction where project notes claim refrigerant pipes exist while measured units have pipe=None."""
    if not notes or not isinstance(ac_report, dict):
        return []
    rooms = ac_report.get('rooms') or []
    unpiped = [m for m in rooms if m.get('pipe') is None or m.get('pipeVerification') != 'measured_entity']
    if not unpiped:
        return []
    issues = []
    for note in notes:
        text = str(note or '').strip()
        if not text:
            continue
        for clause in re.split(r'[。；;\n]', text):
            c = clause.strip()
            if not c:
                continue
            if _NOTES_PIPE_CLAIM_RE.search(c) and not _NOTES_PIPE_NEGATION_RE.search(c):
                issues.append(dict(
                    check='checklist-notes-contradiction',
                    object='notes',
                    detail=(
                        f"项目附注声明「{c}」，但机检独立重开实测有 {len(unpiped)}/{len(rooms)} 台机组未检出冷媒管实体"
                        "（pipe=null / config_inferred_only），禁止输出自相矛盾的核对单"
                    ),
                ))
    return issues


def reopened_model(model, drawing, *, cache=None):
    """Decode one model per content pair in this review. Revalidate each consumer's own files."""
    import hashlib
    from plan_runtime_identity import digest, read
    receipt = read(model.parent/'result.json')
    raw = model.read_bytes()
    key = digest(drawing), hashlib.sha256(raw).hexdigest().upper()
    if key != (receipt['sourceSHA256'], receipt['products']['model.jsonl']):
        raise ValueError('重开数据与指定 DWG 指纹不符')
    if cache is not None and key in cache:
        return cache[key]
    rows = list(map(json.loads, raw.decode('utf-8-sig').splitlines()))
    if cache is not None:
        cache[key] = rows
    return rows


def source_room_survey(basis, directory, drawing, located=None):
    if located is not None:
        return model_from_survey(located, drawing)
    declared = basis.get('sourceSurvey')
    return model_from_survey(Path(directory) / declared, drawing) if declared else None


def model_from_survey(survey_path, drawing):
    import indoor_ac as _ac
    require = _ac.require
    digest = _ac.digest
    read = _ac.read
    survey_path = Path(survey_path)
    receipt = read(survey_path.parent / 'receipt.json')
    require(receipt.get('sourceSHA256') == digest(drawing)
            and receipt.get('products', {}).get(survey_path.name) == digest(survey_path),
            '体检数据与指定 DWG 指纹不符')
    rows = []
    for obj in read(survey_path).get('objects', []):
        row = dict(obj, handle=obj['handle'], type=obj.get('type', ''), layer=obj.get('layer', ''))
        for field in ('vertices', 'closed', 'center', 'radius'):
            if field not in row and field in (obj.get('geometry') or {}):
                row[field] = obj['geometry'][field]
        bounds = obj.get('bounds')
        if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
            row['bounds'] = [list(bounds[0][:2]), list(bounds[1][:2])]
        grips = obj.get('grips')
        if isinstance(grips, list):
            row['grips'] = [list(g[:2]) for g in grips if isinstance(g, (list, tuple)) and len(g) >= 2]
        rows.append(row)
    return rows


def check_print(plots, drawing, report, *, cache=None):
    import indoor_ac as _ac
    UNIT = _ac.UNIT
    PIPE = _ac.PIPE
    HOLE = _ac.HOLE
    NOTE = _ac.NOTE
    OUTDOOR_LAYERS = _ac.OUTDOOR_LAYERS
    SECTION2_AC_LAYER = _ac.SECTION2_AC_LAYER
    require = _ac.require
    digest = _ac.digest
    read = _ac.read
    """Match each straight pipe, indoor unit, KD leader/text and AC lettering to the appropriate native PDF."""
    import pymupdf
    from plotted_caption_heights import project, project_shape, box_points, caption_layout, active_views, MM_PER_POINT
    from ac_plot_clearance import ACPrintInk, sheet_label_conflicts, part_layers, complete_footprint, leader_segments, template_letter_clearance
    records = {r['handle']:r for r in reopened_model(plots/'model.jsonl',drawing,cache=cache)}
    receipt = read(plots/'result.json')
    require(digest(plots/'viewports.json')==receipt['products']['viewports.json'],'出图视口指纹不一致')
    views = read(plots/'viewports.json')
    print_issues = []

    opening_caption_boxes = [
        (p.get('corners') or box_points(p['bounds']), (r['layer'], *p.get('layerPath', [p.get('layer', r['layer'])])),
         p.get('sourceKind')!='mtext' or bool(p.get('corners')),r['handle'])
        for r in records.values()
        if r.get('type') in ('TDbOpening', 'TDbCornerWin') and r.get('visibleForPlot') is not False
        for p in r.get('parts', [])
        if p.get('kind', 'text') == 'text' and p.get('bounds') and p.get('visibleForPlot') is not False
    ]
    found = []
    for index, layout in enumerate(receipt['layouts'],1):
        pdf=plots/f'sheet-{index}.pdf'
        require(digest(pdf)==receipt['products'][pdf.name],'同版 PDF 指纹不一致')
        with pymupdf.open(pdf) as doc, ACPrintInk(pdf, (*OUTDOOR_LAYERS, NOTE, PIPE, HOLE)) as layer_ink:
            require(len(doc) == 1, layout + ' 实打 PDF 应恰有一页')
            page=doc[0]
            height=page.rect.height*MM_PER_POINT
            printable_views = active_views(views[layout], layout, page.rect.width * MM_PER_POINT)
            print_issues.extend(sheet_label_conflicts(layout, printable_views, height, report['rooms'], records))
            projected_openings = []
            for view in printable_views:
                for corners,layers,measured,handle in opening_caption_boxes:
                    shape=project_shape(corners,view,height,layers)
                    if shape.area>1e-9:
                        require(measured,f'{layout} {handle} 多行门窗编号实际四角未核')
                        projected_openings.append(shape)
            paths=page.get_drawings()
            pipe_strokes = [
                (pidx, LineString([list(cmd[1]), list(cmd[2])]))
                for pidx, path in enumerate(paths) if path.get('layer') in (PIPE, SECTION2_AC_LAYER)
                for cmd in path['items'] if cmd[0] == 'l'
            ]
            opaque_fills = [
                (pidx, box(path['rect'].x0, path['rect'].y0, path['rect'].x1, path['rect'].y1))
                for pidx, path in enumerate(paths)
                if path.get('fill') is not None and path.get('layer') != PIPE
                and path.get('rect') is not None and path['rect'].width > 0 and path['rect'].height > 0
            ]
            note_paths = [p for p in paths if p.get('layer') in (NOTE, SECTION2_AC_LAYER, '0')]
            unit_paths = [p for p in paths if p.get('layer') in (UNIT, SECTION2_AC_LAYER, '0')]
            for item in report['rooms']:
                room=item['roomList'][0]
                if caption_layout(room.get('view',room['floor']),receipt['layouts'])!=layout:
                    continue
                pipe_handle = item.get('pipe')
                vertices = records[pipe_handle]['vertices'] if pipe_handle and pipe_handle in records else None
                block_row = records[item['block']]
                glyph=next(p for p in block_row['acParts'] if p.get('value')=='AC')
                frame_part = next((p for p in block_row['acParts'] if p.get('closed') and p.get('points')), None)
                leader_row = records.get(item['leader']) if item.get('leader') else None
                segments = leader_segments(leader_row)
                indoor_row = records.get(item['indoor']) if item.get('indoor') else None
                indoor_bounds = None
                if indoor_row:
                    if indoor_row.get('vertices'):
                        indoor_bounds = Polygon(indoor_row['vertices']).bounds
                    elif indoor_row.get('bounds'):
                        ib = indoor_row['bounds']
                        indoor_bounds = (min(ib[0][0], ib[1][0]), min(ib[0][1], ib[1][1]), max(ib[0][0], ib[1][0]), max(ib[0][1], ib[1][1]))
                sleeve_row = records.get(item['sleeve']) if item.get('sleeve') else None
                sleeve_bounds = None
                if sleeve_row and sleeve_row.get('bounds'):
                    sb = sleeve_row['bounds']
                    sleeve_bounds = (min(sb[0][0], sb[1][0]), min(sb[0][1], sb[1][1]), max(sb[0][0], sb[1][0]), max(sb[0][1], sb[1][1]))
                kd_bounds = item.get('kdBounds')
                overlap_msg = None
                observations = []
                visible_views = []
                for view in printable_views:
                    if glyph.get('visibleForPlot') is False or block_row.get('visibleForPlot') is False:
                        continue
                    shape = project_shape(glyph['corners'], view, height, part_layers(block_row,glyph))
                    if shape.area <= 1e-9:
                        continue
                    visible_views.append(view['handle'])
                    if not complete_footprint(shape, glyph['corners'], view):
                        overlap_msg = f"{layout} 视口 {view['handle']} 外机 {item['block']} 的 AC 字框被裁切"
                        continue
                    ink = shape.bounds
                    if vertices is not None:
                        points=[project([v,v],view,height,(records[pipe_handle]['layer'],)) for v in vertices]
                        if not all(points):
                            overlap_msg = f"{layout} 视口 {view['handle']} 外机 {item['block']} 纸面冷媒管未投影到可见视口 (occluded_or_missing_ink)"
                            continue
                        pipe=LineString([(p[0]/MM_PER_POINT,p[1]/MM_PER_POINT) for p in points])
                        matched_strokes = [(pidx, s) for pidx, s in pipe_strokes
                                           if paths[pidx].get('layer') == records[pipe_handle]['layer']
                                           and pipe.hausdorff_distance(s)*MM_PER_POINT < .09]
                        if not matched_strokes:
                            overlap_msg = f"{layout} 视口 {view['handle']} 外机 {item['block']} 纸面冷媒管笔画缺失 (occluded_or_missing_ink)"
                            continue
                        # Verify pipe stroke is not occluded by a subsequent opaque fill drawn on top of it
                        occluded_all = True
                        for pidx, seg in matched_strokes:
                            cover = unary_union([fb for fidx, fb in opaque_fills if fidx > pidx and fb.intersects(seg)]) if opaque_fills else None
                            if cover is None or cover.is_empty or seg.difference(cover).length > seg.length * 0.15:
                                occluded_all = False
                                break
                        if occluded_all:
                            overlap_msg = f"{layout} 视口 {view['handle']} 外机 {item['block']} 纸面冷媒管笔画被遮挡不可见 (occluded_or_missing_ink)"
                            continue
                    gx,gy,gz,gt=ink
                    enclosure=pymupdf.Rect(gx-.10,gy-.10,gz+.10,gt+.10)
                    allowed_layers = (UNIT, '0', *part_layers(block_row,glyph))
                    letters=[p for p in paths if p.get('layer') in allowed_layers and
                             enclosure.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) and
                             max(p['rect'].width,p['rect'].height)*MM_PER_POINT>.2]
                    if not letters:
                        continue
                    if indoor_bounds is not None:
                        ibox = project([(indoor_bounds[0], indoor_bounds[1]), (indoor_bounds[2], indoor_bounds[3])], view, height, (indoor_row['layer'],))
                        if not ibox:
                            continue
                        irect = pymupdf.Rect(ibox[0]-.20, ibox[1]-.20, ibox[2]+.20, ibox[3]+.20)
                        if not any(irect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in unit_paths):
                            continue
                    if sleeve_bounds is not None and vertices is None:
                        sbox_p = project([(sleeve_bounds[0], sleeve_bounds[1]), (sleeve_bounds[2], sleeve_bounds[3])], view, height, (sleeve_row['layer'],))
                        if not sbox_p:
                            continue
                        srect = pymupdf.Rect(sbox_p[0]-.20, sbox_p[1]-.20, sbox_p[2]+.20, sbox_p[3]+.20)
                        if not any(srect.intersects(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in note_paths):
                            continue
                    if leader_row:
                        visible_segments = [project_shape([a,b], view, height, layers, closed=False)
                                            for a,b,layers in segments]
                        visible_segments = [line for line in visible_segments if line.length > 1e-8]
                        if not visible_segments:
                            continue
                        lrect = pymupdf.Rect(min(line.bounds[0] for line in visible_segments)-.15,
                                             min(line.bounds[1] for line in visible_segments)-.15,
                                             max(line.bounds[2] for line in visible_segments)+.15,
                                             max(line.bounds[3] for line in visible_segments)+.15)
                        if not any(lrect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) for p in note_paths):
                            continue
                    kbox = None
                    if kd_bounds:
                        kd_points = item.get('kdCorners') or box_points(kd_bounds)
                        kd_shape = project_shape(kd_points, view, height,
                                                 item.get('kdLayers') or ((leader_row['layer'],) if leader_row else ()))
                        if item.get('kdVisible') is False or kd_shape.area <= 1e-9:
                            continue
                        if not complete_footprint(kd_shape, kd_points, view):
                            overlap_msg = f"{layout} 视口 {view['handle']} 外机 {item['block']} 的 KD 字框被裁切"
                            continue
                        kbox = kd_shape.bounds
                        krect = pymupdf.Rect(kbox[0]-.15, kbox[1]-.15, kbox[2]+.15, kbox[3]+.15)
                        if not any(krect.contains(pymupdf.Rect([n*MM_PER_POINT for n in p['rect']])) and
                                   max(p['rect'].width, p['rect'].height)*MM_PER_POINT > .15 for p in note_paths):
                            continue
                    frame_shape = None
                    if frame_part and frame_part.get('visibleForPlot') is not False:
                        frame_shape = project_shape(frame_part['points'], view, height, part_layers(block_row,frame_part))
                    kd_clearance_mm = float(report.get('kdOpeningClearanceMM', 1.0))
                    collides = False
                    for opening in projected_openings:
                        if shape.intersection(opening).area > 1e-8:
                            overlap_msg = layout + ' 框内 AC 字形与实打门窗编号重叠 ' + item['block']
                            collides = True
                            break
                        if frame_shape is not None and frame_shape.intersection(opening).area > 1e-8:
                            overlap_msg = layout + ' 外机框与实打门窗编号重叠 ' + item['block']
                            collides = True
                            break
                        if kbox and (kd_shape.intersection(opening).area > 1e-8 or kd_shape.distance(opening) < kd_clearance_mm):
                            overlap_msg = layout + ' KD 孔号与实打门窗编号重叠或净距不足 ' + item['block']
                            collides = True
                            break
                    if collides:
                        continue
                    projected = [project([corner,corner],view,height) for corner in glyph['corners']]
                    if not all(projected):
                        continue
                    labels = {'AC': [(p[0]/MM_PER_POINT,p[1]/MM_PER_POINT) for p in projected]}
                    if kbox:
                        labels['KD'] = [(px/MM_PER_POINT,py/MM_PER_POINT) for px,py in kd_shape.exterior.coords]
                    ac_strokes = ()
                    try:
                        if item.get('outdoorLabelLayout'):
                            diagonal = next(p for p in block_row['acParts'] if p['kind'] == 'line')
                            diagonal_shape = project_shape(diagonal['points'], view, height,
                                                           part_layers(block_row, diagonal), closed=False)
                            gap, ac_strokes = template_letter_clearance(paths, block_row['layer'], frame_shape, diagonal_shape, shape)
                        ink_check = {name: layer_ink.measure(page, corners, required_strokes=ac_strokes if name == 'AC' else ())
                                     for name, corners in labels.items()}
                        if ac_strokes:
                            if ink_check['AC'].get('coverage') != 'measured':
                                raise ValueError(ink_check['AC'].get('reason') or '外机 AC 笔画可见性未核')
                            ink_check['AC']['templateStrokeGapMM'] = gap
                    except ValueError as exc:
                        overlap_msg = f"{layout} 外机 {item['block']} {exc}"
                        continue
                    clashes = [name for name,v in ink_check.items() if v.get('visibleOtherLayerPixels',0)]
                    if clashes:
                        overlap_msg = f"{layout} 外机 {item['block']} " + '、'.join(
                            f"{name} 字框有 {ink_check[name]['visibleOtherLayerPixels']} 个其他图层可见墨迹像素" for name in clashes)
                        continue
                    observations.append(dict(viewport=view['handle'], letterInk=ink_check))
                if not observations or len(observations) != len(visible_views):
                    missing = set(visible_views) - {sample['viewport'] for sample in observations}
                    print_issues.append(overlap_msg or (layout + ' 出图未匹配直管、室内机、KD 标注或框内 AC 字形 '
                                                        + item['block'] + ' ' + ','.join(sorted(missing))))
                else:
                    pipe_print_state = 'measured_pdf_strokes' if item.get('pipe') is not None else 'skipped_pure_symbol'
                    found.append(dict(pipe=item['pipe'], block=item['block'], indoor=item.get('indoor'),
                                      pipeVerification=item.get('pipeVerification') or ('measured_entity' if item.get('pipe') else 'config_inferred_only'),
                                      pipePrintVerification=pipe_print_state,
                                      letterInk=observations[0]['letterInk'], viewports=observations,
                                      leader=item.get('leader'), kdVerified=bool(kd_bounds),
                                      layout=layout, viewportCoverage='measured', pdfSHA256=receipt['products'][pdf.name]))
    if print_issues:
        raise ValueError(' / '.join(dict.fromkeys(print_issues)))
    require(len(found)==len(report['rooms']),'空调实打覆盖不全')
    return found


def _same_native_state(original, saved):
    if isinstance(original, dict) and isinstance(saved, dict):
        return original.keys() == saved.keys() and all(_same_native_state(v, saved[k]) for k, v in original.items())
    if isinstance(original, list) and isinstance(saved, list):
        return len(original) == len(saved) and all(_same_native_state(a, b) for a, b in zip(original, saved))
    if type(original) in (int, float) and type(saved) in (int, float):
        return math.isclose(original, saved, rel_tol=0, abs_tol=1e-6)
    return type(original) is type(saved) and original == saved


def apply_to_copy(project, drawing, destination, work, workspace=None, *, expected_layouts=None):
    import indoor_ac as _ac
    UNIT = _ac.UNIT
    PIPE = _ac.PIPE
    HOLE = _ac.HOLE
    NOTE = _ac.NOTE
    SECTION2_AC_LAYER = _ac.SECTION2_AC_LAYER
    require = _ac.require
    candidate = _ac.candidate
    generate = _ac.generate
    digest = _ac.digest
    read = _ac.read
    check_print = _ac.check_print
    """AC-only revision of an existing furnished architectural plan."""
    import os
    import shutil
    import tempfile
    from drawing_review_host import ReviewSession
    from indoor_ac_check import check
    from source_plan_host import SourcePlanSession
    from plan_runtime_identity import commit_new_file, write_new

    root=Path(__file__).resolve().parents[1]
    host = Path(workspace).resolve(strict=True) if workspace else root
    source=drawing.resolve(strict=True)
    destination=destination.resolve()
    require(destination.suffix.lower()=='.dwg' and not destination.exists(),'请指定尚不存在的输出 DWG')
    work.mkdir(parents=True,exist_ok=False)
    before=digest(source)
    with ReviewSession(host) as reader:
        reader.execute(source,work/'source')
    rows=reopened_model(work/'source/model.jsonl',source)
    spec=generate(project,rows)
    placement = spec.pop('outdoorPlacement', None)
    if placement is not None:
        write_new(work/'p2-outdoor-placement.json', dict(sourceSHA256=before, **placement))
    use_sec2 = bool(project.get('useSection2NativeSymbols'))
    ac_layers = {UNIT, PIPE, HOLE, NOTE} | ({SECTION2_AC_LAYER} if use_sec2 else set())
    # Only retire explicitly identified AC-owned geometry on this working copy.
    retire=set(project.get('retireAC',[]))
    by_id={row['handle']:row for row in rows}
    for h in sorted(retire):
        require(h in by_id and by_id[h]['layer'] in ac_layers,'退役清单含未知或非空调对象 '+h)
    keep={slot.get('reuseBlock') for slot in project['slots'].values()}
    require(not retire.intersection(keep),'采用的既有外机不能同时退役')
    for row in rows:
        if row['layer'] in ac_layers:
            require(row['handle'] in keep or row['handle'] in retire,'原图空调对象未落实复用或退役 '+row['handle'])
    spec['retire']=[dict(h=h,type=by_id[h]['type']) for h in sorted(retire)]
    spec['acOnly']=True
    write_new(work/'plan.json',spec)
    extra_assets = [(work/'plan.json','plan.json'),(root/'assets/ACAD.LIN','ACAD.LIN')]
    if use_sec2:
        tpl_dwg = root / 'assets/annotation-template/平面标注.dwg'
        if tpl_dwg.is_file():
            extra_assets.append((tpl_dwg, '平面标注.dwg'))
    with SourcePlanSession(host) as writer:
        writer.execute('write',source,work/'writer',extra=extra_assets)
    lock_env = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    if lock_env:
        expected_dll = read(lock_env)['files']['tools/SourcePlan.dll']
        if (work/'writer/module-readback.sha256').read_text('utf-8-sig').strip().upper() != expected_dll:
            raise ValueError('空调修订实际托管写图模块与发行指纹不符')
    candidate=work/'writer/candidate.dwg'
    layouts=read(work/'source/layouts.json')
    require(layouts and len(set(layouts)) == len(layouts), '未找到唯一的建筑平面实打布局')
    if expected_layouts is not None:
        require(isinstance(expected_layouts, list) and len(expected_layouts) == len(layouts)
                and set(expected_layouts) == set(layouts), '空调专项实打布局与冻结依据不符')
        layouts = expected_layouts
    with ReviewSession(host) as reader:
        reader.execute(candidate,work/'final',layouts=layouts)
    final_rows = reopened_model(work/'final/model.jsonl', candidate)
    result=check(final_rows, project, source_rows=rows)
    reused_set = {slot['reuseBlock'] for slot in project['slots'].values() if slot.get('reuseBlock')}
    original = {r['handle']: r for r in rows if r['layer'] not in ac_layers and r['handle'] not in reused_set}
    saved = {r['handle']: r for r in final_rows if r['layer'] not in ac_layers and r['handle'] not in reused_set}
    changed = sorted(h for h in original.keys() | saved.keys()
                     if not _same_native_state(original.get(h), saved.get(h)))
    non_ac_preserved = not changed
    result['changedNonACHandles'] = changed
    if not non_ac_preserved:
        result['verified'] = False
        result['issues'].append('非空调建筑对象发生非预期变化')
    result.update(sourceSHA256=before, drawingSHA256=digest(candidate), nonAcPreserved=non_ac_preserved)
    if result['verified']:
        try:
            from plan_print_review import validate_ac_print
            result['print']=check_print(work/'final',candidate,result)
            validate_ac_print(result['print'], result['rooms'], layouts, work/'final', candidate)
        except (ValueError, KeyError, OSError, TypeError) as exc:
            result['verified']=False
            result['issues'].append(str(exc))
    write_new(work/'ac-review.json',result)
    require(result['verified'],' / '.join(result['issues']))
    require(digest(source)==before,'作业期间源文件变化')
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(suffix='.dwg',dir=destination.parent)
    os.close(fd)
    try:
        shutil.copyfile(candidate,name)
        require(digest(name)==result['drawingSHA256'],'交付副本指纹不符')
        if lock_env:
            from plan_runtime_identity import verify
            verify(lock_env)
        commit_new_file(name, destination)
    finally:
        Path(name).unlink(missing_ok=True)
