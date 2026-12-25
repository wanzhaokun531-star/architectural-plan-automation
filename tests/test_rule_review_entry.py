"""Stage 2 replay should use the same verified generation entry as the final review."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

skill = Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(skill/'native'))
from rule_execution_contract import load_rule_contract
from rule_action_plan import mode_action_plan
from rule_observations import review_entry


class ReviewEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = load_rule_contract(skill)

    def setUp(self):
        self.saved = mode_action_plan('generate',self.policy)
        self.generated = dict(entrySHA256='linked',masterSHA256=self.policy['masterSHA256'])
        self.writer = Path('job/writer')
        for name,value in [('read',self.saved),('digest','linked')]:
            stub = patch('rule_observations.'+name,return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def test_preserves_generation_witnesses_without_write_authority(self):
        self.saved['sourceDimensionWitnesses'] = {'D24':['opening'],'D30':['chain']}
        self.saved['rules']['D24'].update(handlerIdentity='SourcePlan.Dimension',applicability='required')
        first,meta = review_entry(self.policy,self.generated,self.writer)
        replay,note = review_entry(self.policy,self.generated,self.writer,replay=True)
        self.assertEqual(first,replay)
        self.assertEqual(note['origin'],'generation-receipt')
        self.assertFalse(note['writeAuthorized'])
        self.assertEqual(replay['rules']['D24']['handlerIdentity'],'SourcePlan.Dimension')
        self.assertEqual(replay['sourceDimensionWitnesses'],self.saved['sourceDimensionWitnesses'])

    def test_changed_receipt_cannot_supply_a_handler(self):
        with self.assertRaises(ValueError):
            review_entry(self.policy,dict(self.generated,entrySHA256='changed'),self.writer,replay=True)

    def test_different_catalog_is_historical_only(self):
        self.saved['catalogSHA256'] = 'previous'
        with self.assertRaises(ValueError):
            review_entry(self.policy,self.generated,self.writer)
        result,note = review_entry(self.policy,self.generated,self.writer,replay=True)
        self.assertEqual(note['origin'],'historical-policy-review-only')
        self.assertEqual(result['mode'],'revise')
        self.assertEqual(result['catalogSHA256'],self.policy['catalogSHA256'])

    def test_partial_entry_cannot_look_complete(self):
        del self.saved['rules']['D30']
        with self.assertRaises(ValueError):
            review_entry(self.policy,self.generated,self.writer,replay=True)

    def test_no_generation_does_not_imply_generate(self):
        result,note = review_entry(self.policy,{},None,replay=True)
        self.assertEqual(note['origin'],'review-only')
        self.assertIsNone(note['linkedEntrySHA256'])
        self.assertEqual(result['mode'],'revise')


class AttentionTests(unittest.TestCase):
    def test_only_both_visible_pairs_are_listed(self):
        from plan_job_review import rule_attention
        pairs = [dict(bothVisible=True,paths=['A:0','B:1']),dict(bothVisible=False,paths=['C:0','D:1'])]
        row = dict(status='pending',reason='review',events=[
            dict(check='collinear-source-pairs',measurement=dict(pairs=pairs))])
        self.assertEqual(rule_attention(dict(records={'NC07':row}))[0]['objects'],['A:0 ↔ B:1'])

    def test_shared_stair_review_is_only_a_floor_scope(self):
        from plan_job_review import rule_attention
        row = dict(status='pending',reason='review',executionScope='storey-readback',
                   terminalCheck=dict(affected=[3,3],objects=['other-stair']))
        item, = rule_attention(dict(records=dict(SE01=row)))
        self.assertEqual(item['objects'],['3层（共用楼梯核查范围）'])
        row['reviewObjects'] = ['primary-evidence']
        self.assertEqual(rule_attention(dict(records=dict(SE01=row)))[0]['objects'],['primary-evidence'])
