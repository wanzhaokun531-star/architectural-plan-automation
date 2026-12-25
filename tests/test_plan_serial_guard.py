"""No CAD or registry writes. Use the real Windows named handle and synthetic host resources."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation'
sys.path.insert(0, str(SKILL / 'native'))
import owned_plan_host as host
import plan_runtime_identity as identity
import p0_original_cache
import plan_review_equivalence
import runtime_preflight


class Workspace(unittest.TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.machine = self.ws / 'host/machine.json'
        self.machine.parent.mkdir()
        self.env = {'PLAN_SKILL_CACHE_DIR': str(self.ws / 'cache'), 'PLAN_DRAW_RELEASE_LOCK': ''}
        self.enterContext(patch.dict(os.environ, self.env))
        self.fonts = {}
        for name in ('simplex.shx', 'hztxt.shx', 'tssdeng.shx', 'gbcbig.shx'):
            path = self.machine.parent / 'local-fonts' / name
            self.fonts[name] = path
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(name.encode())
        self.cfg = dict(acadPath=sys.executable, supportComponent=str(self.ws / 'bin/kernel.arx'),
                        template=str(self.ws / 'blank.dwt'), stagingRoot=str(self.ws), python=sys.executable,
                        profile='fake-worker', profileRegistry='fake-registry',
                        fonts={k: 'local-fonts/' + k for k in self.fonts})
        for item in ('bin/kernel.arx', 'SYS/linetype.dbf', 'blank.dwt', 'host/controller/启动隔离桌面宿主.ps1',
                     'host/controller/IsolatedCadHostNative.cs', 'host/controller/OwnedHostHelpers.dll'):
            path = self.ws / item
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        self.save_config()

    def save_config(self):
        self.machine.write_text(json.dumps(self.cfg), encoding='utf-8')


class FontPaths(Workspace):
    def test_relative_and_absolute_paths_across_consumers(self):
        expected = {k: identity.digest(p) for k, p in self.fonts.items()}
        for absolute in (False, True):
            with self.subTest(absolute=absolute):
                if absolute:
                    self.cfg['fonts'] = {k: str(p) for k, p in self.fonts.items()}
                    self.save_config()
                with patch.object(runtime_preflight, 'registry_failures', return_value=[]), \
                     patch.object(runtime_preflight, 'package_failures', return_value=[]):
                    self.assertTrue(runtime_preflight.inspect_runtime(SKILL, self.ws)['ready'])
                bound = identity.host_resources(self.machine)
                self.assertEqual(p0_original_cache._font_digests(self.ws), expected)
                review = plan_review_equivalence.collect_font_and_plot_digests(SKILL, self.ws)
                for k, path in self.fonts.items():
                    self.assertEqual(bound[k], dict(path=str(path), sha256=expected[k]))
                    self.assertEqual(review['font:' + k], expected[k])
                if os.name == 'nt':
                    from source_plan_host import SourcePlanSession
                    from drawing_review_host import ReviewSession
                    for session in (SourcePlanSession(self.ws), ReviewSession(self.ws)):
                        self.assertEqual(session.config['fonts'], {k: str(p) for k, p in self.fonts.items()})

    def test_changed_then_missing_font(self):
        font = self.fonts['hztxt.shx']
        before = p0_original_cache.compute_cache_key(self.machine, SKILL, self.ws)[0]
        font.write_bytes(b'changed')
        self.assertNotEqual(before, p0_original_cache.compute_cache_key(self.machine, SKILL, self.ws)[0])
        font.unlink()
        with self.assertRaises(FileNotFoundError):
            identity.host_resources(self.machine)
        with patch.object(runtime_preflight, 'registry_failures', return_value=[]), \
             patch.object(runtime_preflight, 'package_failures', return_value=[]):
            self.assertIn(str(font), runtime_preflight.inspect_runtime(SKILL, self.ws)['missing'])
        self.assertEqual(plan_review_equivalence.collect_font_and_plot_digests(SKILL, self.ws)['font:hztxt.shx'], 'MISSING')


@unittest.skipUnless(os.name == 'nt', 'Windows kernel handles')
class SerialGuard(Workspace):
    def assert_busy(self):
        with self.assertRaisesRegex(host.JobError, '会话正忙'), host.cad_serial_guard():
            self.fail('second launcher admitted')

    def test_process_other_directory_and_profile(self):
        shutil.copyfile(SKILL / 'native/owned_plan_host.py', self.ws / 'owned_plan_host.py')
        probe = """
from contextlib import ExitStack
import owned_plan_host as h
with ExitStack() as leases:
    assert h._claim_profile('different-profile', leases)
    try:
        with h.cad_serial_guard():
            print('free')
    except h.JobError:
        print('busy')
