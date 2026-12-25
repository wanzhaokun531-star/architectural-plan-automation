"""Only synthetic marks and frozen evidence. No live CAD session."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from guarded_elevation_text import KIND, approved_moves, check_protected, repair_spec
from rule_observations import elevation_recheck


class GuardedElevationText(unittest.TestCase):
    def setUp(self):
        word=dict(type='AcDbText',value='%%P0.00',visibleForPlot=True)
        child=dict(visibleForPlot=True,children=[word])
        self.obj=dict(handle='CA',type=KIND,visibleForPlot=True,
                      grips=[[2,2],[4,4],[12,4],[12,6]],
                      geometry=dict(visibleForPlot=True,children=[child]),
                      parts=[dict(kind='line',a=[2,2],b=[4,4]),dict(kind='line',a=[4,4],b=[12,4]),
                             dict(kind='text',visibleForPlot=True,value='±0.00')])
        self.after=deepcopy(self.obj)
        self.after['grips'][3]=[16,6]
        self.change=dict(handle='CA',type=KIND,operation='modify',purpose='label',reason='axis',
                         evidence='confirmed',floor='a',approved=True,expected=dict(grips=self.after['grips']))
        self.guard=dict(rootSourceSHA256='root',changes=[self.change],floors=[dict(floor='a',bounds=[[0,0],[20,20]])])
        self.jobs=approved_moves([self.obj],self.guard)

    def test_signed_non_project_offset_and_equivalent_line_order(self):
        self.assertEqual(self.jobs[0]['textOffsetX'],4)
        self.after['parts'].reverse()
        self.assertEqual(check_protected(self.jobs,{'CA':self.obj},{'CA':self.after}),[])

    def test_unapproved_or_ambiguous(self):
        for key,val in [('approved',False),('floor','x'),('reason',''),('evidence','')]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                approved_moves([self.obj],dict(self.guard,changes=[dict(self.change,**{key:val})]))
        with self.assertRaises(ValueError):
            approved_moves([self.obj]*2,self.guard)
        with self.assertRaises(ValueError):
            approved_moves([self.obj],dict(self.guard,referenceHandles=['CA']))
        self.assertEqual(approved_moves([self.obj],dict(self.guard,changes=[])),[])

    def test_no_anchor_leader_or_out_of_floor_change(self):
        for i in range(4):
            guard=deepcopy(self.guard)
            guard['changes'][0]['expected']['grips'][i][0]=21 if i==3 else 3
            with self.subTest(i=i),self.assertRaises(ValueError):
                approved_moves([self.obj],guard)

    def test_wrong_root_or_extra_job(self):
        guard=dict(self.guard,elevationTextMoves=self.jobs)
        self.assertEqual(repair_spec('root','before',self.jobs,guard)['inputSHA256'],'before')
        for root,jobs in [('other',self.jobs),('root',self.jobs*2)]:
            with self.assertRaises(ValueError):
                repair_spec(root,'before',jobs,guard)

    def test_reopen_drift_and_missing_mark(self):
        for i in range(4):
            item=deepcopy(self.after)
            item['grips'][i][0]+=1
            self.assertTrue(check_protected(self.jobs,{'CA':self.obj},{'CA':item}))
        self.assertTrue(check_protected(self.jobs,{'CA':self.obj},{}))
        for part,key,value in [(1,'b',[12,5]),(2,'value','0.001'),(0,'visibleForPlot',False)]:
            item=deepcopy(self.after)
            item['parts'][part][key]=value
            self.assertTrue(check_protected(self.jobs,{'CA':self.obj},{'CA':item}))

    def test_reopen_needs_accounting(self):
        audit=SimpleNamespace(raw={'CA':self.after},account={},ink=None,pdf=None)
        op=dict(guarded=True,elevationMoves=self.jobs)
        self.assertFalse(elevation_recheck(audit,op)[0]['positionAndAnchorMatched'])
        audit.account={'ledger':{'CA':dict(elevationTextCheck=dict(verified=True,value='±0.00'))}}
        self.assertTrue(elevation_recheck(audit,op)[0]['positionAndAnchorMatched'])

    def test_removing_or_injecting_jobs_in_any_input(self):
        import json
        import tempfile
        from guarded_elevation_text import require_binding,digest
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/'survey.json'
            path.write_text(json.dumps(dict(objects=[self.obj])),encoding='utf-8')
            guard=dict(self.guard,surveySHA256=digest(path),elevationTextMoves=self.jobs)
            basis=dict(rootSourceSHA256='root',sourceSurvey=str(path),sourceGuard=guard,elevationTextMoves=self.jobs)
            plan=dict(rootSourceSHA256='root',sourceChanges=guard['changes'],elevationTextMoves=self.jobs)
            self.assertEqual(require_binding(plan,basis,'root'),self.jobs)
            for record in [plan,basis,guard]:
                for replacement in [[],self.jobs*2]:
                    record['elevationTextMoves']=replacement
                    with self.assertRaises(ValueError):
                        require_binding(plan,basis,'root')
                    record['elevationTextMoves']=self.jobs
            for record in [plan,basis,guard]:
                del record['elevationTextMoves']
            with self.assertRaises(ValueError):
                require_binding(plan,basis,'root')
