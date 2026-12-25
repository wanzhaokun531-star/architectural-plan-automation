"""Fast in-place local annotation repair & optional plot check without full wall-height readback."""
import argparse
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from plan_runtime_identity import commit_new_file, digest, read, write_new
from plan_release_admission import protect_candidate_path
from source_plan_host import SourcePlanSession


def _atomic_copy_verified(src, dest, expected_sha):
    dest.parent.mkdir(parents=True, exist_ok=True)
    sibling = dest.with_name('.' + uuid.uuid4().hex + '.dwg')
    try:
        shutil.copyfile(src, sibling)
        if digest(sibling) != expected_sha:
            raise ValueError('局部修正成品拷贝指纹校验失败')
        commit_new_file(sibling, dest)
    finally:
        sibling.unlink(missing_ok=True)


def local_repair(source, drawing, repair_spec_path, output, work_dir, workspace=None, *, basis_path=None, layouts=(), plot_check=False):
    """Apply `project-repair.json` in-place via SourcePlan `repair`, optionally running a plot check."""
    source = Path(source).resolve(strict=True)
    drawing = Path(drawing).resolve(strict=True)
    repair_spec_path = Path(repair_spec_path).resolve(strict=True)
    output = Path(output).resolve()
    work_dir = Path(work_dir).resolve()
    protect_candidate_path(output)
    protect_candidate_path(work_dir)
    skill = Path(__file__).resolve().parents[1]
    ws = Path(workspace).resolve() if workspace else skill

    if output == drawing or output == source or output.exists():
        raise ValueError('局部修正必须指定全新的输出 DWG 路径，禁止覆盖原图或输入图')

    source_sha = digest(source)
    input_sha = digest(drawing)
    repair_spec = read(repair_spec_path)
    if repair_spec.get('inputSHA256') and repair_spec['inputSHA256'].upper() != input_sha:
        raise ValueError('局部修正输入指纹与当前成图不符')
    if repair_spec.get('originalSHA256') and repair_spec['originalSHA256'].upper() != source_sha:
        raise ValueError('局部修正原图指纹与原图不符')
    import p0_lineage as lineage
    bound = (Path(str(drawing)+'.origin.json').exists() or lineage.requested(repair_spec)
             or (basis_path and lineage.requested(read(basis_path))))
    if bound:
        if not basis_path:
            raise ValueError('带来源的候选图局修必须提供原装配依据')
        if Path(str(output)+'.origin.json').exists():
            raise FileExistsError('局修输出来源凭据已存在')
        lineage.validate_repair(source, drawing, basis_path, repair_spec)
        if repair_spec.get('sheetTitles') and 'nativeTitles' in (read(basis_path).get('sourceGuard') or {}):
            repair_spec['rootSourceSHA256']=source_sha

    chain_layouts = repair_spec.get('dimensionChainLayouts') or []
    chain_handles = {str(item['handle']).casefold() for item in chain_layouts}
    if any(str(item['handle']).casefold() in chain_handles for item in repair_spec.get('shortValuePlacements') or []):
        raise ValueError('同根尺寸已指定整链排版，不能再次覆盖单个字夹点')

    if any(repair_spec.get(key) for key in ('openingUpdates', 'openingAdds', 'openingDeletes', 'openingMoves')):
        if basis_path is None:
            raise ValueError('门窗几何局修需要绑定原图的 ReviewBasis 及逐樘采用依据。')
        from source_bound_draw import check_source_adoptions
        basis = read(basis_path)
        if basis.get('sourceSHA256') != source_sha:
            raise ValueError('门窗局修依据与原图指纹不符。')
        check_source_adoptions(repair_spec, basis, basis_path, source=source)

    from plan_review_equivalence import TimingTracker

    started = time.time()
    timer = TimingTracker()
    run_dir = work_dir / ('local-repair-' + uuid.uuid4().hex[:8])
    repair_dir = run_dir / 'repair'
    timing_path = run_dir / 'timing-breakdown.json'
    run_dir.mkdir(parents=True)

    if bound:
        repair_spec_path = run_dir/'approved-repair.json'
        write_new(repair_spec_path, repair_spec)
    if repair_spec.get('captions'):
        from door_flip import writer_captions
        basis = read(basis_path) if basis_path else {}
        if basis_path and basis.get('sourceSHA256') != source_sha:
            raise ValueError('门号局修依据与原图指纹不符')
        rows = writer_captions(repair_spec['captions'], basis)
        repair_spec_path = run_dir / 'prepared-repair.json'
        write_new(repair_spec_path, dict(repair_spec, captions=rows))
    extra_files = [(repair_spec_path, 'project-repair.json')]
    column_dwg = skill / 'assets/column-material.dwg'
    if repair_spec.get('columnReplacements') and column_dwg.is_file():
        extra_files.append((column_dwg, 'column-material.dwg'))

    try:
        with timer.phase('cad_repair'):
            start_cad=time.monotonic()
            with SourcePlanSession(ws) as cad:
                ready_cad=time.monotonic()
                cad.execute('repair', drawing, repair_dir, extra=extra_files)

            receipt = read(repair_dir / 'receipt.json')
            candidate = repair_dir / 'candidate.dwg'
            if receipt.get('sourceSHA256') != input_sha or receipt.get('products', {}).get('candidate.dwg') != digest(candidate):
                raise ValueError('局部修正回执与输出 DWG 指纹不符')
            lock_env = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
            if lock_env:
                expected_dll = read(lock_env)['files']['tools/SourcePlan.dll']
                if (repair_dir / 'module-readback.sha256').read_text('utf-8-sig').strip().upper() != expected_dll:
                    raise ValueError('局部修正托管模块指纹与锁文件不符')

            output_sha = digest(candidate)

            summary_file = repair_dir / 'repair-summary.json'
            repair_summary = read(summary_file) if summary_file.is_file() else {}
            if chain_layouts and (repair_summary.get('dimensionChainLayouts') != len(chain_layouts)
                                  or receipt.get('products', {}).get(summary_file.name) != digest(summary_file)):
                raise ValueError('原生局修回执未确认全部尺寸整链排版')

        plot_report = None
        if plot_check:
            with timer.phase('plot_check'):
                try:
                    plot_report = _plot_check(source, candidate, output, run_dir, ws, basis_path, layouts)
                except Exception as error:
                    plot_report = dict(verified=False, indoorACVerified=None, layouts=[], pdf=None,
                                       counts={'plot-check': 1}, issues=[dict(check='plot-check', detail=str(error))],
                                       wallHeightReadbackSkipped=True)

        report = {
            'contract': 'plan.local-repair.v1',
            'sourceSHA256': source_sha,
            'inputSHA256': input_sha,
            'output': str(output),
            'outputSHA256': output_sha,
            'repairSummary': repair_summary,
            'writerStartSec': round(ready_cad-start_cad,3),
            'plotCheck': plot_report,
            'firstPreviewSec': round(time.time()-started,3) if plot_report and (
                plot_report.get('diagnosticPDF') or plot_report.get('pdf')) else None,
            'timingBreakdown': str(timing_path),
            'seconds': round(time.time() - started, 2),
        }
        if plot_report is not None and not plot_report['verified']:
            write_new(run_dir / 'local-repair-report.json', report)
            raise ValueError('局部修正后快速实打/读回仍有未通过项：' + str(run_dir / 'local-repair-report.json'))
        if lock_env:
            from plan_runtime_identity import verify
            verify(lock_env)
        if digest(drawing) != input_sha or digest(source) != source_sha:
            raise ValueError('局部修订期间输入图或原图发生变化')
        with timer.phase('atomic_copy_output'):
            _atomic_copy_verified(candidate, output, output_sha)
            if bound:
                lineage.stamp(output,source,basis_path,Path(basis_path).parent,[repair_dir/'receipt.json'],drawing)
            write_new(run_dir / 'local-repair-report.json', report)
        return report
    finally:
        timer.write(timing_path)


