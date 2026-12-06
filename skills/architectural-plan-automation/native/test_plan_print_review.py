"""Receipt-to-object and receipt-to-layout regressions for full and AC-only review."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from plan_print_review import read_depth_print, validate_ac_print
from plan_runtime_identity import digest, write_new


class PrintEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.drawing = self.folder / 'drawing.dwg'
        self.drawing.write_bytes(b'drawing')
        self.layouts = ['A', 'B']
        self.systems = [
            {'block': '1', 'roomList': [{'view': 'A'}], 'hole': 'KD1'},
            {'block': '2', 'roomList': [{'view': 'B'}]},
        ]
        products = {}
        self.paper = []
        for index, layout in enumerate(self.layouts, 1):
            path = self.folder / f'sheet-{index}.pdf'
            path.write_bytes(layout.encode())
            products[path.name] = digest(path)
            ink = {'coverage': 'measured', 'visibleOtherLayerPixels': 0}
            self.paper.append(dict(block=str(index), layout=layout, pdfSHA256=digest(path),
                                   letterInk={name: ink.copy() for name in (('AC', 'KD') if index == 1 else ('AC',))}))
        write_new(self.folder / 'result.json', dict(sourceSHA256=digest(self.drawing),
                  layouts=self.layouts, products=products))

    def test_positive_and_partial_ac_coverage(self):
        validate_ac_print(self.paper, self.systems, self.layouts, self.folder, self.drawing)
        for case, mutate in [
            ('missing record', lambda p: p.pop(1)),
            ('repeated block', lambda p: p.__setitem__(1, p[0])),
            ('wrong layout', lambda p: p[0].update(layout='B')),
            ('foreign PDF', lambda p: p[0].update(pdfSHA256=p[1]['pdfSHA256'])),
            ('missing labels', lambda p: p[0].pop('letterInk')),
            ('missing AC', lambda p: p[0]['letterInk'].pop('AC')),
            ('missing KD', lambda p: p[0]['letterInk'].pop('KD')),
            ('missing coverage', lambda p: p[0]['letterInk']['AC'].pop('coverage')),
            ('unknown coverage', lambda p: p[0]['letterInk']['KD'].update(coverage='unverified')),
            ('missing ink evidence', lambda p: p[1]['letterInk']['AC'].pop('visibleOtherLayerPixels')),
        ]:
            with self.subTest(case=case):
                records = copy.deepcopy(self.paper)
                mutate(records)
                with self.assertRaises(ValueError):
                    validate_ac_print(records, self.systems, self.layouts, self.folder, self.drawing)

    def test_depth_receipt_must_be_same_version_and_all_layouts(self):
        correct = dict(verified=True, collisions=[], checkedLayouts=self.layouts, drawingSHA256=digest(self.drawing))
        path = self.folder / 'paper.json'
        write_new(path, correct)
        ref = dict(path=str(path), sha256=digest(path))
        self.assertEqual(read_depth_print(ref, self.drawing, self.layouts), correct)
        for extra in [dict(checkedLayouts=['A']), dict(checkedLayouts=['B', 'A']), dict(drawingSHA256='other'),
                      dict(verified=True, collisions=[{}]), dict(verified=False, collisions=[])]:
            path.write_text(json.dumps(dict(correct, **extra)), encoding='utf-8')
            with self.assertRaises(ValueError):
                read_depth_print(dict(ref, sha256=digest(path)), self.drawing, self.layouts)
        with self.assertRaisesRegex(ValueError, '指纹'):
            read_depth_print(ref, self.drawing, self.layouts)
