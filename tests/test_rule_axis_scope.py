"""Offline checks of normal, source-bound plan evidence."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_axis_scope import (axis_instances, inventory, translation, wall_sets, registry,
                             bathroom_entries, perimeter)


class ScopeTests(unittest.TestCase):
    def test_closed_dote_is_not_a_retired_axis(self):
        src = {'p':dict(type='AcDbPolyline', layer='DOTE', geometry=dict(closed=True,
                    visibleForPlot=False,vertices=[[0,0],[10,0],[10,10],[0,10]]))}
        self.assertEqual(inventory(src,set(),[])['p']['role'],'closed-contour')
        self.assertEqual(inventory(src,{'p'},[]),{})

    def test_fold_needs_real_leg(self):
        model = dict(line=dict(type='AcDbLine',layer='A-DOTE',vertices=[[10,0],[10,8]]),
                     leg=dict(type='AcDbLine',layer='A-AXIS',vertices=[[10,9],[10,8]]),
                     label=dict(type='TDbAxisLabelSet',grips=[[10,9]],parts=[dict(kind='text',value='2')]))
        axis = dict(key='top',number='2',view=1,anchor=[10,8],foldAt=[10,9])
        audit = SimpleNamespace(model=model,guard=dict(floors=[dict(bounds=[[0,0],[20,20]],view=1)]),
                                b=dict(axes=[axis]))
        links = dict(top='label')
        observed,errors,unclear = axis_instances(audit,links)
        self.assertFalse(errors or unclear)
        self.assertEqual(observed['label']['leader'],'leg')
        self.assertEqual(observed['label']['anchor'],[10,8])
        del model['leg']
        self.assertEqual(axis_instances(audit,links)[1],['label'])

    def test_registration_needs_noncollinear_anchors(self):
        here = {(0,0):('a','start'),(0,10):('a','end'),(0,20):('b','start')}
        self.assertIsNone(translation(here,here))
        here[10,10] = ('c','end')
        ref = {(x+5,y+8):r for (x,y),r in here.items()}
        self.assertEqual(translation(ref,here)['toCommon'],[1,0,0,1,5,8])

    def test_same_number_at_two_sites_is_not_partial(self):
        walls = {'A':dict(type='TDbWall',wallStart=[0,0],wallEnd=[0,10]),
                 'B':dict(type='TDbWall',wallStart=[0,0],wallEnd=[10,0])}
        pts = {(0,0):('A','start'),(0,10):('A','end'),(10,0):('B','end')}
        scope = dict(registration={'1':translation(pts,pts)},mode='explicit',referenceFloor='1')
        audit = SimpleNamespace(raw=walls,guard=dict(floors=[dict(view=1,floor='1')]),
            b=dict(wallHeights=dict(floors=[dict(floor='1',walls=[dict(handle=h) for h in walls])])))
        instances = {h:dict(view=1,segment=[[x,0],[x,10]],label='1') for h,x in [('aa',0),('bb',10)]}
        errors = []
        registry({'A27':{'status':'unverified'}},audit,walls,scope,instances,[],[],
                 lambda k,n,m,e,r,**kw:errors.extend(e))
        self.assertEqual(errors,['aa','bb'])

    def test_fence_exclusion_and_gate_pending(self):
        heights = dict(floors=[dict(floor='1',walls=[dict(handle='a'),dict(handle='b')])],
                       excludedWalls=[dict(handle='b',usage='围墙')])
        basis = dict(wallHeights=heights)
        self.assertEqual(wall_sets(basis)[0],{'1':['a']})
        src = {h:dict(type='TDbWall',handle=h,wallStart=[0,y],wallEnd=[5000,y],
                      wallLeft=120,wallRight=120) for h,y in [('a',0),('b',3000)]}
        src['gate'] = dict(type='TDbOpening',handle='gate',openingWidth=1000,
                           grips=[[1200,3000],[700,3000],[1700,3000]])
        audit = SimpleNamespace(b=basis,outer=dict(panels=[dict(result=dict(sides={}))]),raw=src,
                                guard=dict(floors=[dict(floor='1',view=1)]),ref=set(),ink={})
        rows = {'D31':dict(status='unverified')}
        measured = {}
        perimeter(rows,audit,src,{},{},lambda k,n,m,*a,**kw:measured.update(m))
        self.assertEqual(rows['D31']['status'],'pending')
        self.assertEqual(measured['floors']['1']['sourceSpan'][1],[0,0])
        self.assertIn('gate',measured['fences']['b']['openings'])

    def test_entry_door_is_checked_on_boundary(self):
        wall = dict(type='TDbWall',wallStart=[0,0],wallEnd=[0,4000],wallLeft=0,wallRight=120)
        src = dict(w=wall,d=dict(type='TDbOpening',handle='d',openingWidth=800,
                                 grips=[[60,1200],[60,800],[60,1600]]))
        room = dict(id='wet',floor='1',doors=['d'],wallHandles=['w'],mergedPartitions=[])
        audit = SimpleNamespace(p0=dict(bathroomTopology=dict(verified=True,rooms=[room])),
            raw=src,model=src,b=dict(captions=[dict(handle='d',kind='door',number='M0822')]))
        rows = {k:dict(status='unverified') for k in ('A19','D14')}
        errors = []
        bathroom_entries(rows,audit,src,lambda k,n,m,e,*a,**kw:errors.extend(e))
        self.assertEqual(errors,['d'])
        self.assertEqual(rows['A19']['status'],'unverified')
        self.assertTrue(rows['A19']['executed'])
        room['mergedPartitions'] = ['w']
        errors.clear()
        bathroom_entries(rows,audit,src,lambda k,n,m,e,*a,**kw:errors.extend(e))
        self.assertFalse(errors)
        self.assertEqual(rows['D14']['status'],'pending')
