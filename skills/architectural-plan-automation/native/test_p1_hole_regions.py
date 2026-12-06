import copy
import unittest

from p0_holes import _in_region, check
from p1_hole_regions import complete


def region(key, wall, left, code, n=1):
    return dict(id=key, floor=1, polygon=[[left,0],[left+2000,0],[left+2000,2000],[left,2000]],
                sourceHandles=[wall], expected={code:n}, basis='已核源墙及孔数')


class InferredHoleRegionTests(unittest.TestCase):
    def setUp(self):
        self.guess = []
        self.source = []
        for i, left in enumerate((0,2000,6000)):
            wall='W'+str(i)
            self.source.append(dict(handle=wall,type='TDbWall',floor=1,grips=[[left,2000],[left+2000,2000]],
                                    bounds=[[left,1880],[left+2000,2120]],wallLeft=120,wallRight=120))
            if i<2:
                self.guess.append(dict(id=str(i),floor='1',polygon=region(str(i),wall,left,'PD1')['polygon'],
                                       wallHandles=[wall],expectedPlacements=[dict(wall=wall,point=[left+1000,2000])]))
        self.rooms=dict(rooms=self.guess)
        self.kitchen=region('厨房','W2',6000,'PD3')

    def test_only_kitchen_manifest_is_needed_for_two_source_bathrooms(self):
        supplied={'holeRegions':[self.kitchen]}
        frozen=copy.deepcopy(supplied)
        effective, issues=complete(supplied,self.rooms,self.source)
        self.assertEqual(issues,[])
        self.assertEqual(effective['holeRegions'][0],self.kitchen)
        self.assertEqual(supplied,frozen)
        missing=check(self.source,[],effective)
        self.assertEqual(sorted(i['code'] for i in missing),['PD1','PD1','PD3'])

    def test_zero_or_unresolved_bathroom_is_never_promoted_to_one(self):
        zero=region('独立核定零孔','W0',0,'PD1',0)
        self.guess[1]['expectedPlacements']=[]
        evidence={'holeRegions':[self.kitchen, zero]}
        effective, issues=complete(evidence,self.rooms,self.source)
        self.assertEqual(issues,[])
        self.assertEqual(effective,evidence)
        pending=dict(zero,pending=True)
        effective, issues=complete(dict(holeRegions=[self.kitchen,pending]),self.rooms,self.source)
        self.assertEqual(effective['holeRegions'],[self.kitchen,pending])
        self.assertIn('pd-basis-invalid',[i['check'] for i in check(self.source,[],effective)])

    def test_split_and_merged_manifests_do_not_hide_behind_inference(self):
        combined=region('合并双卫','W0',0,'PD1')
        combined['polygon']=[[0,0],[4000,0],[4000,2000],[0,2000]]
        evidence={'holeRegions':[combined,self.kitchen]}
        effective,issues=complete(evidence,self.rooms,self.source)
        self.assertEqual(effective['holeRegions'],evidence['holeRegions'])
        self.assertEqual([i['check'] for i in issues],['pd-region-topology'])
        left=region('卫','W0',0,'PD1')
        duplicate=dict(left,id='另一区')
        _,issues=complete({'holeRegions':[left,duplicate,self.kitchen]},self.rooms,self.source)
        self.assertIn('pd-region-topology',[i['check'] for i in issues])

    def test_kitchen_missing_or_false_no_kitchen_still_blocks(self):
        data,issues=complete({},self.rooms,self.source)
        self.assertEqual(len(data['holeRegions']),2)
        self.assertEqual([i['check'] for i in issues],['pd-kitchen-coverage'])
        no={'noKitchens':{'floors':[1],'basis':'已核本栋为独立公厕，无厨房'}}
        self.assertFalse(complete(no,self.rooms,self.source)[1])
        gas=dict(handle='STOVE',type='AcDbBlockReference',floor=1,grips=[[7450,770]],blockName='燃气灶',
                 bounds=[[7100,500],[7800,1040]])
        self.assertEqual(complete(no,self.rooms,self.source+[gas])[1][0]['object'],'STOVE')
        self.assertFalse(complete({'holeRegions':[self.kitchen]},self.rooms,self.source+[gas])[1])

    def test_inner_void_is_not_counted_as_part_of_a_wet_area(self):
        self.guess[0]['interiors']=[[[900,900],[1100,900],[1100,1100],[900,1100]]]
        areas,_=complete({'holeRegions':[self.kitchen]},self.rooms,self.source)
        self.assertFalse(_in_region(areas['holeRegions'][1],[1000,1000]))
        self.assertTrue(_in_region(areas['holeRegions'][1],[1000,2000]))

    def test_manual_region_covering_only_a_patch_of_the_room_fails(self):
        patch=region('仅孔边小块','W0',0,'PD1')
        patch['polygon']=[[800,1800],[1200,1800],[1200,2000],[800,2000]]
        _,issues=complete({'holeRegions':[patch,self.kitchen]},self.rooms,self.source)
        self.assertIn('pd-region-topology',[i['check'] for i in issues])

    def test_proven_eccentric_window_centre_is_accepted_only_at_the_independently_measured_point(self):
        from test_p1_room_review import pd
        self.guess[0]['expectedPlacements'][0]['point']=[1000,2060]
        targets={}
        evidence,_=complete({'holeRegions':[self.kitchen]},self.rooms,self.source,pd1_targets=targets)
        model=pd('B','L',[1000,2060])
        issues=check(self.source,model,evidence,pd1_targets=targets)
        self.assertFalse(any(i['object']=='B' for i in issues))
        model=pd('B','L',[1050,2060])
        self.assertTrue(any(i['check']=='pd-region' for i in check(self.source,model,evidence,pd1_targets=targets)))