"""
        def child():
            return subprocess.check_output([sys.executable, '-B', '-c', probe], cwd=self.ws, text=True,
                env=dict(os.environ, PLAN_SKILL_CACHE_DIR=str(self.ws / 'other')), timeout=10).strip()
        with self.assertRaisesRegex(ValueError, 'abort'), ExitStack() as leases:
            leases.enter_context(host.cad_serial_guard())
            self.assertTrue(host._claim_profile('first-profile', leases))
            self.assertEqual(child(), 'busy')
            raise ValueError('abort')
        self.assertEqual(child(), 'free')

    def test_both_sessions_block_before_cleanup_and_hold_until_restore(self):
        import source_plan_host as source
        import drawing_review_host as review
        for module, factory in ((source, source.SourcePlanSession), (review, review.ReviewSession)):
            with self.subTest(module=module.__name__), ExitStack() as patches:
                cleanup = patches.enter_context(patch.object(module, 'cleanup_stale_profile_pointer'))
                restore = patches.enter_context(patch.object(module, 'restore_default_profile'))
                patches.enter_context(patch.object(module.winreg, 'OpenKey', side_effect=AssertionError('registry')))
                patches.enter_context(patch.object(subprocess, 'Popen', side_effect=AssertionError('CAD')))
                cad = factory(self.ws)
                with host.cad_serial_guard(), self.assertRaisesRegex(host.JobError, '会话正忙'):
                    with cad:
                        self.fail()
                self.assertFalse(cad.session.exists())
                cleanup.assert_not_called()
                restore.assert_not_called()

                def abort(*args):
                    self.assert_busy()
                    raise ValueError('startup failure')

                def finish(*args):
                    self.assert_busy()
                    raise RuntimeError('restore failure')

                cleanup.side_effect = abort
                restore.side_effect = finish
                with self.assertRaisesRegex(RuntimeError, 'restore failure'), cad:
                    self.fail()
                cleanup.assert_called_once()
                restore.assert_called_once()
                with host.cad_serial_guard():
                    pass

    def test_normal_session_holds_through_quit_restore_and_verify(self):
        import source_plan_host as source
        import drawing_review_host as review
        for module, factory, verifier in (
                (source, source.SourcePlanSession, '_verify_source_plan_isolation'),
                (review, review.ReviewSession, '_verify_review_isolation')):
            events = []

            def record(event):
                def called(*args, **kwargs):
                    self.assert_busy()
                    events.append(event)
                    return 'fake-profile'
                return called

            with self.subTest(module=module.__name__), ExitStack() as patches:
                for name, event in [('cleanup_stale_profile_pointer', 'cleanup'),
                                    ('trusted_only_worker_profile', 'profile'),
                                    ('wait_for_owned_quit', 'wait'), ('restore_default_profile', 'restore'),
                                    (verifier, 'verify')]:
                    patches.enter_context(patch.object(module, name, side_effect=record(event)))
                patches.enter_context(patch.object(module.winreg, 'OpenKey'))
                patches.enter_context(patch.object(module.winreg, 'QueryValue', side_effect=record('default')))
                proc = patches.enter_context(patch.object(subprocess, 'Popen')).return_value
                proc.poll.return_value = None
                cad = factory(self.ws)
                patches.enter_context(patch.object(cad, '_wait_ready', side_effect=record('ready')))
                patches.enter_context(patch.object(cad, '_dispatch_step', side_effect=record('quit')))
                with cad:
                    self.assert_busy()
                    (cad.session / 'session-ready.json').touch()
                    for name, font in self.fonts.items():
                        self.assertEqual((cad.session / name).read_bytes(), font.read_bytes())
                self.assertEqual(events, ['cleanup', 'default', 'profile', 'ready', 'quit', 'wait', 'restore', 'verify'])
                with host.cad_serial_guard():
                    pass

    def test_console_and_historical_wrapper(self):
        import framed_linework
        script = self.ws / 'tools/Invoke-PlanDraw.ps1'
        script.parent.mkdir()
        script.touch()
        fake = dict(entryFiles={'test': 'test'}, selected=str(self.ws), entry='test',
                    files={'tools/Invoke-PlanDraw.ps1': identity.digest(script)})
        def invoke(*args, **kwargs):
            self.assert_busy()
            raise TimeoutError('synthetic exit')
        for fn in (lambda: framed_linework.export_original(self.machine, self.ws / 'out', self.cfg),
                   lambda: identity.run_historical(self.machine, 'unused', [])):
            with patch.object(identity, 'verify', return_value=fake), patch.object(subprocess, 'run', side_effect=invoke) as run:
                with host.cad_serial_guard(), self.assertRaises(host.JobError):
                    fn()
                run.assert_not_called()
                with self.assertRaisesRegex(TimeoutError, 'synthetic exit'):
                    fn()
                with host.cad_serial_guard():
                    pass

    def test_historical_stairs_after_reader_exit(self):
        import plan_job_review
        import drawing_review_host
        import return_stairs
        import indoor_ac
        import plan_construction_depth

        basis = self.ws / 'basis.json'
        identity.write_new(basis, dict(sourceSHA256=identity.digest(self.machine),
                                      constructionDepth=dict(returnStairDesign={'enabled': True})))
        calls = []
        def capture(ws, current, path, **kwargs):
            with host.cad_serial_guard():
                path.mkdir()
                (path / 'model.jsonl').touch()
                calls.append('review')
        def stair(*args):
            with host.cad_serial_guard():
                calls.append('stair')
                return {}
        with patch.object(plan_job_review, 'historical_generation', return_value=True), \
             patch.object(drawing_review_host, 'ReviewSession', side_effect=AssertionError('persistent reader')), \
             patch.object(drawing_review_host, 'run_review_step', side_effect=capture), \
             patch.object(plan_job_review, 'assess', return_value=dict(counts={}, issues=[], scope={})), \
             patch.object(indoor_ac, 'reopened_model', return_value=[]), \
             patch.object(indoor_ac, 'check', return_value=dict(rooms=[], issues=[])), \
             patch.object(return_stairs, 'read_native', side_effect=stair), \
             patch.object(plan_construction_depth, 'check_model', side_effect=RuntimeError('end of probe')), \
             self.assertRaisesRegex(RuntimeError, 'end of probe'):
            plan_job_review._review(self.machine, self.machine, basis, self.ws, self.ws, False, [],
                                    True, None, False, {}, None)
        self.assertEqual(calls, ['review', 'stair'])
