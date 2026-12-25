"""Focused coverage of actual dimension stations and the per-project caption controls."""
import sys
import unittest
from pathlib import Path
from shapely import STRtree
from shapely.geometry import LineString, box
from shapely.affinity import translate

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_joint_captions import _solve
from plan_opening_clearance import _trial_window
from plan_drawing_scope import _review_roof_trial
from plan_step_dimensions import _discover, _measure, _proposals
from plan_local_stations import _local_component


def entry():
    def edge(h,y):
        return dict(type='AcDbLine',handle=h,layer='STEP',geometry=dict(a=[300,y],b=[2900,y]))
    def turn(h,x):
        return dict(type='AcDbPolyline',layer='STEP',handle=h,geometry=dict(closed=True,
            vertices=[[x,50],[x+500,50],[x+500,610],[x,610]]))
    rows = [edge('S',50),edge('T',330),turn('L',-200),turn('R',2900),
            dict(type='TDbWall',handle='W',wallStart=[0,2450],wallEnd=[3200,2450],
                 bounds=[[0,2350],[3200,2550]])]
    caps = [dict(kind='door',handle='D',endpoints=[[700,2450],[2500,2450]])]
    return rows,{r['handle']:'A-室外构件' for r in rows[:-1]},caps


class StepAndCaptionLayout(unittest.TestCase):
    def test_step_dimensions_come_from_the_wall_face_and_treads(self):
        rows,layers,caps = entry()
        report = dict(openingFacts=[dict(handle='D',floor='1',hostSide='exterior')])
        step, = _discover(rows,layers,caps,report)
        axis,sign,data,refs = _measure(step,rows,layers,caps)
        self.assertEqual(refs['landingWall'],'W')
        self.assertEqual(data,dict(widthMM=2600,treadWidthMM=280,landingDepthMM=1740,treadLines=2,risers=3))
        step.update(data)
        widths,depths = _proposals(axis,sign,step,'entry',1)
        for d in [widths[0],depths[0]]:
            self.assertEqual((d['scale'],d['fixedExtLen']),(75,500))
            self.assertTrue(_local_component(d['points'],d['offset'],[],[step]))

    def test_step_needs_both_sides(self):
        rows,layers,caps = entry()
        rows.pop(2)
        self.assertFalse(_discover(rows,layers,caps,dict(openingFacts=[dict(handle='D',floor='1',hostSide='exterior')])))

    def test_three_doors_on_one_landing(self):
        specs = [(box(-350,0,350,250),0,900),(box(-410,-770,-160,10),1,800),
                 (box(-350,-1120,350,-870),0,900)]
        axis = LineString([(625,-2000),(625,600)])
        wall = box(420,-5,600,400)
        _,offsets,center,edges,gaps = _solve(specs,STRtree([]),STRtree([axis,wall]),100)
        self.assertEqual(center,1)
        self.assertGreaterEqual(min(gaps),15)
        self.assertGreaterEqual(max(gaps),100)
        for (area,direction,_),v in zip(specs,offsets):
            moved = translate(area,xoff=v if direction==0 else 0,yoff=v if direction==1 else 0)
            self.assertGreaterEqual(min(moved.distance(axis),moved.distance(wall)),15)

    def test_window_requires_bound_approval_and_reopened_roof_lines(self):
        base = dict(sourceSHA256='F'*64)
        c = dict(kind='window',handle='A',side=1,edgeClearanceMM=120,number='LC0815')
        auth = dict(handle='A',sourceSHA256=base['sourceSHA256'],approved=True,
                    approvedMM=465,number='LC0815',authorization='本单试排')
        roots = {k:dict(type='AcDbLine',layer='A-屋面',vertices=[[0,y],[1400,y]])
                 for k,y in [('B',-190),('C',20)]}
        intervals = [dict(handle=h,blocked=[v['vertices'][0][1]-420,v['vertices'][0][1]+420])
                     for h,v in roots.items()]
        area = box(210,-420,460,420)
        ink = STRtree([LineString(v['vertices']) for v in roots.values()])
        args = (c,800,1,area,intervals,set(roots),ink,[],[],base)
        self.assertIsNone(_trial_window(None,*args))
        move = _trial_window(auth,*args)
        self.assertEqual(move['modelUnits'],465)
        base['windowRoofTrial']=dict(auth,side=1)
        c['approvedAlong']=move
        _review_roof_trial(c,base,roots,area,translate(area,yoff=465),1,[0,0],800)
        with self.assertRaises(ValueError):
            _review_roof_trial(c,base,roots,area,translate(area,yoff=460),1,[0,0],800)


if __name__=='__main__':
    unittest.main()
