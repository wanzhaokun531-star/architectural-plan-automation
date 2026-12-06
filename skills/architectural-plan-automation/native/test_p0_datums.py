import json
from pathlib import Path
import tempfile
import unittest

from plan_runtime_identity import digest
from p0_datums import check, scope_exclusions


def datum(value, source=False, point=(2, 3), handle='01'):
    marker = dict(type='TDbSymbElevation', handle=handle, grips=[point])
    if source:
        marker['geometry'] = dict(children=[dict(children=[dict(value=value)])])
    else:
        marker['parts'] = [dict(kind='text', value=value)]
    return marker


class DatumProvenanceTests(unittest.TestCase):
    def test_same_original_measurement(self):
        self.assertEqual(check([datum('%%P0.000', True)], [datum('±0.000')], {}), [])

    def test_other_measurement_cannot_authorize_porch(self):
        self.assertTrue(check([datum('-0.020', True, (80, 80))], [datum('-0.020')], {}))

    def test_relocation_requires_same_area(self):
        building=dict(type='TDbWall',handle='B',bounds=[[0,0],[50,50]])
        edges={k:dict(handle='B',edge=v) for k,v in [('west','min'),('south','min'),('east','max'),('north','max')]}
        record = dict(location='庭院', point=[20, 3], sourceHandle='01', value='-0.450',
                      basis='source-dwg', sourceBoundaryRefs=edges)
        result = lambda: check([datum('-0.450', True),building], [datum('-0.450', point=(20, 3))], {'datums':[record]})
        self.assertEqual(result(), [])
        building['bounds'][0][0] = 10
        self.assertTrue(result())
        record['areaBounds']=[[0,0],[50,50]]
        del record['sourceBoundaryRefs']
        self.assertTrue(result())

    def test_amended_and_truncated_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'confirmed.txt'
            amended='门廊由 -0.020 改为 -0.030'
            file.write_text(amended+'；屋面露台为 +6.800 m。','utf8')
            item=dict(basis='user-confirmed',location='门廊',point=[2,3],value='-0.020',
                      quote=amended,recordFile=str(file),recordSHA256=digest(file),reference='方案修订')
            self.assertTrue(check([], [datum('-0.020')], {'datums':[item]}))
            item['quote']='门廊由 -0.020'
            self.assertTrue(check([], [datum('-0.020')], {'datums':[item]}))
            item.update(quote=amended,value='-0.030')
            self.assertEqual(check([], [datum('-0.030')], {'datums':[item]}),[])
            item.update(quote='屋面露台为 +6.800 m。',location='露台',value='6.8')
            self.assertEqual(check([], [datum('6.8')], {'datums':[item]}),[])

    def test_roof_scope_needs_independent_record_and_reopened_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'立面核对单.md'
            file.write_text('主脊模型高度待核。\n主檐按屋面控制。','utf8')
            outline=dict(handle='O',type='AcDbPolyline',layer='A-屋顶',closed=True,
                         vertices=[[0,0],[5000,0],[5000,5000],[0,5000]])
            ridge=dict(handle='R',type='AcDbPolyline',layer='A-屋顶',closed=False,vertices=[[500,2500],[4500,2500]])
            dim=dict(handle='D',type='TDbDimension2',dimensionValues=[500],
                     grips=[[2500,5000],[2500,4500],[2500,5000],[2500,4500]])
            rows=[outline,ridge,dim,datum('12.400',point=(2400,2500),handle='H'),
                  datum('9.400',point=(2400,490),handle='E'),datum('-0.020',point=(2400,-500),handle='P')]
            common=dict(outlineHandle='O',recordFile=str(file),recordSHA256=digest(file))
            rh=dict(**common,role='ridge',markerHandle='H',point=[2400,2500],featureHandle='R',
                    location='主脊',quote='主脊模型高度待核。')
            eh=dict(**common,role='eave',markerHandle='E',point=[2400,490],edgeIndex=0,overhangDimensionHandle='D',
                    location='主檐',quote='主檐按屋面控制。')
            data=dict(nonFinishDatums=[rh,eh])
            self.assertEqual([q['object'] for q in check([],rows,data)], ['P'])
            self.assertTrue(all(not v['heightVerified'] for v in scope_exclusions([],rows,data)))
            data['nonFinishDatums'].append(dict(eh,markerHandle='P',point=[2400,-500]))
            self.assertEqual([q['object'] for q in check([],rows,data)], ['P'])
            rh['featureHandle']='O'
            eh['quote']='伪造的主檐依据'
            self.assertEqual({q['object'] for q in check([],rows,data)},{'P','E','H'})

    def test_confirmation_quote_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / 'confirmation.txt'
            quote = '本项目门廊为 −0.030 m。'
            record.write_text(quote, 'utf-8')
            e = dict(location='门廊', point=[2, 3], value='-0.030', basis='user-confirmed',
                     quote=quote, reference='设计确认第1条', recordFile=str(record), recordSHA256=digest(record))
            self.assertEqual(check([], [datum('-0.030')], {'datums':[e]}), [])
            self.assertTrue(check([], [datum('-0.020')], {'datums':[e]}))
            e['location'] = '另一处平台'
            self.assertTrue(check([], [datum('-0.030')], {'datums':[e]}))

    def test_verified_skp_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, measurement = (Path(tmp)/n for n in ('fixture.skp', 'measurement.json'))
            model.write_bytes(b'synthetic model identifier')
            def plane(label,x,z):
                return dict(location=label,loopsSourceXYModelZMM=[[[x,0,z],[x+20,0,z],[x+20,20,z],[x,20,z]]])
            data = dict(sourceSHA256='source',modelSHA256=digest(model),registrationRef='平面与模型公共墙角',
                        registeredFaces={'10':plane('平台',0,420),'20':plane('堂屋',30,450)})
            measurement.write_text(json.dumps(data))
            e = dict(basis='skp-measured', location='平台', point=[2,3], value='-0.030', faceId=10,
                     referenceFaceId=20, referenceElevationM=0, referenceDatumHandle='S',modelFile=str(model), modelSHA256=digest(model),
                     measurementFile=str(measurement), measurementSHA256=digest(measurement))
            source = [datum('0.000',True,point=(35,10),handle='S')]
            def evaluate():
                return check(source,[datum(e['value'],point=e['point'])],{'datums':[e], 'sourceSHA256':'source'})
            self.assertEqual(evaluate(), [])
            e['point'] = [200,400]
            self.assertTrue(evaluate())
            e.update(point=[2,3],referenceElevationM=1,value='0.970')
            self.assertTrue(evaluate())
            e.update(referenceElevationM=0,value='-0.030',faceId=40)
            self.assertTrue(evaluate())
            e['faceId']=10
            measurement.write_text(json.dumps(dict(sourceSHA256='source', modelSHA256=digest(model),
                                                    faceLevelsMM={'10':420,'20':450})))
            e['measurementSHA256']=digest(measurement)
            self.assertTrue(evaluate())

    def test_two_values_on_same_instance_and_missing_required_point(self):
        original=datum('±0.000',True)
        original['geometry']['children'][0]['children'].append(dict(value='-0.030'))
        final=datum('±0.000')
        final['parts'].append(dict(kind='text',value='-0.030'))
        self.assertEqual(check([original],[final],{}),[])
        final['parts'][1]['value']='-0.050'
        self.assertEqual(check([original],[final],{})[0]['check'],'p0-datum-source')
        self.assertTrue(check([original],[],{}))
        self.assertTrue(check([original],[datum('±0.000')],{'datums':[dict(location='门廊',
                              point=[2,3], value='-0.030')]}))
