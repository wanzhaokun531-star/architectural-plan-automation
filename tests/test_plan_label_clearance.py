"""Focused checks for ordinary automatic sheets. No previous job or installation is required."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from shapely import STRtree
from shapely.geometry import Point, LineString, box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_annotation_layout import place_dimension_text
from plan_label_clearance import _equipment, _leader_geometry, _rooms, _room_box, _scene


class LabelClearance(unittest.TestCase):
    def test_rain_tag_clears_line_reassigned_from_layer_zero(self):
        pipe = dict(tag='Y1',floor=1,point=[8000,4000])
        plan = dict(layers=[dict(h='L',layer='LANDSCAPE')])
        basis = dict(constructionDepth=dict(rainwaterPipes=[pipe]))
        line = [[9050,2100],[9050,5900]]
        row = dict(type='AcDbLine',handle='L',layer='0',bounds=line,geometry=dict(a=line[0],b=line[1]))
        report = dict(pending=[],views=[dict(floor='1',axisEnvelope=[0,0,8000,8000])])
        _equipment(plan,basis,_scene(plan,[row],basis),STRtree([]),STRtree([]),report)
        self.assertEqual(pipe['point'],pipe['leader'][0])
        self.assertGreater(_leader_geometry(pipe['leader'],'Y1')[1].distance(LineString(line)),65)
        self.assertEqual(report['pending'],[])

    def test_short_segment_and_total_keep_original_measurements_and_side(self):
        jobs = []
        for tier,role,stations in [(1,'opening',[0,1900,2700,3200]),(2,'axes',[0,1600,3200]),(3,'total',[0,3200])]:
            jobs.append(dict(key=f'1-north-t{tier}',tier=tier,floor='1',side='north',role=role,
                             orientation='horizontal',points=[[x,0] for x in stations]))
        plan = dict(axes=[],dimensions=jobs)
        basis,original = deepcopy(plan),deepcopy(plan)
        report = {}
        place_dimension_text(plan,basis,report)
        self.assertEqual(jobs[0]['oppositeText'],[])
        self.assertGreater(jobs[0]['textNormalMM'][-1],400)
        self.assertGreater(abs(jobs[2]['textAlongMM'][0]),330)
        self.assertEqual(plan,basis)
        self.assertEqual([r['points'] for r in jobs],[v['points'] for v in original['dimensions']])

    def test_same_room_clearance_without_relocating_a_wall_or_another_name(self):
        plan = dict(rooms=[dict(h='H',name='书房',floor=1,center=[1400,1600]),
                           dict(h='S',name='卧室',floor=1,center=[4700,1500])])
        cells = [box(0,0,3000,3200),box(3000,0,6500,3200)]
        rows = [dict(handle=h,layer='A-房间名称') for h in ('H','S')]
        report = dict(pending=[],terracePlacement={})
        obstacle = box(1200,900,2100,2400)
        with patch('ac_placement.floor_model',return_value=(cells,)):
            _rooms(plan,{},rows,STRtree([obstacle]),report)
        move, = report['roomTextMoves']
        self.assertEqual(move['handle'],'H')
        label = _room_box(move['target'],'书房')
        self.assertTrue(cells[0].contains(label))
        self.assertGreater(label.distance(obstacle),50)
        self.assertEqual(plan['rooms'][1]['center'],[4700,1500])

    def test_equipment_uses_normal_and_avoids_axis_while_honouring_explicit_rain_label(self):
        air = dict(kd='KD2',hole=[0,4000],normal=[-1,0])
        water = dict(tag='Y2',floor=1,point=[8000,5500],leader=[[8000,5500],[8700,6300],[9200,6300]],
                     labelAt=[9200,6300])
        saved = deepcopy(water)
        basis = dict(indoorAC=dict(systems=[dict(candidates=[air])]),constructionDepth=dict(rainwaterPipes=[water]))
        grid = LineString([(-1800,0),(-1800,7000)])
        report = dict(pending=[],views=[dict(floor='1',axisEnvelope=[0,0,8000,8000])])
        _equipment({},basis,STRtree([]),STRtree([grid]),STRtree([]),report)
        self.assertEqual(air['hole'],air['leader'][0])
        self.assertLess(air['leader'][1][0],0)
        self.assertGreater(_leader_geometry(air['leader'],air['kd'])[1].distance(grid),75)
        self.assertEqual(water,saved)
        self.assertEqual(len(report['equipmentLabels']),1)


if __name__=='__main__':
    unittest.main()
