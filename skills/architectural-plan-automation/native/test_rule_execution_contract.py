import hashlib
import json
import unittest

from rule_execution_contract import read_rule_contract, referenced_rule_ids


def fixture(rows, native=None, params=()):
    master = {'ruleCount':len(rows),'rules':rows}
    data = json.dumps(master,ensure_ascii=False).encode('utf-8')
    digest = lambda val: hashlib.sha256(val).hexdigest().upper()
    lines = ['PLANRULES1 '+digest(data)]
    if native is None:
        native = [(r['id'],'active',r.get('execution',{}).get('action','unclassified'),digest(r['rule'].encode())) for r in rows]
    lines.extend(params)
    lines.extend('RULE '+' '.join(row) for row in native)
    lines.append('END')
    return data, '\n'.join(lines).encode('ascii')


class RuleContractTests(unittest.TestCase):
    def test_allows_unclassified_partial_and_undocumented_actions(self):
        data = fixture([{'id':'AA01','rule':'未知'},{'id':'B01','rule':'无审阅字段','execution':{'action':'legacy'}}])
        result = read_rule_contract(*data)
        self.assertEqual(result['rules']['AA01']['action'],'unclassified')
        self.assertIsNone(result['rules']['B01']['reviewedTextSHA256'])

    def test_mismatching_row_does_not_borrow_valid_master_header(self):
        data,text = fixture([{'id':'B01','rule':'本次条款'}])
        for original,substitute in [(b'B01',b'B02'),(b'unclassified',b'active-action'),(b'active ',b'paused '),
                                    (text.splitlines()[1].split()[-1], b'F'*64)]:
            with self.subTest(substitute=substitute),self.assertRaises(ValueError):
                read_rule_contract(data,text.replace(original,substitute))

    def test_duplicate_trailing_and_retired_replacement(self):
        data,text = fixture([{'id':'B01','rule':'一'}])
        for changed in [text.replace(b'END',text.splitlines()[1]+b'\nEND'),text+b'\ntrailing']:
            with self.assertRaises(ValueError):read_rule_contract(data,changed)
        rows=[{'id':'B01','rule':'一'},{'id':'B02','rule':'二','execution':{'replaces':['B01']}}]
        data,text=fixture(rows)
        fixed=text.replace(b'B01 active unclassified',b'B01 retired none')
        self.assertEqual(read_rule_contract(data,fixed)['rules']['B01']['state'],'retired')

    def test_changed_text_may_be_registered_as_changed(self):
        row={'id':'D01','rule':'新版','execution':{'action':'former-action','reviewedTextSHA256':'F'*64}}
        data,text=fixture([row])
        with self.assertRaises(ValueError):read_rule_contract(data,text)
        self.assertEqual(read_rule_contract(data,text.replace(b'former-action',b'changed'))['rules']['D01']['declaredAction'],'former-action')

    def test_b04_native_numeric_value_and_missing_parameter(self):
        row={'id':'B04','rule':'默认层高 3.3 m','execution':{'action':'floor-datum-readback'}}
        data,text=fixture([row],params=['PARAM B04 storey-height-mm 3300'])
        self.assertEqual(read_rule_contract(data,text)['parameters']['B04.storey-height-mm'],3300)
        for value in [b'3000',b'nan',b'Infinity',b'-3300']:
            with self.assertRaises(ValueError):read_rule_contract(data,text.replace(b'3300',value))
        with self.assertRaises(ValueError):read_rule_contract(*fixture([row]))

    def test_ranges_including_d31_and_l08(self):
        keys={f'O{i:02}' for i in range(1,7)}|{f'L{i:02}' for i in range(4,9)}
        self.assertEqual(referenced_rule_ids('按O01至O06，门窗按 L04–L07。',keys),keys-{'L08'})
        self.assertEqual(referenced_rule_ids('A01至O06、M0923',keys),{'O06'})

    def test_row_order_is_bound_independently_of_each_rows_hash(self):
        data,table=fixture([{'id':'Q01','rule':'一'},{'id':'Q02','rule':'二'}])
        header,a,b,end=table.splitlines()
        with self.assertRaisesRegex(ValueError,'order'):
            read_rule_contract(data,b'\n'.join((header,b,a,end)))
