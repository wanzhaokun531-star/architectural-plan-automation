"""Focused rule checks. No machine registration, CAD, project fixture or network needed."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/architectural-plan-automation/native"))
import p0_lineage
import plan_kitchen_leaders as kitchen
from plan_depth_paper_audit import _paper_objects


class Stage2Rules(unittest.TestCase):
    def test_kitchen_parallel_from_room_side_without_project_coordinates(self):
        wall = dict(handle="B",start=[500,800],end=[3200,800],left=100,right=100)
        holes = [dict(code="PD2",floor="1",wallHandle="B",point=[1100,800]),
                 dict(code="PD3",floor=1,wall="B",point=[2400,800])]
        base = dict(wallHeights=dict(floors=[dict(walls=[wall])]),
                    constructionDepth=dict(kitchenBathHoles=holes))
        evidence = dict(holeRegions=[dict(floor=1,kind="kitchen",sourceHandles=["B"],
                        polygon=[[500,800],[3200,800],[3200,3200],[500,3200]])])
        plan = dict(kitchenBathHoles=deepcopy(holes))
        result = kitchen.route(plan,base,evidence)
        self.assertEqual(result[0]["status"],"routed")
        directions = [kitchen.vector(h["leader"]) for h in plan["kitchenBathHoles"]]
        self.assertTrue(kitchen.parallel(directions))
        self.assertLess(directions[0][1],0)
        self.assertEqual([x["point"] for x in holes], [x["point"] for x in plan["kitchenBathHoles"]])
        self.assertNotIn("leader",holes[0])
        holes[0]["leaderLocked"] = True
        self.assertEqual(kitchen.route(plan,base,evidence)[0]["status"],"pending")

    def test_static_copy_translates_without_permitting_resize(self):
        src = dict(handle="D",type="AcDbBlockReference",layer="0",blockName="chair",
                   blockPosition=[40,50],blockScale=[1,1,1],blockRotation=0,
                   bounds=[[10,20],[70,80]])
        dst = dict(src,blockPosition=[100,80],bounds=[[70,50],[130,110]],
                   layer="A-家具",layerACI=254,aci=256,blockName="chair$Y09",
                   inheritance=dict(total=4,bad=0))
        guard = dict(inventorySHA256=p0_lineage.inventory([src]),
                     changes=[dict(handle="D",operation="modify",approved=True,
                                   expected=dict(blockPosition=[100,80]))],
                     layers={"D":"A-家具"}, details=dict(layers={"D":dict(layer="A-家具",aci=254)}))
        self.assertTrue(p0_lineage.reconcile([src],[dst],guard)["verified"])
        dst["bounds"][1][0] += 15
        self.assertFalse(p0_lineage.reconcile([src],[dst],guard)["verified"])

    def test_stair_labels_are_not_step_arrows_or_leaders(self):
        row = dict(handle="A",type="TDbRectStair",layer="STAIR",parts=[
            dict(kind="text",value="下",bounds=[[30,40],[50,60]]),
            dict(kind="line",a=[10,20],b=[100,20])])
        items = list(_paper_objects([row]))
        self.assertEqual([(i[0],i[2]) for i in items],[("stair_direction","下")])


if __name__ == "__main__":
    unittest.main()
