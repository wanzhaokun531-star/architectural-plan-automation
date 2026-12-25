"""A frozen plan adoption does not grant permission to change its geometry or issue drawings."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_layout_adoptions import validate, changes, verify, adopt


class LayoutAdoption(unittest.TestCase):
    def setUp(self):
        self.record=dict(scope='plan-review-only',drawingSHA256='original',project='示例',
             answers={'原图':'确认本次平面采用原图三层面积及合计，报建面积另核',
                      '设备':'确认 2 组空调含客厅正面机位、3 个厨卫孔和 Y1、Y2 坡向的平面定位，机型、检修、支承、冷凝水、梁底及屋面另核',
                      '构件':'确认六柱、双跑楼梯及现有平面边线，四段墙保留原高，栏板构造和屋面另核',
                      '墙高':'保留上轮深化图二层 3200 mm，三层 3100 mm','图签':'保留项目编号待核，只出核对稿'},
             areas=['76.00','76.00','70.00'],total='222.00',
             levels=[dict(location='室外地坪',value='-0.300'),dict(location='西露台',offsetMM=-60)],
             walls=[dict(handle=str(i),floor=f,height=h) for i,(f,h) in
                    enumerate([(2,3200),(2,3200),(3,3100),(3,3100)])])
        self.rows=[dict(type='TDbWall',handle=t['handle'],wallHeight=t['height'],layer='WALL')
                   for t in self.record['walls']]
        self.rows.extend(dict(type='TDbColumn',handle='P'+str(i),layer='COL') for i in range(6))
        self.rows.extend(dict(type='AcDbBlockReference',handle='T'+str(i),layer='PUB_TITLE',
                        blockPosition=[i,100],blockTexts=list(changes(self.record))+['待核']) for i in range(3))
        sheets=[dict(areaTexts=['本层建筑面积：'+area+'㎡'],
                     titleblockAttributes={'工程名称':'示例','项目编号值':'待核'}) for area in self.record['areas']]
        sheets[0]['areaTexts'].append('总建筑面积：222.00㎡')
        depth=dict(titleAndArea=dict(sheets=sheets),kitchenBathHoles=[1,2,3],
                   drainageZones=[dict(outlet='Y1'),dict(outlet='Y2')],stairs=[1,2,3],
                   topFloorStairToRoof=True)
        self.basis=dict(constructionDepth=depth,indoorAC=dict(systems=[1,2],slots=[1,2],
                      frontTrials=[dict(floor=1,name='客厅')]),
                      wallHeights=dict(floors=[dict(floor=i,walls=[w for w in self.record['walls']
                                                                 if w['floor']==i]) for i in (2,3)]))

    def test_bound_scope(self):
        validate(self.record,self.basis,self.rows)
        for key in self.record['answers']:
            trial=deepcopy(self.record)
            trial['answers'][key]+='，取消'
            with self.assertRaises(ValueError):
                validate(trial,self.basis,self.rows)
        for key,value in [('total','222.01'),('project','另一项目'),('walls',self.record['walls'][:3])]:
            with self.assertRaises(ValueError):
                validate(dict(self.record,**{key:value}),self.basis,self.rows)

    def test_wrong_height_or_count(self):
        self.rows[0]['wallHeight']=3100
        with self.assertRaises(ValueError):
            validate(self.record,self.basis,self.rows)
        self.rows[0]['wallHeight']=3200
        self.basis['indoorAC']['systems'].pop()
        with self.assertRaises(ValueError):
            validate(self.record,self.basis,self.rows)

    def test_review_does_not_accept_stale_or_altered_drawing(self):
        ref=dict(recordSHA256='note')
        with patch('plan_layout_adoptions.reference',return_value=(self.record,self.basis,self.rows)):
            with self.assertRaises(ValueError):
                verify(ref,'source',self.rows)
            current=deepcopy(self.rows)
            for frame in current[-3:]:
                frame['blockTexts']=list(changes(self.record).values())+['待核']
            result=verify(ref,'source',current)
            self.assertEqual(result['scope'],'plan-review-only')
            self.assertEqual(result['retained'],10)
            current[0]['wallHeight']=3000
            with self.assertRaises(ValueError):
                verify(ref,'source',current)

    def test_unrelated_pending_survives(self):
        self.record['pending']=[dict(object='原图',question='面积')]
        p0=dict(sourceSHA256='source',pendingDecisions=self.record['pending']+[dict(object='另案')])
        with patch('plan_layout_adoptions.reference',return_value=(self.record,self.basis,self.rows)):
            with self.assertRaises(ValueError):
                adopt({},self.basis,p0)
        self.assertEqual(len(p0['pendingDecisions']),2)
