import json
from copy import deepcopy
import pytest

import drawing_review_host as host
from daily_fit import dimension_axis_hits,fit_local_axes,local_text_repairs


def test_finite_axes_and_native_text():
    dim=dict(handle='dim',type='TDbDimension2',layer='PUB_DIM',dimensionScale=75,
        grips=[[0,0],[700,0],[0,-510],[700,-510],[350,180]],
        dimensionSegments=[dict(textParts=[dict(value='700',bounds=[[161,75],[539,285]])])])
    axes=[dict(type='AcDbLine',handle=str(i),layer='A-DOTE',vertices=pts)
          for i,pts in enumerate([[[270,-1100],[270,950]],[[-200,190],[790,190]],[[350,400],[350,900]]])]
    rows=[dim]+axes
    before=deepcopy(rows)
    assert [a for h,i,v,a in dimension_axis_hits(rows)]==['0','1']
    move,=local_text_repairs(rows)
    assert rows==before and move['index']==4
    x,y=move['to']
    assert x-189>270 and y-105>190
    dim['dimensionSegments'][0]['textParts'][0]['bounds']=[[x-189,y-105],[x+189,y+105]]
    assert not list(dimension_axis_hits(rows)) and not local_text_repairs(rows)
    plan=dict(lines=[dict(a=a['vertices'][0],b=a['vertices'][1]) for a in axes],
              dimensions=[dict(key='other',role='local',layer='PUB_DIM',orientation='horizontal',
                               points=[[0,-510],[700,-510]],offset=510,scale=75)])
    basis=deepcopy(plan)
    fit_local_axes(plan,basis,[])
    c,=plan['dimensions']
    assert c==basis['dimensions'][0] and c['points']==before[0]['grips'][2:4]
    assert c['textAlongMM'][0]>0 and c['textNormalMM'][0]>295


@pytest.mark.parametrize('bad',[None,'page','layout','sha','empty','subset','unexpected'])
def test_one_document_one_capture(monkeypatch,tmp_path,bad):
    src=tmp_path/'a.dwg'
    src.write_bytes(b'dwg')
    events=[]
    class Session:
        def __init__(self,*args,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): events.append('quit')
        def execute(self,source,out,layouts):
            events.append(('open',list(layouts)))
            out.mkdir()
            products={}
            for f in ['model.jsonl','textstyles.json','plots.tsv','viewports.json','layouts.json','sheet-1.pdf']:
                if bad=='page' and f.endswith('pdf'): continue
                p=out/f
                p.write_text('' if bad=='empty' and f.endswith('pdf') else json.dumps(['A','B'] if bad in ('subset','unexpected') else ['B' if bad=='layout' else 'A']))
                products[f]=host.digest(p)
            host.write_new(out/'result.json',dict(sourceSHA256='x' if bad=='sha' else host.digest(source),
                layouts=list(layouts),products=products))
    monkeypatch.setattr(host,'ReviewSession',Session)
    read,plots=tmp_path/'read-0',tmp_path/'plots'
    if bad not in (None,"subset"):
        with pytest.raises(ValueError):
            host.run_review_step(tmp_path,src,read,paired_layouts=['A'])
        assert not read.exists() and not plots.exists()
    else:
        host.run_review_step(tmp_path,src,read,paired_layouts=['A'],local_subset=bad=='subset')
        for name in ['result.json','sheet-1.pdf','model.jsonl']:
            assert host.digest(read/name)==host.digest(plots/name)
    assert events==[('open',['A']),'quit']

def test_vertical_with_unrelated_short_axis():
    dim=dict(handle='v',type='TDbDimension2',layer='PUB_DIM',dimensionScale=75,
            grips=[[0,0],[0,600],[500,0],[500,600],[-180,300]],
            dimensionSegments=[dict(textParts=[dict(value='600',bounds=[[-285,111],[-75,489]])])])
    axis=dict(type='AcDbLine',handle='a',layer='A-DOTE',vertices=[[-450,300],[90,300]])
    move,=local_text_repairs([dim,axis])
    assert abs(move['to'][1]-300)>189
    axis['vertices']=[[-1500,300],[-1000,300]]
    assert local_text_repairs([dim,axis])==[]
