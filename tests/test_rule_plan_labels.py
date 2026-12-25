"""Focused plan-label checks without a CAD session."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_plan_labels import (opening_categories, project_notes, native_roles,
                              vertical_core, notice_markers)


class Labels(unittest.TestCase):
    def setUp(self):
        self.rows = {k:dict(status='unverified') for k in ('O04','N03','B01','Q08','SE12')}
        self.audit = SimpleNamespace(b={},guard={},model={},raw={},account={},paper={},depth={},ink={},
                                     label_inputs={},sheets=[])

    def emit(self,key,scope,measured,errors,reason,objects):
        self.rows[key].update(status='failed' if errors else 'partial',errors=errors,measured=measured)

    def door(self,number,shown,pending=False):
        item = dict(expected='FMD',native=number,labels=[number])
        self.audit.label_inputs = dict(prefixes={'A':item},historical=False)
        self.audit.b = dict(captions=[dict(handle='A',number=number)],
                            constructionDepth=dict(entryDoorFMD=[dict(handle='A',pending=pending)]))
        self.audit.model['A'] = dict(openingLabel=number,parts=[dict(kind='text',value=shown)])
        opening_categories(self.rows,self.audit,self.emit)
        return self.rows['O04']['status']

    def test_entry_door_code_and_visible_label(self):
        self.assertEqual(self.door('FMD1024','FMD1024'),'partial')
        self.assertEqual(self.door('FDM1024','FDM1024'),'failed')
        self.assertEqual(self.door('FMD1024','FDM1024'),'failed')
        self.assertEqual(self.door('M1024','M1024',True),'pending')

    def test_text_uses_project_parameters(self):
        spec = dict(p=[5,8],layer='NOTE',height=300,value='封闭')
        self.audit.label_inputs = dict(notes=[spec],prepared=[spec])
        self.audit.account = dict(created={'C':'AcDbText'})
        self.audit.model['C'] = dict(type='AcDbText',layer='NOTE',textInsertion=[5,8],
                                     parts=[dict(kind='text',value='旧说明',height=300)])
        project_notes(self.rows,self.audit,self.emit)
        self.assertEqual(self.rows['B01']['errors'],['C'])

    def test_simple_text_cannot_replace_room(self):
        self.audit.account = dict(ledger={'A':dict(operation='room',replacements=['B'])})
        self.audit.model['B'] = dict(type='AcDbText')
        native_roles(self.rows,self.audit,{},dict(C=dict(type='AcDbText',actual='说明')),self.emit)
        self.assertEqual(self.rows['N03']['errors'],['B'])

    def test_top_direction_uses_project_and_print(self):
        self.audit.b = dict(constructionDepth=dict(topFloorStairToRoof=False,
            stairs=[dict(handle='A',layout='F',floor=3,expectedDirections=['下'])]))
        self.audit.model['A'] = dict(parts=[dict(kind='text',value='下')])
        self.audit.ink = dict(stairDirectionAudit=[dict(layout='F',handle='A',direction='下'),
                                                   dict(layout='F',handle='B',direction='上')])
        vertical_core(self.rows,self.audit,{},self.emit)
        self.assertEqual(self.rows['SE12']['status'],'partial')
        self.audit.ink['stairDirectionAudit'][0]['direction']='上'
        vertical_core(self.rows,self.audit,{},self.emit)
        self.assertEqual(self.rows['SE12']['errors'],['A'])

    def test_archived_text_requires_explicit_approval(self):
        self.audit.b = dict(constructionDepth=dict(topFloorStairToRoof=False,
            stairs=[dict(handle='A',layout='F',floor=3,expectedDirections=['下'])]))
        self.audit.model['A'] = dict(parts=[dict(kind='text',value='下')])
        self.audit.ink = dict(stairDirectionAudit=[dict(layout='F',handle='A',direction='下')])
        change = dict(handle='B',purpose='井位旧字留档',evidence='decision',operation='modify')
        self.audit.guard = dict(changes=[change])
        src = dict(B=dict(type='TDbText',parts=[dict(kind='text',value='井位')]))
        vertical_core(self.rows,self.audit,src,self.emit)
        self.assertFalse(self.rows['SE12']['measured']['archive'])
        change['approved']=True
        vertical_core(self.rows,self.audit,src,self.emit)
        self.assertEqual(self.rows['SE12']['status'],'pending')

    def test_pending_word_and_register(self):
        item = dict(code='项目编号',reason='委托未提供')
        self.audit.b = dict(constructionDepth=dict(pendingItems=[item],bottomStrip=dict(requiredSections=['说明'])))
        self.audit.sheets = [dict(layout='S',titleblockAttributes={'项目编号':'待确认'})]
        self.audit.paper = {'S':dict(blocks=[])}
        self.audit.ink = dict(checkedLayouts=['S'])
        field = dict(value='待核')
        self.audit.depth = dict(titleblockFieldsByLayout={'S':{'项目编号':field}},pendingItems=[item])
        notice_markers(self.rows,self.audit,self.emit)
        self.assertEqual(self.rows['Q08']['status'],'pending')
        field['value']='待确认'
        notice_markers(self.rows,self.audit,self.emit)
        self.assertEqual(self.rows['Q08']['status'],'partial')
        self.audit.depth['pendingItems']=[]
        notice_markers(self.rows,self.audit,self.emit)
        self.assertEqual(self.rows['Q08']['status'],'pending')
