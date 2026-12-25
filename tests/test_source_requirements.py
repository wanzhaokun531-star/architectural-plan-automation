"""Regression samples for source-only obligations. No CAD, no project handle assumptions."""
import sys
from pathlib import Path
from copy import deepcopy
import unittest
import tempfile
import json

ROOT=Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation'
sys.path.insert(0,str(ROOT/'native'))
import source_requirements as req
from plan_outer_dims_profile import derive_outer_three_tier_spec
from plan_runtime_identity import digest,release_files
from plan_local_repair import diagnostic_preview


def floor(dx=0,dy=0,name=''):
    rows=[]
    def p(x,y):
        return [x+dx,y+dy]
    def row(t,**kw):
        rows.append(dict(handle=name+str(len(rows)+1),type=t,**kw))
    for a,b in [((0,0),(9000,0)),((0,5000),(9000,5000)),((0,0),(0,5000)),
                ((4500,1800),(4500,5000)),((9000,0),(9000,5000))]:
        row('TDbWall',wallStart=p(*a),wallEnd=p(*b),wallTotalWidth=200)
    row('TDbColumn',bounds=[p(4550,-1050),p(4950,-650)])
    for x in (2000,6800):
        row('TDbOpening',grips=[p(x,5000),p(x-650,5000),p(x+650,5000)])
    return rows


class SourceRequirements(unittest.TestCase):
    def test_old_total_closes_but_both_kinds_of_error_detected(self):
        s=req.side_inventory(floor(),'north')
        issues=req.compare_side(s,'north',dict(handle='A',stations=[0,4500,4750,9000]),
                                     dict(handle='O',stations=[0,1350,2650,6150,7450,9000]))
        self.assertEqual([i['check'] for i in issues],['D03-opposite-column','D24-common-axis'])

    def test_renumber_and_translate(self):
        for x,y,label in [(0,0,''),(40789,-82520,'H')]:
            rows=floor(x,y,label)
            spec=derive_outer_three_tier_spec(rows,floor_label='1')
            d={row['tier']:[round(p[0]-x,3) for p in row['points']]
               for row in spec['dimensions'] if row['side']=='north'}
            self.assertEqual(d[2],[0,4500,9000])
            self.assertEqual(d[1],[0,1350,2650,4500,6150,7450,9000])
            self.assertEqual(req.side_inventory(rows,'north')['shared'],[x+4500])

    def test_paired_piers_and_unbroken_window(self):
        rows=floor()
        rows.append(dict(type='TDbColumn',handle='p',bounds=[[4550,5400],[4950,5800]]))
        self.assertFalse(req.side_inventory(rows,'north')['oppositeColumns'])
        self.assertEqual(req.common_stations([30,299,301,700],[dict(coords=[0,300]),dict(coords=[699,800])]),[301])

    def test_native_title_same_name_block_and_dote(self):
        basis={'constructionDepth':{'titleAndArea':{'sheets':[{'layout':'west','titleSourceHandle':'T'}]}}}
        rows=[dict(type='AcDbBlockReference',handle='T',name='TDbDrawingName'),
              dict(type='AcDbLine',layer='A-DOTE',handle='D',linetypeScale=826)]
        self.assertEqual(len(req.check_native_types(rows,basis)),2)
        rows[0]['type']='TDbDrawingName';rows[1]['linetypeScale']=1
        self.assertEqual(req.check_native_types(rows,basis),[])

    def test_immutable_sources_and_simultaneous_plan_basis_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def put(name,obj):
                path=root/name
                path.write_text(json.dumps(obj),encoding='utf8')
                return digest(path)
            put('survey.json',{})
            intent={'a':1}
            put('source-decisions.json',intent)
            inv=req.inventory('sha',root/'survey.json',{'1':floor()},intent,ROOT)
            key=put('source-expectations.json',inv)
            plan=dict(sourceExpectationsSHA256=key,dimensions=[42])
            basis=dict(plan,sourceSHA256='sha',sourceSurvey=str(root/'survey.json'))
            put('assembly-receipt.json',dict(planSHA256=put('plan.json',plan),
                  reviewBasisSHA256=put('review-basis.json',basis),sourceExpectationsSHA256=key))
            self.assertTrue(req.verify_bundle(plan,basis,root,ROOT))
            for name in ('source-decisions.json','survey.json','source-expectations.json','review-basis.json','plan.json'):
                path=root/name;before=path.read_bytes()
                put(name,{'a':2})
                with self.assertRaises(ValueError):
                    req.verify_bundle(plan,basis,root,ROOT)
                path.write_bytes(before)
            with self.assertRaises(ValueError):
                req.verify_bundle(dict(plan,dimensions=[43]),dict(basis,dimensions=[43]),root,ROOT)

    def test_source_only_rejects_rehashed_false_stations(self):
        evidence = {'floors':{'8':{'sides':{'north':req.side_inventory(floor(),'north')}}}}
        def chain(tier, points):
            return dict(key='unit', floor='8',side='north',tier=tier,points=[[x,0] for x in points])
        normal = [chain(1,[0,1350,2650,4500,6150,7450,9000]),chain(2,[0,4500,9000])]
        req.check_stations(evidence,normal)
        with self.assertRaisesRegex(ValueError,'8层 D24-common-axis north unit'):
            req.check_stations(evidence,[chain(1,[0,1350,2650,6150,7450,9000]),normal[1]])
        bad = evidence['floors']['8']['sides']['north']['oppositeColumns'][0]['coord']
        with self.assertRaisesRegex(ValueError,'8层 D03-opposite-column north unit'):
            req.check_stations(evidence,[normal[0],chain(2,sorted([0,4500,bad,9000]))])

    def test_no_preview_of_different_dwg(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'plots').mkdir()
            (root/'plots/result.json').write_text('{"sourceSHA256":"stale","layouts":["A"]}')
            candidate=root/'drawing.dwg';candidate.write_bytes(b'sample')
            with self.assertRaises(ValueError):
                diagnostic_preview(root,candidate,['A'],[dict(check='indoor-ac')])
            self.assertFalse((root/'diagnostic-unverified.pdf').exists())


if __name__=='__main__':
    unittest.main()
