"""Regression examples in model mm. No customer handles or machine registration."""
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_precheck import geometry, frame_conflicts, crossings, wardrobes, check_adoption
from plan_runtime_identity import digest
from test_daily_details import fixture
from daily_details import adopt_jambs
from floor_packing import packing


def test_checks_stop_bad_dimensions():
    for points in ([[10,0],[10,0]],[[10,0],[20,0],[0,0]],[[0,0]]):
        with pytest.raises(ValueError):
            geometry(dict(dimensions=[dict(key='d',orientation='horizontal',points=points)]),{})
    with pytest.raises(ValueError):geometry(dict(axes=[dict(key='a'),dict(key='A')]),{})


def test_frame_overlap_and_touch():
    def sheets(y):
        return dict(constructionDepth=dict(titleAndArea=dict(sheets=[
            dict(layout=str(j),mirrorToModelSpace=True,paperSize='A2',modelOrigin=[0,t],titleModelUnitsPerPaperMM=100)
            for j,t in enumerate([0,y])])))
    assert frame_conflicts(sheets(35500))[0]['overlap']==[59400,6500]
    assert not frame_conflicts(sheets(42000))


def test_never_cut_across_members(tmp_path):
    source=tmp_path/'drawing'
    source.write_bytes(b'test')
    with pytest.raises(ValueError):
        packing(source,[dict(handle='a',bounds=[[0,1],[2,12]])],
                [dict(bounds=[0,0,3,9],displacement=[0,10])])


def test_opposing_x_required():
    def line(h,v,closed=False):
        return dict(handle=h,type='AcDbPolyline',layer='0',bounds=[[0,0],[1200,500]],
                    geometry=dict(vertices=v,closed=closed))
    rows=[line('x',[[0,0],[0,500],[1200,500],[1200,0]],True),
          line('a',[[0,0],[600,500],[600,0],[1200,500]])]
    assert not list(wardrobes(rows))
    rows.append(line('b',[[0,500],[600,0],[600,500],[1200,0]]))
    assert list(wardrobes(rows))[0]['members']==['x','a','b']


def test_real_leader_lines():
    def mark(h,a,b):
        return dict(handle=h,type='TDbSymbComposing',parts=[dict(kind='line',a=a,b=b)])
    assert list(crossings([mark('p',[0,0],[2,2]),mark('k',[2,0],[0,2])]))==[('p','k')]
    assert not list(crossings([mark('p',[0,0],[2,2]),mark('k',[2,2],[2,0])]))


def test_widen_without_request_and_two_equal_jambs():
    rows,caps=fixture(270,1440)
    plan=dict(captions=caps,openingUpdates=[dict(handle='A',width=1000)])
    door=adopt_jambs(plan,{},rows,{}, {})['A']
    assert door['gaps']==[100,100]
    assert door['target']==120
    assert 'openingMoves' not in plan


def test_unconfirmed_cannot_move_door(tmp_path):
    path=tmp_path/'measurement.md'
    quote='B 确认沿墙位移 [20,0] mm'
    for prefix,delta in [('非业主确认',[20,0]),('已确认',[-20,0])]:
        path.write_text('S'*64+prefix+quote,'utf8')
        ref=dict(recordFile=str(path),recordSHA256=digest(path))
        with pytest.raises(ValueError):
            check_adoption('B',delta,dict(**ref,quote=quote,basis='user-confirmed'),
                           dict(sourceSHA256='S'*64),dict(confirmationRecords=[ref]))


def test_stair_native_extension_and_rotated_extension():
    from plan_precheck import flight_orientation
    f=dict(well=3000,first=10,second=10,going=280,landing=1350,bounds=[[0,0],[3000,5500]])
    assert flight_orientation(dict(f,origin=[3000,0]))
    assert not flight_orientation(dict(f,origin=[0,5500]))
    with pytest.raises(ValueError):flight_orientation(dict(f,origin=[3000,5500]))


def test_projection_start_and_end():
    for anchor,expected in [('START',[150,210]),('END',[50,310])]:
        rows,caps=fixture(270,1600)
        p=dict(captions=caps,openingUpdates=[dict(handle='A',width=1000,anchor=anchor)])
        assert adopt_jambs(p,{},rows,{}, {})['A']['gaps']==expected


