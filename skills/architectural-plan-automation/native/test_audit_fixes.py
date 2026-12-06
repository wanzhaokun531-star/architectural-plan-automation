"""Regression tests covering AI preflight, gate hardening, drawing accuracy, and session caching fixes."""
from contextlib import redirect_stdout
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
NATIVE_DIR = SKILL / 'native'
if str(NATIVE_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_DIR))

import drawing_review_host
import owned_plan_host
import plan_drawing_scope
import plan_job_review
import pymupdf as pdf
from plan_runtime_identity import digest, write_new
import runtime_preflight
import wall_height_pipeline


def _write_json(path: Path, value: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def _make_model_folder(root: Path, source_bytes: bytes, objects: list[dict]) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    original = root / 'source.dwg'
    original.write_bytes(source_bytes)
    folder = root / 'read-0'
    folder.mkdir(parents=True, exist_ok=True)
    model_path = folder / 'model.jsonl'
    lines = [json.dumps(obj, ensure_ascii=False) for obj in objects]
    model_path.write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')
    write_new(
        folder / 'result.json',
        {
            'sourceSHA256': digest(original),
            'products': {'model.jsonl': digest(model_path)},
        },
    )
    return original, folder


def _sample_window_object(handle: str, center_y: float, height: float = 250.0) -> dict:
    half = height / 2.0
    return {
        'handle': handle,
        'type': 'TDbOpening',
        'openingLabel': 'C1515',
        'openingTextHeight': 2.5,
        'openingScale': 100.0,
        'layer': 'A-WINDOW',
        'layerACI': 2,
        'grips': [[0.0, 0.0], [0.0, 0.0], [1000.0, 0.0]],
        'parts': [
            {'kind': 'line', 'a': [0,120], 'b': [1000,120]},
            {
                'kind': 'text',
                'value': 'C1515',
                'width': 0.65,
                'style': '_TCH_WINDOW',
                'layer': 'A-WINDOW-TEXT',
                'font': 'simplex',
                'bigfont': 'gbcbig',
                'height': height,
                'rotation': 0.0,
                'bounds': [[200.0, center_y - half], [800.0, center_y + half]],
            }
        ],
    }


def _sample_caption_basis(handle: str = 'H1', height: float = 250.0) -> dict:
    return {
        'view': '1F',
        'handle': handle,
        'endpoints': [[0.0, 0.0], [1000.0, 0.0]],
        'number': 'C1515',
        'modelHeight': height,
        'kind': 'window',
        'side': 1,
    }


def _glyph_path(seqno: int, box: tuple[float, float, float, float], layer: str = 'A-WINDOW-TEXT') -> dict:
    return {
        'seqno': seqno,
        'type': 's',
        'layer': layer,
        'rect': pdf.Rect(box),
        'width': 0.24,
        'color': (0.0, 0.0, 0.0),
    }


class RuntimePreflightRouteAndGateTests(unittest.TestCase):
    def test_list_modes_exposes_project_routes_and_unmatched_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_source = Path(tmp) / 'unregistered.dwg'
            temp_source.write_bytes(b'unregistered-plan-source')
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = runtime_preflight.main(['--list-modes', '--source', str(temp_source)])
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload.get('engine'), 'SourcePlan')
            self.assertIn('sourcePlanSHA256', payload)
            self.assertIn('sourcePlanLevelSHA256', payload)
            self.assertIn('drawingReviewSHA256', payload)
            self.assertTrue(payload['typographyContract']['verified'])
            modes = payload.get('modes', {})
            self.assertEqual(set(modes), {'intake', 'generate', 'local-repair', 'indoor-ac', 'review', 'linework-inspect'})
            for key in ('intake', 'generate', 'local-repair', 'review', 'linework-inspect'):
                self.assertTrue(modes[key]['admitted'], key)
            routes = payload.get('registeredProjectRoutes')
            self.assertIsInstance(routes, list)
            route_hashes = {row['sourceSHA256'] for row in routes}
            self.assertIn('E80934563F1119C19D535A5EC43142FAEA6E978A3F1B161578CADAB846E760CA', route_hashes)
            self.assertIn('B05D9A59014B25297CDAFD2576EE6F794C285BC00ADDBCEF649DA10720833158', route_hashes)
            self.assertFalse(payload['sourceRoute']['matched'])
            self.assertEqual(payload['sourceRoute']['admittedModes'], [])
            guidance = payload.get('effectiveGuidance', '')
            self.assertIn('Invoke-PlanIntake.ps1', guidance)
            self.assertNotIn('PlanNative.arx', guidance)
            self.assertIn('native-wall-height-readback', payload['sourcePlanEngine']['capabilities'])

    def test_source_route_matches_registered_sha_when_routed_runtime_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = root / 'skill'
            routed_runtime = root / 'routed-runtime'
            entry_script = routed_runtime / 'tools/Invoke-PlanDraw.ps1'
            entry_script.parent.mkdir(parents=True, exist_ok=True)
            entry_script.write_text('# routed entry\n', encoding='utf-8')
            source = root / 'source.dwg'
            source.write_bytes(b'routed-source-content')
            source_sha = digest(source)
            _write_json(
                skill_dir / 'assets/local-generation-routes.json',
                {
                    'projects': {
                        source_sha: {
                            'runtime': str(routed_runtime),
                            'entrySHA256': digest(entry_script),
                        }
                    }
                },
            )
            info = runtime_preflight.inspect_project_routes(skill_dir, source)
            self.assertEqual(len(info['routes']), 1)
            sr = info['sourceRoute']
            self.assertTrue(sr['matched'])
            self.assertTrue(sr['runtimeExists'])
            self.assertTrue(sr['entryVerified'])
            self.assertEqual(sr['admittedModes'], [])
            self.assertIn(source_sha + '.json', sr['error'])

    def test_unified_runtime_preflight_checks_host_and_missing_binaries(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = runtime_preflight.main(['--mode', 'generate'])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload['ready'])
        self.assertTrue(payload['runtime']['portableHost'])
        self.assertEqual(payload['runtime']['missing'], [])

        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'empty-skill'
            (fake / 'host/controller').mkdir(parents=True)
            state = runtime_preflight.inspect_runtime(fake, fake)
            self.assertFalse(state['ready'])
            self.assertTrue(any('SourcePlan.dll' in m for m in state['missing']))
            self.assertTrue(any('PlanDrawingReview.dll' in m for m in state['missing']))


