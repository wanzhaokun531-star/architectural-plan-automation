"""Section evidence must come from native tread strokes and independently bound regions."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_section_index import flight_bands, common_cut, locate_region, detail_hints


class StairCutTests(unittest.TestCase):
    def setUp(self):
        self.stair = dict(type='TDbRectStair',layer='STAIR',
                          parts=[dict(kind='line',layer='STAIR',a=[0,y],b=[1000,y])
                                 for y in (0,260,520,780)])
        self.dims = dict(widthMM=1000,goingMM=260)
        self.route = [[[500,-100],[500,800]]]
        self.box = [[0,-500],[2100,1000]]

    def bands(self):
        return flight_bands(self.stair,self.dims,self.route,self.box)

    def test_cut_clear_of_native_arrow(self):
        found = common_cut({'one':self.bands(),'two':self.bands()})
        self.assertEqual(found['commonMM'],250)
        self.assertEqual(found['hits']['two']['partIndices'],[0,1,2,3])

    def test_shared_envelope_without_shared_flight(self):
        west = self.bands()
        east = [dict(west[0],span=[1100,2100],routes=[1600])]
        self.assertIsNone(common_cut({'one':west,'two':east}))

    def test_missing_tread_and_off_layer(self):
        self.stair['parts'][1]['visibleForPlot'] = False
        self.stair['parts'][2]['layer'] = 'DIM'
        self.assertEqual(self.bands(),[])

    def test_excludes_single_landing_and_wrong_pitch(self):
        self.dims['goingMM'] = 250
        self.assertEqual(self.bands(),[])

    def test_requires_route_in_same_flight(self):
        self.route = [[[1600,-100],[1600,800]]]
        self.assertEqual(self.bands(),[])

    def test_transverse_orientation(self):
        for p in self.stair['parts']:
            p['a'].reverse()
            p['b'].reverse()
        self.route = [[[-100,500],[800,500]]]
        self.assertEqual(common_cut({'one':self.bands()})['axis'],1)


class DetailTests(unittest.TestCase):
    def setUp(self):
        self.room = dict(id='B1',floor=1,sourceHandles=['A'],expected={'PD1':1},
                         polygon=[[0,0],[2000,0],[2000,1000],[0,1000]])
        self.leader = dict(code='PD1',point=[0,500],wall='A',floor='1')
        self.bound = [dict(wall='A',floor=1,leader=[[0,500],[-500,500]])]

    def test_missing_host_needs_real_placement(self):
        self.assertIsNone(locate_region([self.room],self.leader,[]))
        self.assertEqual(locate_region([self.room],self.leader,self.bound),('1/B1','pd1Placement'))
        self.bound[0]['leader'][0] = [0,600]
        self.assertIsNone(locate_region([self.room],self.leader,self.bound))

    def test_duplicate_region_unresolved(self):
        other = dict(self.room,id='B2')
        self.assertIsNone(locate_region([self.room,other],self.leader,self.bound))

    def test_host_choice_not_overridden(self):
        self.room['hostWallsByCode'] = {'PD1':['B']}
        self.assertIsNone(locate_region([self.room],self.leader,self.bound))

    def test_sheet_number_and_hole_code_are_not_detail_targets(self):
        data = dict(areas=['详见 source-pairs.json'],sheet=dict(layout='建施-B01',code='PD1'),
                    sheetGraphics=dict(pageDetails=[]))
        self.assertEqual(detail_hints(data),[])
        data['sheet']['detailNumber'] = 'A3'
        data['notes'] = ['详见建施-09']
        self.assertEqual(detail_hints(data),['notes','sheet'])
