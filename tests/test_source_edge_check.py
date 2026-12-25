import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from source_edge_check import jamb_targets,check_survivor
from rule_geometry import jamb,walls_in

def wall(a,b,lo,hi):
    return dict(type='TDbWall',wallTotalWidth=240,wallStart=a,wallEnd=b,bounds=[lo,hi])

class SourceChecks(unittest.TestCase):
    def setUp(self):
        self.ends=[[230,0],[1030,0]]
        self.src={'A':wall([0,0],[3000,0],[0,-120],[3000,120]),
                  'B':wall([0,0],[0,2000],[-120,0],[120,2000]),
                  'D':dict(type='TDbOpening',grips=[[630,0]]+self.ends,geometry={'type':'AcDbArc','radius':780})}
        self.plan={'captions':[dict(handle='D',kind='door',number='M0822',endpoints=self.ends)]}

    def test_no_assumed_authority(self):
        result=jamb_targets(self.src,self.plan,{})['D']
        self.assertEqual(result['suggestedDelta'],[10,0])
        self.assertNotIn('openingMoves',self.plan)

    def test_split_wall_is_one_face(self):
        self.src['C']=wall([0,-1500],[0,0],[-120,-1500],[120,0])
        result=jamb(self.ends,self.src,walls_in(self.src))
        self.assertEqual(result['supportingWalls'],['B','C'])
        self.assertEqual(result['clearMM'],110)

    def test_adopted_shift_bound_to_frozen_grips(self):
        target=[[240,0],[1040,0]]
        self.plan['captions'][0]['endpoints']=target
        adoption=dict(adoptStandardJamb=True,neighbour='B',hostWallHandle='A',delta=[10,0],
                      endpoints=target,reference='fixture',relatedComponentsReviewed=True)
        dec=dict(openings=dict(dimensions={'D':adoption}))
        self.assertEqual(jamb_targets(self.src,self.plan,dec)['D']['mode'],'incomplete-adoption')
        self.assertNotIn('openingMoves',self.plan)
        dec['sourceChanges']=[dict(handle='D',operation='modify',approved=True,expected={'grips':[[640,0]]+target})]
        self.assertEqual(jamb_targets(self.src,self.plan,dec)['D']['mode'],'adopted')
        self.assertEqual(self.plan['openingMoves'],[dict(handle='D',delta=[10,0])])

    def test_line_coverage(self):
        pts=[[0,0],[1000,0]]
        old=dict(type='AcDbLine',vertices=pts,visibleForPlot=True,layer='0')
        src={'D':old,'C':old}
        pair=dict(keep='C',drop='D',originalLayer='0',targetLayer='A-楼梯',ends=pts)
        dst={'C':dict(old,layer='A-楼梯')}
        self.assertTrue(check_survivor(pair,src,dst))
        dst['C']['vertices']=[[0,0],[900,0]]
        self.assertFalse(check_survivor(pair,src,dst))
