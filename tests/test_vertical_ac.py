"""Cross-storey selection must work without project matches, room names or handles."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

from shapely.geometry import box
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
from ac_vertical import align, readback
from plan_layout_adoptions import match_rebuilt_columns


class Vertical(unittest.TestCase):
    def setUp(self):
        self.data = dict(systems=[{'rooms':[{'name':n}]} for n in ('餐厅','卧室','书房','儿童房')],
                         slots={},floorOrigins={'1':[31000,2100],'2':[2100,-41250],'3':[-20000,18000]})

    def option(self,index,level,station,*,wall='outside',y=0,normal=(0,1),rank=1):
        name = str((index,level,station,wall,y,normal))
        self.data['slots'][name]={}
        x0,y0=self.data['floorOrigins'][str(level)]
        x=x0+station
        y+=y0
        return SimpleNamespace(slot=name,system=index,floor=str(level),rank=rank,
            choice=dict(wall=wall,hole=[x,y],normal=normal),frame=box(x-450,y+180,x+450,y+500))

    def choose(self,groups,traces=(),freeze=False):
        self.report={}
        return align([g[0] for g in groups],groups,self.data,1,300,self.report,traces,freeze=freeze)

    def test_common_alternative_across_three_floors(self):
        groups=[[self.option(i,i+1,x),self.option(i,i+1,1700)] for i,x in enumerate([600,3000,4000])]
        self.assertEqual(self.choose(groups),[g[1] for g in groups])
        self.assertEqual(len(self.report['verticalAlignment']['pairs']),2)

    def test_locked_and_fixed_anchor(self):
        l,alt,h=self.option(0,1,1000),self.option(0,1,1600),self.option(1,2,1600)
        self.data['systems'][0]['locked']=True
        self.assertIs(self.choose([[l,alt],[h]])[0],l)
        self.data['systems'][0].clear()
        self.assertIs(self.choose([[l,alt],[h]],freeze=True)[0],l)
        self.assertIs(self.choose([[l,alt],[h]])[0],alt)
        self.data['slots'][l.slot]['confirmed']=True
        self.assertIs(self.choose([[l,alt],[h]])[0],l)

    def test_adjacent_planes_and_no_origin(self):
        lo=self.option(0,1,1000)
        for level,kwargs in [(2,dict(y=350)),(2,dict(normal=(0,-1))),(3,{})]:
            self.choose([[lo],[self.option(1,level,1000,**kwargs)]])
            self.assertFalse(self.report['verticalAlignment']['pairs'])
        hi=self.option(1,2,1000)
        del self.data['floorOrigins']['2']
        self.choose([[lo],[hi]])
        self.assertFalse(self.report['verticalAlignment']['pairs'])
        self.assertTrue(self.report['verticalAlignment']['unpaired'])

    def test_only_one_match_and_clearance(self):
        lo,hi,close,nearby=self.option(0,1,800),self.option(1,2,3600),self.option(1,2,800),self.option(2,2,1600)
        self.assertIs(self.choose([[lo],[hi,close],[nearby]])[1],hi)
        self.assertEqual(len(self.report['verticalAlignment']['pairs']),1)

    def test_real_wall_extent_reduces_offset(self):
        lo,hi,near=self.option(0,1,500),self.option(1,2,3900),self.option(1,2,1700)
        traces=[dict(index=i,walls=[dict(wall='outside',normal=[0,1],interval=[x,x+4200])])
                for i,x in enumerate([31000,2100])]
        self.assertIs(self.choose([[lo],[hi,near]],traces)[1],near)
        pair=self.report['verticalAlignment']['pairs'][0]
        self.assertEqual((pair['beforeMM'],pair['offsetMM']),(3400,1200))
        self.assertFalse(pair['aligned'])

    def test_readback_independent_drift(self):
        lo,hi=self.option(0,1,500),self.option(1,2,500)
        self.choose([[lo],[hi]])
        measured=[dict(slot=o.slot,block=i) for i,o in enumerate((lo,hi))]
        frames={0:lo.frame,1:hi.frame}
        errors=[]
        check=lambda:readback(self.report['verticalAlignment'],measured,frames,self.data,1,errors)
        self.assertEqual(check()['pairs'][0]['measuredOffsetMM'],0)
        self.assertEqual(errors,[])
        frames[1]=self.option(1,2,520).frame
        check()
        self.assertEqual(len(errors),1)
        del frames[1]
        check()
        self.assertEqual(len(errors),2)

    def test_same_facade_only(self):
        lo,hi=self.option(0,1,500),self.option(1,2,880)
        for candidate in [self.option(1,2,500,rank=2),self.option(1,2,500,wall='different')]:
            self.assertIs(self.choose([[lo],[hi,candidate]])[1],hi)

    def test_exact_column_rebinding(self):
        a=dict(type='TDbColumn',layer='A-COLUMN',handle='1',bounds=[[0,0],[400,400]])
        b=dict(a,handle='2')
        self.assertEqual(match_rebuilt_columns({'1':a},{'2':b})[1],{'1':'2'})
        with self.assertRaises(ValueError):
            match_rebuilt_columns({'1':a},{'2':dict(b,bounds=[[1,0],[401,400]])})
