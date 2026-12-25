"""Offline checks for public command, runtime and diagnostic evidence."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from rule_runtime_evidence import (command_record, diagnostic, diagnostic_line,
    list_readback, reading_matches, x64, check_diagnostics)


class RuntimeEvidenceTests(unittest.TestCase):
    def test_registered_module_architecture(self):
        self.assertTrue(x64(Path(__file__).resolve().parents[1]/
                            'skills/architectural-plan-automation/tools/PlanDrawingReview.dll'))

    def test_command_selection_and_value(self):
        text = 'TChWinLab \n请选择范围，找到 1 个\n请输入编号<M1021>:LM1021 '
        self.assertTrue(command_record(text,'LM1021')['submitted'])
        self.assertFalse(command_record(text,'M1021')['submitted'])
        self.assertFalse(command_record(text.replace('1 个','2 个'),'LM1021')['singleSelection'])

    def test_list_binds_handle_geometry_and_sill(self):
        path = Mock()
        path.read_text.return_value = ('_.LIST\n DXF名称: TCH_OPENING\n 对象句柄: A1\n 门窗类型: 窗\n'
                                       ' 门窗编号: C1218\n 宽度: 1200\n 高度: 1800\n 离地高度: 900')
        record = list_readback(path)
        obj = dict(type='TDbOpening',openingWidth=1200,openingHeight=1800,openingWinSill=900)
        self.assertTrue(reading_matches('A1',record,obj))
        self.assertFalse(reading_matches('A2',record,obj))
        self.assertFalse(reading_matches('A1',record,dict(obj,openingWinSill=0)))
        self.assertIsNone(reading_matches('A1',record,dict(obj,openingHeight=None)))
        path.read_text.return_value += '\nDXF名称: TCH_OPENING'
        self.assertIsNone(list_readback(path))

    def test_diagnostic_identity(self):
        item = dict(check='stair-route-or-design',object='ABC',detail='平台异端',view=2)
        result = diagnostic(item)
        for k,v in item.items():
            self.assertEqual(result[k],v)
        self.assertIn('ABC',diagnostic_line(result))
        self.assertIn('核对',result['nextAction'])
        self.assertTrue(result['textIntact'])

    def test_distinct_diagnostic_actions(self):
        cases = [('source-object','重开未找到源对象'),('source-object','源对象类型变化'),
                 ('source-mismatch','源不一致'),('document-modified','文档已改'),
                 ('depth-spec-incomplete','缺参数'),('resource-missing','未找到模板')]
        actions = [diagnostic(dict(check=k,detail=d))['nextAction'] for k,d in cases]
        self.assertEqual(len(set(actions)),len(cases))

    def test_invalid_text_does_not_pass(self):
        self.assertFalse(diagnostic(dict(check='source-object', detail='不可读\ufffd'))['textIntact'])
        self.assertFalse(diagnostic(dict(check='source-object', detail=''))['complete'])

    def test_same_item_from_two_review_paths(self):
        issue = dict(check='p0-design-decision-pending', object='部位', detail='标高待核')
        audit = SimpleNamespace(result=dict(issues=[issue]),p0=dict(issues=[issue]),depth={})
        emit = Mock()
        check_diagnostics({'T06':dict(status='unverified')},audit,emit)
        self.assertEqual(len(emit.call_args.args[2]['items']),1)
        self.assertNotIn('nextAction',issue)
