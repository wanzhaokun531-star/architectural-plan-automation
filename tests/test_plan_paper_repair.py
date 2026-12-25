"""Local native grip proposals never alter measurements or grant release."""
from pathlib import Path
import math
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import plan_paper_repair as pp


class Trials(unittest.TestCase):
    def setUp(self):
        self.row = dict(handle='A1',type='TDbSymbElevation',
                        grips=[[0,0],[300,300],[1248,300],[1248,405]])

    def test_elevation_fixed_anchor(self):
        rows = list(pp._mark_trials(self.row,'%%P0.000'))
        self.assertTrue(rows)
        for dx,dy,job in rows:
            self.assertEqual(job['value'],'±0.000')
            self.assertEqual(job['anchor'],[0,0])
            self.assertEqual(job['from'],[1248,405])
            self.assertTrue(0 <= dy <= 500 and 1248+dx >= 400)

    def test_no_mirrored_or_missing_grips(self):
        self.row['grips'][2][0] = -1248
        self.assertFalse(list(pp._mark_trials(self.row,'-0.500')))
        self.row['grips'].pop()
        self.assertFalse(pp._supported_mark(self.row))

    def test_keep_hole_anchor_and_quadrant(self):
        leader = dict(handle='A2',type='TDbSymbComposing',grips=[[0,0],[-400,450],[-530,450]])
        jobs = list(pp._leader_trials(leader,'PD1'))
        self.assertTrue(jobs)
        for dx,dy,job in jobs:
            self.assertEqual(job['anchor'],[0,0])
            self.assertTrue(job['to'][0]<0<job['to'][1])
            self.assertLessEqual(math.hypot(dx,dy),900)
        self.assertFalse(list(pp._leader_trials(leader,'未知')))

    def test_fixed_components_ignored(self):
        for kind in ['TDbOpening','TDbMultiStair','AcDbBlockReference']:
            row=dict(self.row,type=kind)
            self.assertFalse(list(pp._leader_trials(row,'PD1')))
            self.assertFalse(list(pp._mark_trials(row,'+0.000')))

    def test_dimension_limits_and_mismatch(self):
        row = dict(handle='B1',grips=[[100,0],[900,0],[100,-2000],[900,-2000],[500,240]],
                   dimensionSegments=[dict(segIndex=0,measurement=800,textParts=[{}],textPosition=[500,240])])
        jobs=list(pp._dim_trials(row,0))
        self.assertTrue(jobs)
        for _,_,job in jobs:
            self.assertEqual(job['index'],4)
            self.assertTrue(100<job['to'][0]<900)
        row['dimensionSegments'][0]['measurement']=805
        self.assertFalse(list(pp._dim_trials(row,0)))

    def test_wrong_plot_hash(self):
        with patch.object(pp,'read',side_effect=[dict(sourceSHA256='source'),dict(drawingSHA256='other')]), \
             patch.object(pp,'digest',side_effect=['expected','source']):
            with self.assertRaisesRegex(ValueError,'碰撞记录'):
                pp._checked_inputs('s','d','b',Path('audit'))

    def test_protected(self):
        with patch.object(pp,'read',return_value=dict(sourceSHA256='source',sourceGuard={'version':1})), \
             patch.object(pp,'digest',side_effect=['expected','source']):
            with self.assertRaisesRegex(ValueError,'受保护'):
                pp._checked_inputs('s','d','b',Path('audit'))

    def test_sign_requires_full_font_match(self):
        from unittest.mock import Mock
        from shapely.geometry import box
        dim, ink = Mock(), Mock()
        dim.identify.return_value=()
        ink.near.return_value=[]
        self.assertIsNone(pp._glyph_trial(self.row, ('elevation','A1','-0.020',['DIM_ELEV']),
            box(0,0,10,3),(ink, [], None, 1, dim, {}, 420), []))


if __name__=='__main__':
    unittest.main()

