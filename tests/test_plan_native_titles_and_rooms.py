"""Ninth batch. Source geometry, explicit space use and owned quit telemetry."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/architectural-plan-automation/native"))
from plan_source_graphics import _bind_title
from p0_openings import inventory
from plan_opening_facts import _interior_number
from test_plan_opening_facts import wall


class CurrentSheetTests(unittest.TestCase):
    def test_frame_title_needs_unique_matching_area(self):
        sheet = dict(layout='一层',areaTexts=['本层建筑面积 40.00㎡'],titleAt=[50,60],
                     mirrorToModelSpace=True,modelOrigin=[0,0])
        title = dict(handle='D1',layer='DIM_SYMB')
        area = dict(handle='D2',geometry=dict(value='本层建筑面积：40.00㎡'))
        report = {}
        self.assertFalse(_bind_title(sheet,title,[area,dict(area,handle='D3')],set(),report))
        self.assertNotIn('titleSourceHandle',sheet)
        self.assertTrue(_bind_title(sheet,title,[area],set(),report))
        self.assertEqual((sheet['titleSourceHandle'],sheet['areaSourceHandle']),('D1','D2'))
        self.assertEqual(sheet['titleModelUnitsPerPaperMM'],100)

    def test_room_decision_resolves_shared_wall_only(self):
        cell = [wall('S',[0,0],[8000,0]),wall('N',[0,4000],[8000,4000]),
                wall('W',[0,0],[0,4000]),wall('E',[8000,0],[8000,4000]),
                wall('C',[4000,0],[4000,4000])]
        name = dict(type='AcDbText',handle='B',layer='A-房间名称',
                    geometry=dict(position=[2500,1200],value='景观'))
        window = dict(type='TDbOpening',handle='1',openingKind='窗',
                      sourceListDimensions=dict(openingWidth=1200,openingHeight=1800),
                      grips=[[4000,1600],[4000,1000],[4000,2200]])
        outer = dict(window,handle='2',grips=[[1600,0],[1000,0],[2200,0]])
        rows = [*cell,name,window,outer]
        self.assertEqual(inventory(rows)['1']['side'],'unknown')
        decision = dict(floor='1',basis='user-confirmed',name='景观',source='本单室内景观')
        verified = inventory(rows,dict(interiorSpaces={'B':decision}))
        self.assertEqual(verified['1']['side'],'interior')
        self.assertEqual(verified['1']['spaceNormal'],[-1,0])
        self.assertEqual(verified['2']['side'],'exterior')
        self.assertEqual(_interior_number(window,verified['1'],{}),'C1218')
        self.assertIsNone(_interior_number(outer,verified['2'],{}))

    @unittest.skipUnless(sys.platform=='win32','Windows native host')
    def test_window_handoff(self):
        from source_plan_host import _restored_frame
        owned = dict(nonce='n',session='dir',processId=7,desktopName='worker')
        frame = dict(Visible=True,ClassName='AfxMDIFrame140u',Title='CAD - [work.dwg]',
                     Hwnd=91,Pid=7,EnumerationDesktop='worker')
        heartbeat = dict(owned,contract='stage1.isolated-host-heartbeat.v1',
                         workerExited=False,latestWindows=[frame])
        self.assertIsNone(_restored_frame(heartbeat,owned))
        frame['Title']='CAD - [Drawing1.dwg]'
        self.assertEqual(_restored_frame(heartbeat,owned)[0],91)
        self.assertIsNone(_restored_frame(dict(heartbeat,nonce='other'),owned))
        heartbeat['latestWindows'].append(dict(frame,ClassName='#32770'))
        self.assertIsNone(_restored_frame(heartbeat,owned))


if __name__=='__main__':
    unittest.main()
