from pathlib import Path
import tempfile
import unittest

import pymupdf
from ac_plot_clearance import ACPrintInk, leader_crossings
from p2_ac_review import outdoor_obstacles, obstacle_intersects
from shapely.geometry import box


class ACPrintTests(unittest.TestCase):
    def _ink(self, *, named=True, background=1.0, foreign=True, mask=False, on_top=False):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder)/'test.pdf'
            doc=pymupdf.open()
            p=doc.new_page(width=100,height=100)
            text=doc.add_ocg('J-空调机位') if named else 0
            other=doc.add_ocg('WALL') if named else 0
            p.draw_rect(p.rect,color=None,fill=(background,background,background),oc=other)
            def line():
                p.draw_line((25,52),(70,52),width=.9,color=(0,0,0),oc=other)
            if foreign and not on_top: line()
            if mask: p.draw_rect((30,43,65,62),fill=(1,1,1),color=None,oc=text)
            p.draw_line((39,46),(46,59),width=1,color=(0,0,0),oc=text)
            if foreign and on_top: line()
            doc.save(pdf)
            doc.close()
            with pymupdf.open(pdf) as vd, ACPrintInk(pdf,{'J-空调机位'}) as detector:
                return detector.measure(vd[0],[(38,45),(54,45),(54,60),(38,60)])

    def test_non_ac_ink_and_full_sheet_fill(self):
        self.assertGreater(self._ink()['visibleOtherLayerPixels'],0)
        self.assertEqual(self._ink(background=.32,foreign=False)['visibleOtherLayerPixels'],0)
        self.assertGreater(self._ink(background=.45)['visibleOtherLayerPixels'],0)

    def test_draw_order_and_opaque_text_background(self):
        self.assertEqual(self._ink(mask=True)['visibleOtherLayerPixels'],0)
        self.assertGreater(self._ink(mask=True,on_top=True)['visibleOtherLayerPixels'],0)

    def test_no_layer_separation_is_explicit(self):
        self.assertEqual('unverified',self._ink(named=False)['coverage'])

    def test_ac_diagonal_not_leader_and_storeys_not_mixed(self):
        areas = [[0,0],[10,0],[10,10],[0,10]]
        rows={'A':dict(handle='A',acParts=[dict(value='AC',corners=areas),
                     dict(kind='line',points=[[-5,5],[15,5]])]),
              'B':dict(handle='B',acParts=[dict(value='AC',corners=[[x+50,y] for x,y in areas])]),
              'L':dict(handle='L',parts=[dict(kind='line',a=[-5,0],b=[15,0])]),
              'M':dict(handle='M',vertices=[[-5,5],[15,5]])}
        systems=[dict(block='A',leader='L',roomList=[dict(floor=1)]),
                 dict(block='B',leader='M',roomList=[dict(floor=2)])]
        self.assertEqual([],leader_crossings(systems,rows,['建施-01','建施-02']))
        systems[1]['roomList'][0]['floor']=1
        hit,=leader_crossings(systems,rows,['建施-01','建施-02'])
        self.assertEqual((hit['leader'],hit['block'],hit['lengthDrawingUnits']),('M','A',10.0))

    def test_compact_anonymous_exterior_block(self):
        verts = [[0,0],[260,0],[260,260],[0,260]]
        row=dict(handle='DEC',layer='A-室外构件',type='AcDbBlockReference',blockName='*U42',effectiveBlockName='ZDR-0268',
                 bounds=[[0,0],[260,260]],geometry=dict(children=[dict(type='AcDbPolyline',closed=True,vertices=verts)]))
        obs,=outdoor_obstacles([row],{})
        self.assertTrue(obstacle_intersects(obs,box(215,210,300,290)))
        self.assertEqual(obs['source'],'native')
        del row['geometry']
        obs,=outdoor_obstacles([row],{})
        self.assertEqual(obs['source'],'unresolved-bounds')
        row['geometry']=dict(children=[dict(type='AcDbLine',a=[0,0],b=[260,260])])
        self.assertEqual([],outdoor_obstacles([row],{}))