def test_proposed_move_stays_pending_without_record():
    rows,caps=fixture(220)
    p=dict(captions=caps)
    e=dict(openings=dict(doors=dict(A=dict(type='ordinary'))))
    f=adopt_jambs(p,{},rows,dict(A=dict(side=0,maxShift=20,reference='测量')),e)
    assert f['A']['proposedDelta']==[20,0]
    assert f['A']['gaps'][0]==100
    assert 'openingMoves' not in p and 'side' not in f['A']
    assert e['pendingDecisions'][0]['object']=='A'


def test_simultaneous_leaders_and_missing_notes():
    from plan_precheck import prepared_leaders
    plan=dict(kitchenBathHoles=[dict(code='PD1',leader=[[0,0],[300,400]]),
                                dict(code='KD1',leader=[[0,400],[300,0]])])
    with pytest.raises(ValueError):prepared_leaders(plan)
    plan['kitchenBathHoles'][1]['leader']=[[0,600],[300,1000]]
    prepared_leaders(plan)


@pytest.mark.parametrize("x,length,allowed",[(170,2000,False),(270,1440,False),(290,1600,True)])
def test_widen_gate_before_cad(x,length,allowed):
    rows,caps=fixture(x,length)
    p=dict(captions=caps,openingUpdates=[dict(handle='A',width=1000)])
    basis=dict(dailyDetails=dict(doors=adopt_jambs(p,{},rows,{},{})))
    if allowed:
        geometry(p,basis)
    else:
        with pytest.raises(ValueError,match='A 改宽至 1000'):
            geometry(p,basis)


def test_widen_only_approved_side_and_both_faces():
    from plan_precheck import check_width_jambs
    rows,caps=fixture(270,1440)
    p=dict(captions=caps,openingUpdates=[dict(handle='A',width=1000)])
    doors=adopt_jambs(p,{},rows,{}, {})
    doors['A'].update(expectedGaps=[120,80],side=0)
    check_width_jambs(p,doors)
    doors['A']['expectedGaps']=[120,-1]
    with pytest.raises(ValueError):check_width_jambs(p,doors)


def test_packaged_resource_contract():
    from runtime_preflight import typography_contract
    from plan_runtime_identity import package_content_digest,read
    skill=Path(__file__).resolve().parents[1]/'skills'/'architectural-plan-automation'
    assert typography_contract(skill)['verified']
    assert package_content_digest(skill)==read(skill/'PACKAGE-INFO.json')['packageContentSHA256']
    for path,sha in read(skill/'assets/release-locks/default.json')['files'].items():
        assert digest(skill/path)==sha,path


def real_swing(x=220,length=2500,right=False,role='ordinary'):
    from copy import deepcopy
    rows,caps=fixture(x,length)
    for r in rows[:-1]:r.update(wallLeft=120,wallRight=120)
    pin=x+(878 if right else 22)
    arc=dict(type='AcDbArc',center=[pin,0],a=[x if right else x+900,0],b=[pin,878],radius=878)
    rows[-1].update(bounds=[[x,0],[x+900,878]],geometry=dict(type='TDbOpening',children=[arc]))
    p=dict(captions=caps)
    return rows,p,dict(sourceSHA256='A'*64,captions=deepcopy(caps)),dict(openings=dict(doors=dict(A=dict(type=role))))


def test_tl11_source_door_no_confirmation_file():
    from plan_precheck import check_moves
    from p0_evidence_verifier import audit_evidence_references
    rows,p,b,e=real_swing()
    b['dailyDetails']=dict(doors=adopt_jambs(p,b,rows,{},e))
    assert p['openingMoves']==[dict(handle='A',delta=[20,0])]
    assert b['dailyDetails']['doors']['A']['expectedGaps']==[120,1240]
    assert b['captions'][0]['endpoints']==[[240,0],[1140,0]]
    assert e['openings']['dimensions']['A']['basis']=='source-dwg'
    assert not audit_evidence_references(dict(e,_evidenceDirectory=str(Path.cwd())))
    check_moves(p,b,e)
    p['openingMoves'][0]['delta']=[1,0]
    with pytest.raises(ValueError):check_moves(p,b,e)


