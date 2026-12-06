import copy
import unittest

from shapely import affinity
from shapely.geometry import box

import indoor_ac
from p2_ac_review import audit_outdoors, minimum_clearance_mm
from test_indoor_ac import capture, project


def block(handle, shape, floor=1):
    points = list(shape.exterior.coords)[:-1]
    return dict(type='AcDbBlockReference', layer='J-空调机位', handle=handle, floor=floor,
                acParts=[dict(kind='frame', closed=True, points=points)])


def review(frames, extras=(), **project):
    return audit_outdoors([*frames,*extras], project, frames)


class OutdoorReopen(unittest.TestCase):
    def test_uses_rotated_frame_edges_not_extents_or_centres(self):
        a,b = box(0,0,900,320), box(0,620,900,940)
        for gap,passed in [(300,True), (299.999,False), (301,True)]:
            fa = affinity.rotate(a,33,origin=(0,0))
            fb = affinity.rotate(affinity.translate(b,0,gap-300),33,origin=(0,0))
            frames = [block('A',fa),block('B',fb)]
            frames[1]['bounds'] = [[0,9999],[1,10000]]
            result = review(frames)
            self.assertEqual(result['verified'],passed,result['issues'])
            self.assertAlmostEqual(result['pairs'][0]['clearanceMM'],gap,places=6)

    def test_drawing_units_and_threshold_validation(self):
        result = review([block('A',box(0,0,.9,.32)),block('B',box(0,.62,.9,.94))], mmPerUnit=1000)
        self.assertTrue(result['verified'])
        self.assertAlmostEqual(result['pairs'][0]['clearanceMM'],300)
        for bad in (20,True,float('inf'),float('nan')):
            with self.assertRaises(ValueError):
                minimum_clearance_mm({'outdoorClearanceMM':bad})

    def test_different_native_floors_same_xy(self):
        rect = box(0,0,900,320)
        result = review([block('A',rect,1),block('B',rect,'2F')], [
            dict(type='AcDbCircle', layer='F3_A-雨水立管',handle='P',bounds=[[0,0],[50,50]])])
        self.assertTrue(result['verified'],result['issues'])
        self.assertEqual([],result['pairs'])

    def test_circle_not_leader_and_missing_circle_is_visible(self):
        frames=[block('A',box(0,0,900,320))]
        leader=dict(handle='Y',floor=1,type='TDbSymbComposing',layer='A-雨水立管',
                    grips=[[1000,200]],parts=[dict(value='Y4')],bounds=[[200,40],[1120,660]])
        circle=dict(handle='CY',floor=1,type='AcDbCircle',layer='A-雨水立管',bounds=[[950,150],[1050,250]])
        passed=review(frames,[circle,leader])
        self.assertTrue(passed['verified'])
        self.assertEqual(passed['warnings'],[])
        missing=review(frames,[leader])
        self.assertTrue(any('未匹配实物管圆' in w for w in missing['warnings']))
        circle['bounds']=[[900,150],[1000,250]]
        collision=review(frames,[circle,leader])
        self.assertFalse(collision['verified'])
        self.assertEqual(collision['obstacleConflicts'][0]['obstacle'],'CY')

    def test_wrong_source_pipe_does_not_hide_real_pipe(self):
        frame=block('A',box(0,0,900,320))
        pipe=dict(handle='real',floor=1,type='AcDbCircle',layer='A-雨水立管',bounds=[[870,20],[920,70]])
        result=review([frame],[pipe],rainwaterPipes=[dict(tag='Y1',floor=1,point=[2000,50],radiusMM=25)])
        self.assertFalse(result['verified'])
        self.assertIn('real',result['issues'][0])
        self.assertTrue(result['warnings'])

    def test_rotated_native_column_empty_corner_should_pass(self):
        # The rectangular outer unit occupies only empty space in the column's AABB.
        corners=[(950,320),(1250,620),(950,920),(650,620)]
        column=dict(type='TDbColumn',layer='A-COLUMN',handle='C',floor=1,columnSection='矩形',
                    bounds=[[650,320],[1250,920]],grips=[(950,620),*corners])
        unit=block('A',box(650,319,720,355))
        self.assertTrue(review([unit],[column])['verified'])
        self.assertFalse(review([block('B',box(900,600,920,640))],[column])['verified'])

    def test_two_reopened_systems_superimposed_with_storey_tags(self):
        first=project()
        second=copy.deepcopy(first)
        second['slots']['second']=second['slots'].pop('north')
        sys=second['systems'][0]
        sys['rooms'][0].update(floor='2F',handle='A2')
        sys['candidates'][0].update(slot='second',wall='W2')
        # Generate each set of independent mock native geometry, then place it on
        # its own real storey. Both drawings deliberately share WCS coordinates.
        rows1=capture(first)
        rows2=copy.deepcopy(rows1)
        for row in rows1:
            row['floor']=1
        for row in rows2:
            row['floor']=2
            row['handle']+='2'
        first['slots'].update(second['slots'])
        first['systems'].append(sys)
        result=indoor_ac.check(rows1+rows2,first)
        self.assertTrue(result['verified'],result['issues'])
        self.assertEqual(result['outdoorPlacement']['pairs'],[])
        self.assertEqual(len(result['rooms']),2)

    def test_empty_corner_of_rotated_column_on_verification_entry(self):
        job=project()
        rows=capture(job)
        # Block bounds and the original diagonal lead line would both intersect
        # the frame if mistaken for the column footprint.
        corners=[(470,490),(770,790),(470,1090),(170,790)]
        rows.append(dict(type='TDbColumn',layer='A-COLUMN',handle='C',floor=1,columnSection='矩形',
                         bounds=[[170,490],[770,1090]],grips=[(470,790),*corners]))
        # Close to the lower tip, but off the column face.
        corners[:]=[(550,530),(850,830),(550,1130),(250,830)]
        rows[-1].update(bounds=[[250,530],[850,1130]],grips=[(550,830),*corners])
        result=indoor_ac.check(rows,job)
        self.assertTrue(result['verified'],result['issues'])

    def test_unregistered_spacing_runs_even_when_candidate_selection_fails(self):
        job=project()
        rows=capture(job)
        first=rows[-1]
        first['floor']=1
        other=copy.deepcopy(first)
        other.update(handle='extra',floor=1)
        # Actual independent geometry. The config still contains just one unit.
        for part in other['acParts']:
            for key in ('points','corners'):
                if key in part:
                    part[key]=[[x+1199,y] for x,y in part[key]]
        rows.append(other)
        job['systems'][0]['candidates'][0]['wall']='missing'
        result=indoor_ac.check(rows,job)
        self.assertFalse(result['verified'])
        pair,=result['outdoorPlacement']['pairs']
        self.assertEqual(pair['clearanceMM'],299)
        self.assertFalse(pair['passed'])


    def test_nearby_candidates_select_only_the_actual_nearest_frame(self):
        from p2_ac_review import compare_installed_slots
        near=box(0,0,900,320)
        rear=affinity.translate(near,0,40)
        room=dict(name='卧室',floor=1)
        system=dict(rooms=[room],candidates=[dict(slot='near'),dict(slot='rear')])
        job=dict(frontNormal=[0,-1],slots={k:dict(frame=list(shape.exterior.coords)[:-1])
                                          for k,shape in [('near',near),('rear',rear)]},systems=[system])
        chosen=[(system,system['candidates'][1],None,None)]
        for dy,passed,ambiguous in [(0,False,False),(17,False,False),(20,False,True),(40,True,False)]:
            with self.subTest(dy=dy):
                actual=affinity.translate(near,0,dy)
                report=review([block('O',actual)])
                issues=compare_installed_slots(report,job,chosen,80)
                self.assertEqual(not issues,passed,report)
                obs,=report['systems'][0]['observed']
                self.assertEqual(obs['ambiguous'],ambiguous)

    def test_uncorroborated_slots_cannot_split_neighbouring_frames_across_floors(self):
        a,b=box(0,0,900,320),box(1180,0,2080,320)
        frames=[block('A',a,None),block('B',b,None)]
        job=dict(slots={name:dict(frame=list(s.exterior.coords)[:-1]) for name,s in [('A',a),('B',b)]},
                 systems=[dict(rooms=[dict(name='卧室',floor=level)],candidates=[dict(slot=name)])
                          for name,level in [('A',1),('B',2)]])
        report=review(frames,**job)
        self.assertFalse(report['verified'])
        self.assertEqual(len(report['warnings']),2)
        self.assertTrue(any('XY 净距不足' in note for note in report['issues']))