class DrawingScopeAccuracyTests(unittest.TestCase):
    def test_native_and_rendered_caption_height_fail_independently(self):
        for prop, effective, reason in ((3.5, 250, 'opening-property-height'), (2.5, 210, 'opening-paper-height')):
            with self.subTest(prop=prop, effective=effective), tempfile.TemporaryDirectory() as tmp:
                row = _sample_window_object('H1', 450.0, height=effective)
                row['openingTextHeight'] = prop
                source, folder = _make_model_folder(Path(tmp), b'drawing', [row])
                result = plan_drawing_scope.assess(folder, {'sourceSHA256': digest(source)}, source)
                self.assertEqual([issue['check'] for issue in result['issues']], [reason])

    def test_roof_with_no_perimeter_expectations_fails_all_four_sides(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, folder = _make_model_folder(Path(tmp), b'roof', [{'handle':'1','type':'AcDbLine','layer':'0'}])
            result = plan_drawing_scope.assess(folder, {"sourceSHA256": digest(source), "layouts":["屋顶平面"]}, source)
            self.assertEqual(result["counts"].get("roof-perimeter-coverage"), 4)

    def test_window_edge_gap_measured_from_frame_not_centreline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            basis_template = _sample_caption_basis('H1', height=250.0)
            # Wall-side frame edge 120 + clear gap 120 + half of glyph 125 = 365.
            orig_ok, folder_ok = _make_model_folder(root / 'ok', b'dwg-ok', [_sample_window_object('H1', 365.0)])
            basis_ok = {
                'sourceSHA256': digest(orig_ok),
                'layers': [],
                'dimensions': [],
                'axes': [],
                'captions': [basis_template],
                'columns': [],
                'roofs': [],
            }
            res_ok = plan_drawing_scope.assess(folder_ok, basis_ok, orig_ok)
            self.assertEqual(res_ok['issues'], [])
            self.assertEqual(res_ok['repairs'], [])

            # Outward drift clearance = 1500mm -> center_y = 1500 + 125 = 1625
            orig_bad, folder_bad = _make_model_folder(root / 'bad', b'dwg-bad', [_sample_window_object('H1', 1625.0)])
            basis_bad = dict(basis_ok, sourceSHA256=digest(orig_bad))
            res_bad = plan_drawing_scope.assess(folder_bad, basis_bad, orig_bad)
            self.assertEqual(res_bad['counts'].get('opening-placement'), 1)
            self.assertEqual(res_bad['repairs'], [['caption', 'H1', 'TDbOpening', 0.0, -1260.0]])

    def test_column_axis_accepts_two_vertex_unclosed_polyline(self):
        col_vertices = [[90.0, 90.0], [110.0, 90.0], [110.0, 110.0], [90.0, 110.0]]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            objects = [
                {
                    'handle': 'COL1',
                    'type': 'TDbColumn',
                    'layer': 'A-COLUMN',
                    'layerACI': 7,
                    'closed': True,
                    'vertices': col_vertices,
                },
                {
                    'handle': 'AX_X',
                    'type': 'AcDbPolyline',
                    'layer': 'A-DOTE',
                    'closed': False,
                    'vertices': [[100.0, 50.0], [100.0, 150.0]],
                },
                {
                    'handle': 'AX_Y',
                    'type': 'AcDbPolyline',
                    'layer': 'A-DOTE',
                    'closed': False,
                    'vertices': [[50.0, 100.0], [150.0, 100.0]],
                },
            ]
            orig, folder = _make_model_folder(root, b'col-dwg', objects)
            basis = {
                'sourceSHA256': digest(orig),
                'layers': [],
                'dimensions': [],
                'axes': [],
                'captions': [],
                'columns': [{'view': '1F', 'handle': 'COL1', 'center': [100.0, 100.0], 'vertices': col_vertices}],
                'roofs': [],
            }
            res = plan_drawing_scope.assess(folder, basis, orig)
            self.assertEqual(res['issues'], [])

    def test_roof_note_accepts_tdbtext_and_acdbmtext(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            objects = [
                {'handle': 'ROOF1', 'type': 'TDbSlopeRoof', 'layer': 'A-ROOF'},
                {'handle': 'T1', 'type': 'TDbText', 'layer': 'A-ROOF-TEXT', 'parts': [{'kind': 'text', 'value': 'i=3%'}]},
                {'handle': 'T2', 'type': 'AcDbMText', 'layer': 'A-ROOF-TEXT', 'parts': [{'kind': 'text', 'value': '不上人屋面'}]},
            ]
            orig, folder = _make_model_folder(root, b'roof-dwg', objects)
            basis = {
                'sourceSHA256': digest(orig),
                'layers': [],
                'dimensions': [],
                'axes': [],
                'captions': [],
                'columns': [],
                'roofs': [{'view': 'RF', 'body': 'ROOF1', 'faces': [], 'notes': ['i=3%', '不上人屋面']}],
            }
            res = plan_drawing_scope.assess(folder, basis, orig)
            self.assertEqual(res['issues'], [])


class JobReviewWallCacheAndLabelTests(unittest.TestCase):
    def test_reusable_wall_readback_accepts_exact_match_and_rejects_stale_or_edited(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            initial = root / 'job/candidate.dwg'
            initial.parent.mkdir(parents=True, exist_ok=True)
            initial.write_bytes(b'final-dwg-bytes')
            edited = root / 'job/repaired.dwg'
            edited.write_bytes(b'repaired-dwg-bytes')
            review_dir = root / 'job/review'
            gen_readback = root / 'job/generation/attempt-01/job/storey-wall-height-readback.json'

            basis = {
                'wallHeights': {
                    'excludedWalls': ['EXCL1'],
                    'floors': [
                        {
                            'component': 'P1',
                            'floor': '1F',
                            'targetMM': 3600.0,
                            'walls': [
                                {'handle': 'W1', 'height': 3600.0, 'nativeLowWall': False},
                                {'handle': 'W2', 'height': 1200.0, 'nativeLowWall': True},
                            ],
                        }
                    ],
                }
            }
            valid_payload = {
                'contract': 'plan.final-wall-heights.v1',
                'savedReopened': True,
                'verified': True,
                'outputSHA256': digest(initial),
                'unresolved': [],
                'expected': {'excludedWalls': ['EXCL1']},
                'walls': [
                    {
                        'panel': 'P1',
                        'floor': '1F',
                        'object': 'W1',
                        'nativeLowWall': False,
                        'actualHeight': 3600.0,
                        'targetHeight': 3600.0,
                        'issue': '',
                        'protectedFields': {'height': 'verified'},
                    },
                    {
                        'panel': 'P1',
                        'floor': '1F',
                        'object': 'W2',
                        'nativeLowWall': True,
                        'actualHeight': 1200.0,
                        'targetHeight': 1200.0,
                        'issue': '',
                        'protectedFields': {'height': 'verified'},
                    },
                ],
            }
            _write_json(gen_readback, valid_payload)

            self.assertEqual(plan_job_review.reusable_wall_readback(initial, basis, review_dir, initial), gen_readback)
            # Edited drawing must not reuse prior wall readback
            self.assertIsNone(plan_job_review.reusable_wall_readback(edited, basis, review_dir, initial))

            # Mismatched height, excludedWalls, or missing wall must be rejected
            bad_height = json.loads(json.dumps(valid_payload))
            bad_height['walls'][0]['actualHeight'] = 3300.0
            self.assertFalse(plan_job_review._matches_expected_walls(bad_height, basis['wallHeights'], digest(initial)))

            bad_excluded = json.loads(json.dumps(valid_payload))
            bad_excluded['expected']['excludedWalls'] = []
            self.assertFalse(plan_job_review._matches_expected_walls(bad_excluded, basis['wallHeights'], digest(initial)))

            missing_wall = json.loads(json.dumps(valid_payload))
            missing_wall['walls'] = missing_wall['walls'][:1]
            self.assertFalse(plan_job_review._matches_expected_walls(missing_wall, basis['wallHeights'], digest(initial)))


class ReviewSessionProtocolTests(unittest.TestCase):
    def test_review_step_publishes_only_after_matching_process_exit_and_retries_only_shutdown_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/'input.dwg'
            source.write_bytes(b'generic dwg input')
            launches = []
            exit_codes = iter((0xC0000005, 0, 0xC0000005, 0xC0000005, 0))

            class FakeHost:
                def __init__(self, workspace, allow_font, receipt_directory):
                    self.nonce = str(len(launches)+1)
                    self.session = root/('review-'+self.nonce)
                    self.session.mkdir()
                    self.pending = receipt_directory
                    launches.append(allow_font)
                    self.identity=dict(nonce=self.nonce, processId=100+len(launches), session=str(self.session))
                    _write_json(self.session/'isolation-host-receipt.json', dict(self.identity,
                                contract='stage1.isolated-host-launch.v1',creationUtc='2026-12-04T12:00:00Z'))

                def __enter__(self):
                    return self

                def execute(self, dwg, stage, **options):
                    stage.mkdir()
                    self.product=stage/'sheet-1.pdf'
                    self.product.write_bytes(self.nonce.encode())
                    _write_json(stage/'result.json',dict(sourceSHA256=digest(dwg),
                                products={self.product.name:digest(self.product)}))

                def __exit__(self, *_):
                    self.assert_still_private()
                    (self.session/'completed.txt').write_text('OK')
                    (self.session/'quit').mkdir()
                    _write_json(self.session/'quit/step.done.json',{'ok':True,'id':'native-quit-'+self.nonce})
                    _write_json(self.session/'isolation-final.json',dict(self.identity,
                                contract='stage1.isolated-host-final.v1',workerExitCode=next(exit_codes),
                                workerExited=True,forcedTermination=False,timedOut=False,inputDesktopChanged=False))
                    drawing_review_host._verify_review_isolation(self.session)
                    drawing_review_host._retain_exit_receipts(self.session,self.pending)
                    if self.nonce=='5':
                        self.product.write_bytes(b'changed after exit')

                def assert_still_private(self):
                    if (root/self.pending.name).exists():
                        raise AssertionError('unaccepted stage was made visible')

            with mock.patch.object(drawing_review_host,'ReviewSession',FakeHost):
                out=root/'plots'
                drawing_review_host.run_review_step(root,source,out,allow_font=True,layouts=['S'])
                self.assertEqual((out/'sheet-1.pdf').read_bytes(),b'2')
                proof=json.loads((out/'owned-step.json').read_text('utf-8-sig'))
                self.assertEqual(proof['shutdownSHA256'],digest(out/'isolation-final.json'))
                self.assertEqual(proof['sourceSHA256'],digest(source))
                self.assertEqual(len(list(root.glob('plots-rejected-*.json'))),1)
                with self.assertRaises(drawing_review_host._ReviewShutdownAccessViolation):
                    drawing_review_host.run_review_step(root,source,root/'read-fail')
                self.assertFalse((root/'read-fail').exists())
                self.assertEqual(len(list(root.glob('read-fail-rejected-*.json'))),2)
                with self.assertRaisesRegex(ValueError,'指纹不符'):
                    drawing_review_host.run_review_step(root,source,root/'altered',font=True)
                self.assertFalse((root/'altered').exists())
                self.assertEqual(launches,[True,True,False,False,True])

    def test_plan_drawing_review_command_methods_have_no_leading_underscore(self):
        cs = (SKILL / 'native/PlanDrawingReview.cs').read_text(encoding='utf-8')
        commands = re.findall(r'\[CommandMethod\("([^"]+)"', cs)
        self.assertTrue(commands)
        self.assertTrue(all(not cmd.startswith('_') for cmd in commands), commands)
        sent = re.findall(r'"(_PLANREVIEW_[^"\\]+)\\n"', cs)
        self.assertEqual(
            set(sent),
            {
                '_PLANREVIEW_SESSION_QUIT',
                '_PLANREVIEW_FONT_BEGIN',
                '_PLANREVIEW_DO_STEP',
                '_PLANREVIEW_FONT_EXEC',
                '_PLANREVIEW_FONT_END',
            },
        )
        command_set = set(commands)
        for target in sent:
            self.assertIn(target[1:], command_set)

    def test_verify_review_isolation_rejects_timeout_foreground_and_supervisor_errors(self):
        base_state = {
            'workerExited': True,
            'workerExitCode': 0,
            'forcedTermination': False,
            'timedOut': False,
            'inputDesktopChanged': False,
            'workerForegroundEvents': 0,
            'workerUserDesktopShowEvents': 0,
            'supervisorErrors': [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean = root / 'clean'
            clean.mkdir()
            (clean / 'completed.txt').write_text('OK', encoding='utf-8')
            _write_json(clean / 'isolation-final.json', base_state)
            drawing_review_host._verify_review_isolation(clean)

            bad_cases = [
                ('timedOut', {**base_state, 'timedOut': True}),
                ('fg', {**base_state, 'workerForegroundEvents': 1}),
                ('show', {**base_state, 'workerUserDesktopShowEvents': 1}),
                ('errors', {**base_state, 'supervisorErrors': ['err']}),
                ('forced', {**base_state, 'forcedTermination': True}),
            ]
            for label, state in bad_cases:
                with self.subTest(case=label):
                    case_dir = root / label
                    case_dir.mkdir()
                    (case_dir / 'completed.txt').write_text('OK', encoding='utf-8')
                    _write_json(case_dir / 'isolation-final.json', state)
                    with self.assertRaises(RuntimeError):
                        drawing_review_host._verify_review_isolation(case_dir)

            no_completed = root / 'no_completed'
            no_completed.mkdir()
            _write_json(no_completed / 'isolation-final.json', base_state)
            with self.assertRaises(RuntimeError):
                drawing_review_host._verify_review_isolation(no_completed)

            with_problem = root / 'problem'
            with_problem.mkdir()
            (with_problem / 'completed.txt').write_text('OK', encoding='utf-8')
            _write_json(with_problem / 'isolation-final.json', base_state)
            (with_problem / 'problem.txt').write_text('native error', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                drawing_review_host._verify_review_isolation(with_problem)

    def test_review_session_dispatches_multiple_steps_over_queue(self):
        class _DummyProc:
            @staticmethod
            def poll():
                return None

        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / 'review-session'
            (session_dir / 'queue').mkdir(parents=True)
            rs = drawing_review_host.ReviewSession.__new__(drawing_review_host.ReviewSession)
            rs.session = session_dir
            rs.skill = SKILL
            rs.font_prompt = 'disabled'
            rs.proc = _DummyProc()
            rs.log = None

            stop_flag = threading.Event()
            seen_ops = []

            def worker_loop():
                while not stop_flag.is_set():
                    step_file = session_dir / 'queue/step.json'
                    if step_file.is_file():
                        active = session_dir / 'queue/step.active.json'
                        step_file.replace(active)
                        payload = json.loads(active.read_text(encoding='utf-8'))
                        seen_ops.append(payload['op'])
                        step_dir = Path(payload['dir'])
                        step_id = 'wrong-id' if payload['op'] == 'bad-id' else payload['id']
                        ok = payload['op'] != 'fail'
                        _write_json(
                            step_dir / 'step.done.json',
                            {'id': step_id, 'ok': ok, 'error': '' if ok else 'simulated failure'},
                        )
                    time.sleep(0.01)

            t = threading.Thread(target=worker_loop, daemon=True)
            t.start()
            try:
                step1 = session_dir / 'step-001'
                step2 = session_dir / 'step-002'
                step_bad_id = session_dir / 'step-003'
                step_fail = session_dir / 'step-004'
                for d in (step1, step2, step_bad_id, step_fail):
                    d.mkdir()
                r1 = rs._dispatch_step('read', step1, timeout_seconds=5)
                r2 = rs._dispatch_step('plot', step2, timeout_seconds=5)
                self.assertTrue(r1['ok'])
                self.assertTrue(r2['ok'])
                self.assertEqual(seen_ops, ['read', 'plot'])
                with self.assertRaises(RuntimeError):
                    rs._dispatch_step('bad-id', step_bad_id, timeout_seconds=5)
                with self.assertRaises(RuntimeError):
                    rs._dispatch_step('fail', step_fail, timeout_seconds=5)
            finally:
                stop_flag.set()
                t.join(timeout=2)


class HostHygieneAndEncodingTests(unittest.TestCase):
    def test_all_non_ascii_powershell_scripts_have_utf8_bom(self):
        scripts = sorted(SKILL.rglob('*.ps1'))
        self.assertTrue(scripts)
        missing = []
        for path in scripts:
            raw = path.read_bytes()
            if any(b >= 0x80 for b in raw) and not raw.startswith(b'\xef\xbb\xbf'):
                missing.append(path.relative_to(SKILL).as_posix())
        self.assertEqual(missing, [], f'Non-ASCII PowerShell scripts missing UTF-8 BOM: {missing}')

    def test_prune_stale_runs_keeps_recent_active_and_reference_dirs(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / 'runs'
            runs.mkdir()

            def mk(name: str, age_seconds: float, *, finished: bool = True) -> Path:
                d = runs / name
                d.mkdir()
                if finished:
                    (d / 'isolation-final.json').write_text('{}', encoding='utf-8')
                (d / 'dummy.txt').write_text('x', encoding='utf-8')
                ts = now - age_seconds
                os.utime(d, (ts, ts))
                return d

            kept_new1 = mk('review-new1', 10)
            kept_new2 = mk('isolated-plan-portable-new2', 20)
            young_excess = mk('review-young-excess', 30)
            active_old = mk('review-active-old', 5000, finished=False)
            excluded_old = mk('isolated-plan-portable-excluded', 5500)
            pruned_review = mk('review-old1', 6000)
            pruned_iso = mk('isolated-plan-portable-old2', 7000)
            ref_dir = mk('chen-reference-keep', 8000)

            deleted = owned_plan_host.prune_stale_runs(
                runs,
                keep=2,
                min_age_seconds=3600,
                exclude=(excluded_old,),
                now=now,
            )
            self.assertEqual(set(deleted), {pruned_review, pruned_iso})
            self.assertFalse(pruned_review.exists())
            self.assertFalse(pruned_iso.exists())
            for survivor in (kept_new1, kept_new2, young_excess, active_old, excluded_old, ref_dir):
                self.assertTrue(survivor.exists(), f'Expected preserved dir missing: {survivor.name}')


class SourcePlanEngineAndIntakeTests(unittest.TestCase):
    def test_source_plan_cs_commands_and_opening_style_normalization(self):
        cs_files = sorted((SKILL / 'native/source_plan').glob('*.cs'))
        self.assertTrue(cs_files)
        commands = set()
        sent = set()
        for p in cs_files:
            txt = p.read_text(encoding='utf-8-sig')
            commands.update(re.findall(r'\[CommandMethod\("([^"]+)"', txt))
            sent.update(re.findall(r'"(_SOURCEPLAN_[^"\\]+)\\n"', txt))
        self.assertTrue(all(not cmd.startswith('_') for cmd in commands), sorted(commands))
        self.assertEqual(
            sent,
            {
                '_SOURCEPLAN_SESSION_QUIT',
                '_SOURCEPLAN_STEP_BEGIN',
                '_SOURCEPLAN_SURVEY_EXEC',
                '_SOURCEPLAN_WRITE_EXEC',
                '_SOURCEPLAN_CAPTIONS_EXEC',
                '_SOURCEPLAN_REPAIR_EXEC',
                '_SOURCEPLAN_STEP_END',
            },
        )
        for target in sent:
            self.assertIn(target[1:], commands)
        for standalone in ('SOURCEPLANSURVEY', 'SOURCEPLANWRITE', 'SOURCEPLANCAPTIONS', 'SOURCEPLANREPAIR'):
            self.assertIn(standalone, commands)

        merged_cs = '\n'.join(p.read_text(encoding='utf-8-sig') for p in cs_files)
        for forbidden in ('DK0820', '湘阴', '杨府', '3450', '2600'):
            self.assertNotIn(forbidden, merged_cs, f'Project-specific literal {forbidden} leaked into native/source_plan')
        for marker in ('CalibratePlottedDimensions', 'CorrectDimensionGlyphs', 'Dimtmove', 'TMultiStair', 'TDbMultiStair', 'VerifyRoomSource', 'CheckBlankSource', 'AddBoundReference', 'RepairPersistedAnnotations'):
            self.assertIn(marker, merged_cs, f'Expected generic engine capability marker missing: {marker}')

        opening_style = (SKILL / 'native/source_plan/NativeOpeningStyle.cs').read_text(encoding='utf-8-sig')
        self.assertIn('(3.0/main)', opening_style.replace(' ', ''))
        self.assertNotIn('3.0/3.5', opening_style)
        survey_cs = (SKILL / 'native/source_plan/SourcePlanSurvey.cs').read_text(encoding='utf-8-sig')
        self.assertIn('"QAFLAGS"', survey_cs)
        self.assertIn('|2', survey_cs.replace(' ', ''))
        session_cs = (SKILL / 'native/source_plan/SourcePlanSession.cs').read_text(encoding='utf-8-sig')
        self.assertIn('Open(Path.Combine(_stepDir, "work.dwg"), false)', session_cs)

    def test_source_plan_session_queue_and_isolation_verification(self):
        import source_plan_host

        base_state = {
            'workerExited': True,
            'workerExitCode': 0,
            'forcedTermination': False,
            'timedOut': False,
            'inputDesktopChanged': False,
            'workerForegroundEvents': 0,
            'workerUserDesktopShowEvents': 0,
            'supervisorErrors': [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean = root / 'clean'
            clean.mkdir()
            (clean / 'done').write_text('OK', encoding='utf-8')
            _write_json(clean / 'isolation-final.json', base_state)
            source_plan_host._verify_source_plan_isolation(clean)

            bad = root / 'bad'
            bad.mkdir()
            (bad / 'done').write_text('OK', encoding='utf-8')
            _write_json(bad / 'isolation-final.json', {**base_state, 'workerForegroundEvents': 1})
            with self.assertRaises(ValueError):
                source_plan_host._verify_source_plan_isolation(bad)

            class _DummyProc:
                @staticmethod
                def poll():
                    return None

            session_dir = root / 'session'
            (session_dir / 'queue').mkdir(parents=True)
            sp = source_plan_host.SourcePlanSession.__new__(source_plan_host.SourcePlanSession)
            sp.session = session_dir
            sp.skill = SKILL
            sp.watcher = 'disabled'
            sp.proc = _DummyProc()
            sp.log = None
            stop_flag = threading.Event()
            ops = []

            def loop():
                while not stop_flag.is_set():
                    q = session_dir / 'queue/step.json'
                    if q.is_file():
                        act = session_dir / 'queue/step.active.json'
                        q.replace(act)
                        payload = json.loads(act.read_text(encoding='utf-8'))
                        ops.append(payload['op'])
                        _write_json(
                            Path(payload['dir']) / 'step.done.json',
                            {'id': payload['id'], 'ok': True, 'error': ''},
                        )
                    time.sleep(0.01)

            t = threading.Thread(target=loop, daemon=True)
            t.start()
            try:
                d1, d2 = session_dir / 's1', session_dir / 's2'
                d1.mkdir()
                d2.mkdir()
                self.assertTrue(sp._dispatch_step('write', d1, timeout_seconds=5)['ok'])
                self.assertTrue(sp._dispatch_step('captions', d2, timeout_seconds=5)['ok'])
                self.assertEqual(ops, ['write', 'captions'])
            finally:
                stop_flag.set()
                t.join(timeout=2)

    def test_intake_parses_list_and_flags_all_opening_conflicts_and_composites(self):
        import plan_source_intake

        sample_c2751 = """
                          DXF名称: TCH_OPENING
                            对象句柄: 7261
                              图层: WINDOW
                            门窗类型: 窗
                            门窗编号: C2751
                              宽度: 2500
                              高度: 1700
        """
        sample_m0924 = """
                          DXF名称: TCH_OPENING
                            对象句柄: 7368
                              图层: DOOR
                            门窗类型: 门
                            门窗编号: M0924
                              宽度: 900
                              高度: 2200
        """
        sample_c2017 = """
                          DXF名称: TCH_OPENING
                            对象句柄: 725E
                              图层: WINDOW
                            门窗类型: 窗
                            门窗编号: C2017
                              宽度: 2000
                              高度: 1800
        """
        sample_m0921_ok = """
                          DXF名称: TCH_OPENING
                            对象句柄: 7369
                              图层: DOOR
                            门窗类型: 门
                            门窗编号: M0921
                              宽度: 900
                              高度: 2100
        """
        sample_comp1 = """
                            对象句柄: A001
                            门窗类型: 门
                            门窗编号: M2828
                              宽度: 1600
                              高度: 2600
        """
        sample_comp2 = """
                            对象句柄: A002
                            门窗类型: 门
                            门窗编号: M2828
                              宽度: 600
                              高度: 2580
        """
        survey = {
            'objects': [
                {'handle': 'W1', 'type': 'TDbWall', 'layer': 'WALL', 'bounds': [[0, 0, 0], [1000, 200, 3000]]},
                {'handle': 'T1', 'type': 'AcDbText', 'layer': 'TEXT', 'geometry': {'value': '一层层高3.9米'}},
                {'handle': 'A001', 'type': 'TDbOpening', 'grips': [[0, 0, 0], [0, 0, 0], [1600, 0, 0]]},
                {'handle': 'A002', 'type': 'TDbOpening', 'grips': [[0, 0, 0], [1600, 0, 0], [2200, 0, 0]]},
            ],
            'stairs': {'ST1': {'rise': '162.5'}},
        }
        summary, md = plan_source_intake.build_intake_report(
            'A' * 64,
            survey,
            [sample_c2751, sample_m0924, sample_c2017, sample_m0921_ok, sample_comp1, sample_comp2],
        )
        self.assertEqual(summary['wallCount'], 1)
        self.assertEqual(summary['elevationSymbolCount'], 0)
        conflict_map = {c['handle']: c for c in summary['openingConflicts']}
        self.assertEqual(conflict_map['7261']['suggestedCode'], 'C2517')
        self.assertEqual(conflict_map['7368']['suggestedCode'], 'M0922')
        self.assertEqual(conflict_map['725E']['suggestedCode'], 'C2018')
        self.assertNotIn('7369', conflict_map)
        self.assertEqual(len(summary['compositeOpeningAdjacencies']), 1)
        self.assertEqual(summary['compositeOpeningAdjacencies'][0]['heightDiffMM'], 20.0)
        self.assertIn('C2517', md)
        self.assertIn('缺失主体楼面标高符号', md)

    def test_generic_source_plan_rule_preflight_and_host_verify(self):
        import plan_runtime_identity
        import rule_action_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'generic-source-plan-dwg')
            src_sha = digest(src)
            plan_json = root / 'plan.json'
            _write_json(
                plan_json,
                {
                    'sourceSHA256': src_sha,
                    'dimensions': [
                        {'key': 'P1/0/1', 'role': 'opening'},
                        {'key': 'P1/0/2', 'role': 'total'},
                    ],
                },
            )
            plan = rule_action_plan.entry_rule_preflight(
                SKILL,
                'generate',
                {
                    'requiredRules': 'D24 D30',
                    'projectAdapterSource': src_sha,
                    'planSpec': str(plan_json),
                    'sourceDimensionWitnesses': {'D24': ['P1/0/1'], 'D30': ['P1/0/1', 'P1/0/2']},
                },
                enforce=True,
            )
            self.assertFalse(plan['writeBlocked'])

            # Sibling actions.json belonging to another archived release must not block generic -PlanSpec
            sibling_actions = _write_json(
                root / 'actions.json',
                {'sourceSHA256': src_sha, 'writerSHA256': '0' * 64, 'actions': {}},
            )
            plan2 = rule_action_plan.entry_rule_preflight(
                SKILL,
                'generate',
                {
                    'requiredRules': 'D24 D30',
                    'projectAdapterSource': src_sha,
                    'planSpec': str(plan_json),
                    'sourceDimensionWitnesses': {'D24': ['P1/0/1'], 'D30': ['P1/0/1', 'P1/0/2']},
                },
                enforce=True,
            )
            self.assertFalse(plan2['writeBlocked'])
            with self.assertRaises(ValueError):
                rule_action_plan.entry_rule_preflight(
                    SKILL,
                    'generate',
                    {
                        'requiredRules': 'D24 D30',
                        'projectAdapterSource': src_sha,
                        'planSpec': str(plan_json),
                        'actionsProof': str(sibling_actions),
                        'sourceDimensionWitnesses': {'D24': ['P1/0/1'], 'D30': ['P1/0/1', 'P1/0/2']},
                    },
                    enforce=True,
                )

            work = root / 'work'
            job = work / 'writer'
            job.mkdir(parents=True)
            sp_dll_sha = digest(SKILL / 'tools/SourcePlan.dll')
            sp_lvl_sha = digest(SKILL / 'tools/SourcePlanLevel.arx')
            lock_path = root / 'lock.json'
            files = plan_runtime_identity.release_files(SKILL)
            cad = root / 'cad/acad.exe'
            template = root / 'cad/template.dwt'
            kernel = root / 'tianzheng/sys23x64/tch_kernal.arx'
            font = root / 'fonts/simplex.shx'
            for resource in (cad, template, kernel, kernel.parent.parent / 'SYS/linetype.dbf', font):
                resource.parent.mkdir(parents=True, exist_ok=True)
                resource.write_bytes(resource.name.encode('ascii'))
            machine = _write_json(root / 'machine.json', {
                'acadPath': str(cad), 'template': str(template), 'supportComponent': str(kernel),
                'fonts': {'simplex.shx': str(font)},
            })
            _write_json(
                lock_path,
                {
                    'version': 1,
                    'source': str(src),
                    'sourceSHA256': src_sha,
                    'mode': 'generate',
                    'selected': str(SKILL),
                    'entry': str(SKILL),
                    'files': files,
                    'machine': str(machine),
                    'machineSHA256': digest(machine),
                    'host': plan_runtime_identity.host_resources(machine),
                    'inputs': {},
                    'entryFiles': {},
                    'started': time.time() - 5.0,
                },
            )
            _write_json(
                job / 'receipt.json',
                {
                    'sourceSHA256': src_sha,
                    'workerSHA256': sp_dll_sha,
                    'levelWorkerSHA256': sp_lvl_sha,
                    'mode': 'write',
                },
            )
            plan_runtime_identity.verify_generation_hosts(lock_path, work)
            self.assertTrue((root / 'native-loads.json').is_file())

            # Tampered workerSHA256 must fail
            _write_json(
                job / 'receipt.json',
                {
                    'sourceSHA256': src_sha,
                    'workerSHA256': '0' * 64,
                    'levelWorkerSHA256': sp_lvl_sha,
                    'mode': 'write',
                },
            )
            with self.assertRaises(ValueError):
                plan_runtime_identity.verify_generation_hosts(lock_path, work)

    def test_source_plan_session_supports_repair_and_caption_batching(self):
        import source_plan_host

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session_dir = root / 'session'
            (session_dir / 'queue').mkdir(parents=True)

            class _DummyProc:
                @staticmethod
                def poll():
                    return None

            sp = source_plan_host.SourcePlanSession.__new__(source_plan_host.SourcePlanSession)
            sp.session = session_dir
            sp.skill = SKILL
            sp.watcher = 'disabled'
            sp.proc = _DummyProc()
            sp.log = None
            sp.dll_module = SKILL / 'tools/SourcePlan.dll'
            sp.level_module = SKILL / 'tools/SourcePlanLevel.arx'

            stop_flag = threading.Event()
            ops = []

            def loop():
                while not stop_flag.is_set():
                    q = session_dir / 'queue/step.json'
                    if q.is_file():
                        act = session_dir / 'queue/step.active.json'
                        q.replace(act)
                        payload = json.loads(act.read_text(encoding='utf-8'))
                        ops.append(payload['op'])
                        _write_json(
                            Path(payload['dir']) / 'step.done.json',
                            {'id': payload['id'], 'ok': True, 'error': ''},
                        )
                    time.sleep(0.01)

            t = threading.Thread(target=loop, daemon=True)
            t.start()
            try:
                d_rep = session_dir / 's-repair'
                d_rep.mkdir()
                self.assertTrue(sp._dispatch_step('repair', d_rep, timeout_seconds=5)['ok'])
                self.assertEqual(ops, ['repair'])
            finally:
                stop_flag.set()
                t.join(timeout=2)

            src = root / 'candidate-in.dwg'
            src.write_bytes(b'init-dwg')
            captions = [
                {'handle': f'H{i:02d}', 'number': f'M09{i:02d}', 'kind': 'opening' if i == 20 else 'door', 'newNumber': True}
                for i in range(1, 22)
            ]
            plan_path = _write_json(root / 'plan.json', {'sourceSHA256': digest(src), 'captions': captions})
            batch_sizes = []

            def fake_execute_one(op, batch_src, batch_out, extra=()):
                self.assertEqual(op, 'captions')
                batch_out = Path(batch_out)
                batch_out.mkdir(parents=True, exist_ok=True)
                spec = next(Path(i[0]) for i in extra if isinstance(i, tuple) and i[1] == 'plan.json')
                rows = json.loads(spec.read_text(encoding='utf-8'))['captions']
                batch_sizes.append(len(rows))
                cand = batch_out / 'candidate.dwg'
                cand.write_bytes(f'dwg-batch-{len(batch_sizes)}'.encode())
                (batch_out / 'module-readback.sha256').write_text(digest(sp.dll_module), encoding='utf-8')
                (batch_out / 'session.txt').write_text(str(sp.session), encoding='utf-8')
                renumbered = {r['handle']: ('' if r['handle'] == 'H20' else r['number']) for r in rows}
                refs = {r['handle']: f'REF_{r["handle"]}' for r in rows if r['handle'] == 'H20'}
                _write_json(batch_out / 'renumbered.json', renumbered)
                _write_json(batch_out / 'caption-references.json', refs)
                return _write_json(
                    batch_out / 'receipt.json',
                    {'sourceSHA256': digest(batch_src), 'session': str(sp.session),
                     'workerSHA256': digest(sp.dll_module), 'levelWorkerSHA256': digest(sp.level_module),
                     'products': {'candidate.dwg': digest(cand)}},
                )

            with mock.patch.object(sp, '_execute_one', side_effect=fake_execute_one):
                receipt_path = sp.execute('captions', src, root / 'captions-out', extra=[(plan_path, 'plan.json')])

            self.assertEqual(batch_sizes, [17, 4])
            merged = json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(len(merged['batches']), 2)
            merged_nums = json.loads((root / 'captions-out/renumbered.json').read_text(encoding='utf-8'))
            self.assertEqual(len(merged_nums), 21)
            self.assertEqual(merged_nums['H20'], '')
            merged_refs = json.loads((root / 'captions-out/caption-references.json').read_text(encoding='utf-8'))
            self.assertEqual(merged_refs, {'H20': 'REF_H20'})

    def test_short_dimension_pre_avoidance(self):
        import source_bound_draw

        def chain_pts(lengths):
            pts = [[0.0, 0.0]]
            x = 0.0
            for seg in lengths:
                x += seg
                pts.append([x, 0.0])
            return pts

        self.assertEqual(source_bound_draw.suggest_short_dimension_opposite_text(chain_pts([4000, 130, 4370, 4570, 130, 4000])), [1, 4])
        self.assertEqual(source_bound_draw.suggest_short_dimension_opposite_text(chain_pts([500, 3500, 500])), [0, 2])
        self.assertEqual(source_bound_draw.suggest_short_dimension_opposite_text(chain_pts([130, 500, 3500])), [0])
        self.assertEqual(source_bound_draw.suggest_short_dimension_opposite_text(chain_pts([500, 130, 3500])), [1])
        self.assertEqual(source_bound_draw.suggest_short_dimension_opposite_text(chain_pts([17440])), [])

        dims = [
            {'key': 'auto-chain', 'points': chain_pts([500, 3500, 500]), 'offset': -1500},
            {'key': 'explicit-empty', 'points': chain_pts([500, 3500, 500]), 'oppositeText': []},
        ]
        updated, log = source_bound_draw.apply_short_dimension_avoidance(dims, threshold_mm=600.0)
        self.assertEqual(updated[0]['oppositeText'], [0, 2])
        self.assertEqual(updated[1]['oppositeText'], [])
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]['key'], 'auto-chain')

    def test_intake_emits_plan_draft_and_review_basis_draft(self):
        import plan_source_intake

        blank_hole = """
                          DXF名称: TCH_OPENING
                            对象句柄: 8A01
                              图层: OPENING
                            门窗类型: 洞
                            门窗编号:
                              宽度: 800
                              高度: 2000
        """
        door_ok = """
                          DXF名称: TCH_OPENING
                            对象句柄: 8A02
                              图层: DOOR
                            门窗类型: 门
                            门窗编号: M0921
                              宽度: 900
                              高度: 2100
        """
        survey = {
            'objects': [
                {'handle': 'W1', 'type': 'TDbWall', 'layer': 'WALL', 'bounds': [[0, 0, 0], [1000, 200, 3600]]},
                {'handle': 'R1', 'type': 'AcDbMText', 'layer': 'TEXT', 'geometry': {'value': '茶室'}, 'bounds': [[100, 100, 0], [500, 300, 0]]},
                {'handle': 'C1', 'type': 'TDbColumn', 'layer': 'COL', 'geometry': {'vertices': [[0, 0, 0], [500, 0, 0], [500, 500, 0], [0, 500, 0]]}},
                {'handle': '8A01', 'type': 'TDbOpening', 'grips': [[0, 0, 0], [0, 0, 0], [800, 0, 0]]},
                {'handle': '8A02', 'type': 'TDbOpening', 'grips': [[0, 0, 0], [2000, 0, 0], [2900, 0, 0]]},
                {'handle': 'ST2', 'type': 'TDbMultiStair', 'layer': 'STAIR', 'bounds': [[0, 0, 0], [3000, 2500, 3600]]},
            ],
            'stairs': {'ST2': {'5030': '25'}},
        }
        sha = 'B' * 64
        summary, md = plan_source_intake.build_intake_report(sha, survey, [blank_hole, door_ok])
        self.assertEqual(summary['blankOpeningCount'], 1)
        self.assertEqual(summary['multiStairCount'], 1)
        self.assertEqual(summary['stairCount'], 1)
        self.assertIn('空白原编号', md)

        draft = plan_source_intake.build_plan_draft(sha, survey, summary, skill_root=SKILL)
        self.assertEqual(draft['sourceSHA256'], sha)
        self.assertTrue(draft['autoShortDimensionAvoidance'])
        self.assertEqual(draft['donors'], {'1': '359', '4': '375', '5': '8C0', '8': '364', '12': '357'})
        self.assertEqual(draft['walls'], [{'height': 3600.0, 'handles': ['W1']}])
        layer_names = [row['name'] for row in draft['layerSpecs']]
        self.assertIn('A-WALL', layer_names)
        self.assertIn('A-楼梯', layer_names)
        self.assertEqual(len(layer_names), len(set(layer_names)))
        caps = {c['handle']: c for c in draft['captions']}
        self.assertEqual(caps['8A01']['kind'], 'opening')
        self.assertEqual(caps['8A01']['number'], 'DK0820')
        self.assertTrue(caps['8A01']['newNumber'])
        self.assertFalse(caps['8A02']['newNumber'])
        self.assertEqual(draft['_draftHints']['roomCandidates'][0]['text'], '茶室')
        self.assertEqual(draft['_draftHints']['stairCandidates'][0]['type'], 'TDbMultiStair')

        basis_draft = plan_source_intake.build_review_basis_draft(sha, survey, summary, draft)
        self.assertEqual(basis_draft['sourceSHA256'], sha)
        self.assertEqual(len(basis_draft['captions']), 2)
        self.assertEqual(basis_draft['columns'][0]['center'], [250.0, 250.0])

    def test_local_repair_orchestration_without_wall_readback(self):
        import plan_local_repair

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'source.dwg'
            src.write_bytes(b'src-dwg')
            in_dwg = root / 'candidate-v1.dwg'
            in_dwg.write_bytes(b'in-dwg')
            out_dwg = root / 'candidate-v2.dwg'
            work_dir = root / 'work'
            spec = _write_json(
                root / 'project-repair.json',
                {
                    'originalSHA256': digest(src),
                    'inputSHA256': digest(in_dwg),
                    'rooms': [{'handle': 'R1', 'name': '茶室', 'from': [0.0, 0.0], 'to': [100.0, 0.0]}],
                },
            )
            basis = _write_json(
                root / 'review-basis.json',
                {
                    'sourceSHA256': digest(src),
                    'layouts': ['一层平面'],
                    'layers': [],
                    'dimensions': [],
                    'axes': [],
                    'captions': [],
                    'columns': [],
                    'roofs': [],
                },
            )

            class FakeSourcePlan:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def execute(self, op, source_path, out_dir, extra=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    cand = out_dir / 'candidate.dwg'
                    cand.write_bytes(b'repaired-dwg')
                    _write_json(out_dir / 'repair-summary.json', {'rooms': 1})
                    _write_json(out_dir / 'receipt.json', {'sourceSHA256': digest(source_path), 'products': {'candidate.dwg': digest(cand)}})
                    return out_dir / 'receipt.json'

            class FakeReviewSession:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def execute(self, dwg_path, out_dir, layouts=()):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    if layouts:
                        p = out_dir / 'sheet-1.pdf'
                        doc = pdf.open()
                        page = doc.new_page()
                        page.draw_line((10, 10), (100, 100))
                        doc.save(p)
                        doc.close()
                        model = out_dir / 'model.jsonl'
                        model.write_text('', encoding='utf-8-sig')
                        viewports = out_dir / 'viewports.json'
                        _write_json(viewports, {name: [] for name in layouts})
                        _write_json(out_dir / 'result.json', {'sourceSHA256': digest(dwg_path), 'layouts': list(layouts),
                                    'products': {f.name: digest(f) for f in (p, model, viewports)}})
                    else:
                        model = out_dir / 'model.jsonl'
                        model.write_text('', encoding='utf-8-sig')
                        _write_json(out_dir / 'result.json', {'sourceSHA256': digest(dwg_path), 'products': {'model.jsonl': digest(model)}})

            with mock.patch.object(plan_local_repair, 'SourcePlanSession', FakeSourcePlan), \
                 mock.patch('drawing_review_host.ReviewSession', FakeReviewSession):
                report = plan_local_repair.local_repair(
                    src,
                    in_dwg,
                    spec,
                    out_dwg,
                    work_dir,
                    workspace=SKILL,
                    basis_path=basis,
                    plot_check=True,
                )

            self.assertTrue(out_dwg.is_file())
            self.assertEqual(report['outputSHA256'], digest(out_dwg))
            self.assertTrue(report['plotCheck']['verified'])
            self.assertTrue(report['plotCheck']['wallHeightReadbackSkipped'])
            self.assertTrue(Path(report['plotCheck']['pdf']).is_file())
            with self.assertRaises(ValueError):
                plan_local_repair.local_repair(src, in_dwg, spec, in_dwg, work_dir, workspace=SKILL)

    def test_intake_excludes_stairs_and_flags_nonstandard_risks(self):
        import plan_source_intake

        stair_list = """
                          DXF名称: TCH_RECTSTAIR
                            对象句柄: 5A01
                              图层: A-STAIR
                            楼梯高: 3600
                            踏步高: 150
        """
        multi_stair_list = """
                            对象句柄: 5A02
                            楼梯高: 3600
                            踏步高: 144
        """
        blank_window_list = """
                          DXF名称: TCH_OPENING
                            对象句柄: 8B01
                              图层: A-WINDOW
                            门窗类型: 窗
                            门窗编号:
                              宽度: 1500
                              高度: 1500
        """
        self.assertIsNone(plan_source_intake.parse_list_opening(stair_list))
        self.assertIsNone(plan_source_intake.parse_list_opening(multi_stair_list))
        parsed_win = plan_source_intake.parse_list_opening(blank_window_list)
        self.assertEqual(parsed_win['handle'], '8B01')
        self.assertEqual(parsed_win['code'], '')

        survey = {
            'objects': [
                {'handle': 'WALL1', 'type': 'TDbWall', 'layer': 'WALL', 'bounds': [[0.0, 0.0, 0.0], [2000.0, 200.0, 3300.0]]},
                {'handle': 'WALL2', 'type': 'TDbWall', 'layer': 'WALL', 'bounds': [[2900.0, 0.0, 0.0], [5000.0, 200.0, 3300.0]]},
                {'handle': 'DOOR2D', 'type': 'AcDbBlockReference', 'layer': '0', 'aci': 256, 'blockName': 'D900',
                 'bounds': [[2000.0, 0.0, 0.0], [2900.0, 900.0, 0.0]]},
                {'handle': 'FURN1', 'type': 'AcDbBlockReference', 'layer': '0', 'aci': 256, 'blockName': 'SOFA_SET',
                 'bounds': [[600.0, 1200.0, 0.0], [2400.0, 2200.0, 0.0]]},
                {'handle': 'STEP250', 'type': 'AcDbLine', 'layer': '0', 'aci': 250,
                 'bounds': [[0.0, -500.0, 0.0], [1000.0, -500.0, 0.0]]},
                {'handle': 'COLPL', 'type': 'AcDbPolyline', 'layer': '0', 'aci': 4, 'closed': True,
                 'vertices': [[0.0, 0.0], [700.0, 0.0], [700.0, 700.0], [0.0, 700.0]]},
                {'handle': 'DYNRM', 'type': 'AcDbBlockReference', 'layer': 'W-文字', 'aci': 256,
                 'blockName': '*U1', 'isDynamicBlock': True,
                 'bounds': [[1000.0, 1000.0, 0.0], [1800.0, 1400.0, 0.0]],
                 'geometry': {
                     'dynamicProperties': {'可见性1': '主卧室'},
                     'children': [{'value': '主 卧 室'}, {'value': '客厅'}],
                 }},
                {'handle': '8B01', 'type': 'TDbOpening', 'layer': 'A-WINDOW', 'grips': [[0, 0, 0], [500, 0, 0], [2000, 0, 0]]},
            ],
            'stairs': {'5A01': {'5113': '3600'}},
        }
        sha = 'C' * 64
        summary, md = plan_source_intake.build_intake_report(sha, survey, [stair_list, multi_stair_list, blank_window_list])
        self.assertEqual(summary['blankOpeningCount'], 1)
        self.assertEqual(summary['layer0Override250Handles'], ['STEP250'])
        self.assertIn('FURN1', [r['handle'] for r in summary['furnitureBlockCandidates']])
        self.assertEqual([c['handle'] for c in summary['columnOutlineCandidates']], ['COLPL'])
        self.assertEqual([d['handle'] for d in summary['wallGapDoorCandidates']], ['DOOR2D'])
        self.assertIn('四、原图 0 层残留', md)

        draft = plan_source_intake.build_plan_draft(sha, survey, summary, skill_root=SKILL)
        self.assertEqual(draft['columnReplacements'], [])
        self.assertEqual(draft['_draftHints']['roomCandidates'][0]['text'], '主卧室')
        self.assertTrue(draft['_draftHints']['roomCandidates'][0]['isDynamicBlock'])

        basis_draft = plan_source_intake.build_review_basis_draft(sha, survey, summary, draft)
        self.assertTrue(basis_draft['requireZeroLayerAccounting'])
        self.assertEqual(basis_draft['allowedLayer0Handles'], [])
        self.assertEqual(basis_draft['allowedColumnNonNativeHandles'], [])

    def test_scope_blocks_non_native_columns_layer0_residuals_and_opening_style(self):
        col_verts = [[0.0, 0.0], [700.0, 0.0], [700.0, 700.0], [0.0, 700.0]]
        ax_x = {'handle': 'AX1', 'type': 'AcDbLine', 'layer': 'A-DOTE', 'closed': False, 'vertices': [[350.0, -50.0], [350.0, 750.0]]}
        ax_y = {'handle': 'AX2', 'type': 'AcDbLine', 'layer': 'A-DOTE', 'closed': False, 'vertices': [[-50.0, 350.0], [750.0, 350.0]]}
        col_basis = [{'view': '1F', 'handle': 'OLD_COL', 'center': [350.0, 350.0], 'vertices': col_verts}]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Fail on polyline on A-COLUMN, ACI 250 on layer 0, unaccounted layer 0, and mutated openingTextStyle/Layer
            bad_win = _sample_window_object('W1', 390.0)
            bad_win['openingTextHeight'] = 3.0
            bad_win['openingScale'] = 100.0
            bad_win['openingLabel'] = 'C1515'
            bad_win['openingTextStyle'] = '$21$_TCH_WINDOW'
            bad_win['openingTextLayer'] = 'WINDOW_TEXT'
            bad_objects = [
                {'handle': 'OLD_COL', 'type': 'AcDbPolyline', 'layer': 'A-COLUMN', 'closed': True, 'vertices': col_verts},
                {'handle': 'L250', 'type': 'AcDbLine', 'layer': '0', 'aci': 250},
                {'handle': 'L7', 'type': 'AcDbLine', 'layer': '0', 'aci': 7},
                bad_win,
                ax_x,
                ax_y,
            ]
            orig_bad, folder_bad = _make_model_folder(root / 'bad', b'bad-scope', bad_objects)
            res_bad = plan_drawing_scope.assess(
                folder_bad,
                {'sourceSHA256': digest(orig_bad), 'columns': col_basis, 'requireZeroLayerAccounting': True},
                orig_bad,
            )
            for key in ('column-native-type', 'column-non-native-entity', 'layer-0-override-residual',
                        'layer-0-unaccounted', 'opening-property-style', 'opening-property-layer'):
                self.assertEqual(res_bad['counts'].get(key), 1, f'Expected failure {key} in {res_bad["counts"]}')

            # 2. Pass when OLD_COL was replaced by TDbColumn (matched via bounds) and allowedLayer0Handles covers frame
            good_win = _sample_window_object('W1', 365.0)
            good_win['openingTextHeight'] = 2.5
            good_win['openingScale'] = 100.0
            good_win['openingLabel'] = 'C1515'
            good_win['openingTextStyle'] = '_TCH_WINDOW'
            good_win['openingTextLayer'] = 'A-WINDOW-TEXT'
            good_objects = [
                {'handle': 'NEW_COL', 'type': 'TDbColumn', 'layer': 'A-COLUMN', 'layerACI': 4,
                 'bounds': [[0.0, 0.0], [700.0, 700.0]]},
                {'handle': 'KEPT0', 'type': 'AcDbLine', 'layer': '0', 'aci': 7},
                good_win,
                ax_x,
                ax_y,
            ]
            orig_ok, folder_ok = _make_model_folder(root / 'ok', b'ok-scope', good_objects)
            res_ok = plan_drawing_scope.assess(
                folder_ok,
                {
                    'sourceSHA256': digest(orig_ok),
                    'columns': col_basis,
                    'requireZeroLayerAccounting': True,
                    'allowedLayer0Handles': ['KEPT0'],
                },
                orig_ok,
            )
            self.assertEqual(res_ok['issues'], [])
            self.assertEqual(res_ok['modelAudit']['nativeColumnCount'], 1)
            self.assertEqual(res_ok['modelAudit']['nonNativeColumnLayerCount'], 0)

    def test_csharp_and_powershell_hardening_invariants(self):
        props_cs = (SKILL / 'native/PlanTextProperties.cs').read_text(encoding='utf-8-sig')
        self.assertIn('SetCaptionStyleAndLayer', props_cs)
        repair_cs = (SKILL / 'native/source_plan/NativeLocalRepair.cs').read_text(encoding='utf-8-sig')
        self.assertIn('ReplaceColumns', repair_cs)
        self.assertIn('DynamicBlockReferencePropertyCollection', repair_cs)
        for ps1 in sorted((SKILL / 'tools').glob('*.ps1')):
            txt = ps1.read_text(encoding='utf-8-sig')
            self.assertNotIn('Get-FileHash', txt, f'{ps1.name} must not depend on Get-FileHash cmdlet loading')
        for name in (
            'Install-PlanDraw.ps1',
            'Invoke-PlanReview.ps1',
            'Invoke-PlanLocalRepair.ps1',
            'Invoke-PlanRelease.ps1',
            'Invoke-PlanDraw.ps1',
            'Invoke-PlanIndoorAC.ps1',
            'Build-StoreyStair.ps1',
        ):
            txt = (SKILL / 'tools' / name).read_text(encoding='utf-8-sig')
            self.assertIn('Get-PlanFileSha256', txt, f'{name} must use Get-PlanFileSha256')

    def test_runtime_preflight_reports_source_plan_engine(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = runtime_preflight.main(['--list-modes'])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload['engine'], 'SourcePlan')
        self.assertTrue(payload['sourcePlanEngine']['available'])
        self.assertTrue(payload['drawingReviewSHA256'])
        self.assertEqual(payload['sourcePlanEngine']['localRepairEntry'], 'tools/Invoke-PlanLocalRepair.ps1')
        self.assertEqual(payload['sourcePlanEngine']['reviewEntry'], 'tools/Invoke-PlanReview.ps1')
        caps = payload['sourcePlanEngine']['capabilities']
        for cap in (
            'in-place-local-repair',
            'opening-style-normalization',
            'native-column-replacement',
            'dynamic-block-rooms',
            'full-model-residual-gate',
            'native-wall-height-readback',
        ):
            self.assertIn(cap, caps)
        self.assertIn('Invoke-PlanIntake.ps1', payload['effectiveGuidance'])


class WallHeightPipelineAndConsolidationTests(unittest.TestCase):
    @staticmethod
    def _sample_wall_row(
        handle: str,
        start: list[float],
        end: list[float],
        *,
        height: float = 3300.0,
        extent_height: float = 0.0,
        base: float = 0.0,
        left: float | None = 120.0,
        right: float | None = 120.0,
        usage: str = '外墙',
        en_usage: str = '外墙',
        grips: list[list[float]] | None = None,
        wall_endpoints: bool = True,
    ) -> dict:
        x0, x1 = min(start[0], end[0]) - 120.0, max(start[0], end[0]) + 120.0
        y0, y1 = min(start[1], end[1]) - 120.0, max(start[1], end[1]) + 120.0
        row = {
            'handle': handle,
            'type': 'TDbWall',
            'layer': 'A-WALL',
            'layerACI': 4,
            'bounds': [[x0, y0], [x1, y1]],
            'grips': grips if grips is not None else [start, end],
            'wallHeight': height,
            'wallBase': base,
            'wallUsage': usage,
            'wallEnUsage': en_usage,
            'wallExtentZ': [0.0, extent_height],
            'wallExtentHeight': extent_height,
        }
        if wall_endpoints:
            row['wallStart'] = start
            row['wallEnd'] = end
        if left is not None:
            row['wallLeft'] = left
        if right is not None:
            row['wallRight'] = right
        return row

    def test_reconcile_wall_heights_passes_with_low_wall_bounds_fallback_and_degenerate_point(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwg = root / 'final.dwg'
            dwg.write_bytes(b'final-dwg-bytes')
            # W1: 2D plan view (wallExtentHeight == 0.0), COM LeftWidth/RightWidth present
            w1 = self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], height=3300.0, extent_height=0.0)
            # W2: native low wall (wallUsage=='矮墙', even when wallEnUsage=='外墙'), missing COM left/right -> bounds fallback, reversed grips
            w2 = self._sample_wall_row(
                'W2', [0.0, 3000.0], [2000.0, 3000.0],
                height=1200.0, left=None, right=None, usage='矮墙', en_usage='外墙',
                grips=[[2000.0, 3000.0], [0.0, 3000.0]], wall_endpoints=False,
            )
            # W3: degenerate zero-length point wall -> midpoint of bounds fallback
            w3 = {
                'handle': 'W3',
                'type': 'TDbWall',
                'layer': 'A-WALL',
                'bounds': [[4900.0, 900.0], [5100.0, 1100.0]],
                'grips': [[5000.0, 1000.0], [5000.0, 1000.0]],
                'wallHeight': 3300.0,
                'wallBase': 0.0,
                'wallLeft': 100.0,
                'wallRight': 100.0,
                'wallUsage': '内墙',
                'wallExtentZ': [0.0, 3300.0],
                'wallExtentHeight': 3300.0,
            }
            # W_ROOF: excluded roof wall
            w_roof = self._sample_wall_row('W_ROOF', [0.0, 9000.0], [3000.0, 9000.0], height=600.0)

            capture = root / 'capture'
            capture.mkdir()
            model = capture / 'model.jsonl'
            model.write_text(
                '\n'.join(json.dumps(r, ensure_ascii=False) for r in (w1, w2, w3, w_roof)) + '\n',
                encoding='utf-8-sig',
            )
            write_new(
                capture / 'result.json',
                {'sourceSHA256': digest(dwg), 'products': {'model.jsonl': digest(model)}},
            )
            expected = {
                'floors': [
                    {
                        'component': 1,
                        'floor': 1,
                        'targetMM': 3300.0,
                        'walls': [
                            {
                                'handle': 'W1', 'height': 3300.0, 'base': 0.0, 'left': 120.0, 'right': 120.0,
                                'start': [0.0, 0.0], 'end': [4000.0, 0.0],
                                'nativeLowWall': False, 'heightOnlyDegenerate': False,
                            },
                            {
                                'handle': 'W2', 'height': 1200.0, 'base': 0.0, 'left': 120.0, 'right': 120.0,
                                'start': [0.0, 3000.0], 'end': [2000.0, 3000.0],
                                'nativeLowWall': True, 'heightOnlyDegenerate': False,
                            },
                            {
                                'handle': 'W3', 'height': 3300.0, 'base': 0.0, 'left': 100.0, 'right': 100.0,
                                'start': [5000.0, 1000.0], 'end': [5000.0, 1000.0],
                                'nativeLowWall': False, 'heightOnlyDegenerate': True,
                            },
                        ],
                    }
                ],
                'excludedWalls': [{'handle': 'W_ROOF', 'role': 'roof', 'reason': '屋面构架墙'}],
            }
            proof = wall_height_pipeline.reconcile_wall_heights_from_model(
                capture, dwg, expected, root / 'walls', source_sha='SRC123',
            )
            self.assertTrue(proof['verified'], proof['unresolved'])
            self.assertEqual(proof['reader'], 'PlanDrawingReview.dll')
            self.assertTrue(plan_job_review._matches_expected_walls(proof, expected, digest(dwg)))

    def test_reconcile_wall_heights_rejects_drifts_conflicts_extra_walls_and_tampered_sha(self):
        base_expected = {
            'floors': [
                {
                    'component': 1,
                    'floor': 1,
                    'targetMM': 3300.0,
                    'walls': [
                        {
                            'handle': 'W1', 'height': 3300.0, 'base': 0.0, 'left': 120.0, 'right': 120.0,
                            'start': [0.0, 0.0], 'end': [4000.0, 0.0], 'nativeLowWall': False,
                        }
                    ],
                }
            ],
            'excludedWalls': [],
        }

        def run_case(rows, tamper_sha=False):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                dwg = root / 'd.dwg'
                dwg.write_bytes(b'dwg')
                cap = root / 'cap'
                cap.mkdir()
                m = cap / 'model.jsonl'
                m.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8-sig')
                write_new(cap / 'result.json', {'sourceSHA256': digest(dwg), 'products': {'model.jsonl': '0' * 64 if tamper_sha else digest(m)}})
                return wall_height_pipeline.reconcile_wall_heights_from_model(cap, dwg, base_expected, root / 'out')

        with self.assertRaises(ValueError):
            run_case([self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0])], tamper_sha=True)

        bad_cases = [
            ('height_drift', [self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], height=3000.0)]),
            ('base_drift', [self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], base=150.0)]),
            ('thickness_drift', [self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], left=100.0)]),
            ('usage_flip', [self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], usage='矮墙')]),
            ('3d_extent_conflict', [self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], height=3300.0, extent_height=3000.0)]),
            ('extra_wall', [
                self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0]),
                self._sample_wall_row('W_EXTRA', [0.0, 5000.0], [2000.0, 5000.0]),
            ]),
        ]
        for label, rows in bad_cases:
            with self.subTest(case=label):
                proof = run_case(rows)
                self.assertFalse(proof['verified'])
                self.assertTrue(proof['unresolved'])

    def test_plan_job_review_final_verifies_walls_without_plan_native_arx(self):
        self.enterContext(mock.patch('p0_review.locate_survey', return_value=Path('mock-survey.json')))
        self.enterContext(mock.patch('p0_review.report', return_value={'verified': True, 'issues': []}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src.dwg'
            src.write_bytes(b'src')
            cand = root / 'candidate.dwg'
            cand.write_bytes(b'cand')
            wall_row = self._sample_wall_row('W1', [0.0, 0.0], [4000.0, 0.0], height=3300.0)
            basis = {
                'sourceSHA256': digest(src),
                'layouts': ['一层平面'],
                'allowLegacyNoConstructionDepth': True,
                'layers': [{'handle': 'W1', 'type': 'TDbWall', 'layer': 'A-WALL', 'aci': 4}],
                'dimensions': [],
                'axes': [],
                'captions': [],
                'columns': [],
                'roofs': [],
                'wallHeights': {
                    'floors': [
                        {
                            'component': 1, 'floor': 1, 'targetMM': 3300.0,
                            'walls': [
                                {
                                    'handle': 'W1', 'height': 3300.0, 'base': 0.0,
                                    'left': 120.0, 'right': 120.0,
                                    'start': [0.0, 0.0], 'end': [4000.0, 0.0],
                                    'nativeLowWall': False, 'heightOnlyDegenerate': False,
                                }
                            ],
                        }
                    ],
                    'excludedWalls': [],
                },
            }
            basis_path = _write_json(root / 'basis.json', basis)

            class FakeReviewSession:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def execute(self, dwg_path, out_dir, layouts=(), **kwargs):
                    out_dir = Path(out_dir)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    model = out_dir / 'model.jsonl'
                    model.write_text(json.dumps(wall_row, ensure_ascii=False) + '\n', encoding='utf-8-sig')
                    layouts_f = out_dir / 'layouts.json'
                    _write_json(layouts_f, ['一层平面'])
                    products = {'model.jsonl': digest(model), 'layouts.json': digest(layouts_f)}
                    if layouts:
                        p = out_dir / 'sheet-1.pdf'
                        doc = pdf.open()
                        page = doc.new_page()
                        page.draw_line((10, 10), (100, 100))
                        doc.save(p)
                        doc.close()
                        vp = out_dir / 'viewports.json'
                        _write_json(vp, {name: [] for name in layouts})
                        products[p.name] = digest(p)
                        products[vp.name] = digest(vp)
                    _write_json(out_dir / 'result.json', {'sourceSHA256': digest(dwg_path), 'layouts': list(layouts), 'products': products})

            review_dir = root / 'review'
            with mock.patch('drawing_review_host.ReviewSession', FakeReviewSession):
                ok = plan_job_review.review(src, cand, basis_path, review_dir, SKILL, final=True)

            self.assertTrue(ok)
            readback = json.loads((review_dir / 'walls/storey-wall-height-readback.json').read_text(encoding='utf-8-sig'))
            self.assertTrue(readback['verified'])
            self.assertEqual(readback['reader'], 'PlanDrawingReview.dll')
            review_json = json.loads((review_dir / 'review.json').read_text(encoding='utf-8-sig'))
            self.assertTrue(review_json['verified'])

    def test_final_p0_failure_preserves_report_and_skips_plot_and_checklist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.dwg'
            drawing = root / 'candidate.dwg'
            source.write_bytes(b'source-fixture')
            drawing.write_bytes(b'drawing-fixture')
            wall = self._sample_wall_row('AB', [0, 0], [4000, 0])
            survey = _write_json(root / 'survey-fixture/survey.json', {'objects': [wall]})
            _write_json(survey.parent / 'receipt.json', {
                'mode': 'survey', 'sourceSHA256': digest(source), 'products': {'survey.json': digest(survey)},
            })
            evidence = _write_json(root / 'p0.json', {
                'sourceSHA256': digest(source),
                'noKitchens': {'floors':[1], 'basis':'测试图为单间卫生间，已核无厨房。'},
                'holeRegions': [dict(id='一层卫生间', floor=1, sourceHandles=['AB'], expected={'PD1': 1},
                                     basis='原图围合及设计排风确认', polygon=[[0,0], [4000,0], [4000,1600], [0,1600]])],
            })
            basis = _write_json(root / 'basis.json', {
                'sourceSHA256': digest(source), 'sourceSurvey': 'survey-fixture/survey.json',
                'p0Evidence': {'path': evidence.name, 'sha256': digest(evidence)},
                'layouts': ['一层平面'], 'allowLegacyNoConstructionDepth': True,
                'layers': [dict(handle='AB', type='TDbWall', layer='A-WALL', aci=4)],
                'axes': [], 'dimensions': [], 'captions': [], 'columns': [], 'roofs': [],
            })

            def read_only(dwg, out, layouts=(), **kwargs):
                self.assertIn(dwg, (source, drawing))
                self.assertFalse(layouts, 'P0 失败后不应启动 CAD 打印')
                out.mkdir()
                model = out / 'model.jsonl'
                model.write_text(json.dumps(wall) + '\n', encoding='utf-8')
                layout = _write_json(out / 'layouts.json', ['一层平面'])
                _write_json(out / 'result.json', {
                    'sourceSHA256': digest(dwg), 'products': {p.name: digest(p) for p in (model, layout)},
                })

            work = root / 'review'
            with mock.patch('drawing_review_host.ReviewSession') as host, \
                 mock.patch('source_plan_host.SourcePlanSession', side_effect=AssertionError('禁止启动真实体检')), \
                 mock.patch.object(plan_job_review, 'finish_documents') as finish:
                reader = host.return_value.__enter__.return_value
                reader.execute.side_effect = read_only
                self.assertFalse(plan_job_review.review(source, drawing, basis, work, root, final=True))
                self.assertEqual([drawing, source], [call.args[0] for call in reader.execute.call_args_list])
                finish.assert_not_called()

            p0 = json.loads((work / 'p0-independent.json').read_text('utf-8-sig'))
            self.assertEqual([(i['check'], i['expected'], i['actual']) for i in p0['issues']],
                             [('pd-region-count', 1, 0)])
            self.assertEqual(p0['drawingSHA256'], digest(drawing))
            self.assertFalse(p0['verified'])
            receipt = json.loads((work / 'review.json').read_text('utf-8-sig'))
            self.assertEqual(receipt['independentP0'], 'issues')
            self.assertEqual(receipt['deliveryFiles'], [])
            self.assertEqual(receipt['counts'], {'pd-region-count': 1})
            self.assertFalse((work / 'plots').exists())
            self.assertFalse(list(work.glob('*同版核对单*')))

    def test_legacy_binaries_retired_and_active_core_present(self):
        for retired in (
            SKILL / 'tools/PlanNative.arx',
            SKILL / 'tools/PlanAxisInspector.arx',
            SKILL / 'tools/BuildingPlanPlugin2020.arx',
            SKILL / 'host/bridge',
        ):
            self.assertFalse(retired.exists(), f'Retired legacy component still present: {retired}')
        for active in (
            SKILL / 'tools/SourcePlan.dll',
            SKILL / 'tools/SourcePlanLevel.arx',
            SKILL / 'tools/PlanDrawingReview.dll',
            SKILL / 'host/controller/OwnedHostHelpers.dll',
        ):
            self.assertTrue(active.is_file(), f'Required active binary missing: {active}')
        cs_text = (SKILL / 'native/PlanDrawingReview.cs').read_text(encoding='utf-8-sig')
        for prop in ('Height', 'Elevation', 'LeftWidth', 'RightWidth', 'Usage', 'EnUsage', 'EntityName', 'Style',
                     'openingWidth', 'openingHeight', 'openingWinSill', 'openingDoorSill',
                     'cornerWidth1', 'cornerWidth2', 'cornerDist1', 'cornerDist2'):
            self.assertIn(f'"{prop}"', cs_text)

    def test_opening_updates_wiring_and_scope_size_validation(self):
        build_cs = (SKILL / 'native/source_plan/SourcePlanBuild.cs').read_text(encoding='utf-8-sig')
        repair_cs = (SKILL / 'native/source_plan/NativeLocalRepair.cs').read_text(encoding='utf-8-sig')
        for token in (
            'public class OpeningUpdate',
            'public class OpeningAdd',
            'ApplyOpeningUpdates',
            'ApplyOpeningDeletes',
            'ApplyOpeningAdds',
            'VerifyOpeningWithinHostWall',
            'TDbCornerWin',
            'public string[] openingDeletes',
            'public OpeningAdd[] openingAdds',
            'public OpeningUpdate[] openingUpdates',
        ):
            self.assertIn(token, build_cs)
        for token in (
            'public string[] openingDeletes',
            'public OpeningAdd[] openingAdds',
            'public OpeningUpdate[] openingUpdates',
            'ApplyOpeningDeletes(doc, spec.openingDeletes, out deletedOpenings)',
            'ApplyOpeningAdds(doc, spec.openingAdds, dir, out addedOpenings)',
            'ApplyOpeningUpdates(doc, spec.openingUpdates)',
        ):
            self.assertIn(token, repair_cs)

        # Verify standalone normal-desktop live smoke test compiles cleanly
        import ast
        live_script = SKILL / 'tools/verify_opening_edits_live.py'
        self.assertTrue(live_script.is_file())
        ast.parse(live_script.read_text(encoding='utf-8-sig'), filename=str(live_script))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win = _sample_window_object('W1', 365.0)
            win['openingWidth'] = 1500.0
            win['openingHeight'] = 800.0
            win['openingWinSill'] = 1100.0
            orig, folder = _make_model_folder(root / 'ok', b'opening-size-ok', [win])
            cap = _sample_caption_basis('W1')
            cap['expectedWidthMM'] = 1500.0
            cap['expectedHeightMM'] = 800.0
            cap['expectedWinSillMM'] = 1100.0
            res_ok = plan_drawing_scope.assess(
                folder,
                {'sourceSHA256': digest(orig), 'captions': [cap]},
                orig,
            )
            self.assertEqual(res_ok['issues'], [])

            win_bad = _sample_window_object('W1', 365.0)
            win_bad['openingWidth'] = 1500.0
            win_bad['openingHeight'] = 1800.0
            win_bad['openingWinSill'] = 900.0
            orig_bad, folder_bad = _make_model_folder(root / 'bad', b'opening-size-bad', [win_bad])
            res_bad = plan_drawing_scope.assess(
                folder_bad,
                {'sourceSHA256': digest(orig_bad), 'captions': [cap]},
                orig_bad,
            )
            self.assertGreaterEqual(res_bad['counts'].get('opening-size', 0), 1, res_bad['counts'])

            cw_ok = _sample_window_object('CW1', 365.0)
            cw_ok['type'] = 'TDbCornerWin'
            cw_ok['cornerWidth1'] = 1500.0
            cw_ok['cornerWidth2'] = 1200.0
            cw_ok['openingHeight'] = 1600.0
            cw_cap = _sample_caption_basis('CW1')
            cw_cap['expectedWidth1MM'] = 1500.0
            cw_cap['expectedWidth2MM'] = 1200.0
            cw_cap['expectedHeightMM'] = 1600.0
            orig_cw_ok, folder_cw_ok = _make_model_folder(root / 'cw-ok', b'cw-ok', [cw_ok])
            res_cw_ok = plan_drawing_scope.assess(
                folder_cw_ok,
                {'sourceSHA256': digest(orig_cw_ok), 'captions': [cw_cap]},
                orig_cw_ok,
            )
            self.assertEqual(res_cw_ok['issues'], [])

            cw_bad = dict(cw_ok)
            cw_bad['cornerWidth1'] = 1800.0
            cw_bad['cornerWidth2'] = 900.0
            orig_cw_bad, folder_cw_bad = _make_model_folder(root / 'cw-bad', b'cw-bad', [cw_bad])
            res_cw_bad = plan_drawing_scope.assess(
                folder_cw_bad,
                {'sourceSHA256': digest(orig_cw_bad), 'captions': [cw_cap]},
                orig_cw_bad,
            )
            self.assertEqual(res_cw_bad['counts'].get('opening-size', 0), 2, res_cw_bad['counts'])


if __name__ == '__main__':
    unittest.main()
