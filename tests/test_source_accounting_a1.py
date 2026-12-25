"""Local candidate tests. Requires no live orders, native processes or registry writes."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "skills/architectural-plan-automation"
sys.path.insert(0, str(ROOT / "native"))
from plan_runtime_identity import digest, read, write_new
import p0_lineage as lg
from plan_mcp_jobs import BaseJobManager
from plan_spec_assembler import _atomic_write_json


def row(h="AB", **kw):
    return dict(handle=h, type="AcDbLine", bounds=[[0, 0], [100, 20]], **kw)


def freeze(folder, rows, **extra):
    src = folder/"source.dwg"
    src.write_bytes(b"original")
    survey = folder/"survey.json"
    write_new(survey, dict(objects=rows))
    write_new(folder/"receipt.json", dict(mode="survey", sourceSHA256=digest(src),
              products={"survey.json": digest(survey)}))
    write_new(folder/"root-source.json", lg.register(src, survey))
    dec = dict(rootSourceSHA256=digest(src), floors=[{"floor": "1", "bounds": [[-1,-1],[500,500]]}], **extra)
    plan, basis, ev = {"walls":[]}, {"sourceSurvey":str(survey)}, {}
    guard = lg.freeze(src, survey, folder, dec, plan, basis, ev)
    for name, data in [("plan",plan),("review-basis",basis),("p0-evidence",ev),("approved-decisions",dec)]:
        _atomic_write_json(folder/(name+".json"), data)
    write_new(folder/"assembly-receipt.json",dict(rootSourceSHA256=digest(src),validation={"valid":True},
        planSHA256=digest(folder/"plan.json"), reviewBasisSHA256=digest(folder/"review-basis.json"),
        p0EvidenceSHA256=digest(folder/"p0-evidence.json"),surveyJson=str(survey)))
    return src, folder/"review-basis.json", guard


@pytest.mark.parametrize("name", ["source.dwg","survey.json","receipt.json","approved-decisions.json",
                                  "plan.json","p0-evidence.json","review-basis.json"])
def test_bundle_tamper(tmp_path, name):
    src, basis, guard = freeze(tmp_path,[row()])
    assert lg.check_bundle(src,basis,tmp_path)==guard
    (tmp_path/name).write_bytes(b"{}")
    with pytest.raises((ValueError,KeyError)):
        lg.check_bundle(src,basis,tmp_path)


def test_accounting_preserves_each_source(tmp_path):
    src, basis, guard=freeze(tmp_path,[row()])
    assert lg.reconcile([row()],[row()],guard)["verified"]
    for changed in [[], [row("BB")], [row(visibleForPlot=False)], [dict(row(),bounds=[[0,0],[101,20]])]]:
        assert not lg.reconcile([row()],changed,guard)["verified"]


def test_reference_kept_in_ledger(tmp_path):
    ref=dict(row("BC"),bounds=[[700,700],[750,720]])
    rows=[row(),ref]
    _,_,guard=freeze(tmp_path,rows,referenceAreas=[dict(bounds=[[600,600],[800,800]],evidence="sheet")])
    assert lg.business_rows(rows,guard)==[row()]
    assert not lg.reconcile(rows,[row()],guard)["verified"]


def test_no_reference_over_main(tmp_path):
    with pytest.raises(ValueError):
        freeze(tmp_path,[row()],referenceAreas=[dict(bounds=[[-20,-20],[120,50]],evidence="sheet")])


@pytest.mark.parametrize("kind", ["TDbWall","TDbDrawingName","TDbColumn","AcDbLine"])
def test_protected_deletion(tmp_path,kind):
    with pytest.raises(ValueError):
        freeze(tmp_path,[dict(row(),type=kind)],retire=[dict(h="AB",type=kind)],
               sourceChanges=[dict(handle="AB",type=kind,operation="retire",purpose="frame",
                                   reason="old",evidence="sheet",approved=True,floor="1")])


def test_valid_retirement(tmp_path):
    rows=[dict(row(),type="TDbDimension2")]
    _,_,guard=freeze(tmp_path,rows,retire=[dict(h="AB",type="TDbDimension2")],
        sourceChanges=[dict(handle="AB",type="TDbDimension2",operation="retire",purpose="oldDimension",
                            reason="old",evidence="sheet",approved=True,floor="1")])
    assert lg.reconcile(rows,[],guard)["verified"]
    assert not lg.reconcile(rows,rows,guard)["verified"]


@pytest.mark.parametrize("history,method", [(["a"],"a"),(["a","b"],"c")])
def test_repair_limits(history, method):
    with pytest.raises(ValueError):
        lg.add_repair({"AB": history},dict(targetHandles=["ab"],strategy=method))


def test_review_no_receipt(tmp_path):
    jobs=BaseJobManager(tmp_path)
    job,_=jobs.start("review", lambda:dict(reviewIncomplete=True, reason="missing receipt"))
    assert jobs.wait_and_snapshot(job,4)["status"]=="failed"
