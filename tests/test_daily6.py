from copy import deepcopy
from test_daily_details import fixture,wall,daily
import pytest
from ac_room_coverage import required_room
from plan_source_graphics import rail_missing

@pytest.mark.parametrize('name,need',[('衣帽间+书房',True),('衣帽间兼书房',True),
    ('主卧（衣帽间）',True),('衣帽间',False),('书房挑空',False),('客厅上空',False)])
def test_room(name,need):
    assert required_room(name)==need

def test_single_is_only_a_clue():
    rows=[dict(handle=str(y),type='AcDbLine',layer='STAIR',vertices=[[0,y],[1300,y]],
               bounds=[[0,y],[1300,y]]) for y in range(0,2601,260)]
    assert daily.inventory(rows)[0]['kind']=='singleRun'
    plan=dict(layers=[dict(h=r['handle'],layer='A-楼梯') for r in rows])
    job=dict(floor=2,key='st',members=[r['handle'] for r in rows],kind='TRStair',
             well=2700,width=1300,going=260,rise=3600,riser=150,first=13,second=11,
             direction='上',level='中层',hand='左边',landing=1300,origin=[0,4500],bounds=[[0,0],[3000,4500]])
    with pytest.raises(ValueError):daily.freeze_flights(plan,{},rows,[job])
    job['reconstructionBasis']='test'
    depth=dict(stairs=[dict(floor=2,key='st',expectedDirections=['上','下'])])
    daily.freeze_flights(plan,depth,rows,[job])
    assert len(depth['stairs'])==1 and depth['stairs'][0]['expectedDirections']==['上','下']
    with pytest.raises(ValueError):daily.freeze_flights(plan,{},rows,[dict(job,rise=3300)])

def test_change_span_and_wall_end(tmp_path):
    rows,caps=fixture(170,1800)
    rows[0]=wall('1',[0,0],[1680,0],60,60)
    rows[-1]['grips']=[[520,0],[170,0],[870,0]]
    plan=dict(captions=caps,openingUpdates=[dict(handle='A',width=800,anchor='CENTER')])
    basis=deepcopy(plan)
    facts=dict(openings=dict(doors=dict(A=dict(type='ordinary')),dimensions=dict(A=dict(openingWidth=800,quote='sheet'))))
    request=dict(A=dict(side=0,maxShift=120,reference='thin',thinWallTarget=100))
    from plan_runtime_identity import digest
    path=tmp_path/'adoption.md'
    basis['sourceSHA256']='F'*64
    quote='A 确认沿墙位移 [100,0] mm'
    path.write_text(basis['sourceSHA256']+'\n'+quote,'utf8')
    ref=dict(recordFile=str(path),recordSHA256=digest(path))
    facts['confirmationRecords']=[ref]
    request['A'].update(basis='user-confirmed',quote=quote,**ref)
    rec=daily.adopt_jambs(plan,basis,rows,request,facts)['A']
    assert rec['gaps']==[0,760] and rec['expectedGaps']==[100,660]
    assert facts['openings']['dimensions']['A']['quote']=='sheet'
    assert basis['captions'][0]['endpoints']==[[220,0],[1020,0]]
    facts['openings']['doors']['A']['type']='sliding'
    with pytest.raises(ValueError):daily.adopt_jambs(basis,{},rows,request,facts)

def test_rail_distinguishes_wall():
    rails=[('a',[(0,4000),(3000,4000),(3000,0)]),('b',[(0,4100),(3100,4100),(3100,0)])]
    axes=[((3120,0),(3120,5000))]
    assert len(rail_missing((1000,1000),rails,axes))==1
    assert not rail_missing((3200,1000),rails,axes)
    axes.extend([((0,4050),(3050,4050)),((3050,4050),(3050,0))])
    assert not rail_missing((1000,1000),rails,axes)

def test_native_review_uses_reopened_parts_and_original_vertices():
    from plan_source_graphics import rail_circle_proof
    raw={'a':dict(vertices=[[0,4000],[3000,4000],[3000,0]]),
         'b':dict(vertices=[[0,4100],[3100,4100],[3100,0]]),
         'label':dict(type='AcDbMText',parts=[dict(kind='text',value='挑空')],bounds=[[500,500],[4000,800]])}
    actual={k:dict(raw[k],layer='A-栏杆') for k in ('a','b')}
    actual['axis']=dict(layer='A-DOTE',vertices=[[0,4050],[3050,4050]])
    assert rail_circle_proof(raw,actual,'west',4050,[4050])
    assert not rail_circle_proof(raw,actual,'west',4050,[4100])
    assert not rail_circle_proof(raw,actual,'east',4050,[4050])
    assert not rail_circle_proof(raw,actual,'south',3050,[3050])
    actual['axis']['vertices'][1][0]=2800
    assert not rail_circle_proof(raw,actual,'west',4050,[4050])
