"""Regression of verified input reuse without CAD."""
from pathlib import Path
import sys

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
import plan_layout_adoptions as layouts
from daily_quality import scenarios
from plan_precheck import check_adoption
from plan_runtime_identity import digest


def test_empty_gap_trace():
    assert scenarios([],{}, {})==({},dict(gaps=[],stable={},unresolved={}))


@pytest.mark.parametrize("change",["same","room","unit","slot","explicit"])
def test_confirmed_leader_only_with_matching_system(monkeypatch,change):
    from copy import deepcopy
    c=dict(slot="a",point=[1,3],leader=[[2,2],[1,2]],labelAt=[1,2])
    old=dict(systems=[dict(rooms=[dict(handle="3")],candidates=[c])],slots=dict(a=[0,3]))
    cur=deepcopy(old)
    s=cur["systems"][0]
    u=s["candidates"][0]
    del u["leader"],u["labelAt"]
    if change=="room":s["rooms"][0]["handle"]="4"
    if change=="unit":u["point"][0]+=1
    if change=="slot":cur["slots"]["a"][0]+=1
    if change=="explicit":u["labelAt"]=[3,3]
    before=deepcopy(cur)
    monkeypatch.setattr(layouts,"reference",lambda *args:(None,dict(indoorAC=old),None))
    layouts.retain_callouts({},"source",cur)
    assert cur==(old if change=="same" else before)


def test_registered_door_record_requires_match(tmp_path):
    path=tmp_path/"doors.md"
    text="AB 确认沿墙位移 [0, -20] mm"
    path.write_text("original-sha "+text,encoding="utf8")
    r=dict(recordFile=str(path),recordSHA256=digest(path))
    args=dict(req=dict(r,basis="user-confirmed",quote=text),basis=dict(sourceSHA256="original-sha"))
    with pytest.raises(ValueError):check_adoption("AB",[0,-20],evidence={},**args)
    args["evidence"]=dict(confirmationRecords=[r])
    check_adoption("AB",[0,-20],**args)
    with pytest.raises(ValueError):check_adoption("AB",[0,20],**args)


def test_native_labels_do_not_share_an_unrelated_device():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
    from check_plan_recurrence import native_rooms
    labels=[dict(name="卧室",center=pt,targetLayer="A-房间名称") for pt in ([10,20],[40,50])]
    ref=dict(name="卧室",point=[40,50],floor=1,handle="AB")
    basis=dict(constructionDepth={"floorOrigins":{"1":[2,3]}},indoorAC={"systems":[{"rooms":[ref]}]})
    pl=dict(nativeLabels=labels,frames=[[0,0,100,100]])
    rooms=native_rooms(pl,basis,[{"handle":"AB"}])
    assert rooms[0]["h"]!=rooms[1]["h"]=="AB"
    basis["constructionDepth"]["floorOrigins"]["2"]=[4,5]
    with pytest.raises(ValueError):native_rooms(pl,basis,[{"handle":"AB"}])


def test_infeasible_pair_keeps_default_and_records_clearance():
    from daily_fit import fit_chains
    from itertools import accumulate
    pts=list(accumulate([0,760,500,200,1000,200,500,1900,2400]))
    chain=dict(side="south",tier=1,floor=1,key="opening",points=[[x,0] for x in pts])
    result={}
    fit_chains(dict(dimensions=[chain],axes=[]),dict(dimensions=[dict(chain)]),result)
    assert result["pending"] and "textAlongMM" not in chain
    assert chain["points"]==[[x,0] for x in pts]


@pytest.mark.parametrize("scale",[75,100])
def test_generated_and_declared_chain_use_native_limits(scale):
    from plan_precheck import check_segment_positions
    chain=dict(key="test",scale=scale,points=[[0,0],[200,0],[2500,0]],textAlongMM=[5*scale+99,0],textNormalMM=[240,240])
    check_segment_positions(chain)
    for val in (5*scale+100, -5*scale-100, 914):
        with pytest.raises(ValueError,match="越界"):check_segment_positions(dict(chain,textAlongMM=[val,0]))
    with pytest.raises(ValueError):check_segment_positions(dict(chain,textNormalMM=[651,240]))


def test_extra_row_requires_first_witness_and_free_space():
    from daily_fit import fit_chains
    from itertools import accumulate
    from plan_precheck import check_segment_positions
    for blocked in (True,False):
        xs=list(accumulate([0,740,500,200,1000,200,500,1890,2400]))
        c=dict(key='test',side='south',role='opening',tier=1,floor='1',offset=-2600,
               visibleExtensionStartMM=1800,points=[[x,0] for x in xs])
        report={}
        fit_chains(dict(dimensions=[c]),dict(dimensions=[dict(c)]),report,
                   obstacles=[[[0,-1650],[8000,-1400]]] if blocked else [])
        assert bool(report.get('pending'))==blocked
        if not blocked:
            assert c['clearWitnessRow'] and min(c['textNormalMM'])>0
            check_segment_positions(c)
            with pytest.raises(ValueError):check_segment_positions(dict(c,tier=2))
            with pytest.raises(ValueError):check_segment_positions(dict(c,side='north'))


