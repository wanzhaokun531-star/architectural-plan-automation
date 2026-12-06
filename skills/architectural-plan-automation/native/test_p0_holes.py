import unittest

from p0_holes import LAYER, check


def wall(handle, floor, y=0):
    return dict(handle=handle, type='TDbWall', layer=f'F{floor}_WALL', bounds=[[0, y-120], [4000, y+120]])


def area(floor=1, y=0, count=1, key='共享卫生间'):
    return dict(id=key, floor=floor, polygon=[[0, y], [4000, y], [4000, y+1600], [0, y+1600]],
                sourceHandles=[f'W{floor}'], expected={'PD1': count}, basis='原墙与已核定区域清单')


def pair(name, x, y=0, code='PD1', floor=None):
    return [dict(handle=name+'B', type='AcDbBlockReference', layer=LAYER, blockName='$0$A$C17957AA0',
                 floor=floor, bounds=[[x-60, y-200], [x+60, y+200]]),
            dict(handle=name+'L', type='TDbSymbComposing', layer=LAYER, floor=floor,
                 grips=[[x, y, 0]], parts=[{'kind': 'text', 'value': code}])]


class HoleInventoryTest(unittest.TestCase):
    def inspect(self, model, regions=None):
        return check([wall('W1', 1)], model, {'holeRegions': [area()] if regions is None else regions})

    def test_shared_bath_and_authorized_multiple_holes(self):
        rows = pair('A', 800) + pair('B', 2200)
        hits = self.inspect(rows)
        self.assertEqual([(i['code'], i['expected'], i['actual']) for i in hits], [('PD1', 1, 2)])
        self.assertEqual(self.inspect(rows, [area(count=2)]), [])

    def test_kitchen_distinct_codes_do_not_compete(self):
        region = area()
        region['expected'] = {'PD2': 1, 'PD3': 1}
        self.assertEqual(self.inspect(pair('G', 250, code='PD2') + pair('S', 780, code='PD3'), [region]), [])

    def test_nested_legend_and_paper_symbols_ignored(self):
        rows = pair('A', 800) + [
            dict(handle='LEG', type='AcDbBlockReference', layer=LAYER, blockName='fg54455445',
                 parts=[dict(kind='text', value='PD1')])]
        rows.extend(dict(r, space='paper') for r in pair('P', -1000))
        self.assertEqual(self.inspect(rows), [])

    def test_full_inventory_rejects_exterior_extra_and_orphan_block(self):
        rows = pair('A', 800) + pair('B', 7000) + pair('C', 2000)[:1]
        self.assertEqual({e['check'] for e in self.inspect(rows)}, {'pd-region', 'pd-block-pair'})

    def test_duplicate_labels_cannot_claim_one_block(self):
        rows = pair('A', 800)
        rows.append(dict(rows[1], handle='extra'))
        self.assertEqual({i['check'] for i in self.inspect(rows)}, {'pd-block-pair', 'pd-region-count'})

    def test_plain_text_cannot_prove_physical_hole(self):
        rows = pair('A', 800)
        rows[1]['type'] = 'AcDbText'
        hits = self.inspect(rows)
        self.assertEqual({i['check'] for i in hits}, {'pd-label-type', 'pd-block-pair', 'pd-region-count'})

    def test_two_floors_with_identical_coordinates(self):
        src = [wall('W1', 1), wall('W2', 2)]
        ev = {'holeRegions': [area(), area(floor=2, key='二层卫生间')]}
        self.assertEqual(check(src, pair('A', 800, floor=1) + pair('B', 800, floor=2), ev), [])
        self.assertIn('pd-region', {i['check'] for i in check(src, pair('A', 800), ev)})

    def test_unknown_source_and_wrong_floor_fail(self):
        self.assertEqual(check([], [], {})[0]['check'], 'pd-basis-missing')
        self.assertEqual(check([], [], {'holeRegions': []}), [])
        self.assertEqual(check([wall('W1', 2)], [], {'holeRegions': [area()]})[0]['check'], 'pd-basis-invalid')
        self.assertEqual(self.inspect([], [area(y=60000)])[0]['check'], 'pd-basis-invalid')

    def test_moving_both_block_and_leader_into_room_fails_even_with_correct_count(self):
        found = self.inspect(pair('A', 800, y=900))
        self.assertEqual([(i['check'], i['object']) for i in found], [('pd-host-wall', 'AB')])

    def test_wrong_wall_and_source_approved_duct(self):
        def real_wall(h, a, b):
            return dict(handle=h, type='TDbWall', floor=1, grips=[a,b],
                        bounds=[[min(a[i],b[i])-100 for i in (0,1)], [max(a[i],b[i])+100 for i in (0,1)]])
        src = [real_wall('S', (0,0),(4000,0)), real_wall('N',(0,3200),(4000,3200)),
               real_wall('E',(4000,0),(4000,3200)), real_wall('W',(0,0),(0,3200)),
               real_wall('I',(0,1600),(4000,1600))]
        reg = dict(area(), sourceHandles=['S','W','E','I'])
        errors = check(src,pair('A',800,1600),{'holeRegions':[reg]})
        self.assertEqual([i['check'] for i in errors], ['pd-host-wall'])
        self.assertEqual(check(src,pair('A',800,0),{'holeRegions':[reg]}), [])
        reg['hostWallsByCode'] = {'PD1':['I']}
        reg['basis'] = '独立确认本内卫经 I 墙进入排风井'
        self.assertEqual(check(src,pair('A',800,1600),{'holeRegions':[reg]}), [])
        errors = check(src,pair('A',800,0),{'holeRegions':[reg]})
        self.assertEqual([i['check'] for i in errors], ['pd-host-wall'])

    def test_raw_table_cells_are_not_holes_and_misplaced_installed_holes_are_found(self):
        rows = pair('A',800)
        # Native table with nested legend labels, even when assigned this layer.
        rows.append(dict(handle='table',type='AcDbTable',layer=LAYER,parts=[{'value':'PD1'}]))
        self.assertEqual(self.inspect(rows), [])
        extra = [dict(row,layer='0') for row in pair('B',2200)]
        problems = self.inspect(rows+extra)
        self.assertEqual({p['check'] for p in problems}, {'pd-layer','pd-region-count'})
        self.assertEqual(next(p for p in problems if p['check']=='pd-region-count')['actual'], 2)
        self.assertIn('pd-label-type', {i['check'] for i in self.inspect(rows+[
            dict(type='AcDbBlockReference',handle='fake',layer=LAYER,blockName='PD1-print',parts=[{'value':'ＰＤ １'}])])})

    def test_empty_manifest_source_room_names_and_floor_coverage(self):
        src = [wall('W1',1),wall('W2',2,2000),
               dict(type='TDbText',handle='R',layer='F1_ROOM',geometry={'value':'卫生间'},
                    bounds=[[1500,600],[1800,800]])]
        ev = {'holeRegions':[]}
        self.assertEqual({i['check'] for i in check(src,[],ev)}, {'pd-basis-empty','pd-source-room-coverage'})
        ev['noWetAreas'] = {'floors':[1], 'basis':'复核全部楼层'}
        self.assertIn('pd-basis-empty', {i['check'] for i in check(src,[],ev)})
        ev['noWetAreas']['floors'] = [1,2]
        self.assertEqual([i['check'] for i in check(src,[],ev)], ['pd-source-room-coverage'])
        src[-1] = dict(src[-1],geometry={'value':'卫生间门高度：2400'})
        self.assertEqual(check(src,[],ev), [])

    def test_invalid_polygon_and_empty_counts_are_not_a_zero_hole_design(self):
        self.assertEqual(self.inspect([], [dict(area(),expected={})])[0]['check'], 'pd-basis-invalid')
        self.assertEqual(self.inspect([], [dict(area(),polygon=[[0,0],[4100,1000],[0,2000],[4000,0]])])[0]['check'], 'pd-basis-invalid')

    def test_two_holes_cannot_be_justified_by_splitting_one_surveyed_bath(self):
        corners = [(0,0),(4000,0),(4000,1600),(0,1600)]
        src = [dict(handle=h, type='TDbWall', floor=1, grips=[a,b],
                    bounds=[[min(a[i],b[i])-80 for i in (0,1)], [max(a[i],b[i])+80 for i in (0,1)]])
               for h,a,b in zip(('S','E','N','W'),corners,corners[1:]+corners[:1])]
        regions = [dict(area(key=name),sourceHandles=['S'],polygon=[[x,0],[x+2000,0],[x+2000,1600],[x,1600]])
                   for name,x in [('左侧',0),('右侧',2000)]]
        physical = pair('A',500) + pair('B',3500)
        self.assertEqual([i['check'] for i in check(src,physical,{'holeRegions':regions})], ['pd-room-split'])
        self.assertEqual(check(src,physical,{'holeRegions':[dict(area(count=2),sourceHandles=['S'])]}), [])
        src.append(dict(handle='middle', type='TDbWall',floor=1,grips=[[2000,0],[2000,1600]],bounds=[[1940,0],[2060,1600]]))
        self.assertEqual(check(src,physical,{'holeRegions':regions}), [])

    def test_pending_basis_cannot_authorize_installed_hole(self):
        for updates in ({'status':'pending'}, {'basis':'排风口待核后采用'}, {'pending':True}):
            with self.subTest(updates=updates):
                self.assertIn('pd-basis-invalid', {i['check'] for i in self.inspect(pair('A',800),[dict(area(),**updates)])})
        adopted = dict(area(), basis='排风口和数量已按湿区清单核定；结构降板待核')
        self.assertEqual(self.inspect(pair('A',800),[adopted]), [])

    def test_old_generic_notes_and_text_cells_outside_footprint_are_not_wet_rooms(self):
        rect = [(0,0),(4000,0),(4000,1600),(0,1600)]
        walls = [dict(type='TDbWall',handle=h,grips=[a,b],bounds=[[min(a[i],b[i])-100 for i in (0,1)],
                     [max(a[i],b[i])+100 for i in (0,1)]]) for h,a,b in zip('SENW',rect,rect[1:]+rect[:1])]
        notes = [dict(type='TDbText',handle=str(x),layer='PUB_TEXT',
                      geometry={'value':label},bounds=[[x,300],[x+100,500]]) for x,label in (
            (7400,'厨房'), (7200,'卫生间'), (3200,'卫生间门高度：2400'), (380,'客厅'))]
        # This archive has no wet areas. Generic notes outside the proper walls
        # and annotations about door heights cannot override its declared scope.
        ev = {'holeRegions':[], 'noWetAreas':{'floors':[1], 'basis':'已核本层为单一居室，无厨卫'}}
        self.assertEqual(check(walls+notes,[],ev), [])
        notes[-1]['geometry']['value'] = '厨房'
        self.assertIn('pd-source-room-coverage',{i['check'] for i in check(walls+notes,[],ev)})


if __name__ == '__main__':
    unittest.main()
