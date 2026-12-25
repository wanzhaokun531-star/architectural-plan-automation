from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from shapely.geometry import LineString,box
from rule_stair_geometry import check_swing,leaf_set,cut_trace
from rule_recess_repair import choose_return,layout,reopened_contacts


def single():
    pts=[[0,0],[975,0],[975,50],[0,50]]
    return dict(type='TDbOpening',grips=[[0,500],[0,0],[0,1000]],
        parts=[dict(kind='line',a=p,b=q) for p,q in zip(pts,pts[1:]+pts[:1])]+[dict(kind='arc',middle=[680,720])])


class Focus(unittest.TestCase):
    def test_leaf_needs_evidence(self):
        obj=single()
        self.assertEqual(len(leaf_set(obj)),1)
        obj['parts'][2]['visibleForPlot']=False
        self.assertFalse(leaf_set(obj))

    def test_path_and_rail_are_separate(self):
        rails=dict(traces=[dict(door='h',direction='上')],segments=[[[600,400],[650,450]]])
        check_swing(rails,[dict(door='h',widthMM=1000,traces=[dict(direction='上',
            points=[[100,500],[100,520],[500,520],[500,-100]])])],{'h':single()})
        self.assertTrue(rails['traces'][0]['openLeafHitsPath'])
        self.assertEqual(rails['doors']['h']['railSweepHits'],[0])
        self.assertEqual(rails['doors']['h']['openLeafGapMM'],950)
        self.assertFalse(rails['doors']['h']['verified'])

    def test_cut_needs_connected_native_strokes(self):
        self.assertFalse(cut_trace([],[[0,0]]*13))

    def test_repair_in_free_band(self):
        options=[layout._chain('r',1,1,[[0,0],[3500,0]],0,1,v) for v in (725,700)]
        bars=[LineString([(200,offset),(300,offset)]) for offset in (724,698)]
        result,method,count=choose_return(options,0,bars,bars)
        self.assertEqual(method,'intermediate-offset')
        self.assertTrue(count)
        self.assertIsNotNone(result)
        self.assertEqual(result[1]['points'],options[0]['points'])
        self.assertGreater(result[1]['offset'],700)

    def test_reopened_window_still_blocks(self):
        options=[layout._chain('r',1,1,[[0,0],[3500,0]],0,1,v) for v in (725,700)]
        model=dict(W=dict(type='TDbOpening',parts=[dict(kind='text',bounds=[[800,500],[1200,750]])]))
        self.assertEqual(reopened_contacts(model,options,0),{'W':2})
        self.assertEqual(choose_return(options,0,[],[box(800,500,1200,750)])[1],'continuous-barrier')

    def test_control_read_is_not_an_edit(self):
        from rule_stair_geometry import control_evidence
        runs=[dict(risers=10,editVerified=None),dict(risers=11,editVerified=None)]
        control_evidence([dict(id=5107,cn='Edit',vis=True,enable=True,txt='10')],runs)
        self.assertTrue(runs[0]['countMatched'] and runs[0]['controlEnabled'])
        self.assertIsNone(runs[0]['editVerified'])
        self.assertFalse(runs[1]['controlEnabled'])

    def test_edge_rail_does_not_close_centre(self):
        from rule_stair_geometry import landing_mouth
        route=dict(accessNorth=True,arrows=[dict(path=[[500,0]],label='上')],frontDepthMM=1200)
        mouth=landing_mouth(dict(segments=[[[950,0],[1050,0]]]),route,
                            [[0,-2000],[1000,0]],1000,[],{})[0]
        self.assertEqual(mouth['largestIntervalMM'],950)
        self.assertFalse(mouth['railCrossesCenter'])
        self.assertFalse(mouth['doorsRead'])
