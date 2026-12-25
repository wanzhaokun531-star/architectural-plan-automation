"""Project confirmations are scoped to their original survey and station."""
import json
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_runtime_identity import digest
from p0_datums import _supported
from p0_evidence_verifier import ordinary_exterior_numbers


class ProjectDecisions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.quote='确认门廊完成面 ±0.000 m、室外地坪 −0.450 m，阳台和露台完成面比本层室内低 50 mm'
        self.src={n:dict(type='TDbText',geometry=dict(value='层高：'+str(h)))
                  for n,h in zip('ABC',(3100,3200,3300))}

    def write_record(self,quote,**kw):
        f=self.folder/'confirmation.json'
        f.write_text(json.dumps(dict(quote=quote,sourceSHA256='source',**kw),
                                ensure_ascii=False),encoding='utf8')
        return dict(recordFile=str(f),recordSHA256=digest(f),quote=quote)

    def level(self,name='西露台',floor=3,offset=-50,quote=None):
        raw=dict(floor=floor,location=name,point=[100,400],offsetMM=offset,
                 value=f'{([0,3100,6300][floor-1]+offset)/1000:.3f}',heightRefs=list('ABC'[:floor]))
        return dict(raw,basis='user-confirmed',finishSchedule=True,sourceSHA256='source',
                    reference='项目确认',**self.write_record(quote or self.quote,items=[raw]))

    def ok(self,item):
        return _supported(item,Decimal(item['value']),{},self.src,'source')

    def test_absolute_and_relative(self):
        for args in [('门廊',1,0),('室外地坪',1,-450),('西阳台',2,-50),('中露台',3,-50)]:
            with self.subTest(location=args[0]):
                self.assertTrue(self.ok(self.level(*args)))
        for args in [('门廊',1,-50),('门廊',2,0),('室外地坪',1,450),
                     ('北阳台',2,-100),('卫生间',3,-50),('非露台',3,-50)]:
            self.assertFalse(self.ok(self.level(*args)))

    def test_source_and_station(self):
        item=self.level()
        for change in [dict(sourceSHA256='other'),dict(location='东露台'),dict(floor=2),
                       dict(point=[101,400]),dict(heightRefs=['B','A','C']),dict(value='6.200'),
                       dict(recordSHA256=''),dict(quote=self.quote[:13])]:
            self.assertFalse(self.ok(dict(item,**change)))
        self.src['B']['geometry']['value']='层高：3300'
        self.assertFalse(self.ok(item))

    def test_whole_quote_only(self):
        for quote in [self.quote+'，取消',self.quote.replace('确认','暂按'),
                      self.quote.replace('50 mm','50 m'),self.quote.replace('低','高'),
                      self.quote.replace('±0.000','±0.500'),self.quote.replace('低 50','低 60')]:
            self.assertFalse(self.ok(self.level(quote=quote)))

    def test_door_is_not_a_project_default(self):
        for quote,expected in [('确认二层外门 A12 采用普通平开门 M0824',{'A12':'M0824'}),
                               ('建议二层外门 A12 采用普通平开门 M0824',{}),
                               ('确认二层外门 A13 采用普通平开门 M0824',{}),
                               ('确认二层外门 A12 采用普通平开门 M0821',{})]:
            entry=dict(type='ordinary',basis='user-confirmed',source=quote,adoptedNumber='M0824',
                       **self.write_record(quote))
            evidence=dict(openings=dict(doors={'A12':entry}),_evidenceDirectory=str(self.folder))
            self.assertEqual(ordinary_exterior_numbers(evidence),expected)
