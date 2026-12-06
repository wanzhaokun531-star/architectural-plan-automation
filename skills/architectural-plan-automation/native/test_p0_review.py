import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from p0_review import assess_p0, reconcile_source, registered_decisions, from_basis
from plan_runtime_identity import digest, write_new
from plan_job_review import historical_generation


class DecisionCoverageTests(unittest.TestCase):
    def test_registered_holds_persist_on_any_copy_of_the_same_source(self):
        holds, fingerprint = registered_decisions('EFDB89117D7E9BDC5D4669ABBF7EE0ADB07E615633BEC2A98A0D65A776871C5F')
        self.assertEqual(['527', '85'], [h['object'] for h in holds])
        self.assertTrue(fingerprint)
        self.assertEqual(([], None), registered_decisions('0' * 64))

    def test_subset_in_either_source_reader_fails_even_when_widths_present(self):
        rows = [dict(handle='A', type='TDbWall', wallLeft=0, wallRight=120),
                dict(handle='B', type='TDbOpening')]
        for first, second in ((rows, rows[:1]), (rows[:1], rows), (rows + rows, rows)):
            with self.assertRaises(ValueError):
                reconcile_source(first, second)
        reconcile_source(rows, list(reversed(rows)))

    def test_stale_evidence_reference_rejected(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / 'evidence.json'
            write_new(data, dict(sourceSHA256='A'))
            ref = dict(sourceSHA256='A', p0Evidence=dict(path=data.name, sha256=digest(data)))
            self.assertEqual(from_basis(ref, data)[0]['sourceSHA256'], 'A')
            data.write_text('{"sourceSHA256":"B"}')
            with self.assertRaises(ValueError):
                from_basis(ref, data)

    def test_unrelated_or_unsigned_generation_lock_cannot_exempt_audit(self):
        with TemporaryDirectory() as tmp:
            lock = Path(tmp) / 'lock.json'
            source = Path(tmp) / 'source.dwg'
            source.write_bytes(b'other project')
            write_new(lock, dict(mode='generate', entry='a', selected='b'))
            for sha in (None, digest(lock)):
                with self.assertRaises(ValueError):
                    historical_generation(source, lock, sha, source, lock)
    def test_unconfirmed_design_holds_final_even_without_a_prefix_discrepancy(self):
        evidence = {'holeRegions': [], 'pendingDecisions': [
            {'object': 'door-A', 'question': '已知位于室内，尚待设计方确认开启方式。'}]}
        result = assess_p0([], [], evidence)
        self.assertFalse(result['verified'])
        self.assertEqual([('p0-design-decision-pending', 'door-A')],
                         [(i['check'], i['object']) for i in result['issues']])
