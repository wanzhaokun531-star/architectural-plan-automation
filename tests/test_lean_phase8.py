"""Bed protection and section geometry without starting CAD."""
from pathlib import Path
import sys

import pytest
from shapely.geometry import LineString, box, Polygon
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from ac_placement import check_bed, check_mount
from daily_space import window_margins
from plan_equipment_placement import _bed_options


def bed():
    return dict(kind='挂', reviewedRoles={'bed': dict(role='床', bounds=[3750,510,3900,710])},
                noBlow=[list(box(3600,480,4000,740).exterior.coords)])


def wall(x, lo=0, hi=3000):
    return dict(type='TDbWall',wallStart=[x,lo],wallEnd=[x,hi],wallLeft=100,wallRight=100)


def test_bed_projection_even_when_jet_misses():
    s=bed()
    with pytest.raises(ValueError,match='机身'):
        check_bed(s,box(3650,0,4000,500),None)
    with pytest.raises(ValueError,match='接管'):
        check_bed(s,box(100,0,450,900),LineString([(450,600),(4150,600)]))
    s['reviewedRoles']['bed']['role']='床头柜'
    check_bed(s,box(3650,0,4000,500),None)


def test_opposite_full_support_and_openings():
    pair=dict(normal=[1,0],wall='R',kd='K',body=list(box(3650,0,4000,900).exterior.coords),
              hole=[4100,250]),dict(frame=list(box(4200,0,4520,900).exterior.coords))
    walls={'R':wall(4100),'L':wall(0)}
    choices=list(_bed_options([pair],bed(),dict(holes={'K':dict(diameterMM=80)}),
                              {},box(0,0,4100,3000),walls))
    assert choices[0]==pair
    c=choices[-1][0]
    body=Polygon(c['body'])
    assert c['oppositeMount']=='L' and c['hole'][1]==820
    check_mount(c,body,walls,[],1)
    with pytest.raises(ValueError):
        check_mount(c,body,walls,[LineString([(0,400),(0,1000)])],1)
    with pytest.raises(ValueError):
        check_mount(c,body,dict(walls,L=wall(0,0,800)),[],1)


def test_full_back_needs_true_continuity():
    c=dict(mountWall='a',mountContinuations=['b'],normal=[0,-1],air=[1,0],wall='south')
    body=box(100,200,450,1100)
    check_mount(c,body,{'a':wall(0,0,700),'b':wall(0,700,1600)},[],1)
    with pytest.raises(ValueError):
        check_mount(c,body,{'a':wall(0,0,700),'b':wall(0,705,1600)},[],1)


def test_unmodified_window_margins_are_not_clearances():
    assert window_margins(dict(headMM=3100,sillMM=800,landingMM=1700),3800)==dict(
        overLandingMM=-200,underLandingMM=-600)


def test_kd_avoids_own_frame_without_jamb_trial():
    from shapely.strtree import STRtree
    from plan_label_clearance import _equipment
    tree=STRtree([])
    c=dict(slot='side',kd='KD1',hole=[0,0],normal=[1,0])
    ac=dict(systems=[dict(candidates=[c])],slots=dict(side=dict(
        frame=[[205,-200],[525,-200],[525,700],[205,700]])))
    log={'pending':[]}
    _equipment({},dict(indoorAC=ac,constructionDepth={}),tree,tree,tree,log)
    assert c['leader'][0]==[0,0] and 'frameCrossMM' not in log['equipmentLabels'][0]
    assert LineString(c['leader']).disjoint(Polygon(ac['slots']['side']['frame']))
