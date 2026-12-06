import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import pymupdf

NATIVE_DIR = Path(__file__).resolve().parent
SKILL = NATIVE_DIR.parent
if str(NATIVE_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_DIR))

from ac_room_coverage import (
    ambiguous_living_hall,
    expected_kd_for_room,
    is_excluded_living_room,
    required_room,
)
import indoor_ac as ac
import plan_job_review
import plan_local_repair
import plan_source_intake
from plan_runtime_identity import digest, write_new
import runtime_preflight
import source_bound_draw


def project():
    frame = [[-450, 180], [450, 180], [450, 580], [-450, 580]]
    body = [[-350, -350], [350, -350], [350, -120], [-350, -120]]
    room = dict(name='主卧', floor=1, handle='A')
    choice = dict(slot='north', body=body, air=[0, -1], hole=[0, 0], normal=[0, 1],
                  wall='W', kd='KD1', sleeveLength=300, leader=[[0, 0], [500, 500], [600, 500]],
                  labelAt=[605, 490])
    return dict(frontNormal=[0, -1], entranceEvidence='首层门廊', kdTextHeight=250,
                holes={'KD1': dict(kind='挂', diameterMM=80, heightMM=2600)},
                slots={'north': dict(frame=frame, textHeight=240)},
                systems=[dict(rooms=[room], kind='挂', target=[0, -1800], candidates=[choice])])


def capture(job):
    geometry = ac.generate(job)
    kd = job['systems'][0]['candidates'][0]['kd']
    room_name = job['systems'][0]['rooms'][0]['name']
    room_handle = job['systems'][0]['rooms'][0]['handle']
    rows = [dict(type='TDbText', layer='A-房间名称', handle=room_handle, bounds=[[-5, -1850], [150, -1800]], parts=[dict(value=room_name)]),
            dict(type='TDbWall', layer='A-WALL', handle='W', grips=[[-2000, 0], [2000, 0]], bounds=[[-2000, -100], [2000, 100]])]
    for i, s in enumerate(geometry['architecturalLines']):
        rows.append(dict(type='AcDbPolyline', layer=s['layer'], handle=str(i), vertices=s['points'], closed=s['closed']))
    bounds = [[605, 490], [1000, 700]]
    rows.append(dict(type='AcDbText', layer=ac.NOTE, handle='K', bounds=bounds, parts=[dict(value=kd, bounds=bounds)]))
    frame = job['slots']['north']['frame']
    parts = [dict(kind='frame', closed=True, points=frame), dict(kind='line', points=[frame[0], frame[2]]),
             dict(kind='text', value='AC', corners=[[-90, 320], [90, 320], [90, 430], [-90, 430]])]
    rows.append(dict(type='AcDbBlockReference', layer=ac.UNIT, handle='S', acParts=parts, bounds=[[-450, 180], [450, 580]]))
    return rows


def _write_model_folder(folder: Path, drawing: Path, rows: list[dict], extra_products: dict | None = None):
    folder.mkdir(parents=True, exist_ok=True)
    model_path = folder / 'model.jsonl'
    model_path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
    products = {'model.jsonl': digest(model_path)}
    if extra_products:
        products.update(extra_products)
    (folder / 'result.json').unlink(missing_ok=True)
    write_new(folder / 'result.json', {'sourceSHA256': digest(drawing), 'products': products})
    return model_path


