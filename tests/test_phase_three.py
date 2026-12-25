"""Geometry and clearance checks on ordinary native doors."""
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_components import door_check, _project, adopt, column_sections


def door_rows():
    arc=dict(type='AcDbArc',center=[0,880,0],a=[0,100,0],b=[780,880,0],radius=780)
    r=dict(type='TDbOpening',handle='1',grips=[[0,500],[0,100],[0,900],[280,700]],
           geometry=dict(type='TDbOpening',children=[arc]),bounds=[[0,100],[780,900]])
    wall=dict(type='TDbWall',wallLeft=100,wallRight=100,wallTotalWidth=200,wallUsage='内墙')
    return [r,dict(wall,handle='2',wallStart=[0,0],wallEnd=[0,2000]),
            dict(wall,handle='3',wallStart=[-1500,0],wallEnd=[0,0],bounds=[[-1500,-100],[0,100]])]


def test_jamb_to_face_and_mirror():
    rows=door_rows()
    assert door_check(rows[0],rows)['jambMM']==0
    new=_project(rows[0],[0,100],True)
    actual=door_check(new,rows)
    assert actual['jambMM']==100 and actual['openTo']=='west'
    assert actual['obstacles']==[] and actual['hinge']==[0,980]
    assert rows[0]['grips'][1]==[0,100]
    with pytest.raises(ValueError):
        _project(rows[0],[10,10],True)


def test_fixture_stops_move(tmp_path):
    rows=door_rows()
    rows.append(dict(type='AcDbBlockReference',handle='4',bounds=[[-600,500],[-400,700]]))
    dec=dict(openings=dict(doors={'1':{'type':'ordinary'}},captions=[dict(handle='1')]))
    item=dict(handle='1',delta=[0,100],openTo='west',room='卫',jambMM=100)
    rec=adopt(dec,dict(reply='采用',items=[item]),'A'*64,rows,tmp_path)
    assert rec['1']['after']['obstacles']==['4']
    assert 'openingMoves' not in dec['openings'] and dec['pendingDecisions']


def test_column_stations_are_true_faces():
    col=dict(handle='C',width=405,deep=391,center=[202.5,195.5])
    outline=dict(handle='C',bounds=[[0,0],[405,391]],geometry=dict(closed=True,bulges=[],
                 vertices=[[0,0],[405,0],[405,391],[0,391]]))
    plan=dict(columnReplacements=[col],dimensions=[])
    basis=dict(dimensions=[])
    column_sections(plan,basis,{'1':[outline]},[dict(floor='1',view=1)])
    assert [x['points'] for x in basis['dimensions']]==[[[0,0],[405,0]],[[0,0],[0,391]]]
    outline['geometry']['vertices'][1]=[390,0]
    with pytest.raises(ValueError):
        column_sections(plan,basis,{'1':[outline]},[dict(floor='1',view=1)])

def test_column_missing_y_is_not_width_evidence():
    from plan_component_review import column_witnesses
    cols=[dict(sourceHandle='1',center=[200,195],widthMM=400,depthMM=390)]
    model=[dict(handle='2',type='TDbColumn',columnSection='矩形',bounds=[[0,0],[400,390]]),
           dict(handle='3',type='TDbDimension2',dimensionScale=75,dimensionValues=[400],
                grips=[[0,-500],[400,-500],[0,0],[400,0],[200,-320]])]
    dims=[dict(key='column-1-0',points=[[0,0],[400,0]],baseline=[0,-500])]
    assert [t['verified'] for t in column_witnesses(cols,model,dims)]==[True,False]
    model[1]['dimensionValues']=[390]
    assert not any(t['verified'] for t in column_witnesses(cols,model,dims))


def test_storey_datums_recompute_and_require_source():
    from p0_datums import _supported
    from decimal import Decimal
    original={'A':dict(type='TDbText',geometry=dict(value='层高：3900')),
              'B':dict(type='TDbText',geometry=dict(value='层高：3600'))}
    d=dict(location='二层室内',value='3.900',basis='derived',heightRefs=['A','B'],
           floor=2,offsetMM=0,sourceSHA256='abc')
    assert _supported(d,Decimal('3.9'),{},original,'abc')
    assert not _supported(d,Decimal('3.9'),{},original,'different')
    assert not _supported(dict(d,heightRefs=['B','A']),Decimal('3.9'),{},original,'abc')
    assert not _supported(dict(d,location='阳台'),Decimal('3.9'),{},original,'abc')


def test_named_terrace_never_assumes_open_room_is_outside():
    import p0_openings as o
    def wall(a,b):
        return dict(type='TDbWall',wallStart=a,wallEnd=b,grips=[a,b],wallLeft=100,wallRight=100)
    walls=[wall([0,0],[6000,0]),wall([6000,0],[6000,4000]),wall([6000,4000],[0,4000]),
           wall([0,4000],[0,0]),wall([0,0],[0,-4000]),wall([0,-4000],[3700,-4000])]
    def uncertain(name):
        text=dict(type='AcDbText',layer='PUB_TEXT',geometry=dict(value=name,position=[2000,-2500]))
        return o._external_boundaries(walls+[text],{},check_native_joints=True)[3]
    assert uncertain('卧室')
    assert not uncertain('露台')
