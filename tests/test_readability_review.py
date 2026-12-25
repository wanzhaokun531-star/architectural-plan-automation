from pathlib import Path
import sys
import unittest
from copy import deepcopy

skill = Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(skill/'native'))
from plan_depth_paper_audit import readability_review
from rule_execution_contract import load_rule_contract
from plan_runtime_identity import read


class Readability(unittest.TestCase):
    def test_master_and_catalog(self):
        contract=load_rule_contract(skill)
        master=read(skill/'assets/plan-policy/all-plan-rules.json')
        rule=next(x for x in master['rules'] if x['id']=='L06')
        self.assertEqual(contract['rules']['L06']['skillAudit'],'collision')
        grades=master['paperReadabilityPolicy']['grades']
        self.assertEqual([x['name'] for x in grades],['必须修正','建议优化','允许保留'])
        for g in grades:
            self.assertIn(g['condition'],rule['rule'])
            self.assertIn(g['action'],rule['rule'])

    def test_same_mark_across_sheets_and_scales(self):
        a=dict(layout='A',pair=['elevation','printed_ink'],objects=['1A','家具'],
               values=['-0.020','家具'],paperBoundsMM=[1,2,3,4],viewports=['V'])
        b=dict(a, pair=['callout_leader','elevation'],objects=['1B','1A'],values=['引线','-0.020'])
        hits=[a,b,dict(a,layout='B'),dict(a,paperBoundsMM=[5,6,7,8]),dict(layout='A',pair=['title'])]
        before=deepcopy(hits)
        groups=readability_review(hits,'dwg',['A','B'],{'sheet-1.pdf':'a','sheet-2.pdf':'b'},
                                  {'A':[dict(handle='V',scale=.01)],'B':[dict(handle='V',scale=.02)]})
        self.assertEqual(hits,before)
        self.assertEqual(groups['rawCount'],5)
        self.assertEqual([g['collisionIndices'] for g in groups['locations']],[[0,1],[2],[3]])
        self.assertEqual(groups['locations'][1]['scaleByViewport'],{'V':.02})
        self.assertEqual(groups['locations'][1]['sheetSHA256'],'b')
        self.assertEqual(groups['otherCollisionIndices'],[4])
        self.assertTrue(all(g['grade'] is None for g in groups['locations']))

    def test_layer_is_not_a_waiver(self):
        a=dict(layout='A',pair=['opening','printed_ink'],objects=['A1','绿化'],paperBoundsMM=[0,0,1,1])
        rec=readability_review([a],'dwg',['A'],{}, {})
        self.assertIsNone(rec['locations'][0]['disposition'])
        self.assertEqual(rec['locations'][0]['collisionIndices'],[0])
        self.assertNotIn('canPublish',rec)


if __name__=='__main__':
    unittest.main()