class TestIndoorAC(unittest.TestCase):
    def test_geometry_and_measured_port(self):
        job = project()
        result = ac.check(capture(job), job)
        self.assertTrue(result['verified'], result['issues'])
        self.assertEqual(120, result['rooms'][0]['gapMM'])
        self.assertEqual(20, result['rooms'][0]['wallGapMM'])
        self.assertEqual('0', result['rooms'][0]['indoor'])
        self.assertEqual('6', result['rooms'][0]['leader'])
        self.assertEqual([[605, 490], [1000, 700]], result['rooms'][0]['kdBounds'])

    def test_layer_specs_use_template_equipment_aci_210(self):
        geometry = ac.generate(project())
        specs = {row['name']: row for row in geometry['layerSpecs']}
        self.assertEqual(set(specs), {ac.UNIT, ac.PIPE, ac.HOLE, ac.NOTE})
        for name, row in specs.items():
            self.assertEqual(row['aci'], 210, f'{name} must use ACI 210 to avoid ACI 4 wall thickness')
            self.assertNotEqual(row['aci'], 4)

    def test_missing_basis_and_missing_room(self):
        job = project()
        rows = capture(job)
        self.assertFalse(ac.check(rows, None)['verified'])
        second = dict(rows[0], handle='A2')
        self.assertFalse(ac.check(rows + [second], job)['verified'])

    def test_reopened_failures(self):
        for fault in ('折管', '反向出风', '框外字', '缺斜线', '单独AC', '穿第二墙', '孔偏移'):
            with self.subTest(fault=fault):
                job = project()
                rows = capture(job)
                if fault == '折管':
                    next(r for r in rows if r['layer'] == ac.PIPE)['vertices'].insert(1, (15, 0))
                elif fault == '反向出风':
                    arrow = next(r for r in rows if len(r.get('vertices', [])) == 3)['vertices']
                    arrow[1] = (arrow[1][0], 2 * arrow[0][1] - arrow[1][1])
                elif fault == '框外字':
                    rows[-1]['acParts'][2]['corners'][0] = [-890, 320]
                elif fault == '缺斜线':
                    rows[-1]['acParts'].pop(1)
                elif fault == '单独AC':
                    rows.append(dict(type='AcDbText', layer=ac.NOTE, handle='X', parts=[dict(value='AC')]))
                elif fault == '穿第二墙':
                    rows.append(dict(rows[1], handle='W2', grips=[[-100, 140], [100, 140]]))
                else:
                    job['systems'][0]['candidates'][0]['hole'] = [20, 0]
                self.assertFalse(ac.check(rows, job)['verified'])

    def test_existing_before_new_and_front_policy(self):
        job = project()
        other = copy.deepcopy(job['slots']['north'])
        other['host'] = 'PLATFORM'
        job['slots']['existing'] = other
        choice = job['systems'][0]['candidates'][0]
        job['systems'][0]['candidates'].append(dict(choice, slot='existing'))
        self.assertEqual('existing', ac.select(job)[0][1]['slot'])
        job['frontNormal'] = [0, 1]
        self.assertEqual('existing', ac.select(job)[0][1]['slot'])
        job['systems'][0]['candidates'].pop()
        with self.assertRaisesRegex(ValueError, '入口正面'):
            ac.select(job)

    def test_no_double_booking(self):
        job = project()
        job['systems'].append(copy.deepcopy(job['systems'][0]))
        with self.assertRaisesRegex(ValueError, '槽位不足'):
            ac.select(job)

    def test_required_room_matrix_and_multi_leaf_tdbtext(self):
        positives = [
            '主卧', '次卧1', '客厅', '餐厅', '二层客厅',
            '西餐厅', '早餐厅', '品茶室', '南卧', '北卧', '套卧', '女儿房',
            '影音室', '活动室', '健身房', '休闲厅', '书画室', '1F餐厅', 'B1影音室',
            '主卧(含主卫)', '主卧带阳台', '带露台茶室', '客 厅',
        ]
        negatives = [
            '客厅上空', '挑空客厅', '起居室', '起居厅', '二层起居厅',
            '主卧阳台', '阳台', '露台', '主卫', '公卫',
            '卫生间', '厨房', '衣帽间', '茶水间', '楼梯间', '走廊', '设备间', '',
        ]
        for name in positives:
            with self.subTest(positive=name):
                self.assertTrue(required_room(name), f'Expected required_room({name!r}) to be True')
        for name in negatives:
            with self.subTest(negative=name):
                self.assertFalse(required_room(name), f'Expected required_room({name!r}) to be False')

        self.assertTrue(is_excluded_living_room('起居室'))
        self.assertTrue(ambiguous_living_hall('起居厅'))
        self.assertTrue(ambiguous_living_hall('二层起居厅'))
        self.assertEqual(expected_kd_for_room('客厅'), 'KD2')
        self.assertEqual(expected_kd_for_room('餐厅'), 'KD2')
        self.assertEqual(expected_kd_for_room('主卧'), 'KD1')
        self.assertIsNone(expected_kd_for_room('起居室'))

        multi_row = {
            'handle': 'RM1',
            'type': 'TDbText',
            'layer': 'A-房间名称',
            'bounds': [[-10, -1850], [150, -1800]],
            'parts': [{'value': '客'}, {'value': '厅'}],
        }
        self.assertEqual(ac.room_names(multi_row), ['客厅'])
        self.assertEqual(ac.eligible([multi_row]), {'RM1'})

        job = project()
        job['holes'] = {'KD2': dict(kind='柜', diameterMM=120, heightMM=200)}
        job['systems'][0]['kind'] = '柜'
        job['systems'][0]['rooms'][0] = dict(name='客厅', floor=1, handle='RM1')
        job['systems'][0]['candidates'][0]['kd'] = 'KD2'
        rows = capture(job)
        rows[0] = multi_row
        res = ac.check(rows, job)
        self.assertTrue(res['verified'], res['issues'])

    def test_reuse_block_on_ac_platform_layer_and_unrelated_platform(self):
        job = project()
        job['slots']['north']['reuseBlock'] = 'S'
        rows = capture(job)
        rows[-1]['layer'] = 'A-空调机位'
        # An unrelated original platform block on A-空调机位 must not break registered AC verification.
        rows.append(dict(type='AcDbBlockReference', layer='A-空调机位', handle='PLAT_OTHER', acParts=[]))
        res = ac.check(rows, job)
        self.assertTrue(res['verified'], res['issues'])

    def test_planned_rainwater_is_shared_with_outdoor_selection(self):
        pipe = dict(floor=2, tag='Y4', point=[200, 500], radiusMM=55)
        extra = dict(floor=1, tag='Y4', point=[200, 500], radiusMM=55)
        original = dict(systems=[], rainwaterPipes=[pipe, extra])
        basis = dict(indoorAC=original, constructionDepth=dict(rainwaterPipes=[pipe]))
        combined = ac.project_from_basis(basis)
        self.assertEqual(combined['rainwaterPipes'], [pipe, extra])
        self.assertIsNot(combined['rainwaterPipes'], original['rainwaterPipes'])
        self.assertIsNone(ac.project_from_basis(dict(constructionDepth=basis['constructionDepth'])))

    def test_model_from_survey_and_source_bound_draw_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.dwg'
            src.write_bytes(b'source-dwg')
            src_sha = digest(src)
            survey_dir = root / 'survey-1'
            survey_dir.mkdir()
            survey_path = survey_dir / 'survey.json'
            survey_payload = {
                'objects': [
                    {'handle': 'W1', 'type': 'TDbWall', 'layer': 'A-WALL',
                     'grips': [[-1000, 0, 0], [1000, 0, 0]], 'bounds': [[-1000, -100, 0], [1000, 100, 3300]]},
                    {'handle': 'C1', 'type': 'TDbColumn', 'layer': 'A-COLUMN', 'floor': 2,
                     'geometry': {'closed': True, 'vertices': [[2200, 0], [2400, 200], [2200, 400], [2000, 200]]},
                     'bounds': [[2000, 0, 0], [2400, 400, 3300]]},
                ]
            }
            write_new(survey_path, survey_payload)
            write_new(survey_dir / 'receipt.json', {
                'sourceSHA256': src_sha,
                'products': {'survey.json': digest(survey_path)},
            })
            rows = ac.model_from_survey(survey_path, src)
            walls, obs = ac.model_obstacles(rows)
            self.assertIn('W1', walls)
            self.assertEqual(len(obs), 1)
            self.assertEqual(rows[0]['bounds'], [[-1000, -100], [1000, 100]])
            self.assertEqual(rows[1]['floor'], 2)
            self.assertEqual(rows[1]['vertices'], survey_payload['objects'][1]['geometry']['vertices'])

            plan_path = root / 'plan.json'
            basis_path = root / 'review-basis.json'
            write_new(root / 'intake-summary.json', {'sourceSHA256': src_sha, 'surveyDirectory': str(survey_dir)})
            resolved = source_bound_draw._resolve_ac_model(src, src_sha, plan_path, basis_path)
            self.assertIsNotNone(resolved)
            self.assertEqual(len(resolved), 2)

            # Tampering survey.json must be rejected.
            survey_path.write_text('{"objects":[]}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '体检数据与指定 DWG 指纹不符'):
                ac.model_from_survey(survey_path, src)

    def test_source_bound_draw_generate_skips_review_session_with_intake_survey(self):
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.dwg'
            src.write_bytes(b'src-dwg')
            src_sha = digest(src)
            survey_dir = root / 'survey-1'
            survey_dir.mkdir()
            survey_path = survey_dir / 'survey.json'
            write_new(survey_path, {
                'objects': [
                    {'handle': 'W', 'type': 'TDbWall', 'layer': 'A-WALL',
                     'grips': [[-2000, 0, 0], [2000, 0, 0]], 'bounds': [[-2000, -100, 0], [2000, 100, 3300]]},
                ]
            })
            write_new(survey_dir / 'receipt.json', {'sourceSHA256': src_sha, 'products': {'survey.json': digest(survey_path)}})
            write_new(root / 'intake-summary.json', {'sourceSHA256': src_sha, 'surveyDirectory': str(survey_dir)})
            plan_path = root / 'plan.json'
            basis_path = root / 'basis.json'
            write_new(plan_path, {'sourceSHA256': src_sha, 'rooms': [{'handle': 'A', 'name': '主卧', 'center': [0, -1800]}]})
            write_new(basis_path, {'sourceSHA256': src_sha, 'indoorAC': project()})
            out_dwg = root / 'out.dwg'
            lock_path = root / 'lock.json'
            write_new(lock_path, {
                'selected': str(SKILL),
                'files': {'tools/SourcePlan.dll': digest(SKILL / 'tools/SourcePlan.dll')},
            })

            class FakeSP:
                def __init__(self, *a, **kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, op, spath, out_dir, extra=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    cand = out_dir / 'candidate.dwg'
                    cand.write_bytes(b'written-dwg')
                    (out_dir / 'module-readback.sha256').write_text(digest(SKILL / 'tools/SourcePlan.dll'), encoding='utf-8')
                    write_new(out_dir / 'written.json', {})
                    write_new(out_dir / 'receipt.json', {'sourceSHA256': src_sha, 'products': {'candidate.dwg': digest(cand)}})

            with mock.patch.object(source_bound_draw, 'verify', return_value={'selected': str(SKILL), 'files': {'tools/SourcePlan.dll': digest(SKILL / 'tools/SourcePlan.dll')}}), \
                 mock.patch.object(source_bound_draw, 'entry_rule_preflight', return_value={'ok': True}), \
                 mock.patch.object(source_bound_draw, 'run_generation_step', lambda root, *a, **kw: FakeSP().execute(*a, **kw)), \
                 mock.patch('drawing_review_host.ReviewSession', side_effect=AssertionError('ReviewSession must not be started when intake survey exists')), \
                 mock.patch.dict('os.environ', {'PLAN_DRAW_RELEASE_LOCK': str(lock_path)}):
                source_bound_draw.generate(src, plan_path, basis_path, out_dwg, root / 'work')
            self.assertTrue(out_dwg.is_file())

    def test_check_print_verifies_kd_indoor_and_rejects_caption_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'final.dwg'
            dwg.write_bytes(b'final-dwg')
            plots = root / 'plots'
            plots.mkdir()
            job = project()
            rows = capture(job)
            # Add a TDbOpening far away (passing) and optionally colliding with AC box.
            opening = {
                'handle': 'OP1',
                'type': 'TDbOpening',
                'layer': 'A-WINDOW',
                'parts': [{'kind': 'text', 'value': 'C1515', 'bounds': [[5000, 5000], [5600, 5300]]}],
            }
            check_res = ac.check(rows, job)
            self.assertTrue(check_res['verified'], check_res['issues'])

            viewports = {'一层建筑平面': [{
                'paper': [200.0, 150.0],
                'target': [0.0, 0.0],
                'centre': [0.0, 0.0],
                'scale': 0.01,
                'width': 380.0,
                'height': 260.0,
                'directionZ': 1.0,
                'twist': 0.0,
            }]}
            vp_path = plots / 'viewports.json'
            write_new(vp_path, viewports)

            from plotted_caption_heights import MM_PER_POINT, project as proj_box
            page_h_pt = 297.0 / MM_PER_POINT
            page_h_mm = 297.0

            def build_pdf(*, omit_kd=False, omit_leader=False, omit_indoor=False, overlap_opening=False, overlap_frame_opening=False):
                doc = pymupdf.open()
                page = doc.new_page(width=420.0 / MM_PER_POINT, height=page_h_pt)

                def to_pt(pt_xy):
                    px, py, _, _ = proj_box([pt_xy, pt_xy], viewports['一层建筑平面'][0], page_h_mm)
                    return pymupdf.Point(px / MM_PER_POINT, py / MM_PER_POINT)

                def draw_seg(p0, p1, layer):
                    shape = page.new_shape()
                    shape.draw_line(to_pt(p0), to_pt(p1))
                    shape.finish(color=(0, 0, 0), width=0.3, oc=doc.add_ocg(layer) if False else 0)
                    shape.commit()

                # PyMuPDF new_shape doesn't set OCG layer easily via name; test via mocked get_drawings on saved single-page PDF
                shape = page.new_shape()
                shape.draw_line((10, 10), (20, 20))
                shape.finish(color=(0, 0, 0), width=0.5)
                shape.commit()
                pdf_path = plots / 'sheet-1.pdf'
                doc.save(pdf_path)
                doc.close()

                pipe_v = next(r['vertices'] for r in rows if r['layer'] == ac.PIPE)
                ind_v = next(r['vertices'] for r in rows if r['layer'] == ac.UNIT and r.get('closed'))
                lead_v = next(r['vertices'] for r in rows if r['layer'] == ac.NOTE and r.get('vertices'))
                p0, p1 = proj_box([pipe_v[0], pipe_v[0]], viewports['一层建筑平面'][0], page_h_mm), proj_box([pipe_v[1], pipe_v[1]], viewports['一层建筑平面'][0], page_h_mm)
                pipe_pt = (pymupdf.Point(p0[0] / MM_PER_POINT, p0[1] / MM_PER_POINT),
                           pymupdf.Point(p1[0] / MM_PER_POINT, p1[1] / MM_PER_POINT))

                def box_to_pt_rect(b):
                    x0, y0, x1, y1 = proj_box(b, viewports['一层建筑平面'][0], page_h_mm)
                    return pymupdf.Rect(x0 / MM_PER_POINT, y0 / MM_PER_POINT, x1 / MM_PER_POINT, y1 / MM_PER_POINT)

                ac_rect = box_to_pt_rect([[-80, 330], [80, 420]])
                ind_rect = box_to_pt_rect([[-340, -340], [340, -130]])
                lead_rect = box_to_pt_rect([[0, 0], [600, 500]])
                kd_rect = box_to_pt_rect([[610, 495], [990, 695]])

                drawings = [
                    {'type': 's', 'layer': ac.PIPE, 'items': [('l', pipe_pt[0], pipe_pt[1])], 'rect': pymupdf.Rect(pipe_pt[0], pipe_pt[1])},
                    {'type': 's', 'layer': ac.UNIT, 'items': [], 'rect': ac_rect},
                ]
                if not omit_indoor:
                    drawings.append({'type': 's', 'layer': ac.UNIT, 'items': [], 'rect': ind_rect})
                if not omit_leader:
                    drawings.append({'type': 's', 'layer': ac.NOTE, 'items': [], 'rect': lead_rect})
                if not omit_kd:
                    drawings.append({'type': 's', 'layer': ac.NOTE, 'items': [], 'rect': kd_rect})

                cur_rows = list(rows)
                op_row = copy.deepcopy(opening)
                if overlap_opening:
                    op_row['parts'][0]['bounds'] = [[-120, 300], [120, 450]]
                elif overlap_frame_opening:
                    op_row['parts'][0]['bounds'] = [[-430, 190], [-200, 300]]
                cur_rows.append(op_row)
                model_path = _write_model_folder(plots, dwg, cur_rows, {'viewports.json': digest(vp_path), 'sheet-1.pdf': digest(pdf_path)})
                # update layouts in plots/result.json
                res_obj = json.loads((plots / 'result.json').read_text('utf-8-sig'))
                res_obj['layouts'] = ['一层建筑平面']
                (plots / 'result.json').write_text(json.dumps(res_obj), encoding='utf-8')
                return drawings

            drawings_ok = build_pdf()
            with mock.patch.object(pymupdf.Page, 'get_drawings', return_value=drawings_ok):
                found = ac.check_print(plots, dwg, check_res)
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0]['kdVerified'])

            for kw, label in (
                ({'omit_kd': True}, 'missing KD'),
                ({'omit_leader': True}, 'missing leader'),
                ({'omit_indoor': True}, 'missing indoor'),
                ({'overlap_opening': True}, 'AC collides with opening'),
                ({'overlap_frame_opening': True}, 'AC frame collides with opening'),
            ):
                with self.subTest(case=label):
                    drawings_bad = build_pdf(**kw)
                    with mock.patch.object(pymupdf.Page, 'get_drawings', return_value=drawings_bad):
                        with self.assertRaises(ValueError) as ctx:
                            ac.check_print(plots, dwg, check_res)
                    if kw.get('overlap_opening') or kw.get('overlap_frame_opening'):
                        self.assertIn('重叠', str(ctx.exception))

    def test_job_review_handles_ac_print_failure_and_checklist(self):
        self.enterContext(mock.patch('p0_review.locate_survey', return_value=Path('mock-survey.json')))
        self.enterContext(mock.patch('p0_review.report', return_value={'verified': True, 'issues': []}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.dwg'
            src.write_bytes(b'source-dwg')
            dwg = root / 'candidate.dwg'
            dwg.write_bytes(b'candidate-dwg')
            job = project()
            rows = capture(job)
            basis_path = root / 'basis.json'
            write_new(basis_path, {
                'sourceSHA256': digest(src),
                'layouts': ['一层建筑平面'],
                'allowLegacyNoConstructionDepth': True,
                'indoorAC': job,
                'wallHeights': {'floors': [{'component': '一层建筑平面', 'floor': 1, 'targetMM': 3300, 'walls': [{'handle': 'W', 'height': 3300}]}], 'excludedWalls': []},
            })
            # Write reusable wall readback next to drawing
            write_new(root / 'storey-wall-height-readback.json', {
                'contract': 'plan.final-wall-heights.v1',
                'savedReopened': True,
                'verified': True,
                'outputSHA256': digest(dwg),
                'unresolved': [],
                'expected': {'excludedWalls': []},
                'walls': [{'panel': '一层建筑平面', 'floor': 1, 'object': 'W', 'actualHeight': 3300.0,
                           'targetHeight': 3300.0, 'nativeLowWall': False, 'protectedFields': {'h': 'verified'}}],
            })

            class FakeRev:
                def __init__(self, *a, **kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, d_path, out_dir, layouts=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    model = out_dir / 'model.jsonl'
                    model.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
                    write_new(out_dir / 'layouts.json', ['一层建筑平面'])
                    prods = {'model.jsonl': digest(model)}
                    if layouts:
                        p = out_dir / 'sheet-1.pdf'
                        doc = pymupdf.open()
                        page = doc.new_page()
                        page.draw_line((10, 10), (100, 100))
                        doc.save(p)
                        doc.close()
                        vp = out_dir / 'viewports.json'
                        write_new(vp, {'一层建筑平面': []})
                        prods['sheet-1.pdf'] = digest(p)
                        prods['viewports.json'] = digest(vp)
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'layouts': list(layouts), 'products': prods})

            def fake_assess(folder, basis, orig):
                return {'counts': {}, 'issues': [], 'repairs': [], 'scope': {'layers': 1}}

            # 1. check_print ValueError must produce verified=False in review.json (not uncaught crash)
            work1 = root / 'rev-fail'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch('indoor_ac.check_print', side_effect=ValueError('一层建筑平面 出图未匹配直管或框内 AC 字形')):
                ok = plan_job_review.review(src, dwg, basis_path, work1, SKILL, final=True)
            self.assertFalse(ok)
            rev1 = json.loads((work1 / 'review.json').read_text('utf-8'))
            self.assertFalse(rev1['verified'])
            self.assertEqual(rev1['counts'].get('indoor-ac-print'), 1)

            # 2. Passing review emits AC checklist line & indoorACEvidence
            work2 = root / 'rev-ok'
            def measured(plots, drawing, report):
                block = report['rooms'][0]['block']
                ink = {'coverage': 'measured', 'otherLayerPixels': 0, 'visibleOtherLayerPixels': 0}
                return [{'block': block, 'layout': '一层建筑平面', 'pdfSHA256': digest(plots / 'sheet-1.pdf'),
                         'letterInk': {'AC': ink, 'KD': ink}}]
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch('indoor_ac.check_print', side_effect=measured):
                ok2 = plan_job_review.review(src, dwg, basis_path, work2, SKILL, final=True)
            self.assertTrue(ok2)
            rev2 = json.loads((work2 / 'review.json').read_text('utf-8'))
            self.assertIn('check', rev2['indoorACEvidence'])
            self.assertIn('print', rev2['indoorACEvidence'])
            checklist_txt = (work2 / 'candidate_同版核对单.txt').read_text('utf-8-sig')
            self.assertIn('室内空调 1 间', checklist_txt)
            self.assertIn('纸面防撞未执行', checklist_txt)  # documented legacy depth exemption
            def uncertain(*args):
                paper = measured(*args)
                paper[0]['letterInk']['AC'] = {'coverage': 'unverified'}
                return paper
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch('indoor_ac.check_print', side_effect=uncertain):
                for name, options in [('final', {'final': True}), ('ac', {'ac_plot_check': True})]:
                    dest = root / ('unverified-' + name)
                    self.assertFalse(plan_job_review.review(src, dwg, basis_path, dest, SKILL, **options))
                    result = json.loads((dest / 'review.json').read_bytes())
                    self.assertEqual(result['counts']['indoor-ac-print'], 1)
                    self.assertEqual(result['deliveryFiles'], [])

    def test_local_repair_plot_check_runs_indoor_ac(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.dwg'
            src.write_bytes(b'src')
            in_dwg = root / 'in.dwg'
            in_dwg.write_bytes(b'in')
            out_dwg = root / 'out.dwg'
            spec = root / 'repair.json'
            basis = root / 'basis.json'
            write_new(spec, {'originalSHA256': digest(src), 'inputSHA256': digest(in_dwg), 'rooms': []})
            write_new(basis, {'sourceSHA256': digest(src), 'layouts': ['一层建筑平面'], 'indoorAC': project()})

            class FakeSP:
                def __init__(self, *a, **kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, op, spath, out_dir, extra=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    cand = out_dir / 'candidate.dwg'
                    cand.write_bytes(b'repaired')
                    write_new(out_dir / 'receipt.json', {'sourceSHA256': digest(spath), 'products': {'candidate.dwg': digest(cand)}})

            class FakeRev:
                def __init__(self, *a, **kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, d_path, out_dir, layouts=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    # Empty model fails indoor_ac.check
                    m = out_dir / 'model.jsonl'
                    m.write_text('', encoding='utf-8-sig')
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'products': {'model.jsonl': digest(m)}})

            with mock.patch.object(plan_local_repair, 'SourcePlanSession', FakeSP), \
                 mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch('plan_drawing_scope.assess', return_value={'counts': {}, 'issues': [], 'repairs': [], 'scope': {'layers': 1}}):
                with self.assertRaisesRegex(ValueError, '局部修正后快速实打/读回仍有未通过项'):
                    plan_local_repair.local_repair(src, in_dwg, spec, out_dwg, root / 'work', workspace=SKILL, basis_path=basis, plot_check=True)
            rep = next((root / 'work').rglob('local-repair-report.json'))
            data = json.loads(rep.read_text('utf-8'))
            self.assertFalse(data['plotCheck']['indoorACVerified'])
            self.assertEqual(data['plotCheck']['counts'].get('indoor-ac'), 1)
            self.assertIsInstance(data['plotCheck']['issues'][0], dict)

    def test_intake_emits_ac_section_and_platform_candidates(self):
        survey = {
            'objects': [
                {'handle': 'R0', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[-500, 0, 0], [-100, 100, 0]],
                 'geometry': {'children': [{'value': '主卧'}]}},
                {'handle': 'R1', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[0, 0, 0], [200, 100, 0]],
                 'geometry': {'children': [{'value': '二层'}, {'value': '起居厅'}]}},
                {'handle': 'AC1', 'type': 'AcDbBlockReference', 'layer': 'A-空调机位', 'blockName': 'AC_UNIT',
                 'bounds': [[1000, 0, 0], [1800, 400, 0]]},
            ]
        }
        summary, md = plan_source_intake.build_intake_report('A' * 64, survey, [])
        self.assertEqual([r['name'] for r in summary['indoorACRooms']], ['主卧'])
        self.assertEqual(summary['indoorACRooms'][0]['recommendedKD'], 'KD1')
        self.assertEqual(
            [r['name'] for r in summary['constructionDepthCandidates']['ambiguousLivingHalls']],
            ['二层起居厅'],
        )
        self.assertEqual([p['handle'] for p in summary['indoorACPlatformCandidates']], ['AC1'])
        self.assertIn('五、室内空调强制规则初筛与待确认项', md)
        self.assertIn('六、施工图深度扩展规则一次确认清单', md)
        self.assertIn('二层起居厅', md)
        self.assertIn('AC1', md)

    def test_kd_room_type_constraints_and_outdoor_opening_collision(self):
        # 客厅 must use KD2 (Φ120/200mm), rejecting KD1.
        job_living = project()
        job_living['systems'][0]['rooms'][0]['name'] = '客厅'
        bad_living = ac.check(capture(job_living), job_living)
        self.assertFalse(bad_living['verified'])
        self.assertTrue(any('KD2' in i for i in bad_living['issues']), bad_living['issues'])

        # 餐厅 requires KD2 and passes when configured cleanly.
        job_dining = project()
        job_dining['holes'] = {'KD2': dict(kind='柜', diameterMM=120, heightMM=200)}
        job_dining['systems'][0]['kind'] = '柜'
        job_dining['systems'][0]['rooms'][0]['name'] = '餐厅'
        job_dining['systems'][0]['candidates'][0]['kd'] = 'KD2'
        self.assertTrue(ac.check(capture(job_dining), job_dining)['verified'])

        # 主卧 rejects KD2.
        job_bed = project()
        job_bed['holes'] = {'KD2': dict(kind='柜', diameterMM=120, heightMM=200)}
        job_bed['systems'][0]['kind'] = '柜'
        job_bed['systems'][0]['candidates'][0]['kd'] = 'KD2'
        bad_bed = ac.check(capture(job_bed), job_bed)
        self.assertFalse(bad_bed['verified'])
        self.assertTrue(any('KD1' in i or 'KD3' in i for i in bad_bed['issues']), bad_bed['issues'])

        # 起居室 is excluded from AC by default.
        job_qjs = project()
        job_qjs['systems'][0]['rooms'][0]['name'] = '起居室'
        bad_qjs = ac.check(capture(job_qjs), job_qjs)
        self.assertFalse(bad_qjs['verified'])
        self.assertTrue(any('起居室' in i for i in bad_qjs['issues']), bad_qjs['issues'])

        # Outdoor AC frame (outside AC text ink) overlapping a TDbOpening caption fails ac.check().
        job_col = project()
        rows_col = capture(job_col)
        rows_col.append({
            'type': 'TDbOpening',
            'layer': 'WINDOW_TEXT',
            'handle': 'OP1',
            'bounds': [[-430, 190], [-200, 300]],
            'text': 'C1515',
            'parts': [{'value': 'C1515', 'bounds': [[-430, 190], [-200, 300]]}],
        })
        bad_col = ac.check(rows_col, job_col)
        self.assertFalse(bad_col['verified'])
        self.assertTrue(any('门窗' in i or '重叠' in i for i in bad_col['issues']), bad_col['issues'])

    def test_preflight_ps1_and_csharp_invariants(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = runtime_preflight.main(['--list-modes'])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        eng = payload['sourcePlanEngine']
        self.assertTrue(eng['indoorACReady'])
        self.assertEqual(eng['indoorACEntry'], 'tools/Invoke-PlanIndoorAC.ps1')
        self.assertIn('indoor-ac-rules', eng['capabilities'])

        ps1 = SKILL / 'tools/Invoke-PlanIndoorAC.ps1'
        self.assertTrue(ps1.read_bytes().startswith(b'\xef\xbb\xbf'))
        ps1_txt = ps1.read_text('utf-8-sig')
        self.assertIn('Get-PlanFileSha256', ps1_txt)
        self.assertNotIn('Get-FileHash', ps1_txt)

        build_cs = (SKILL / 'native/source_plan/SourcePlanBuild.cs').read_text('utf-8-sig')
        self.assertIn('public bool acOnly', build_cs)
        blocks_cs = (SKILL / 'native/source_plan/IndoorAcBlocks.cs').read_text('utf-8-sig')
        self.assertIn('insert.SetDatabaseDefaults(db);', blocks_cs)
        self.assertIn('ColorIndex = 256', blocks_cs)
        rev_cs = (SKILL / 'native/PlanDrawingReview.cs').read_text('utf-8-sig')
        self.assertIn('A-空调机位', rev_cs)
        self.assertIn('A-空调、燃气专业设备', rev_cs)

    def test_package_metadata_and_installer_dependencies(self):
        pkg = json.loads((SKILL / 'PACKAGE-INFO.json').read_text('utf-8-sig'))
        self.assertEqual(pkg['sourcePlanSHA256'], digest(SKILL / 'tools/SourcePlan.dll'))
        self.assertEqual(pkg['sourcePlanLevelSHA256'], digest(SKILL / 'tools/SourcePlanLevel.arx'))
        self.assertEqual(pkg['drawingReviewSHA256'], digest(SKILL / 'tools/PlanDrawingReview.dll'))
        self.assertEqual(pkg['ownedHostHelpersSHA256'], digest(SKILL / 'host/controller/OwnedHostHelpers.dll'))
        self.assertNotIn('moduleSHA256', pkg)
        self.assertNotIn('bridgeSHA256', pkg)
        req_text = ' '.join(pkg.get('systemRequirements', []))
        self.assertIn('shapely', req_text)
        self.assertIn('scipy', req_text)

        readme = (SKILL / 'README.md').read_text('utf-8-sig')
        self.assertIn(pkg['packageVersion'], readme)
        self.assertIn('Invoke-PlanIndoorAC.ps1', readme)

        installer = SKILL / 'tools/Install-PlanDraw.ps1'
        self.assertTrue(installer.read_bytes().startswith(b'\xef\xbb\xbf'))
        inst_txt = installer.read_text('utf-8-sig')
        self.assertIn('Get-PlanFileSha256', inst_txt)
        self.assertNotIn('Get-FileHash', inst_txt)
        self.assertIn('shapely', inst_txt)
        self.assertIn('scipy', inst_txt)

        manifest = json.loads((SKILL / 'package-manifest.json').read_text('utf-8-sig'))
        default_lock = json.loads((SKILL / 'assets/release-locks/default.json').read_text('utf-8-sig'))['files']
        self.assertEqual(pkg['manifestFileCount'], len(manifest))
        self.assertTrue(set(default_lock).issubset(manifest), sorted(set(default_lock) - set(manifest)))
        for rel, expected_sha in default_lock.items():
            self.assertEqual(manifest[rel], expected_sha, rel)

    def test_porch_forbidden_zone_and_dining_table_noblow(self):
        # 1. Outdoor unit intersecting entrance porch forbidden zone must be rejected
        job_porch = project()
        rows_porch = capture(job_porch)
        job_porch['porchForbiddenZones'] = [[[-600, 100], [600, 100], [600, 700], [-600, 700]]]
        with self.assertRaisesRegex(ValueError, '门廊'):
            ac.select(job_porch)
        res_porch = ac.check(rows_porch, job_porch)
        self.assertFalse(res_porch['verified'])
        self.assertTrue(any('门廊' in i for i in res_porch['issues']), res_porch['issues'])

        # 2. Dining room cabinet AC blowing onto dining table noBlow polygon must be rejected
        job_dining = project()
        job_dining['holes'] = {'KD2': dict(kind='柜', diameterMM=120, heightMM=200)}
        job_dining['systems'][0]['kind'] = '柜'
        job_dining['systems'][0]['rooms'][0]['name'] = '餐厅'
        job_dining['systems'][0]['candidates'][0]['kd'] = 'KD2'
        rows_dining = capture(job_dining)
        job_dining['systems'][0]['noBlow'] = [[[-200, -1000], [200, -1000], [200, -1300], [-200, -1300]]]
        with self.assertRaisesRegex(ValueError, '直吹|固定座位'):
            ac.select(job_dining)
        res_dining = ac.check(rows_dining, job_dining)
        self.assertFalse(res_dining['verified'])

    def test_porch_furniture_review_gates_and_kd_near_clearance(self):
        # 1. porchReviewRequired blocks empty porchForbiddenZones unless porchClearanceConfirmed=True
        job_p = project()
        job_p['porchReviewRequired'] = True
        with self.assertRaisesRegex(ValueError, '门廊'):
            ac.select(job_p)
        job_p['porchClearanceConfirmed'] = True
        self.assertTrue(ac.select(job_p))

        # 2. furnitureReviewRequired blocks 客厅/餐厅 cabinet AC without noBlow or furnitureReview
        job_f = project()
        job_f['holes'] = {'KD2': dict(kind='柜', diameterMM=120, heightMM=200)}
        job_f['systems'][0]['kind'] = '柜'
        job_f['systems'][0]['rooms'][0]['name'] = '餐厅'
        job_f['systems'][0]['candidates'][0]['kd'] = 'KD2'
        job_f['furnitureReviewRequired'] = True
        with self.assertRaisesRegex(ValueError, 'noBlow|furnitureReview'):
            ac.select(job_f)
        job_f['systems'][0]['furnitureReview'] = '已核对餐桌位置'
        self.assertTrue(ac.select(job_f))

        # 3. check_print rejects near-touching KD label within 1.0 mm paper clearance of opening caption
        import tempfile, pymupdf
        from plotted_caption_heights import MM_PER_POINT
        from plan_runtime_identity import digest, write_new
        job_c = project()
        rows = capture(job_c)
        # KD1 label bounds from rows
        kd_row = next(r for r in rows if r['layer'] == ac.NOTE and any(p.get('value') == 'KD1' for p in r.get('parts', [])))
        kb = kd_row['parts'][0]['bounds']  # [[minx, miny], [maxx, maxy]]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'dwg')
            plots = root / 'plots'
            plots.mkdir()
            doc = pymupdf.open()
            page = doc.new_page(width=420.0 / MM_PER_POINT, height=297.0 / MM_PER_POINT)
            # Draw minimal vector strokes on required AC layers inside view so layer filters match
            page_h = 297.0
            view = {'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                    'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0}
            from plotted_caption_heights import project as proj_pt
            def to_pdf(pt):
                p = proj_pt([pt, pt], view, page_h)
                return pymupdf.Point(p[0] / MM_PER_POINT, p[1] / MM_PER_POINT)
            pipe_r = next(r for r in rows if r['layer'] == ac.PIPE)
            blk_r = next(r for r in rows if r['type'] == 'AcDbBlockReference' and r['layer'] == ac.UNIT)
            ind_r = next(r for r in rows if r['layer'] == ac.UNIT and r.get('closed') and r.get('vertices'))
            lead_r = next(r for r in rows if r['layer'] == ac.NOTE and r.get('vertices'))
            ac_glyph = next(p for p in blk_r['acParts'] if p.get('value') == 'AC')
            gx0, gy0 = ac_glyph['corners'][0]
            gx1, gy1 = ac_glyph['corners'][2]
            shape = page.new_shape()
            shape.draw_line(to_pdf(pipe_r['vertices'][0]), to_pdf(pipe_r['vertices'][1]))
            shape.finish(color=(0, 0, 0), oc=0)
            doc.save(plots / 'raw.pdf')
            doc.close()
        # Simpler deterministic unit check of report geometry via check_print using real OCG layers:
        with tempfile.TemporaryDirectory() as tmp2:
            root = Path(tmp2)
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'dwg')
            plots = root / 'plots'
            plots.mkdir()
            # Add a TDbOpening caption 0.5 mm (50 model units at scale 0.01) to the right of KD1
            rows_near = list(rows) + [{
                'handle': 'WIN_NEAR', 'type': 'TDbOpening', 'layer': 'A-WINDOW',
                'bounds': [[kb[1][0] + 50.0, kb[0][1]], [kb[1][0] + 150.0, kb[1][1]]],
                'parts': [{'kind': 'text', 'value': 'C1515',
                           'bounds': [[kb[1][0] + 50.0, kb[0][1]], [kb[1][0] + 150.0, kb[1][1]]]}],
            }]
            report = ac.check(rows, job_c)
            self.assertTrue(report['verified'], report['issues'])
            mp = plots / 'model.jsonl'
            mp.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows_near) + '\n', encoding='utf-8-sig')
            vp = plots / 'viewports.json'
            view = {'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                    'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0}
            write_new(vp, {'1F': [view]})
            pdf_p = plots / 'sheet-1.pdf'
            doc = pymupdf.open()
            page = doc.new_page(width=420.0 / MM_PER_POINT, height=297.0 / MM_PER_POINT)
            doc.save(pdf_p)
            doc.close()
            write_new(plots / 'result.json', {
                'sourceSHA256': digest(dwg), 'layouts': ['1F'],
                'products': {'model.jsonl': digest(mp), 'viewports.json': digest(vp), 'sheet-1.pdf': digest(pdf_p)},
            })
            # Patch page.get_drawings to emit clean vector rects on AC layers matching the report geometry
            from plotted_caption_heights import project as proj_pt
            pipe_r = next(r for r in rows if r['layer'] == ac.PIPE)
            blk_r = next(r for r in rows if r['type'] == 'AcDbBlockReference' and r['layer'] == ac.UNIT)
            ind_r = next(r for r in rows if r['layer'] == ac.UNIT and r.get('closed') and r.get('vertices'))
            lead_r = next(r for r in rows if r['layer'] == ac.NOTE and r.get('vertices'))
            ac_glyph = next(p for p in blk_r['acParts'] if p.get('value') == 'AC')
            p0, p1 = [proj_pt([v, v], view, 297.0) for v in pipe_r['vertices']]
            from shapely.geometry import Polygon as SPoly
            ac_b = SPoly(ac_glyph['corners']).bounds
            ink_p = proj_pt([(ac_b[0], ac_b[1]), (ac_b[2], ac_b[3])], view, 297.0)
            ind_b = SPoly(ind_r['vertices']).bounds
            ind_p = proj_pt([(ind_b[0], ind_b[1]), (ind_b[2], ind_b[3])], view, 297.0)
            l_p = proj_pt([lead_r['vertices'][0], lead_r['vertices'][-1]], view, 297.0)
            k_p = proj_pt(kb, view, 297.0)
            fake_paths = [
                {'layer': ac.PIPE, 'items': [('l', (p0[0]/MM_PER_POINT, p0[1]/MM_PER_POINT), (p1[0]/MM_PER_POINT, p1[1]/MM_PER_POINT))]},
                {'layer': ac.UNIT, 'rect': pymupdf.Rect(ink_p[0]/MM_PER_POINT, ink_p[1]/MM_PER_POINT, ink_p[2]/MM_PER_POINT, ink_p[3]/MM_PER_POINT), 'items': []},
                {'layer': ac.UNIT, 'rect': pymupdf.Rect(ind_p[0]/MM_PER_POINT, ind_p[1]/MM_PER_POINT, ind_p[2]/MM_PER_POINT, ind_p[3]/MM_PER_POINT), 'items': []},
                {'layer': ac.NOTE, 'rect': pymupdf.Rect(l_p[0]/MM_PER_POINT, l_p[1]/MM_PER_POINT, l_p[2]/MM_PER_POINT, l_p[3]/MM_PER_POINT), 'items': []},
                {'layer': ac.NOTE, 'rect': pymupdf.Rect(k_p[0]/MM_PER_POINT, k_p[1]/MM_PER_POINT, k_p[2]/MM_PER_POINT, k_p[3]/MM_PER_POINT), 'items': []},
            ]
            with mock.patch.object(pymupdf.Page, 'get_drawings', return_value=fake_paths):
                with self.assertRaisesRegex(ValueError, '净距不足|重叠'):
                    ac.check_print(plots, dwg, report)
                report['kdOpeningClearanceMM'] = 0.0
                self.assertEqual(len(ac.check_print(plots, dwg, report)), 1)



