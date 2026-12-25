"""Offline tests for same-drawing stair readback reuse."""
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation/native'))
import return_stairs as stairs
from plan_runtime_identity import digest, read, write_new
from plan_review_equivalence import build_evidence_digests


class StairReadbackTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.drawing = self.root / 'test.dwg'
        self.drawing.write_bytes(b'candidate')
        self.capture = self.root / 'model'
        self.capture.mkdir()
        write_new(self.capture/'isolation-final.json', dict(nonce='model'))
        self.rows = [dict(handle='AB', type='TDbRectStair')]
        self.enterContext(patch.dict(os.environ, PLAN_DRAW_RELEASE_LOCK='test'))
        self.key = self.enterContext(patch.object(stairs, '_stair_key', return_value='A'))
        self.reader = self.enterContext(patch.object(stairs, 'read_native', side_effect=self.fresh))
        self.first = self.review('first')
        self.files = self.root / 'audit-first/stair-reopen'
        self.assertTrue((self.files/'native-stair-A.json').exists())
        self.reader.reset_mock()

    def fresh(self, workspace, drawing, folder):
        p = folder / 'stair-reopen'
        p.mkdir()
        obj = dict(type='TDbRectStair', handle='AB', geometry={})
        write_new(p/'survey.json', dict(objects=[obj], stairs={'AB': {}}))
        for name in ('list-AB.txt', 'list-precise-AB.txt'):
            (p/name).write_text('对象句柄: AB\n', encoding='utf-8')
        write_new(p/'stair-controls-AB.json', [])
        tools = Path(stairs.__file__).resolve().parents[1] / 'tools'
        write_new(p/'receipt.json', dict(source=str(drawing), sourceSHA256=digest(drawing), mode='survey',
                  session='survey', workerSHA256=digest(tools/'SourcePlan.dll'),
                  levelWorkerSHA256=digest(tools/'SourcePlanLevel.arx'),
                  products={f.name: digest(f) for f in p.iterdir()}))
        owner = dict(nonce='stair', processId=1, session='survey')
        write_new(p/'isolation-host-receipt.json', owner)
        write_new(p/'isolation-final.json', dict(owner, workerExitCode=0, supervisorErrors=[],
                  nativeQuitConfirmed=True, workerExited=True, forcedTermination=False, timedOut=False,
                  userCadTouched=False, inputDesktopChanged=False, stillRunningOwnedWorker=False,
                  workerForegroundEvents=0, workerUserDesktopShowEvents=0))
        return stairs.inspect_survey(drawing, p)

    def review(self, name):
        folder = self.root / ('audit-' + name)
        folder.mkdir()
        return stairs.read_for_review(self.root, self.drawing, folder, self.capture, self.rows)

    def test_reuse_preserves_readings_and_records_origin(self):
        self.assertEqual(self.review('second'), self.first)
        self.reader.assert_not_called()
        folder = self.root/'audit-second'
        self.assertIn('stair-reopen/reused-stair.json', build_evidence_digests(folder, {}))
        self.assertFalse((folder/'stair-reopen/isolation-final.json').exists())
        self.assertFalse(list(folder.rglob('native-stair-*.json')))

    def test_changed_version(self):
        self.key.return_value = 'B'
        self.review('other')
        self.reader.assert_called_once()

    def test_missing_model_proof(self):
        self.key.return_value = None
        self.review('missing')
        self.reader.assert_called_once()

    def test_changed_candidate_even_with_stale_key(self):
        self.drawing.write_bytes(b'edited')
        self.review('edited')
        self.reader.assert_called_once()

    def test_changed_precise_list(self):
        (self.files/'list-precise-AB.txt').write_bytes(b'changed')
        self.review('changed')
        self.reader.assert_called_once()

    def test_missing_controls(self):
        (self.files/'stair-controls-AB.json').unlink()
        self.review('missing')
        self.reader.assert_called_once()

    def test_abnormal_exit_cannot_be_reused(self):
        path = self.files/'isolation-final.json'
        close = read(path)
        path.unlink()
        write_new(path, dict(close, forcedTermination=True))
        with self.assertRaises(ValueError):
            stairs._stair_proof(self.files, self.drawing, {'AB'})
        self.review('exit')
        self.reader.assert_called_once()
