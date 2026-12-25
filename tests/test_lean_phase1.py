"""Regression boundaries for owned host reuse and content-bound checks. No CAD launch."""
from pathlib import Path
import json
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import drawing_review_host as host
from floor_packing import compare, packing
from indoor_ac_print import reopened_model
from plan_runtime_identity import digest, write_new
from source_bound_draw import _checkpoint


def product(out, drawing, data, layouts=()):
    out.mkdir()
    names = ['model.jsonl','layouts.json','textstyles.json']
    if layouts:
        names.extend(['plots.tsv','viewports.json','sheet-1.pdf'])
    for name in names:
        (out/name).write_text(json.dumps(list(layouts) if name=='layouts.json' else data))
    write_new(out/'result.json',dict(sourceSHA256=digest(drawing), layouts=list(layouts),
              products={name:digest(out/name) for name in names}))


@pytest.mark.parametrize('changed', ['dwg','model','receipt'])
def test_cache_never_skips_validation(tmp_path, changed):
    drawing=tmp_path/'a.dwg'
    drawing.write_bytes(b'input')
    cache={}
    for name in ('read-0','plots'):
        root=tmp_path/name
        product(root,drawing,{'handle':'A'})
        assert reopened_model(root/'model.jsonl',drawing,cache=cache)==[{'handle':'A'}]
    assert len(cache)==1
    {'dwg':drawing,'model':root/'model.jsonl','receipt':root/'result.json'}[changed].write_bytes(b'{}')
    with pytest.raises((ValueError,KeyError)):
        reopened_model(root/'model.jsonl',drawing,cache=cache)


@pytest.mark.parametrize('bad', [None,'same','swap','quit'])
def test_distinct_copies_one_exit(tmp_path,monkeypatch,bad):
    source,final=tmp_path/'src.dwg',tmp_path/'final.dwg'
    source.write_bytes(b'source')
    final.write_bytes(b'source' if bad=='same' else b'final')
    events=[]
    class Session:
        def __init__(self,*args,**kw):
            assert kw['native_object_support']
            self.session=tmp_path
        def __enter__(self):return self
        def __exit__(self,*args):
            events.append('quit')
            if bad=='quit':raise ValueError('bad exit')
        def execute(self,doc,out,layouts=()):
            events.append(doc)
            product(out,doc,{'name':doc.name},layouts)
            if layouts and bad=='swap':source.write_bytes(b'changed')
    monkeypatch.setattr(host,'ReviewSession',Session)
    seal=Mock()
    monkeypatch.setattr(host,'_retain_exit_receipts',seal)
    read,raw=tmp_path/'read-0',tmp_path/'p0-original-attempt-1'
    def run():
        host.run_review_step(tmp_path,final,read,paired_layouts=['A'],original=(source,raw))
    if bad:
        with pytest.raises(ValueError):run()
        assert not any(p.exists() for p in (read,raw,tmp_path/'plots'))
    else:
        run()
        assert events==[source,final,'quit']
        assert seal.call_count==1
        assert reopened_model(raw/'model.jsonl',source)!=reopened_model(read/'model.jsonl',final)


def test_partitioned_group_must_move_together(tmp_path):
    src=tmp_path/'src'
    src.write_bytes(b'one')
    rows=[dict(handle=str(i),bounds=[[i,0],[i+1,2]]) for i in range(2)]
    job=packing(src,rows,[dict(bounds=[0,0,2,2],displacement=[2,4])])
    job['cabinetGroups']=[['0','1']]
    after=[dict(handle='A',type='AcDbBlockReference',bounds=[[2,4],[4,6]],geometry=dict(children=[{},{}]))]
    assert not compare(src,rows,after,job,cabinets={'A':['0','1']})
    for members in (['0'],['0','2']):
        with pytest.raises(ValueError):compare(src,rows,after,job,cabinets={'A':members})
    after[0]['bounds'][1][0]+=1
    with pytest.raises(ValueError):compare(src,rows,after,job,cabinets={'A':['0','1']})


def test_previous_drawing_cannot_be_replaced(tmp_path):
    src,dst=tmp_path/'a.dwg',tmp_path/'candidate.dwg'
    src.write_bytes(b'approved')
    prior=digest(src)
    src.write_bytes(b'obsolete')
    dst.write_bytes(b'output')
    (tmp_path/'module-readback.sha256').write_text('AB')
    write_new(tmp_path/'receipt.json',dict(mode='repair',workerSHA256='AB',sourceSHA256=digest(src),
              products={'candidate.dwg':digest(dst)}))
    with pytest.raises(ValueError):_checkpoint(tmp_path,'repair',src,prior,'AB')
    assert _checkpoint(tmp_path,'repair',src,digest(src),'AB')['mode']=='repair'
