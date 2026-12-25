import unittest
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from daily_quality import covers_offsets, fixtures, candidates
from plan_depth_paper_audit import verify_axis_ink,resolve_axis_hits
from drawing_review_host import run_review_step


class TestQuality(unittest.TestCase):
    def proof(self,x,missing=False):
        a=dict(pair=['axis_line','opening'],objects=['K','D'],values=['axis','M0924'],axisXMM=x)
        b=dict(pair=['opening','printed_ink'],objects=['D','A-DOTE'],values=['M0924','A-DOTE'],pdfPaintSequence=8)
        for h in (a,b):
            h.update(layout='B',viewports=['P'],paperBoundsMM=[0,0,9,2.5])
        def path(seq,layer,rect):
            return dict(seqno=seq,layer=layer,rect=[v*72/25.4 for v in rect],width=.1,stroke_opacity=1,type='s',items=[('l',)])
        paths=[path(j,'A-WINDOW',[j*2,0,j*2+1,2.5]) for j in range(4 if missing else 5)]
        paths.append(path(8,'A-DOTE',[x,-1,x,4]))
        verify_axis_ink([a,b],paths)
        return resolve_axis_hits([a,b],dict(locations=[dict(collisionIndices=[0,1],sheetSHA256='verified')]))

    def test_ink(self):
        self.assertEqual(len(self.proof(1.5)),0)
        self.assertEqual(len(self.proof(.75)),1)
        self.assertEqual(len(self.proof(1.01)),1)
        self.assertEqual(len(self.proof(1.5,True)),2)

    def test_provisional(self):
        rows=[dict(basis='provisional-offset',location='门廊',offsetMM=-50)]
        self.assertTrue(covers_offsets(dict(question='门廊暂降50，待核'),rows))
        self.assertFalse(covers_offsets(dict(question='门廊暂降500，待核'),rows))
        self.assertFalse(covers_offsets(dict(question='门廊暂降50，已确认'),rows))

    def test_gap(self):
        walls=[dict(type='TDbWall',wallLeft=120,wallRight=120,handle=str(i),
                    wallStart=[x,0],wallEnd=[x+800,0]) for i,x in enumerate([-800,900])]
        edge=dict(handle='e',type='AcDbPolyline',geometry=dict(visibleForPlot=True,closed=True,
                  vertices=[[0,-120],[0,120],[900,120],[900,-120]]))
        v=dict(handle='v',type='AcDbPolyline',geometry=dict(visibleForPlot=True,vertices=[[0,-120],[450,120],[900,-120]]))
        self.assertEqual(len(list(candidates(walls+[edge,v],{'0':1,'1':1}))),1)
        self.assertFalse(list(candidates(walls+[edge],{'0':1,'1':1})))
        self.assertFalse(list(candidates(walls+[edge,v],{'0':1,'1':2})))

    def test_fixture(self):
        r=dict(handle='T',blockName='abc',bounds=[[0,0],[450,720]],type='AcDbBlockReference',grips=[[10000,10000]],
               geometry=dict(visibleForPlot=True,children=[dict(type='AcDbArc')]*5))
        hint=dict(handle='T',blockName='abc',sourceSHA256='sha',role='toilet',bounds=r['bounds'],reason='source')
        self.assertEqual(fixtures([r],[hint],'sha')['T'],[225,360])
        with self.assertRaises(ValueError):
            fixtures([r],[hint],'other')
        r['geometry']['isDynamicBlock']=True
        with self.assertRaises(ValueError):
            fixtures([r],[hint],'sha')

    def test_wet_room_prep_rechecks_fixture_bindings(self):
        from p1_rooms import analyze_from_evidence
        with self.assertRaises(ValueError):
            analyze_from_evidence([dict(type='AcDbBlockReference',handle='T',blockName='X',
                bounds=[[0,0],[420,740]],geometry=dict(isDynamicBlock=True))],
                dict(sourceSHA256='source',fixtureAnchors=[dict(handle='T',sourceSHA256='source',role='toilet')]))

    def test_no_combined_repair(self):
        with self.assertRaises(ValueError):
            run_review_step(None,None,'read-0',paired_layouts=['B'],repairs='patch')
