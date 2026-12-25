"""Targeted stage 3 readback and local repair checks."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_joint_review import examine
from rule_sheet_evidence import local_chain
from rule_axis_sides import opposite_cues
from source_edge_check import check_apertures, face_matches, check_survivor
from plan_drawing_scope import local_operations,local_result
from rule_operations import action_summary


def line(y):
    return dict(type='AcDbLine',vertices=[[0,y],[100,y]],layer='0',visibleForPlot=True)


def opening(y):
    return dict(type='TDbOpening',parts=[dict(kind='line',a=[0,y],b=[100,y])])


def review(old,new):
    audit=SimpleNamespace(model=new,raw=new,guard={},ref=set(),account={})
    rows={k:dict(status='partial') for k in ('NC07','NC18','NC19')}
    seen={}
    def emit(keys,scope,data,*args,**kwargs):
        seen[scope]=data
    examine(audit,rows,old,emit,{})
    return rows,seen


class Readback(unittest.TestCase):
    def test_same_handles_separated_and_new_pair(self):
        rows,seen=review(dict(A=line(0),B=line(0),C=line(50)),
                         dict(A=line(0),B=line(50),C=line(50)))
        self.assertEqual(rows['NC07']['reviewObjects'],['B:0 ↔ C:0'])
        self.assertEqual(rows['NC18']['reviewObjects'],['B','C'])
        self.assertEqual([x['result'] for x in seen['collinear-source-pairs']['pairs']],
                         ['separated-on-reopen','new-overlap'])

    def test_native_opening_changes_position(self):
        before=dict(A=line(0),B=line(20),W=opening(0))
        rows,seen=review(before,dict(before,W=opening(20)))
        self.assertEqual(rows['NC19']['reviewObjects'],['B'])
        item=seen['source-versus-opening']
        self.assertEqual(item['hits'][0]['finalOverlapMM'],0)
        self.assertEqual(item['currentHits'][0]['result'],'new-overlap')

    def test_lost_nested_path_stays_pending(self):
        block=dict(type='AcDbBlockReference',layer='A-家具',children=[
            dict(type='AcDbBlockReference',children=[line(0)])])
        rows,seen=review(dict(A=block,W=opening(0)),dict(A=dict(block,children=[]),W=opening(0)))
        hit=seen['source-versus-opening']['hits'][0]
        self.assertEqual((hit['path'],hit['result']),('A/0/0:0','unresolved-path'))
        self.assertEqual(rows['NC18']['reviewObjects'],['A'])

    def test_survivor_z_must_match(self):
        pair=dict(keep='A',drop='B',originalLayer='0',targetLayer='0',ends=[[0,0,0],[100,0,0]])
        self.assertFalse(check_survivor(pair,dict(A=line(0),B=line(0)),
                         dict(A=dict(line(0),vertices=[[0,0,1],[100,0,1]]))))

    def test_absent_frozen_door(self):
        audit=SimpleNamespace(model={},b={},guard={'jambTargets':{'D':dict(mode='measure')}},
                              dims={},pdf={},ref=set())
        errors={}
        check_apertures(audit,{}, {},lambda k,s,m,e,*args,**kw:errors.update({s:e}),{})
        self.assertEqual(errors['jamb-on-reopen'],['D'])

    def test_equal_clearance_changed_face(self):
        bound=dict(host='A',neighbour='B',width=240,face=20,edge=140,clearMM=120)
        self.assertTrue(face_matches(bound,bound))
        self.assertFalse(face_matches(bound,dict(bound,face=30,edge=150)))

    def test_axis_beyond_opposite_limit(self):
        x=dict(along=0,station=0,line='A')
        region=dict(stop=[0,0],limit=[50,0])
        model={'B':dict(line(0),layer='A-DOTE',vertices=[[80,0],[100,0]])}
        self.assertEqual(opposite_cues(x,region,model,set()),([],[]))

    def test_local_dimension_rejects_override_and_wrong_text(self):
        p,q=[0,0],[100,0]
        spec=dict(points=[p,q])
        seg=dict(measurement=100,textOverride='',segIndex=0,textParts=[dict(value='100')])
        dim=dict(type='TDbDimension2',grips=[[0,100],[100,100],p,q,[50,100]],dimensionSegments=[seg])
        self.assertEqual(local_chain(dim,spec,p,q),'verified')
        seg['textOverride']='100'
        self.assertEqual(local_chain(dim,spec,p,q),'segment-value')
        seg.update(textOverride='',textParts=[dict(value='110')])
        self.assertEqual(local_chain(dim,spec,p,q),'printed-value')


class Local(unittest.TestCase):
    def test_one_target_per_property(self):
        layer=['layer','A','AcDbLine','A-DOTE']
        axes=[['column-axis','C','TDbColumn',k,20,30] for k in (0,1)]
        ops,held=local_operations([layer,layer,*axes,layer[:3]+['A-AXIS']])
        self.assertEqual(ops,axes)
        self.assertEqual(len(held),1)

    def test_layer_target_rechecked(self):
        op=['layer','A','AcDbLine','A-DOTE']
        before=dict(A=line(0))
        self.assertFalse(local_result(op,before,before))
        self.assertTrue(local_result(op,before,dict(A=dict(line(0),layer='A-DOTE'))))

    def test_caption_must_reach_target(self):
        def doc(x):
            return dict(A=dict(type='TDbOpening',parts=[dict(kind='text',value='M1',bounds=[[x,0],[x+5,3]])]))
        op=['caption','A','TDbOpening',10,0]
        self.assertTrue(local_result(op,doc(0),doc(10)))
        self.assertFalse(local_result(op,doc(0),doc(5)))

    def test_missing_column_axis(self):
        op=['column-axis','C','TDbColumn',1,20,30]
        old=dict(C=dict(type='TDbColumn'))
        self.assertFalse(local_result(op,old,old))
        self.assertTrue(local_result(op,old,dict(old,L=dict(line(30),layer='A-DOTE'))))

    def test_repaired_elevation_requires_print(self):
        for hits,state in [(None,'unverified'),([1],'unresolved'),([],'target-rechecked')]:
            check=dict(handle='E',positionAndAnchorMatched=True,printHits=hits)
            step=dict(origin='approved-local-repair',objects=['E'],elevationRecheck=[check])
            row=dict(status='partial',repairs=[step])
            action_summary({'P06':row},SimpleNamespace(sha='s'),lambda *a,**kw:None)
            self.assertEqual(row['repairDecision'],state)
