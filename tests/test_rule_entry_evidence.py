"""Bound decision and readback cases for entrance and wet-room evidence."""
import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_entry_evidence import wet_rooms
from rule_operations import check_steps


def text(t, x=500, y=500):
    return dict(kind='text', value=t, bounds=[[x-20,y-20],[x+20,y+20]])


class EntryTests(unittest.TestCase):
    def setUp(self):
        step = dict(floor=1, location='入口', point=[500,-1000], endPoint=[500,-200],
                    risers=1, treadLines=0, allowNoLocalDims=True, basis='单级门槛高差150')
        door = dict(type='TDbOpening', grips=[[500,0],[0,0],[1000,0]])
        self.source = {'D':door, 'L':dict(type='TDbSymbElevation', grips=[[500,200]],
                                           parts=[text('0.600')])}
        model = copy.deepcopy(self.source)
        model['A'] = dict(type='TDbSymbArrow', grips=[step['point'],step['endPoint']],
                          parts=[text('上')], visibleForPlot=True)
        spec = dict(outdoorSteps=[step])
        self.doc = dict(constructionDepth=copy.deepcopy(spec))
        self.audit = SimpleNamespace(model=model, raw=model, label_inputs={'detailInputs':self.doc},
            guard=dict(mmPerUnit=1, floors=[dict(view=1,layout='B1',bounds=[[-2000,-2000],[2000,2000]])]),
            b=dict(constructionDepth=spec, captions=[dict(view=1,kind='door',handle='D',
                                                         endpoints=[[0,0],[1000,0]])]))
        self.rows = {k:dict(status='unverified', events=[]) for k in
                     ('C01','C02','C03','C07','C11','C20','D01','B05')}
        self.emit('C03','entrance-step',{'0':dict(arrows=['A'])},[],'')
        self.emit('D01','chain-stations',{'M':dict(stationMatch=True,role='opening')},[],'')
        self.chain = {'M':dict(floor=1,stations=[[0,0],[1000,0]],values=[1000])}

    def emit(self, key, name, data, errors, limit, **kw):
        self.rows[key]['events'].append(dict(check=name,measurement=data,errors=errors))
        self.rows[key]['status'] = 'failed' if errors else 'partial'

    def review(self, layouts=('B1',)):
        with patch('rule_entry_evidence.layouts_for', return_value=list(layouts)):
            check_steps(self.audit,self.source,self.chain,self.emit,self.rows)
        return self.rows['C20']['status']

    def test_no_implied_rise(self):
        self.assertEqual(self.review(), 'partial')
        data = self.rows['C02']['events'][0]['measurement']['D']
        self.assertIsNone(data['totalRiseMM'])
        self.assertIsNone(data['riserHeightMM'])
        self.assertEqual(data['sourceMarkers']['L']['metres'], ['0.600'])
        self.assertEqual(self.rows['C02']['status'], 'pending')

    def test_suspect_lines_preserved(self):
        self.audit.model['E'] = dict(type='AcDbLine',vertices=[[0,-500],[1000,-500]])
        old = copy.deepcopy(self.audit.model)
        self.assertEqual(self.review(), 'pending')
        self.assertEqual(self.audit.model, old)

    def test_same_view_duplicate(self):
        self.audit.model['A2'] = self.audit.model['A'].copy()
        self.rows['C03']['events'][0]['measurement']['0']['arrows'].append('A2')
        self.assertEqual(self.review(), 'failed')

    def test_wrong_view(self):
        self.assertEqual(self.review(('B2',)), 'pending')

    def test_width_is_not_a_tread(self):
        self.chain['M']['values'] = [300]
        self.assertEqual(self.review(), 'pending')

    def test_decision_mismatch(self):
        self.doc['constructionDepth']['outdoorSteps'][0]['risers'] = 3
        self.assertEqual(self.review(), 'unverified')

    def add_room(self):
        self.doc.update(rooms=[dict(h='R',floor=1,center=[500,500],name='公卫')],
                        holeRegions=[dict(floor=1,id='W',kind='bathroom',sourceHandles=['W1'],
                                    polygon=[[0,0],[1000,0],[1000,1000],[0,1000]])])
        self.source['W1'] = self.audit.model['W1'] = dict(type='TDbWall')
        self.source['R'] = self.audit.model['R2'] = dict(type='TDbText',parts=[text('公卫')])

    def test_roof_basis_does_not_resolve_room(self):
        self.add_room()
        self.doc['constructionDepth']['noDrainageBasis'] = '屋面未定'
        self.audit.model['P'] = dict(type='TDbText', parts=[text('2%'),text('1:100'),text('3%',2000)])
        wet_rooms(self.rows,self.audit,self.source,self.emit)
        self.assertEqual(self.rows['B05']['status'],'pending')
        record = self.rows['B05']['events'][0]['measurement']['1/W']
        self.assertEqual(record['reopened']['slopeCandidates'],[dict(handle='P',value='2%')])
        self.assertEqual(record['reopened']['arrowCandidates'],[])

    def test_do_not_override_supplied_drainage(self):
        self.add_room()
        self.doc['constructionDepth']['drainageZones'] = [dict(id='W',floor=1)]
        wet_rooms(self.rows,self.audit,self.source,self.emit)
        self.assertEqual(self.rows['B05']['status'],'unverified')
