"""Continuous floor intake, measured joints and offset geometry. No project data."""
from pathlib import Path
import sys
import pytest
from decimal import Decimal
from shapely.geometry import box
from shapely import STRtree
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import daily_quality as dq
from p1_rooms import _source_anchor
from p0_datums import _supported
import plan_label_clearance as lc
import source_plan_host as sh


def test_mtext_grip_outside():
    t=dict(type='AcDbMText',geometry=dict(value='主 卫'),grips=[[-10,40]],bounds=[[-10,20],[210,40]])
    assert _source_anchor(t)[2]==(100,30)
    assert _source_anchor(dict(t,visibleForPlot=False)) is None
    r=dict(type='AcDbMText',parts=[dict(kind='text',value='主卫',bounds=t['bounds'])])
    assert _source_anchor(r)[2]==(100,30)


def wall(h,a,b):
    return dict(handle=h,type='TDbWall',wallStart=a,wallEnd=b,wallLeft=100,wallRight=100)


@pytest.mark.parametrize('gap,other,register,expected',[(2,0,True,1),(7,0,True,0),(2,2,True,0),(0,0,False,0)])
def test_confirmed_corner(gap,other,register,expected):
    col=dict(handle='P',type='AcDbPolyline',closed=True,vertices=[[0,0],[500,0],[500,500],[0,500]])
    a=wall('a',[-2000,200],[-gap,200])
    b=wall('b',[200,500+other],[200,2000])
    cfg=dict(columns=[dict(sourceHandle='P',disposition='convert_to_native',center=[250,250],width=500,deep=500)])
    assert len(list(dq._column_returns([a,b,col],{'a':'A','b':'A'},cfg if register else {})))==expected
    assert not list(dq._column_returns([a,b,col],{'a':'A','b':'B'},cfg))


def test_basement_uses_own_rise():
    item=dict(floor=-2,basis='derived',location='地下室内',offsetMM=0,heightRefs=['a','b'],sourceSHA256='s',value='-5.900')
    labels={h:dict(type='TDbText',floor=f,geometry=dict(value='层高：'+str(n))) for h,f,n in [('a',-1,3000),('b',-2,2900)]}
    assert _supported(item,Decimal('-5.900'),{},labels,'s')
    for refs in (['a'],['a','a'],['b','a']):
        assert not _supported(dict(item,heightRefs=refs),Decimal('-5.900'),{},labels,'s')


@pytest.mark.parametrize('locked',[False,True])
def test_compact_balcony(monkeypatch,locked):
    extent=[[0,0],[5040,1440]]
    area=dict(bounds=extent,floor=1,arrowStart=[3410,930],arrowEnd=[4110,930])
    room=dict(h='h',name='生活阳台',center=[2370,1030],locked=locked)
    mark=dict(basis='derived',floor=1,point=[495,150],offsetMM=-50)
    frame=box(120,957,1020,1277)
    barriers=[frame,box(0,0,120,1440),box(0,0,5040,120),box(4320,0,5040,1440),box(0,1320,5040,1440)]
    monkeypatch.setattr(lc,'_scene',lambda *args:STRtree(barriers))
    basis=dict(constructionDepth=dict(drainageZones=[area]),indoorAC=dict(slots=dict(a=dict(frame=list(frame.exterior.coords)[:4]))))
    report=dict(pending=[])
    lc._clear_datums(dict(rooms=[room],datums=[mark]),basis,[],[],[],report)
    assert bool(report['pending'])==locked
    if locked:
        assert mark['point']==[495,150]
    else:
        x,y=mark['point']
        assert frame.distance(box(x-310,y,x+1260,y+725))>=155
        assert area['arrowEnd'][0]-area['arrowStart'][0]==700 and area['arrowStart'][1]==area['arrowEnd'][1]


def test_host_handoff_uses_only_default_batches(monkeypatch):
    import generation_tail
    monkeypatch.setenv('PLAN_DRAW_RELEASE_LOCK','example')
    monkeypatch.delenv('PLAN_CAPTION_BATCH_SIZE',raising=False)
    seen=[]
    close=lambda:seen.append('closed')
    monkeypatch.setattr(generation_tail,'after_stairs',lambda *args:args[-1])
    spec=dict(nativeFlights=[dict(kind='TRStair')]*2,captions=[dict(newNumber='M')]*(sh.CAPTION_SINGLE_LIMIT+1))
    head=(object(),close)
    call=lambda:sh.run_generation_sequence(None,None,None,None,spec,lambda _:seen.append('isolated'),packed_head=head)
    assert call()==head and not seen
    monkeypatch.setenv('PLAN_CAPTION_BATCH_SIZE','20')
    call()
    assert seen==['closed','isolated']


def test_native_room_source_reserved_once():
    from p1_room_writer import _normalize_labels
    room=dict(id='r',floor='1',center=[500,500],polygon=[[0,0],[1000,0],[1000,1000],[0,1000]],
              sourceLabels=['A0'],sourceLabelDetails=[dict(handle='A0',point=[180,500],name='次卫')])
    t=dict(h='A0',name='次卫',center=[600,500],targetLayer='A-房间名称',floor=1)
    assert not _normalize_labels(dict(nativeLabels=[t]),[room])['rooms']
    assert not _normalize_labels(dict(nativeLabels=[t],rooms=[t]),[room])['rooms']
    for bad in ([t,t],[dict(t,center=[1200,1200])]):
        with pytest.raises(ValueError):_normalize_labels(dict(nativeLabels=bad),[room])


def test_grouped_ordinal_keeps_clear_of_shower_and_hole():
    from shapely.geometry import Point, LineString
    # A narrow bay with a short horizontal fixture arm and an exhaust hole.
    blocks=[box(-950,-450,-850,525),box(750,-450,850,525),box(-850,510,750,610),
            box(-850,-410,750,-280),Point(-50,-405).buffer(210),
            LineString([(-682,125),(-526,125)]),LineString([(-732,65),(-654,-84)]),
            LineString([(-729,185),(-646,328)])]
    job=dict(name='卫生间(1)',center=[0,0])
    lc._numbered(job,STRtree(blocks))
    assert job['center'][1]==job['indexAt'][1]==125
    assert 650<job['indexAt'][0]-job['center'][0]<700
    blocked=dict(name=job['name'],center=[0,0])
    lc._numbered(blocked,STRtree(blocks+[box(-2000,-2000,2000,2000)]))
    assert 'indexAt' not in blocked
