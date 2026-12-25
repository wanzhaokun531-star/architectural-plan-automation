"""One ordinary single-sheet drawing. No previous plan, CAD or machine setup."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation'
sys.path.insert(0, str(ROOT / 'native'))
from plan_source_graphics import derive, validate_panels


def test_derive_sheet_from_current_floor_and_match_template():
    sheet = dict(layout='首层平面图', drawingTitle='首层平面图', drawingScale='1:100',
                 paperSize='A2', bottomStripBox=[18, 8.5, 523.5, 51], titleAt=[24, 72])
    basis = dict(axes=[], layers=[], constructionDepth=dict(titleAndArea=dict(sheets=[sheet])))
    cfg = dict(floor='1', bounds=[[-2000, -2000], [18000, 12000]])
    boundary = [[0, 0], [12000, 0], [12000, 9000], [0, 9000]]
    ends = [(0, 1), (1, 2), (3, 2), (0, 3)]
    rows = [dict(type='TDbWall', handle=str(i+1), layer='WALL',
                 wallStart=boundary[a], wallEnd=boundary[b])
            for i, (a,b) in enumerate(ends)]
    rows.extend([
        dict(type='AcDbText', layer='A-房间名称', handle='A', bounds=[[13000, 2000], [13600, 2400]],
             geometry=dict(position=[13000, 2000, 0], value='露台')),
        dict(type='TDbSymbElevation', layer='DIM_ELEV', handle='B'),
    ])
    dims = [dict(floor='1', side=side, tier=2, points=[boundary[a], boundary[b]])
            for side, (a,b) in zip(('south','east','north','west'), ends)]
    plan = dict(sourceSHA256='1'*64, project='单层住宅', dimensions=dims,
                layerSpecs=[dict(name='A-WALL')], rooms=[], layers=[], retire=[],
                frames=[], axes=[], lines=[], panels=[], pageDetails=[])
    report = derive(plan, basis, {}, rows, [cfg], {'1': rows}, [1], False)
    assert [p['name'] for p in plan['panels']] == basis['layouts'] == ['首层平面图']
    assert len(plan['frames']) == 4 and len(plan['lines']) == 4
    assert len(plan['axes']) == len(basis['axes']) == 8
    assert all(r['donor'] for r in plan['axes'])
    assert plan['rooms'] == [dict(h='A', name='露台', center=[13000, 2000], floor=1)]
    assert report['sourceElevations'] == ['B'] and not plan['retire']
    view = report['views'][0]
    model, content = view['modelViewport'], view['contentBounds']
    assert all(model[i] <= content[i] < content[i+2] <= model[i+2] for i in (0,1))
    assert view['paperViewport'][1] > sheet['bottomStripBox'][3]
    validate_panels(plan, basis)
    # A project-supplied panel is authoritative and must not cause a second generation.
    assert derive(plan, basis, {}, rows, [cfg], {'1': rows}, [1], False) is None
    assert len(plan['panels']) == 1


if __name__ == '__main__':
    test_derive_sheet_from_current_floor_and_match_template()
    print('PASS current floor to printable sheet')
