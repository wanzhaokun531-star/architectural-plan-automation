import copy
import math
import unittest

from p0_axes import check, intake_hints


def drawing(offset=60, left=0, right=120):
    wall = dict(handle="W", type="TDbWall", wallStart=[0, 0], wallEnd=[0, 500],
                wallLeft=left, wallRight=right, bounds=[[-left, 0], [right, 500]])
    line = dict(handle="L", type="AcDbLine", layer="A-DOTE", vertices=[[offset, -30], [offset, 530]])
    label = dict(handle="A", type="TDbAxisLabelSet", grips=[[offset, 530], [offset+350, 1250]])
    # One-segment dimension exposes two baseline points, two measured points and one text grip.
    chain = dict(handle="D", type="TDbDimension2", dimensionValues=[500], grips=[
        [offset-500, 700], [offset, 700], [offset-500, 650], [offset, 650], [offset-250, 700]])
    binding = dict(wallHandle="W", use="wall-axis", basis="来源墙承担本侧定位", singleStoreyReason="单层独立墙轴", axisLineHandles=["L"],
                   labelHandles=["A"], stationRefs=[dict(handle="D", index=1)])
    return [copy.deepcopy(wall)], [wall, line, label, chain], dict(offsetWallAxes=[binding])


class OffsetAxisTests(unittest.TestCase):
    def test_reopen_three_independent_offsets_and_counterexample(self):
        source, rows, evidence = drawing()
        issues = check(source, rows, evidence)
        self.assertEqual({r["role"] for r in issues}, {"轴线", "轴号引线", "尺寸测站"})
        self.assertEqual({r["signedLeftErrorMM"] for r in issues}, {-60})
        self.assertEqual(check(*drawing(0)), [])

    def test_other_side_and_asymmetric_nonzero_widths(self):
        for left, right in [(120, 0), (30, 90), (80, 40)]:
            self.assertEqual(check(*drawing(0, left, right)), [])
            errs = check(*drawing((right-left)/2, left, right))
            self.assertEqual({r["signedLeftErrorMM"] for r in errs}, {(left-right)/2})

    def test_centred_wall_and_missing_coverage(self):
        s, r, e = drawing(0, 60, 60)
        self.assertEqual(check(s, r, {}), [])
        s, r, e = drawing()
        self.assertEqual(check(s, r, {})[0]["candidateLines"], ["L"])
        e["offsetWallAxes"][0] = dict(wallHandle="W", use="no-axis", basis="局部隔墙")
        self.assertTrue(check(s, r, e))
        self.assertEqual(check(s, r[:1], e), [])

    def test_unbound_or_wrong_dimension_handle_fails(self):
        s, r, e = drawing(0)
        e["offsetWallAxes"][0]["stationRefs"] = [dict(handle="L", index=1)]
        self.assertEqual(check(s, r, e)[0]["check"], "p0-offset-wall-binding")
        e["offsetWallAxes"][0].pop("stationRefs")
        self.assertEqual(check(s, r, e)[0]["check"], "p0-offset-wall-coverage")

    def test_missing_returned_end_label_or_partial_station_list(self):
        source, rows, evidence = drawing(0)
        # Other native dimension on the same axis, with its actual station at the DOTE end.
        extra=copy.deepcopy(rows[-1])
        extra.update(handle="D2")
        extra["grips"][3] = [0,530]
        rows.append(extra)
        fact = evidence["offsetWallAxes"][0]
        fact.update(labelHandles=[],labelOmission="本侧声称隐藏")
        result=check(source,rows,evidence)
        self.assertEqual({v["related"] for v in result},{"A","D2"})
        fact["labelHandles"]=["A"]
        fact["stationRefs"].append(dict(handle="D2",index=1))
        self.assertEqual(check(source,rows,evidence),[])

    def test_nonbearing_wall_overlapping_an_independently_owned_axis(self):
        source, rows, evidence = drawing(0)
        new=copy.deepcopy(source[0])
        new.update(handle="N",wallStart=[0,480],wallEnd=[0,550])
        source.append(new)
        rows.append(copy.deepcopy(new))
        evidence["offsetWallAxes"].append(dict(wallHandle="N",use="no-axis",basis="隔墙仅在主轴延伸范围"))
        self.assertEqual(check(source,rows,evidence),[])

    def test_signed_independent_axis_and_registered_storey(self):
        source, rows, evidence = drawing(60)
        entry = evidence["offsetWallAxes"][0]
        entry["use"] = "independent"
        self.assertTrue(check(source, rows, evidence))
        entry["control"] = dict(type="confirmed-offset", signedLeftMM=-60, evidenceRef="设计冻结记录")
        self.assertEqual(check(source, rows, evidence), [])
        lower = dict(handle="LOW", type="TDbWall", wallStart=[700, 0], wallEnd=[700, 1000],
                     wallLeft=120, wallRight=120)
        source.append(lower)
        entry["control"] = dict(type="registered-wall", sourceHandle="LOW", evidenceRef="共用控制轴配准表",
                                toModel=[1, 0, 0, 1, -640, 0])
        self.assertEqual(check(source, rows, evidence), [])
        entry["control"]["toModel"][-2] += 15
        self.assertEqual({r["signedLeftErrorMM"] for r in check(source, rows, evidence)}, {15})

    def test_independent_column_center_and_offset_wall(self):
        source, rows, evidence = drawing(60)
        source.append(dict(handle="C5", type="TDbColumn", grips=[[60, 20]],
                           bounds=[[-140, -180], [260, 220]]))
        evidence["offsetWallAxes"][0].update(use="independent", control=dict(
            type="column-centre", sourceHandle="C5", evidenceRef="结构柱轴表C5"))
        self.assertEqual(check(source, rows, evidence), [])
        source[-1]["grips"][0][0] = 70
        self.assertEqual(check(source, rows, evidence)[0]["check"], "p0-offset-wall-coverage")

    def test_each_storey_locally_correct_but_cross_storey_displaced(self):
        sources, model, facts, floors, members = [], [], [], {}, []
        for idx, displacement in enumerate((0, 35)):
            floor = str(idx+1)
            s, rr, ev = drawing(0)
            for row in s+rr:
                row["handle"] += floor
                if row["type"] == "TDbWall":
                    row["wallStart"][0] += displacement
                    row["wallEnd"][0] += displacement
                for pt in row.get("vertices", [])+row.get("grips", []):
                    pt[0] += displacement
            source_ref = ev["offsetWallAxes"][0]
            for k in ("labelHandles", "axisLineHandles"):
                source_ref[k][0] += floor
            source_ref["stationRefs"][0]["handle"] += floor
            source_ref.update(wallHandle="W"+floor, commonAxis="X")
            facts.append(source_ref)
            members.append(dict(storey=floor, wallHandle="W"+floor))
            rr.append(dict(handle="DAT"+floor, type="TDbWall", wallStart=[800,0], wallEnd=[800,1200]))
            floors[floor] = dict(evidenceRef="二个公共墙角", toCommon=[1,0,0,1,0,0], anchors=[
                dict(handle="DAT"+floor, id="a", end="start", common=[800,0]),
                dict(handle="DAT"+floor, id="b", end="end", common=[800,1200])])
            sources.extend(s); model.extend(rr)
        evidence = dict(offsetWallAxes=facts, offsetAxisStoreys=floors, offsetWallAxisGroups=[
            dict(id="X", evidenceRef="确认共轴", members=members)])
        errs = check(sources, model, evidence)
        self.assertEqual([(x["check"],x["deviationMM"]) for x in errs], [("p0-offset-wall-cross-storey",35)])
        # An independent column legitimately locates the upper-storey axis off the wall.
        sources.append(dict(handle="C", type="TDbColumn", columnCenter=[0,50], bounds=[[-100,-50],[100,150]]))
        facts[1].update(use="independent",control=dict(type="column-centre",sourceHandle="C",evidenceRef="柱中心图"))
        for row in model:
            if row["handle"] in ("L2","A2","D2"):
                for p in row.get("vertices", [])+row.get("grips", []):
                    p[0]-=35
        self.assertEqual(check(sources, model, evidence), [])
        floors["2"]["toCommon"][-2] = 35
        self.assertEqual(check(sources, model, evidence)[0]["check"], "p0-offset-wall-coverage")

    def test_reverse_direction_and_mirror(self):
        source, rows, evidence = drawing(0)
        source[0]["wallStart"], source[0]["wallEnd"] = source[0]["wallEnd"], source[0]["wallStart"]
        source[0].update(wallLeft=120, wallRight=0)
        self.assertEqual(check(source, rows, evidence), [])
        source, rows, evidence = drawing(0)
        evidence["offsetWallAxes"][0]["sourceToModel"] = [-1, 0, 0, 1, 0, 0]
        rows[0].update(wallLeft=120, wallRight=0)
        self.assertEqual(check(source, rows, evidence), [])

    def test_oblique_native_and_intake_hints(self):
        source, rows, e = drawing(0)
        angle = math.pi/4
        def rotate(p):
            return [math.cos(angle)*p[0]-math.sin(angle)*p[1], math.sin(angle)*p[0]+math.cos(angle)*p[1]]
        for wall in [source[0], rows[0]]:
            wall["wallEnd"] = rotate(wall["wallEnd"])
        for row, key in zip(rows[1:], ["vertices", "grips", "grips"]):
            row[key] = [rotate(p) for p in row[key]]
        self.assertEqual(check(source, rows, e), [])
        del source[0]["wallLeft"]
        del source[0]["wallRight"]
        self.assertEqual(intake_hints(source)[0]["evidence"], "unreadable")
        self.assertEqual(check(source, rows, e), [])
        s, _, _ = drawing()
        del s[0]["wallLeft"]
        del s[0]["wallRight"]
        self.assertEqual(intake_hints(s)[0]["evidence"], "orthogonal-bounds")


if __name__ == "__main__":
    unittest.main()
