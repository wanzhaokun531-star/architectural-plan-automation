"""Local project review, no CAD or project mutation."""
from pathlib import Path
from types import SimpleNamespace
import copy
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_entry_evidence import entrance_levels, wet_rooms
from rule_notice_cells import compare_cells, restore_notices, repair_results
from rule_plan_labels import notice_markers


def strip(a='待核',b='H'):
    def text(value,x,y):
        return dict(kind='text',value=value,bounds=[[x-1,y-1],[x+1,y+1]])
    return dict(parts=[text('房间名称',5,25),text('结构标高',15,25),
                       text('公卫',5,15),text(a,15,15),text('阳台',5,5),text(b,15,5)],
                tableLines=[dict(a=[0,y],b=[20,y]) for y in (0,10,20,30)]+[dict(a=[10,0],b=[10,30])])


class ProjectReview(unittest.TestCase):
    def setUp(self):
        self.step=dict(floor=1,risers=1,treadLines=0,basis='单级门槛高差150')
        self.sheet=dict(layout='L',drawingTitle='首层',bottomStripReplacements={'H-0.400':'待核'})
        self.depth=dict(titleAndArea=dict(sheets=[self.sheet]))
        self.target=dict(layout='L',drawingTitle='首层',bottomStripDonor='X',bottomStripReplacements={})

    def test_bound_levels_only(self):
        self.assertIsNone(entrance_levels(self.step)['totalRiseMM'])
        self.step.update(landingLevelMM=100,footLevelMM=-60)
        self.assertEqual(entrance_levels(self.step)['totalRiseMM'],160)
        self.assertEqual(entrance_levels(dict(self.step,totalRiseMM=150))['status'],'conflicting-levels')
        self.assertIsNone(entrance_levels(dict(self.step,footLevelMM=None))['riserHeightMM'])

    def test_supplied_zone_does_not_hide_neighbour(self):
        doc=dict(drainageZones=[dict(floor=1,id='A')],holeRegions=[
            dict(id=i,floor=1,kind='kitchen',polygon=[]) for i in ('A','B')])
        audit=SimpleNamespace(b={},model={},guard={},label_inputs={'detailInputs':doc})
        rows={'B05':dict(status='unverified')}
        wet_rooms(rows,audit,{},lambda *a,**kw:None)
        self.assertEqual(rows['B05']['reviewObjects'],['1/B'])

    def test_matching_word_in_wrong_row(self):
        correct,wrong=strip(),strip('H','待核')
        for m,p,outcome in [(correct,correct,'matched'),(wrong,correct,'mismatch'),(wrong,wrong,'mismatch')]:
            self.assertEqual(compare_cells([m],[p],'待核',True,[['公卫','主卫']])['state'],outcome)
        self.assertEqual(compare_cells([correct],[correct],'待核',True)['state'],'unbound')

    def test_missing_model_does_not_count_as_matched(self):
        self.assertEqual(compare_cells([],[strip()],'待核',True,[['公卫']])['state'],'unbound')

    def test_omitted_frozen_notice_restored_once(self):
        plan=dict(depthPaperSheets=[self.target])
        original=copy.deepcopy(self.depth)
        ops=restore_notices(self.depth,plan)
        self.assertEqual(len(ops),1)
        self.assertEqual(restore_notices(self.depth,plan),[])
        self.assertEqual(self.target['bottomStripReplacements'],self.sheet['bottomStripReplacements'])
        self.assertEqual(original,self.depth)

    def test_conflict_or_ambiguous_sheet_preserved(self):
        self.assertEqual(restore_notices(self.depth,dict(depthPaperSheets=[self.target]*2)),[])
        self.target['bottomStripReplacements']={'H-0.400':'H'}
        self.assertEqual(restore_notices(self.depth,dict(depthPaperSheets=[self.target])),[])
        self.assertEqual(self.target['bottomStripReplacements']['H-0.400'],'H')

    def test_no_new_code_or_design_value(self):
        self.sheet.update(titleblockAttributes={'项目编号':'待核'},projectCode='P1',
                          bottomStripReplacements={'H-0.400':'H'})
        self.target.update(titleblockDwg='x',titleblockAttributes={})
        self.assertFalse(restore_notices(self.depth,dict(depthPaperSheets=[self.target])))

    def test_readback_and_print_are_separate(self):
        ops=restore_notices(self.depth,dict(depthPaperSheets=[self.target]))
        audit=SimpleNamespace(label_inputs=dict(noticeRepairs=ops),sha='sha',pdf={},
                              ink=dict(verified=True,checkedLayouts=['L']))
        for state,pdf,expected in [('matched',{},None),('matched',{'pdf':'sha'},True),('mismatch',{'pdf':'sha'},False)]:
            audit.pdf=pdf
            sheets={'L':dict(strip={'H-0.400':dict(expected='待核',cells=dict(state=state))})}
            rows={'Q08':dict(repairs=[])}
            repair_results(audit,rows,sheets,[],[])
            self.assertIs(rows['Q08']['repairs'][0]['rechecked'],expected)

    def test_missing_register_and_missing_field(self):
        audit=SimpleNamespace(paper={'L':{}},ink=dict(checkedLayouts=['L']),guard={},
            depth=dict(pendingItems=[]),b=dict(constructionDepth=dict(pendingItems=[dict(code='项目编号',reason='未提供')])),
            sheets=[dict(layout='L')])
        rows={'Q08':dict(status='unverified')}
        notice_markers(rows,audit,lambda *a,**kw:None)
        self.assertIn('L/项目编号缺读',rows['Q08']['reviewObjects'])
