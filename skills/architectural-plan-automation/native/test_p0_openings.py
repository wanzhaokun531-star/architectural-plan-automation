import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from p0_openings import check, inventory, with_native_kinds
from plan_source_intake import _collect_construction_depth_candidates, _opening_kind, _suggest_blank_code


def room(outline):
    return [dict(type='TDbWall', handle=f'w{i}', grips=[p, q])
            for i, (p, q) in enumerate(zip(outline, outline[1:] + outline[:1]))]


def op(handle, a, b, kind):
    mid = [(a[i] + b[i]) / 2 for i in range(2)]
    return dict(type='TDbOpening', handle=handle, grips=[mid, a, b], kind=kind)


def drawn(row, label):
    return dict(row, openingLabel=label, parts=[dict(kind='text', value=label)])


class OpeningGateTests(unittest.TestCase):
    def setUp(self):
        self.walls = room([(0, 0), (5000, 0), (5000, 3000), (0, 3000)])
        self.door = op('A', (1500, 0), (2400, 0), 'door')
        self.window = op('B', (5000, 1000), (5000, 2000), 'window')

    def test_narrow_exterior_confirmation_and_common_windows(self):
        source = self.walls + [self.door, self.window]
        final = [drawn(self.door, 'M0921'), drawn(self.window, 'C1018')]
        self.assertEqual([i['check'] for i in check(source, final, {})],
                         ['p0-opening-type-unverified', 'p0-opening-prefix'])
        adopted = {'doors': {'A': {'type': 'security', 'source': '用户2026-12-04确认此处为防盗门'}}}
        self.assertEqual(check(source, [drawn(self.door, 'FMD0921'), drawn(self.window, 'LC1018')], adopted), [])
        conflicts = check(source, final, adopted)
        self.assertEqual([i['check'] for i in conflicts], ['p0-opening-prefix', 'p0-opening-prefix'])
        self.assertEqual(_suggest_blank_code('door', 900, 2100, 'exterior'), '')
        self.assertEqual(_suggest_blank_code('window', 1000, 1800, 'exterior'), 'LC1018')
        candidates = _collect_construction_depth_candidates(source, openings=[
            dict(handle='A', kind='门', widthMM=900, heightMM=2100)])
        self.assertEqual([c['handle'] for c in candidates['exteriorDoorCandidates']], ['A'])
        self.assertEqual(candidates['entryDoorFMDCandidates'], [])

    def test_inner_outer_sliders_and_unproven_material(self):
        self.walls.append(dict(type='TDbWall', handle='X', grips=[[3000, 0], [3000, 3000]]))
        inner = op('C', (3000, 1000), (3000, 1900), '推拉门')
        outer = dict(self.door, kind='推拉门')
        source = self.walls + [inner, outer]
        self.assertEqual(check(source, [drawn(inner, 'M0921'), drawn(outer, 'LM0921')], {}), [])
        self.assertEqual(check(source, [drawn(inner, 'LM0921'), drawn(outer, 'TLM0921')], {})[0]['object'], 'C')
        self.assertIn('p0-opening-type-unverified', [i['check'] for i in check(self.walls + [self.door],
                      [drawn(self.door,'FMD0921')], {'doors': {'A': {'type':'security'}}})])

    def test_recessed_envelope_and_wrong_rendered_label(self):
        walls = room([(0, 0), (5000, 0), (5000, 3000), (3500, 3000),
                      (3500, 2000), (1500, 2000), (1500, 3000), (0, 3000)])
        w = op('X', (1800, 2000), (2800, 2000), 'window')
        final = drawn(w, 'LC1018')
        self.assertEqual(check(walls + [w], [final], {}), [])
        final['parts'][0]['value'] = 'C1018'
        self.assertEqual(check(walls + [w], [final], {})[0]['check'], 'p0-opening-prefix')

    def test_open_air_platform_and_eccentric_wall(self):
        # Exterior terrace edge closes a plan face; project source explicitly marks it open-air.
        walls = self.walls + [dict(type='TDbWall', handle='E', grips=[[3000, 0], [3000, 3000]],
                                   bounds=[[2940, 0], [3060, 3000]])]
        w = op('X', (3060, 1200), (3060, 2200), 'window')
        ev = {'openAirZones': [{'polygon': [(3000, 0), (5000, 0), (5000, 3000), (3000, 3000)],
                                'source': '原方案露台边界'}]}
        self.assertEqual(check(walls + [w], [drawn(w, 'LC1018')], ev), [])

    def test_native_label_and_nonstandard_dimensions(self):
        source = self.walls + [self.window]
        good = drawn(self.window, 'LC09235a')
        self.assertEqual(check(source, [good], {}), [])
        self.assertEqual(check(source, [drawn(self.window, 'lc09235a')], {})[0]['check'], 'p0-opening-prefix')
        good['parts'][0]['value'] = 'LC0918'
        self.assertEqual(check(source, [good], {})[0]['check'], 'p0-opening-display-mismatch')
        good['openingLabel'] = ''
        self.assertEqual(check(source, [good], {})[0]['check'], 'p0-opening-native-label-missing')

    def test_added_kind_requires_independent_source(self):
        opening = dict(self.window, kind='')
        added = drawn(opening, 'LC1018')
        self.assertEqual(check(self.walls, self.walls + [added], {})[0]['check'], 'p0-opening-addition-unverified')
        evidence = {'added': {'B': {'kind': 'window', 'source': '门窗表变更记录'}}}
        self.assertEqual(check(self.walls, self.walls + [added], evidence), [])

    def test_adopted_additions_deletions_bidirectional(self):
        source = self.walls+[self.window]
        final = [drawn(self.window,'LC1018')]
        self.assertEqual(check(source,final,{'deleted':{'B':'确认取消'}})[0]['check'],'p0-opening-deletion-mismatch')
        new = {'added':{'C':{'kind':'window','source':'窗表 C-12'}}}
        self.assertEqual(check(source,final,new)[0]['check'],'p0-opening-addition-mismatch')
        w = dict(self.window,handle='C')
        self.assertEqual(check(source,self.walls+final+[drawn(w,'LC1018')],new),[])
        wrong = [dict(drawn(w,'LC1018'),kind='door')]
        self.assertIn('p0-opening-native-kind',[i['check'] for i in check(source,self.walls+final+wrong,new)])

    def test_source_native_kind_precedence_and_pending_uses(self):
        door = dict(self.door,openingKind='门',geometry={'blockName':'$WIN2D'})
        self.assertEqual(inventory(self.walls+[door])['A']['kind'],'door')
        final = [drawn(door,'FMD0921')]
        for text in ['未核','北侧门型待确认，暂按FMD','门型表 A-12 防盗门待业主确认','屋面图 A-12']:
            e = {'doors':{'A':{'type':'security','source':text}}}
            self.assertIn('p0-opening-type-unverified',[i['check'] for i in check(self.walls+[door],final,e)])
        e = {'doors':{'A':{'type':'security','source':'建施 A-12 第3行采用防盗门'}}}
        self.assertEqual(check(self.walls+[door],final,e),[])
        wrong = dict(final[0],doorType='普通平开门')
        self.assertIn('p0-opening-native-door-type',[i['check'] for i in check(self.walls+[door],[wrong],e)])

    def test_native_door_subtype_and_unclassified_opening(self):
        for term, prefix in [('防盗门','FMD'),('推拉门','LM')]:
            source = dict(self.door,openingKind=term)
            self.assertEqual(check(self.walls+[source],[drawn(source,prefix+'0921')],{}),[])
        ordinary = dict(self.door, openingKind='普通平开门')
        self.assertEqual(check(self.walls+[ordinary],[drawn(ordinary,'M0921')],{})[0]['check'],
                         'p0-opening-type-unverified')
        self.assertEqual(_opening_kind('门联窗'),'unknown')
        self.assertEqual(_opening_kind('未识别'),'unknown')
        self.assertEqual(_suggest_blank_code('unknown',900,2100,'exterior'),'')
        self.assertEqual(_opening_kind('无门扇门洞'),'opening')

    def test_superimposed_storeys_and_cross_storey_code(self):
        lower = [dict(x,floor=1) for x in self.walls+[dict(type='TDbWall',grips=[(3000,0),(3000,3000)])]]
        upper = [dict(x,floor=2) for x in room([(0,0),(3000,0),(3000,3000),(0,3000)])]
        a = dict(op('A',(0,700),(0,1800),'window'),floor=1)
        b = dict(op('B',(3000,700),(3000,1800),'window'),floor=2)
        source = lower+upper+[a,b]
        self.assertEqual(inventory(source)['B']['side'],'exterior')
        self.assertEqual(inventory(lower+upper+[dict(b,floor=None)])['B']['side'],'unknown')
        stacked = self.walls+[dict(w,handle='duplicate'+w['handle']) for w in self.walls]
        self.assertEqual(inventory(stacked+[self.window])['B']['side'],'unknown')
        e = {'crossStorey':[{'source':'模型 facade-01/W2','handles':['A','B']}]}
        self.assertEqual(check(source,[drawn(a,'LC1159'),drawn(b,'LC1118')],e)[0]['check'],'p0-cross-storey-number')
        self.assertEqual(check(source,[drawn(a,'LC1159'),drawn(b,'LC1159')],e),[])

    def test_nested_courtyard_requires_geometric_evidence(self):
        court = room([(1000,1000),(3000,1000),(3000,2000),(1000,2000)])
        w = op('W',(1100,1000),(2100,1000),'window')
        src = self.walls+court+[w]
        self.assertEqual(inventory(src)['W']['side'],'unknown')
        def label(name):
            return dict(type='TDbText',geometry={'value':name,'position':[2000,1500]})
        self.assertEqual(inventory(src+[label('天井')])['W']['side'],'exterior')
        self.assertEqual(inventory(src+[label('储藏室')])['W']['side'],'interior')

    def test_list_kind_requires_matching_native_identity(self):
        source = [dict(self.window, kind='')]
        with TemporaryDirectory() as temp:
            p = Path(temp)
            text = 'DXF名称: TCH_OPENING\n对象句柄: B\n门窗类型: 窗\n'
            (p / 'list-B.txt').write_text(text, encoding='utf-8')
            def bind_list():
                sha = hashlib.sha256((p / 'list-B.txt').read_bytes()).hexdigest()
                (p / 'receipt.json').write_text(json.dumps({'products': {'list-B.txt': sha}}), encoding='utf-8')
            bind_list()
            self.assertEqual(with_native_kinds(source, p / 'survey.json')[0]['openingKind'], '窗')
            (p / 'list-B.txt').write_text(text.replace('句柄: B', '句柄: C'), encoding='utf-8')
            bind_list()
            self.assertNotIn('openingKind', with_native_kinds(source, p / 'survey.json')[0])
            (p / 'list-B.txt').write_text(text, encoding='utf-8')
            self.assertNotIn('openingKind', with_native_kinds(source, p / 'survey.json')[0])
        self.assertNotIn('openingKind', source[0])

    def test_invalid_sources_and_missing_opening(self):
        crossing = room([(0, 0), (5000, 3000), (0, 3000), (5000, 0)])
        self.assertEqual(inventory(crossing + [self.door])['A']['side'], 'unknown')
        self.assertEqual(inventory(self.walls[:-1] + [self.door])['A']['side'], 'unknown')
        self.assertEqual(check(self.walls + [self.door], [], {})[0]['check'], 'p0-opening-missing')
        self.assertEqual(check(self.walls + [self.door], [], {'deleted': {'A': '待核'}})[0]['check'],
                         'p0-opening-missing')
        self.assertEqual(check(self.walls + [self.door], [], {'deleted': {'A': '核定取消洞口'}}), [])


if __name__ == '__main__':
    unittest.main()
