"""Ordinary source drawing, no CAD or project history required."""
from pathlib import Path
import math
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation'
sys.path.insert(0, str(ROOT/'native'))

from plan_outer_dims_profile import derive_outer_three_tier_spec, _collect_side_axis_circles
from plan_placement import terrace_edges, elevation_moves, check_elevation_moves


def line(handle, a, b, layer='ROOF'):
    return dict(type='AcDbLine', handle=handle, layer=layer, visibleForPlot=True,
                vertices=[a,b], bounds=[[min(p,q) for p,q in zip(a,b)],
                                         [max(p,q) for p,q in zip(a,b)]])


class CurrentDrawing(unittest.TestCase):
    def test_recessed_opening_and_terrace_on_one_floor(self):
        outline = [[0,0],[4000,0],[4000,1200],[8000,1200],[8000,0],
                   [12000,0],[12000,9000],[0,9000],[0,0]]
        rows = [dict(type='TDbWall', handle=str(k+1), wallStart=a, wallEnd=b,
                     wallTotalWidth=240) for k,(a,b) in enumerate(zip(outline, outline[1:]))]
        rows.extend([
            dict(type='TDbOpening',handle='F',grips=[[6000,1200],[5100,1200],[6900,1200]]),
            dict(handle='A',type='AcDbText',layer='A-房间名称',geometry={'value':'东露台'},
                 bounds=[[12900,2300],[13220,2600]]),
            line('B',[12000,0],[14500,0]), line('C',[14500,0],[14500,5500]),
            line('D',[12000,5500],[14500,5500]), line('E',[14260,240],[14260,5260]),
        ])
        spec = derive_outer_three_tier_spec(rows)
        opening,axes,total = [r['points'] for r in spec['dimensions'] if r['side']=='south']
        self.assertEqual([pt[0] for pt in opening], [0,5100,6900,12000])
        self.assertEqual(total, [[0,0],[12000,0]])
        self.assertEqual(axes[-1], total[-1])
        proof = terrace_edges(rows,[0,0,12000,9000])
        self.assertEqual(list(proof),['east'])
        self.assertEqual(proof['east']['coord'],14500)
        self.assertEqual(proof['east']['structural'],12000)

    def test_native_fold_with_straight_tail(self):
        center, bend = [-5400,2400],[-4600,1600]
        radius = 400
        delta = radius/math.sqrt(2)
        label = dict(type='TDbAxisLabelSet', handle='A', grips=[bend,center],
                     parts=[dict(kind='circle',center=center,radius=radius),
                            dict(kind='line',a=bend,b=[center[0]+delta,center[1]-delta],
                                 visibleForPlot=True)])
        actual = _collect_side_axis_circles([label, line('B',bend,[-1800,1600],'A-AXIS'),
                                            line('C',[9000,1600],[-1800,1600],'A-DOTE')],
                                           env=dict(xmin=0,xmax=9000,ymin=0,ymax=8000))
        self.assertEqual(actual['west'][0]['fold'],dict(station=1600,tail='B',axis='C'))
        self.assertEqual(actual['west'][0]['cy'],2400)

    def test_elevation_text_keeps_anchor_value_and_handle(self):
        mark = dict(handle='A',type='TDbSymbElevation',visibleForPlot=True,
                    grips=[[0,0],[300,300],[800,300],[800,400]],
                    bounds=[[-500,0],[800,750]],
                    parts=[dict(kind='text',value='-0.050',visibleForPlot=True)],
                    geometry=dict(children=[dict(children=[dict(type='AcDbText',value='-0.050',
                        height=350,position=[-500,400],visibleForPlot=True)])]))
        moves = elevation_moves([mark],[dict(a=[700,-200], b=[700,3900])],dict(pending=[]))
        self.assertEqual(moves[0]['textOffsetX'],-250)
        final = dict(mark,grips=mark['grips'][:3]+[[550,400]])
        self.assertFalse(list(check_elevation_moves(moves,[mark],[final])))


if __name__ == '__main__':
    unittest.main()
