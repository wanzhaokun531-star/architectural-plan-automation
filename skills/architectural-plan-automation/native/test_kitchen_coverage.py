import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from p0_review import assess_p0, from_basis
from p1_hole_regions import complete
from p1_kitchens import kitchen_clue
from plan_runtime_identity import digest, read, write_new
from plan_source_intake import run_intake
import test_p1_hole_regions as hole_fixtures
from test_p1_hole_regions import region
from test_p1_rooms import rectangle, text, wall


def storey(floor):
    walls = [dict(row, wallLeft=120, wallRight=120) for row in rectangle(floor)]
    for row in walls:
        a,b = row['grips']
        row['bounds'] = [[min(a[i],b[i])-120 for i in (0,1)], [max(a[i],b[i])+120 for i in (0,1)]]
    return walls


def gas_block():
    return dict(type='AcDbBlockReference',handle='STOVE',floor='1',layer='厨卫',blockName='S123A',
                grips=[[-55500,32000]],geometry={'children':[
                    dict(type='AcDbCircle', center=p) for p in [[900,600],[900,600],[1500,600],[1500,600]]
                ]})


class KitchenAndDraftTests(unittest.TestCase):
    def test_no_bathroom_conflicting_dry_claim_and_missing_physical_holes(self):
        originals = storey('1') + [gas_block(), text('K',[800,700],'开放式厨房')]
        frozen = {'holeRegions':[], 'noWetAreas':{'floors':[1],'basis':'已核无湿区'}}
        result = assess_p0(originals, originals, frozen)
        self.assertFalse(result['verified'])
        issues = [i for i in result['issues'] if i['check']=='pd-kitchen-coverage']
        self.assertEqual(len(issues),1)
        self.assertEqual(set(issues[0]['object'].split('、')), {'K','STOVE'})
        valid = region('厨','1W0',0,'PD2')
        valid['expected']['PD3'] = 1
        result = assess_p0(originals, originals, dict(holeRegions=[valid]))
        self.assertEqual([i['code'] for i in result['issues'] if i['check']=='pd-region-count'], ['PD2','PD3'])

    def test_manual_baths_per_floor_and_no_kitchen_declarations(self):
        fixture = hole_fixtures.InferredHoleRegionTests()
        fixture.setUp()
        manual = [region('手工卫'+str(i),'W'+str(i),2000*i,'PD1') for i in range(2)]
        source = fixture.source + storey('2')
        evidence = dict(holeRegions=manual, noKitchens={'floors':[1],'basis':'独立公厕平面一层已核'})
        issues = complete(evidence, fixture.rooms, source)[1]
        self.assertEqual([(i['check'],i['object']) for i in issues], [('pd-kitchen-coverage','2层')])
        evidence['noWetAreas'] = {'floors':[2], 'basis':'独立核实二层用途'}
        self.assertEqual(complete(evidence, fixture.rooms, source)[1], [])
        evidence['noWetAreas']['floors'].append(1)
        self.assertTrue(any(i['check']=='pd-wet-area-conflict' for i in complete(evidence,fixture.rooms,source)[1]))

    def test_visible_geometry_and_ambiguous_or_hidden_objects(self):
        stove = gas_block()
        self.assertEqual(kitchen_clue(stove), ('stove',(1200,600)))
        self.assertEqual(kitchen_clue(text('K',[1450,850],'灶房')), ('room',(1450,850)))
        self.assertIsNone(kitchen_clue(dict(stove,visibleForPlot=False)))
        self.assertIsNone(kitchen_clue(dict(stove,layer='图例')))
        self.assertIsNone(kitchen_clue(dict(stove,geometry={})))
        unlocatable = dict(stove,blockName='燃气灶',isDynamicBlock=True,geometry={},bounds=[[0,0],[2000,2000]])
        self.assertEqual(kitchen_clue(unlocatable), ('stove',None))
        source = storey('1')+storey('2')+[dict(stove,floor=None)]
        adopted = [region('一层厨','1W0',0,'PD3'),region('二层厨','2W0',0,'PD3')]
        issues = complete(dict(holeRegions=adopted),dict(rooms=[]),source)[1]
        self.assertTrue(any('多个楼层' in i['detail'] for i in issues))

    def test_merged_kitchen_adoption_cannot_cover_two_separate_kitchen_cells(self):
        shell=storey('1')
        labels=[text('KL',[1200,650],'厨房'),text('KR',[4800,650],'灶房')]
        partition=wall('PART',(3000,0),(3000,2400),'1',wallLeft=120,wallRight=120)
        merged=dict(id='一整区',floor=1,polygon=[w['grips'][0] for w in shell],
                    sourceHandles=['1W0'],expected={'PD2':1,'PD3':1},basis='已核厨房用孔')
        evidence=dict(holeRegions=[merged])
        result=complete(evidence,dict(rooms=[]),shell+labels+[partition])[1]
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['object'],'一整区')
        self.assertIn('KL / KR',result[0]['detail'])
        self.assertFalse(complete(evidence,dict(rooms=[]),shell+labels)[1])
        zones=[dict(merged,id='左厨',polygon=[[0,0],[3000,0],[3000,2400],[0,2400]]),
               dict(merged,id='右厨',polygon=[[3000,0],[6000,0],[6000,2400],[3000,2400]])]
        self.assertFalse(complete(dict(holeRegions=zones),dict(rooms=[]),shell+labels+[partition])[1])

    def test_intake_produces_unregistered_draft_and_reader_rejects_only_drafts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/'source.dwg'
            source.write_bytes(b'test source for simulated native acquisition')
            def synthetic_survey(command, original, folder, extra):
                self.assertEqual((command,original),('survey',source))
                folder.mkdir()
                write_new(folder/'survey.json',dict(objects=storey('1')+[gas_block()],stairs={}))
            with patch('source_plan_host.SourcePlanSession') as host:
                host.return_value.__enter__.return_value.execute.side_effect = synthetic_survey
                run_intake(source,root/'intake')
            folder = root/'intake'
            path = folder/'p0-evidence-draft.json'
            draft = read(path)
            self.assertEqual(draft['sourceSHA256'], digest(source))
            self.assertTrue(draft['draft'])
            self.assertEqual(set(draft['toConfirm']),{'openings','holeRegions','datums','offsetWallAxes','bathroomExhaust'})
            self.assertEqual(draft['toConfirm']['holeRegions']['kitchenClues'][0]['point'],[1200,600])
            self.assertNotIn('p0Evidence',read(folder/'review-basis-draft.json'))
            self.assertIn(path.name,(folder/'intake-confirmation.md').read_text('utf-8'))
            for flags, accepted in [({'draft':True},False),({'status':'draft'},False),({},True)]:
                path.write_text(json.dumps(dict(sourceSHA256=digest(source),**flags)),encoding='utf-8')
                ref = dict(sourceSHA256=digest(source),p0Evidence=dict(path=path.name,sha256=digest(path)))
                if accepted:
                    self.assertEqual(from_basis(ref,folder/'review-basis.json')[1],path)
                else:
                    with self.assertRaisesRegex(ValueError,'草稿'):
                        from_basis(ref,folder/'review-basis.json')

    def test_frozen_non_cooking_fixture_decision_applies_only_to_ambiguous_vendor_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            proof=root/'fixtures.txt'
            proof.write_text('按原设施清单核 STOVE 为洗手盆。',encoding='utf-8')
            fact=dict(use='洗手盆',basis='已核设备清单',recordFile=proof.name,recordSHA256=digest(proof))
            data=root/'evidence.json'
            write_new(data,dict(sourceSHA256='S',holeRegions=[],noWetAreas=dict(floors=[1],basis='独立核定'),
                                otherKitchenLayerFixtures={'STOVE':fact}))
            basis=dict(sourceSHA256='S',p0Evidence=dict(path=data.name,sha256=digest(data)))
            frozen,_=from_basis(basis,root/'basis.json')
            opaque=gas_block()
            opaque['geometry']['children']=opaque['geometry']['children'][:2]
            self.assertFalse(complete(frozen,dict(rooms=[]),storey('1')+[opaque])[1])
            actual=complete(frozen,dict(rooms=[]),storey('1')+[gas_block()])[1]
            self.assertTrue(any(i['object']=='STOVE' for i in actual))
            proof.write_text('changed',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'指纹'):
                from_basis(basis,root/'basis.json')

    def test_unlabelled_visible_burners_independent_of_vendor_code_and_known_fixtures(self):
        frozen=dict(holeRegions=[],noWetAreas=dict(floors=[1],basis='逐层核过湿区'))
        vendor=dict(gas_block(),blockName='HZSDFGH')
        rows=storey('1')+[vendor]
        result=assess_p0(rows,rows,frozen)
        self.assertFalse(result['verified'])
        self.assertTrue(any(i['check']=='pd-kitchen-coverage' and i['object']=='STOVE' for i in result['issues']))
        for fixture in (dict(vendor,blockName='洗手盆'),dict(vendor,geometry={}),
                        dict(vendor,blockName='X1234',geometry={'children':[dict(type='AcDbLine')]})):
            rows=storey('1')+[fixture]
            with self.subTest(name=fixture['blockName']):
                self.assertTrue(assess_p0(rows,rows,frozen)['verified'])
