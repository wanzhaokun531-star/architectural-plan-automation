"""Model and layout guards for native title replacement."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from native_title import audit_frame, audit_inserted, title_ok, area_ok


class TestSheetReadback(unittest.TestCase):
    def setUp(self):
        self.sheet=dict(layout='B01',titleModelUnitsPerPaperMM=100,modelOrigin=[1000,2000],
                        drawingTitle='一层平面图',jambNoteMM=100,wallNoteMM=200,
                        titleSourceHandle='1',areaSourceHandle='2',titleCenterX=163)
        self.info={'blocks':[
            dict(handle='A',blockName='PLAN_DEPTH_STRIP_1',bounds=[[311,5],[353,292]],
                 layer='notes',texts=['%%C120'],parts=[dict(aci=3,value='门垛均为100或无门垛。外墙砌体材料厚度为200。')]),
            dict(handle='B',blockName='PLAN_TITLEBLOCK_1',bounds=[[0,0],[420,297]],
                 layer='frame',texts=['一层平面图','B01'],
                 parts=[dict(value='一层平面图',bounds=[[360,10],[390,25]])])]}
        self.model=deepcopy(self.info['blocks'])
        for r in self.model:
            r.update(type='AcDbBlockReference',handle='m'+r['handle'])
            r['blockParts']=r.pop('parts')
            for leaf in [r,*r['blockParts']]:
                if 'bounds' in leaf:
                    leaf['bounds']=[[x*100+1000,y*100+2000] for x,y in leaf['bounds']]

    def errors(self):
        issues=[]
        audit_frame(self.sheet,self.info,self.model,lambda kind,*_:issues.append(kind))
        return issues

    def test_border_surrounding_strip_is_allowed(self):
        self.assertEqual(self.errors(),[])

    def test_residual_nested_nonplot(self):
        self.model[1]['blockParts'].append(dict(value='本层建筑面积',visibleForPlot=False,
                                              bounds=[[32300,3000],[35600,3400]]))
        self.assertEqual(self.errors(),['sheet-model-overlap'])

    def test_legacy_jamb_in_model(self):
        p=self.model[0]['blockParts'][0]
        p['value']=p['value'].replace('100','120')
        self.assertEqual(self.errors(),['sheet-note-field'])

    def test_diameter_independent_of_jamb(self):
        self.info['blocks'][0]['texts']=['%%C100']
        self.assertEqual(self.errors(),['sheet-hole-size'])

    def test_missing_frame_mirror(self):
        self.model.pop()
        self.assertEqual(self.errors(),['sheet-block-mirror'])

    def test_missing_proof_and_residual(self):
        issues=[]
        audit_inserted(self.sheet,dict(handle='T',bounds=[[150,27],[176,33]]),
                       [dict(handle='2',type='TDbText')],lambda kind,*_:issues.append(kind))
        self.assertEqual(issues,['native-title-model','native-title-edit','sheet-source-residual'])

    def test_no_plain_title_or_flat_area(self):
        self.assertFalse(title_ok(dict(type='AcDbText'),'一层平面图','1:100',1))
        self.assertFalse(area_ok(dict(type='TDbText',parts=[dict(kind='text',value='100.00m2',
                         style='FY_HZ',height=4,width=.7,font='tssdeng',bigfont='hztxt')])))
