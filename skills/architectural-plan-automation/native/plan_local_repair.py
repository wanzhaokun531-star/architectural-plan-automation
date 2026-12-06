"""Fast in-place local annotation repair & optional plot check without full wall-height readback."""
import argparse
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from plan_runtime_identity import digest, read, write_new
from source_plan_host import SourcePlanSession


def _atomic_copy_verified(src, dest, expected_sha):
    dest.parent.mkdir(parents=True, exist_ok=True)
    sibling = dest.with_name('.' + uuid.uuid4().hex + '.dwg')
    try:
        shutil.copyfile(src, sibling)
        if digest(sibling) != expected_sha:
            raise ValueError('局部修正成品拷贝指纹校验失败')
        os.replace(sibling, dest)
    finally:
        sibling.unlink(missing_ok=True)


def local_repair(source, drawing, repair_spec_path, output, work_dir, workspace=None, *, basis_path=None, layouts=(), plot_check=False):
    """Apply `project-repair.json` in-place via SourcePlan `repair`, optionally running a plot check."""
    source = Path(source).resolve(strict=True)
    drawing = Path(drawing).resolve(strict=True)
    repair_spec_path = Path(repair_spec_path).resolve(strict=True)
    output = Path(output).resolve()
    work_dir = Path(work_dir).resolve()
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

    started = time.time()
    run_dir = work_dir / ('local-repair-' + uuid.uuid4().hex[:8])
    repair_dir = run_dir / 'repair'
    run_dir.mkdir(parents=True)

    extra_files = [(repair_spec_path, 'project-repair.json')]
    column_dwg = skill / 'assets/column-material.dwg'
    if repair_spec.get('columnReplacements') and column_dwg.is_file():
        extra_files.append((column_dwg, 'column-material.dwg'))

    with SourcePlanSession(ws) as cad:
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
    _atomic_copy_verified(candidate, output, output_sha)

    summary_file = repair_dir / 'repair-summary.json'
    repair_summary = read(summary_file) if summary_file.is_file() else {}

    plot_report = None
    if plot_check:
        from drawing_review_host import ReviewSession
        from plan_drawing_scope import assess
        from plan_job_review import finish_documents

        check_dir = run_dir / 'plot-check'
        check_dir.mkdir(parents=True)
        basis = None
        if basis_path is not None:
            basis_file = Path(basis_path).resolve(strict=True)
            basis = read(basis_file)
            if basis.get('sourceSHA256') != source_sha:
                raise ValueError('局部实打依据与原图指纹不符')

        scope_result = None
        ac_result = None
        target_layouts = list(layouts or ())
        merged_pdf = None
        with ReviewSession(ws, allow_font=False) as rev:
            if basis is not None:
                capture = check_dir / 'read-0'
                rev.execute(output, capture)
                scope_result = assess(capture, basis, source)
                write_new(check_dir / 'checks-0.json', scope_result)
                if basis.get('indoorAC'):
                    import indoor_ac
                    ac_result = indoor_ac.check(indoor_ac.reopened_model(capture / 'model.jsonl', output),
                                                indoor_ac.project_from_basis(basis))
                    ac_result['drawingSHA256'] = digest(output)
                    write_new(check_dir / 'indoor-ac-check.json', ac_result)
                    if ac_result['rooms'] or ac_result['issues']:
                        scope_result['scope']['indoorAC'] = sum(len(room['rooms']) for room in ac_result['rooms'])
                    if ac_result['issues']:
                        scope_result['issues'].extend(
                            dict(check='indoor-ac', object='indoorAC', view=None, detail=msg)
                            for msg in ac_result['issues']
                        )
                        scope_result['counts']['indoor-ac'] = len(ac_result['issues'])
                if not target_layouts:
                    target_layouts = list(basis.get('layouts') or [])
                can_plot = not scope_result['issues'] and bool(target_layouts)
            else:
                can_plot = bool(target_layouts)
            if can_plot:
                rev.execute(output, check_dir / 'plots', layouts=target_layouts)
                merged_pdf = finish_documents(check_dir, output, output, target_layouts, basis)
                if ac_result and ac_result.get('rooms'):
                    import indoor_ac
                    try:
                        paper = indoor_ac.check_print(check_dir / 'plots', output, ac_result)
                        write_new(check_dir / 'indoor-ac-print.json', paper)
                    except ValueError as exc:
                        scope_result['issues'].append(dict(check='indoor-ac-print', object='indoorAC', view=None, detail=str(exc)))
                        scope_result['counts']['indoor-ac-print'] = 1

        plot_report = {
            'verified': (
                (scope_result is None or not scope_result['issues'])
                and (merged_pdf is not None or not target_layouts)
                and (ac_result is None or (bool(ac_result.get('verified')) and not scope_result['counts'].get('indoor-ac-print')))
            ),
            'indoorACVerified': (ac_result is None) or (bool(ac_result.get('verified')) and not scope_result['counts'].get('indoor-ac-print')),
            'counts': scope_result['counts'] if scope_result is not None else {},
            'issues': scope_result['issues'] if scope_result is not None else [],
            'layouts': target_layouts if merged_pdf is not None else [],
            'pdf': str(merged_pdf) if merged_pdf is not None else None,
            'wallHeightReadbackSkipped': True,
        }

    report = {
        'contract': 'plan.local-repair.v1',
        'sourceSHA256': source_sha,
        'inputSHA256': input_sha,
        'output': str(output),
        'outputSHA256': output_sha,
        'repairSummary': repair_summary,
        'plotCheck': plot_report,
        'seconds': round(time.time() - started, 2),
    }
    write_new(run_dir / 'local-repair-report.json', report)
    if plot_report is not None and not plot_report['verified']:
        raise ValueError('局部修正后快速实打/读回仍有未通过项：' + str(run_dir / 'local-repair-report.json'))
    return report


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
