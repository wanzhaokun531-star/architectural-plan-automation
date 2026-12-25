"""Check bounded handoff and geometric decisions without starting CAD."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import source_plan_host as host
from source_bound_draw import apply_short_dimension_avoidance
from daily_fit import fit_chains
from daily_details import automatic_jambs
from plan_grid import move_opening_stations


def test_flights_finish_only_with_columns(monkeypatch):
    monkeypatch.setenv('PLAN_DRAW_RELEASE_LOCK','fixture')
    monkeypatch.delenv('PLAN_CAPTION_BATCH_SIZE',raising=False)
    s=dict(nativeFlights=[dict(kind='TRStair',members=list('abcd'))]*2,
           columnReplacements=[{}],captions=[dict(newNumber=True)]*48)
    assert host.bounded_stair_run(s) and host.flights_last(s)
    for key in ('rootSourceSHA256','stairJobs','multiFlights','elevationTextMoves'):
        assert not host.flights_last(dict(s,**{key:True}))
    assert not host.flights_last(dict(s,columnReplacements=[]))
    assert not host.bounded_stair_run(dict(s,captions=s['captions']*2))
    monkeypatch.setenv('PLAN_CAPTION_BATCH_SIZE','21')
    assert not host.bounded_stair_run(s)


@pytest.mark.parametrize('side',['east','south','north','west'])
def test_chain_stays_on_template_side(side):
    k=side in ('east','west')
    xs=[0,810,1270,2200,2660,3500]
    pts=[[0,x] if k else [x,0] for x in xs]
    chain=dict(key='sample',role='opening',view=1,floor='f',side=side,tier=1,
               orientation='vertical' if k else 'horizontal',points=pts)
    rows,changes=apply_short_dimension_avoidance([chain])
    assert changes and not rows[0]['oppositeText'] and min(rows[0]['textNormalMM'])>0
    assert rows[0]['points']==pts and 'textNormalMM' not in chain
    pos=[(a+b)/2+v for a,b,v in zip(xs,xs[1:],rows[0]['textAlongMM'])]
    assert all(a<b for a,b in zip(pos,pos[1:]))


def test_local_chain_keeps_order_and_lock():
    c=dict(key='test',role='local',offset=-950,fromSegmentCenter=True,
           textNormalMM=[180,-350,-610],textAlongMM=[0,10,-10])
    for locked in (True,False):
        a=dict(dimensions=[dict(c,locked=locked)])
        b=deepcopy(a)
        fit_chains(a,b,{})
        assert a==b and a['dimensions'][0]['textNormalMM']==([180,-350,-610] if locked else [-350,-350,-610])


def test_project_scope_does_not_approve_type_or_vector(monkeypatch):
    door=dict(host='host',width=240,axis=0,standardMM=120,target=120,
              gaps=[100,100],ends=[[400,0],[1200,0]],exterior=True)
    rows=[dict(handle='A',type='TDbOpening',geometry=dict(type='AcDbArc',center=[1180,0]))]
    meta=dict(type='ordinary')
    def run(**req):
        return automatic_jambs({},rows,{'A':door},{'A':req},dict(openings=dict(doors={'A':meta})))
    monkeypatch.setattr('plan_components._project',lambda obj,v,m:obj)
    monkeypatch.setattr('plan_components.door_check',lambda *a,**kw:dict(host='host',obstacles=[]))
    opts=dict(applyHingeRule=True,reference='project task')
    assert not run() and not run(applyHingeRule=True) and not run(**opts,delta=[20,0])
    assert run(**opts)['A']['side']==1
    meta['protected']=True
    assert not run(**opts)
    meta.clear()
    assert not run(**opts)


def test_pair_only_follows_same_view_and_side():
    c=dict(key='pair',view=1,role='opening',side='north',points=[[x,0] for x in (0,400,1200,1500)])
    a=dict(dimensions=[c,dict(deepcopy(c),view=2,key='other'),dict(deepcopy(c),role='axes',key='axis')])
    b=deepcopy(a)
    d=dict(axis=0,view=1,ends=[[400,0],[1200,0]],finalEnds=[[380,0],[1180,0]])
    move_opening_stations(a,b,d,[0,1])
    assert a==b and [v['points'][1][0] for v in a['dimensions']]==[380,400,400]
    with pytest.raises(ValueError):
        move_opening_stations(a,b,dict(d,ends=d['finalEnds'],finalEnds=[[750,0],[1550,0]]),[0,1])
