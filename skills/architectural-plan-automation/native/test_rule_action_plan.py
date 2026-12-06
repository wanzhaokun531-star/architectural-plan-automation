import unittest
from rule_action_plan import mode_action_plan, execution_blockers


def row(action,state='active'):
    return dict(action=action,declaredAction=action,state=state)


class ActionPlanTests(unittest.TestCase):
    def test_full_route_requires_scheduled_common_obligations(self):
        contract={'masterSHA256':'m','catalogSHA256':'c','rules':{
            key:row('changed') for key in ('L08','N06','Y10','B04','SE02','Y09','NC08','NC17','D23','S01')}}
        plan=mode_action_plan('generate',contract)
        self.assertEqual({r['ruleId'] for r in execution_blockers(plan)},set(contract['rules']))

    def test_furniture_inspection_is_read_only_and_does_not_claim_write_coverage(self):
        plan=mode_action_plan('furniture-normalize',self.contract,configuration={'furnitureInspect':'1'})
        self.assertTrue(plan['readOnlyForPlanRules'])
        self.assertEqual(execution_blockers(plan),[])

    def setUp(self):
        self.contract={'masterSHA256':'master','catalogSHA256':'catalog','rules':{
            'A14':row('changed'),'D09':row('changed'),'Y01':row('template-rule-pending-runtime'),
            'Y07':row('projection-frame'),'Y10':row('current-plan-final-readback'),
            'S01':row('current-plan-final-readback'),'C19':row('deferred-project-input'),
            'W01':row('none','paused'),'T03':row('plan-host-verification'),
            'A99':row('not-reviewed'),'G09':row('current-plan-final-readback'),
        }}

    def test_explicit_user_targets_before_their_affected_step(self):
        plan=mode_action_plan('generate',self.contract,target_rules='A14,D09 Y01',steps='axis-and-perimeter')
        for code in ('A14','D09','Y01'):
            self.assertEqual(plan['rules'][code]['applicability'],'required')
            self.assertIsNone(plan['rules'][code]['handlerIdentity'])
            self.assertIn(code,[r['ruleId'] for r in plan['pendingBeforeWrite']])
        self.assertFalse(plan['hardBlockAllModes'])
        self.assertIsNone(plan['allRulesPassed'])

    def test_mode_flags_and_proof_plot_never_schedule_building_writes(self):
        for mode,config in [('elevation-proof-plot',{}),('building-axis-inspect',{}),('wall-height',{'wallInspect':'1'}),
                            ('joint-annotations',{'jointInspect':'1'}),('typography-finalize',{'typographyInspect':'1'})]:
            with self.subTest(mode=mode):
                plan=mode_action_plan(mode,self.contract,target_rules=['A14'],configuration=config)
                self.assertEqual(plan['pendingBeforeWrite'],[])
                self.assertEqual(plan['rules']['A14']['applicability'],'observe')
                self.assertEqual(plan['scheduledSteps'],[])

    def test_conditional_or_manual_rules_do_not_become_universal_blockers(self):
        self.contract['rules']['D12']=row('scope-policy-pending-runtime')
        general=mode_action_plan('generate',self.contract)
        self.assertEqual(general['rules']['D12']['applicability'],'unknown')
        self.assertEqual(general['rules']['C19']['applicability'],'unknown')
        self.assertNotIn('D12',[r['ruleId'] for r in general['pendingBeforeWrite']])
        self.assertIn('A14',[r['ruleId'] for r in general['pendingBeforeWrite']])
        scoped=mode_action_plan('wall-height',self.contract,target_rules=['C19','W01','T03','missing'])
        self.assertEqual(scoped['requestedRulesOutsideCatalog'],['missing'])
        self.assertEqual(scoped['requestedPausedOrRetired'],['W01'])
        self.assertEqual({r['ruleId'] for r in scoped['pendingBeforeWrite']},{'C19','T03'})
        self.assertIn('调度位置',scoped['rules']['T03']['pendingReason'])

    def test_source_registration_is_pair_specific_and_never_an_execution_claim(self):
        self.contract['rules']['A99']=row('current-plan-final-readback')
        plan=mode_action_plan('template-finalize',self.contract)
        self.assertEqual(plan['rules']['Y10']['handlerIdentity'],'current-plan-final-readback')
        self.assertEqual(plan['rules']['A99']['mappingStatus'],'native-handler-unconfirmed')
        self.assertFalse(plan['knownCoverage']['executionObserved'])
        self.assertTrue(all(r['executed'] is None for r in plan['rules'].values()))
        self.assertFalse(mode_action_plan('unknown-mode',self.contract)['knownMode'])

    def test_full_route_exposes_conditional_gaps_in_areas_core_and_interior_policy(self):
        self.contract['rules'].update({'S05':row('changed'),'SE21':row('changed'),'D12':row('scope-policy-pending-runtime')})
        result=mode_action_plan('generate',self.contract)
        conditional={r['ruleId']:r for r in result['conditionalBeforeWrite']}
        for key in ('S05','SE21','D12'):
            self.assertEqual(conditional[key]['applicability'],'unknown')
            self.assertTrue(conditional[key]['steps'])
            self.assertNotIn(key,[r['ruleId'] for r in result['pendingBeforeWrite']])

    def test_every_write_enforces_required_gaps_without_formal_or_requested_flags(self):
        self.contract['rules']['G06']=row('changed')
        for config in ({},{'delivery':'draft'},{'strictRuleExecution':'0'}):
            plan=mode_action_plan('revise',self.contract,configuration=config)
            self.assertIn('G06',{r['ruleId'] for r in execution_blockers(plan)})
        self.assertEqual(execution_blockers(mode_action_plan('audit',self.contract)),[])

    def test_unknown_and_paused_write_targets_cannot_silently_disappear(self):
        plan=mode_action_plan('wall-height',self.contract,target_rules=['missing','W01'])
        self.assertEqual({r['ruleId'] for r in execution_blockers(plan)},{'missing','W01'})
        self.assertEqual(execution_blockers(mode_action_plan('unknown-mode',self.contract))[0]['ruleId'],'ENTRY')

    def test_column_and_design_probes_that_write_are_not_readonly(self):
        for mode in ('column-probe','design-source-probe'):
            plan=mode_action_plan(mode,self.contract)
            self.assertFalse(plan['readOnlyForPlanRules'])
        self.assertTrue(mode_action_plan('column-probe',self.contract,configuration={'columnInspectOnly':'1'})['readOnlyForPlanRules'])
