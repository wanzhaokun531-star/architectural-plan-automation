import copy
import unittest

from p1_room_writer import normalize, normalize_depth
from source_bound_draw import _build_prepared_plan


def bath(key, left, doors, window):
    right = left+2000
    return dict(id=key, floor='1', polygon=[[left,0],[right,0],[right,2000],[left,2000]],
                interiors=[], center=[left+1000,1000], doors=doors, sourceLabels=[], sourceLabelDetails=[],
                exteriorWalls=[dict(handle='N',segment=[[left+1500,2000],[right,2000]])],
                windows=[dict(handle=window, wall='N', usable=True, center=[left+1000,2000],
                              segment=[[left+500,2000],[left+1500,2000]])])


def note(x, value='卫生间'):
    return dict(layer='A-房间名称', height=350, p=[x,500], value=value)


def pd1(x):
    return dict(floor=1, code='PD1', point=[x,2000], wall='N', room='卫生间',
                leader=[[x,2000],[x,2400],[x+200,2400]], labelAt=[x+100,2500])


class BathroomWriterTests(unittest.TestCase):
    def setUp(self):
        self.shared = bath('A',0,['D1','D2'],'W1')
        self.next_room = bath('B',2000,['D3'],'W2')
        self.topology = dict(rooms=[self.shared,self.next_room],issues=[])

    def test_single_name_pair_and_block_per_cell_at_native_write_entry(self):
        spec = dict(texts=[note(100),note(1300),note(2500),note(400,'卫生间门高度：2400')])
        other = dict(code='PD3', point=[8000,0], floor=1, room='厨房')
        depth = dict(isDraft=True, kitchenBathHoles=[pd1(900),pd1(1200),pd1(2900),other])
        inputs = copy.deepcopy((spec,depth))
        prepared = _build_prepared_plan(spec,dict(constructionDepth=depth),bathroom_topology=self.topology)
        self.assertEqual([item['p'] for item in prepared['texts'] if item['value']=='卫生间'],[[1300,500],[2500,500]])
        self.assertIn(note(400,'卫生间门高度：2400'),prepared['texts'])
        holes = [h for h in prepared['kitchenBathHoles'] if h['code']=='PD1']
        self.assertEqual([h['point'] for h in holes],[[1000,2000],[3000,2000]])
        self.assertEqual(holes[0]['leader'][0],holes[0]['point'])
        self.assertEqual((spec,depth),inputs)
        first, adopted = normalize(spec,depth,self.topology)
        self.assertEqual(normalize(first,adopted,self.topology), (first, adopted))

    def test_partial_window_waits_until_referenced_choice_and_retains_chosen_wall_point(self):
        win = self.shared['windows'][0]
        win.update(usable=False, center=[-200,2000],segment=[[0,2000],[375,2000]])
        top = dict(rooms=[self.shared],issues=[])
        depth = dict(kitchenBathHoles=[pd1(1550),pd1(1800)])
        self.assertTrue(normalize_depth(depth,top)['kitchenBathHoles'][0]['pending'])
        adopted = dict(doorHandle='D2',wall='N',point=[1550,2000],mode='exterior-wall',basis='user-confirmed',
                       reference='图纸批注及孔位记录')
        answer = normalize_depth(depth,top,[adopted])['kitchenBathHoles']
        self.assertEqual(len(answer),1)
        self.assertEqual(answer[0]['leader'], depth['kitchenBathHoles'][0]['leader'])
        self.assertNotIn('windowHandle',answer[0])
        for wrong in (dict(adopted,point=[200,2000]),dict(adopted,reference='')):
            holes = normalize_depth(depth,self.topology,[wrong])['kitchenBathHoles']
            self.assertTrue(holes[0]['pending'])
            self.assertEqual(holes[1]['windowHandle'],'W2')
        with self.assertRaises(ValueError):
            normalize_depth(depth,top,[dict(adopted,doorHandle='OTHER')])
        adopted.update(mode='partial-window',windowHandle='W1')
        partial = normalize_depth(depth,top,[adopted])['kitchenBathHoles'][0]
        self.assertEqual(partial['point'],[187.5,2000])
        self.assertEqual(partial['approvedWindowSegment'],win['segment'])

    def test_existing_native_room_labels_and_prepared_pd1_are_reconciled_once(self):
        r=self.shared
        r['sourceLabelDetails']=[dict(type='TDbText',handle='A1',name='卫生间',point=[700,1100]),
                                 dict(type='AcDbText',handle='B1',name='卫生间',point=[1400,900])]
        r['sourceLabels']=['A1','B1']
        top=dict(rooms=[r],issues=[])
        spec=dict(rooms=[dict(h='A1',name='卫生间',center=[700,1100]),dict(h='B1',name='卫生间',center=[1400,900])],
                  texts=[note(1400)],kitchenBathHoles=[pd1(1100)])
        plan, depth=normalize(spec,dict(kitchenBathHoles=[pd1(1000)]),top)
        self.assertEqual([j['h'] for j in plan['rooms']],['A1'])
        self.assertEqual(plan['retire'],[dict(h='B1',type='AcDbText')])
        self.assertEqual(plan['texts'],[])
        self.assertEqual(plan['kitchenBathHoles'],[])
        self.assertEqual(len(depth['kitchenBathHoles']),1)
        self.assertEqual(normalize(plan, depth, top), (plan,depth))

    def test_unplaced_confirmed_room_gets_label_and_dark_bath_waits(self):
        self.shared['windows']=[]
        plan, depth=normalize({}, {}, self.topology)
        self.assertEqual([t['p'] for t in plan['texts']], [[1000,1000],[3000,1000]])
        self.assertTrue(depth['kitchenBathHoles'][0]['pending'])
        self.assertEqual(depth['kitchenBathHoles'][1]['windowHandle'],'W2')

    def test_hole_on_eccentric_window_outside_polygon_is_reused(self):
        self.shared['windows'][0]['center']=[1000,2060]
        current=dict(pd1(1000),point=[1000,2060],leader=[[1000,2060],[900,2700],[700,2700]])
        top=dict(rooms=[self.shared],issues=[])
        holes=normalize_depth({'kitchenBathHoles':[current]},top)['kitchenBathHoles']
        self.assertEqual(len(holes),1)
        self.assertEqual(holes[0]['leader'],current['leader'])

    def test_room_id_cannot_silently_overrule_another_rooms_hole_or_floor(self):
        for bad in (dict(pd1(3000),roomId='A'),dict(pd1(1000),floor=2,roomId='A')):
            with self.assertRaisesRegex(ValueError,'楼层或落点'):
                normalize_depth({'kitchenBathHoles':[bad]},self.topology)

    def test_pending_reference_does_not_install_an_adopted_wall_hole(self):
        adoption=dict(doorHandle='D1',wall='N',point=[1750,2000],mode='exterior-wall',
                      basis='user-confirmed',reference='北墙孔待确认')
        self.assertTrue(normalize_depth({},self.topology,[adoption])['kitchenBathHoles'][0]['pending'])

    def test_unresolved_floor_cannot_assign_a_shared_model_space_coordinate(self):
        room=copy.deepcopy(self.shared)
        room.update(id='upper',floor='2')
        top=dict(rooms=[self.shared,room],issues=[])
        with self.assertRaisesRegex(ValueError,'楼层'):
            normalize(dict(texts=[note(800)]),{},top)
        with self.assertRaisesRegex(ValueError,'所属卫生间'):
            normalize_depth(dict(kitchenBathHoles=[dict(pd1(1000),floor=None)]),top)

    def test_door_shared_by_two_baths_requires_room_id_for_the_adopted_vent(self):
        self.next_room['doors'].append('D1')
        adoption = dict(doorHandle='D1',mode='exterior-wall',point=[1850,2000],wall='N',
                        basis='user-confirmed',reference='项目核对')
        self.assertTrue(all(h['pending'] for h in normalize_depth({},self.topology,[adoption])['kitchenBathHoles']))
        first, second=normalize_depth({},self.topology,[dict(adoption,roomId='A')])['kitchenBathHoles']
        self.assertEqual(first['point'],[1850,2000])
        self.assertEqual(second['windowHandle'],'W2')
