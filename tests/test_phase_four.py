"""Regression cases for the permanent drawing and readback path."""
from pathlib import Path
import sys
import unittest
from shapely.geometry import box
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
from p0_equipment import cabinet_sections
from p2_ac_review import audit_outdoors
from plan_depth_rainwater import extract_rainwater_pipes


class Services(unittest.TestCase):
    def test_panel_instance_paths(self):
        for rotate in (False,True):
            for mirror in (False,True):
                with self.subTest(rotate=rotate,mirror=mirror):
                    def transform(x,y):
                        if mirror:
                            x=-x
                        if rotate:
                            x,y=-y,x
                        return (x+22000,y-57000)
                    points=[transform(x,y) for x,y in ((0,0),(600,0),(600,3130),(0,3130))]
                    a,b=transform(0,0),transform(4000,4200)
                    cell=box(*a,*b)
                    parts=[dict(vertices=points,closed=True),dict(a=points[2],b=points[0]),
                           dict(a=points[1],b=points[3])]
                    row=dict(handle='11',type='AcDbBlockReference',blockName='*U23',
                             geometry=dict(children=[dict(children=parts)]))
                    [(panel,proof)]=cabinet_sections(row,cell)
                    self.assertEqual(proof['evidence']['depthMM'],600)
                    self.assertFalse(proof['evidence']['heightKnown'])
                    self.assertEqual(panel.area,600*3130)
                    parts[2]['visibleForPlot']=False
                    self.assertFalse(cabinet_sections(row,cell))

    def test_clearance_boundary_without_rounding(self):
        def frame(h,x):
            return dict(handle=h,floor='1',acParts=[dict(closed=True,
                points=[[x,0],[x+900,0],[x+900,320],[x,320]])])
        for minimum,gap,want in [(300,300,True),(300,299.999,False),(450,300,False),(450,450,True)]:
            with self.subTest(minimum=minimum,gap=gap):
                evidence=audit_outdoors([],dict(outdoorClearanceMM=minimum),
                                        [frame('a',0),frame('b',900+gap)])
                self.assertEqual(evidence['pairs'][0]['passed'],want)
                self.assertEqual(evidence['verified'],want)

    def test_model_annotations_only(self):
        rows=[dict(type='AcDbBlockReference',blockTexts=['Y1','Y2'],layer=layer)
              for layer in ('A-图例','A-图框','A-表格')]
        rows.extend([dict(type='TDbSymbComposing',parts=[dict(value='Y1')],space='paper'),
                     dict(type='TDbSymbComposing',parts=[dict(value='Y1')],visibleForPlot=False),
                     dict(type='TDbSymbComposing',parts=[dict(value='Y2')],handle='B')])
        self.assertEqual([p['handle'] for p in extract_rainwater_pipes(rows)],['B'])

    def test_missing_rain_circle_even_with_matching_legend(self):
        from plan_depth_rainwater import _physical_pipes
        spec=dict(rainwaterPipes=[dict(tag='Y1',floor=1,point=[10,20],radiusMM=55)])
        legend=dict(handle='d',layer='A-表格',type='AcDbBlockReference',blockTexts=['Y1'])
        leader=dict(handle='t',layer='A-雨水立管',type='TDbSymbComposing',
                    parts=[dict(value='Y1')],grips=[[10,20]])
        circle=dict(handle='p',layer='A-雨水立管',type='AcDbCircle',bounds=[[-45,-35],[65,75]])
        for objects,expected in (([legend,leader,circle],True),([legend,leader],False),
                                 ([legend,circle],False),([leader,circle,dict(circle,handle='b')],False)):
            labels=extract_rainwater_pipes(objects)
            self.assertEqual(not _physical_pipes(objects,labels,spec),expected)

    def test_room_excludes_level_and_slope(self):
        from plan_label_clearance import _scene, _touches, _room_box
        scene=_scene(dict(datums=[dict(point=[100,200])]),[],
                     dict(constructionDepth=dict(drainageZones=[
                         dict(arrowStart=[2200,400],arrowEnd=[3500,200])])))
        for center,conflict in [([580,680],True),([2100,350],True),([5000,900],False)]:
            self.assertEqual(_touches(scene,_room_box(center,'阳台'),8),conflict)

    def test_no_cross_diagonal_no_assumed_cabinet(self):
        for points in ([[0,0],[600,0],[600,3000],[0,3000]],
                       [[0,0],[600,0],[650,3000],[0,3000]]):
            parts=[dict(vertices=points,closed=True),dict(a=points[2],b=points[0])]
            row=dict(type='AcDbBlockReference',handle='F',geometry=dict(children=parts))
            self.assertEqual(cabinet_sections(row,box(0,0,5000,5000)),[])
            parts.append(dict(a=points[1],b=points[3]))
            self.assertEqual(cabinet_sections(row,box(-2000,-2000,7000,7000)),[])

    def test_room_move_does_not_cross_partial_partition(self):
        from unittest.mock import patch
        from shapely import STRtree
        from plan_label_clearance import _rooms
        job=dict(h='R',center=[0,0],name='玄关',floor=1)
        label=dict(handle='R',type='AcDbText',layer='PUB_TEXT',geometry=dict(value='玄关'))
        wall=dict(handle='W',type='TDbWall',wallStart=[-1000,100],wallEnd=[1000,100])
        scene=STRtree([box(-1500,-650,1500,150)])
        with patch('ac_placement.floor_model',return_value=([box(-2000,-1800,2000,2400)],)):
            _rooms(dict(rooms=[job]),{},[label,wall],scene,dict(pending=[]))
        self.assertLess(job['center'][1],-650)

    def test_local_column_text_keeps_face_points(self):
        from plan_components import column_sections
        def sample(levels):
            vertices=[[0,0],[400,0],[400,390],[0,390]]
            geometry=dict(closed=True,vertices=vertices,bulges=[0]*4)
            row=dict(handle='R',bounds=[[0,0],[400,390]],geometry=geometry)
            plan=dict(dimensions=[],datums=levels,
                      columnReplacements=[dict(handle='R',center=[200,195],width=400,deep=390)])
            basis=dict(dimensions=[],constructionDepth=dict(outdoorSteps=[
                dict(floor=1,point=[0,-600],endPoint=[0,800],widthMM=3000)]))
            column_sections(plan,basis,{'1':[row]},[dict(floor=1,view=1)])
            self.assertEqual(plan['dimensions'],basis['dimensions'])
            return plan['dimensions'][1]
        free=sample([])
        blocked=sample([dict(floor=1,point=[-1850,465])])
        self.assertEqual(free['points'],blocked['points'])
        self.assertEqual(free['offset'],500)
        self.assertEqual(blocked['offset'],275)
        self.assertEqual(sample([dict(floor=2,point=[-1850,465])]),free)
