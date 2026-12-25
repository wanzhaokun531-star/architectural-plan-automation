"""Service roles, source registration and native measurement regressions."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_grid import level_grid, pack, register, opening_stations
from grid_audit import verify_nodes


class GridChecks(unittest.TestCase):
    def test_crowded(self):
        for xs in ([0,200],[0,600,1600],[0,150,300],[0,300,1250,1400]):
            offsets=pack(xs)
            centres=[x+t for x,t in zip(xs,offsets)]
            self.assertTrue(all(b-a>=899.99 for a,b in zip(centres,centres[1:])))
            self.assertTrue(all(t==0 or 283<abs(t)<=800 for t in offsets))
        self.assertEqual(pack([10,1110,2310]),[0,0,0])
        with self.assertRaises(ValueError):
            pack([0,50,100,150])

    def test_registration(self):
        def points(xs):
            return dict(junctions=[dict(local=p) for p in xs])
        a=points([(0,0),(8000,0),(0,2100)])
        self.assertTrue(register(dict(a=a,b=a))[0]['verified'])
        for b in ([(0,0),(8000,0),(0,2102)],[(0,0),(8000,0),(4000,0)]):
            self.assertFalse(register(dict(a=a,b=points(b)))[0]['verified'])

    def test_local_opening_and_jamb(self):
        axes=[0,2000,5200,7000,8700,12000]
        self.assertEqual(opening_stations(axes,[dict(coords=[4800,5600])]),[2000,4800,5600,7000])
        self.assertEqual(opening_stations(axes,[dict(coords=[3800,5199]),dict(coords=[6800,7500])]),
                         [2000,3800,5199,5200,6800,7500,8700])
        self.assertEqual(opening_stations(axes,[]),[])

    def test_offset_support_is_not_a_distance_threshold(self):
        rows=[]
        for a,b in [((0,0),(9000,0)),((9000,0),(9000,6000)),((0,6000),(9000,6000)),
                    ((0,0),(0,6000)),((3000,0),(3000,6000))]:
            rows.append(dict(type='TDbWall',handle=str(len(rows)),wallStart=a,wallEnd=b,wallTotalWidth=200))
        rows.append(dict(type='TDbColumn',handle='col',bounds=[[3050,-800],[3350,-400]]))
        # The real column section misses the wall. Both stations remain on the south.
        floor=level_grid(rows,dict(origin=[0,0],floor=1,layout='A'),
                         dict(columnOutlines=[],construction={}))
        self.assertEqual(floor['sides']['south']['axes'],[0,3000,3200,9000])
        self.assertNotIn(3200,floor['sides']['north']['axes'])

    def test_unrestored_node(self):
        real=[dict(handle='h',values=[300,400])]
        result=dict(node=1,delta=10,valid=True,moved=[310,390],restored=[300,400])
        trial=[dict(handle='h',before=[300,400],results=[result])]
        self.assertTrue(verify_nodes(trial,real)['verified'])
        result['restored']=[310,390]
        self.assertFalse(verify_nodes(trial,real)['verified'])
        result['restored']=[300,400]
        result['moved']=[310,400]
        self.assertFalse(verify_nodes(trial,real)['verified'])
