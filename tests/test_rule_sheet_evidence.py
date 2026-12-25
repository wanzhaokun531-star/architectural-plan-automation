"""Small source/result pairs for the standard orthogonal plan route."""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

from shapely.geometry import Polygon

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_sheet_evidence import (contour, square_metres, display, source_boundaries,
                                 recesses, check_returns, label_gap, template_sources)


def walls():
    pts = [(0,0),(4600,0),(4600,3600),(3000,3600),(3000,2400),(0,2400)]
    return {str(i):dict(type='TDbWall',wallStart=p,wallEnd=q,wallLeft=100,wallRight=100)
            for i,(p,q) in enumerate(zip(pts,pts[1:]+pts[:1]))}


class SheetEvidence(unittest.TestCase):
    def test_wall_face_retains_recess(self):
        model = walls()
        shell = contour(model,model)
        self.assertEqual(square_metres(shell['face']),Decimal('14.64'))
        self.assertEqual(len(list(recesses(shell['axis']))),1)
        model['2']['wallRight'] = 0
        self.assertIsNone(contour(model,model))

    def test_unclosed_wall_loop_not_filled(self):
        model = walls()
        del model['1']
        self.assertIsNone(contour(model,model))

    def test_unrounded_sum_before_display(self):
        poly = Polygon([(0,0),(1000,0),(1000,1004),(0,1004)])
        raw = square_metres(poly)
        self.assertEqual(display(raw),'1.00')
        self.assertEqual(display(raw+raw),'2.01')

    def test_nonplotting_ledger_uses_unique_enclosed_label(self):
        model = dict(
            A=dict(type='AcDbPolyline',layer='面积核对-计入',visibleForPlot=False,closed=True,
                   vertices=[[0,0],[5000,0],[5000,3000],[0,3000]]),
            B=dict(type='AcDbMText',layer='面积核对-计入',visibleForPlot=False,bounds=[[200,200],[1200,450]],
                   parts=[dict(kind='text',value='二层主体：15.00平方米',visibleForPlot=False)]))
        self.assertEqual(source_boundaries(model,set())[0][:4],('二','A','B','15.00'))
        model['C']=model['B']
        self.assertFalse(source_boundaries(model,set()))

    def test_projected_stations_are_not_local_dimensions(self):
        model = walls()
        shape = contour(model,model)
        audit = SimpleNamespace(b=dict(dimensions=[dict(key='d',floor=1,role='axes')]),
              dims=dict(D=dict(grips=[[0,-500],[3000,-500],[0,0],[3000,0]],dimensionSegments=[{}])))
        rows = {'D07':dict(status='unverified')}
        detail = {}
        check_returns(rows,audit,{'1':(shape,shape)},{'d':'D'},
                      lambda k,s,m,*args,**kw:detail.update(m))
        self.assertEqual(rows['D07']['status'],'pending')
        self.assertTrue(any('D' in x['mainChains'] for x in detail['turns'][0]['spans']))
        self.assertTrue(all(not x['localChains'] for x in detail['turns'][0]['spans']))

    def test_real_leader_terminal_and_text_side(self):
        obj = dict(parts=[dict(kind='text',value='PD2',bounds=[[80,100],[200,200]])])
        self.assertEqual(label_gap([([0,150],[60,150])],obj,'PD2'),20)
        self.assertIsNone(label_gap([([0,50],[60,50])],obj,'PD2'))
        self.assertLess(label_gap([([70,150],[60,150])],obj,'PD2'),0)

    def test_other_template_cannot_inherit_current_receipt(self):
        audit = SimpleNamespace(label_inputs={'templateSHA256':'earlier'})
        rows = dict(G04=dict(status='unverified'))
        template_sources(rows,audit,{},dict(donors={'1':'A'}),lambda *a,**kw:None)
        self.assertEqual(rows['G04']['status'],'pending')
