from copy import deepcopy
import pytest
from test_daily_details import daily
from shapely.geometry import box, LineString
from daily_space import flight_limits, obstruction, route_clear, inspect_spaces
from ac_placement import check_mount
from p1_room_writer import normalize_depth


def test_dead_corridor_and_true_approach():
    f=dict(kind='TRStair',key='x',well=2500,bounds=[[0,0],[3830,5580]],envelope=dict(sidePassage=1200))
    with pytest.raises(ValueError):
        flight_limits(f)
    flight_limits(dict(f,well=3830,envelope=dict(sidePassage=0)))
    f['envelope']['sideAccessEvidence']=dict(route=[[3000,0],[3000,4500]],destination='passage')
    flight_limits(f)
    with pytest.raises(ValueError):flight_limits(dict(f,well=3500))


def test_obstruction():
    cupboard={'C':dict(layer='A-家具',bounds=[[12010,8340],[12560,11259]])}
    old=LineString([(9830,8540),(12885,8540)])
    new=LineString([(8930,11445),(8930,11785)])
    assert obstruction(old,cupboard,['C'])==['C']
    assert obstruction(new,cupboard,['C'])==[]
    cupboard['C']['effectiveBlockName']='衣柜'
    assert obstruction(old,cupboard,[])==['C']
    cupboard['C']['visibleForPlot']=False
    assert obstruction(old,cupboard,['C'])==[]


def test_blocked_lobby():
    route=[[2210,7540],[2210,10580]]
    w=dict(type='TDbWall',wallStart=[1640,9780],wallEnd=[2900,9780],wallLeft=120,wallRight=0)
    assert route_clear(route,{'a':w})==['a']
    w['wallEnd']=[1640,11580]
    assert route_clear(route,{'a':w})==[]


def test_high_support_requires_real_geometry():
    body=box(8730,10545,9080,11445)
    c=dict(mountWall='W',wall='E',normal=[0,1],air=[1,0])
    wall=dict(type='TDbWall',wallStart=[8610,11060],wallEnd=[8610,11580],wallLeft=120,wallRight=120)
    records={'W':wall}
    with pytest.raises(ValueError):check_mount(c,body,records,[],1)
    pts=[[8490,10460],[8730,10460],[8730,11060],[8490,11060]]
    c['overheadBacking']=dict(handle='P',reviewOnly=True,outline=deepcopy(pts),basis='project')
    records['P']=dict(type='AcDbPolyline',closed=True,layer='A-AC-SUPPORT',vertices=pts)
    check_mount(c,body,records,[],1)
    pts[0][1]+=200
    with pytest.raises(ValueError):check_mount(c,body,records,[],1)


def test_landing_and_attic_review():
    row=dict(type='TDbRectStair',handle='S',flightGrips=[[0,5580],[3830,5580]],bounds=[[0,1200],[3830,5580]])
    opening=dict(type='TDbOpening',bounds=[[800,5580],[2600,5820]],openingWinSill=600,openingHeight=2200)
    f=dict(kind='TRStair',origin=[0,5580],bounds=[[0,0],[3830,5580]],envelope=dict(clearApproach=1200),
           first=13,riser=150,goesToRoof=True,key='s')
    errors=[]
    inspect_spaces({},dict(flights=[f]),{'S':row,'O':opening},lambda code,*_:errors.append(code))
    assert set(errors)=={'stair-window-section','attic-arrival'}
    row['bounds'][0][1]=900
    errors=[]
    inspect_spaces({},dict(flights=[f]),{'S':row},lambda code,*_:errors.append(code))
    assert 'flight-limit' in errors


def test_solid_vent_does_not_grant_approval():
    room=dict(id='W',floor=1,doors=['D'],windows=[],polygon=[[0,0],[2000,0],[2000,2000],[0,2000]],
              exteriorWalls=[dict(handle='wall',segment=[[0,2000],[650,2000]])])
    item=dict(floor=1,code='PD1',point=[350,2000],doorHandle='D',wallHandle='wall',trialReason='dedicated',trialSolidSegment=True)
    def run(job):
        return normalize_depth(dict(kitchenBathHoles=[job]),dict(rooms=[room]))['kitchenBathHoles'][0]
    result=run(item)
    assert result['trialSolidSegment'] and result['solidHostSegment'] and 'approvedWindowSegment' not in result
    assert run(dict(item,point=[10,2000]))['pending']
    assert run(dict(item,trialSolidSegment=False))['pending']


def test_door_axis_rebind_by_frozen_station():
    from plan_drawing_scope import confirmed_axis_obstacle
    approval=dict(kind='door',view=2,approvedAlong=dict(other='FF',reason='轴线与门号相压'))
    basis=dict(axes=[dict(key='east-F',view=2,anchor=[20,10])])
    roots={'12':dict(type='AcDbLine',layer='A-DOTE',vertices=[[20,10],[0,10]])}
    def hits():
        return confirmed_axis_obstacle(roots,basis,approval,[10,10],[9,14],[11,18],1)
    assert hits()==[('12',['east-F'])]
    roots['12']['vertices'][0][0]=19
    assert hits()==[]
    approval['view']=1
    assert hits()==[]

def test_support_is_not_a_column():
    from daily_space import protect_backings
    from plan_source_intake import detect_column_outline_candidates as candidates
    r=dict(type='AcDbPolyline',layer='A-AC-SUPPORT',closed=True,handle='AB',vertices=[[0,0],[240,0],[240,600],[0,600]])
    assert not candidates([r])
    assert candidates([r],include_furniture_noise=True)[0]['deep']==600
    assert candidates([dict(r,layer='A-COLUMN')])
    protect_backings({},[r])
    for key in ('columnReplacements','retire','layers'):
        with pytest.raises(ValueError):
            protect_backings({key:[dict(handle='ab',layer='A-COLUMN')]},[r])
