"""Targeted checks for the active plan policy and shared evidence reader."""
from pathlib import Path
import sys
import unittest

skill=Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(skill/'native'))
from policy_projection import project
from rule_action_plan import entry_rule_preflight
from rule_observations import BY_ID,registered
from return_stairs import check_links


class RuleObservationTests(unittest.TestCase):
    def test_projected_dispatch_has_reviewed_text(self):
        contract=project(skill)
        self.assertEqual(len(contract['rules']),258)
        self.assertEqual(len(BY_ID),53)
        self.assertEqual(BY_ID['D24'],'perimeter')
        self.assertEqual(BY_ID['D30'],'dimensions')
        for key in BY_ID:
            self.assertTrue(registered(key,contract['rules'][key]),key)

    def test_readback_cannot_authorize_write(self):
        entry=entry_rule_preflight(skill,'generate',{'requiredRules':'P01'},enforce=False)
        self.assertTrue(entry['writeBlocked'])
        self.assertIsNone(entry['rules']['P01']['executed'])

    def test_stacked_floors_use_local_origin(self):
        def run(north):
            a=dict(handle='a',floor=1,wallFaces=[[0,0],[2100,4500]],accessNorth=False,
                   arrows=[dict(label='上',path=[[1550,1200]])],problems=[],verified=True)
            b=dict(handle='b',floor=2,wallFaces=[[0,10000],[2100,14500]],accessNorth=north,
                   arrows=[dict(label='下',path=[[550,13300 if north else 11200]])])
            issues=[]
            check_links([a,b],{'1':[0,0],'2':[0,10000]},lambda *x:issues.append(x))
            return a,issues
        self.assertEqual(run(False)[0]['linkToNext']['arrowStartDeltaYMM'],0)
        self.assertTrue(run(True)[1])


if __name__=='__main__':
    unittest.main()
