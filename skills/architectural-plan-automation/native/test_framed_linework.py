import math
import unittest
import ezdxf
from framed_linework import frames, measured_swings, radial_stairs, compare_openings, confirmed_uniform_height


class FramedSourceTests(unittest.TestCase):
    def test_drawing_field_excludes_the_title_strip(self):
        model = ezdxf.new().modelspace()
        def border(x1,y1,x2,y2):
            return model.add_lwpolyline([(x1,y1),(x2,y1),(x2,y2),(x1,y2)],close=True,
                                       dxfattribs={'layer':'PUB_TITLE'})
        outer=border(0,0,100,100)
        border(4,12,96,96)
        model.add_text('一层平面图',dxfattribs={'insert':(45,5)})
        model.add_text('层高：3300mm',dxfattribs={'insert':(40,60)})
        sheet,=frames(model)
        self.assertEqual((sheet['frame'],sheet['heightMM']),(outer.dxf.handle,3300))
        separate=border(120,0,220,100)
        with self.assertRaisesRegex(ValueError,separate.dxf.handle):frames(model)
        model.delete_entity(separate)
        sibling=border(4,2,20,9)
        with self.assertRaisesRegex(ValueError,sibling.dxf.handle):frames(model)

    def test_nested_borders_with_the_same_title_make_one_sheet(self):
        model = ezdxf.new().modelspace()
        def border(low, high):
            return model.add_lwpolyline([(low, low), (high, low), (high, high), (low, high)],
                                       close=True, dxfattribs={'layer': 'PUB_TITLE'})
        border(5, 95)
        outer = border(0, 100)
        title = model.add_text('一层平面图', dxfattribs={'insert': (45, 45)})
        height = model.add_text('层高：3300mm', dxfattribs={'insert': (2, 2)})
        sheet, = frames(model)
        self.assertEqual((sheet['frame'], sheet['titles'], sheet['heightSource']),
                         (outer.dxf.handle, [title.dxf.handle], height.dxf.handle))
        border(40, 110)
        with self.assertRaisesRegex(ValueError, '未嵌套'):
            frames(model, require_height=False)

    def test_distinct_titles_on_nested_sheets_are_still_ambiguous(self):
        model = ezdxf.new().modelspace()
        for size in (60, 100):
            model.add_lwpolyline([(0, 0), (size, 0), (size, size), (0, size)],
                                 close=True, dxfattribs={'layer': 'BORDER'})
        model.add_text('一层平面图', dxfattribs={'insert': (40, 40)})
        model.add_text('二层平面图', dxfattribs={'insert': (90, 90)})
        with self.assertRaisesRegex(ValueError, '待核图框'):
            frames(model, require_height=False)

    def test_crossed_curved_open_or_extra_frame_edges_do_not_own_a_title(self):
        corners = [(0, 0, 0), (100, 0, 0), (100, 100, 0), (0, 100, 0)]
        variants = [(corners, False), ([corners[i] for i in (0, 2, 3, 1)], True),
                    ([(0, 0, .2), *corners[1:]], True), (corners + [(50, 20, 0)], True),
                    (corners + [corners[0], (50, 20, 0)], False),
                    (corners + [corners[0], (110, 0, 0)], False)]
        for points, closed in variants:
            with self.subTest(points=points, closed=closed):
                model = ezdxf.new().modelspace()
                model.add_lwpolyline(points, format='xyb', close=closed, dxfattribs={'layer': 'BORDER'})
                model.add_text('一层平面图', dxfattribs={'insert': (45, 45)})
                with self.assertRaises(ValueError):
                    frames(model, require_height=False)

    def test_open_border_can_retrace_part_of_its_first_edge_after_closing(self):
        model = ezdxf.new().modelspace()
        model.add_lwpolyline([(0,0), (100,0), (100,80), (0,80), (0,0), (97,0)],
                             dxfattribs={'layer': 'BORDER'})
        model.add_text('一层平面图', dxfattribs={'insert': (45, 45)})
        sheet, = frames(model, require_height=False)
        self.assertEqual(sheet['bounds'], [0,0,100,80])

    def test_height_confirmation_binds_to_original_and_each_jamb_pair(self):
        survey = dict(sourceSHA256='a', hingedOpenings=[dict(jambs=['1','2']),dict(jambs=['3','4'])])
        adoption = dict(sourceSHA256='a', basis='user-confirmed', heightMM=2400,
                        sourceJambs=[['4','3'],['2','1']])
        self.assertEqual(confirmed_uniform_height(survey, adoption),2400)
        self.assertIsNone(confirmed_uniform_height(survey, None))
        for invalid in [dict(sourceSHA256='b'),dict(sourceJambs=[['1','2']]),dict(heightMM=float('nan'))]:
            with self.assertRaises(ValueError):
                confirmed_uniform_height(survey,{**adoption,**invalid})

    def test_jambs_set_width_even_with_a_threshold_and_an_offset_swing(self):
        doc=ezdxf.new()
        m=doc.modelspace()
        for x in (0,800):
            m.add_line((x,0),(x,120))
        m.add_line((-500,0),(0,0))
        m.add_line((800,0),(1800,0))
        m.add_line((0,120),(800,120))
        m.add_lwpolyline([(0,120),(40,120),(40,770),(0,770)],close=True)
        m.add_arc((115,115),665,0,99)
        o,=measured_swings(m)
        self.assertEqual(o['widthMM'],800)
        self.assertEqual(len(o['leaves']),1)
        self.assertEqual(o['leaves'][0]['side'],1)
        leaf=m.query('LWPOLYLINE').first
        arc=m.query('ARC').first
        leaf.dxf.elevation=3000
        arc.dxf.center=(115,115,3000)
        self.assertEqual(measured_swings(m),[])
        leaf.dxf.elevation=0
        arc.dxf.center=(115,115,0)
        m.query('ARC').first.dxf.layer='家具'
        self.assertEqual(measured_swings(m),[])

    def test_radial_treads_intersect_both_boundary_arcs(self):
        roster=[dict(floor=1,bounds=[-2000,-2000,2000,2000])]
        for start,end,stations,expected in [(0,30,[100,110,120,130],0),(350,25,[350,0,10,20],1)]:
            model=ezdxf.new().modelspace()
            for radius in (500,1100):model.add_arc((0,0),radius,start,end)
            for angle in stations:
                radians=math.radians(angle)
                model.add_line(*[(r*math.cos(radians),r*math.sin(radians)) for r in (500,1100)])
            self.assertEqual(len(radial_stairs(model,roster)),expected)

    def test_floor_note_belongs_to_enclosing_frame(self):
        m=ezdxf.new().modelspace()
        for i,(title,height) in enumerate([('一层平面图','3600mm'),('二层平面图','3.3m')]):
            x=i*15000
            m.add_lwpolyline([(x,0),(x+10000,0),(x+10000,8000),(x,8000),(x,0)],
                             dxfattribs={'layer':'PUB_TITLE'})
            m.add_text(title,dxfattribs={'insert':(x+400,400)})
            m.add_text('层高：'+height,dxfattribs={'insert':(x+400,220)})
        self.assertEqual([(r['floor'],r['heightMM']) for r in frames(m)],[(1,3600),(2,3300)])

    def test_same_jamb_with_different_leaf_reach_is_reported(self):
        survey=dict(sourceSHA256='original',hingedOpenings=[dict(axis='H',center=0,lo=0,hi=800,
            floor=1,jambs=['a','b'],widthMM=800,leaves=[dict(side=1,leafBounds=[0,0,40,700])])])
        saved=dict(readOnly=True,drawingSHA256='reopened',entities=[dict(id='D',space='model',owner='',visible=True,
            type='TDbOpening',openingInk={'grips':[[400,0],[0,0],[800,0]],'straight':[[[0,0],[0,780]]]})])
        result=compare_openings(survey,saved,[0,0,0])['doors'][0]
        self.assertEqual(result['nativeMatches'],['D'])
        self.assertEqual(result['reachDeltaMM'],80)
        self.assertFalse(result['sourceSideReachMatches'])
