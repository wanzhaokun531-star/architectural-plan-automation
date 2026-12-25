"""Pure geometry and readback regressions. No CAD or project constants."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from test_plan_precheck import real_swing
from daily_details import adopt_jambs, inspect
from daily_space import inspect_spaces, measured_level_change, stair_stack
from plan_grid import complete_exterior_stations
from plan_outer_dims_profile import _structural_columns, structural_extent, _extract_orthogonal_walls
from p0_components import bind_planned_components
from p0_openings import inventory


@pytest.mark.parametrize("locked",[False,True])
def test_prior_door_does_not_disable_other_corner_doors(locked):
    rows,p,b,e=real_swing()
    p['openingMoves']=[dict(handle='B',delta=[10,0])]
    e['openings']['doors']['A']['protected']=locked
    adopt_jambs(p,b,rows,{},e)
    assert [x['handle'] for x in p['openingMoves']]==(['B'] if locked else ['B','A'])


def test_adopted_side_and_exterior_stations():
    rows,p,b,e=real_swing(220,1340,True)
    ref=adopt_jambs(p,b,rows,{},e)
    b['dailyDetails']=dict(doors=ref)
    now=deepcopy(rows)
    now[-1]['grips'][1:3]=deepcopy(ref['A']['finalEnds'])
    issues=[]
    report=inspect(now,b,rows,issues)
    actual=report['doors']['A']
    assert actual['gaps']==[80,120] and actual['matches'] and actual['targetClearMM']==120
    rows,p,b,e=real_swing(220,1340,True)
    inv=dict(A=dict(side='exterior',exteriorNormal=[0,1]))
    assert adopt_jambs(p,b,rows,{},e,inv)['A']['exterior'] and not p.get('openingMoves')
    p['dimensions']=[dict(key=str(i),role=role,points=[[x,0] for x in xs],view=1,
                 side='north',baseline=[0,100]) for i,(role,xs) in enumerate(
                     [('axes',[0,1340,4500]),('opening',[1340,1800,2600,4500])])]
    b['dimensions']=deepcopy(p['dimensions'])
    facade={'1':[[0,0],[220,0],[1120,0],[1340,0]]}
    assert not complete_exterior_stations(p,b,inv,{},rows)
    assert complete_exterior_stations(p,b,inv,facade,rows)
    assert [q[0] for q in p['dimensions'][1]['points']][:4]==[0,220,1120,1340]
    assert p['dimensions']==b['dimensions'] and not complete_exterior_stations(p,b,inv,facade,rows)


@pytest.mark.parametrize('bad',['none','moved','duplicate','hidden','loose','layer','inheritance'])
def test_reopened_cabinet_and_actual_collisions(bad):
    group=dict(name='PLAN_CABINET_A',members=[dict(h='A',type='AcDbPolyline')],layer='A-家具',bounds=[0,0,800,500])
    block=dict(handle='B',blockName=group['name'],type='AcDbBlockReference',layer='A-家具',layerACI=254,
               bounds=[[0,0],[800,500]],aci=256,inheritance=dict(bad=0,total=1),
               lineworkProfile=dict(children=[dict(type='AcDbPolyline')]))
    records={'B':block,'P':dict(type='AcDbPolyline',layer='J-空调机位',handle='P',vertices=[[-5,2],[50,2],[50,200]]),
             'I':dict(handle='I',type='AcDbBlockReference',layer='J-空调机位',blockName='挂机',bounds=[[10,10],[500,300]])}
    if bad=='moved':block['bounds'][0][0]+=25
    if bad=='duplicate':records['C']=dict(block,handle='C')
    if bad=='hidden':block['visibleForPlot']=False
    if bad=='loose':records['A']=dict(type='AcDbPolyline')
    if bad=='layer':block['layer']='0'
    if bad=='inheritance':block['inheritance']['bad']=1
    errors=[];audit={}
    inspect_spaces(audit,dict(spaceChecks=dict(fullHeightCabinets=['A','A'])),records,
                   lambda *item:errors.append(item[0]),[group])
    if bad=='none':
        assert audit['spaceReview']['cabinets']=={'A':'B'}
        assert set(errors)=={'ac-cross-cabinet','ac-body-cabinet'}
    else:assert errors.count('cabinet-missing')==1


def test_real_column_and_open_return():
    r=dict(handle='A',type='AcDbPolyline',bounds=[[0,0],[600,500]],vertices=[[0,0],[600,0],[600,500],[0,500]])
    assert not _structural_columns([dict(r,closed=False)])
    assert _structural_columns([dict(r,closed=True)])==[('A',300,250)]
    data={}
    bind_planned_components({},[dict(r,closed=True)],{},data)
    assert not data


def test_exterior_aligned_low_wall_is_not_a_new_main_axis():
    from test_daily_details import wall
    a=wall('A',[0,0],[0,3000])
    b=dict(wall('B',[-60,3000],[-60,4400],60,60),wallUsage='矮墙')
    for target in (0,-60):
        assert structural_extent(_extract_orthogonal_walls([a,b]),[],[a,b],0)[0]==target
        b['wallStart'][1]+=30


def test_top_uses_lower_floor_rise_and_registration():
    a=dict(kind='TRStair',key='s',floor=-1,rise=3000,first=10,second=10,riser=150,
           bounds=[[0,0],[2600,5000]],direction='上')
    b=dict(a,key='t',floor=1,bounds=[[0,-9000],[2600,-4000]],direction='下',isTopFloor=True)
    levels=[dict(floor=-1,origin=[0,0],heightMM=3000),dict(floor=1,origin=[0,-9000],heightMM=3300)]
    assert stair_stack([a,b],levels)['t']['landingZ']==-1500
    b['bounds'][0][0]+=300
    assert stair_stack([a,b],levels)['t']['pending']


def test_level_change_reversed_arrowhead_rejected():
    item=dict(location='错层',treads=['a','b'],arrow=['s','t'])
    lines={h:dict(type='AcDbLine',vertices=pts) for h,pts in
           dict(a=[[0,0],[1000,0]],b=[[0,300],[1000,300]],s=[[500,-100],[500,500]],t=[[500,500],[550,400]]).items()}
    assert measured_level_change(item,lines)['arrowTip']==[500,500]
    lines['t']['vertices'][1][1]=600
    with pytest.raises(ValueError):measured_level_change(item,lines)
