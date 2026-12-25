"""Focused current-drawing checks. No stored project positions or past reviews."""
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_placement import elevation_moves, check_elevation_moves
from plan_opening_clearance import place_opening_numbers
from plan_caption_review import _flip_geometry


class OpeningClearance(unittest.TestCase):
    def test_window_uses_own_exterior_and_current_obstacle(self):
        c = dict(handle='W',kind='window',number='LC1815',endpoints=[[0,0],[1800,0]],view=1)
        row = dict(handle='W',type='TDbOpening',bounds=[[0,-120],[1800,120]],
                   geometry=dict(children=[dict(type='AcDbLine',a=[0,-120],b=[1800,-120])]))
        beam = dict(handle='B',type='AcDbLine',bounds=[[490,-900],[490,-120]],layer='DETAIL',
                    geometry=dict(type='AcDbLine',a=[490,-900],b=[490,-120]))
        plan = dict(captions=[c])
        basis = dict(captions=[dict(c)],layouts=['plan'],constructionDepth={})
        report = dict(pending=[],views=[dict(floor='1',layout='plan')])
        with patch('ac_placement.floor_model',return_value=([box(0,0,1800,3000)],)):
            place_opening_numbers(plan,basis,[row,beam],{},report)
        self.assertEqual(c,basis['captions'][0])
        self.assertEqual(c['side'],-1)
        self.assertEqual(c['approvedAlong']['other'],'B')
        self.assertTrue(100<=c['approvedAlong']['modelUnits']<=480)
        self.assertEqual(c['endpoints'],[[0,0],[1800,0]])
        self.assertFalse(report['pending'])

    def test_swing_crosses_opposite_trial(self):
        r = dict(handle='A',type='TDbOpening',grips=[[450,0],[0,0],[900,0]],
                 parts=[dict(kind='arc',middle=[900-900/math.sqrt(2),900/math.sqrt(2)]),
                        dict(kind='line',a=[0,0],b=[900,0],visibleForPlot=True),
                        dict(kind='text',value='M0924',bounds=[[70,-490],[830,-240]])])
        source = dict(geometry=dict(children=[dict(type='AcDbArc',center=[900,0],radius=900,
                                                  a=[900,900],sweep=math.pi/2)]))
        wall = dict(grips=[[0,0],[900,0]],bounds=[[0,-120],[900,120]])
        side,area,blocked = _flip_geometry(r,source,dict(number='M0924',endpoints=r['grips'][1:]),[wall])
        self.assertEqual(side,1)
        self.assertEqual(area.bounds,(70,240,830,490))
        self.assertIn('开启弧',blocked)

    def test_elevation_lifts_only_text_past_horizontal_axis(self):
        mark = dict(handle='E',type='TDbSymbElevation',visibleForPlot=True,
                    grips=[[0,0],[300,300],[800,300],[800,405]],bounds=[[-300,0],[800,755]],
                    parts=[dict(kind='text',value='3.600',bounds=[[-200,405],[770,755]],visibleForPlot=True)],
                    geometry=dict(children=[dict(children=[dict(type='AcDbText',value='3.600',
                        height=350,position=[-200,405],visibleForPlot=True)])]))
        moves = elevation_moves([mark],[dict(a=[-1000,520],b=[1800,520])],dict(pending=[]))
        self.assertEqual(moves[0]['textOffsetX'],0)
        self.assertEqual(moves[0]['textOffsetY'],265)
        actual = dict(mark,grips=mark['grips'][:3]+[[800,670]],
                      parts=[dict(mark['parts'][0],bounds=[[-200,670],[770,1020]])])
        self.assertFalse(list(check_elevation_moves(moves,[mark],[actual])))
        self.assertEqual(actual['grips'][0],mark['grips'][0])


if __name__=='__main__':
    unittest.main()
