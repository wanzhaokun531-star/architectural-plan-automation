from copy import deepcopy

import pytest
from shapely.geometry import box,LineString
from test_daily_details import daily
from daily_space import measured_level_change, level_change_matches
from daily_fit import fit_local_axes
from ac_placement import verified_outdoor_cell, _across_room_threshold


def test_native_short_transition_keeps_direction_and_pitch():
    lines=[[(0,i*280),(1350,i*280)] for i in range(3)]+[[(670,-80),(670,630)],[(670,630),(600,510)]]
    rows={str(i):dict(type='AcDbLine',layer='A-楼梯',vertices=v) for i,v in enumerate(lines)}
    level=measured_level_change(dict(location='入口',treads=['0','1','2'],arrow=['3','4']),rows)
    assert level['pitchMM']==280 and level_change_matches(level,rows)
    assert not level_change_matches(level,{k:v for k,v in rows.items() if k!='4'})
    rows['2']['vertices']=[(0,570),(1350,570)]
    assert not level_change_matches(level,rows)


def test_eccentric_column_value_keeps_normal_gap():
    c=dict(role='local',orientation='horizontal',key='col',scale=75,layer='PUB_DIM',
           points=[[1000,1000],[1700,1000]],offset=950)
    p=dict(lines=[dict(a=[1270,100],b=[1270,4000]),dict(a=[0,1700],b=[3000,1700])],dimensions=[c])
    b=deepcopy(p)
    from daily_fit import fit_chains
    c['floor']=1
    p['axes']=[dict(key='1-north-column',anchor=[1270,5000])]
    b['dimensions'][0]['floor']=1
    fit_chains(p,b,{})
    fit_local_axes(p,b,[])
    assert c==b['dimensions'][0]
    assert c['textNormalMM']==[180] and c['textAlongMM']==[135]
    assert c['points']==[[1000,1000],[1700,1000]]


def test_terrace_requires_shared_wall_name_and_outside():
    rooms=[box(0,0,3000,4000),box(3000,0,4400,4000)]
    label=dict(type='TDbText',handle='terrace',layer='A-房间名称',parts=[dict(kind='text',value='阳台')],
               bounds=[[3850,1200],[4100,1900]])
    records={'terrace':label}
    model=(records,{'w':LineString([(3000,0),(3000,4000)])},[],box(0,0,4400,4000),rooms)
    c=dict(body=list(box(2500,1100,2800,2000).exterior.coords),hole=[3000,1500])
    spec=dict(name='阳台',sourceLabel='terrace')
    frame=box(3200,1100,3520,2000)
    assert verified_outdoor_cell(model,frame,c,spec,1)
    assert not verified_outdoor_cell(model,box(2990,1100,3310,2000),c,spec,1)
    assert not verified_outdoor_cell((*model[:3],box(-200,-200,4600,4500),rooms),frame,c,spec,1)
    label['parts'][0]['value']='卧室'
    assert not verified_outdoor_cell(model,frame,c,spec,1)


def test_threshold_requires_two_real_collinear_returns():
    zones=dict(roomReturns=dict(a=dict(grips=[[30,100],[30,550]]),b=dict(grips=[[30,1900],[30,2500]])),
               ownAnchors=[dict(point=[3000,1700])])
    s=dict(serviceReturns=['a','b'],target=[1900,1300])
    body=box(180,900,490,1500)
    assert _across_room_threshold(s,zones,body,[-700,1300],1)
    assert not _across_room_threshold(s,zones,body,[90,1300],1)
    zones['roomReturns']['a']['grips'][1][0]+=30
    assert not _across_room_threshold(s,zones,body,[-700,1300],1)


def test_multi_segment_native_grips_avoid_axis_without_changing_stations():
    chain=dict(role='local',orientation='vertical',key='step',scale=75,layer='PUB_DIM',
               points=[[300,100],[300,2100],[300,2400],[300,2700]],offset=-1050,
               textAlongMM=[0,-135,135],textNormalMM=[180,410,-410],fromSegmentCenter=True)
    source=deepcopy(chain)
    p=dict(lines=[dict(a=[0,1100],b=[2800,1100])],dimensions=[chain])
    b=deepcopy(p)
    fit_local_axes(p,b,[])
    assert abs(chain['textAlongMM'][0])>252
    assert chain['textAlongMM'][1:]==source['textAlongMM'][1:]
    assert chain['points']==source['points'] and b['dimensions']==p['dimensions']


def test_ac_floor_and_view_are_distinct():
    from plan_spec_assembler import bind_equipment_views
    rooms=[dict(floor=-1),dict(floor=1),dict(floor=2,view='roof')]
    b=dict(indoorAC=dict(systems=[dict(rooms=rooms)]))
    bind_equipment_views(b,[dict(floor=-1),dict(floor=1),dict(floor=2)],[1,2,3])
    assert [v['view'] for v in rooms]==[1,2,'roof']
    del rooms[0]['view']
    with pytest.raises(ValueError,match='多图幅'):
        bind_equipment_views(b,[dict(floor=-1),dict(floor=-1)],[1,2])


def test_recurrence_never_accepts_repeated_riser_height_roundoff():
    from test_plan_recurrence import guard as c
    job=dict(key="stairs",kind="TRStair",first=11,second=11,rise=3900)
    plan=dict(captions=[],dimensions=[],rooms=[],nativeFlights=[job])
    def codes():
        return [r["code"] for r in c.inspect(plan,{},dict(openings=dict(doors={})),[])]
    assert "STAIR_RISER_ROUNDING" in codes()
    job.update(first=12,second=12)
    assert "STAIR_RISER_ROUNDING" not in codes()
