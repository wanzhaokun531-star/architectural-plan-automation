"""Focused checks for the normal native survey and caption trial path."""
from pathlib import Path
import math
import sys
import unittest

from shapely import STRtree
from shapely.geometry import LineString,box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
from plan_opening_facts import swing, _partition
from plan_door_pair_trial import _trial
from p0_openings import inventory


def wall(handle, a,b):
    return dict(type='TDbWall',handle=handle,wallLeft=100,wallRight=100,wallHeight=3300,wallBase=0,
                grips=[a,b],wallStart=a,wallEnd=b,
                bounds=[[min(a[i],b[i])-100*(a[i]==b[i]) for i in range(2)],
                        [max(a[i],b[i])+100*(a[i]==b[i]) for i in range(2)]])


class NativeOpeningCases(unittest.TestCase):
    def test_swing_and_slide_are_separate(self):
        row=dict(type='TDbOpening',openingKind='门',grips=[[400,0],[0,0],[800,0]],
                 geometry=dict(children=[dict(type='AcDbArc',center=[0,0],a=[800,0],b=[0,800],
                                              radius=800,sweep=math.pi/2)]))
        self.assertEqual(swing(row)['normal'],[0,1])
        self.assertEqual(swing(row)['captionSide'],-1)
        self.assertIsNone(swing(dict(row,geometry={})))

    def test_cross_with_closed_named_rooms(self):
        rows=[wall('S',[0,0],[8000,0]),wall('N',[0,8000],[8000,8000]),
              wall('W',[0,0],[0,8000]),wall('E',[8000,0],[8000,8000]),
              wall('X',[0,4000],[8000,4000]),wall('Y',[4000,0],[4000,8000])]
        for i,name in enumerate(('卧室','书房')):
            rows.append(dict(type='AcDbText',handle=str(i),layer='A-房间名称',
                             geometry=dict(position=[2200+4000*i,6500],value=name)))
        rows.append(dict(type='TDbOpening',handle='A',openingKind='窗',
                         grips=[[1800,8000],[1300,8000],[2300,8000]]))
        self.assertEqual(inventory(rows)['A']['side'],'exterior')

    def test_partition_keeps_signed_baseline(self):
        ends=[[40,1500],[3000,1500]]
        grid=[dict(direction='y',station=0,handles=['S'])]
        dims=[dict(orientation='vertical',points=[[0,0],[0,4000]])]
        args=(dict(handle='W',wallUsage='内墙'),ends,0,120)
        lines=[dict(handle='a',vertices=[[0,0],[4000,0]])]
        env=box(0,0,4000,4000)
        self.assertTrue(_partition(*args,lines,grid,dims,env)[0])
        lines.append(dict(handle='b',vertices=ends))
        self.assertFalse(_partition(*args,lines,grid,dims,env)[0])

    def test_shift_keeps_face_and_clear_axis(self):
        original=box(-390,240,390,490)
        peer=STRtree([box(-450,250,-200,1000)])
        obstacles=STRtree([LineString([(670,-100),(670,1000)])])
        _,delta,rect,gap,solid=_trial(original,0,900,peer,obstacles,100)
        self.assertGreater(delta,0)
        self.assertEqual(rect.bounds[1],original.bounds[1])
        self.assertGreater(min(gap,solid),0)


if __name__=='__main__':
    unittest.main()
