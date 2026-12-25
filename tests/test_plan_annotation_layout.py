"""Ordinary, new-plan requests. This file does not load prior project decisions."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(ROOT/'native'))

from plan_annotation_layout import place_dimension_text, route_pd1
from plan_project_objects import support_groups, zero_assignments
from plan_source_graphics import _separate_sheet_edges


class CurrentPlanLayout(unittest.TestCase):
    def test_adjacent_mirrored_frames_leave_axis_circles_visible(self):
        data,plans,views = [],[],[]
        for i,(origin,lo,hi,bottom,top) in enumerate([
                (-9000,-8000,21000,-7500,19800),
                (-49100,-41000,-14000,-40600,-14800),
                (-84000,-76000,-49600,-74000,-50200)]):
            sheet = dict(mirrorToModelSpace=True,modelOrigin=[0,origin])
            data.append(dict(fl=str(i),name=str(i),sheet=sheet))
            plans.append(dict(name=str(i),center=[0,(lo+hi)/2]))
            views.append(dict(floor=str(i),layout=str(i),paperSize='A2',scale=100,
                              contentBounds=[1000,bottom,46000,top],modelViewport=[0,lo,47000,hi]))
        report = dict(views=views,pending=[])
        _separate_sheet_edges(data,dict(panels=plans),report)
        y = data[1]['sheet']['modelOrigin'][1]
        self.assertFalse(report['pending'])
        self.assertLess(y+42000,views[0]['modelViewport'][1])
        self.assertGreater(y,views[2]['modelViewport'][3])
        for view in views:
            self.assertLess(view['modelViewport'][1],view['contentBounds'][1])
            self.assertGreater(view['modelViewport'][3],view['contentBounds'][3])

    def test_segment_text_keeps_points_and_user_overrides(self):
        opening = dict(key='1-south-t1',tier=1,floor='1',side='south',role='opening',
                       orientation='horizontal',points=[[0,0],[1800,0],[3600,0]])
        axes = dict(key='1-south-t2',tier=2,floor='1',side='south',points=[[0,0],[900,0],[3600,0]])
        plan = dict(axes=[],dimensions=[deepcopy(opening),axes])
        basis = deepcopy(plan)
        evidence = {}
        place_dimension_text(plan,basis,evidence)
        shifts = plan['dimensions'][0]['textAlongMM']
        self.assertEqual(shifts,basis['dimensions'][0]['textAlongMM'])
        self.assertEqual(shifts[1],0)
        self.assertTrue(336<abs(shifts[0])<900-336)
        self.assertEqual(plan['dimensions'][0]['points'],opening['points'])
        plan['dimensions'][0]['textAlongMM']=[450,0]
        place_dimension_text(plan,basis,evidence)
        self.assertEqual(plan['dimensions'][0]['textAlongMM'],[450,0])

    def test_room_window_has_no_saved_leader(self):
        from shapely.geometry import LineString, box
        win = dict(handle='W',center=[0,1600],segment=[[0,1200],[0,2000]],usable=True,wall='B')
        room = dict(id='1-bath',floor='1',center=[1300,1600],windows=[win],doors=['D'],
                    polygon=[[0,0],[2600,0],[2600,3200],[0,3200]],interiors=[])
        plan = dict(lines=[dict(a=[-2000,300],b=[2000,300])],
                    captions=[dict(handle='W',endpoints=win['segment'],number='LC0818',side=-1)])
        basis = dict(constructionDepth=dict(kitchenBathHoles=[]))
        report = {'pending':[]}
        with patch('p1_rooms.analyze_from_evidence',return_value=dict(rooms=[room])):
            route_pd1(plan,basis,[],{},report)
            hole, = basis['constructionDepth']['kitchenBathHoles']
            self.assertEqual(hole['point'],win['center'])
            self.assertEqual(hole['windowHandle'],'W')
            self.assertGreater(LineString(hole['leader']).distance(box(-490,1182,-240,2018)),60)
            self.assertGreater(abs(hole['leader'][1][1]-plan['lines'][0]['a'][1]),210)
            layout = deepcopy(hole['leader'])
            route_pd1(plan,basis,[],{},report)
            self.assertEqual(basis['constructionDepth']['kitchenBathHoles'][0]['leader'],layout)

            # On a fresh order, reserve the outdoor unit on the previously preferred side.
            x,y = layout[1]
            frame = box(x-280,y-430,x+280,y+430)
            basis['constructionDepth']['kitchenBathHoles'] = []
            with patch('plan_annotation_layout._ac_occupancy',return_value=([frame],[])):
                route_pd1(plan,basis,[],{},report)
            revised, = basis['constructionDepth']['kitchenBathHoles']
            self.assertEqual(revised['point'],win['center'])
            self.assertNotEqual(revised['leader'][1],layout[1])
            self.assertGreater(LineString(revised['leader']).distance(frame),100)

    def test_planar_support_requires_bays_not_just_a_roof_edge(self):
        rows,regs = [],[]
        for f,layer in enumerate(('STEP','ROOF','ROOF'),1):
            y = f*24000
            regs.append(dict(floor=f,bounds=[-500,y-2000,8000,y+5000],origin=[0,y]))
            for x in (1000,4000,7000):
                rows.append(dict(type='TDbWall',wallTotalWidth=240,layer='WALL',handle=f'{f}w{x}',
                                 wallStart=[x,y],wallEnd=[x,y+4000],bounds=[[x-120,y],[x+120,y+4000]]))
                a,b,c,d = x-300,y-1600,x+300,y-1000
                rows.append(dict(type='AcDbPolyline',closed=True,layer=layer,handle=f'{f}p{x}',
                                 bounds=[[a,b],[c,d]],vertices=[[a,b],[c,b],[c,d],[a,d]]))
            links = [(1300,3700),(4300,6700)] if f<3 else [(700,7300)]
            lines = [[[x,y-1600],[z,y-1600]] for x,z in links]
            lines.extend([[[x,y-1000],[x,y-120]] for x in (700,7300)])
            rows.extend(dict(handle=f'{f}l{i}',type='AcDbLine',vertices=e,bounds=e,layer=layer)
                        for i,e in enumerate(lines))
        found = support_groups(rows,regs)
        self.assertEqual([(p['floor'],p['coord']) for p in found],[('1',22700),('2',46700)])
        self.assertEqual(len(found[0]['wallHandles']),3)

    def test_only_an_attached_landscape_segment_is_assigned(self):
        rows = [dict(type='AcDbLine',handle=h,layer=layer,aci=4,vertices=pts,bounds=pts)
                for h,layer,pts in [('a','LANDSCAPE',[[0,0],[800,0]]),
                                    ('b','0',[[800,0],[800,600]]),('c','0',[[900,0],[900,600]])]]
        result = list(zero_assignments(rows,[{'rows':rows}],set(),lambda r:''))
        self.assertEqual([(r['handle'],target) for r,target,*_ in result],[('b','LANDSCAPE')])


if __name__=='__main__':
    unittest.main()
