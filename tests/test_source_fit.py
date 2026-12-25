"""Reversible door transforms, clear-face stairs and signed trial offsets."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_components import _project, door_check
from plan_runtime_identity import digest
from p0_datums import _supported
from return_stairs import configure_stack, dimensions, placement


class SourceFit(unittest.TestCase):
    def test_both_hinge_and_swing_with_obstacle(self):
        door=dict(type='TDbOpening', handle='D', grips=[[0,530],[0,130],[0,930]],
                  bounds=[[-760,130],[0,930]],geometry=dict(type='AcDbArc',
                  center=[0,910],a=[-760,910],b=[0,150],radius=760))
        rows=[dict(type='TDbWall',handle='H',wallStart=[0,0],wallEnd=[0,1900],wallTotalWidth=200),
              dict(type='TDbWall',handle='W',wallStart=[-1100,0],wallEnd=[1100,0],
                   wallLeft=100,wallRight=100),
              dict(type='AcDbBlockReference',handle='B',bounds=[[600,940],[800,1600]])]
        self.assertEqual(door_check(_project(door,[0,70],True),rows)['obstacles'],['B'])
        changed=_project(door,[0,70],True,True)
        state=door_check(changed,rows)
        self.assertEqual((state['jambMM'],state['openTo'],state['obstacles']),(100,'east',[]))
        self.assertEqual(changed['bounds'],[[0,200],[760,1000]])
        self.assertEqual(_project(changed,[0,-70],True,True),door)
        self.assertEqual(door['grips'][0],[0,530])

    def test_offset_not_portable(self):
        src={'H':dict(type='TDbText',geometry=dict(value='层高：3700')),
             'J':dict(type='TDbText',geometry=dict(value='层高：3600'))}
        with tempfile.TemporaryDirectory() as td:
            note=Path(td)/'brief.json'
            raw=dict(floor=2,location='东阳台',value='3.650',point=[50,60],offsetMM=-50,heightRefs=['H','J'])
            quote='阳台和露台暂降 50 mm'
            note.write_text(json.dumps(dict(sourceSHA256='a',scope='核对稿',quote=quote,items=[raw])),encoding='utf8')
            item=dict(raw,basis='provisional-offset',sourceSHA256='a',quote=quote,
                      recordFile=str(note),recordSHA256=digest(note))
            ok=lambda t:_supported(t,Decimal('3.650'),{},src,'a')
            self.assertTrue(ok(item))
            for mutation in [dict(sourceSHA256='b'),dict(location='北阳台'),dict(point=[80,60]),
                             dict(offsetMM=-60),dict(quote=quote+'，取消'),dict(heightRefs=['J','H'])]:
                self.assertFalse(ok(dict(item,**mutation)))
            src['H']['geometry']['value']='层高：3600'
            self.assertFalse(ok(item))
            src['H']['geometry']['value']='层高：3700'
            note.write_text('{}',encoding='utf8')
            self.assertFalse(ok(item))

    def test_stacked_well_and_height_conflict(self):
        rows={str(i):dict(type='TDbWall',handle=str(i),wallLeft=100,wallRight=100,
                          wallStart=a,wallEnd=b) for i,(a,b) in enumerate([
                   ([0,0],[0,6000]),([2500,0],[2500,6000]),([0,0],[2500,0]),([0,6000],[2500,6000])])}
        rows['A']=dict(type='TDbOpening')
        dec=dict(floors=[])
        for i,h in enumerate([3800,3300],1):
            k='S'+str(i)
            rows[k]=dict(type='TDbRectStair',bounds=[[50,1900],[2450,5950]],grips=[[1250,5950]]*10+[[1250,1900]])
            dec['floors'].append(dict(floor=i,stairs=[k],origin=[0,0],heightMM=h,heightSource=str(i)))
        depth=dict(topFloorStairToRoof=True)
        opts=dict(stairFit=dict(basis='test',parameters=dict(goingMM=260,riserRangeMM=[150,180],
                  landingMM=1200,floorLandingMM=1200,gapMM=20),hand='右',
                  access={k:dict(doors=['A']) for k in ('S1','S2')}))
        configure_stack(depth,dec,rows,opts)
        cfg=depth['returnStairDesign']
        self.assertEqual(cfg['parameters']['flightMM'],1140)
        self.assertEqual(cfg['parameters']['minimumCount'],11)
        self.assertEqual(cfg['storeys'][1]['levelsMM'],[3800,7100])
        rec=dict(cfg['storeys'][0],parameters=cfg['parameters'],floor=1,sourceNorth=False,landingAnchorY=5950)
        walls=[[100,100],[2400,5900]]
        calc=dimensions(rec,walls)
        self.assertEqual(placement(rec,walls,calc,[],[],1)[0],[[100,2100],[2400,5900]])
        bad=deepcopy(dec)
        bad['floors'][1]['heightMM']=2900
        with self.assertRaises(ValueError):
            configure_stack(depth,bad,rows,opts)
