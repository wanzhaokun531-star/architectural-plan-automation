from copy import deepcopy
import pytest
from test_daily_details import daily
from daily_fit import fit_chains, screen_projection, symmetric_offsets, check_flight


def test_symmetric_stems():
    assert symmetric_offsets([8300,8610,12560],800)=={8300:-400,8610:400,12560:0}
    assert symmetric_offsets([420,1540],800)=={420:0,1540:0}
    with pytest.raises(ValueError):
        symmetric_offsets([420,670,890],800)


def test_text_and_real_witness():
    c=dict(key='1-south-t1',tier=1,floor=1,side='south',
           points=[[x,0] for x in [0,740,1240,1440,2440,2640,3140]])
    plan=dict(dimensions=[c])
    basis=deepcopy(plan)
    orig=deepcopy(c['points'])
    report={}
    fit_chains(plan,basis,report)
    # A 500 bay cannot contain a 504 digit run. Do not flip the crowded pair.
    assert report['pending'] and c['points']==orig and plan==basis
    assert not c.get('oppositeText') and 'textNormalMM' not in c
    # With sufficient adjacent space each pair can be staggered on the same side.
    orig=[[x,0] for x in [0,740,1240,1440,2940,3140,3640]]
    c['points']=deepcopy(orig)
    basis=deepcopy(plan)
    fit_chains(plan,basis,{})
    assert c['points']==orig and plan==basis
    assert min(c['textNormalMM'])>0 and not c['oppositeText']
    assert all(c['textAlongMM'][j]==0 for j in (0,3))
    for i in [1,4]:
        centers=[(orig[j][0]+orig[j+1][0])/2+c['textAlongMM'][j] for j in (i,i+1)]
        assert centers[1]-centers[0]>610
    previous=deepcopy(plan)
    fit_chains(plan,basis,{})
    assert previous==plan


def test_remove_only_nonserving():
    chains={side:dict(key=side,points=[[x,0] for x in [0,4070,4280,8180,8490,12560]])
            for side in ['south','north','east','west']}
    for s in ['east','west']:
        chains[s]['points']=[[0,0],[0,13000]]
    f=dict(env=[0,0,12560,13000],chains=chains,rows=[],walls=[
        dict(handle=str(x),wallStart=[x,y],wallEnd=[x,13000])
        for x,y in [(4070,8000),(4280,0),(8180,0),(8490,0)]])
    plan=dict(dimensions=list(chains.values()))
    basis=deepcopy(plan)
    screen_projection(plan,basis,[f],{})
    assert plan==basis
    assert [x for x,y in chains['south']['points']]==[0,4280,8180,8490,12560]
    assert len(chains['north']['points'])==6


def test_envelope():
    job=dict(bounds=[[240,5880],[4070,11460]],key='S',origin=[240,11460],
             envelope=dict(clearApproach=1200,sidePassage=1200,minimumFlight=1200,odd=True),
             first=11,second=13,width=1200,landing=1200,well=2500,riser=150,going=260)
    fit=check_flight(job)
    assert fit['bottomMM']==1260 and fit['sideMM']==1330
    for bad in [dict(width=1300,well=2700,landing=1300),dict(first=14),dict(second=15),
                dict(envelope=dict(job['envelope'],belowTop=2300,reservedDepth=200))]:
        with pytest.raises(ValueError):
            check_flight(dict(job,**bad))

def test_parallel_stagger():
    dims=[dict(key='A',tier=1,floor=1,side='south',offset=-2600,
               points=[[x,0] for x in [0,740,1240,1440,2440,2640,3140,4280]]),
          dict(key='B',tier=2,floor=1,side='south',offset=-3400,points=[[0,0],[4280,0]])]
    plan=dict(dimensions=dims)
    basis=deepcopy(plan)
    report={}
    fit_chains(plan,basis,report)
    assert plan==basis and report['pending']==['A 同侧净空不足 4']
    assert not any(d.get('oppositeText') for d in dims)
    assert 'textNormalMM' not in dims[1]  # adjacent value stays at its default


def test_approved_text_requires_reopened_geometry():
    from test_plan_recurrence import guard
    basis=dict(dimensions=[dict(points=[[0,0],[500,0]],baseline=[0,-2600],
            orientation='horizontal',fromSegmentCenter=True,textAlongMM=[100],textNormalMM=[-450])])
    row=dict(grips=[[0,-2600],[500,-2600],[0,0],[500,0]],dimensionSegments=[dict(textPosition=[350,-3050])])
    assert guard.frozen_label_positions(row,basis)
    row['dimensionSegments'][0]['textPosition'][0]+=15
    assert not guard.frozen_label_positions(row,basis)

@pytest.mark.parametrize('side', ['west','east','north','south'])
def test_true_axis_fold(side):
    from plan_placement import folded_station
    from math import sqrt
    sign=1 if side in ('north','east') else -1
    def p(x,y):
        return [x,y*sign] if side in ('north','south') else [y*sign,x]
    center=p(400,3600)
    elbow=p(0,3200)
    anchor=p(0,0)
    circle=dict(center=center,radius=400)
    edge=p(400-400/sqrt(2),3600-400/sqrt(2))
    row=dict(type='TDbAxisLabelSet',layer='A-AXIS',grips=[anchor,center,elbow],handle='T',
             parts=[dict(kind='line',layer='A-AXIS',visibleForPlot=True,a=a,b=b)
                    for a,b in [(anchor,elbow),(edge,elbow)]])
    lines=[dict(type='AcDbLine',layer='A-DOTE',visibleForPlot=True,handle='X',vertices=[anchor,p(0,-1000)])]
    assert folded_station(row,circle,side,lines)==dict(station=0,axis='X',tail='T',nativeGrip=True)
    assert not folded_station(row,circle,side,[])
    row['parts'][1]['visibleForPlot']=False
    assert not folded_station(row,circle,side,lines)


def test_hidden_station_is_a_real_witness():
    dims=[dict(key='A',tier=1,floor=1,side='east',offset=-2600,points=[[0,5110],[0,6010]]),
          dict(key='B',tier=2,floor=1,side='east',offset=-3400,points=[[0,4880],[0,5780],[0,7220]])]
    plan=dict(dimensions=dims)
    basis=deepcopy(plan)
    fit_chains(plan,basis,{})
    assert dims[0]['textAlongMM'][0]<-40
    assert plan==basis
