import unittest
import copy

from p0_holes import HOLE_BLOCK, LAYER
from p1_room_review import audit


def wall(h, a, b):
    return dict(handle=h,type='TDbWall',grips=[a,b],floor=1)


def opening(h, center, a, b):
    return dict(handle=h,type='TDbOpening',grips=[center,a,b],floor=1)


def name(h,xy,value='卫生间',**fields):
    return dict(handle=h,type='AcDbText',layer='A-房间名称',textInsertion=xy,
                parts=[dict(kind='text',value=value)],**fields)


def pd(block,leader,xy):
    x,y=xy
    return [dict(handle=block,type='AcDbBlockReference',layer=LAYER,blockName=HOLE_BLOCK,
                 bounds=[[x-60,y-80],[x+60,y+80]]),
            dict(handle=leader,type='TDbSymbComposing',layer=LAYER,grips=[xy],
                 parts=[dict(kind='text',value='PD1')])]


def cell(i, start, dx=2000):
    x=start+dx/2
    return dict(id=i,floor=1,polygon=[[start,0],[start+dx,0],[start+dx,2000],[start,2000]],interiors=[],
                doors=['door-'+i],sourceLabels=[],fixtures=[],wallHandles=['north-'+i,'between'],
                windows=[dict(handle='window-'+i,wall='north-'+i,center=[x,2000],
                              segment=[[x-350,2000],[x+350,2000]],usable=True)],
                exteriorWalls=[dict(handle='north-'+i,segment=[[start,2000],[x-350,2000]])])


