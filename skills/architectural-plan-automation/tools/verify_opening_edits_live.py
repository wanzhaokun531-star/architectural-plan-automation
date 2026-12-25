"""Run live isolated AutoCAD round-trip verification for openingUpdates, TDbCornerWin, openingDeletes, and openingAdds.

Execute this script from a normal Windows Default desktop session (outside sandboxed desktops)
so 启动隔离桌面宿主.ps1 can launch an owned AutoCAD 2020 + TArch worker cleanly.
The original --source DWG is never modified; all edits run on a copied work file.
"""

import argparse
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / 'native'))

from drawing_review_host import ReviewSession
from plan_runtime_identity import digest, read
from source_plan_host import SourcePlanSession


def _load_objects(model_jsonl: Path) -> dict:
    objs = {}
    for line in model_jsonl.read_text('utf-8-sig').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        h = row.get('handle')
        if h:
            objs[h.upper()] = row
    return objs


def _midpoint_and_deg(obj: dict):
    grips = obj.get('grips') or []
    if len(grips) >= 3:
        p1, p2 = grips[1], grips[2]
        mid = [(p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5]
        deg = math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
        span = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        return mid, deg, span
    return None, 0.0, 0.0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Live AutoCAD round-trip test for TDbOpening / TDbCornerWin edits')
    parser.add_argument('--source', required=True, type=Path, help='Path to a sample DWG containing TDbOpening objects')
    parser.add_argument('--work-dir', type=Path, default=None, help='Output directory for copied DWG and review artifacts')
    parser.add_argument('--test-delete-add', action='store_true', help='Also test openingDeletes + openingAdds round-trip')
    args = parser.parse_args(argv)

    source = args.source.resolve(strict=True)
    work_dir = args.work_dir.resolve() if args.work_dir else Path(tempfile.mkdtemp(prefix='verify-openings-'))
    work_dir.mkdir(parents=True, exist_ok=True)
    src_copy = work_dir / 'source-copy.dwg'
    shutil.copyfile(source, src_copy)

    before_dir = work_dir / 'review-before'
    with ReviewSession(SKILL) as rev:
        rev.execute(src_copy, before_dir)
    before_objs = _load_objects(before_dir / 'model.jsonl')

    std_openings = [
        o for o in before_objs.values()
        if o.get('type') == 'TDbOpening'
        and len(o.get('grips') or []) >= 3
        and (o.get('openingWidth') or 0) > 100
        and (o.get('openingHeight') or 0) > 100
        and o.get('openingWinSill') is not None
        and '门' not in str(o.get('openingKind') or '')
        and not str(o.get('openingLabel') or '').upper().startswith(('M', 'FM', 'LM', 'TM', 'JM'))
    ]
    if len(std_openings) < 2:
        raise RuntimeError(f'Need at least 2 valid window TDbOpening objects in {source}, found {len(std_openings)}')

    win_a, win_b = std_openings[0], std_openings[1]
    win_a_mid, _, win_a_span = _midpoint_and_deg(win_a)
    win_b_mid, _, _ = _midpoint_and_deg(win_b)
    target_w_b = round(win_b['openingWidth'] + (-300.0 if win_b['openingWidth'] >= 2000.0 else 300.0), 1)

    updates = [
        {'handle': win_a['handle'], 'height': 800.0, 'winSill': 1100.0},
        {'handle': win_b['handle'], 'width': target_w_b, 'height': 1500.0, 'anchor': 'CENTER'},
    ]

    corner_wins = [o for o in before_objs.values() if o.get('type') == 'TDbCornerWin' and (o.get('cornerWidth1') or 0) > 100]
    target_cw_w1 = None
    if corner_wins:
        cw = corner_wins[0]
        target_cw_w1 = round(cw['cornerWidth1'] + (-200.0 if cw['cornerWidth1'] >= 1500.0 else 200.0), 1)
        updates.append({'handle': cw['handle'], 'width1': target_cw_w1, 'height': 1600.0})

    deletes = []
    adds = []
    win_c = std_openings[2] if len(std_openings) >= 3 else None
    if args.test_delete_add:
        if win_c is None:
            raise RuntimeError('Need at least 3 TDbOpening objects when --test-delete-add is enabled')
        c_mid, c_deg, _ = _midpoint_and_deg(win_c)
        deletes.append(win_c['handle'])
        adds.append({
            'id': 'ADD_C1215',
            'donorHandle': win_a['handle'],
            'point': c_mid,
            'rotationDeg': c_deg,
            'width': 1200.0,
            'height': 1500.0,
            'winSill': 900.0,
            'label': 'C1215',
        })

    repair_spec_path = work_dir / 'project-repair.json'
    repair_spec = {
        'openingDeletes': deletes,
        'openingAdds': adds,
        'openingUpdates': updates,
    }
    repair_spec_path.write_text(json.dumps(repair_spec, ensure_ascii=False, indent=2), encoding='utf-8')

    edit_dir = work_dir / 'repair-edit'
    with SourcePlanSession(SKILL) as sp:
        sp.execute('repair', src_copy, edit_dir, [(repair_spec_path, 'project-repair.json')])

    candidate_dwg = edit_dir / 'candidate.dwg'
    after_dir = work_dir / 'review-after'
    with ReviewSession(SKILL) as rev:
        rev.execute(candidate_dwg, after_dir)
    after_objs = _load_objects(after_dir / 'model.jsonl')

    # Verify win_a (height + winSill only)
    after_a = after_objs[win_a['handle'].upper()]
    assert abs(after_a['openingHeight'] - 800.0) <= 0.5, after_a
    assert abs(after_a['openingWinSill'] - 1100.0) <= 0.5, after_a
    assert abs(after_a['openingWidth'] - win_a['openingWidth']) <= 0.5, after_a
    a_mid2, _, a_span2 = _midpoint_and_deg(after_a)
    assert math.dist(a_mid2, win_a_mid) <= 1.0 and abs(a_span2 - win_a_span) <= 1.5, (a_mid2, win_a_mid, a_span2, win_a_span)

    # Verify win_b (width CENTER anchor + height)
    after_b = after_objs[win_b['handle'].upper()]
    assert abs(after_b['openingWidth'] - target_w_b) <= 0.5, after_b
    assert abs(after_b['openingHeight'] - 1500.0) <= 0.5, after_b
    b_mid2, _, b_span2 = _midpoint_and_deg(after_b)
    assert math.dist(b_mid2, win_b_mid) <= 1.5 and abs(b_span2 - target_w_b) <= 1.5, (b_mid2, win_b_mid, b_span2, target_w_b)

    # Verify corner window if tested
    if corner_wins:
        after_cw = after_objs[corner_wins[0]['handle'].upper()]
        assert abs(after_cw['cornerWidth1'] - target_cw_w1) <= 0.5, after_cw
        assert abs(after_cw['openingHeight'] - 1600.0) <= 0.5, after_cw

    added_handle = None
    if args.test_delete_add:
        assert win_c['handle'].upper() not in after_objs, f'Deleted handle still present: {win_c["handle"]}'
        added_rows = read(edit_dir / 'openings-added.json')
        assert len(added_rows) == 1, added_rows
        added_handle = added_rows[0]['handle'].upper()
        after_add = after_objs[added_handle]
        assert abs(after_add['openingWidth'] - 1200.0) <= 0.5, after_add
        assert abs(after_add['openingHeight'] - 1500.0) <= 0.5, after_add
        assert abs(after_add['openingWinSill'] - 900.0) <= 0.5, after_add
        assert after_add.get('openingLabel') == 'C1215', after_add

    summary = {
        'verified': True,
        'sourceSHA256': digest(source),
        'candidateSHA256': digest(candidate_dwg),
        'winAHandle': win_a['handle'],
        'winBHandle': win_b['handle'],
        'cornerWinHandle': corner_wins[0]['handle'] if corner_wins else None,
        'deletedHandle': win_c['handle'] if args.test_delete_add else None,
        'addedHandle': added_handle,
    }
    (work_dir / 'verify-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