def test_reference_frame_only_identified_by_contained_nonplot_name():
    from plan_precheck import avoid_project_frame
    panel=dict(center=[0,0],width=200,height=100)
    frame=dict(type='AcDbPolyline',handle='1',geometry=dict(vertices=[[0,4700],[8000,4700],[8000,6000],[0,6000]],closed=True))
    name=dict(layer='项目名称',geometry=dict(value='甲方',visibleForPlot=False),bounds=[[200,5000],[600,5400]])
    assert avoid_project_frame(panel,[frame,name],'甲方住宅')==('1',400)
    assert not avoid_project_frame(panel,[frame,name],'不同工程')
    name['geometry']['visibleForPlot']=True
    assert not avoid_project_frame(panel,[frame,name],'甲方住宅')

def test_restyled_note_needs_same_anchor_and_final_metrics():
    from rule_operations import retained_extent
    s=dict(type='AcDbMText',layer='PUB_TEXT',bounds=[[1,2],[4,6]],textInsertion=[1,2],
           parts=[dict(kind='text',rotation=0,height=200,width=1)])
    r=dict(s,bounds=[[1,2],[4,8]],parts=[dict(kind='text',rotation=0,height=400,width=.7)])
    assert retained_extent(s,r,True) and not retained_extent(s,r,False)
    assert not retained_extent(s,dict(r,textInsertion=[2,2]),True)
    assert not retained_extent(s,s,True)
    assert not retained_extent(s,dict(r,parts=[]),True)


def test_archived_note_requires_complete_readback():
    from daily_details import _off_sheet
    vp=dict(on=True,scale=.01,centre=[100,100],width=8,height=8,target=[0,0],directionZ=1)
    ext=[[800,800],[1200,900]]
    assert _off_sheet(ext,{'a':[vp]},['a'])
    assert not _off_sheet(ext,{'a':[vp]},['a','b'])
    assert not _off_sheet(ext,{'a':[dict(vp,twist=1)]},['a'])
    assert not _off_sheet(ext,{'a':[vp,dict(vp,centre=[600,600])]},['a'])


def test_survey_cannot_be_borrowed_from_another_session(tmp_path):
    from plan_runtime_identity import _verify_intake,write_new
    src=tmp_path/'file.dwg'
    src.write_bytes(b'local test')
    proof=dict(session='first',sourceSHA256=digest(src),workerSHA256='X',levelWorkerSHA256='Y')
    s=tmp_path/'initial-survey.json'
    d=tmp_path/'initial-step.done.json'
    write_new(s,dict(proof,mode='survey',source=str(src)))
    write_new(d,dict(id='step',ok=True))
    meta=dict(survey=digest(s),done=digest(d))
    used=set()
    _verify_intake(tmp_path,meta,proof,used)
    assert used=={'step'}
    for other in (dict(session='other'),dict(sourceSHA256='other'),dict(workerSHA256='other')):
        with pytest.raises(ValueError):
            _verify_intake(tmp_path,meta,dict(proof,**other),set())
    with pytest.raises(ValueError):
        _verify_intake(tmp_path,meta,proof,used)
    d.write_text('{}')
    with pytest.raises(ValueError):
        _verify_intake(tmp_path,meta,proof,set())


def test_clipped_schedule_moves_only_to_free_margin():
    from plan_precheck import fit_original_table
    def case(extra):
        plan=dict(panels=[dict(name='P',center=[0.,0.],width=260.,height=220.,paperX=155.)],
                  layers=[dict(h='A',layer='A-表格')],axes=[dict(centre=[-11300,0]),dict(centre=[11000,0])])
        basis=dict(dailyDetails=dict(originalNotes=[dict(handle='A',layout='P',type='AcDbBlockReference')]),
            constructionDepth=dict(titleAndArea=dict(sheets=[dict(layout='P',paperSize='A3',replaceDefaultBorder=True,
            viewportPaperBox=[25,30,285,250])])))
        fit_original_table(plan,basis,[dict(handle='A',bounds=[[8000,-8000],[18000,-5700]])]+extra)
        return plan
    assert case([])['referenceGroupMoves'][0]['quarterTurn']
    assert not case([dict(handle='B',bounds=[[-13300,-20],[-12900,0]])]).get('referenceGroupMoves')


def test_clip_excludes_only_wholly_invisible_fill():
    import pymupdf as pdf
    from plan_pdf_ink import visible_paths
    from types import SimpleNamespace
    clip=dict(type='clip',level=0,scissor=pdf.Rect(0,0,10,10))
    outside=dict(type='f',level=1,rect=pdf.Rect(2,11,7,15))
    items=[clip,outside,dict(outside,type='fs'),dict(outside,rect=pdf.Rect(2,9,7,15)),
           dict(clip,level=1,scissor=pdf.Rect(2,1,3,2)),dict(outside,level=2,rect=pdf.Rect(1,3,7,8)),
           dict(outside,level=1,rect=pdf.Rect(1,3,7,8)),dict(outside,level=0)]
    assert list(visible_paths(SimpleNamespace(get_drawings=lambda extended:items)))==[items[i]for i in (2,3,6,7)]


