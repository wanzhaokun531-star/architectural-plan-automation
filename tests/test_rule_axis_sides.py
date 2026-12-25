"""Small geometry cases for retained stations and opposite-side evidence."""
from pathlib import Path
import sys
import unittest

from shapely.geometry import Polygon, box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_axis_sides import near_pairs, opposite_region, opposite_cues, retain_line, side_stations


class SideTests(unittest.TestCase):
    def setUp(self):
        self.axis = dict(along=0,station=7,anchor=[14,7],segment=[[6,7],[14,7]],line='D')
        self.shape = Polygon([(0,0),(10,0),(10,7),(6,7),(6,5),(0,5)])
        self.cells = [(self.shape, [dict(name='门面')])]

    def test_actual_setback(self):
        result = opposite_region(self.axis,self.shape,self.shape.boundary,self.cells)
        self.assertEqual(result['kind'],'setback')
        self.assertEqual(result['lengthMM'],6)
        self.assertEqual(result['insideMM'],0)

    def test_unlabelled_cell_is_not_empty_space(self):
        area = box(0,0,6,10)
        result = opposite_region(self.axis,area,area.boundary,[(area,[])])
        self.assertEqual(result['kind'],'unresolved')
        self.assertEqual(result['insideMM'],6)

    def test_occupied_side_and_reversed_segment(self):
        area = box(0,0,6,10)
        x = dict(self.axis,segment=self.axis['segment'][::-1])
        self.assertEqual(opposite_region(x,area,area.boundary,[(area,['卧室'])])['kind'],'occupied')
        self.assertTrue(retain_line(x['segment'],[dict(a=[6,7],b=[14,7])]))
        self.assertFalse(retain_line(x['segment'],[dict(a=[0,7],b=[14,7])]))

    def test_collinear_wall_is_not_an_open_projection(self):
        area = box(0,0,6,7)
        self.assertEqual(opposite_region(self.axis,area,area.boundary,[(area,['客厅'])])['kind'],
                         'unresolved')

    def test_hidden_circle_keeps_its_own_stations(self):
        chains = {(1,'east'):[dict(handle='E',valid=True,expected=[0,7,9],actual=[0,7,9])],
                  (1,'west'):[dict(handle='W',valid=True,expected=[0,9],actual=[0,9])]}
        result = side_stations(chains,1,0,7)
        self.assertEqual(result['east']['actualIndices'],[1])
        self.assertEqual(result['west']['expectedIndices'],[])
        chains[1,'west'][0]['expected'] = [0,7]
        result = side_stations(chains,1,0,7)
        self.assertNotEqual(result['west']['expectedIndices'],result['west']['actualIndices'])

    def test_dangling_arm_is_reported(self):
        model = {'T':dict(type='AcDbLine',layer='A-AXIS',vertices=[[-3,7],[-5,7]]),
                 'M':dict(type='AcDbLine',layer='A-DOTE',vertices=[[6,3],[6,8]])}
        extra,hints = opposite_cues(self.axis,dict(stop=[6,7],limit=[0,7]),model,{})
        self.assertEqual(extra,['T'])
        self.assertFalse(hints)

    def test_overlapping_circles_only_compare_same_side(self):
        rows = [dict(view=1,side='north',along=1,station=i*700,line=str(i),handle=str(i),leader=None)
                for i in range(2)]
        model = {str(i):dict(parts=[dict(kind='circle',radius=400,center=[i*700,5000],
                                         visibleForPlot=True)]) for i in range(2)}
        self.assertEqual(next(near_pairs(rows,model))[2]['circleClearanceMM'],-100)
        rows[1]['side'] = 'south'
        self.assertEqual(list(near_pairs(rows,model)),[])
