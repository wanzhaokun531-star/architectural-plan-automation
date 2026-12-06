import unittest
from stair_design import solve

class ArcStairDesignTest(unittest.TestCase):
    def setUp(self):
        self.arc=dict(id='A',floor='1',type='圆弧梯段',heightBasis='完成面',geometryBasis='曲线实测',
            fromLevelMM=0,toLevelMM=2400,innerRadiusMM=1500,outerRadiusMM=3300,railCentreRadiusMM=1500,
            checkOffsetMM=250,sweepDeg=90,originMM=[0,0],rotationDeg=90,hand='右',expression='首层',landingMM=1500)
        self.limits=dict(minRiserMM=140,targetRiserMM=180,maxRiserMM=200,minGoingMM=220,targetGoingMM=230,
            maxGoingMM=300,minRisersPerFlight=3,maxRisersPerFlight=18,minWidthMM=900,minLandingMM=900)
    def test_height_and_measured_chords(self):
        result=solve(self.arc,self.limits)
        self.assertEqual((result['totalRisers'],result['goings']),(13,12))
        self.assertAlmostEqual(result['goingMM'],228.910952305457)
        self.assertAlmostEqual(result['riserMM']*13,2400)
    def test_small_sweep_blocks(self):
        with self.assertRaisesRegex(ValueError,'可行'):
            solve(dict(self.arc,sweepDeg=45), self.limits)
    def test_missing_handrail_origin_blocks(self):
        del self.arc['railCentreRadiusMM']
        with self.assertRaises(ValueError):
            solve(self.arc,self.limits)

