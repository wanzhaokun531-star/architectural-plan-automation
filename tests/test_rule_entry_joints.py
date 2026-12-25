"""Target the single-rise entry evidence, without a CAD session."""
import copy
from pathlib import Path
import sys
import unittest
from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_entry_joints import arrow_strip, body_limits, linked_segment, same_limits, strip_edges


class EntranceJointTests(unittest.TestCase):
    def setUp(self):
        self.wall = dict(type='TDbWall',wallStart=[0,0],wallEnd=[3000,0],
                         wallLeft=120,wallRight=120,wallTotalWidth=240)
        self.door = dict(type='TDbOpening',openingWidth=1000,grips=[[1000,0],[500,0],[1500,0]])
        self.shape = dict(axis=box(0,0,3000,3000),face=box(-120,-120,3120,3120))
        self.p = body_limits(self.door,self.wall,self.shape)
        self.line = [[800,-1050],[800,-260]]
        self.arrow = dict(type='TDbSymbArrow',grips=self.line)
        self.strip = arrow_strip(self.p,self.arrow,self.line)

    def test_faces_and_reversal(self):
        self.assertEqual(self.p['inner'][0],[500,120])
        self.assertEqual(self.p['outer'][1],(1500,-120))
        reversed_wall = dict(self.wall,wallEnd=[0,0],wallStart=[3000,0])
        self.assertTrue(same_limits(self.p,body_limits(self.door,reversed_wall,self.shape)))

    def test_moved_and_unseated_span(self):
        door = dict(self.door,grips=[[1100,0],[600,0],[1600,0]])
        self.assertFalse(same_limits(self.p,body_limits(door,self.wall,self.shape)))
        self.assertIsNone(body_limits(self.door,dict(self.wall,wallStart=[700,0]),self.shape))

    def test_unconfirmed_wall_profile(self):
        self.assertIsNone(body_limits(self.door,dict(self.wall,wallRight=80),self.shape))

    def test_vertical_west_wall(self):
        door = dict(self.door,grips=[[0,1000],[0,500],[0,1500]])
        p = body_limits(door,dict(self.wall,wallEnd=[0,3000]),self.shape)
        line = [[-1050,600],[-260,600]]
        self.assertEqual(arrow_strip(p,dict(self.arrow,grips=line),line).bounds,(-1050,500,-120,1500))

    def test_wrong_way_or_unbound_arrow(self):
        line = self.line[::-1]
        self.assertIsNone(arrow_strip(self.p,dict(self.arrow,grips=line),line))
        self.assertIsNone(arrow_strip(self.p,self.arrow,[[900,-1050],[900,-260]]))

    def test_off_centre_stroke_and_guide(self):
        line = dict(type='AcDbLine',layer='STAIR',vertices=[[1400,-600],[1800,-600]])
        model = dict(A=line,B=dict(line,layer='A-DOTE'),C=dict(line,visibleForPlot=False))
        original = copy.deepcopy(model)
        result = strip_edges(model,self.strip,set())
        self.assertEqual(list(result['candidates']),['A:0'])
        self.assertEqual(list(result['guides']),['B:0'])
        self.assertEqual(model,original)

    def test_closing_segment_and_reference(self):
        poly = dict(type='AcDbPolyline',closed=True,vertices=[[100,-500],[100,-1400],
                                                              [1800,-1400],[1800,-500]])
        result = strip_edges(dict(A=poly,B=poly),self.strip,{'B'})
        self.assertEqual(list(result['candidates']),['A:3'])

    def test_same_number_elsewhere_is_not_a_station(self):
        seg = dict(chainHandle='D',segIndex=0,measurement=1000,textParts=[dict(value='1000')])
        dim = dict(type='TDbDimension2',grips=[[],[],[500,0],[1500,0]],dimensionSegments=[seg])
        chain = dict(D=dict(role='opening',floor='1',side='south',stationMatch=True))
        self.assertTrue(linked_segment(self.p,'1',dict(D=dim),chain))
        dim['grips'][2:] = [[500,2000],[1500,2000]]
        self.assertIsNone(linked_segment(self.p,'1',dict(D=dim),chain))
