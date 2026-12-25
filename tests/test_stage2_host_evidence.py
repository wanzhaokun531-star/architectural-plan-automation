"""Ordinary authorised placement and source-bound furniture checks. No CAD launch."""
from pathlib import Path
import sys
import unittest

skill=Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(skill/'native'))
from p1_room_writer import normalize_depth
from plan_detail_checks import audit
from plan_drawing_scope import confirmed_axis_obstacle


class Stage2Tests(unittest.TestCase):
    def test_move_from_approved_insert_and_text_after_relayer(self):
        from plan_spec_assembler import approved_translations
        rows = [dict(handle="A1", type="AcDbBlockReference", layer="0", grips=[[10,20,0]]),
                dict(handle="A2", type="TDbText", layer="X", bounds=[[5,6,0],[7,9,0]])]
        plan = dict(layers=[dict(h="A1", layer="X")], sourceChanges=[
            dict(handle="A1", operation="modify", approved=True, expected=dict(blockPosition=[25,20])),
            dict(handle="A2", operation="modify", approved=True, expected=dict(bounds=[[20,6],[22,9]]))])
        self.assertEqual(approved_translations(plan, rows),
                         [dict(handles=["A1","A2"], layer="X", displacement=[15,0])])
        plan["sourceChanges"][1]["approved"] = False
        self.assertEqual(approved_translations(plan, rows)[0]["handles"], ["A1"])
        plan["sourceChanges"][1]["approved"] = True
        plan["sourceChanges"][1]["expected"]["bounds"][1][1] += 1
        with self.assertRaises(ValueError):
            approved_translations(plan, rows)

    def test_axis_obstacle_matches_current_view_not_old_handle(self):
        approval=dict(kind='window',view=2,approvedAlong=dict(other='FF',reason='与轴线重叠'))
        basis=dict(axes=[dict(key='north-2',view=2,anchor=[10,20])])
        roots={'12':dict(type='AcDbLine',layer='A-DOTE',vertices=[[10,20],[10,0]])}
        def find():
            return confirmed_axis_obstacle(roots,basis,approval,[10,10],[14,9],[18,11],0)
        self.assertEqual(find(),[('12',['north-2'])])
        approval['view']=3
        self.assertEqual(find(),[])

    def test_solid_segment_needs_project_choice(self):
        room=dict(id='bath',floor='4',doors=['AB'],windows=[],
                  polygon=[[0,0],[3000,0],[3000,1600],[0,1600]],
                  exteriorWalls=[dict(handle='AA',segment=[[0,0],[0,1600]])])
        topology=dict(rooms=[room])
        self.assertTrue(normalize_depth({},topology)['kitchenBathHoles'][0]['pending'])
        choice=dict(mode='exterior-wall',location='segment-midpoint',basis='user-confirmed',
                    reference='项目排风位置确认记录',quote='西侧外墙中点',recordSHA256='A'*64,
                    wall='AA',doorHandle='AB')
        h=normalize_depth({},topology,[choice])['kitchenBathHoles'][0]
        self.assertEqual(h['point'],[0,800])
        self.assertEqual(h['wallHandle'],'AA')
        self.assertNotIn('windowHandle',h)

    def test_dynamic_reference_requires_unchanged_parameters(self):
        root=dict(type='AcDbBlockReference',blockName='*U2',effectiveBlockName='chair',
                  dynamicParameters={'width':'600'},isDynamicBlock=True,authoringHandle='31',
                  geometry={'children':[{'a':[0,10]}]},bounds=[[0,0],[10,10]])
        entry=dict(layer='A-家具',aci=254)
        dst=dict(root,blockName='*U3',effectiveBlockName='chair$Y0931',layer='A-家具',layerACI=254,
                 aci=256,inheritance=dict(total=1,bad=0))
        errors=[]
        expected={}
        def check():
            audit('41',root,dst,entry,expected,lambda h,s:errors.append(s))
        check()
        self.assertFalse(errors)
        self.assertEqual(expected['blockName'],'*U3')
        dst['dynamicParameters']={'width':'610'}
        check()
        self.assertTrue(errors)


if __name__=='__main__':
    unittest.main()
