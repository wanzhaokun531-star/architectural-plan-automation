import sys
import unittest
from pathlib import Path

from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_plan_details import retained, physical_bindings, roof_inventory, compare_floors


class PlanDetails(unittest.TestCase):
    def setUp(self):
        self.wall = dict(ends=[(0,0),(0,1000)],leftMM=0,rightMM=120)

    def test_reversed_wall_requires_swapped_widths(self):
        other = dict(self.wall,ends=self.wall['ends'][::-1])
        self.assertFalse(retained(self.wall,other))
        self.assertTrue(retained(self.wall,dict(other,leftMM=120,rightMM=0)))

    def test_moved_baseline(self):
        self.assertFalse(retained(self.wall,dict(self.wall,ends=[(60,0),(60,1000)])))

    def test_control_and_station(self):
        fact = dict(control=dict(type='registered-wall',sourceHandle='A',evidenceRef='source'),
                    axisLineHandles=['B'],labelHandles=['C'],stationRefs=[dict(handle='D',index=1)])
        source = {'A':dict(type='TDbWall',wallStart=[120,1000],wallEnd=[120,3000])}
        model = dict(B=dict(type='AcDbLine',layer='A-DOTE',vertices=[[120,0],[120,4000]]),
                     C=dict(type='TDbAxisLabelSet',grips=[[120,4000]]),
                     D=dict(type='TDbDimension2',dimensionValues=[500],grips=[[],[],[],[120,3500],[]]))
        instances = dict(C=dict(line='B',anchor=[120,4000],label='6'))
        chains = dict(D=dict(role='axes',stationMatch=True,side='north'))
        def bind():
            return physical_bindings(fact,model,source,self.wall,instances,chains)
        self.assertEqual(bind()['offsetFromCenterMM'],-60)
        model['D']['grips'][3][0] = 60
        with self.assertRaisesRegex(ValueError,'偏离'):
            bind()

    def test_native_title_does_not_imply_assignment(self):
        native = dict(type='TDbDrawingName',handle='H',geometry=dict(children=[dict(value='屋顶平面图')]))
        result = roof_inventory([native],dict(sheets=[dict(titleSourceHandle='X',layout='L')]))
        self.assertEqual(result['sourceRoofCandidates'],['H'])
        self.assertEqual(result['unresolvedTitles'],['X'])
        self.assertFalse(result['configuredRoof'])

    def test_void_and_invisible_titles(self):
        native = dict(type='TDbDrawingName',handle='H',parts=[
            dict(value='屋面上空'),dict(value='屋顶图',visibleForPlot=False)])
        result = roof_inventory([native],dict(sheets=[dict(isRoof=True)]))
        self.assertTrue(result['configuredRoof'])
        self.assertEqual(result['sourceRoofCandidates'],[])

    def plates(self):
        shapes = {'1':(dict(face=box(0,0,2000,1000)),)*2,
                  '2':(dict(face=box(0,5000,3000,6000)),)*2}
        anchors = [dict(common=p) for p in [(0,0),(0,1000),(2000,1000)]]
        controls = {k:dict(transform=[1,0,0,1,0,y],anchors=anchors)
                    for k,y in [('1',0),('2',-5000)]}
        return shapes, controls

    def test_overhang_direction(self):
        pairs,missing = compare_floors(*self.plates())
        self.assertFalse(missing)
        self.assertEqual(pairs[0]['upperOutsideLowerM2'],1)
        self.assertEqual(pairs[0]['lowerOutsideUpperM2'],0)
        self.assertIsNone(pairs[0]['exposedCandidate'])

    def test_missing_registration(self):
        shapes, controls = self.plates()
        controls['2']['anchors'] = controls['2']['anchors'][:2]
        self.assertEqual(compare_floors(shapes,controls),([],['2']))

    def test_changed_footprint(self):
        shapes, controls = self.plates()
        shapes['1'] = (shapes['1'][0],dict(face=box(0,0,2010,1000)))
        self.assertEqual(compare_floors(shapes,controls),([],['1']))
