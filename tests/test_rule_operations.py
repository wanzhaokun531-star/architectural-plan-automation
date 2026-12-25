"""Small offline tests for the formal source guard, precise survey and per-rule receipts."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from return_stairs import height_precision
from rule_operations import stage_actions,suffix,action_summary,check_layers


class RuleOperations(unittest.TestCase):
    def reading(self,riser,rise):
        return dict(fields={'5029':'161.90','sourcePrecision':'4','restoredPrecision':'4'},
                    precise={'一跑步数':'11','二跑步数':'10','踏步高':riser,'楼梯高':rise},
                    preciseSHA256='sample')

    def test_precision_distinguishes_panel_from_business(self):
        shown=self.reading('161.90476190','3400.00000000')
        actual=self.reading('161.90000000','3399.90000000')
        self.assertEqual(height_precision(shown,3400,11,10)['result'],'business-match')
        result=height_precision(actual,3400,11,10)
        self.assertEqual(result['result'],'precision-notice')
        self.assertEqual(result['deltaMM'],-.1)
        self.assertTrue(result['matchesTwoDecimalProduct'])
        # Within the distance limit, but inconsistent with the measured riser.
        other=self.reading('161.90000000','3399.95000000')
        self.assertEqual(height_precision(other,3400,11,10)['result'],'business-mismatch')
        self.assertEqual(height_precision(actual,3400.01,11,10)['result'],'business-mismatch')

    def test_precision_requires_reliable_fields(self):
        with self.assertRaises(ValueError):
            height_precision(self.reading('161.90','3399.9000'),3400,11,10)
        with self.assertRaises(ValueError):
            height_precision(self.reading('161.90000000','3399.90000000'),3400,10,11)

    def test_ordinary_sizes_do_not_round_unresolved_dimensions(self):
        self.assertEqual(suffix(900,2300),'0923')
        self.assertEqual(suffix(3000,2400),'3024')
        self.assertIsNone(suffix(900,2350))

    def test_text_is_not_a_furniture_reference(self):
        src={'10':dict(type='AcDbMText',layer='PUB_TEXT'),'20':dict(type='AcDbBlockReference',layer='F')}
        plan=dict(layers=[dict(h=h,layer='A-家具')for h in src])
        basis=dict(layers=[dict(handle=h,layer='A-家具') for h in src])
        actions=stage_actions(plan,basis,src)
        self.assertEqual(list(actions),['10'])
        self.assertEqual(plan['layers'][0]['h'],'20')
        self.assertEqual([i['handle'] for i in basis['layers']],['20'])
        self.assertEqual(actions['10']['sourceLayer'],'PUB_TEXT')

    def test_native_attempt_is_counted_once_across_rules(self):
        step=dict(origin='automatic-native',objects=['A1'],attempt=dict(attempt=1,method='restore-total',matches=False),
                  reopened=dict(listRiseMM=3399.9,calculatedRiseMM=3400,listRiserMM=161.9,calculatedRiserMM=3400/21))
        rows={k:dict(status='failed',repairs=[step.copy()])for k in ['SE11','P06','QA06']}
        result=action_summary(rows,SimpleNamespace(sha='drawing'),lambda *args:None)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['rules'],['SE11','P06','QA06'])
        self.assertTrue(all(z['repairDecision']=='unresolved' for z in rows.values()))

    def test_removed_text_cannot_pass_source_exclusion(self):
        src={'A':dict(type='AcDbMText',layer='PUB_TEXT',bounds=[[0,0],[1,1]])}
        audit=SimpleNamespace(guard={'furnitureExclusions':{'A':dict(type='AcDbMText',
            sourceLayer='PUB_TEXT',requested='A-家具',strategy='keep-source-out-of-furniture')}},
            sha='drawing',raw={},model={},b={})
        rows={'NC13':dict(repairs=[])}
        check_layers(rows,audit,src,{},lambda *args:None)
        self.assertEqual(rows['NC13']['repairState'],'automatic-unresolved')
