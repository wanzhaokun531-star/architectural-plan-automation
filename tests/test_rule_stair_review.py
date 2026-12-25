"""Storey checks, using scoped readbacks without a CAD host."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_stair_review import flight_lines,rail_routes,print_check,attempt_ok,inspect_stairs,SCOPES
from rule_operations import action_summary
from rule_observations import room_preflight


class StairScope(unittest.TestCase):
    def setUp(self):
        self.calc=dict(expression='首层',hand='右',rotationDeg=0,flightRisers=[4,4],widthMM=1000,goingMM=260)
        self.bounds=[[0,0],[2100,1780]]
        self.first=dict(type='TDbLineStair',children=[
            dict(type='AcDbLine',a=[1100,y],b=[2100,y]) for y in [0,260,520]])

    def test_visible_cut_is_not_a_design_count(self):
        legs,ok=flight_lines([self.first],self.calc,self.bounds)
        self.assertTrue(ok)
        self.assertEqual(legs[0]['intervalsMM'],[260,260])
        self.calc.update(expression='中间层')
        self.assertFalse(flight_lines([self.first],self.calc,self.bounds)[1])

    def test_bad_pitch_and_wrong_side(self):
        self.first['children'][1]['a'][1]=self.first['children'][1]['b'][1]=270
        self.assertFalse(flight_lines([self.first],self.calc,self.bounds)[1])
        self.first['children'][1]['a'][1]=self.first['children'][1]['b'][1]=260
        self.calc['rotationDeg']=180
        self.assertFalse(flight_lines([self.first],self.calc,self.bounds)[1])

    def test_hidden_rail_and_door_caution(self):
        rail=dict(type='TDbHandRail',children=[dict(type='AcDbLine',a=[5,-5],b=[5,5])])
        door=dict(door='D',swingLabelCaution=['上'],traces=[dict(points=[[0,0],[10,0]],direction='上')])
        trace=rail_routes([rail],[door])['traces'][0]
        self.assertEqual(trace['railSegments'],[0])
        self.assertIsNone(trace['dynamicClearanceVerified'])
        rail['visibleForPlot']=False
        self.assertFalse(rail_routes([rail],[door])['traces'][0]['railSegments'])

    def test_print_must_match_layout_and_directions(self):
        entry=dict(layout='L',handle='S',direction='上',view='V',collisionIndices=[])
        audit=SimpleNamespace(pdf={'p':'sha'},ink=dict(verified=True,checkedLayouts=['L'],stairDirectionAudit=[entry]))
        def ok():return print_check(audit,dict(layout='L'),'S',['上'])['matched']
        self.assertTrue(ok())
        entry['collisionIndices']=[1]
        self.assertFalse(ok())
        entry.update(collisionIndices=[],layout='K')
        self.assertFalse(ok())

    def test_missing_stair_is_not_silently_skipped(self):
        config=dict(storeys=[dict(handle='S')])
        audit=SimpleNamespace(b=dict(constructionDepth=dict(returnStairDesign=config)),depth={},model={})
        rows={k:dict(status='unverified') for k in SCOPES}
        with patch('rule_stair_review.survey_objects',return_value={}):
            inspect_stairs(rows,audit,{},lambda *args:None)
        self.assertEqual(rows['SE23']['status'],'failed')
        self.assertEqual(rows['SE23']['reviewObjects'],['S'])

    def test_auxiliary_stays_separate(self):
        config=dict(storeys=[],parameters=dict(goingMM=260),auxiliary=[dict(floor=3,wallPair=['A','B'],
            landingsMM=[1000,1000],referenceIntervals=11,reason='待核高差')])
        def wall(y):return dict(type='TDbWall',wallStart=[0,y],wallEnd=[1000,y],bounds=[[0,y],[1000,y+200]])
        audit=SimpleNamespace(b=dict(constructionDepth=dict(returnStairDesign=config)),depth={},model={'A':wall(0),'B':wall(4970)})
        rows={k:dict(status='unverified') for k in SCOPES}
        seen={}
        with patch('rule_stair_review.survey_objects',return_value={}):
            inspect_stairs(rows,audit,{},lambda k,name,m,*args:seen.update({k:m}))
        self.assertEqual(next(iter(seen['SE10'].values()))['measurement']['shortfallMM'],90)
        self.assertNotIn('SE07',seen)
        self.assertNotIn('SE14',seen)

    def test_no_op_is_not_room_repair(self):
        move=dict(before=[10,20],after=[10,20])
        spec=dict(stairs=[dict(execution=dict(roomAdjustments=[move]))])
        self.assertFalse(room_preflight(SimpleNamespace(b=dict(constructionDepth=spec))))

    def test_wrong_split_cannot_borrow_precision_notice(self):
        attempt=dict(split=True,first='10',second='11',precisionNotice=True,measured=3399.9,riser=161.9)
        proof=dict(first=11,second=10,targetVerified=True,
                   precision=dict(result='precision-notice',listTotal='3399.9',listRiser='161.9'))
        self.assertFalse(attempt_ok(attempt,proof))
        attempt.update(first='11',second='10')
        self.assertTrue(attempt_ok(attempt,proof))
        self.assertFalse(attempt_ok(dict(attempt,cancelled=True),proof))
        self.assertFalse(attempt_ok(attempt,dict(proof,targetVerified=False)))

    def test_retry_record_is_distinct_from_final_outcome(self):
        last=dict(attempt=2,method='restore-riser',matches=True)
        steps=[dict(origin='automatic-native',objects=['S'],attempt=attempt,targetVerified=attempt==last,
                    stairTarget=dict(lastAttempt=last)) for attempt in
               [dict(attempt=1,method='restore-total',matches=False),last]]
        row=dict(status='partial',repairs=steps)
        summary={}
        result=action_summary({'SE07':row},SimpleNamespace(sha='sha'),lambda k,s,m,*a:summary.update(m))
        self.assertEqual(summary['SE07']['attempts'],2)
        self.assertEqual([r['outcome'] for r in result],['unresolved','target-rechecked'])
        self.assertEqual(row['repairDecision'],'target-rechecked')