@pytest.mark.parametrize('right,expected',[(True,[80,120]),(False,[120,80])])
def test_tl11_equal_sides_use_actual_arc(right,expected):
    rows,p,b,e=real_swing(length=1340,right=right)
    d=adopt_jambs(p,b,rows,{},e)['A']
    assert d['side']==int(right) and d['expectedGaps']==expected


@pytest.mark.parametrize('mode',['locked','hingeless','sliding','obstacle','midwall'])
def test_tl11_rejects_unreliable_or_unsafe_moves(mode):
    rows,p,b,e=real_swing(x=900 if mode=='midwall' else 220)
    if mode=='locked':e['openings']['doors']['A']['locked']=True
    if mode=='hingeless':rows[-1]['geometry']['children']=[]
    if mode=='sliding':e['openings']['doors']['A']['type']='sliding'
    if mode=='obstacle':rows.append(dict(type='TDbColumn',handle='Z',bounds=[[340,100],[550,500]]))
    adopt_jambs(p,b,rows,{},e)
    assert not p.get('openingMoves')


@pytest.mark.parametrize("host",["writer","review"])
def test_owned_hint_timeout_is_not_a_failed_cad_step(tmp_path,monkeypatch,host):
    import subprocess
    from types import SimpleNamespace
    from source_plan_host import SourcePlanSession
    from drawing_review_host import ReviewSession
    fake=SimpleNamespace(session=tmp_path,skill=Path(__file__).resolve().parents[1]/'skills'/'architectural-plan-automation',log=None)
    (tmp_path/'isolation-host-receipt.json').write_text('{}')
    def timeout(*args,**kw):
        raise subprocess.TimeoutExpired('owned hint',kw['timeout'])
    monkeypatch.setattr(subprocess,'run',timeout)
    (SourcePlanSession if host=='writer' else ReviewSession)._ack_startup_tip(fake)
    assert 'timed out' in (tmp_path/'prompt-timeouts.log').read_text()


def test_tl11_eccentric_wall_and_center_resize():
    rows,p,b,e=real_swing(x=170)
    w=rows[0]
    w.update(wallLeft=120,wallRight=0,wallTotalWidth=120,wallStart=[0,-60],wallEnd=[2500,-60],bounds=[[0,-60],[2500,60]])
    for z in rows[1:3]:
        z['wallStart'][1]=-60
        z['bounds'][0][1]=-60
    p['openingUpdates']=[dict(handle='A',width=1000,anchor='CENTER',minJambMM=100)]
    d=adopt_jambs(p,b,rows,dict(A=dict(side=0,reference='项目指定薄墙',thinWallTarget=100,maxShift=150)),e)['A']
    assert d['gaps']==[0,1260] and d['expectedGaps']==[100,1160]
    assert p['openingMoves']==[dict(handle='A',delta=[100,0])]


@pytest.mark.parametrize("mode",["ok","locked","source","side","gap","moved","target"])
def test_tl11_reopen_against_native_wall_faces(mode):
    from p0_openings import _tl11_remeasure
    from copy import deepcopy
    rows, plan, basis, evidence = real_swing()
    adopt_jambs(plan, basis, rows, {}, evidence)
    rows[-1]['nativeOpeningEnds'] = rows[-1]['grips'][1:3]
    model = deepcopy(rows)
    for pt in model[-1]['grips'][1:3]:
        pt[0] += 20 if mode != "moved" else 25
    inp = dict(evidence['openings'], _sourceSHA256=basis['sourceSHA256'])
    auth = inp['dimensions']['A']['moveAuthorization']
    if mode == "locked": inp['doors']['A']['locked'] = True
    if mode == "source": auth['sourceSHA256'] = 'F'*64
    if mode == "side": auth['side'] = 1
    if mode == "gap": auth['expectedGaps'][1] -= 5
    if mode == "target": auth['target'] = 101
    assert ('A' in _tl11_remeasure(rows, model, inp)) == (mode == "ok")