def test_room_name_long_wrap_box():
    from p0_holes import mtext_anchor
    r=dict(type='AcDbMText',textInsertion=[100,300])
    assert mtext_anchor(r,[[100,300],[4100,500]],'公卫')==(100,400)
    assert mtext_anchor(r,[[100,300],[500,500]],'公卫') is None
    assert mtext_anchor(dict(r,textInsertion=[400,300]),[[100,300],[4100,500]],'公卫') is None


def test_one_solid_preview_keeps_design_hold():
    from p1_room_writer import normalize_depth, NO_HOST
    from p1_room_review import trial_host
    wall=dict(handle='W',segment=[[0,0],[0,1000]])
    room=dict(polygon=[[0,0],[0,1000],[2000,1000],[2000,0]],exteriorWalls=[wall],
              doors=['D'],id='R',floor='1',sourceLabels=['T'],windows=[])
    reg=dict(id='B',floor=1,kind='bathroom',expected={'PD1':1},sourceHandles=['W'],basis='measured',polygon=room['polygon'])
    hole=dict(roomId='R',floor=1,code='PD1',pending=True,pendingReason=NO_HOST)
    def run(r=room,h=hole,b=reg):
        return normalize_depth(dict(kitchenBathHoles=[h]),dict(rooms=[r]),regions=[b])['kitchenBathHoles'][0]
    t=run()
    assert t['point']==[0,500] and t['trialSolidSegment'] and 'basis' not in t
    assert run(h=dict(hole,pendingReason='明确暂缓'))['pending']
    assert run(b=dict(reg,locked=True))['pending']
    assert run(r=dict(room,exteriorWalls=[wall,wall]))['pending']
    assert run(r=dict(room,windows=[dict(usable=False)]))['pending']
    walls={'W':dict(type='TDbWall',wallStart=[0,0],wallEnd=[0,1000])}
    assert trial_host(room,[t],walls)=='W'
    assert not trial_host(room,[t],{})
    assert not trial_host(room,[t,t],walls)


def test_entry_trial_respects_measured_span():
    from return_stairs import placement
    rec=dict(accessNorth=True,sourceNorth=False,landingAnchorY=2000,trial=True,
             parameters=dict(floorLandingMM=1200),keepSourceSpan=True,sourceSpanY=[2000,5650],
             trialBasis='review only',floor=1)
    dims=dict(usedRunMM=[2600,2340],landingMM=1000,widthMM=1000,wellGapMM=100)
    def trial():
        return placement(rec,[[0,0],[2100,6850]],dims,[],[],100)[0]
    assert trial()==[[0,2000],[2100,5600]]
    rec['sourceSpanY']=[2000,5200]
    with pytest.raises(ValueError):trial()


def test_explicit_stop_overrides_clean_summary(tmp_path):
    from owned_plan_host import verify_owned_quit
    (tmp_path/'isolation-stop-1.json').write_text('{}')
    with pytest.raises(ValueError,match="显式停止"):
        verify_owned_quit(tmp_path,dict(workerExitCode=0,forcedTermination=False))


@pytest.mark.parametrize("bad", [None, "missing", "changed", "unsafe"])
def test_original_cache_complete_or_recapture(tmp_path, monkeypatch, bad):
    import json
    import p0_original_cache as cache
    monkeypatch.delenv("PLAN_DISABLE_P0_ORIGINAL_CACHE", raising=False)
    monkeypatch.setattr(cache, "cache_root", lambda _: tmp_path / "cache")
    monkeypatch.setattr(cache, "validate_original_readback", lambda *args: None)
    (tmp_path / "tools").mkdir()
    source = tmp_path / "tools/PlanDrawingReview.dll"
    source.write_bytes(b"fixture")
    args = source, tmp_path, tmp_path
    calls = []
    def capture(_, dest):
        calls.append(dest)
        dest.mkdir()
        products = {}
        for name in ("model.jsonl", "layouts.json", "textstyles.json", "paper.json"):
            (dest / name).write_bytes(b"[]")
            products[name] = digest(dest / name)
        (dest / "result.json").write_text(json.dumps(dict(products=products)))
    def read(name):
        return cache.capture_validated_original(*args, tmp_path / name, source, capture).parent
    first = read("first")
    entry = tmp_path / "cache" / cache.compute_cache_key(*args)[0]
    if bad == "missing":
        (entry / "layouts.json").unlink()
    elif bad == "changed":
        (entry / "textstyles.json").write_bytes(b"{}")
    elif bad == "unsafe":
        (entry / "result.json").write_text('{"products":{"../escape":"x"}}')
    second = read("second")
    assert len(calls) == (2 if bad else 1)
    assert (second / "p0-original-cache-hit.json").exists() == (bad is None)
    assert all(digest(second / p.name) == digest(p) for p in first.iterdir())