class TestReadOnlyACPlotReview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / 'source.dwg'
        self.src.write_bytes(b'original-source')
        self.drawing = self.root / 'archived.dwg'
        self.drawing.write_bytes(b'archived-drawing')
        self.layouts = ['建施-01', '建施-02']
        self.basis = dict(sourceSHA256=digest(self.src), layouts=list(self.layouts), indoorAC=project())
        self.rows = capture(self.basis['indoorAC'])
        self.steps = []
        self.enterContext(mock.patch('drawing_review_host.run_review_step', side_effect=self.capture_step))
        self.enterContext(mock.patch('plan_job_review.assess', side_effect=lambda *args:
            dict(issues=[], counts={}, repairs=[], scope={'layers': 1})))
        self.enterContext(mock.patch('p0_review.report', side_effect=AssertionError('AC 专项错误地调用全图 P0')))
        self.paper_check = self.enterContext(mock.patch('indoor_ac.check_print'))

    def capture_step(self, workspace, drawing, output, *, allow_font=False, layouts=()):
        self.assertFalse(allow_font)
        self.assertEqual(self.drawing, drawing)
        self.steps.append(output.name)
        output.mkdir()
        write_new(output / 'layouts.json', list(self.layouts))
        views = output / 'viewports.json'
        write_new(views, {name: [] for name in layouts})
        products = {views.name: digest(views)}
        for index, layout in enumerate(layouts, 1):
            sheet = output / f'sheet-{index}.pdf'
            with pymupdf.open() as pdf:
                page = pdf.new_page(width=200, height=120)
                page.draw_line((10, index * 10), (175, index * 20))
                pdf.save(sheet)
            products[sheet.name] = digest(sheet)
        _write_model_folder(output, drawing, self.rows, products)
        # The real native host binds the layout order to the plotted products.
        receipt = output / 'result.json'
        data = json.loads(receipt.read_text('utf-8-sig'))
        receipt.unlink()
        write_new(receipt, dict(data, layouts=list(layouts)))

    def review(self, **options):
        basis_path = self.root / 'basis.json'
        write_new(basis_path, self.basis)
        return plan_job_review.review(self.src, self.drawing, basis_path, self.root / 'audit', SKILL,
                                      ac_plot_check=True, **options)

    def expect_rejection(self, **options):
        try:
            ok = self.review(**options)
        except ValueError as error:
            self.assertTrue(str(error).strip())
        else:
            self.assertFalse(ok)
        self.assertFalse(list((self.root / 'audit').glob('*同版实打.pdf')))
        self.paper_check.assert_not_called()

    def test_paper_collision_is_only_failure_and_archive_is_read_only(self):
        self.paper_check.side_effect = ValueError('建施-02 外机8944 的AC字框有其他图层线迹')
        self.assertFalse(self.review())
        audit = self.root / 'audit'
        report = json.loads((audit / 'review.json').read_text('utf-8-sig'))
        self.assertEqual(report['counts'], {'indoor-ac-print': 1})
        self.assertEqual(report['issues'][0]['detail'], str(self.paper_check.side_effect))
        self.assertEqual(report['deliveryFiles'], [])
        self.assertEqual(self.steps, ['read-0', 'plots'])
        self.assertEqual(self.drawing.read_bytes(), b'archived-drawing')
        self.assertEqual(sorted(p.name for p in (audit / 'plots').glob('*.pdf')), ['sheet-1.pdf', 'sheet-2.pdf'])

    def test_matching_all_layouts_yields_same_signed_merged_pdf(self):
        self.paper_check.side_effect = lambda plots, *_: [dict(block='S', layout=self.layouts[0], pdfSHA256=digest(plots/'sheet-1.pdf'),
            letterInk={name: dict(coverage='measured', visibleOtherLayerPixels=0) for name in ('AC', 'KD')})]
        self.assertTrue(self.review())
        output = self.root / 'audit'
        report = json.loads((output / 'review.json').read_text('utf-8-sig'))
        self.assertEqual(report['layouts'], self.layouts)
        self.assertEqual(report['counts'], {})
        self.assertEqual(report['drawingSHA256'], digest(self.drawing))
        product, = (row for row in report['deliveryFiles'] if row['name'].lower().endswith('.pdf'))
        self.assertEqual(digest(Path(product['path'])), product['sha256'])
        with pymupdf.open(product['path']) as pdf:
            self.assertEqual(len(pdf), len(self.layouts))
            for index, page in enumerate(pdf, 1):
                with pymupdf.open(output / 'plots' / f'sheet-{index}.pdf') as sheet:
                    self.assertEqual(page.get_pixmap().samples, sheet[0].get_pixmap().samples)
        self.paper_check.assert_called_once()

    def test_unverifiable_print_layer_is_recorded_and_blocks_delivery(self):
        self.paper_check.side_effect = lambda plots, *_: [dict(block='S', layout=self.layouts[0], pdfSHA256=digest(plots/'sheet-1.pdf'), letterInk={
            'AC': dict(coverage='unverified', reason='PDF无可辨识分层'),
            'KD': dict(coverage='measured', visibleOtherLayerPixels=0)})]
        self.assertFalse(self.review())
        report = json.loads((self.root / 'audit' / 'review.json').read_text('utf-8-sig'))
        self.assertEqual(report['counts'], {'indoor-ac-print': 1})
        self.assertIn('S/AC', report['issues'][0]['detail'])
        self.assertEqual(report['deliveryFiles'], [])

    def test_rejects_missing_ac_basis(self):
        self.basis.pop('indoorAC')
        self.expect_rejection()

    def test_rejects_empty_systems(self):
        self.basis['indoorAC']['systems'] = []
        self.rows = []
        self.expect_rejection()

    def test_rejects_missing_layout_basis(self):
        self.basis.pop('layouts')
        self.expect_rejection()

    def test_rejects_missing_actual_layout(self):
        self.layouts.pop()
        self.expect_rejection()

    def test_rejects_partial_requested_layouts(self):
        self.expect_rejection(layouts=self.layouts[:1])

    def test_rejects_repair(self):
        self.expect_rejection(correct=True)

    def test_rejects_full_final(self):
        self.expect_rejection(final=True)


