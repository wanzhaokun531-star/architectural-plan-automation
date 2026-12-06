import math
import unittest

from p1_rooms import analyze, is_bathroom_name


def wall(handle, a, b, floor='1', **kwargs):
    return dict(type='TDbWall',handle=handle,floor=floor,grips=[a,b],**kwargs)


def rectangle(floor='1'):
    p=[(0,0),(6000,0),(6000,2400),(0,2400)]
    return [wall(f'{floor}W{i}',v,p[(i+1)%4],floor) for i,v in enumerate(p)]


def opening(kind,handle,a,b,floor='1'):
    center=[(x+y)/2 for x,y in zip(a,b)]
    return dict(type='TDbOpening',handle=handle,grips=[center,a,b],openingKind=kind,floor=floor)


def text(handle,p,value, layer='A-房间名称',floor='1'):
    return dict(type='TDbText',layer=layer,handle=handle,floor=floor,
                geometry=dict(children=[dict(type='AcDbText',value=value,position=p)]))


def wc(handle,p,floor='1'):
    return dict(type='AcDbBlockReference',handle=handle,floor=floor,grips=[p],
                geometry=dict(dynamicProperties={'可见性1':'马桶'}))


class BathroomTopologyTests(unittest.TestCase):
    def test_two_doors_in_one_enclosure_share_one_room(self):
        model=rectangle()+[wc('A',(1000,1000)),text('B',(4500,1000),'卫生间'),
            opening('门','D',(400,0),(1100,0)),opening('门','E',(3500,0),(4200,0)),
            opening('窗','X',(3850,2400),(4650,2400))]
        out=analyze(model)
        self.assertEqual(out['issues'],[])
        room,=out['rooms']
        self.assertEqual(room['doors'],['D','E'])
        self.assertEqual((room['sourceLabels'],room['fixtures']),(['B'],['A']))
        self.assertTrue(room['windows'][0]['usable'])
        self.assertEqual(analyze(reversed(model)),out)

    def test_adjacent_toilets_across_real_partition_keep_separate_windows(self):
        model=rectangle()+[wall('PART',(3000,0),(3000,2400)),
            wc('A',(800,1000)),wc('B',(4300,1000)),
            opening('门','D',(400,0),(1100,0)),opening('门','E',(3500,0),(4200,0)),
            opening('窗','X',(600,2400),(1500,2400)),opening('窗','Y',(3400,2400),(4300,2400))]
        out=analyze(model)
        self.assertFalse(out['issues'])
        self.assertEqual(len(out['rooms']),2)
        for rm in out['rooms']:
            self.assertIn('PART',rm['wallHandles'])
            self.assertEqual((len(rm['doors']),len(rm['windows'])),(1,1))
            self.assertEqual(rm['windows'][0]['handle'], 'X' if 'A' in rm['fixtures'] else 'Y')
        opened=analyze([r for r in model if r['handle']!='PART'])
        self.assertEqual(len(opened['rooms']),1)

    def test_cross_room_window_overlap_keeps_true_center_and_remaining_solid_wall(self):
        out=analyze(rectangle()+[wall('PART',(3000,0),(3000,2400)),wc('A',(4500,1500)),
            opening('窗','X',(1600,2400),(3400,2400))])
        room,=out['rooms']
        span,=room['windows']
        self.assertFalse(span['usable'])
        self.assertEqual(span['center'],[2500,2400])
        self.assertEqual({tuple(p) for p in span['segment']},{(3000,2400),(3400,2400)})
        wall_part,=[r for r in room['exteriorWalls'] if r['handle']=='1W2']
        self.assertEqual({tuple(p) for p in wall_part['segment']},{(3400,2400),(6000,2400)})

    def test_unclosed_wall_and_conflicting_room_use_require_review(self):
        gap=analyze(rectangle()[:-1]+[wc('A',(1000,1000))])
        self.assertEqual(gap['rooms'],[])
        self.assertEqual(gap['issues'][0]['check'],'p1-room-enclosure')
        conflict=analyze(rectangle()+[wc('A',(1000,1000)),text('B',(4500,800),'卧室')])
        self.assertEqual(conflict['rooms'],[])
        self.assertEqual(conflict['issues'][0]['check'],'p1-room-use')

    def test_dynamic_fixture_inside_wall_uses_unique_adjoining_room_name(self):
        partition=wall('P',(3000,0),(3000,2400),bounds=[(2880,0),(3120,2400)])
        model=rectangle()+[partition,wc('A',(3070,1000)),
            text('B',(4400,1000),'卧室'),text('C',(1500,1000),'卫')]
        out=analyze(model)
        self.assertFalse(out['issues'])
        room,=out['rooms']
        self.assertEqual((room['fixtures'],room['sourceLabels']),(['A'],['C']))

    def test_separate_storeys_even_when_drawing_coordinates_overlap(self):
        out=analyze(rectangle('1')+rectangle('2')+[wc('A',(1000,1000),'1'),wc('B',(2000,900),'2')])
        self.assertFalse(out['issues'])
        self.assertEqual(sorted(r['floor'] for r in out['rooms']),['1','2'])
        unknown=analyze(rectangle('1')+rectangle('2')+[wc('A',(1000,1000),None)])
        self.assertEqual(unknown['issues'][0]['check'],'p1-room-enclosure')

    def test_untagged_partition_is_assigned_only_to_a_unique_storey(self):
        partition=wall('P',(3000,0),(3000,2400),None)
        wet=[wc('A',(600,800)),wc('B',(5400,1000))]
        tiled=analyze(rectangle()+[partition]+wet)
        self.assertEqual(len(tiled['rooms']),2)
        self.assertFalse(tiled['issues'])
        overlapped=analyze(rectangle()+rectangle('2')+[partition]+wet)
        self.assertIn(('P','p1-room-floor'),[(i['object'],i['check']) for i in overlapped['issues']])

    def test_threshold_connects_verified_wall_ends_but_an_open_gap_does_not(self):
        model=rectangle()+[wall('P1',(3000,0),(3000,700)),wall('P2',(3000,1550),(3000,2400)),
            wc('A',(900,1000)),wc('B',(4400,1000))]
        self.assertEqual(len(analyze(model)['rooms']),1)
        out=analyze(model+[opening('门','D',(3000,700),(3000,1550))])
        self.assertFalse(out['issues'])
        self.assertEqual([r['doors'] for r in out['rooms']],[['D'],['D']])

    def test_text_notes_and_tooltip_do_not_create_wet_cells(self):
        model=rectangle()+[text('N',(1000,1100),'卫生间门高度：2400'),text('M',(100,100),'卫','图签'),
            text('P',(500,100),'卫生间','房间名称')|dict(space='paper'),
            dict(type='AcDbBlockReference',handle='X',floor='1',grips=[(1000,1100)],
                 effectiveBlockName='马桶',geometry=dict(dynamicProperties={'可见性1':'洗手盆'}))]
        self.assertEqual(analyze(model),dict(rooms=[],issues=[]))
        for value in ('卫生间1','主 卫','二层 公卫','卫生间（一）','F2-卫生间2','私卫','无障碍卫生间'):
            self.assertTrue(is_bathroom_name(value),value)
        for value in ('卫生间门','卫生间门高度：2400','厨房','项目2卫生间数量'):
            self.assertFalse(is_bathroom_name(value),value)

    def test_wall_end_tolerance_closes_partition_but_real_passage_stays_open(self):
        outer = rectangle()
        fixtures = [wc('A',(1000,1000)), wc('B',(4000,1000))]
        close = wall('P',(3000,.1),(3000,2399.9))
        out = analyze(outer + fixtures + [close])
        self.assertEqual(out['issues'], [])
        self.assertCountEqual([r['fixtures'] for r in out['rooms']], [['A'],['B']])
        self.assertTrue(all('P' in r['wallHandles'] for r in out['rooms']))
        passage = analyze(outer + fixtures + [wall('P',(3000,700),(3000,2400))])
        self.assertEqual(len(passage['rooms']), 1)

    def test_floor_tagged_clues_in_untagged_walls_require_consistent_level(self):
        boundary = rectangle(None)
        first = text('A',(1000,1000),'卫生间',floor='1')
        out = analyze(boundary + [first])
        self.assertEqual(out['issues'], [])
        self.assertEqual([r['floor'] for r in out['rooms']], ['1'])
        mixed = analyze(boundary + [first,wc('B',(3900,1000),'2')])
        self.assertEqual(mixed['rooms'], [])
        self.assertEqual(mixed['issues'][0]['check'], 'p1-room-floor')
        wrong_window = analyze(boundary + [first,opening('窗','W',(2200,0),(3300,0),'2')])
        self.assertEqual(wrong_window['rooms'][0]['windows'], [])
        self.assertIn('p1-room-floor', [r['check'] for r in wrong_window['issues']])

    def test_oblique_tolerance_joints_and_external_window_use_one_network(self):
        angle = math.radians(33)
        for gap, count in ((.1,2),(650,1)):
            with self.subTest(gap=gap):
                rows = rectangle()+[wall('P',(3000,gap),(3000,2400-gap)),
                    wc('A',(800,900)),wc('B',(4300,900)),
                    opening('窗','X',(600,2400),(1500,2400)),opening('窗','Y',(3400,2400),(4300,2400))]
                for row in rows:
                    row['grips'] = [(x*math.cos(angle)-y*math.sin(angle),x*math.sin(angle)+y*math.cos(angle))
                                    for x,y in row['grips']]
                out = analyze(rows)
                self.assertEqual(out['issues'], [])
                self.assertEqual(len(out['rooms']), count)
                if count==2:
                    for room in out['rooms']:
                        self.assertIn('P',room['wallHandles'])
                        self.assertEqual([w['handle'] for w in room['windows']],['X' if 'A' in room['fixtures'] else 'Y'])

    def test_wall_fixture_beside_unlabelled_room_is_not_forced_into_named_bath(self):
        part = wall('P',(3000,0),(3000,2400),bounds=[(2880,0),(3120,2400)])
        model = rectangle()+[part,wc('A',(3070,1000)),text('B',(1500,1000),'卫')]
        out = analyze(model)
        self.assertEqual(out['rooms'][0]['fixtures'], [])
        self.assertIn(('A','p1-room-enclosure'), [(r['object'],r['check']) for r in out['issues']])

    def test_room_block_actual_state_and_nested_native_room_text(self):
        tag = dict(handle='T',type='AcDbBlockReference',grips=[(1200,1000)],floor='1',
                   layer='PUB_TEXT',effectiveBlockName='动态房间名称',
                   geometry={'dynamicProperties':{'可见性1':'男卫'}})
        self.assertEqual(analyze(rectangle()+[tag])['rooms'][0]['sourceLabels'], ['T'])
        reopened = {k:v for k,v in tag.items() if k not in ('geometry','grips')}
        reopened.update(blockPosition=(1200,1000),dynamicProperties={'可见性1':'男卫'},visibleForPlot=True)
        self.assertEqual(analyze(rectangle()+[reopened])['rooms'][0]['sourceLabels'], ['T'])
        hidden = dict(tag, geometry={'dynamicProperties':{'可见性1':'男卫'},
                          'children':[{'type':'AcDbText','value':'卧室'}]})
        self.assertEqual(analyze(rectangle()+[hidden])['rooms'], [])
        for other in (dict(tag,effectiveBlockName='通用家具'), dict(tag,layer='F1_图例'),dict(tag,visibleForPlot=False),
                      dict(tag,space='paper')):
            self.assertEqual(analyze(rectangle()+[other]), dict(rooms=[],issues=[]))
        native = text('S',(1400,1000),'卫生间-A')
        native['geometry']={'children':[native['geometry']]}
        self.assertEqual(analyze(rectangle()+[native])['rooms'][0]['sourceLabels'], ['S'])

    def test_unbound_pub_text_and_bad_window_center_are_reported(self):
        outside = analyze(rectangle()+[text('S',(10000,20000),'公卫','PUB_TEXT')])
        self.assertEqual(outside['issues'][0]['object'], 'S')
        bad = opening('窗','W',(2000,2400),(3000,2400))
        for center in (None,[4200,2400]):
            bad['grips'][0] = center
            out = analyze(rectangle()+[wc('A',(1600,1300)),bad])
            self.assertEqual(out['rooms'][0]['windows'], [])
            self.assertIn(('W','p1-room-window-center'), [(r['object'],r['check']) for r in out['issues']])


if __name__=='__main__':
    unittest.main()
