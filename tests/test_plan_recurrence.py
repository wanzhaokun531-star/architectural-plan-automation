import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
import check_plan_recurrence as guard


class Recurrence(unittest.TestCase):
    def setUp(self):
        self.plan = dict(captions=[],dimensions=[],rooms=[])
        self.basis = {}
        self.facts = dict(openings=dict(doors={}))
        self.rows = []

    def issues(self, **kw):
        return {r['code'] for r in guard.inspect(self.plan,self.basis,self.facts,self.rows,**kw)}

    def test_composite(self):
        for name in ['衣帽间＋书房','衣帽间兼书房','书房/衣帽间','主卧','主卧（衣帽间）']:
            self.assertTrue(guard.needs_ac(name),name)
        for name in ['衣帽间','挑空','客厅上空','衣帽间+储藏']:
            self.assertFalse(guard.needs_ac(name),name)

    def test_source_room_survives_lost_label(self):
        self.rows=[dict(type='AcDbMText',handle='1',layer='0',geometry=dict(value='衣帽间+书房'))]
        self.assertIn('AC_SOURCE_ROOM',self.issues())

    def test_no_shared_bedroom_or_pending_as_complete(self):
        self.plan['rooms']=[dict(h='1',floor=1,name='主卧'),dict(h='2',floor=2,name='主卧'),
                            dict(h='3',floor=2,name='衣帽间兼书房')]
        def unit(*rooms):
            return dict(rooms=[dict(handle=h,floor=1 if h=='1' else 2) for h in rooms], candidates=[{}])
        self.basis['indoorAC']=dict(systems=[unit('2','3')])
        self.assertEqual(self.issues(),{'AC_SHARED_REVIEW','AC_MISSING'})
        self.basis['indoorAC']['systems']=[unit('1'),unit('2'),unit('3')]
        self.assertFalse(self.issues())
        self.basis['indoorAC']['systems'][0]['pendingNonThroughWall']=True
        self.assertIn('AC_MISSING',self.issues())
        self.assertIn('AC_UNVERIFIED',self.issues(model=[]))

    def test_stair_is_per_storey(self):
        self.basis['constructionDepth']=dict(stairs=[dict(key='a',floor=1,bounds=[[0,0],[100,100]]),
                                                      dict(key='b',floor=2,bounds=[[0,200],[100,300]])])
        self.plan['nativeFlights']=[dict(key='a',floor=1)]
        stair=dict(type='TDbRectStair',layer='A-楼梯',handle='1',bounds=[[0,0],[80,80]])
        self.assertIn('STAIR_NATIVE',self.issues())
        self.assertIn('STAIR_NATIVE',self.issues(model=[stair]))
        self.assertFalse(self.issues(model=[stair,dict(stair,handle='2',bounds=[[0,200],[80,280]])]))

    def test_stair_lines_without_inventory(self):
        self.rows=[dict(type='AcDbLine',layer='A-楼梯',handle=str(i),bounds=[[0,i],[1000,i]]) for i in range(10)]
        self.assertIn('STAIR_INVENTORY',self.issues())

    def test_repeat_is_a_warning_only_for_different_storey_heights(self):
        self.basis['constructionDepth']=dict(floorOrigins={'1':[0,0],'2':[0,5000]},
            stairs=[dict(key=str(j),floor=j,bounds=[[0,y],[2000,y+3000]]) for j,y in [(1,0),(2,5000)]])
        floors=[dict(floor=1,targetMM=3600),dict(floor=2,targetMM=3300)]
        self.basis['wallHeights']=dict(floors=floors)
        self.rows=[dict(type='AcDbLine',layer='A-楼梯',handle=str(x),bounds=[[0,x],[1200,x]])
                   for y in [0,5000] for x in range(y,y+2600,260)]
        self.assertIn('STAIR_REPEAT_REVIEW',self.issues())
        floors[1]['targetMM']=3600
        self.assertNotIn('STAIR_REPEAT_REVIEW',self.issues())

    def test_void_both_axes(self):
        rails=[('a',[[0,900],[900,900],[900,0]]),('b',[[0,1000],[1000,1000],[1000,0]])]
        axes=[([950,0],[950,950]),([0,950],[490,950]),([500,950],[950,950])]
        self.assertEqual(guard.rail_missing([450,450],rails,axes)[0]['missing'],['横'])
        axes.append(([490,950],[500,950]))
        self.assertFalse(guard.rail_missing([450,450],rails,axes))
        self.assertFalse(guard.rail_missing([1100,450],rails,[]))

    def test_default_and_merge(self):
        self.plan['dimensions']=[dict(key='x',points=[[0,0],[280,0],[1300,0]])]
        self.assertFalse(self.issues())
        self.plan['dimensions'][0]['oppositeText']=[0]
        self.assertIn('DIM_FLIP',self.issues())
        del self.plan['dimensions'][0]['oppositeText']
        self.plan['autoShortDimensionAvoidance']=False
        self.assertFalse(self.issues())
        d=dict(handle='abc',type='TDbDimension2',layer='A-AXIS',grips=[[0,0],[1300,0]],
               dimensionSegments=[dict(textPosition=[140,240],usingDefaultTextPosition=False),
                                  dict(textPosition=[790,-240])])
        self.assertEqual(self.issues(model=[d]),{'DIM_MIXED','DIM_NONDEFAULT'})

    def test_widened_door_against_intersecting_wall_face(self):
        def wall(h,a,b,box):
            return dict(handle=h,type='TDbWall',layer='W',wallTotalWidth=240,wallStart=a,wallEnd=b,bounds=box)
        self.rows=[wall('W',[0,0],[3000,0],[[0,-120],[3000,120]]),
                   wall('L',[0,0],[0,1800],[[-120,0],[120,1800]]),
                   wall('R',[3000,0],[3000,1800],[[2880,0],[3120,1800]]),
                   dict(handle='D',layer='M',type='TDbOpening',grips=[[640,0],[240,0],[1040,0]])]
        self.plan['captions']=[dict(handle='D',kind='door',number='M0824',view=1,endpoints=[[240,0],[1040,0]])]
        self.facts['openings']['doors']['D']=dict(type='ordinary')
        self.assertFalse(self.issues())
        self.plan['openingUpdates']=[dict(handle='D',width=1040)]
        self.assertIn('JAMB_STALE_ENDPOINTS',self.issues())
        self.plan['captions'][0]['endpoints']=[[120,0],[1160,0]]
        self.assertEqual(self.issues(),{'JAMB_ZERO','JAMB_SHORT'})
        self.facts['openings']['doors']['D']['type']='sliding'
        self.assertFalse(self.issues())


if __name__=='__main__':
    unittest.main()
