"""Normal design cases for current-survey equipment placement."""
import sys
import unittest
from pathlib import Path

from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
import plan_equipment_placement as equipment


def wall(h, a, b):
    return dict(handle=h, type="TDbWall", wallStart=a, wallEnd=b, grips=[a, b],
                wallLeft=120, wallRight=120, layer="A-墙")


class EquipmentCases(unittest.TestCase):
    def test_offset_sleeve_leader_routes_away_from_outdoor_letters(self):
        from plan_label_clearance import _equipment, STRtree, LineString
        slot = dict(frame=[[205, 0], [525, 0], [525, 900], [205, 900]], textHeight=200)
        choice = dict(kd="KD1", normal=[1, 0], hole=[0, 200], slot="side")
        basis = dict(indoorAC=dict(slots={"side": slot}, systems=[dict(candidates=[choice])]),
                     constructionDepth={})
        empty = STRtree([])
        _equipment({}, basis, empty, empty, empty, dict(pending=[]))
        self.assertEqual(choice["leader"][0], choice["hole"])
        self.assertGreater(LineString(choice["leader"]).distance(box(255, 315, 475, 585)), 100)

    def test_front_trial_avoids_outdoor_corner_and_caption(self):
        from plan_label_clearance import _equipment, STRtree, LineString
        empty = STRtree([])
        for side in (1, -1):
            frame = box(-side*200, -505, side*700, -185)
            slot = dict(frame=list(frame.exterior.coords)[:4], textHeight=200)
            choice = dict(kd="KD2", normal=[0, -1], hole=[0, 0], slot="pier", frontTrialWindow="W")
            basis = dict(indoorAC=dict(slots={"pier": slot}, systems=[dict(candidates=[choice])]),
                         constructionDepth={})
            captions = STRtree([box(-side*1820, -470, -side*982, -220)])
            report = dict(pending=[])
            _equipment({}, basis, empty, empty, captions, report)
            self.assertFalse(report["pending"])
            self.assertGreater(LineString(choice["leader"]).distance(frame), 40)
            self.assertEqual(choice["leader"][0], [0, 0])

    def test_return_wall_supports_hanger_clear_of_window(self):
        span = ("N", 1, 4000, 120, 900, 1, 3880, 4120, [("W", -120, 120)])
        system = dict(kind="挂", recommendedKD="KD1", rooms=[dict(floor=1)])
        project = dict(holes={"KD1": dict(diameterMM=80, wallEdgeOffsetMM=200)})
        (choice, slot), = equipment._proposals(system, project, [span], {})
        self.assertEqual(choice["hole"], [320, 4000])
        self.assertEqual(choice["mountWall"], "W")
        self.assertEqual(Polygon(choice["body"]).bounds, (120, 2965, 470, 3865))
        pipe = equipment.ac.connection(Polygon(choice["body"]), Polygon(slot["frame"]),
                                       choice["hole"], choice["normal"])
        self.assertAlmostEqual(pipe.length, 340)

    def test_compact_return_wall_requires_real_gap_and_matching_proportions(self):
        from shapely.geometry import LineString
        span = ("N", 1, 4000, 120, 620, 1, 3880, 4120, [("W", -120, 120)])
        cfg = dict(basis="trial",widthMM=765,depthMM=297.5,sideGapMM=65)
        system = dict(kind="挂", recommendedKD="KD1", rooms=[dict(floor=1)],compactWallUnit=cfg)
        project = dict(holes={"KD1": dict(diameterMM=80, wallEdgeOffsetMM=200)})
        standard,(choice,slot) = equipment._proposals(system,project,[span],{})
        self.assertTrue(choice['compactWallMount'])
        self.assertEqual(choice['hole'],standard[0]['hole'])
        body=Polygon(choice['body'])
        self.assertEqual(body.bounds,(120,3050,417.5,3815))
        self.assertEqual(Polygon(slot['frame']).bounds[2],620)
        pipe=equipment.ac.connection(body,Polygon(slot['frame']),choice['hole'],choice['normal'])
        self.assertEqual(pipe.length,390)
        host=wall('W',[0,0],[0,4000])
        aperture=LineString([(0,2000),(0,2980)])
        equipment.ap.check_mount(choice,body,{'W':host},[aperture],1)
        with self.assertRaisesRegex(ValueError,'洞口'):
            equipment.ap.check_mount(standard[0],Polygon(standard[0]['body']),{'W':host},[aperture],1)
        cfg['depthMM']=260
        with self.assertRaisesRegex(ValueError,'长宽比'):
            list(equipment._proposals(system,project,[span],{}))

    def test_front_trial_is_scoped_to_one_room_and_one_jamb(self):
        from shapely.geometry import LineString
        shell=box(0,0,6000,4500)
        host=wall("south",[0,0],[6000,0])
        window=dict(grips=[[3400,0,900],[2400,0,900],[4400,0,900]])
        model=({"win":window},{"south":LineString(host["grips"])},
               [LineString(window["grips"][1:])],shell,None)
        trial=dict(handle="A",floor=1,kind="柜",scope="candidate",wall="south",
                   approved=True,end="max",evidence="trial",rootSourceSHA256="sha",window="win")
        project=dict(frontNormal=[0,-1],frontTrials=[trial],rootSourceSHA256="sha",
                     holes={"KD2":dict(kind="柜",diameterMM=120,heightMM=200,wallEdgeOffsetMM=200)})
        system=dict(rooms=[dict(floor=1,handle="A")],kind="柜",recommendedKD="KD2",
                    noBlow=[list(box(500,1500,2000,3000).exterior.coords)],target=[4100,1800])
        def spans():
            return list(equipment._spans(shell,model,{"south":host},project,[],system))
        for mutation in [dict(handle="B"),dict(floor=2),dict(approved=False),dict(rootSourceSHA256="other"),
                         dict(evidence=""),dict(kind="挂"),dict(window="missing"),dict(scope="release")]:
            project["frontTrials"]=[dict(trial,**mutation)]
            self.assertEqual(spans(),[])
        project["frontTrials"]=[trial]
        (choice,slot),=equipment._proposals(system,project,spans(),{})
        self.assertEqual(choice["hole"],[4600,0])
        self.assertEqual(slot["frontTrialHandle"],"A")
        self.assertEqual(Polygon(choice["body"]).bounds,(4425,135,4975,535))
        project['slots']={"s":slot}
        choice.update(slot="s",leader=[choice["hole"],[4600,-500]])
        self.assertEqual(equipment.ac.candidate(project,system,choice)[0],4)
        project['porchForbiddenZones']=[slot['frame']]
        with self.assertRaisesRegex(ValueError,"门廊"):
            equipment.ac.candidate(project,system,choice)
        del project['porchForbiddenZones']
        system["noBlow"]=[list(box(4400,900,5100,1600).exterior.coords)]
        with self.assertRaisesRegex(ValueError,"固定座位"):
            equipment.ac.candidate(project,system,choice)
        project["frontTrials"]=[dict(trial,end="min")]
        (other,_),=equipment._proposals(system,project,spans(),{})
        self.assertEqual(other["hole"],[2200,0])

    def test_furniture_is_seen_before_native_relayering(self):
        raw = dict(handle="F", type="AcDbBlockReference", layer="FURNITURE",
                   bounds=[[120, 200], [600, 2800]])
        plan = dict(layers=[dict(h="F", layer="A-家具")])
        rows = list(equipment._project_rows(plan, [raw]))
        zones = equipment.ap.collect_room_furniture_and_zones(
            rows, "1", box(0, 0, 5000, 4500), dict(rooms=[dict(name="餐厅", point=[2500, 2300])]))
        self.assertTrue(equipment.ap.verify_body_furniture_and_door_clearances(box(200, 500, 600, 1050), zones))
        self.assertFalse(equipment.ap.verify_body_furniture_and_door_clearances(box(700, 500, 1100, 1050), zones))
        self.assertEqual(raw["layer"], "FURNITURE")

    def test_occupied_corner_moves_pair_only(self):
        rows = [wall("W", [0, 0], [0, 3200]), wall("N", [0, 3200], [4000, 3200]),
                wall("S", [0, 0], [4000, 0]),
                dict(type="AcDbBlockReference", layer="A-洁具、厨具", handle="C",
                     bounds=[[150, 2100], [670, 2900]])]
        heater = dict(floor=1, wallHandle="W", cornerWallHandle="N", center=[220, 2800], boxSizeMM=[560, 200])
        holes = [dict(floor=1, code="PD2", point=[0, 2800]), dict(floor=1, code="PD3", point=[0, 2500])]
        region = dict(id="k", kind="kitchen", floor=1, expected={"PD2": 1}, hostWallsByCode={"PD2": ["W"]},
                      sourceHandles=["W", "N", "S"], polygon=[[0, 0], [0, 3200], [4000, 3200], [4000, 0]])
        equipment._heater(rows, dict(kitchenBathHoles=holes), dict(holeRegions=[region]), heater)
        self.assertEqual(heater["center"], [220, 400])
        self.assertEqual(heater["cornerWallHandle"], "S")
        self.assertEqual([h["point"] for h in holes], [[0, 400], [0, 2500]])


if __name__ == "__main__":
    unittest.main()
