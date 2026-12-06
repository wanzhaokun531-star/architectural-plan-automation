"""Tests for construction-plan-depth rules (bottom strip, titles/areas, PD1~PD3, stairs/steps, drainage, and paper collisions)."""
import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf

NATIVE_DIR = Path(__file__).resolve().parent
SKILL = NATIVE_DIR.parent
if str(NATIVE_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_DIR))

import indoor_ac
import plan_construction_depth as pcd
import plan_job_review
import plan_source_intake
import source_bound_draw
from plan_runtime_identity import digest, write_new
from plotted_caption_heights import MM_PER_POINT, project as proj_box


def _sample_spec():
    return {
        'contract': pcd.CONTRACT,
        'bottomStrip': {
            'required': True,
            'singleSourceOnly': True,
            'preferredSpace': 'paper',
            'gridLayer': 'A-表格',
            'requiredSections': ['平面图例', '房间楼面标高表', '图纸说明'],
            'doorJambText': '门垛按100计',
            'exteriorWallThicknessText': '外墙厚240',
            'requireLegendCodes': ['KD1', 'PD1', 'PD3', 'Y'],
        },
        'titleAndArea': {
            'requireTitleblockMatch': True,
            'forbidRoomArea': True,
            'sheets': [
                {
                    'layout': 'B01 一层平面图',
                    'drawingTitle': '一层平面图',
                    'titleblockTitle': '一层平面图',
                    'areaTexts': ['本层建筑面积:242.18㎡', '总建筑面积:555.37㎡'],
                    'isRoof': False,
                },
                {
                    'layout': 'B04 屋顶平面图',
                    'drawingTitle': '屋顶平面图',
                    'titleblockTitle': '屋顶平面图',
                    'areaTexts': [],
                    'isRoof': True,
                },
            ],
        },
        'kitchenBathHoles': [
            {'floor': 1, 'room': '公卫', 'code': 'PD1', 'wall': 'W_BATH', 'point': [1000, 1000]},
            {'floor': 1, 'room': '厨房', 'code': 'PD3', 'wall': 'W_KIT', 'point': [2000, 1000]},
            {'floor': 1, 'room': '厨房', 'code': 'PD2', 'wall': 'W_KIT', 'point': [2600, 1000]},
        ],
        'stairs': [
            {'floor': 1, 'handle': 'ST1', 'bounds': [[3000, 0], [4500, 2000]], 'expectedDirections': ['上']},
            {'floor': 2, 'handle': 'ST2', 'bounds': [[13000, 0], [14500, 2000]], 'expectedDirections': ['上', '下']},
        ],
        'outdoorSteps': [
            {'location': '入口台阶', 'risers': 3, 'treadLines': 2, 'point': [5000, -500]},
            {'location': '后院单级', 'risers': 1, 'treadLines': 0, 'point': [6500, -500]},
        ],
        'drainageZones': [
            {
                'floor': 2, 'name': '二层露台', 'slope': '2%',
                'bounds': [[10000, 0], [12000, 2000]],
                'startElevation': 4.25, 'endElevation': 4.10, 'outlet': 'Y1',
            },
            {
                'floor': 4, 'name': '主屋面', 'slope': '1:2',
                'bounds': [[20000, 0], [23000, 3000]],
                'startElevation': 9.80, 'endElevation': 7.50, 'outlet': 'Y2',
            },
        ],
        'rainwaterPipes': [
            {'floor': 1, 'tag': 'Y1', 'point': [10500, 100]},
            {'floor': 2, 'tag': 'Y1', 'point': [10510, 105]},
            {'floor': 4, 'tag': 'Y2', 'point': [20500, 100]},
        ],
    }


def _sample_paper_data():
    strip_texts = [
        '平面图例', 'KD1', 'PD1', 'PD2', 'PD3', '雨水立管 Y1~Y7 坡向',
        '房间楼面标高表', '图纸说明', '门垛按100计', '外墙厚240',
    ]
    return {
        'B01 一层平面图': {
            'blocks': [
                {
                    'handle': 'BS1',
                    'blockName': 'A$C908d61bb',
                    'layer': 'A-表格',
                    'childLayers': ['A-表格', 'PUB_TEXT'],
                    'texts': strip_texts,
                },
                {
                    'handle': 'TB1',
                    'blockName': 'FANGYUAN_TITLE',
                    'layer': 'PUB_TITLE',
                    'childLayers': ['PUB_TEXT'],
                    'texts': ['一层平面图', '方圆乡墅'],
                },
            ],
            'texts': [
                {'handle': 'TN1', 'type': 'TDbDrawingName', 'layer': 'PUB_TEXT', 'texts': ['一层平面图']},
                {'handle': 'AR1', 'type': 'AcDbText', 'layer': 'PUB_TEXT', 'texts': ['本层建筑面积:242.18㎡', '总建筑面积:555.37㎡']},
            ],
        },
        'B04 屋顶平面图': {
            'blocks': [
                {
                    'handle': 'TB4',
                    'blockName': 'FANGYUAN_TITLE',
                    'layer': 'PUB_TITLE',
                    'childLayers': ['PUB_TEXT'],
                    'texts': ['屋顶平面图', '方圆乡墅'],
                },
            ],
            'texts': [
                {'handle': 'TN4', 'type': 'TDbDrawingName', 'layer': 'PUB_TEXT', 'texts': ['屋顶平面图']},
            ],
        },
    }


def _t(handle, layer, val, pt, rtype='AcDbText'):
    b = [[pt[0] - 50, pt[1] - 50], [pt[0] + 50, pt[1] + 50]]
    return {'handle': handle, 'type': rtype, 'layer': layer, 'bounds': b, 'parts': [{'kind': 'text', 'value': val, 'bounds': b}]}


def _sample_model_rows():
    return [
        _t('RM_BED', 'A-房间名称', '主卧', [0, 0], rtype='TDbText'),
        _t('KD1_H', 'J-空调管线标注', 'KD1', [100, 100]),
        _t('H_PD1', 'J-PM-厨卫', 'PD1', [1000, 1000]),
        _t('H_PD3', 'J-PM-厨卫', 'PD3', [2000, 1000]),
        _t('H_PD2', 'J-PM-厨卫', 'PD2', [2600, 1000]),
        _t('ST1_UP', 'A-楼梯', '上', [3500, 500]),
        _t('ST2_UP', 'A-楼梯', '上', [13400, 500]),
        _t('ST2_DN', 'A-楼梯', '下', [13900, 500]),
        _t('STEP3', 'PUB_TEXT', '砖砌踏步，三等分高', [5000, -500]),
        _t('STEP1', 'PUB_TEXT', '上', [6500, -500]),
        _t('SL_TER', 'PUB_TEXT', '2%', [11000, 1000]),
        _t('SL_RF', 'PUB_TEXT', '1:2', [21500, 1500]),
        _t('P_Y1_1', 'A-排水', 'Y1', [10500, 100]),
        _t('P_Y1_2', 'A-排水', 'Y1', [10510, 105]),
        _t('P_Y2', 'A-排水', 'Y2', [20500, 100]),
    ]