def dining_set(n=8):
    import math
    rows = []
    for radius in (800,750,530,510):
        rows.append(dict(type="AcDbCircle", layer="0" if radius<600 else "FURNITURE",
                         center=[0,0], radius=radius, bounds=[[-radius,-radius],[radius,radius]]))
    for i in range(n):
        ang = i*2*math.pi/n
        def rotate(x,y):
            return [x*math.cos(ang)-y*math.sin(ang),x*math.sin(ang)+y*math.cos(ang)]
        for a,b,c,d,arc in [(860,-170,860,170,0),(860,-170,1150,-170,0),
                            (860,170,1150,170,0),(1150,170,1152,170,0),
                            (1150,-170,1150,170,1),(1170,-170,1170,170,1)]:
            p,q=rotate(a,b),rotate(c,d)
            rows.append(dict(type="AcDbArc" if arc else "AcDbLine",layer="FURNITURE",
                             a=p,b=q,radius=arc*340,bounds=[[f(u,v) for u,v in zip(p,q)]for f in (min,max)]))
    return [dict(r,handle=format(i+1,"X")) for i,r in enumerate(rows)]


@pytest.mark.parametrize("count",[6,8,15])
def test_dining_mixed_layers_and_missing_chair(count):
    from plan_precheck import round_dining_sets
    rows=dining_set(count)
    group,=round_dining_sets(rows[::-1])
    assert len(group["members"])==4+6*count
    assert not list(round_dining_sets(rows[:-1]))
    rows[-1]["a"][0]+=22
    assert not list(round_dining_sets(rows))


def test_mixed_use_exclusion_and_reopen():
    from plan_precheck import freeze_furniture_sets, check_furniture_sets
    rows=dining_set()
    plan=dict(layerSpecs=[dict(name="A-家具")],layers=[dict(h="3",layer="A-洁具、厨具")])
    b={}
    freeze_furniture_sets(plan,b,rows,{})
    assert not b.get("furnitureSets")
    plan["layers"]=[]
    freeze_furniture_sets(plan,b,rows,{})
    g,=b["furnitureSets"]
    br=dict(type="AcDbBlockReference",blockName=g["name"],layer="A-家具",aci=256,layerACI=254,
            inheritance=dict(total=len(rows),bad=0),bounds=[g["bounds"][:2],g["bounds"][2:]],
            lineworkProfile=dict(children=rows))
    issues=[]
    def check(roots):
        issues.clear()
        check_furniture_sets(roots,[g],lambda *x:issues.append(x[0]))
        return issues
    assert not check({"BC0":br})
    assert "legacy-furniture-linework" in check({"BC0":br,"1":rows[0]})
    br["inheritance"]["bad"]=1
    assert "furniture-members" in check({"BC0":br})


@pytest.mark.parametrize("vertical",[True,False])
def test_short_two_bay_return(vertical):
    from plan_precheck import freeze_furniture_sets,check_furniture_sets
    def point(x,y):
        return [y,x] if vertical else [x,y]
    def poly(h,vs,closed=False):
        return dict(handle=h,type="AcDbPolyline",layer="0",bounds=[point(0,0),point(990,490)],
                    closed=closed,vertices=[point(*p) for p in vs])
    rows=[poly("1",[(0,0),(990,0),(990,490),(0,490)],True),
          poly("2",[(0,0),(495,490),(495,0),(990,490)]),
          poly("3",[(0,490),(495,0),(495,490),(990,0)]),
          dict(handle="4",type="AcDbLine",layer="0",bounds=[point(-30,520),point(1020,520)]),
          dict(handle="5",type="AcDbCircle",layer="A-洁具、厨具",bounds=[point(1040,10),point(1440,410)])]
    plan=dict(layerSpecs=[dict(name="A-家具")])
    freeze_furniture_sets(plan,{},rows,{})
    group,=plan['furnitureSets']
    assert group["name"]=="PLAN_CABINET_1" and len(group["members"])==4
    for r in rows:r["layer"]="A-洁具、厨具"
    issues=[]
    check_furniture_sets({r['handle']:r for r in rows},[],lambda *x:issues.append(x[0]))
    assert issues==["wardrobe-loose"]
    rows[2]["vertices"][1]=point(494,0)
    assert not list(wardrobes(rows))
