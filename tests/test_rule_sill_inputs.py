"""Straight native openings and exterior sill reference limits."""
from pathlib import Path
import sys
import unittest

from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_sill_inputs import matches_kind, outward, separate_gap, sill_hints, wall_span


class MixedWallTests(unittest.TestCase):
    def setUp(self):
        self.wall = dict(type='TDbWall',wallStart=[0,0],wallEnd=[4000,0])

    def opening(self,a,b):
        return dict(type='TDbOpening',openingWidth=abs(b-a),
                    grips=[[(a+b)/2,0],[a,0],[b,0]])

    def test_reversed_grips_and_reversed_wall(self):
        wall = dict(self.wall,wallStart=[4000,0],wallEnd=[0,0])
        a = wall_span(self.opening(1800,200),wall)
        b = wall_span(self.opening(2140,3040),wall)
        self.assertEqual(separate_gap(b,a),340)

    def test_overlap_or_contact_not_a_clear_gap(self):
        a = wall_span(self.opening(200,1800),self.wall)
        for start in (1750,1800):
            b = wall_span(self.opening(start,3040),self.wall)
            self.assertLessEqual(separate_gap(a,b),0)

    def test_off_wall_and_group_unclassified(self):
        self.assertIsNone(wall_span(self.opening(3500,4400),self.wall))
        group = dict(self.opening(100,900),type='TDbGroupOpening')
        self.assertIsNone(wall_span(group,self.wall))

    def test_graphics_and_list_must_agree(self):
        facts = dict(sourceMatch=True,finalMatch=True,sourceList=dict(kind='窗'),
                     relabelledList=dict(kind='窗'))
        role = dict(kind='window',actual='C1518')
        self.assertTrue(matches_kind(facts,role,'window'))
        self.assertFalse(matches_kind(facts,role,'door'))
        facts['sourceList']['kind'] = '门'
        self.assertFalse(matches_kind(facts,role,'window'))


class SillDirectionTests(unittest.TestCase):
    def setUp(self):
        self.shape = dict(face=box(-120,-120,3120,3120))
        self.profile = dict(along=0,axis=0,ends=[300,1500],offsetsMM=[-120,-35,45,120])
        self.edge = dict(offsetMM=-120,side='south',bodyEdge=[[300,-120],[1500,-120]])

    def test_south_uses_near_outer_symbol_line(self):
        data = outward(self.profile,self.edge,self.shape)
        self.assertEqual(data['outwardNormal'],[0,-1])
        self.assertEqual(data['symbolToBodyMM'],85)
        self.assertNotIn('effectiveRunMM',data)

    def test_east_uses_opposite_frame_side(self):
        e = dict(offsetMM=120,side='east',bodyEdge=[[3120,300],[3120,1500]])
        p = dict(self.profile,along=1,axis=3000)
        data = outward(p,e,self.shape)
        self.assertEqual(data['outwardNormal'],[1,0])
        self.assertEqual(data['symbolToBodyMM'],75)

    def test_interior_window_and_mislabelled_side(self):
        self.assertIsNone(outward(dict(self.profile,axis=1000),self.edge,self.shape))
        self.assertIsNone(outward(self.profile,dict(self.edge,side='north'),self.shape))

    def test_extra_frame_line_requires_review(self):
        p = dict(self.profile,offsetsMM=[-120,-35,0,45,120])
        self.assertIsNone(outward(p,self.edge,self.shape))

    def test_height_alone_is_not_an_operation_or_drip_detail(self):
        self.assertEqual(sill_hints(dict(notes=['窗台高900','窗高2400'])),[])
        self.assertEqual(sill_hints(dict(notes=['平开窗','滴水做法另详'])),['notes'])
