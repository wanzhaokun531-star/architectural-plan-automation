"""Lean phase four. Synthetic rooms, markers and viewport protections only."""
from pathlib import Path
from copy import deepcopy
import sys
import pytest
from shapely import STRtree
from shapely.geometry import box,LineString
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_label_clearance import _numbered, _note_index, _direction_marks, finish_clearance


@pytest.mark.parametrize('label',('书房','设备平台','厨房(长)','房间(1)'))
def test_text_stays_put_without_ink(label):
    room=dict(name=label,center=[5.,9.])
    before=deepcopy(room)
    _numbered(room,STRtree([]))
    assert room==before


def test_numbered_room_only_moves_when_clear():
    room=dict(name='库房(3)',center=[0,0])
    _numbered(room,STRtree([box(-5000,-5000,5000,5000)]))
    assert room==dict(name='库房(3)',center=[0,0])
    _numbered(room,STRtree([box(445,-200,660,200)]))
    assert room['name']=='库房(3)' and room['center'][0]<0 and 'indexAt' not in room


def test_single_direction_is_not_a_free_branch():
    plan=dict(layers=[dict(h='A',layer='DIM_SYMB')],captions=[])
    rows={'A':dict(type='AcDbLine',geometry=dict(type='AcDbLine',a=[0,0],b=[2500,0]))}
    _direction_marks(plan,rows,STRtree([]),{})
    assert 'referenceGroupMoves' not in plan


@pytest.mark.parametrize('blocked',('no-view','not-identified','shared','hidden','in-use','ok'))
def test_index_is_bounded_and_source_linked(blocked):
    view=dict(width=95,height=210,center=[-21000,0])
    panel=dict(name='L',center=[0,0],width=250,height=230,
               sourceNoteViews=[view] if blocked!='no-view' else [])
    plan=dict(panels=[panel])
    frozen={'originalNotes':[dict(handle='X')] if blocked=='shared' else [],'labels':[]}
    source=dict(type='AcDbMText',layer='PUB_TEXT',handle='X',bounds=[[0,-60],[250,0]],
                geometry=dict(value='设备暂定' if blocked=='not-identified' else '冰箱',
                              position=[200,-100],height=95,visibleForPlot=blocked!='hidden'))
    if blocked=='in-use':plan['rooms']=[dict(h='X')]
    report={'pending':[]}
    _note_index(plan,dict(dailyDetails=frozen),{'X':source},STRtree([]),report)
    if blocked!='ok':
        assert not frozen['labels'] and 'nativeLabels' not in plan
        return
    assert frozen['labels']==plan['nativeLabels']
    assert [t['name'] for t in frozen['labels']if t.get('h')=='X']==['冰箱']
    assert sum(t['name']==report['noteIndex'][0]['code'] for t in frozen['labels'])==2
    assert source['geometry']['value']=='冰箱'


def test_no_moving_locked_source_or_tag_without_clearance():
    job=dict(h='S',name='衣帽间(3)',center=[0,0],locked=True)
    plan=dict(rooms=[job],panels=[{}],captions=[])
    rows=[dict(handle='S',type='AcDbText',geometry=dict(value=job['name'])),
          dict(handle='C',type='TDbColumn',bounds=[[500,0],[950,120]])]
    basis=dict(dailyDetails={},constructionDepth={})
    finish_clearance(plan,basis,rows,dict(pending=[]))
    assert job['center']==[0,0] and 'indexAt' not in job


@pytest.mark.parametrize('bad',['none','wrong','mixed','missing','ungrouped','moved','duplicate'])
def test_native_room_runs_require_one_matching_group(bad):
    from rule_events import _room_readback
    def item(x,*runs):
        return dict(type='TDbText',layer='A-房间名称',bounds=[[x-5,-5],[x+5,5]],textGroups=['A'],
                    parts=[dict(kind='text',style='FY_HZ',height=400,width=.7,value=v) for v in runs])
    model={'1':item(0,'主','卧'),'2':item(500,'(2)')}
    assert _room_readback(model,'主 卧',[0,0])==(['1'],['主 卧'])
    assert _room_readback(model,'主卧',[0,0])==(['1'],['主卧'])
    if bad=='wrong':model['2']=item(500,'(1)')
    if bad=='mixed':model['1']['parts'][1]['width']=1
    if bad=='missing':model.pop('2')
    if bad=='ungrouped':model['2']['textGroups']=['B']
    if bad=='moved':model['2']=item(505,'(2)')
    if bad=='duplicate':model['3']=item(500,'(2)')
    result=_room_readback(model,'主卧(2)',[0,0],[500,0])
    assert result==((['1','2'],['主卧(2)']) if bad=='none' else ([],[]))


@pytest.mark.parametrize('case',['ok','locked','source','level','duplicate','other','value'])
def test_moved_datum_requires_same_unlocked_derivation(case):
    from plan_label_clearance import sync_datum_positions
    d=dict(floor=1,point=[20,10],basis='derived',value='1.250',location='平台')
    if case=='locked':d['locked']=True
    if case=='source':d['sourceHandle']='22'
    if case=='other':d['basis']='user-confirmed'
    old=dict(d,point=[0,10])
    if case=='level':old['floor']=0
    if case=='value':old['value']='1.300'
    rows=[old,dict(old)] if case=='duplicate' else [old]
    expected=deepcopy(rows)
    if case=='ok':expected[0]['point']=[20,10]
    sync_datum_positions(dict(datums=[d]),dict(datums=rows),[dict(before=[0,10],after=[20,10],floor=1)])
    assert rows==expected


@pytest.mark.parametrize('gap,ok',[(None,False),([400,50,1000,150],False),([-600,-300,600,300],True),
                                   ([-600,-300,591,300],False),([-600,-290,600,300],False)])
def test_hatch_loop_count_does_not_prove_a_label_fits(gap,ok):
    from daily_details import _text_island_ok
    obj=dict(visibleForPlot=True,loopCount=2,hatchStyle='Normal')
    if gap:obj['textIsland']=gap
    name=dict(type='TDbText',layer='A-房间名称',bounds=[[-500,-200],[500,200]])
    assert _text_island_ok(obj,[name],[0,0])==ok
