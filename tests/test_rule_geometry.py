"""Checks for model readback in the normal plan workflow."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_geometry import jamb,walls_in,overlap,gaps,strokes,check_doors

class Geometry(unittest.TestCase):
    def test_wall_axis_keeps_real_gap(self):
        self.assertEqual(gaps(0,3000,[(0,1500),(1500,3000)]),[])
        self.assertEqual(gaps(0,3000,[(0,1500),(1800,3000)]),[[1500,1800]])

    def test_jamb_measures_inner_face(self):
        def wall(a,b,bounds):
            return dict(type='TDbWall',wallStart=a,wallEnd=b,bounds=bounds,wallTotalWidth=240)
        roots={'1':wall([0,0],[3000,0],[[0,-120],[3000,120]]),
               '2':wall([0,0],[0,3000],[[-120,0],[120,3000]])}
        result=jamb([[1140,0],[240,0]],roots,walls_in(roots))
        self.assertEqual(result['clearMM'],120)
        self.assertTrue(result['matches'])
        roots['1']['wallTotalWidth']=120
        self.assertNotIn('standardMM',jamb([[1140,0],[240,0]],roots,walls_in(roots)))

    def test_overlap_distinguishes_crossing(self):
        self.assertEqual(overlap([0,0],[200,0],[150,-20],[150,10]),0)
        self.assertEqual(overlap([0,0],[200,0],[300,0],[150,0]),50)
        self.assertEqual(overlap([0,0],[200,0],[200,0],[0,0]),200)

    def test_nested_lines_keep_instance_path(self):
        entity=dict(children=[dict(children=[dict(type='AcDbLine',a=[0,0],b=[30,20])])])
        self.assertEqual(list(strokes(entity,'F')),[('F/0/0',2,[0,0],[30,20])])

    def test_no_swing_inference_without_arc(self):
        obj=dict(type='TDbOpening',grips=[[0,0],[-400,0],[400,0]],
                 parts=[dict(kind='text',value='M0822',bounds=[[-100,200],[100,450]])])
        a=SimpleNamespace(model={'F':obj},b=dict(captions=[dict(handle='F',kind='door',number='M0822',side=1)]),pdf={})
        records={}
        check_doors(a,{},lambda k,scope,data,*args:records.update({k:data}),{})
        self.assertIsNone(records['L02']['F']['opposite'])
        self.assertEqual(records['TL11'],{})