class BathroomReviewTests(unittest.TestCase):
    def setUp(self):
        self.left=cell('LEFT',0)
        self.left['doors']+=['door-rear']
        self.right=cell('RIGHT',2000)
        self.layout=dict(rooms=[self.left,self.right],issues=[])
        self.primary=[wall('BETWEEN',[2000,0],[2000,2000])]
        # Native handles from the topology are canonical upper-case.
        for room in self.layout['rooms']:
            room['wallHandles']=[k.upper() for k in room['wallHandles']]
            for w in room['windows']:
                w['wall']=w['wall'].upper(); w['handle']=w['handle'].upper()
            for s in room['exteriorWalls']:
                s['handle']=s['handle'].upper()
            room['doors']=[k.upper() for k in room['doors']]
            win=room['windows'][0]
            x=win['center'][0]
            self.primary.extend([wall(win['wall'],[x-1000,2000],[x+1000,2000]),
                                 opening(win['handle'],win['center'],*win['segment'])])
        self.model=self.primary+[name('N1',[410,750]),name('N2',[2350,600])]+pd('B1','L1',[1000,2000])+pd('B2','L2',[3000,2000])
        self.evidence={}

    def result(self):
        return audit(self.primary,self.model,self.evidence,topology=self.layout)

    def checks(self):
        return [i['check'] for i in self.result()['issues']]

    def test_two_doors_one_room_and_adjacent_full_wall_one_each(self):
        result=self.result()
        self.assertEqual(result['issues'],[])
        self.assertEqual([[1,1],[1,1]],[[len(r['observedNames']),len(r['observedPD1'])] for r in result['rooms']])

    def test_extra_name_and_extra_pair_and_position(self):
        self.model += [name('N3',[1200,900])]+pd('B3','L3',[1500,2000])
        self.assertCountEqual(self.checks(),['p1-room-name-count','p1-pd1-count','p1-pd1-position'])

    def test_deleting_one_room_name_or_native_separator_is_detected(self):
        self.model=[r for r in self.model if r['handle'] not in ('N2','BETWEEN')]
        self.assertCountEqual(self.checks(),['p1-missing-separator','p1-room-name-count'])

    def test_wrong_room_window_and_same_total_never_cancel(self):
        self.model=[r for r in self.model if r['handle'] not in ('B2','L2')]
        self.model+=pd('B3','L3',[500,2000])
        self.assertCountEqual(self.checks(),['p1-pd1-count','p1-pd1-count','p1-pd1-position'])

    def test_standalone_label_whole_text_and_model_space_only(self):
        self.model.extend([name('NOTE',[450,720],'卫生间门高度：2400'),
                           name('TITLE',[450,720],space='paper'),
                           dict(name('TABLE',[450,720]),layer='A-图例表'),
                           dict(name('BL',[800,200]),type='AcDbBlockReference',layer='A-家具')])
        self.assertEqual(self.checks(),[])

    def test_label_from_another_room_cannot_hide_behind_one_valid_bath_name(self):
        self.model.append(name('EXTRA',[430,900],'卧室'))
        self.assertCountEqual(self.checks(),['p1-room-name-count','p1-room-name-use'])
        self.model=[r for r in self.model if r['handle']!='N1']
        self.assertEqual(self.checks(),['p1-room-name-use'])

    def test_source_adopted_solid_wall_must_remain_solid_in_final(self):
        self.left['windows'][0]['usable']=False
        self.model=[r for r in self.model if r['handle'] not in ('B1','L1')]
        self.model+=pd('B1','L1',[400,2000])
        self.assertEqual(self.checks(),['p1-pd1-host-unresolved'])
        self.evidence['bathroomExhaust']=[dict(doorHandle='DOOR-LEFT',wall='NORTH-LEFT',mode='exterior-wall',
                                              point=[400,2000],basis='user-confirmed',reference='本次确认采用北墙原孔')]
        self.assertEqual(self.checks(),[])
        north=next(row for row in self.model if row['handle']=='NORTH-LEFT')
        north.update(wallLeft=120,wallRight=0)
        self.model.append(opening('NEW',[400,2060],[200,2060],[600,2060]))
        self.assertEqual(self.checks(),['p1-vent-adoption'])
        self.model.pop()
        self.evidence['bathroomExhaust'][0]['point']=[1000,2000]
        self.assertEqual(self.checks(),['p1-vent-adoption'])

    def test_ambiguous_or_still_pending_adoption_cannot_override(self):
        self.evidence['bathroomExhaust']=[dict(doorHandle='DOOR-LEFT',wall='NORTH-LEFT',mode='exterior-wall',
                                              point=[350,2000],basis='排风待核')]
        self.assertIn('p1-vent-adoption',self.checks())
        self.right['doors'].append('DOOR-LEFT')
        self.assertEqual(self.checks(),['p1-vent-adoption'])

    def test_orphan_block_or_wrong_floor_leader_fails(self):
        for value in ('N2','B2','L2'):
            row=next(x for x in self.model if x['handle']==value);row['floor']=1
        self.model[-1]['floor']=2
        self.assertCountEqual(self.checks(),['p1-pd1-pair','p1-bath-hole-unpaired','p1-pd1-count'])

    def test_partial_window_needs_specific_confirmation_and_visible_adopted_segment(self):
        win=self.left['windows'][0]
        win.update(usable=False,center=[0,2000],segment=[[0,2000],[400,2000]])
        srcwall=next(row for row in self.model if row['handle']==win['wall'])
        srcwall['grips'][0]=[-600,2000]
        srcwin=next(row for row in self.model if row['handle']==win['handle'])
        srcwin['grips']=[[0,2000],[-400,2000],[400,2000]]
        self.model=[r for r in self.model if r['handle'] not in ('B1','L1')]
        self.model+=pd('B1','L1',[200,2000])
        self.assertIn('p1-pd1-host-unresolved',self.checks())
        self.evidence['bathroomExhaust']=[dict(doorHandle='DOOR-LEFT',wall=win['wall'],mode='partial-window',
                                              windowHandle=win['handle'],basis='user-confirmed',
                                              reference='用户确认本室所占窗段中点')]
        self.assertEqual(self.checks(),[])
        srcwin['grips']=[[0,2000],[-100,2000],[100,2000]]
        self.assertIn('p1-vent-adoption',self.checks())

    def test_eccentric_exterior_wall_uses_actual_window_center_and_correct_side(self):
        wall=next(r for r in self.model if r['handle']=='NORTH-LEFT')
        win=next(r for r in self.model if r['handle']=='WINDOW-LEFT')
        wall.update(wallLeft=120,wallRight=0)
        for p in win['grips']:
            p[1]+=60
        self.model=[r for r in self.model if r['handle'] not in ('B1','L1')]
        self.model+=pd('B1','L1',[1000,2060])
        self.assertEqual(self.checks(),[])
        wall.update(wallLeft=0,wallRight=120)
        self.assertIn('p1-pd1-host-unresolved',self.checks())

    def test_window_wall_and_pd1_moved_together_into_bath(self):
        self.model=copy.deepcopy(self.model)
        for r in self.model:
            if r['handle'] in ('NORTH-LEFT','WINDOW-LEFT'):
                r['grips']=[[x,y-500] for x,y in r['grips']]
        self.model=[r for r in self.model if r['handle'] not in ('B1','L1')]+pd('B1','L1',[1000,1500])
        self.assertIn('p1-pd1-host-unresolved',self.checks())
        self.assertIn('p1-missing-separator',self.checks())

    def test_new_physical_partition_and_unchanged_short_screen(self):
        self.model.append(wall('ADD',[500,0],[500,1300]))
        self.assertEqual(self.checks(),[])
        self.model[-1]['grips'][1]=[500,2000]
        self.assertIn('p1-room-partition-changed',self.checks())

    def test_oblique_new_separator_with_tiny_end_gaps_and_real_door_jambs(self):
        self.model.append(wall('LOWER',[500.04,.10],[699.8,499.5]))
        self.model.append(wall('UPPER',[900.2,1000.5],[1299.96,1999.9]))
        self.assertNotIn('p1-room-partition-changed',self.checks())
        self.model.append(opening('ADDED-DOOR',[800,750],[699.8,499.5],[900.2,1000.5]))
        self.assertIn('p1-room-partition-changed',self.checks())

    def test_wrong_floor_host_does_not_validate_the_window(self):
        self.model=copy.deepcopy(self.model)
        next(r for r in self.model if r['handle']=='WINDOW-LEFT')['floor']=2
        self.assertIn('p1-pd1-host-unresolved',self.checks())

    def test_hidden_labels_or_holes_and_plain_pd1_cannot_pass(self):
        next(r for r in self.model if r['handle']=='N1')['visibleForPlot']=False
        self.model[-1]['visibleForPlot']=False
        self.model.append(dict(name('TEXT-PD',[1000,900],'PD1'),layer=LAYER))
        self.assertCountEqual(self.checks(),['p1-room-name-count','p1-pd1-hidden','p1-pd1-pair'])

    def test_actual_block_reader_fields_count_visible_dynamic_name_once(self):
        self.model.append(dict(handle='EXTRA',type='AcDbBlockReference',layer='A-房间名称',
                               blockName='*U13',effectiveBlockName='房间名称',isDynamicBlock=True,
                               dynamicProperties={'可见性1':'卫生间'},blockPosition=[500,800],visibleForPlot=True))
        self.assertEqual(self.checks(),['p1-room-name-count'])
        self.model[-1]['visibleForPlot']=False
        self.assertEqual(self.checks(),[])

    def test_legacy_native_readback_unreadable_retained_room_block_is_flagged(self):
        self.left['sourceLabels']=['EXTRA']
        self.model.append(dict(handle='EXTRA',type='AcDbBlockReference',layer='A-房间名称',
                               blockName='*U13',isDynamicBlock=True,bounds=[[490,780],[610,850]]))
        self.assertEqual(self.checks(),['p1-room-name-unreadable'])
