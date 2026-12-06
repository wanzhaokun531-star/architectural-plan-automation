"""Regression tests for height-based stair design. Synthetic readbacks test the verifier only."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import stair_design as sd


class StairDesignTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / 'source.dwg'
        self.source.write_bytes(b'original fixture')
        self.spec = self.source.with_suffix('.stair-design.json')
        self.drawing = self.folder / 'work.dwg'
        self.drawing.write_bytes(b'working copy fixture')
        self.doc = sd.load(Path(__file__).resolve().parents[1]/'assets/stair-design-example.json')
        self.g = self.doc['stairs'][0]['geometry']
        self.doc['sourceSHA256'] = sd.digest(self.source)

    def plan(self):
        self.spec.write_text(json.dumps(self.doc), 'utf8')
        return sd.prepare(self.source, self.spec)

    def actual(self, plan):
        actual = copy.deepcopy(plan['stairs'][0])
        log = self.folder/'LIST.log'
        log.write_text('DXF名称: TCH_RECTSTAIR\n对象句柄: AF\n对象类型: 双跑楼梯\n一跑步数: 10\n二跑步数: 10\n'
                       '踏步高: 165\n踏步宽: 280\n楼梯高: 3300\n梯段宽: 1100\n梯间宽: 2360\n'
                       '平台宽: 1200\n底标高: 0\n楼层标记: 首层\n上楼位置: 左边\n', 'gbk')
        actual.update(handle='AF', dxfName='TCH_RECTSTAIR', nativeEditVerified=True, eachFlightEditable=True,
                      routeAndLandingVerified=True, cutVerified=True, oldGraphicsAbsent=True,
                      listEvidence=dict(path=str(log),sha256=sd.digest(log)))
        return dict(contract=sd.READBACK, sourceSHA256=plan['sourceSHA256'], designSHA256=plan['designSHA256'],
                    outputSHA256=sd.digest(self.drawing), savedReopened=True, stairs=[actual])

    def test_old_lines_independent_and_height_recomputed(self):
        stair = self.plan()['stairs'][0]
        self.assertEqual((stair['flightRisers'], stair['goingMM'], stair['riserMM']), ([10,10], 280,165))
        self.source.write_bytes(b'old tread drawing changed from 26 strokes to 7')
        self.doc['sourceSHA256'] = sd.digest(self.source)
        self.assertEqual(self.plan()['stairs'][0], stair)
        self.g['toLevelMM'] = 3135
        self.assertEqual(self.plan()['stairs'][0]['flightRisers'], [10,9])
        self.g['toLevelMM'] = 3313
        s = self.plan()['stairs'][0]
        self.assertAlmostEqual(sum(s['flightRisers']) * s['riserMM'],3313)

    def test_count_input_rejected(self):
        self.g['sourceTreadCount'] = 18
        with self.assertRaises(ValueError):
            self.plan()

    def test_narrow_or_short_stair_rejected(self):
        for key, value in [('runsMM',[500,500]), ('clearWellWidthMM',1800), ('toLevelMM',0)]:
            with self.subTest(key=key):
                original = self.g[key]
                self.g[key] = value
                with self.assertRaises(ValueError):
                    self.plan()
                self.g[key] = original

    def test_shorter_run_selects_smaller_pitch_or_redistributes(self):
        self.g['runsMM'] = [2400, 3000]
        s = self.plan()['stairs'][0]
        self.assertTrue(all(v <= available for v,available in zip(s['usedRunMM'],self.g['runsMM'])))
        self.assertEqual(sum(s['flightRisers']) * s['riserMM'], s['riseMM'])

    def test_final_verification(self):
        plan = self.plan()
        facts = self.actual(plan)
        self.assertTrue(sd.verify(plan,self.drawing,facts)['verified'])
        for key,value in [('dxfName','TCH_CURVESTAIR'),('flightRisers',[9,11]),('riserMM',166),
                          ('goingMM',281),('oldGraphicsAbsent',False),('eachFlightEditable',False)]:
            with self.subTest(key=key):
                bad = copy.deepcopy(facts)
                bad['stairs'][0][key] = value
                with self.assertRaises(ValueError):
                    sd.verify(plan,self.drawing,bad)
        self.drawing.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            sd.verify(plan,self.drawing,facts)

    def test_freeze_and_quality_coverage(self):
        self.g['floor']='1'
        plan = self.plan()
        frozen = sd.job_inputs(self.source)
        actual = self.actual(plan)
        report = self.drawing.with_suffix('.stair-readback.json')
        report.write_text(json.dumps(actual),'utf8')
        sd.check_candidate(self.source,frozen,self.drawing)
        review = dict(floors=[dict(floor=1,objects={'stairs':['A','B']})],
                      sourceSHA256=plan['sourceSHA256'],stairMembers={'F1-S1':['A','B']},
                      stairDesignSpec=dict(path=str(self.spec),sha256=sd.digest(self.spec)))
        final = dict(stairDesignReadback=dict(path=str(report),sha256=sd.digest(report)))
        self.assertEqual(len(sd.verify_quality_stairs(review,final,self.drawing)),2)
        review['stairMembers']['F1-S1'].pop()
        with self.assertRaises(ValueError):
            sd.verify_quality_stairs(review,final,self.drawing)
        report.unlink()
        with self.assertRaises(OSError):
            sd.check_candidate(self.source,frozen,self.drawing)

    def test_native_command_and_copy_protection(self):
        plan = self.plan()
        path = self.folder/'place.scr'
        sd.cad_script(plan,self.source,self.drawing,path,'F1-S1')
        self.assertIn('(command "TRStair")',path.read_text('gbk'))
        with self.assertRaises(ValueError):
            sd.cad_script(plan,self.source,self.source,self.folder/'bad.scr','F1-S1')

    def test_legacy_rejected(self):
        profile = self.folder/'old.tsv'
        profile.write_text('FILE indoorStairs old.tsv','utf8')
        with self.assertRaises(ValueError):
            sd.job_inputs(self.source,profile)

    def test_collect_from_list_and_reject_edited_log(self):
        plan = self.plan()
        actual = self.actual(plan)
        measured = actual['stairs'][0]
        keys = ('id','floor','command','handle','listEvidence','originMM','rotationDeg','nativeEditVerified',
                'eachFlightEditable','routeAndLandingVerified','cutVerified','oldGraphicsAbsent')
        review = dict(contract='plan.stair-reopen-review.v1',savedReopened=True,outputSHA256=sd.digest(self.drawing),
                      stairs=[{key:measured[key] for key in keys}])
        self.assertEqual(sd.collect(plan,self.drawing,review)['stairs'][0]['flightRisers'], [10,10])
        Path(measured['listEvidence']['path']).write_text('stale','utf8')
        with self.assertRaises(ValueError):
            sd.collect(plan,self.drawing,review)

    def test_declared_scope_requires_bound_design(self):
        with self.assertRaises(ValueError):
            sd.job_inputs(self.source, required_rules='SE03,SE23')
        self.assertEqual(sd.job_inputs(self.source, required_rules='Y01'), {})

    def test_full_plan_census_catches_absent_or_partial_design(self):
        inventory = self.folder/'plan-source-inventory.json'
        facts = dict(sourceSHA256=sd.digest(self.source), items=[{'scope':'stair','source':'22A'}])
        inventory.write_text(json.dumps(facts),'utf8')
        with self.assertRaises(ValueError):
            sd.check_inventory(sd.digest(self.source),{},self.folder)
        self.plan()
        with self.assertRaises(ValueError):
            sd.check_inventory(sd.digest(self.source),sd.job_inputs(self.source),self.folder)
        self.doc['stairs'][0]['inventoryKeys'] = ['22A']
        self.plan()
        sd.check_inventory(sd.digest(self.source),sd.job_inputs(self.source),self.folder)


if __name__ == '__main__':
    unittest.main()
