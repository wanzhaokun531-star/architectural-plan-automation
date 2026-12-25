"""Small independent probes of floor-pair calculations and the doorway interlock."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from return_stairs import dimensions, placement, enclosure, audit


class StairStoreyTests(unittest.TestCase):
    def setUp(self):
        self.rec=dict(parameters=dict(goingMM=260,riserRangeMM=[160,169],gapMM=100,flightMM=1000,
                      floorLandingMM=1000,landingMM=1000,basis='test brief'),handle='ST',floor='2',
                      levelsMM=[4200,7500],levelBasis='test levels',expression='中间层',
                      hand='右',landingAnchorY=500,accessNorth=True,trial=True,trialBasis='trial')
        self.box=[[500,200],[2600,5100]]

    def test_pairs_not_source_tread_count(self):
        computed=dimensions(self.rec,self.box)
        self.assertEqual(computed['flightRisers'],[10,10])
        self.assertEqual(computed['usedRunMM'],[2340,2340])
        self.rec['levelsMM']=[800,4200]
        self.assertEqual(dimensions(self.rec,self.box)['flightRisers'],[11,10])

    def test_no_room_in_door_landing(self):
        result=dimensions(self.rec,self.box)
        with self.assertRaises(ValueError):
            placement(self.rec,self.box,result,[],[dict(grips=[[400,3300],[400,2850],[400,3750]])],100)

    def test_enclosure_is_measured_to_faces(self):
        walls=[dict(type='TDbWall',wallStart=a,wallEnd=b,wallLeft=100,wallRight=100,handle=str(i))
               for i,(a,b) in enumerate([([400,100],[400,5200]),([2700,100],[2700,5200]),
                 ([400,100],[2700,100]),([400,5200],[2700,5200])])]
        self.assertEqual(enclosure(walls,[1500,2400])[0],self.box)
        with self.assertRaises(ValueError):
            dimensions(self.rec,[[500,200],[2600,4300]])

    def test_missing_native_is_not_a_pass(self):
        issues=[]
        audit({'stairs':[{'handle':'S'}]},[dict(type='TDbRectStair',handle='S')],
              lambda *args:issues.append(args),True)
        self.assertEqual(issues[0][0],'stair-input-unverified')


if __name__=='__main__':
    unittest.main()
