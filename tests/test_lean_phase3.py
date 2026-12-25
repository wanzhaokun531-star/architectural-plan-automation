"""Third stage regressions use synthetic geometry and receipts only."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest
from shapely import STRtree
from shapely.geometry import box, LineString
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from daily_details import read_flights
from daily_fit import fit_local_axes
from plan_label_clearance import _equipment, _leader_geometry, _clear_datums, _scene
from plan_drawing_scope import confirmed_axis_obstacle
from plan_runtime_identity import digest, write_new


def test_eccentric_fixed_witness_keeps_digits_together():
    c=dict(role='local',orientation='horizontal',key='x',scale=75,layer='PUB_DIM',
           points=[[1000,1000],[1700,1000]],offset=950,fixedExtLen=500)
    p=dict(lines=[dict(a=[1270,100],b=[1270,4000])],dimensions=[c])
    b=deepcopy(p)
    fit_local_axes(p,b,[])
    assert c==b['dimensions'][0] and c['textNormalMM']==[180.]
    assert c['textAlongMM'][0]-189 >= 350+45
    assert c['points']==[[1000,1000],[1700,1000]]
    before=deepcopy(p)
    fit_local_axes(p,b,[])
    assert p==before


@pytest.mark.parametrize("locked",[True,False])
def test_existing_leader_avoids_caption_without_moving_hole(locked):
    lead=[[0,0],[-640,730],[-1250,730]]
    hole=dict(point=[0,0],code='PD1',rotation=1.570796326795,leader=lead,leaderLocked=locked)
    basis=dict(constructionDepth=dict(kitchenBathHoles=[hole]))
    cap=box(-490,-430,-240,430)
    _equipment({},basis,STRtree([]),STRtree([]),STRtree([cap]),dict(views=[],pending=[]))
    assert hole['point']==[0,0]==hole['leader'][0] and hole['leader'][1][0]<0
    if locked:
        assert hole['leader']==lead
    else:
        assert min(geom.distance(cap) for geom in _leader_geometry(hole['leader'],'PD1'))>=75


def test_axis_must_be_reidentified_at_recorded_station():
    cap=dict(kind='window',approvedAlong=dict(reason='轴线',other='axis:X',station='X'),view=1)
    row=dict(type='AcDbLine',layer='A-DOTE',vertices=[[-30,0],[40,0]])
    def match(station,view):
        return confirmed_axis_obstacle({'new':row},dict(axes=[dict(key=station,view=view,anchor=[40,0])]),
            cap,[0,0],[-3,-8],[3,8],1)
    assert match('X',1)==[('new',['X'])]
    assert not match('B',1) and not match('X',2)


def test_furniture_obstacles_follow_group_displacement():
    r=dict(handle='T',type='AcDbBlockReference',layer='A-家具',bounds=[[0,0],[20,20]])
    t=_scene(dict(referenceGroupMoves=[dict(handles=['T'],displacement=[40,0])]),[r],dict(constructionDepth={}))
    assert t.geometries[0].bounds==(40,0,60,20)


@pytest.mark.parametrize('locked',[False,True])
def test_level_can_only_shift_within_known_zone(locked):
    d=dict(point=[1000,1000],basis='derived',floor=1,offsetMM=-50,locked=locked)
    plan=dict(datums=[d])
    b=dict(indoorAC=dict(slots={'S':dict(frame=[[2290,1250],[2600,1250],[2600,1710],[2290,1710]])}),
           constructionDepth=dict(drainageZones=[dict(floor=1,bounds=[[0,0],[4000,4000]])]))
    _clear_datums(plan,b,[],[],[],dict(pending=[]))
    assert d['point'][0]==1000 if locked else d['point'][0]<=925
    assert d['offsetMM']==-50


@pytest.mark.parametrize("invalid",['drawing','receipt','sheet','command','parameter',None])
def test_paired_flight_list_bound_to_reopened_drawing(tmp_path,invalid):
    src=tmp_path/'a.dwg'
    src.write_bytes(b'fixture')
    request=dict(kind='TRStair',first=9,second=9,going=280,rise=3240,well=100,width=1000,
                 landing=1200,hand='右',level='中层')
    basis=dict(layouts=['p'],dailyDetails=dict(flights=[request]))
    output=dict(flights=[dict(matches=['F'])])
    path=tmp_path/'list-precise-F.txt'
    fields=dict(一跑步数=9,二跑步数=9,踏步高=180,楼梯高=3240,踏步宽=280,梯间宽=100,梯段宽=1000,
                平台宽=1200,底标高=0,比例=100,对象类型='双跑楼梯',上楼位置='右',楼层标记='中间层',对象句柄='F')
    if invalid=='parameter':fields['踏步宽']=190
    path.write_text('\n'.join(f'{k}：{v}' for k,v in fields.items()),'utf-8')
    products={path.name:digest(path)}
    if invalid=='command':products['flight-error.txt']='error'
    write_new(tmp_path/'result.json',dict(layouts=['p' if invalid!='sheet' else 'q'],sourceSHA256=digest(src),products=products))
    if invalid=='drawing':src.write_bytes(b'changed')
    if invalid=='receipt':path.write_bytes(b'changed')
    issues=[]
    if invalid not in (None,'parameter'):
        with pytest.raises(ValueError):
            read_flights(None,src,tmp_path,basis,output,issues,tmp_path)
    else:
        read_flights(None,src,tmp_path,basis,output,issues,tmp_path)
        assert bool(issues)==(invalid=='parameter')
        assert output['flights'][0]['parametersVerified']==(not invalid)
    assert not (tmp_path/'daily-flight-check').exists()

@pytest.mark.parametrize('mode,missing',[('overlap',[]),('foreign',[0]),('cut',[]),('duplicate',[1])])
def test_printed_witness_requires_own_continuous_stroke(mode,missing):
    import pymupdf
    from plan_physical_paper import _sheet_witnesses, MM_PER_POINT
    u=1/MM_PER_POINT
    view=dict(on=True,paper=[50,50],centre=[0,0],width=100,height=100,scale=.01)
    chain=dict(key='tier2',role='axes',offset=-3400,points=[[0,0],[0,1000]])
    if mode=='duplicate':
        chain['points'].insert(1,[0,10])
    with pymupdf.open() as doc:
        axis=doc.add_ocg('A-AXIS')
        peer=doc.add_ocg('PUB_DIM')
        page=doc.new_page(width=100*u,height=100*u)
        def line(x,y,right,layer,w):
            page.draw_line((x*u,y*u),(right*u,y*u),color=(0,0,0),width=w*u,oc=layer)
        line(68,40,86.5,axis,.085)
        if mode=='cut':
            line(68,50,76,axis,.085)
            line(80,50,86.5,axis,.085)
        elif mode!='foreign':
            line(68,50,86.5,axis,.085)
        line(68,50.085,78.5,peer,.254)
        with pymupdf.open(stream=doc.tobytes(),filetype='pdf') as printed:
            result,=_sheet_witnesses(printed[0],'p',[view],[chain])
            assert result['missing']==missing
            # A cut ending at the baseline measures a late visible start, not missing ink.
            if mode=='cut':
                assert result['starts']==pytest.approx([30,18],abs=.01)
            else:
                assert all(abs(v-18)<.01 for v in result['starts'])
            assert bool(result['missing'] or any(abs(v-18)>.15 for v in result['starts']))==(mode!='overlap')

def test_legible_existing_leader_is_not_displaced_for_estimated_padding():
    lead=[[0,0],[330,-1020],[940,-1020]]
    h=dict(code='PD1',leader=lead,point=[0,0],rotation=1.570796326795)
    caps=STRtree([box(240,-420,490,420),box(1100,-1200,1700,-810)])
    _equipment({},dict(constructionDepth=dict(kitchenBathHoles=[h])),STRtree([]),STRtree([]),
               caps,dict(views=[],pending=[]))
    assert h['leader']==lead


def test_existing_pd_avoids_actual_kd_label_and_short_stroke():
    lead=[[0,0],[-640,730],[-1250,730]]
    h=dict(code='PD1',leader=lead,point=[0,0],rotation=1.570796326795)
    kd=[box(-1100,640,-300,1210),LineString([[-690,380],[-370,960]])]
    _equipment({},dict(constructionDepth=dict(kitchenBathHoles=[h])),STRtree([]),STRtree([]),
               STRtree([box(-490,-430,-240,430)]),dict(views=[],pending=[]),STRtree(kd))
    a,b=_leader_geometry(h['leader'],'PD1')
    assert h['leader']!=lead and all(a.distance(g)>45 and b.distance(g)>110 for g in kd)
