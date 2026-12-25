"""Source-independent checks for stacked plan views and explicit wet-area evidence."""
import copy
from pathlib import Path
import sys
import unittest
from shapely.geometry import Polygon

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_source_graphics import fit_stacked_panels
from plan_depth_paper_audit import shared_axis_labels
from p1_rooms import _match_wet_cells
from p1_room_writer import normalize_depth
from unittest.mock import patch


class StackedViews(unittest.TestCase):
    def setUp(self):
        self.plan=dict(panels=[],axes=[])
        self.sheets=[]
        for i,y in enumerate([30000,0],1):
            self.sheets.append(dict(layout=str(i),drawingTitle=f'{i}层',paperSize='A2',
                bottomStripBox=[10,10,520,50],bottomStripOrientation='horizontal',mirrorToModelSpace=True))
            self.plan['panels'].append(dict(name=str(i),center=[0,y],height=370,width=460))
            for side,d in zip('NSEW',[13500,-13500,0,0]):
                self.plan['axes'].append(dict(view=i,side=side,centre=[0,y+d]))
        self.basis=dict(constructionDepth=dict(titleAndArea=dict(sheets=self.sheets)))
    def test_complete_grid_and_separate_paper(self):
        old=copy.deepcopy(self.plan)
        fit_stacked_panels(self.plan,self.basis)
        self.assertEqual(self.plan['axes'],old['axes'])
        for i,p in enumerate(self.plan['panels'],1):
            self.assertTrue(p['separateMirrors'])
            self.assertGreater(p['paperY']-p['height']/2,50)
            self.assertLess(p['paperY']+p['height']/2,415)
            for a in self.plan['axes']:
                inside=abs(a['centre'][1]-p['center'][1])+400 < p['height']*50
                self.assertEqual(inside,a['view']==i)
    def test_same_visible_bubble_in_two_layouts(self):
        rows=[dict(handle='AA',type='TDbAxisLabelSet',layer='A-AXIS',
                   parts=[dict(kind='text',bounds=[[-80,-80],[80,80]])])]
        view=dict(paperSpace=False,on=True,twist=0,nonRectClip=False,scale=.01,
                  height=250,width=400,paper=[200,200],centre=[0,0],target=[0,0],
                  frozenLayers=[],directionZ=1,clip=None)
        views={'1':[view],'2':[dict(view)]}
        self.assertEqual(shared_axis_labels(views,rows,self.sheets)[0]['objects'],['AA'])
        views['2'][0]['frozenLayers']=['A-AXIS']
        self.assertEqual(shared_axis_labels(views,rows,self.sheets),[])
        views['2'][0]=dict(view,centre=[0,40000])
        self.assertEqual(shared_axis_labels(views,rows,self.sheets),[])

    def test_do_not_guess_an_incomplete_grid(self):
        self.plan['axes'].pop()
        old=copy.deepcopy(self.plan)
        fit_stacked_panels(self.plan,self.basis)
        self.assertEqual(self.plan,old)
    def test_overlap_not_silently_clipped(self):
        self.plan['axes'][4]['centre'][1]=16400
        with self.assertRaises(ValueError):
            fit_stacked_panels(self.plan,self.basis)
    def test_preserve_explicit_paper_boxes(self):
        self.sheets[0]['viewportPaperBox']=[10,55,520,380]
        old=copy.deepcopy(self.plan)
        fit_stacked_panels(self.plan,self.basis)
        self.assertEqual(self.plan,old)


class WetCells(unittest.TestCase):
    def test_documented_cell_requires_source_geometry_and_corresponding_door(self):
        ring=[[0,0],[1000,0],[1000,2000],[0,2000]]
        zone=dict(id='wet',floor='1',sourceHandles=['A','B','C','D'],polygon=ring,quote='卫生间 门 123')
        fixture=dict(type='AcDbBlockReference',layer='平面洁具',handle='F',bounds=[[300,700],[600,900]])
        def run(poly=ring,door='123',rows=(fixture,),assigned=None):
            assigned={} if assigned is None else assigned
            with patch('p1_rooms._describe',return_value=dict(wallHandles=zone['sourceHandles'],doors=[door])):
                _match_wet_cells([('1',Polygon(poly))],{'1':()},assigned,[zone],rows,{})
            return assigned
        from collections import defaultdict
        self.assertEqual(run(assigned=defaultdict(list))[0][0][0],'region')
        self.assertFalse(run(door='456'))
        self.assertFalse(run(rows=[]))
        self.assertFalse(run(poly=ring[:3]))
        self.assertEqual(run(assigned={0:['other']}),{0:['other']})
    def test_no_interior_window_auto_exhaust(self):
        room=dict(id='room',floor='1',doors=['ABC'],polygon=[[0,0],[100,0],[100,100],[0,100]],
                  windows=[],regionEvidence=dict(region='X'),interiorWindows=[dict(wall='D',center=[50,100])])
        generated=normalize_depth({},dict(rooms=[room]))['kitchenBathHoles'][0]
        self.assertTrue(generated['pending'])
        prior=dict(code='PD1',floor='1',point=[50,100],wall='D')
        held=normalize_depth(dict(kitchenBathHoles=[prior]),dict(rooms=[room]))['kitchenBathHoles'][0]
        self.assertIn('ventConflict',held)
        self.assertEqual(prior['point'],held['point'])
