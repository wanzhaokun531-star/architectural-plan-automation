"""The seventh-stage checks operate on measured objects, without a CAD launch."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from daily_space import landing_section
from p0_datums import _provisional_offset, _supported, _value, digest
from plan_opening_facts import exterior_swing
from p0_openings import expected_prefix
from p0_equipment import reviewed_role, interference
from ac_placement import Option, cost_options
from shapely.geometry import box


def test_landing_uses_window_jambs_not_envelope_or_text():
    g=[[3000,0],[1000,0]]
    r=dict(bounds=[[0,-520],[4600,600]],openingWinSill=800,openingHeight=1400,
           grips=[[3000,-120],[2400,-120],[3600,-120]],parts=[dict(kind='line',a=[2400,0],b=[3600,0])])
    s=landing_section(g,0,True,r,1300)
    assert (s['overlapMM'],s['belowMM'],s['aboveMM'])==(600,500,900)
    assert landing_section(g,0,True,r,800)['contact']=='边界相接'
    assert not landing_section(g,0,True,r,2220)
    assert not landing_section([[2100,0],[500,0]],0,True,r,1300)


def test_named_offset_cannot_authorize_design_or_change_location(tmp_path):
    record=tmp_path/'trial.json'
    item=dict(location='二层北露台',point=[20,50],floor=2,value='3.350',offsetMM=-50,heightRefs=['A','B'])
    quote='二层北露台暂降50mm'
    record.write_text(json.dumps(dict(quote=quote,items=[item],scope='核对稿',sourceSHA256='SRC',
                                     format='point-offset-v1')),encoding='utf-8')
    item.update(sourceSHA256='SRC',recordFile=str(record),recordSHA256=digest(record),quote=quote,basis='provisional-offset')
    sources={h:dict(type='TDbText',geometry=dict(value='层高：3400')) for h in 'AB'}
    assert _supported(item,_value(item['value']),{},sources,'SRC')
    assert not _provisional_offset(dict(item,point=[21,50]),'SRC')
    assert not _provisional_offset(dict(item,offsetMM=-500),'SRC')
    assert not _provisional_offset(item,'elsewhere')
    assert not _supported(dict(item,basis='user-confirmed',finishSchedule=True),_value(item['value']),{},sources,'SRC')
    sources['A']['geometry']['value']='层高：3300'
    assert not _supported(item,_value(item['value']),{},sources,'SRC')


def test_outer_swing_is_not_a_security_rating():
    evidence=dict(kind='door',side='exterior',exteriorNormal=[1,0])
    swing=dict(hingePoints=[[0,0]],normal=[-1,0])
    assert exterior_swing(evidence,swing)=='单扇内开'
    assert exterior_swing(evidence,dict(swing,normal=[1,0]))=='单扇外开'
    assert not exterior_swing(evidence,dict(swing,normal=[0,1]))
    assert not expected_prefix('door','exterior','ordinary')


def test_group_name_alone_does_not_prove_height():
    proof=dict(handles=['A','B'],floor='2',block='PLAN_TABLE_A',bounds=[0,0,410,430],role='床头柜')
    system=dict(reviewedRoles={'PLAN_TABLE_A':proof})
    r=dict(handle='C',blockName='PLAN_TABLE_A',layer='A-家具',bounds=[[0,0],[410,430]])
    assert reviewed_role(r,system,2)==proof
    assert not reviewed_role(r,system,3)
    assert not reviewed_role(dict(r,bounds=[[1,0],[411,430]]),system,2)
    assert not reviewed_role(dict(r,layer='A-洁具、厨具'),system,2)
    body=box(0,0,900,350)
    assert interference(body,[(body,dict(handle='C',heightClass='tall'))])[0]
    assert interference(body,[(body,dict(handle='C',heightClass='unknown'))])[1]==['C']


def test_wall_priority_then_avoid_furniture():
    def option(slot,wall,rear,area,unknown=()):
        return Option(0,'1',dict(wall=wall,slot=slot),None,None,None,2,rear,300,
                      dict(occupiedMM2=area,unknownFurniture=unknown))
    group=[option('A','w',800,12),option('B','w',650,4),option('C','q',300,0),
           option('D','w',810,0,['U'])]
    assert [s.slot for s in cost_options(group)]==['B','A','C','D']


def test_pinned_trial_keeps_marker_and_moves_labels_as_one_zone(monkeypatch):
    import plan_label_clearance as labels
    from shapely import STRtree
    monkeypatch.setattr(labels,'_scene',lambda *_:STRtree([]))
    # A narrow deck with a clear condenser but the room title on the fixed marker.
    marker=dict(floor=5,basis='provisional-offset',point=[1710,355],offsetMM=-70)
    room=dict(h='AA',center=[2370,1030],name='生活阳台')
    zone=dict(floor=5,bounds=[[0,0],[5040,1440]],arrowStart=[3410,930],arrowEnd=[4110,930])
    plan=dict(datums=[marker],rooms=[room])
    basis=dict(constructionDepth=dict(drainageZones=[zone]))
    report=dict(pending=[])
    labels._clear_datums(plan,basis,[],[],[],report)
    assert not report['pending'] and report['datumMoves'][0]['room']=='AA'
    assert marker['point']==[1710,355] and marker['offsetMM']==-70
    assert room['center']!=[2370,1030]
    assert zone['arrowEnd'][0]-zone['arrowStart'][0]==700
    assert zone['arrowStart'][1]==zone['arrowEnd'][1]
    room.update(center=[2370,1030],locked=True)
    labels._clear_datums(plan,basis,[],[],[],report)
    assert report['pending'] and room['center']==[2370,1030]