class TestKDReadback(unittest.TestCase):
    def callout(self, handle, start):
        return dict(type='TDbSymbComposing', layer=ac.SECTION2_AC_LAYER, handle=handle,
                    bounds=[[-30,-40],[4120,720]], grips=[start,[620,520],[990,520]],
                    parts=[dict(kind='line',a=start,b=[620,520]),
                           dict(kind='text',value='KD1',bounds=[[605,490],[1000,700]])])

    def test_overlapping_native_leaders_are_bound_to_separate_sleeve_centres(self):
        # Both leaders have the same adjacent label box and envelope; their
        # original physical anchors are 3270 mm apart.
        native=[self.callout('L',[0,0]),self.callout('R',[3270,0])]
        callouts=ac.native_kd_callouts(native,.05,{'KD1'})
        self.assertEqual([('L',0),('R',3270)],[(row['handle'],tip.x) for row, _, tip in callouts])
        for index, hole in enumerate((ac.Point(0,0),ac.Point(3270,0))):
            self.assertEqual([native[index]['handle']],[row['handle'] for row, _, tip in callouts if tip.distance(hole)<.05])

    def test_duplicate_missing_and_orphan_native_kd_rejected(self):
        job=project()
        rows=[r for r in capture(job) if r['layer']!=ac.NOTE]
        label=self.callout('L',[0,0])
        self.assertTrue(ac.check(rows+[label],job)['verified'])
        self.assertFalse(ac.check(rows+[label,dict(label,handle='duplicate')],job)['verified'])
        wrong=self.callout('remote',[3270,0])
        wrong['parts'][0]['b']=[0,0]  # Only the far end of this leader reaches the target hole.
        for native in ([wrong],[label,wrong]):
            result=ac.check(rows+native,job)
            self.assertFalse(result['verified'])
            self.assertTrue(any('未配对 KD' in issue for issue in result['issues']))

    def test_native_kd_uses_only_first_nondegenerate_segment(self):
        no_grip=self.callout('L',[0,0])
        no_grip.pop('grips')
        no_grip['parts'].insert(0,dict(kind='line',a=[180,90],b=[180,90]))
        _,_,tip=ac.native_kd_callouts([no_grip],.05,{'KD1'})[0]
        self.assertEqual(tuple(tip.coords[0]),(0,0))
        no_grip['grips']=[[450,150]]
        self.assertIsNone(ac.native_kd_callouts([no_grip],.05,{'KD1'})[0][2])

if __name__ == '__main__':
    unittest.main()
