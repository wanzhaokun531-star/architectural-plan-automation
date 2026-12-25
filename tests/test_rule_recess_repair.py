from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_recess_repair import derive_returns, matches_return
from rule_sheet_evidence import check_returns,contour
from plan_local_stations import _local_dimension
from plan_physical_checks import prepare_physical


def example():
    pts=[(0,0),(7600,0),(7600,6600),(4200,6600),(4200,2400),(0,2400)]
    rows=[dict(handle=str(i),type='TDbWall',wallStart=p,wallEnd=q,layer='WALL',wallLeft=100,wallRight=100)
          for i,(p,q) in enumerate(zip(pts,pts[1:]+pts[:1]))]
    floor=dict(floor='1',view=1,layout='S',bounds=[[-4000,-4000],[12000,12000]])
    plan=dict(captions=[],rooms=[],dimensions=[dict(key='m',role='axes',floor='1',points=[[0,0],[7600,0]],
              offset=-3400,baseline=[0,-3400],orientation='horizontal')])
    basis=dict(dimensions=list(plan['dimensions']),constructionDepth={},sourceGuard=dict(mmPerUnit=1,floors=[floor]),
               wallHeights=dict(floors=[dict(floor='1',walls=rows)]))
    return plan,basis,rows


def native(d):
    a,b=d['points']
    x,y=d['baseline']
    v=int(abs(a[0]-b[0])+abs(a[1]-b[1]))
    return dict(type='TDbDimension2',layer='PUB_DIM',grips=[[x,y],[x+b[0]-a[0],y+b[1]-a[1]],a,b,[x,y]],
        dimensionValues=[v],dimensionScale=75,dimensionFixedExtOn=True,dimensionFixedExtLen=500,
        dimensionSegments=[dict(segIndex=0,measurement=v,textOverride='',textParts=[dict(value=str(v))])])


class Recess(unittest.TestCase):
    def setUp(self):
        self.plan,self.basis,self.rows=example()
        self.model={r['handle']:r for r in self.rows}

    def prepare(self):
        log=derive_returns(self.plan,self.basis,self.rows)
        self.assertEqual([x['status'] for x in log],['prepared','no-safe-position'])
        prepare_physical(self.plan,self.basis,self.rows)
        return self.plan['dimensions'][-1]

    def test_repeat_and_reopen(self):
        d=self.prepare()
        self.assertEqual([x['status'] for x in derive_returns(self.plan,self.basis,self.rows)],
                         ['existing-local','no-safe-position'])
        self.assertTrue(_local_dimension(native(d),[],[],[d],self.model))
        self.rows[3]['wallRight']=0
        self.assertFalse(_local_dimension(native(d),[],[],[d],self.model))
        with self.assertRaisesRegex(ValueError,'凹角'):
            prepare_physical(self.plan,self.basis,self.rows)

    def test_protect_leader(self):
        self.basis['constructionDepth']['kitchenBathHoles']=[
            dict(code='PD',wallHandle='3',leader=[[4200,3600],[2500,3800]])]
        log=derive_returns(self.plan,self.basis,self.rows)
        self.assertEqual(log[0]['contacts']['PD/3'],10)
        self.assertEqual(self.plan['dimensions'][-1]['recessHosts'],['4'])

    def test_projected_or_inward_not_adopted(self):
        d=self.prepare()
        d['offset']=-d['offset']
        d['baseline'][0]=4200-d['offset']
        self.assertFalse(matches_return(d,self.model,self.model))

    @patch('rule_plan_labels.layouts_for',return_value=['S'])
    def test_recheck_per_object(self,views):
        d=self.prepare()
        obj=native(d)
        audit=SimpleNamespace(b=self.basis,dims={'D':obj},raw=self.model,sha='test',pdf=True,
            ink=dict(verified=True,checkedLayouts=['S'],collisions=[]),label_inputs={})
        shape=contour(self.model,self.model)
        def check():
            out=dict(D07=dict(status='unverified',repairs=[]))
            check_returns(out,audit,{'1':(shape,shape)},{d['key']:'D'},lambda *args,**kw:None)
            self.assertEqual(out['D07']['status'],'pending')  # adjacent leg remains open
            return out['D07']['repairs'][0]['rechecked']
        self.assertTrue(check())
        audit.ink['checkedLayouts']=['other']
        self.assertFalse(check())
        audit.ink['checkedLayouts']=['S']
        obj['dimensionSegments'][0]['textOverride']='4200'
        self.assertFalse(check())
        obj['dimensionSegments'][0]['textOverride']=''
        audit.dims['D2']=native(d)
        self.basis['dimensions'].append(dict(d,key='duplicate'))
        self.assertFalse(check())

    def test_missing_reopen_contour_stays_pending(self):
        shape=contour(self.model,self.model)
        audit=SimpleNamespace(b=self.basis)
        out=dict(D07=dict(status='unverified',repairs=[]))
        check_returns(out,audit,{},{},lambda *args,**kw:None,[('1',shape)])
        self.assertEqual(len(out['D07']['reviewObjects']),2)
        self.assertEqual(out['D07']['status'],'pending')