class TestConstructionDepth(unittest.TestCase):
    def test_bottom_strip_single_source_and_failures(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()
        ok = pcd.check_model(rows, paper, spec)
        self.assertTrue(ok['verified'], ok['issues'])

        # Dual-source (model + paper) fails
        rows_dual = rows + [{
            'handle': 'MS1',
            'type': 'AcDbBlockReference',
            'blockName': 'A$C908d61bb',
            'layer': 'A-表格',
            'bounds': [[0, -5000], [5000, -2000]],
            'blockChildLayers': ['A-表格'],
            'blockTexts': ['平面图例', '房间楼面标高表', '图纸说明'],
        }]
        res_dual = pcd.check_model(rows_dual, paper, spec)
        self.assertFalse(res_dual['verified'])
        self.assertIn('bottom-strip-dual-source', res_dual['counts'])

        # Missing section fails
        paper_no_sec = copy.deepcopy(paper)
        paper_no_sec['B01 一层平面图']['blocks'][0]['texts'] = ['平面图例', '图纸说明', 'KD1', 'PD1', 'PD3', '雨水', '门垛按100计', '外墙厚240']
        res_sec = pcd.check_model(rows, paper_no_sec, spec)
        self.assertIn('bottom-strip-section', res_sec['counts'])

        # Missing legend code fails
        paper_no_leg = copy.deepcopy(paper)
        paper_no_leg['B01 一层平面图']['blocks'][0]['texts'] = [
            t for t in paper_no_leg['B01 一层平面图']['blocks'][0]['texts'] if t != 'PD3'
        ]
        res_leg = pcd.check_model(rows, paper_no_leg, spec)
        self.assertIn('bottom-strip-legend-coverage', res_leg['counts'])

        # Missing note parameter fails
        paper_no_note = copy.deepcopy(paper)
        paper_no_note['B01 一层平面图']['blocks'][0]['texts'] = [
            t for t in paper_no_note['B01 一层平面图']['blocks'][0]['texts'] if '外墙厚240' not in t
        ]
        res_note = pcd.check_model(rows, paper_no_note, spec)
        self.assertIn('bottom-strip-notes', res_note['counts'])

    def test_rainwater_uses_generated_label_insertion(self):
        spec = _sample_spec()
        pipe = spec['rainwaterPipes'][0]
        spec['rainwaterPipes'] = [pipe]
        for override in ({}, {'leader': [[10500, 100], [12300, 1500]]},
                         {'labelAt': [14000, 2100]}):
            with self.subTest(override=override):
                item = dict(pipe, **override)
                spec['rainwaterPipes'] = [item]
                fragment = pcd.build_plan_fragment(spec)
                x, y = fragment['rainwaterPipes'][0]['labelAt']
                row = _t('YTAG', 'A-雨水立管', 'Y1', [x + 160, y + 90])
                row['textInsertion'] = [x, y]
                def issues():
                    return pcd.check_rainwater_sequence(pcd.extract_rainwater_pipes([row]),
                                                        floor_assignments=[item])
                self.assertFalse(issues())
                row['textInsertion'] = [x + 5000, y]
                self.assertIn('rainwater-pipe-missing', [issue['check'] for issue in issues()])

    def test_title_requires_two_independent_readbacks(self):
        spec = _sample_spec()
        for mode in ('wrong title', 'missing title', 'wrong block', 'wrong field', 'missing block', 'missing layout'):
            with self.subTest(mode=mode):
                paper = _sample_paper_data()
                layout = 'B01 一层平面图'
                page = paper[layout]
                if mode == 'wrong title':
                    page['texts'][0]['texts'] = ['地下一层平面图']
                    page['texts'][1]['texts'].append('一层平面图')
                elif mode == 'missing title':
                    page['texts'].pop(0)
                elif mode == 'wrong block':
                    page['blocks'][1]['texts'] = ['错误图名']
                    page['blocks'][0]['texts'].append('一层平面图')
                elif mode == 'wrong field':
                    page['blocks'][1]['titleFields'] = ['错误图名']
                elif mode == 'missing block':
                    page['blocks'].pop()
                else:
                    del paper[layout]
                self.assertIn('title-titleblock-mismatch',
                              pcd.check_model(_sample_model_rows(), paper, spec)['counts'])

    def test_area_evidence_belongs_to_the_expected_layout(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        floor = paper['B01 一层平面图']
        areas = floor['texts'].pop()['texts']
        paper['B04 屋顶平面图']['texts'].append({'texts': areas})
        rows = _sample_model_rows() + [_t('other', 'PUB_TEXT', areas[1], [90000, 0])]
        self.assertEqual(pcd.check_model(rows, paper, spec)['counts']['sheet-area-mismatch'], 2)
        floor['modelAreaTexts'] = [areas[1]]
        self.assertEqual(pcd.check_model(rows, paper, spec)['counts']['sheet-area-mismatch'], 1)
        floor['modelAreaTexts'] = areas
        self.assertNotIn('sheet-area-mismatch', pcd.check_model(rows, paper, spec)['counts'])

    def test_titles_titleblock_s01_room_area_and_s06_sheet_areas(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()

        # Title vs titleblock mismatch
        spec_bad_tb = copy.deepcopy(spec)
        spec_bad_tb['titleAndArea']['sheets'][0]['titleblockTitle'] = '一层建筑平面图'
        self.assertIn('title-titleblock-mismatch', pcd.check_model(rows, paper, spec_bad_tb)['counts'])

        # S01 forbidden room area text on A-房间名称
        rows_room_area = copy.deepcopy(rows)
        rows_room_area[0]['parts'].append({'kind': 'text', 'value': '18.5㎡'})
        self.assertIn('room-area-forbidden', pcd.check_model(rows_room_area, paper, spec)['counts'])

        # S06 roof sheet with area text forbidden
        spec_roof_area = copy.deepcopy(spec)
        spec_roof_area['titleAndArea']['sheets'][1]['areaTexts'] = ['140.39㎡']
        self.assertIn('roof-area-forbidden', pcd.check_model(rows, paper, spec_roof_area)['counts'])

        # S06 missing floor/total area text
        paper_no_area = copy.deepcopy(paper)
        paper_no_area['B01 一层平面图']['texts'][1]['texts'] = ['本层建筑面积:242.18㎡']
        self.assertIn('sheet-area-mismatch', pcd.check_model(rows, paper_no_area, spec)['counts'])

    def test_kb_holes_merged_leaders_and_pending_pd2(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()

        # Same-wall PD2 + PD3 merged onto the same handle fails
        rows_merged = [r for r in rows if r['handle'] != 'H_PD2']
        rows_merged.append({'handle': 'H_PD3', 'type': 'AcDbText', 'layer': 'J-PM-厨卫',
                            'bounds': [[1950, 950], [2050, 1050]], 'parts': [{'kind': 'text', 'value': 'PD2'}]})
        spec_merged = copy.deepcopy(spec)
        spec_merged['kitchenBathHoles'][2]['point'] = [2000, 1000]
        res_merged = pcd.check_model(rows_merged, paper, spec_merged)
        self.assertIn('kb-hole-merged-leader', res_merged['counts'])

        # Pending PD2 with pendingReason passes and is listed in pendingItems
        spec_pend = copy.deepcopy(spec)
        spec_pend['kitchenBathHoles'][2] = {
            'floor': 1, 'room': '厨房', 'code': 'PD2', 'wall': 'W_KIT',
            'pending': True, 'pendingReason': '燃气热水器最终位置待水暖确认',
        }
        rows_no_pd2 = [r for r in rows if r['handle'] != 'H_PD2']
        res_pend = pcd.check_model(rows_no_pd2, paper, spec_pend)
        self.assertTrue(res_pend['verified'], res_pend['issues'])
        self.assertEqual(len(res_pend['pendingItems']), 1)
        self.assertEqual(res_pend['pendingItems'][0]['code'], 'PD2')

    def test_stairs_and_outdoor_steps_including_c03_tread_count(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()

        # Missing stair direction
        rows_no_down = [r for r in rows if r['handle'] != 'ST2_DN']
        self.assertIn('stair-direction-missing', pcd.check_model(rows_no_down, paper, spec)['counts'])

        # Duplicate stair direction
        rows_dup_up = rows + [_t('ST1_UP2', 'A-楼梯', '上', [3600, 500])]
        self.assertIn('stair-direction-duplicate', pcd.check_model(rows_dup_up, paper, spec)['counts'])

        # N=1 forbidding 一等分高
        rows_bad_1 = [r if r['handle'] != 'STEP1' else _t('STEP1', 'PUB_TEXT', '砖砌踏步，一等分高', [6500, -500]) for r in rows]
        self.assertIn('outdoor-step-single-riser', pcd.check_model(rows_bad_1, paper, spec)['counts'])

        # C03 off-by-one: risers=3 must have treadLines=2, so treadLines=3 fails
        spec_c03 = copy.deepcopy(spec)
        spec_c03['outdoorSteps'][0]['treadLines'] = 3
        self.assertIn('outdoor-step-tread-count', pcd.check_model(rows, paper, spec_c03)['counts'])

    def test_drainage_reverse_slope_and_rainwater_sequence(self):
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()

        # Reverse slope
        spec_rev = copy.deepcopy(spec)
        spec_rev['drainageZones'][0]['endElevation'] = 4.30
        self.assertIn('drainage-reverse-slope', pcd.check_model(rows, paper, spec_rev)['counts'])

        # Y1..Y5, Y8, Y9 gap fails (missing Y6, Y7)
        pipes_gap = [_t(f'P{i}', 'A-排水', f'Y{i}', [1000 * i, 0]) for i in (1, 2, 3, 4, 5, 8, 9)]
        gap_issues = pcd.check_rainwater_sequence(pcd.extract_rainwater_pipes(pipes_gap))
        self.assertEqual([i['object'] for i in gap_issues if i['check'] == 'rainwater-pipe-gap'], ['Y6', 'Y7'])

        # Contiguous Y1..Y7 passes
        pipes_ok = [_t(f'P{i}', 'A-排水', f'Y{i}', [1000 * i, 0]) for i in range(1, 8)]
        self.assertEqual(pcd.check_rainwater_sequence(pcd.extract_rainwater_pipes(pipes_ok)), [])

        # Cross-floor XY alignment > 20 mm fails
        spec_mis = copy.deepcopy(spec)
        spec_mis['rainwaterPipes'][1]['point'] = [10530, 100]
        self.assertIn('rainwater-pipe-misaligned', pcd.check_model(rows, paper, spec_mis)['counts'])

        # Column conflict fails
        rows_col = rows + [{'handle': 'COL1', 'type': 'TDbColumn', 'layer': 'A-COLUMN', 'bounds': [[10400, 0], [10600, 200]]}]
        self.assertIn('rainwater-pipe-conflict', pcd.check_model(rows_col, paper, spec)['counts'])

    def test_print_collisions_rainwater_vs_slope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'dwg')
            plots = root / 'plots'
            plots.mkdir()
            page_h_mm = 297.0
            doc = pymupdf.open()
            doc.new_page(width=420.0 / MM_PER_POINT, height=page_h_mm / MM_PER_POINT)
            pdf = plots / 'sheet-1.pdf'
            doc.save(pdf)
            doc.close()
            vp = plots / 'viewports.json'
            write_new(vp, {'B04 屋顶平面图': [{
                'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0,
            }]})
            write_new(plots / 'result.json', {
                'sourceSHA256': digest(dwg),
                'layouts': ['B04 屋顶平面图'],
                'products': {'viewports.json': digest(vp), 'sheet-1.pdf': digest(pdf)},
            })

            row_y4 = _t('HY4', 'A-排水', 'Y4', [100, 100])
            row_sl_hit = _t('HSL', 'PUB_TEXT', '1:2', [110, 110])
            bad = pcd.check_print_collisions(plots, dwg, [row_y4, row_sl_hit])
            self.assertFalse(bad['verified'])
            self.assertEqual(len(bad['collisions']), 1)

            row_sl_ok = _t('HSL', 'PUB_TEXT', '1:2', [2000, 1500])
            ok = pcd.check_print_collisions(plots, dwg, [row_y4, row_sl_ok])
            self.assertTrue(ok['verified'], ok['collisions'])

    def test_intake_depth_candidates_and_undersized_frame(self):
        survey = {
            'objects': [
                {'handle': 'R_LIV', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[0, 0, 0], [100, 100, 0]],
                 'geometry': {'children': [{'value': '客厅'}]}},
                {'handle': 'R_BED', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[500, 0, 0], [600, 100, 0]],
                 'geometry': {'children': [{'value': '主卧'}]}},
                {'handle': 'R_QJS', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[1000, 0, 0], [1100, 100, 0]],
                 'geometry': {'children': [{'value': '起居室'}]}},
                {'handle': 'R_QJT', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[1500, 0, 0], [1600, 100, 0]],
                 'geometry': {'children': [{'value': '二层起居厅'}]}},
                {'handle': 'R_TER', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[2000, 0, 0], [2100, 100, 0]],
                 'geometry': {'children': [{'value': '露台'}]}},
                {'handle': 'TB0', 'type': 'AcDbPolyline', 'layer': 'PUB_TITLE',
                 'geometry': {'vertices': [[0, 0], [38707, 0], [38707, 27372], [0, 27372]]},
                 'bounds': [[0, 0, 0], [38707, 27372, 0]]},
            ]
        }
        summary, md = plan_source_intake.build_intake_report('A' * 64, survey, [])
        kd_by_room = {r['name']: r['recommendedKD'] for r in summary['indoorACRooms']}
        self.assertEqual(kd_by_room, {'客厅': 'KD2', '主卧': 'KD1'})
        cand = summary['constructionDepthCandidates']
        self.assertEqual([r['name'] for r in cand['excludedLivingRooms']], ['起居室'])
        self.assertEqual([r['name'] for r in cand['ambiguousLivingHalls']], ['二层起居厅'])
        self.assertEqual([r['name'] for r in cand['terraces']], ['露台'])
        self.assertTrue(cand['sheetFrames'])
        self.assertTrue(cand['sheetFrames'][0]['undersizedFor1To100A3'])
        self.assertIn('六、施工图深度扩展规则一次确认清单', md)
        basis = plan_source_intake.build_review_basis_draft('A' * 64, survey, summary, {})
        self.assertEqual(basis['indoorAC']['holes']['KD2']['diameterMM'], 120)
        self.assertEqual(basis['indoorAC']['holes']['KD1']['heightMM'], 2600)
        self.assertEqual(basis['constructionDepth']['contract'], pcd.CONTRACT)

    def test_job_review_final_enforces_construction_depth_gate(self):
        self.enterContext(mock.patch('p0_review.locate_survey', return_value=Path('mock-survey.json')))
        self.enterContext(mock.patch('p0_review.report', return_value={'verified': True, 'issues': [], 'bathroomTopology': {'rooms': [], 'issues': []}}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'src')
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'cand')
            spec = _sample_spec()
            spec['titleAndArea']['sheets'] = spec['titleAndArea']['sheets'][:1]
            # Drop stair & step checks from spec except bottomStrip/titles/pipes so plot & model stay clean
            spec['stairs'] = []
            spec['outdoorSteps'] = []
            spec['drainageZones'] = []
            spec['kitchenBathHoles'] = []
            spec['rainwaterPipes'] = [{'floor': 1, 'tag': 'Y1', 'point': [10500, 100]}]
            spec['bottomStrip']['requireLegendCodes'] = ['Y']
            basis_path = root / 'basis.json'
            write_new(basis_path, {
                'sourceSHA256': digest(src),
                'layouts': ['B01 一层平面图'],
                'constructionDepth': spec,
                'wallHeights': {'floors': [{'component': 'B01 一层平面图', 'floor': 1, 'targetMM': 3300, 'walls': [{'handle': 'W', 'height': 3300}]}], 'excludedWalls': []},
            })
            write_new(root / 'storey-wall-height-readback.json', {
                'contract': 'plan.final-wall-heights.v1',
                'savedReopened': True,
                'verified': True,
                'outputSHA256': digest(dwg),
                'unresolved': [],
                'expected': {'excludedWalls': []},
                'walls': [{'panel': 'B01 一层平面图', 'floor': 1, 'object': 'W', 'actualHeight': 3300.0,
                           'targetHeight': 3300.0, 'nativeLowWall': False, 'protectedFields': {'h': 'verified'}}],
            })
            rows = [
                _t('P_Y1', 'A-排水', 'Y1', [10500, 100]),
                _t('HSL', 'PUB_TEXT', '1:2', [20000, 1500]),
            ]
            paper_data = {'B01 一层平面图': _sample_paper_data()['B01 一层平面图']}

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
                    model_path = out_dir / 'model.jsonl'
                    model_path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
                    paper_path = out_dir / 'paper.json'
                    paper_path.write_text(json.dumps(paper_data, ensure_ascii=False), encoding='utf-8-sig')
                    write_new(out_dir / 'layouts.json', ['B01 一层平面图'])
                    prods = {'model.jsonl': digest(model_path), 'paper.json': digest(paper_path)}
                    if layouts:
                        vp = out_dir / 'viewports.json'
                        write_new(vp, {'B01 一层平面图': [{
                            'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                            'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0,
                        }]})
                        doc = pymupdf.open()
                        doc.new_page(width=420.0 / MM_PER_POINT, height=297.0 / MM_PER_POINT)
                        pdf = out_dir / 'sheet-1.pdf'
                        doc.save(pdf)
                        doc.close()
                        prods['viewports.json'] = digest(vp)
                        prods['sheet-1.pdf'] = digest(pdf)
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'layouts': list(layouts), 'products': prods})

            def fake_assess(folder, b, orig):
                return {'counts': {}, 'issues': [], 'repairs': [], 'scope': {'layers': 1}}

            def fake_finish(directory, current, initial, layouts, b):
                out_pdf = Path(directory) / f'{initial.stem}_同版实打.pdf'
                out_pdf.write_bytes(b'%PDF-1.4\n')
                return out_pdf

            work = root / 'work'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch.object(plan_job_review, 'finish_documents', side_effect=fake_finish):
                ok = plan_job_review.review(src, dwg, basis_path, work, root, final=True)
            self.assertTrue(ok)
            review_data = json.loads((work / 'review.json').read_text('utf-8-sig'))
            self.assertTrue(review_data['verified'])
            self.assertIn('check', review_data['constructionDepthEvidence'])
            self.assertIn('print', review_data['constructionDepthEvidence'])
            checklist = (work / 'cand_同版核对单.txt').read_text('utf-8-sig')
            self.assertIn('施工图深度核验通过', checklist)
            self.assertEqual(review_data['paperCollision'], {'required': True, 'status': '已通过'})
            disabled_basis = root / 'paper-disabled.json'
            disabled = json.loads(basis_path.read_bytes())
            disabled['constructionDepth']['paperCollisionCheck'] = False
            write_new(disabled_basis, disabled)
            refused = root / 'paper-disabled'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch.object(pcd, 'check_print_collisions') as collisions:
                self.assertFalse(plan_job_review.review(src, dwg, disabled_basis, refused, root, final=True))
            collisions.assert_not_called()
            refused_review = json.loads((refused / 'review.json').read_bytes())
            self.assertEqual(refused_review['paperCollision'], {'required': True, 'status': '未执行'})
            self.assertNotIn('print', refused_review['constructionDepthEvidence'])
            self.assertEqual(refused_review['deliveryFiles'], [])
            self.assertIn('纸面防撞未执行', (refused / '终核未通过.txt').read_text('utf-8-sig'))

            # Introducing Y3 (missing Y2 gap) fails verified
            rows = rows + [_t('P_Y3', 'A-排水', 'Y3', [15000, 100])]
            work_bad = root / 'work_bad'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess), \
                 mock.patch.object(plan_job_review, 'finish_documents', side_effect=fake_finish):
                ok_bad = plan_job_review.review(src, dwg, basis_path, work_bad, root, final=True)
            self.assertFalse(ok_bad)
            bad_data = json.loads((work_bad / 'review.json').read_text('utf-8-sig'))
            self.assertFalse(bad_report_check := bad_data['verified'])
            self.assertGreater(bad_data['counts'].get('rainwater-pipe-gap', 0), 0)

    def test_tdb_symb_composing_and_split_parts(self):
        rev_cs = (SKILL / 'native/PlanDrawingReview.cs').read_text('utf-8-sig')
        self.assertIn('TDbSymbComposing', rev_cs)
        self.assertIn('A-模型图幅', rev_cs)

        spec = _sample_spec()
        paper = _sample_paper_data()
        # Replace AcDbText PD1~PD3 with native TDbSymbComposing rows + split-part step/pipe text
        rows = [r for r in _sample_model_rows() if r['handle'] not in ('H_PD1', 'H_PD2', 'H_PD3', 'STEP3', 'P_Y1_1')]
        rows.extend([
            {'handle': 'CP1', 'type': 'TDbSymbComposing', 'layer': 'J-PM-厨卫', 'bounds': [[950, 950], [1050, 1050]],
             'parts': [{'kind': 'text', 'value': 'PD1', 'bounds': [[950, 950], [1050, 1050]]}]},
            {'handle': 'CP3', 'type': 'TDbSymbComposing', 'layer': 'J-PM-厨卫', 'bounds': [[1950, 950], [2050, 1050]],
             'parts': [{'kind': 'text', 'value': 'PD3', 'bounds': [[1950, 950], [2050, 1050]]}]},
            {'handle': 'CP2', 'type': 'TDbSymbComposing', 'layer': 'J-PM-厨卫', 'bounds': [[2550, 950], [2650, 1050]],
             'parts': [{'kind': 'text', 'value': 'PD2', 'bounds': [[2550, 950], [2650, 1050]]}]},
            {'handle': 'STEP3', 'type': 'TDbSymbMultiLeader', 'layer': 'A-楼梯标识', 'bounds': [[4950, -550], [5150, -450]],
             'parts': [{'kind': 'text', 'value': '砖砌踏步，', 'bounds': [[4950, -550], [5050, -450]]},
                       {'kind': 'text', 'value': '三等分高', 'bounds': [[5050, -550], [5150, -450]]}]},
            {'handle': 'P_Y1_1', 'type': 'TDbSymbMultiLeader', 'layer': 'A-雨水立管', 'bounds': [[10450, 50], [10550, 150]],
             'parts': [{'kind': 'text', 'value': 'Y', 'bounds': [[10450, 50], [10500, 150]]},
                       {'kind': 'text', 'value': '1', 'bounds': [[10500, 50], [10550, 150]]}]},
        ])
        res = pcd.check_model(rows, paper, spec)
        self.assertTrue(res['verified'], res['issues'])

    def test_slope_matcher_excludes_drawing_scales(self):
        for scale in ('1:100', '1:50', '1:150', '1:200', '1:20'):
            self.assertFalse(pcd._is_slope_text(scale, {'type': 'AcDbText', 'layer': 'PUB_TEXT'}))
        self.assertFalse(pcd._is_slope_text('1:2', {'type': 'TDbDrawingName', 'layer': 'PUB_TEXT'}))
        self.assertFalse(pcd._is_slope_text('1:2', {'type': 'AcDbText', 'layer': '图框开放字'}))
        for valid in ('1:2', '1:2.5', '1:3', '1:10', '1%', '2%', '0.5%', 'i=1%'):
            self.assertTrue(pcd._is_slope_text(valid, {'type': 'TDbSymbArrow', 'layer': 'A-排水坡向'}), valid)

    def test_multi_floor_origins_rainwater_alignment(self):
        pipes = [
            {'handle': 'A1', 'tag': 'Y1', 'number': 1, 'layer': 'A-雨水立管', 'center': [538908.0, -774258.0]},
            {'handle': 'A2', 'tag': 'Y1', 'number': 1, 'layer': 'A-雨水立管', 'center': [606395.0, -774258.0]},
        ]
        origins = {1: [538000.0, -775000.0], 2: [605485.0, -775000.0]}
        assigns_ok = [
            {'floor': 1, 'tag': 'Y1', 'point': [538908.0, -774258.0]},
            {'floor': 2, 'tag': 'Y1', 'point': [606395.0, -774258.0]},
        ]
        self.assertEqual(pcd.check_rainwater_sequence(pipes, floor_assignments=assigns_ok, floor_origins=origins), [])

        assigns_bad = [
            {'floor': 1, 'tag': 'Y1', 'point': [538908.0, -774258.0]},
            {'floor': 2, 'tag': 'Y1', 'point': [606430.0, -774258.0]},
        ]
        issues = pcd.check_rainwater_sequence(pipes, floor_assignments=assigns_bad, floor_origins=origins)
        self.assertTrue(any(i['check'] == 'rainwater-pipe-misaligned' for i in issues), issues)

    def test_strict_anti_bypass_gate_in_final_review(self):
        self.enterContext(mock.patch('p0_review.locate_survey', return_value=Path('mock-survey.json')))
        self.enterContext(mock.patch('p0_review.report', return_value={'verified': True, 'issues': [], 'bathroomTopology': {'rooms': [], 'issues': []}}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'src')
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'cand')
            basis_no_depth = root / 'basis_no_depth.json'
            write_new(basis_no_depth, {
                'sourceSHA256': digest(src),
                'layouts': ['B01 一层平面图'],
                'wallHeights': {'floors': [{'component': 'B01 一层平面图', 'floor': 1, 'targetMM': 3300, 'walls': [{'handle': 'W', 'height': 3300}]}], 'excludedWalls': []},
            })
            write_new(root / 'storey-wall-height-readback.json', {
                'contract': 'plan.final-wall-heights.v1',
                'savedReopened': True,
                'verified': True,
                'outputSHA256': digest(dwg),
                'unresolved': [],
                'expected': {'excludedWalls': []},
                'walls': [{'panel': 'B01 一层平面图', 'floor': 1, 'object': 'W', 'actualHeight': 3300.0,
                           'targetHeight': 3300.0, 'nativeLowWall': False, 'protectedFields': {'h': 'verified'}}],
            })
            rows = [
                _t('RM_WC', 'A-房间名称', '公卫', [1000, 1000], rtype='TDbText'),
                _t('RM_TER', 'A-房间名称', '露台', [2000, 1000], rtype='TDbText'),
                {'handle': 'ST_OBJ', 'type': 'TDbMultiStair', 'layer': 'A-楼梯', 'bounds': [[3000, 0], [4500, 2000]]},
            ]
            paper_data = {'B01 一层平面图': _sample_paper_data()['B01 一层平面图']}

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
                    mp = out_dir / 'model.jsonl'
                    mp.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
                    pp = out_dir / 'paper.json'
                    pp.write_text(json.dumps(paper_data, ensure_ascii=False), encoding='utf-8-sig')
                    write_new(out_dir / 'layouts.json', ['B01 一层平面图'])
                    prods = {'model.jsonl': digest(mp), 'paper.json': digest(pp)}
                    if layouts:
                        vp = out_dir / 'viewports.json'
                        write_new(vp, {'B01 一层平面图': []})
                        doc = pymupdf.open()
                        doc.new_page()
                        pdf_p = out_dir / 'sheet-1.pdf'
                        doc.save(pdf_p)
                        doc.close()
                        prods['viewports.json'] = digest(vp)
                        prods['sheet-1.pdf'] = digest(pdf_p)
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'layouts': list(layouts), 'products': prods})

            def fake_assess(folder, b, orig):
                return {'counts': {}, 'issues': [], 'repairs': [], 'scope': {'layers': 1}}

            w1 = root / 'w_missing'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess):
                ok_missing = plan_job_review.review(src, dwg, basis_no_depth, w1, root, final=True)
            self.assertFalse(ok_missing)
            rev1 = json.loads((w1 / 'review.json').read_text('utf-8-sig'))
            self.assertEqual(rev1['counts'].get('construction-depth-missing'), 1)

            # Empty draft skeleton when model has 公卫/露台/TDbMultiStair fails depth-spec-incomplete
            basis_empty = root / 'basis_empty.json'
            write_new(basis_empty, {
                'sourceSHA256': digest(src),
                'layouts': ['B01 一层平面图'],
                'constructionDepth': {'contract': pcd.CONTRACT, 'bottomStrip': {'required': True}, 'titleAndArea': {'sheets': []}},
                'wallHeights': {'floors': [{'component': 'B01 一层平面图', 'floor': 1, 'targetMM': 3300, 'walls': [{'handle': 'W', 'height': 3300}]}], 'excludedWalls': []},
            })
            w2 = root / 'w_empty'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', side_effect=fake_assess):
                ok_empty = plan_job_review.review(src, dwg, basis_empty, w2, root, final=True)
            self.assertFalse(ok_empty)
            rev2 = json.loads((w2 / 'review.json').read_text('utf-8-sig'))
            self.assertGreaterEqual(rev2['counts'].get('depth-spec-incomplete', 0), 4)

    def test_build_plan_fragment_prepared_plan_and_csharp_wiring(self):
        spec = _sample_spec()
        spec['titleAndArea']['sheets'][0]['paperSize'] = 'A2'
        spec['drainageZones'][0].update({'arrowStart': [10500, 1200], 'arrowEnd': [10500, 200]})
        spec['stairs'][0].update({'arrowStart': [3500, 200], 'arrowEnd': [3500, 900]})
        frag = pcd.build_plan_fragment(spec)
        self.assertEqual({s['name'] for s in frag['layerSpecs']}, {'A-表格', 'J-PM-厨卫', 'J-空调机位', 'A-电气专业设备', 'A-楼梯标识', 'A-排水坡向', 'A-雨水立管'})
        self.assertEqual(len(frag['kitchenBathHoles']), 3)
        self.assertEqual(len(frag['rainwaterPipes']), 3)
        self.assertGreaterEqual(len(frag['slopeArrows']), 4)
        self.assertEqual(frag['depthPaperSheets'][0]['paperSize'], 'A2')
        self.assertEqual(frag['depthPaperSheets'][0]['areaLines'], ['本层建筑面积:242.18㎡', '总建筑面积:555.37㎡'])
        self.assertEqual(frag['depthPaperSheets'][1]['areaLines'], [])

        prepared = source_bound_draw._build_prepared_plan({'dimensions': [], 'axes': [], 'rooms': [], 'datums': []}, {'constructionDepth': spec})
        self.assertEqual(len(prepared['kitchenBathHoles']), 3)
        self.assertEqual(len(prepared['depthPaperSheets']), 2)

        # Pre-write fast fail cases
        for mutator in (
            lambda s: s['drainageZones'][0].update({'endElevation': 4.30}),
            lambda s: s['rainwaterPipes'].append({'floor': 4, 'tag': 'Y4', 'point': [25000, 100]}),
            lambda s: s['outdoorSteps'][0].update({'treadLines': 3}),
            lambda s: s['titleAndArea']['sheets'][0].update({'titleblockTitle': '一层建筑平面图'}),
        ):
            bad = copy.deepcopy(spec)
            mutator(bad)
            with self.assertRaises(ValueError):
                pcd.build_plan_fragment(bad)

        ncd_cs = (SKILL / 'native/source_plan/NativeConstructionDepth.cs').read_text('utf-8-sig')
        self.assertIn('ApplyConstructionDepthModel', ncd_cs)
        self.assertIn('ApplyConstructionDepthPaper', ncd_cs)
        self.assertIn('LoadAllConstructionTemplateSeeds', ncd_cs)
        self.assertIn('titleblockCache', ncd_cs)
        self.assertIn('mirrorToModelSpace', ncd_cs)
        build_cs = (SKILL / 'native/source_plan/SourcePlanBuild.cs').read_text('utf-8-sig')
        self.assertIn('ApplyConstructionDepthModel(db,j,depthSeeds);', build_cs)
        self.assertIn('ApplyConstructionDepthPaper(doc,j,depthSeeds);', build_cs)
        self.assertIn('CleanupTemplateSeeds(db,depthSeeds);', build_cs)
        rev_cs = (SKILL / 'native/PlanDrawingReview.cs').read_text('utf-8-sig')
        self.assertIn('ShouldInspectModelBlock', rev_cs)

        # Verify mirrorToModelSpace/modelOrigin propagation in build_plan_fragment
        spec['titleAndArea']['sheets'][0]['mirrorToModelSpace'] = True
        spec['titleAndArea']['sheets'][0]['modelOrigin'] = [500000.0, -780000.0]
        frag_mirror = pcd.build_plan_fragment(spec)
        self.assertTrue(frag_mirror['depthPaperSheets'][0]['mirrorToModelSpace'])
        self.assertEqual(frag_mirror['depthPaperSheets'][0]['modelOrigin'], [500000.0, -780000.0])

    def test_dual_visibility_anti_total_block_native_symbols_stairs_fmd_and_su_overlay(self):
        spec = _sample_spec()
        spec['bottomStrip']['singleSourceOnly'] = False
        spec['bottomStrip']['requireModelVisibility'] = True
        spec['bottomStrip']['requireSeparateFromTitleblock'] = True
        spec['requireTemplateNativeSymbols'] = True
        spec['requireNativeStair'] = True
        spec['entryDoorFMD'] = [{'handle': 'D_MAIN', 'expectedCode': 'FMD1824', 'location': '正门'}]
        spec['roofSuOverlay'] = {
            'hasSuModel': True,
            'checkedCategories': ['主屋面', '偏屋低屋面', '栏顶/女儿墙', '下层可见投影'],
            'notApplicable': [],
        }
        spec['outdoorSteps'][0].update({'widthMM': 1800, 'treadWidthMM': 300, 'landingDepthMM': 1200})

        paper = _sample_paper_data()
        rows = [r for r in _sample_model_rows() if r['handle'] not in ('KD1_H', 'H_PD1', 'H_PD2', 'H_PD3', 'P_Y1_1', 'P_Y1_2', 'P_Y2')]
        rows.extend([
            {'handle': 'MS_STRIP', 'type': 'AcDbBlockReference', 'blockName': 'HS_STRIP_1', 'layer': 'A-表格',
             'bounds': [[0, -5000], [5000, -2000]], 'blockChildLayers': ['A-表格', 'PUB_TEXT'],
             'blockTexts': ['平面图例', 'KD1', 'PD1', 'PD2', 'PD3', '雨水立管', '房间楼面标高表', '图纸说明', '门垛按100计', '外墙厚240']},
            {'handle': 'ST_NATIVE', 'type': 'TDbMultiStair', 'layer': 'A-楼梯', 'bounds': [[3000, 0], [4500, 2000]]},
            {'handle': 'ST_NATIVE_2', 'type': 'TDbMultiStair', 'layer': 'A-楼梯', 'bounds': [[13000, 0], [14500, 2000]]},
            {'handle': 'D_MAIN', 'type': 'TDbOpening', 'layer': 'A-DOOR', 'openingLabel': 'FMD1824',
             'bounds': [[4800, -200], [5200, 200]], 'parts': [{'kind': 'text', 'value': 'FMD1824'}]},
            _t('KD1_H', 'J-空调机位', 'KD1', [100, 100], rtype='TDbSymbComposing'),
            _t('H_PD1', 'J-PM-厨卫', 'PD1', [1000, 1000], rtype='TDbSymbComposing'),
            _t('H_PD3', 'J-PM-厨卫', 'PD3', [2000, 1000], rtype='TDbSymbComposing'),
            _t('H_PD2', 'J-PM-厨卫', 'PD2', [2600, 1000], rtype='TDbSymbComposing'),
            _t('P_Y1_1', 'A-雨水立管', 'Y1', [10500, 100], rtype='TDbSymbMultiLeader'),
            _t('P_Y1_2', 'A-雨水立管', 'Y1', [10510, 105], rtype='TDbSymbMultiLeader'),
            _t('P_Y2', 'A-雨水立管', 'Y2', [20500, 100], rtype='TDbSymbMultiLeader'),
            _t('DIM_W', 'PUB_DIM', '1800', [5000, -700]),
            _t('DIM_T', 'PUB_DIM', '300', [5200, -700]),
            _t('DIM_L', 'PUB_DIM', '1200', [5400, -700]),
        ])
        ok_res = pcd.check_model(rows, paper, spec)
        self.assertTrue(ok_res['verified'], ok_res['issues'])

        # 1. Missing model strip -> bottom-strip-model-missing
        rows_no_mstrip = [r for r in rows if r['handle'] != 'MS_STRIP']
        self.assertIn('bottom-strip-model-missing', pcd.check_model(rows_no_mstrip, paper, spec)['counts'])

        # 2. Combined strip + titleblock in one block -> bottom-strip-merged-with-titleblock
        rows_merged_tb = copy.deepcopy(rows)
        next(r for r in rows_merged_tb if r['handle'] == 'MS_STRIP')['blockTexts'].extend(['工程名称', '图纸名称', '图号'])
        res_tb = pcd.check_model(rows_merged_tb, paper, spec)
        self.assertIn('bottom-strip-merged-with-titleblock', res_tb['counts'])

        # 3. Non-native plain AcDbText PD1 -> symbol-not-template-native
        rows_plain_pd = [r if r['handle'] != 'H_PD1' else _t('H_PD1', 'J-PM-厨卫', 'PD1', [1000, 1000], rtype='AcDbText') for r in rows]
        self.assertIn('symbol-not-template-native', pcd.check_model(rows_plain_pd, paper, spec)['counts'])

        # 4. Plain-line stair (no TDbRectStair/TDbMultiStair) -> stair-not-tianzheng-native
        rows_no_stair = [r for r in rows if r['handle'] != 'ST_NATIVE']
        self.assertIn('stair-not-tianzheng-native', pcd.check_model(rows_no_stair, paper, spec)['counts'])

        # 5. Top-floor stair goesToRoof=False rejecting "上" -> stair-direction-unexpected
        spec_top = copy.deepcopy(spec)
        spec_top['stairs'][0].update({'isTopFloor': True, 'goesToRoof': False})
        self.assertIn('stair-direction-unexpected', pcd.check_model(rows, paper, spec_top)['counts'])

        # 6. Outdoor step missing local dim -> outdoor-step-dims-missing
        rows_no_dim = [r for r in rows if r['handle'] != 'DIM_L']
        self.assertIn('outdoor-step-dims-missing', pcd.check_model(rows_no_dim, paper, spec)['counts'])

        # 7. Entry door plain M1824 instead of FMD -> entry-door-not-fmd
        rows_plain_door = [
            r if r['handle'] != 'D_MAIN' else {'handle': 'D_MAIN', 'type': 'TDbOpening', 'layer': 'A-DOOR',
                                                'openingLabel': 'M1824', 'bounds': [[4800, -200], [5200, 200]],
                                                'parts': [{'kind': 'text', 'value': 'M1824'}]}
            for r in rows
        ]
        self.assertIn('entry-door-not-fmd', pcd.check_model(rows_plain_door, paper, spec)['counts'])

        # 8. SU roof overlay missing category -> roof-su-overlay-incomplete
        spec_su = copy.deepcopy(spec)
        spec_su['roofSuOverlay']['checkedCategories'] = ['主屋面']
        self.assertIn('roof-su-overlay-incomplete', pcd.check_model(rows, paper, spec_su)['counts'])

    def test_intake_fmd_porch_plain_stair_risk_and_pending_csv_export(self):
        self.enterContext(mock.patch('p0_review.locate_survey', return_value=Path('mock-survey.json')))
        self.enterContext(mock.patch('p0_review.report', return_value={'verified': True, 'issues': [], 'bathroomTopology': {'rooms': [], 'issues': []}}))
        survey = {
            'objects': [
                {'handle': 'RM_PORCH', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[0, 0, 0], [100, 100, 0]],
                 'geometry': {'children': [{'value': '门廊'}]}},
                {'handle': 'RM_STAIR', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[500, 0, 0], [600, 100, 0]],
                 'geometry': {'children': [{'value': '楼梯间'}]}},
                {'handle': 'FUR1', 'type': 'AcDbBlockReference', 'layer': 'A-家具', 'blockName': 'SOFA',
                 'bounds': [[200, 200, 0], [800, 500, 0]]},
            ]
        }
        openings = ['DXF名称: TCH_OPENING\n对象句柄: D101\n图层: A-DOOR\n门窗类型: 门\n门窗编号: M1824\n宽度: 1800\n高度: 2400']
        summary, md = plan_source_intake.build_intake_report('A' * 64, survey, openings)
        cand = summary['constructionDepthCandidates']
        self.assertTrue(cand['plainLineStairRisk'])
        self.assertEqual(cand['furnitureBlockCount'], 1)
        self.assertEqual(cand['entryDoorFMDCandidates'], [])
        self.assertEqual([d['handle'] for d in cand['exteriorDoorCandidates']], ['D101'])
        self.assertIn('逐樘外门用途', md)
        self.assertIn('门廊外机避让与家具/餐桌送风方向', md)
        self.assertIn('顶层楼梯是否继续上屋面', md)
        self.assertIn('SU 屋顶正投影', md)

        # Final review with pendingItems writes construction-depth-pending.csv & checklist entries
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'src')
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'cand')
            spec = _sample_spec()
            spec['titleAndArea']['sheets'] = spec['titleAndArea']['sheets'][:1]
            spec['stairs'] = []
            spec['outdoorSteps'] = []
            spec['drainageZones'] = []
            spec['kitchenBathHoles'] = [{'floor': 1, 'room': '厨房', 'code': 'PD2', 'pending': True, 'pendingReason': '燃气热水器位置待定'}]
            spec['rainwaterPipes'] = [{'floor': 1, 'tag': 'Y1', 'point': [10500, 100]}]
            spec['pendingItems'] = [{'floor': 4, 'room': '屋顶檐沟', 'code': '纵坡/雨水口', 'reason': '待现场核定落水口'}]
            spec['bottomStrip']['requireLegendCodes'] = ['Y']
            basis_path = root / 'basis.json'
            write_new(basis_path, {
                'sourceSHA256': digest(src),
                'layouts': ['B01 一层平面图'],
                'constructionDepth': spec,
                'wallHeights': {'floors': [{'component': 'B01 一层平面图', 'floor': 1, 'targetMM': 3300, 'walls': [{'handle': 'W', 'height': 3300}]}], 'excludedWalls': []},
            })
            write_new(root / 'storey-wall-height-readback.json', {
                'contract': 'plan.final-wall-heights.v1', 'savedReopened': True, 'verified': True,
                'outputSHA256': digest(dwg), 'unresolved': [], 'expected': {'excludedWalls': []},
                'walls': [{'panel': 'B01 一层平面图', 'floor': 1, 'object': 'W', 'actualHeight': 3300.0,
                           'targetHeight': 3300.0, 'nativeLowWall': False, 'protectedFields': {'h': 'verified'}}],
            })
            rows = [_t('P_Y1', 'A-雨水立管', 'Y1', [10500, 100], rtype='TDbSymbMultiLeader')]
            paper_data = {'B01 一层平面图': _sample_paper_data()['B01 一层平面图']}

            class FakeRev:
                def __init__(self, *a, **kw): pass
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def execute(self, d_path, out_dir, layouts=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    mp = out_dir / 'model.jsonl'
                    mp.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
                    pp = out_dir / 'paper.json'
                    pp.write_text(json.dumps(paper_data, ensure_ascii=False), encoding='utf-8-sig')
                    write_new(out_dir / 'layouts.json', ['B01 一层平面图'])
                    prods = {'model.jsonl': digest(mp), 'paper.json': digest(pp)}
                    if layouts:
                        vp = out_dir / 'viewports.json'
                        write_new(vp, {'B01 一层平面图': [{
                            'paper': [100, 100], 'target': [0, 0], 'centre': [0, 0], 'scale': 0.01,
                            'width': 170, 'height': 220, 'directionZ': 1, 'twist': 0,
                        }]})
                        doc = pymupdf.open()
                        doc.new_page()
                        pdf_p = out_dir / 'sheet-1.pdf'
                        doc.save(pdf_p)
                        doc.close()
                        prods['viewports.json'] = digest(vp)
                        prods['sheet-1.pdf'] = digest(pdf_p)
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'layouts': list(layouts), 'products': prods})

            out_pdf = root / 'out.pdf'
            out_pdf.write_bytes(b'%PDF-1.4\n')
            work = root / 'work'
            with mock.patch('drawing_review_host.ReviewSession', FakeRev), \
                 mock.patch.object(plan_job_review, 'assess', return_value={'counts': {}, 'issues': [], 'repairs': [], 'scope': {'layers': 1}}), \
                 mock.patch.object(plan_job_review, 'finish_documents', return_value=out_pdf):
                ok = plan_job_review.review(src, dwg, basis_path, work, root, final=True)
            self.assertTrue(ok)
            review_data = json.loads((work / 'review.json').read_text('utf-8-sig'))
            self.assertIn('pendingCSV', review_data['constructionDepthEvidence'])
            csv_txt = (work / 'construction-depth-pending.csv').read_text('utf-8-sig')
            self.assertIn('PD2', csv_txt)
            self.assertIn('纵坡/雨水口', csv_txt)
            checklist = (work / 'cand_同版核对单.txt').read_text('utf-8-sig')
            self.assertIn('施工图深度待核', checklist)

    def test_cross_project_bypass_hardening_gates(self):
        # 1. Per-stair native check, plain-text KD, topFloorStairToRoof linkage, per-sheet model visibility & outdoor dims
        spec = _sample_spec()
        spec['bottomStrip']['singleSourceOnly'] = False
        spec['bottomStrip']['requireModelVisibility'] = True
        spec['bottomStrip']['requireModelTitleblock'] = True
        spec['bottomStrip']['requirePerSheetModelVisibility'] = True
        spec['requireTemplateNativeSymbols'] = True
        spec['requireNativeStair'] = True
        spec['topFloorStairToRoof'] = False
        spec['outdoorSteps'][0].update({'widthMM': 1800, 'treadWidthMM': 300, 'landingDepthMM': 1200})

        paper = _sample_paper_data()
        rows = [r for r in _sample_model_rows() if r['handle'] not in ('KD1_H', 'ST2_UP')]
        rows.extend([
            {'handle': 'MS_STRIP_1', 'type': 'AcDbBlockReference', 'blockName': 'HS_STRIP_1', 'layer': 'A-表格',
             'bounds': [[0, -5000], [5000, -2000]], 'blockChildLayers': ['A-表格', 'PUB_TEXT'],
             'blockTexts': ['平面图例', 'KD1', 'PD1', 'PD2', 'PD3', '雨水立管', '房间楼面标高表', '图纸说明', '门垛按100计', '外墙厚240']},
            {'handle': 'MS_STRIP_2', 'type': 'AcDbBlockReference', 'blockName': 'HS_STRIP_2', 'layer': 'A-表格',
             'bounds': [[20000, -5000], [25000, -2000]], 'blockChildLayers': ['A-表格', 'PUB_TEXT'],
             'blockTexts': ['平面图例', 'KD1', 'PD1', 'PD2', 'PD3', '雨水立管', '房间楼面标高表', '图纸说明', '门垛按100计', '外墙厚240']},
            {'handle': 'MS_TB_1', 'type': 'AcDbBlockReference', 'blockName': 'FANGYUAN_TITLE', 'layer': 'PUB_TITLE',
             'bounds': [[0, -5500], [6000, 5000]], 'blockTexts': ['工程名称', '一层平面图', '图号']},
            {'handle': 'MS_TB_2', 'type': 'AcDbBlockReference', 'blockName': 'FANGYUAN_TITLE', 'layer': 'PUB_TITLE',
             'bounds': [[20000, -5500], [26000, 5000]], 'blockTexts': ['工程名称', '屋顶平面图', '图号']},
            {'handle': 'ST_NATIVE_1', 'type': 'TDbMultiStair', 'layer': 'A-楼梯', 'bounds': [[3000, 0], [4500, 2000]]},
            {'handle': 'ST_NATIVE_2', 'type': 'TDbMultiStair', 'layer': 'A-楼梯', 'bounds': [[13000, 0], [14500, 2000]]},
            _t('KD1_H', 'J-空调机位', 'KD1', [100, 100], rtype='TDbSymbComposing'),
            _t('DIM_W', 'PUB_DIM', '1800', [5000, -700]),
            _t('DIM_T', 'PUB_DIM', '300', [5200, -700]),
            _t('DIM_L', 'PUB_DIM', '1200', [5400, -700]),
        ])
        for i in range(len(rows)):
            if rows[i]['handle'] in ('H_PD1', 'H_PD2', 'H_PD3'):
                rows[i] = dict(rows[i], type='TDbSymbComposing')
            elif rows[i]['handle'] in ('P_Y1_1', 'P_Y1_2', 'P_Y2'):
                rows[i] = dict(rows[i], type='TDbSymbMultiLeader')

        # Trigger topFloorStairToRoof=False rejecting expectedDirections ['上', '下'] on top floor (floor 2)
        res_top_up = pcd.check_model(rows, paper, spec)
        self.assertIn('stair-direction-unexpected', res_top_up['counts'])
        spec['stairs'][1]['expectedDirections'] = ['下']
        res_ok = pcd.check_model(rows, paper, spec)
        self.assertTrue(res_ok['verified'], res_ok['issues'])

        # Plain AcDbText KD1 triggers symbol-not-template-native
        rows_plain_kd = [r if r['handle'] != 'KD1_H' else _t('KD1_H', 'J-空调机位', 'KD1', [100, 100], rtype='AcDbText') for r in rows]
        self.assertIn('symbol-not-template-native', pcd.check_model(rows_plain_kd, paper, spec)['counts'])

        # Removing floor 2 TDbMultiStair (while floor 1 remains native) triggers stair-not-tianzheng-native
        rows_miss_st2 = [r for r in rows if r['handle'] != 'ST_NATIVE_2']
        self.assertIn('stair-not-tianzheng-native', pcd.check_model(rows_miss_st2, paper, spec)['counts'])

        # Missing model titleblocks & fewer strips/titleblocks than sheet count
        rows_no_tb = [r for r in rows if r['handle'] not in ('MS_TB_1', 'MS_TB_2')]
        self.assertIn('titleblock-model-missing', pcd.check_model(rows_no_tb, paper, spec)['counts'])
        rows_one_each = [r for r in rows if r['handle'] not in ('MS_STRIP_2', 'MS_TB_2')]
        cnt_one = pcd.check_model(rows_one_each, paper, spec)['counts']
        self.assertIn('bottom-strip-model-count', cnt_one)
        self.assertIn('titleblock-model-count', cnt_one)

        # requireLocalDims=True with all 3 dim values omitted triggers outdoor-step-dims-missing
        spec_no_dims = copy.deepcopy(spec)
        spec_no_dims['outdoorSteps'][0] = {'location': '入口台阶', 'risers': 3, 'treadLines': 2, 'point': [5000, -500], 'requireLocalDims': True}
        self.assertIn('outdoor-step-dims-missing', pcd.check_model(rows, paper, spec_no_dims)['counts'])

        # strict=True catches roofSuOverlay.hasSuModel=None, topFloorStairToRoof=None, and unregistered wide M1824 door
        spec_strict = copy.deepcopy(spec)
        spec_strict['topFloorStairToRoof'] = None
        spec_strict['roofSuOverlay'] = {'hasSuModel': None, 'checkedCategories': [], 'notApplicable': []}
        rows_wide_door = rows + [{
            'handle': 'DW1', 'type': 'TDbOpening', 'layer': 'A-DOOR', 'openingLabel': 'M1824',
            'bounds': [[4800, -200], [5200, 200]], 'parts': [{'kind': 'text', 'value': 'M1824'}],
        }]
        res_strict = pcd.check_model(rows_wide_door, paper, spec_strict, strict=True)
        self.assertGreaterEqual(res_strict['counts'].get('depth-spec-incomplete', 0), 2)
        self.assertIn('entry-door-not-fmd', res_strict['counts'])

        # build_plan_fragment defaults mirrorToModelSpace=True when requireModelVisibility+modelOrigin,
        # rejects mirrorToModelSpace without modelOrigin, and requires donor with template DWG
        spec_frag = copy.deepcopy(spec)
        spec_frag['titleAndArea']['sheets'][0]['modelOrigin'] = [500000.0, -780000.0]
        frag_auto = pcd.build_plan_fragment(spec_frag)
        self.assertTrue(frag_auto['depthPaperSheets'][0]['mirrorToModelSpace'])
        spec_bad_mirror = copy.deepcopy(spec)
        spec_bad_mirror['titleAndArea']['sheets'][0]['mirrorToModelSpace'] = True
        with self.assertRaisesRegex(ValueError, 'modelOrigin'):
            pcd.build_plan_fragment(spec_bad_mirror)
        spec_bad_donor = copy.deepcopy(spec)
        spec_bad_donor['constructionTemplateDwg'] = '01-模版图-建施V2.0.dwg'
        with self.assertRaisesRegex(ValueError, 'donor'):
            pcd.build_plan_fragment(spec_bad_donor)

        # check_print_collisions catches near-touching (< 1.0 mm on paper) labels
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'cand.dwg'
            dwg.write_bytes(b'dwg')
            plots = root / 'plots'
            plots.mkdir()
            doc = pymupdf.open()
            doc.new_page(width=420.0 / MM_PER_POINT, height=297.0 / MM_PER_POINT)
            pdf = plots / 'sheet-1.pdf'
            doc.save(pdf)
            doc.close()
            vp = plots / 'viewports.json'
            write_new(vp, {'B04 屋顶平面图': [{
                'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0,
            }]})
            write_new(plots / 'result.json', {
                'sourceSHA256': digest(dwg), 'layouts': ['B04 屋顶平面图'],
                'products': {'viewports.json': digest(vp), 'sheet-1.pdf': digest(pdf)},
            })
            # Y4 box [50,50]-[150,150] vs slope [200,50]-[300,150] -> gap = 50 model units = 0.5 mm on paper (< 1.0 mm)
            row_y4 = _t('HY4', 'A-雨水立管', 'Y4', [100, 100])
            row_near = _t('HSL_N', 'A-排水坡向', '1:2', [250, 100])
            near_res = pcd.check_print_collisions(plots, dwg, [row_y4, row_near], spec)
            self.assertFalse(near_res['verified'])
            row_far = _t('HSL_F', 'A-排水坡向', '1:2', [400, 100])  # gap = 200 units = 2.0 mm >= 1.0 mm
            far_res = pcd.check_print_collisions(plots, dwg, [row_y4, row_far], spec)
            self.assertTrue(far_res['verified'], far_res['collisions'])

        # build_review_basis_draft auto-populates hardened defaults
        survey = {
            'objects': [
                {'handle': 'RM_KT', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[0, 0, 0], [100, 100, 0]],
                 'geometry': {'children': [{'value': '客厅'}]}},
                {'handle': 'RM_PORCH', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[200, 0, 0], [300, 100, 0]],
                 'geometry': {'children': [{'value': '门廊'}]}},
                {'handle': 'FUR1', 'type': 'AcDbBlockReference', 'layer': 'A-家具', 'blockName': 'DINING',
                 'bounds': [[400, 0, 0], [800, 300, 0]]},
            ]
        }
        openings = ['DXF名称: TCH_OPENING\n对象句柄: D101\n图层: A-DOOR\n门窗类型: 门\n门窗编号: M1824\n宽度: 1800\n高度: 2400']
        summary, _ = plan_source_intake.build_intake_report('A' * 64, survey, openings)
        plan_draft = plan_source_intake.build_plan_draft('A' * 64, survey, summary)
        basis_draft = plan_source_intake.build_review_basis_draft('A' * 64, survey, summary, plan_draft)
        cd = basis_draft['constructionDepth']
        self.assertTrue(cd['requireTemplateNativeSymbols'])
        self.assertTrue(cd['requireNativeStair'])
        self.assertTrue(cd['bottomStrip']['requireModelTitleblock'])
        self.assertEqual(cd['entryDoorFMD'], [])
        self.assertTrue(plan_draft['captions'][0]['needsConfirmation'])
        self.assertTrue(basis_draft['indoorAC']['porchReviewRequired'])
        self.assertTrue(basis_draft['indoorAC']['furnitureReviewRequired'])
        self.assertEqual(basis_draft['indoorAC']['systems'][0]['noBlow'], [])

    def test_source_plan_disposes_dbobject_and_dynprop_collections(self):
        cs_files = list(sorted((SKILL / 'native/source_plan').glob('*.cs'))) + [SKILL / 'native/PlanDrawingReview.cs']
        for cs_path in cs_files:
            for lineno, line in enumerate(cs_path.read_text('utf-8-sig').splitlines(), 1):
                stripped = line.strip()
                if (
                    'new DBObjectCollection(' in stripped
                    or '.DynamicBlockReferencePropertyCollection' in stripped
                    or 'new IdMapping(' in stripped
                ):
                    self.assertTrue(
                        stripped.startswith('using(') or stripped.startswith('using ('),
                        f'{cs_path.name}:{lineno} must wrap collection/mapping in using(...): {stripped}',
                    )

    def test_section1_and_section2_template_catalog_and_layer_gates(self):
        # 1. construction-depth-template.json matches bundled 平面标注.dwg and records Section 1 & 2 contracts
        tpl = json.loads((SKILL / 'assets/annotation-template/construction-depth-template.json').read_text('utf-8-sig'))
        dwg_sha = digest(SKILL / 'assets/annotation-template/平面标注.dwg')
        self.assertEqual(tpl['referenceTemplate']['sha256'], dwg_sha)
        self.assertEqual(tpl['bottomStrip']['orientations']['horizontal']['block'], 'fg54455445')
        self.assertEqual(tpl['bottomStrip']['orientations']['horizontal']['handle'], '1648')
        self.assertEqual(tpl['bottomStrip']['orientations']['vertical']['block'], 'gf454543')
        self.assertEqual(tpl['bottomStrip']['orientations']['vertical']['handle'], '17E3')
        self.assertEqual((tpl['bottomStrip']['fixedDimColorACI'], tpl['bottomStrip']['elasticDimColorACI'], tpl['bottomStrip']['notesModifiableColorACI']), (25, 6, 3))

        sec2 = tpl['section2Symbols']
        self.assertEqual((sec2['layers']['ac']['name'], sec2['layers']['ac']['aci']), ('J-空调机位', 120))
        self.assertEqual((sec2['layers']['kitchenBath']['name'], sec2['layers']['kitchenBath']['aci']), ('J-PM-厨卫', 33))
        self.assertEqual(sec2['acHoles']['callouts'], {'KD1': '1AB9', 'KD2': '1AD3', 'KD3': '1AD8'})
        self.assertEqual(sec2['kitchenBathHoles']['callouts'], {'PD1': '1ABC', 'PD2': '1ABD', 'PD3': '1ACC'})

        # 2. _is_bottom_strip recognizes new fg54455445 & gf454543 blocks
        self.assertTrue(pcd._is_bottom_strip([], 'fg54455445', ['平面图例']))
        self.assertTrue(pcd._is_bottom_strip([], 'gf454543', ['平面图例']))

        # 3. requireSection2Layers catches wrong-layer KD, PD, and AC/KB blocks and passes J-空调机位 + J-PM-厨卫
        spec = _sample_spec()
        spec['requireTemplateNativeSymbols'] = True
        spec['requireSection2Layers'] = True
        paper = _sample_paper_data()
        rows_ok = [r for r in _sample_model_rows() if r['handle'] not in ('KD1_H', 'H_PD1', 'H_PD2', 'H_PD3', 'P_Y1_1', 'P_Y1_2', 'P_Y2')] + [
            _t('KD1_H', 'J-空调机位', 'KD1', [100, 100], rtype='TDbSymbComposing'),
            _t('H_PD1', 'J-PM-厨卫', 'PD1', [1000, 1000], rtype='TDbSymbComposing'),
            _t('H_PD3', 'J-PM-厨卫', 'PD3', [2000, 1000], rtype='TDbSymbComposing'),
            _t('H_PD2', 'J-PM-厨卫', 'PD2', [2600, 1000], rtype='TDbSymbComposing'),
            _t('P_Y1_1', 'A-雨水立管', 'Y1', [10500, 100], rtype='TDbSymbMultiLeader'),
            _t('P_Y1_2', 'A-雨水立管', 'Y1', [10510, 105], rtype='TDbSymbMultiLeader'),
            _t('P_Y2', 'A-雨水立管', 'Y2', [20500, 100], rtype='TDbSymbMultiLeader'),
            {'handle': 'ACU1', 'type': 'AcDbBlockReference', 'blockName': '空调柜机', 'layer': 'J-空调机位', 'bounds': [[0, 0], [500, 400]]},
            {'handle': 'KBH1', 'type': 'AcDbBlockReference', 'blockName': 'A$C17957AA0', 'layer': 'J-PM-厨卫', 'bounds': [[950, 950], [1050, 1050]]},
        ]
        res_ok = pcd.check_model(rows_ok, paper, spec)
        self.assertTrue(res_ok['verified'], res_ok['issues'])

        rows_bad_kd_layer = [r if r['handle'] != 'KD1_H' else _t('KD1_H', 'A-空调标注', 'KD1', [100, 100], rtype='TDbSymbComposing') for r in rows_ok]
        self.assertIn('symbol-layer-mismatch', pcd.check_model(rows_bad_kd_layer, paper, spec)['counts'])
        rows_bad_pd_layer = [r if r['handle'] != 'H_PD1' else _t('H_PD1', 'PUB_TEXT', 'PD1', [1000, 1000], rtype='TDbSymbComposing') for r in rows_ok]
        self.assertIn('symbol-layer-mismatch', pcd.check_model(rows_bad_pd_layer, paper, spec)['counts'])
        rows_bad_blk_layer = [r if r['handle'] != 'ACU1' else dict(r, layer='A-空调设备') for r in rows_ok]
        self.assertIn('symbol-layer-mismatch', pcd.check_model(rows_bad_blk_layer, paper, spec)['counts'])

        # 4. build_plan_fragment defaults to 平面标注.dwg, J-空调机位 (120), auto-binds Section 2 hole/callout/strip/AC donors
        spec_frag = copy.deepcopy(spec)
        spec_frag['acSymbols'] = [{'kind': 'cabinet', 'point': [1500, 1500], 'rotation': 1.57, 'scale': 1.0}]
        spec_frag['titleAndArea']['sheets'][1]['bottomStripOrientation'] = 'vertical'
        frag = pcd.build_plan_fragment(spec_frag)
        self.assertEqual(frag['constructionTemplateDwg'], '平面标注.dwg')
        layer_map = {s['name']: s['aci'] for s in frag['layerSpecs']}
        self.assertEqual(layer_map.get('J-空调机位'), 120)
        self.assertEqual(layer_map.get('J-PM-厨卫'), 33)
        hole_map = {h['code']: (h['layer'], h['donor'], h['holeBlockDonor']) for h in frag['kitchenBathHoles']}
        self.assertEqual(hole_map['PD1'], ('J-PM-厨卫', '1ABC', '1ABA'))
        self.assertEqual(hole_map['PD2'], ('J-PM-厨卫', '1ABD', '1ABA'))
        self.assertEqual(hole_map['PD3'], ('J-PM-厨卫', '1ACC', '1ABA'))
        self.assertEqual(len(frag['templateClones']), 1)
        self.assertEqual((frag['templateClones'][0]['handle'], frag['templateClones'][0]['layer'], frag['templateClones'][0]['normalizeBlockScale']), ('1AEC', 'J-空调机位', True))
        self.assertEqual(frag['depthPaperSheets'][0]['bottomStripDonor'], '1648')
        self.assertEqual(frag['depthPaperSheets'][1]['bottomStripDonor'], '17E3')

        # 5. build_review_basis_draft & C# wiring assertions
        summary, _ = plan_source_intake.build_intake_report('A' * 64, {'objects': []}, [])
        plan_draft = plan_source_intake.build_plan_draft('A' * 64, {'objects': []}, summary)
        basis_draft = plan_source_intake.build_review_basis_draft('A' * 64, {'objects': []}, summary, plan_draft)
        cd = basis_draft['constructionDepth']
        self.assertEqual(cd['constructionTemplateDwg'], '平面标注.dwg')
        self.assertTrue(cd['requireSection2Layers'])
        self.assertEqual(cd['bottomStrip']['donorHandle'], '1648')

        ncd_cs = (SKILL / 'native/source_plan/NativeConstructionDepth.cs').read_text('utf-8-sig')
        self.assertIn('holeBlockDonor', ncd_cs)
        self.assertIn('normalizeBlockScale', ncd_cs)
        self.assertIn('J-空调机位', ncd_cs)
        self.assertIn('TDbText', ncd_cs)
        self.assertIn('Math.Min(targetW / srcW, targetH / srcH)', ncd_cs)
        rev_cs = (SKILL / 'native/PlanDrawingReview.cs').read_text('utf-8-sig')
        self.assertIn('fg54455445', rev_cs)
        self.assertIn('gf454543', rev_cs)
        self.assertIn('J-空调机位', rev_cs)
        self.assertIn('ExtractOutdoorTdbText', rev_cs)
        iac_cs = (SKILL / 'native/source_plan/IndoorAcBlocks.cs').read_text('utf-8-sig')
        self.assertIn('HasAcText', iac_cs)

    def test_pr18_review_fixes_vertical_strip_rainwater_donor_and_joint_ac_depth(self):
        # 1. Vertical bottom strip takes priority over default donorHandle=1648 and uses vertical box
        summary, _ = plan_source_intake.build_intake_report('A' * 64, {'objects': []}, [])
        plan_draft = plan_source_intake.build_plan_draft('A' * 64, {'objects': []}, summary)
        basis_draft = plan_source_intake.build_review_basis_draft('A' * 64, {'objects': []}, summary, plan_draft)
        cd = basis_draft['constructionDepth']
        cd['bottomStrip']['doorJambText'] = '门垛按100计'
        cd['bottomStrip']['exteriorWallThicknessText'] = '外墙厚240'
        cd['titleAndArea']['sheets'] = [
            {'layout': 'B01 一层平面图', 'bottomStripOrientation': 'vertical', 'modelOrigin': [0, 0]},
        ]
        frag_vert = pcd.build_plan_fragment(cd)
        self.assertEqual(frag_vert['depthPaperSheets'][0]['bottomStripDonor'], '17E3')
        self.assertEqual(frag_vert['depthPaperSheets'][0]['bottomStripBox'], [18.0, 7.6, 80.0, 412.0])

        # 2. Rainwater pipes auto-bind 1ABC on standard template and reject missing donor on non-standard template
        cd['rainwaterPipes'] = [{'floor': 1, 'tag': 'Y1', 'point': [10500, 100]}]
        frag_rw = pcd.build_plan_fragment(cd)
        self.assertEqual(frag_rw['rainwaterPipes'][0]['donor'], '1ABC')
        cd_custom = copy.deepcopy(cd)
        cd_custom['constructionTemplateDwg'] = '01-模版图-建施V2.0.dwg'
        with self.assertRaisesRegex(ValueError, 'donor'):
            pcd.build_plan_fragment(cd_custom)

        # 3. Joint indoor_ac + constructionDepth pipeline: Section 2 native symbols satisfy BOTH checks
        frame = [[-450, 180], [450, 180], [450, 580], [-450, 580]]
        body = [[-350, -350], [350, -350], [350, -120], [-350, -120]]
        ac_basis = {
            'frontNormal': [0, -1],
            'entranceEvidence': '首层门廊',
            'kdTextHeight': 250,
            'holes': {'KD1': {'kind': '挂', 'diameterMM': 80, 'heightMM': 2600}},
            'slots': {'north': {'frame': frame, 'textHeight': 240}},
            'systems': [{
                'rooms': [{'name': '主卧', 'floor': 1, 'handle': 'RM_A'}],
                'kind': '挂',
                'target': [0, -1800],
                'candidates': [{
                    'slot': 'north',
                    'body': body,
                    'air': [0, -1],
                    'hole': [0, 0],
                    'normal': [0, 1],
                    'wall': 'W_N',
                    'kd': 'KD1',
                    'sleeveLength': 300,
                    'leader': [[0, 0], [500, 500], [600, 500]],
                    'labelAt': [605, 490],
                }],
            }],
        }
        depth_spec = _sample_spec()
        depth_spec['requireTemplateNativeSymbols'] = True
        depth_spec['requireSection2Layers'] = True
        depth_spec['stairs'] = []
        depth_spec['outdoorSteps'] = []
        depth_spec['drainageZones'] = []
        depth_spec['rainwaterPipes'] = []
        depth_spec['kitchenBathHoles'] = [
            {'floor': 1, 'room': '厨房', 'code': 'PD1', 'point': [1000, 1000]},
            {'floor': 1, 'room': '厨房', 'code': 'PD2', 'wall': 'W_K', 'point': [2600, 1000]},
            {'floor': 1, 'room': '厨房', 'code': 'PD3', 'wall': 'W_K', 'point': [2000, 1000]},
        ]
        depth_spec['bottomStrip'].update({
            'singleSourceOnly': False,
            'requireModelVisibility': False,
            'requireModelTitleblock': False,
            'requirePerSheetModelVisibility': False,
            'requireLegendCodes': ['KD1', 'PD1', 'PD2', 'PD3'],
        })
        depth_spec['titleAndArea']['sheets'] = depth_spec['titleAndArea']['sheets'][:1]
        depth_spec['roofSuOverlay'] = {'hasSuModel': False, 'checkedCategories': [], 'notApplicable': []}

        prepared = source_bound_draw._build_prepared_plan({'rooms': [{'name': '主卧'}]}, {'indoorAC': ac_basis, 'constructionDepth': depth_spec})
        self.assertFalse(any(t.get('value') in ('KD1', 'KD2', 'KD3') for t in prepared.get('texts', [])))
        self.assertEqual(prepared.get('architecturalLines', []), [])
        kd_entries = [h for h in prepared.get('kitchenBathHoles', []) if h.get('code') == 'KD1']
        self.assertEqual(len(kd_entries), 1)
        self.assertEqual((kd_entries[0]['layer'], kd_entries[0]['donor'], kd_entries[0]['holeBlockDonor']), ('J-空调机位', '1AB9', '1AB8'))
        clone_handles = {c['handle'] for c in prepared.get('templateClones', [])}
        self.assertTrue({'1AB0', '1AB1'} <= clone_handles)

        # 3b. Opting into Section 2 computes wall-normal rotation for 1AB8 and rejects A-室外构件 decorative column overlap
        ac_horiz = {
            'frontNormal': [1, 0],
            'entranceEvidence': '首层门廊',
            'kdTextHeight': 250,
            'useSection2NativeSymbols': True,
            'useSection2HoleBlock': True,
            'holes': {'KD1': {'kind': '挂', 'diameterMM': 80, 'heightMM': 2600}},
            'slots': {'west': {'frame': [[-580, -450], [-180, -450], [-180, 450], [-580, 450]], 'textHeight': 240}},
            'systems': [{
                'rooms': [{'name': '主卧', 'floor': 1, 'handle': 'RM_A'}],
                'kind': '挂',
                'target': [1800, 0],
                'candidates': [{
                    'slot': 'west',
                    'body': [[120, -350], [350, -350], [350, 350], [120, 350]],
                    'air': [1, 0],
                    'hole': [0, 0],
                    'normal': [-1, 0],
                    'wall': 'W_W',
                    'kd': 'KD1',
                    'sleeveLength': 300,
                    'leader': [[0, 0], [500, 500], [600, 500]],
                    'labelAt': [605, 490],
                }],
            }],
        }
        gen_horiz = indoor_ac.generate(ac_horiz)
        self.assertEqual(gen_horiz['kitchenBathHoles'][0]['holeBlockDonor'], '1AB8')
        self.assertAlmostEqual(gen_horiz['kitchenBathHoles'][0]['rotation'], math.pi / 2.0, places=6)
        decor_rows = [
            {'handle': 'W_W', 'type': 'TDbWall', 'layer': 'A-WALL', 'grips': [[0, -2000], [0, 2000]], 'bounds': [[-120, -2000], [120, 2000]]},
            {'handle': 'DECOR_1', 'type': 'AcDbPolyline', 'layer': 'A-室外构件', 'closed': True, 'bounds': [[-300, -300], [300, 300]]},
        ]
        with self.assertRaisesRegex(ValueError, '装饰柱|线脚|遇柱'):
            indoor_ac.select(ac_horiz, decor_rows)

        rows = [
            {'handle': 'RM_A', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[-5, -1850], [150, -1800]], 'parts': [{'value': '主卧'}]},
            {'handle': 'W_N', 'type': 'TDbWall', 'layer': 'A-WALL', 'grips': [[-2000, 0], [2000, 0]], 'bounds': [[-2000, -100], [2000, 100]]},
            {
                'handle': 'S_IN', 'type': 'AcDbBlockReference', 'blockName': '空调挂机', 'layer': 'J-空调机位',
                'bounds': [[-350, -350], [350, -120]],
            },
            {
                'handle': 'S_OUT', 'type': 'AcDbBlockReference', 'blockName': '低位空调机', 'layer': 'J-空调机位',
                'bounds': [[-450, 180], [450, 580]],
                'acParts': [
                    {'kind': 'frame', 'closed': True, 'points': frame},
                    {'kind': 'line', 'points': [frame[0], frame[2]]},
                    {'kind': 'text', 'value': 'AC', 'corners': [[-90, 320], [90, 320], [90, 430], [-90, 430]]},
                ],
            },
            {
                'handle': 'KD1_SYM', 'type': 'TDbSymbComposing', 'layer': 'J-空调机位',
                'bounds': [[0, 0], [1000, 700]],
                'parts': [
                    {'kind': 'line', 'a': [0, 0], 'b': [600, 500]},
                    {'kind': 'text', 'value': 'KD1', 'bounds': [[605, 490], [1000, 700]]},
                ],
            },
            {
                'handle': 'KD1_HOLE_BLK', 'type': 'AcDbBlockReference',
                'blockName': 'LH-A-留洞-常规模型-空调孔 - KT2-778785-A-CT-F03-三层平面图_XX_',
                'layer': 'J-空调机位', 'bounds': [[-50, -150], [50, 150]],
            },
            _t('H_PD1', 'J-PM-厨卫', 'PD1', [1000, 1000], rtype='TDbSymbComposing'),
            _t('H_PD2', 'J-PM-厨卫', 'PD2', [2600, 1000], rtype='TDbSymbComposing'),
            _t('H_PD3', 'J-PM-厨卫', 'PD3', [2000, 1000], rtype='TDbSymbComposing'),
        ]
        paper = {'B01 一层平面图': _sample_paper_data()['B01 一层平面图']}
        ac_res = indoor_ac.check(rows, ac_basis)
        self.assertTrue(ac_res['verified'], ac_res['issues'])
        self.assertTrue(ac_res['rooms'][0]['section2Native'])
        depth_res = pcd.check_model(rows, paper, depth_spec, strict=True)
        self.assertTrue(depth_res['verified'], depth_res['issues'])

        # 3c. Outdoor step local dims verify via TDbDimension2 dimensionValues without stuffing numbers into step text
        step_spec = copy.deepcopy(depth_spec)
        step_spec['outdoorSteps'] = [{
            'floor': 1, 'location': '主入口', 'risers': 3, 'treadLines': 2,
            'widthMM': 5800, 'treadWidthMM': 300, 'landingDepthMM': 1380,
            'requireLocalDims': True, 'point': [5000, -500],
        }]
        step_rows = list(rows) + [
            _t('STEP_NOTE', 'DIM_SYMB', '砖砌踏步，三等分高', [5300, -800]),
            {'handle': 'STEP_D1', 'type': 'TDbDimension2', 'layer': 'PUB_DIM', 'bounds': [[2100, -1200], [7900, -900]], 'dimensionValues': [5800.0]},
            {'handle': 'STEP_D2', 'type': 'TDbDimension2', 'layer': 'PUB_DIM', 'bounds': [[7800, -900], [8200, 500]], 'dimensionValues': [300.0, 300.0, 1380.0]},
        ]
        self.assertTrue(pcd.check_model(step_rows, paper, step_spec, strict=True)['verified'])

        # 4. Section 2 indoor_ac.check_print verifies J-空调机位 indoor/outdoor/sleeve/KD without legacy magenta pipe
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'final.dwg'
            dwg.write_bytes(b'final-dwg')
            plots = root / 'plots'
            plots.mkdir()
            viewports = {'一层平面图': [{
                'paper': [200.0, 150.0], 'target': [0.0, 0.0], 'centre': [0.0, 0.0],
                'scale': 0.01, 'width': 380.0, 'height': 260.0, 'directionZ': 1.0, 'twist': 0.0,
            }]}
            vp_path = plots / 'viewports.json'
            write_new(vp_path, viewports)
            page_h_mm = 297.0
            doc = pymupdf.open()
            doc.new_page(width=420.0 / MM_PER_POINT, height=page_h_mm / MM_PER_POINT)
            pdf_path = plots / 'sheet-1.pdf'
            doc.save(pdf_path)
            doc.close()

            model_path = plots / 'model.jsonl'
            model_path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
            write_new(plots / 'result.json', {
                'sourceSHA256': digest(dwg),
                'layouts': ['一层平面图'],
                'products': {
                    'model.jsonl': digest(model_path),
                    'viewports.json': digest(vp_path),
                    'sheet-1.pdf': digest(pdf_path),
                },
            })

            def box_to_pt_rect(b):
                x0, y0, x1, y1 = proj_box(b, viewports['一层平面图'][0], page_h_mm)
                return pymupdf.Rect(x0 / MM_PER_POINT, y0 / MM_PER_POINT, x1 / MM_PER_POINT, y1 / MM_PER_POINT)

            drawings_ok = [
                {'type': 's', 'layer': 'J-空调机位', 'items': [], 'rect': box_to_pt_rect([[-80, 330], [80, 420]])},
                {'type': 's', 'layer': 'J-空调机位', 'items': [], 'rect': box_to_pt_rect([[-340, -340], [340, -130]])},
                {'type': 's', 'layer': 'J-空调机位', 'items': [], 'rect': box_to_pt_rect([[-40, -140], [40, 140]])},
                {'type': 's', 'layer': 'J-空调机位', 'items': [], 'rect': box_to_pt_rect([[0, 0], [600, 500]])},
                {'type': 's', 'layer': 'J-空调机位', 'items': [], 'rect': box_to_pt_rect([[610, 495], [990, 695]])},
            ]
            with mock.patch.object(pymupdf.Page, 'get_drawings', return_value=drawings_ok):
                found = indoor_ac.check_print(plots, dwg, ac_res)
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0]['kdVerified'])
            self.assertEqual(found[0]['leader'], 'KD1_SYM')

            with mock.patch.object(pymupdf.Page, 'get_drawings', return_value=drawings_ok[:-1]):
                with self.assertRaises(ValueError):
                    indoor_ac.check_print(plots, dwg, ac_res)

        # 5. apply_to_copy supports useSection2NativeSymbols=True (stages 平面标注.dwg & treats J-空调机位 as AC-owned)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'src-dwg')
            dst = root / 'out.dwg'
            work = root / 'work'
            ac_apply = copy.deepcopy(ac_basis)
            ac_apply['useSection2NativeSymbols'] = True
            init_rows = [
                {'handle': 'RM_A', 'type': 'TDbText', 'layer': 'A-房间名称', 'bounds': [[-5, -1850], [150, -1800]], 'parts': [{'value': '主卧'}]},
                {'handle': 'W_N', 'type': 'TDbWall', 'layer': 'A-WALL', 'grips': [[-2000, 0], [2000, 0]], 'bounds': [[-2000, -100], [2000, 100]]},
            ]
            ac_only_rows = [r for r in rows if not r['handle'].startswith('H_PD')]
            staged_extras = []

            class FakeRevSession:
                def __init__(self, *a, **kw): pass
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def execute(self, d_path, out_dir, layouts=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    cur_rows = init_rows if d_path == src else ac_only_rows
                    mp = out_dir / 'model.jsonl'
                    mp.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in cur_rows) + '\n', encoding='utf-8-sig')
                    write_new(out_dir / 'layouts.json', ['一层平面图'])
                    write_new(out_dir / 'result.json', {'sourceSHA256': digest(d_path), 'layouts': list(layouts), 'products': {'model.jsonl': digest(mp)}})

            class FakeWriterSession:
                def __init__(self, *a, **kw): pass
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def execute(self, op, d_path, out_dir, extra=()):
                    staged_extras.extend(name for _, name in extra)
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    (out_dir / 'candidate.dwg').write_bytes(b'cand-dwg')

            with mock.patch('drawing_review_host.ReviewSession', FakeRevSession), \
                 mock.patch('source_plan_host.SourcePlanSession', FakeWriterSession), \
                 mock.patch.object(indoor_ac, 'check_print', return_value=[{'kdVerified': True}]), \
                 mock.patch.dict('os.environ', {'PLAN_DRAW_RELEASE_LOCK': ''}, clear=False):
                indoor_ac.apply_to_copy(ac_apply, src, dst, work)
            self.assertIn('平面标注.dwg', staged_extras)
            review_out = json.loads((work / 'ac-review.json').read_text('utf-8-sig'))
            self.assertTrue(review_out['verified'], review_out['issues'])
            self.assertTrue(review_out['nonAcPreserved'])

    def test_v2026_12_02_5_native_steps_water_heater_window_pd1_angled_cabinet_and_local_dims(self):
        import plan_drawing_scope as pds

        # 1. Native step symbols asset exists & native step check passes/fails properly
        self.assertTrue((SKILL / 'assets/native-step-symbols.dwg').is_file())
        spec = _sample_spec()
        paper = _sample_paper_data()
        rows = _sample_model_rows()
        spec['requireNativeStepSymbols'] = True
        fail_non_native = pcd.check_model(rows, paper, spec)
        self.assertFalse(fail_non_native['verified'])
        self.assertTrue(any(i['check'] == 'symbol-not-template-native' for i in fail_non_native['issues']), fail_non_native['issues'])

        native_rows = [r for r in rows if r['handle'] not in ('STEP3', 'STEP1')]
        native_rows.extend([
            _t('STEP3_ARR', 'DIM_SYMB', '上', [5000, -500], rtype='TDbSymbArrow'),
            _t('STEP3_NOTE', 'DIM_SYMB', '砖砌踏步，三等分高', [5400, -500], rtype='TDbSymbMultiLeader'),
            _t('STEP1_ARR', 'DIM_SYMB', '上', [6500, -500], rtype='TDbSymbArrow'),
        ])
        ok_native = pcd.check_model(native_rows, paper, spec)
        self.assertTrue(ok_native['verified'], ok_native['issues'])

        # 2. Kitchen water heater (1AD6+1AD5) requires non-pending PD2 & builds fragment
        spec_wh = copy.deepcopy(spec)
        spec_wh['waterHeaters'] = [{'floor': 1, 'center': [2500, 1200], 'rotation': math.pi / 2}]
        frag = pcd.build_plan_fragment(spec_wh)
        self.assertEqual(len(frag['waterHeaters']), 1)
        self.assertEqual(frag['waterHeaters'][0]['boxDonor'], '1AD6')
        self.assertEqual(frag['waterHeaters'][0]['textDonor'], '1AD5')
        wh_rows = native_rows + [
            {'handle': 'WH_BOX', 'type': 'AcDbPolyline', 'layer': 'A-电气专业设备', 'bounds': [[2400, 920], [2600, 1480]]},
            _t('WH_TXT', 'J-PM-厨卫', 'R', [2500, 1200], rtype='TDbText'),
        ]
        self.assertTrue(pcd.check_model(wh_rows, paper, spec_wh)['verified'])

        spec_wh_no_pd2 = copy.deepcopy(spec_wh)
        spec_wh_no_pd2['kitchenBathHoles'] = [h for h in spec_wh_no_pd2['kitchenBathHoles'] if h['code'] != 'PD2']
        with self.assertRaisesRegex(ValueError, 'PD2'):
            pcd.build_plan_fragment(spec_wh_no_pd2)
        res_no_pd2 = pcd.check_model(wh_rows, paper, spec_wh_no_pd2)
        self.assertTrue(any(i['check'] == 'water-heater-missing-pd2' for i in res_no_pd2['issues']), res_no_pd2['issues'])

        # 3. Bathroom PD1 centered on window passes; off-window fails
        spec_win = copy.deepcopy(spec)
        spec_win['kitchenBathHoles'][0]['windowHandle'] = 'W_WIN1'
        win_ok_rows = native_rows + [
            # The window's own offset caption expands its public drawing bounds.
            {'handle': 'W_WIN1', 'type': 'TDbOpening', 'layer': 'A-WINDOW', 'bounds': [[880, 550], [2120, 1450]], 'grips': [[1000, 1000], [1000, 550], [1000, 1450]]},
        ]
        self.assertTrue(pcd.check_model(win_ok_rows, paper, spec_win)['verified'])
        win_bad_rows = native_rows + [
            {'handle': 'W_WIN1', 'type': 'TDbOpening', 'layer': 'A-WINDOW', 'bounds': [[880, 1550], [1120, 2450]], 'grips': [[1000, 2000], [1000, 1550], [1000, 2450]]},
        ]
        res_win_bad = pcd.check_model(win_bad_rows, paper, spec_win)
        self.assertTrue(any(i['check'] == 'kb-hole-not-on-window' for i in res_win_bad['issues']), res_win_bad['issues'])

        # 4. 45-degree corner-angled cabinet AC passes diagonal dining room, rejects physical furniture collision
        cab_body = indoor_ac.rotated_cabinet_rect([420, -420], [1, -1])
        ac_proj = {
            'frontNormal': [0, -1],
            'entranceEvidence': '南侧主入口',
            'kdTextHeight': 250.0,
            'holes': {'KD2': {'kind': '柜', 'diameterMM': 120, 'heightMM': 200}},
            'slots': {'S1': {'frame': [[100, 150], [1000, 150], [1000, 470], [100, 470]], 'textHeight': 220}},
            'systems': [{
                'rooms': [{'name': '餐厅', 'floor': 1, 'handle': 'RM1', 'point': [1500, -1500]}],
                'target': [1800, -1800],
                'kind': '柜',
                'cornerAngled': True,
                'noBlow': [[[900, -2400], [2700, -2400], [2700, -900], [900, -900]]],
                'candidates': [{
                    'slot': 'S1',
                    'body': cab_body,
                    'air': [1, -1],
                    'hole': [320, 0],
                    'normal': [0, 1],
                    'wall': 'W1',
                    'kd': 'KD2',
                    'sleeveLength': 240,
                    'leader': [[320, 0], [-200, 500], [-700, 500]],
                    'labelAt': [-700, 500],
                    'cornerAngled': True,
                }],
            }],
        }
        chosen = indoor_ac.select(ac_proj)
        self.assertEqual(len(chosen), 1)
        ac_proj['systems'][0]['noBlow'] = [[[200, -600], [600, -600], [600, -200], [200, -200]]]
        with self.assertRaisesRegex(ValueError, '冲突'):
            indoor_ac.select(ac_proj)

        # 5. 1:75 local step dim preserves same-side 300mm treads & scope validates 1:75/500mm + unbroken 3rd-tier chains
        dims_local, _ = source_bound_draw.apply_short_dimension_avoidance([
            {'key': 'step-d', 'role': 'local', 'scale': 75.0, 'fixedExtLen': 500.0, 'points': [[0, 0], [0, 1000], [0, 1300], [0, 1600]], 'offset': 700.0},
        ])
        self.assertIsNone(dims_local[0].get('oppositeText'))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            orig = root / 'orig.dwg'
            orig.write_bytes(b'orig')
            ts_file = root / 'textstyles.json'
            write_new(ts_file, {'_TCH_DIM': {'width': 0.7, 'fixedHeight': 0}})
            model_file = root / 'model.jsonl'
            dim_rows = [
                {
                    'handle': 'D_LOCAL', 'type': 'TDbDimension2', 'layer': 'PUB_DIM', 'layerACI': 25,
                    'dimensionStyles': ['_TCH_DIM'], 'dimensionWidths': [0.7],
                    'dimensionScale': 75.0, 'dimensionFixedExtOn': True, 'dimensionFixedExtLen': 500.0,
                    'grips': [[0, -700], [600, -700], [0, 0], [600, 0], [300, -500]],
                },
                {
                    'handle': 'D_O1', 'type': 'TDbDimension2', 'layer': 'PUB_DIM', 'layerACI': 25,
                    'dimensionStyles': ['_TCH_DIM'], 'dimensionWidths': [0.7],
                    'dimensionScale': 100.0, 'dimensionFixedExtOn': False, 'dimensionFixedExtLen': 0.0,
                    'grips': [[0, 800], [3700, 800], [0, 0], [3700, 0], [1850, 1000]],
                },
                {
                    'handle': 'D_O2', 'type': 'TDbDimension2', 'layer': 'PUB_DIM', 'layerACI': 25,
                    'dimensionStyles': ['_TCH_DIM'], 'dimensionWidths': [0.7],
                    'dimensionScale': 100.0, 'dimensionFixedExtOn': False, 'dimensionFixedExtLen': 0.0,
                    'grips': [[3700, 800], [7700, 800], [3700, 0], [7700, 0], [5700, 1000]],
                },
            ]
            model_file.write_text('\n'.join(json.dumps(r) for r in dim_rows) + '\n', encoding='utf-8-sig')
            write_new(root / 'result.json', {
                'sourceSHA256': digest(orig),
                'products': {'model.jsonl': digest(model_file), 'textstyles.json': digest(ts_file)},
            })
            basis_split = {
                'sourceSHA256': digest(orig),
                'dimensions': [
                    {'key': 'col-w', 'role': 'column-width', 'view': 1, 'scale': 75.0, 'fixedExtLen': 500.0, 'points': [[0, 0], [600, 0]], 'baseline': [0, -700]},
                    {'key': 'open-0', 'role': 'opening', 'view': 1, 'points': [[0, 0], [3700, 0]], 'baseline': [0, 800]},
                    {'key': 'open-1', 'role': 'opening', 'view': 1, 'points': [[3700, 0], [7700, 0]], 'baseline': [0, 800]},
                ],
            }
            res_scope = pds.assess(root, basis_split, orig)
            self.assertEqual(res_scope['counts'].get('dimension-scale', 0), 0)
            self.assertEqual(res_scope['counts'].get('dimension-fixed-ext', 0), 0)
            self.assertEqual(res_scope['counts'].get('split-opening-dimension-chain', 0), 1)


if __name__ == '__main__':
    unittest.main()
