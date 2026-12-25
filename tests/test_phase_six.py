"""Negative checks on diagnostic-only files, shut down hosts and publication gates."""
import json
from pathlib import Path
import sys
from unittest.mock import patch
import pytest
import pymupdf
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_runtime_identity import digest
from plan_local_repair import diagnostic_preview
from plan_release_admission import evaluate_publish_gate
from drawing_review_host import _verify_review_isolation


def write(p,x):
    p.write_text(json.dumps(x),encoding='utf8')


def example(root):
    a=root/'candidate.dwg'
    a.write_bytes(b'fixture identity only')
    p=root/'plots'
    p.mkdir()
    with pymupdf.open() as doc:
        doc.new_page().draw_line((1,2),(3,4))
        doc.save(p/'sheet-1.pdf')
    for k in ('model.jsonl','viewports.json','layouts.json'):
        write(p/k,{})
    files={i.name:digest(i) for i in p.iterdir()}
    write(p/'result.json',dict(layouts=['A'],sourceSHA256=digest(a),products=files))
    return a


@pytest.mark.parametrize('failure',['model.jsonl','sheet-1.pdf','viewports.json','layouts.json','candidate.dwg'])
def test_stale_or_broken_preview(tmp_path,failure):
    a=example(tmp_path)
    data=a if failure==a.name else tmp_path/'plots'/failure
    data.write_bytes(b'broken')
    with pytest.raises(ValueError):
        diagnostic_preview(tmp_path,a,['A'],[dict(check='indoor-ac')])
    assert not list(tmp_path.glob('diagnostic*'))


def test_no_overwrite_and_not_a_delivery(tmp_path):
    a=example(tmp_path)
    name=diagnostic_preview(tmp_path,a,['A'],[dict(check='indoor-ac',view='A')])
    before=digest(name)
    with pytest.raises(FileExistsError):
        diagnostic_preview(tmp_path,a,['A'],[dict(check='indoor-ac')])
    assert before==digest(name)
    idx=tmp_path/'diagnostic-index.json'
    assert not evaluate_publish_gate(idx,a)['canPublish']
    assert json.loads(idx.read_text(encoding='utf-8-sig'))['pages'][0]['issueNumbers']==[1]


def test_revision_mismatch(tmp_path):
    a=example(tmp_path)
    review=tmp_path/'review.json'
    write(review,dict(releaseState='all_passed',drawingSHA256=digest(a)))
    a.write_bytes(b'other')
    result=evaluate_publish_gate(review,a)
    assert not result['canPublish'] and '指纹' in result['reason']


def test_pdf_without_receipts(tmp_path):
    a=example(tmp_path)
    review=tmp_path/'review.json'
    write(review,dict(releaseState='all_passed',drawingSHA256=digest(a),verified=True,
                      layouts=['A'],deliveryFiles=[str(tmp_path/'plots/sheet-1.pdf')]))
    result=evaluate_publish_gate(review,a)
    assert not result['canPublish']


def test_forced_shutdown(tmp_path):
    (tmp_path/'completed.txt').touch()
    write(tmp_path/'isolation-final.json',dict(workerExited=True,forcedTermination=True,
          timedOut=False,inputDesktopChanged=False,workerExitCode=0))
    with pytest.raises((ValueError,RuntimeError)):
        _verify_review_isolation(tmp_path)


def test_release_changed(tmp_path,monkeypatch):
    a=example(tmp_path)
    monkeypatch.setenv('PLAN_DRAW_RELEASE_LOCK',str(tmp_path/'job'))
    with patch('plan_runtime_identity.verify',side_effect=ValueError('lock')):
        with pytest.raises(ValueError,match='lock'):
            diagnostic_preview(tmp_path,a,['A'],[dict(check='indoor-ac')])
    assert not list(tmp_path.glob('diagnostic*'))