def diagnostic_preview(directory, candidate, selected, issues):
    """Diagnostic artifact only. Preserve the original single sheets and rejection."""
    import pymupdf
    plots = directory / "plots"
    receipt = read(plots / "result.json")
    sha = digest(candidate)
    if receipt["sourceSHA256"] != sha or receipt["layouts"] != selected or not selected:
        raise ValueError("诊断图与候选或图幅不符")
    if not issues or len(selected)!=len(set(selected)):
        raise ValueError('诊断图需要真实未通过项及唯一图幅')
    path = directory / "diagnostic-unverified.pdf"
    if path.exists() or (directory/'diagnostic-index.json').exists():
        raise FileExistsError('拒绝覆盖或复用已有诊断')
    lock=os.environ.get('PLAN_DRAW_RELEASE_LOCK')
    if lock:
        from plan_runtime_identity import verify
        verify(lock)
        if receipt.get('moduleSHA256')!=read(lock)['files']['tools/PlanDrawingReview.dll']:
            raise ValueError('诊断实打模块不符')
    for key in ('model.jsonl','viewports.json','layouts.json'):
        if digest(plots/key)!=receipt['products'][key]:
            raise ValueError('诊断读回与回执不符 '+key)
    index = []
    with pymupdf.open() as merged:
        for i, name in enumerate(selected, 1):
            sheet = plots / f"sheet-{i}.pdf"
            if digest(sheet) != receipt["products"][sheet.name]:
                raise ValueError("诊断单页与回执不符")
            with pymupdf.open(sheet) as pdf:
                if len(pdf) != 1 or not pdf[0].get_drawings():
                    raise ValueError("空或多页诊断图")
                r = pdf[0].rect
                page = merged.new_page(width=r.width, height=r.height + 25)
                page.show_pdf_page(r + (0, 25, 0, 25), pdf, 0)
                page.insert_text((12, 17), f"诊断预览  未通过  禁止施工    {name}    DWG {sha[:12]}",
                                 fontname="china-s", fontsize=11, color=(0.8,0,0))
                index.append(dict(page=i, layout=name, originalSHA256=digest(sheet),
                                  issueNumbers=[j for j,issue in enumerate(issues,1)
                                                if issue.get('view')==name or issue.get('layout')==name]))
        if digest(candidate)!=sha:
            raise ValueError('诊断期间图纸发生变化')
        merged.save(path, deflate=True)
    meta = dict(verified=False, publishable=False, drawingSHA256=sha, pages=index,
                pdf=str(path), pdfSHA256=digest(path), issues=issues,
                unassigned=[j for j in range(1,len(issues)+1) if not any(j in p['issueNumbers'] for p in index)])
    write_new(directory / "diagnostic-index.json", meta)
    return str(path)


