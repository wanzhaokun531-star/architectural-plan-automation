"""Normal straight window cases with a recessed north wall and existing native chain."""
import sys
from pathlib import Path
import unittest
from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_window_details import (profile, profile_kept, face_for, dimension_hits,
                                 source_notes, finish_references)


class WindowDetailTests(unittest.TestCase):
    def setUp(self):
        self.wall = dict(type='TDbWall', wallStart=[0,0],wallEnd=[3000,0],
                         wallLeft=120,wallRight=120,wallTotalWidth=240,wallBase=0)
        self.window = dict(type='TDbOpening',openingWinSill=900,
            grips=[[1100,0],[600,0],[1600,0]],
            parts=[dict(kind='line',a=[600,y],b=[1600,y]) for y in (-120,-40,40,120)]
                  +[dict(kind='line',a=[x,-120],b=[x,120]) for x in (600,1600)])
        self.p = profile(self.window,self.wall)
        self.dim = dict(type='TDbDimension2', grips=[[600,3600],[1600,3600],[600,1000],[1600,1000]],
                        dimensionSegments=[dict(segIndex=0,chainHandle='D',measurement=1000,
                                                textParts=[dict(value='1000')])])
        self.chain = dict(floor='1',side='north',stationMatch=True)

    def test_plan_order_does_not_change_geometry(self):
        self.window['parts'].reverse()
        self.window['parts'].append(dict(kind='text',value='LC1024'))
        self.assertTrue(profile_kept(self.p,profile(self.window,self.wall)))

    def test_readback_detects_frame_or_sill_change(self):
        self.assertFalse(profile_kept(self.p,dict(self.p,sillMM=850)))
        self.window['parts'][1].update(a=[600,-35],b=[1600,-35])
        self.assertFalse(profile_kept(self.p,profile(self.window,self.wall)))

    def test_base_length_requires_both_jambs(self):
        self.assertEqual(self.p['spanMM'],1000)
        self.window['parts'].pop()
        self.assertIsNone(profile(self.window,self.wall))

    def test_body_face_has_no_implied_finish(self):
        shape = dict(axis=box(0,-3000,3000,0),face=box(-120,-3120,3120,120))
        edge = face_for(self.p,shape)
        self.assertEqual((edge['side'],edge['offsetMM']),('north',120))
        self.assertIsNone(edge['finishEdge'])
        self.assertIsNone(edge['projectionMM'])
        self.assertIsNone(edge['dripDistanceMM'])

    def test_internal_span_is_not_an_exterior_edge(self):
        shape = dict(axis=box(0,-3000,3000,2000),face=box(-120,-3120,3120,2120))
        self.assertIsNone(face_for(self.p,shape))

    def test_projected_stations_require_floor_and_side(self):
        rows = [('D',self.chain,self.dim)]
        self.assertFalse(dimension_hits(self.p,'2','north',rows))
        self.assertFalse(dimension_hits(self.p,'1','south',rows))
        hit, = dimension_hits(self.p,'1','north',rows)
        self.assertTrue(hit['linked'] and hit['chainOK'])
        self.assertEqual(hit['displayedMM'],1000)
        self.dim['grips'][2:] = [[800,1000],[1800,1000]]
        self.assertFalse(dimension_hits(self.p,'1','north',rows))

    def test_override_is_not_a_default_measurement(self):
        self.dim['dimensionSegments'][0]['textOverride']='1000'
        hit, = dimension_hits(self.p,'1','north',[('D',self.chain,self.dim)])
        self.assertFalse(hit['originalText'])

    def test_note_and_finish_clues_are_separate(self):
        row = dict(type='TDbText',parts=[dict(kind='text',value=v) for v in ('其他窗户：窗台高','900')])
        notes,hints = source_notes({'N':row,'REF':row},{'N':row},{'REF'})
        self.assertEqual(list(notes),['N'])
        self.assertEqual(notes['N']['valueMM'],900)
        self.assertFalse(hints)
        self.assertEqual(finish_references({'附件':'外饰面详见节点'}),['附件'])
