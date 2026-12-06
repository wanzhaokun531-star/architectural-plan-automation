import copy
import math
import unittest

from indoor_ac import select


def site():
    return dict(frontNormal=[0,-1], entranceEvidence='门厅正面', holes={'KD1':
                dict(kind='挂', diameterMM=80, heightMM=2600)}, systems=[], slots={})


def system(job, floor=1):
    s = dict(kind='挂', target=[0.,0.], rooms=[dict(name='卧室',floor=floor)], candidates=[])
    job['systems'].append(s)
    return s


def candidate(job, s, name, hole, normal, *, pipe_extra=0, width=900):
    nx,ny=normal
    tx,ty=-ny,nx
    def frame(near,far,half):
        return [[hole[0]+nx*d+tx*t,hole[1]+ny*d+ty*t] for d,t in
                ((near,-half),(near,half),(far,half),(far,-half))]
    job['slots'][name] = dict(frame=frame(180+pipe_extra,580+pipe_extra,width/2),textHeight=240)
    item=dict(slot=name, wall=name, body=frame(-350,-120,350), air=[-nx,-ny],
              kd='KD1', hole=hole, normal=normal, sleeveLength=240, leader=[hole,[hole[0]+500,hole[1]+500]],
              labelAt=[hole[0]+500,hole[1]+500])
    s['candidates'].append(item)
    return item


def wall(handle,a,b, floor=1):
    return dict(type='TDbWall',handle=handle,grips=[a,b],floor=floor,layer='A-WALL')