def _plot_check(source, candidate, output, run_dir, workspace, basis_path, layouts):
    from drawing_review_host import run_review_step
    from plan_drawing_scope import assess
    from plan_job_review import finish_documents
    from plan_construction_depth import check_print_collisions
    from plan_print_review import validate_ac_print, read_depth_print
    from plotted_caption_heights import caption_layout
    import indoor_ac

    directory = run_dir / 'plot-check'
    directory.mkdir()
    basis = read(basis_path) if basis_path is not None else None
    if basis is not None and basis.get('sourceSHA256') != digest(source):
        raise ValueError('局部实打依据与原图指纹不符')
    issues = []
    ac_verified = None
    printed = None
    heater_scope = 'not-run'
    opened=time.monotonic()
    capture = directory / 'read-0'
    declared = (basis or {}).get('layouts') or []
    selected = list(layouts or declared)
    if len(set(selected)) != len(selected) or (declared and set(selected) - set(declared)):
        raise ValueError('局部实打缺少有效的已选布局')
    ready=time.monotonic()
    paired=bool(selected)
    if paired:
        run_review_step(workspace,candidate,capture,paired_layouts=selected,local_subset=bool(layouts))
    else:
        # With no declared layouts the plot list is only known after discovery.
        # Never reopen that drawing in the discovery process.
        run_review_step(workspace,candidate,capture)
        selected=list(read(capture / 'layouts.json'))
        if not selected or len(set(selected))!=len(selected):
            raise ValueError('局部实打未发现有效布局')
    reopened=time.monotonic()
    if basis is not None:
        scope = assess(capture, basis, source)
        write_new(directory / 'checks-0.json', scope)
        issues.extend(scope['issues'])
    earlier = indoor_ac.reopened_model(capture / 'model.jsonl', candidate)
    if basis is None:
        from dimension_readback import failures
        issues.extend(failures(earlier, '独立重开'))
        from daily_fit import dimension_axis_hits
        issues.extend(dict(check='dimension-axis-text',object=h,detail=f'第{i+1}段 {value} 字框与轴线 {axis} 相交')
                      for h,i,value,axis in dimension_axis_hits(earlier))
    ac = None
    if (basis or {}).get('indoorAC'):
        ac = indoor_ac.check(earlier,
                             indoor_ac.project_from_basis(basis),
                             source_rows=indoor_ac.source_room_survey(basis, Path(basis_path).parent, source))
        ac['drawingSHA256'] = digest(candidate)
        write_new(directory / 'indoor-ac-check.json', ac)
        import re
        for msg in ac['issues']:
            finding=dict(check='indoor-ac',detail=msg)
            floor=re.match(r'(\d+)层\s',msg)
            if floor and 0<int(floor[1])<=len(declared):
                finding['view']=declared[int(floor[1])-1]
            issues.append(finding)
        ac_verified = False
    # Structural failures abort. An AC placement finding does not invalidate a readable drawing.
    diagnostic = None
    if all(i.get('check') == 'indoor-ac' for i in issues):
        plots = directory / 'plots'
        if not paired:
            run_review_step(workspace,candidate,plots,layouts=selected)
        diagnostic = bool(issues)
    if not issues:
        model = indoor_ac.reopened_model(plots / 'model.jsonl', candidate)
        from p0_review import from_basis
        from plan_physical_checks import with_obstacles
        evidence = from_basis(basis, basis_path)[0] if (basis or {}).get('p0Evidence') else None
        config = with_obstacles((basis or {}).get('constructionDepth'), (basis or {}).get('indoorAC'))
        depth = check_print_collisions(plots, candidate, model, config, heater_evidence=evidence, earlier=earlier,
                                       local_layouts=declared or read(capture / 'layouts.json'))
        heater_scope = depth["heaterScope"]
        depth_path = directory / 'construction-depth-print.json'
        write_new(depth_path, depth)
        depth = read_depth_print({'path': depth_path, 'sha256': digest(depth_path)}, candidate, selected)
        issues.extend({'check': 'construction-depth-print', **item} for item in depth['collisions'])
        if ac is not None:
            rooms = []
            for system in ac['rooms']:
                room = system['roomList'][0]
                layout = caption_layout(room.get('view', room.get('floor')), declared or selected)
                if layout in selected:
                    rooms.append(dict(system, roomList=[dict(room, view=layout), *system['roomList'][1:]]))
            if rooms:
                try:
                    paper = indoor_ac.check_print(plots, candidate, dict(ac, rooms=rooms))
                    write_new(directory / 'indoor-ac-print.json', paper)
                    validate_ac_print(read(directory / 'indoor-ac-print.json'), rooms, selected, plots, candidate)
                    ac_verified = True
                except (ValueError, KeyError, TypeError, OSError) as error:
                    issues.append(dict(check='indoor-ac-print', detail=str(error)))
            else:
                ac_verified = None
        if not issues:
            printed = finish_documents(directory, candidate, output, selected, basis)
        else:
            diagnostic = True
    # Expose a failed preview only after the owned host has quit cleanly.
    if diagnostic:
        diagnostic = diagnostic_preview(directory, candidate, selected, issues)
    else:
        diagnostic = None
    from collections import Counter
    return dict(verified=bool(printed) and not issues, indoorACVerified=ac_verified, heaterScope=heater_scope,
                counts=dict(Counter(i['check'] for i in issues)), issues=issues,
                reviewStartSec=round(ready-opened,3), reopenSec=round(reopened-ready,3),
                diagnosticPDF=diagnostic, diagnosticLayouts=selected if diagnostic else [],
                layouts=selected if printed else [], pdf=str(printed) if printed else None,
                wallHeightReadbackSkipped=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--drawing', type=Path, required=True)
    parser.add_argument('--repair-spec', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--workspace', type=Path)
    parser.add_argument('--basis', type=Path)
    parser.add_argument('--layout', action='append', default=[])
    parser.add_argument('--plot-check', action='store_true')
    args = parser.parse_args(argv)
    report = local_repair(
        args.source,
        args.drawing,
        args.repair_spec,
        args.output,
        args.work,
        args.workspace,
        basis_path=args.basis,
        layouts=args.layout,
        plot_check=args.plot_check,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