class PlacementTests(unittest.TestCase):
    def test_rear_before_side_and_farther_back_before_shorter_pipe(self):
        p=site()
        s=system(p)
        candidate(p,s,'front-half',[1000,-900],[1,0])
        candidate(p,s,'back-half',[1000,900],[1,0],pipe_extra=120)
        self.assertEqual(select(p)[0][1]['slot'],'back-half')
        candidate(p,s,'north',[0,3000],[0,1],pipe_extra=1000)
        self.assertEqual(select(p)[0][1]['slot'],'north')
        p['slots']['front-half']['host']='PLATFORM'
        self.assertEqual(select(p)[0][1]['slot'],'front-half')

    def test_rotated_front_and_translated_geometry(self):
        p=site()
        s=system(p)
        candidate(p,s,'side-a',[1000,-900],[1,0])
        candidate(p,s,'side-b',[1000,900],[1,0])
        theta=.58
        def transform(pnt, translate):
            x,y=pnt
            return [x*math.cos(theta)-y*math.sin(theta)+1e6*translate,
                    x*math.sin(theta)+y*math.cos(theta)-2e6*translate]
        for c in s['candidates']:
            for k in ('body','leader'): c[k]=[transform(x,1) for x in c[k]]
            for k in ('hole','labelAt'): c[k]=transform(c[k],1)
            for k in ('air','normal'): c[k]=transform(c[k],0)
        for slot in p['slots'].values():
            slot['frame']=[transform(x,1) for x in slot['frame']]
        s['target']=transform(s['target'],1)
        p['frontNormal']=transform(p['frontNormal'],0)
        report={}
        self.assertEqual(select(p,report=report)[0][1]['slot'],'side-b')
        self.assertAlmostEqual(report['systems'][0]['candidates'][1]['rearOffsetMM'],900)

    def test_same_floor_clearance_scale_and_floor_alias(self):
        for separation, valid in [(299.999,False),(300,True),(301,True)]:
            for scale in (1,1000):
                with self.subTest(separation=separation,scale=scale):
                    p=site()
                    for index, floor in enumerate((1,'1F')):
                        candidate(p,system(p,floor),str(index),[(900+separation)*index,2000],[0,1])
                    p['mmPerUnit']=scale
                    for s in p['systems']:
                        for c in s['candidates']:
                            for k in ('body','leader'):
                                c[k]=[[x/scale,y/scale] for x,y in c[k]]
                            for k in ('hole','labelAt'):
                                c[k]=[x/scale for x in c[k]]
                            c['sleeveLength']/=scale
                    for slot in p['slots'].values():
                        slot['frame']=[[x/scale,y/scale] for x,y in slot['frame']]
                    if valid:
                        report={}
                        select(p,report=report)
                        self.assertAlmostEqual(report['pairs'][0]['clearanceMM'],separation)
                    else:
                        with self.assertRaisesRegex(ValueError,'净距'):
                            select(p)
                        p['systems'][1]['rooms'][0]['floor']=2
                        self.assertEqual(len(select(p)),2)

    def test_joint_choice_and_scoped_obstacles(self):
        p=site()
        movable=system(p)
        candidate(p,movable,'rear',[0,2000],[0,1])
        candidate(p,movable,'side',[2100,900],[1,0])
        candidate(p,system(p),'fixed',[1000,2000],[0,1])
        report={}
        self.assertEqual([c['slot'] for _,c,_,_ in select(p,report=report)],['side','fixed'])
        self.assertIn('100.000000',report['systems'][0]['candidates'][0]['reason'])
        p['outdoorObstacles']=[dict(kind='装饰柱',floor=2,polygon=p['slots']['side']['frame'])]
        self.assertEqual(select(p)[0][1]['slot'],'side')
        p['outdoorObstacles'][0]['floor']=1
        with self.assertRaisesRegex(ValueError,'净距不足'):
            select(p)
        self.assertEqual(len(report['pairs']),1)

    def test_reserved_and_pipe_obstruction_change_selected_facade(self):
        p=site()
        s=system(p)
        candidate(p,s,'north',[0,2000],[0,1])
        candidate(p,s,'east',[1500,900],[1,0])
        p['rainwaterPipes']=[dict(tag='Y1',floor=1,point=[490,2300],radiusMM=55)]
        report={}
        self.assertEqual(select(p,report=report)[0][1]['slot'],'east')
        self.assertIn('Y1',report['systems'][0]['candidates'][0]['reason'])
        del p['rainwaterPipes']
        p['slots']['reserved'] = dict(p['slots']['north'],reserved=True)
        self.assertEqual(select(p)[0][1]['slot'],'east')

    def test_native_partition_and_rear_wall_review(self):
        p=site()
        s=system(p)
        s['rooms'][0]['point']=[0,0]
        candidate(p,s,'east',[1000,600],[1,0])
        rows=[wall('east',[1000,-1000],[1000,1000]), wall('rear',[-1000,1000],[1000,1000]),
              wall('front',[-1000,-1000],[1000,-1000]), wall('west',[-1000,-1000],[-1000,1000]),
              wall('remote',[4000,5000],[6000,5000])]
        for h, warning in [('rear',False),('front',True),('remote',True)]:
            s['rearWallReview']=dict(wall=h, reason='原生洞口占满或构造受限')
            report={}
            select(p,rows,report=report)
            self.assertEqual(bool(report['warnings']), warning)
        # A pretend balcony on an interior partition must not turn it exterior.
        rows.extend([wall('r1',[1000,1000],[3000,1000]),wall('r2',[3000,1000],[3000,-1000]),
                     wall('r3',[3000,-1000],[1000,-1000])])
        p['slots']['east']['balconySide']={'evidence':'r1'}
        with self.assertRaisesRegex(ValueError,'内隔墙'):
            select(p,rows)
        # A falsified platform handle cannot be an arbitrary wall.
        p['slots']['east']['host']='rear'
        with self.assertRaisesRegex(ValueError,'原生实物|类型不符'):
            select(p,rows)
        # A closed rectangle in the next room cannot masquerade as a platform.
        frame=p['slots']['east']['frame']
        rows.append(dict(handle='furniture',type='AcDbPolyline',layer='A-家具',floor=1,closed=True,
                         vertices=frame,bounds=[[1180,150],[1580,1050]]))
        p['slots']['east']['host']='furniture'
        with self.assertRaisesRegex(ValueError,'家具'):
            select(p,rows)
        # This unrelated external overlay cannot earn platform priority either.
        with self.assertRaisesRegex(ValueError,'家具'):
            select(p,[r for r in rows if r['handle'] not in ('r1','r2','r3')])

    def test_front_recess_requires_source_geometry(self):
        p=site()
        s=system(p)
        candidate(p,s,'front',[0,-2000],[0,-1])
        spec=dict(boundary=[[-500,-3100],[500,-3100],[500,-2050],[-500,-2050]],sideNormal=[1,0],evidence='R')
        p['slots']['front']['balconySide']=spec
        rows=[wall('front',[-2000,-2000],[2000,-2000])]
        with self.assertRaisesRegex(ValueError,'原生阳台'):
            select(p,rows)
        rows.append(dict(type='AcDbPolyline',handle='R',floor=1,layer='A-阳台',closed=True,
                         vertices=copy.deepcopy(spec['boundary'])))
        self.assertEqual(select(p,rows)[0][1]['slot'],'front')

    def test_inverted_normal_fails_even_when_frame_and_body_are_swapped(self):
        p=site()
        p['frontNormal']=[1,0]
        s=system(p)
        choice=candidate(p,s,'wrong',[0,2000],[0,-1])
        choice['air']=[0,-1]
        with self.assertRaisesRegex(ValueError,'内外侧'):
            select(p)

    def test_neighbour_room_machine_rejected_with_or_without_claimed_boundary(self):
        p=site()
        s=system(p)
        s['rooms'][0].update(handle='label-a',point=[0,0])
        rows=[wall('w',[-1000,-1000],[-1000,1000]),wall('rear-a',[-1000,1000],[1000,1000]),
              wall('rear-b',[1000,1000],[3000,1000]),wall('e',[3000,1000],[3000,-1000]),
              wall('front',[-1000,-1000],[3000,-1000]),wall('divider',[1000,-1000],[1000,1000]),
              dict(handle='label-a',layer='A-房间名称',type='TDbText',grips=[[0,100]],parts=[dict(kind='text',value='卧室')])]
        candidate(p,s,'rear-b',[2100,1000],[0,1])
        for claimed in (None,[[-1000,-1000],[3000,-1000],[3000,1000],[-1000,1000]]):
            if claimed:
                s['roomBoundary']=claimed
            with self.assertRaisesRegex(ValueError,'服务房间的原生墙围合'):
                select(p,rows)
        # Changing both the declared target and the room point cannot replace
        # the original room anchor while that entity is available.
        s['rooms'][0]['point']=[2000,200]
        s['target']=[2000,200]
        with self.assertRaisesRegex(ValueError,'原生房名'):
            select(p,rows)

    def test_no_partition_one_connected_living_room_and_unclosed_network_warning(self):
        p=site()
        s=system(p)
        s['rooms'][0].update(name='客厅',point=[0,0])
        rows=[wall('w',[-1000,-1000],[-1000,1000]),wall('rear',[-1000,1000],[3000,1000]),
              wall('e',[3000,1000],[3000,-1000]),wall('front',[-1000,-1000],[3000,-1000])]
        candidate(p,s,'rear',[2100,1000],[0,1])
        self.assertEqual(select(p,rows)[0][1]['slot'],'rear')
        report={}
        self.assertEqual(select(p,rows[:-1],report=report)[0][1]['slot'],'rear')
        self.assertTrue(any('房间归属待核' in w for w in report['warnings']))

    def test_closed_ground_apron_cannot_establish_existing_platform(self):
        p=site()
        s=system(p)
        candidate(p,s,'rear',[0,2000],[0,1])
        candidate(p,s,'side',[1000,500],[1,0])
        p['slots']['side']['host']='shape'
        frame=p['slots']['side']['frame']
        rows=[wall('rear',[-1000,2000],[1000,2000]),wall('side',[1000,-2000],[1000,2000]),
              dict(type='AcDbPolyline',handle='shape',floor=1,layer='A-散水',closed=True,vertices=frame,
                   bounds=[[1180,50],[1580,950]])]
        report={}
        self.assertEqual(select(p,rows,report=report)[0][1]['slot'],'rear')
        self.assertIn('身份凭据',report['systems'][0]['candidates'][1]['reason'])
        # A traced unnamed platform picks up its identity from a separate
        # native platform caption inside the actual footprint.
        rows[-1]['layer']='0'
        rows.append(dict(type='AcDbText',handle='tag',floor=1,layer='A-注释',grips=[[1320,380]],
                         parts=[dict(kind='text',value='设备平台')]))
        p['slots']['side']['platformLabelHandle']='tag'
        self.assertEqual(select(p,rows)[0][1]['slot'],'side')
        rows[-1]['grips']=[[4000,4000]]
        self.assertEqual(select(p,rows)[0][1]['slot'],'rear')
