"""Paper-only guard for clipped, non-plot project labels."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

from shapely.geometry import LineString
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
from plan_depth_titles import clipped_project_frames


class ProjectFrameAudit(unittest.TestCase):
    def setUp(self):
        self.sheet = {'layout':'test','titleblockAttributes':{'工程名称':'山林住宅'}}
        self.spec = {'titleAndArea':{'sheets':[self.sheet]}}
        self.view = dict(handle='VP', paper=[50,50], centre=[50,50], target=[0,0],
                         width=80, height=80, twist=0, scale=1, frozenLayers=[])
        self.frame = dict(handle='A',type='AcDbPolyline',closed=True,visibleForPlot=True,
                          layer='old border',vertices=[[4,85],[24,85],[24,95],[4,95]])
        self.name = dict(handle='B',type='AcDbText',layer='项目名称_不打印',visibleForPlot=False,
                         bounds=[[7,88],[14,92]],parts=[dict(kind='text',value='山林')])
        self.line = SimpleNamespace(layer='old border',stroke=True,
                                    shape=LineString([(10,15),(24,15),(24,10)]))
        self.visible = True

    def scan(self):
        ink=SimpleNamespace(near=lambda *args:[self.line])
        visible=SimpleNamespace(visible=lambda *args:self.visible)
        return clipped_project_frames([self.frame,self.name],self.spec,'test',[self.view],100,ink,visible)

    def test_clipped_visible_and_matching(self):
        finding,=self.scan()
        self.assertEqual(finding['objects'],['A'])
        self.assertEqual(finding['nameHandle'],'B')

    def test_unrelated_rectangle(self):
        self.name['layer']='普通文字'
        self.assertFalse(self.scan())
        self.name['layer']='项目名称'
        self.name['parts'][0]['value']='另一个项目'
        self.assertFalse(self.scan())

    def test_no_exposed_ink(self):
        self.visible=False
        self.assertFalse(self.scan())
        self.visible=True
        self.line.layer='other'
        self.assertFalse(self.scan())

    def test_ordinary_or_frozen_view(self):
        self.view['frozenLayers']=['old border']
        self.assertFalse(self.scan())
        self.view.update(frozenLayers=[],width=100,height=100)
        self.assertFalse(self.scan())

    def test_trimmed_or_unmatched(self):
        self.view['height']=66
        self.assertFalse(self.scan())
        self.view['height']=80
        self.line.shape=LineString([(10,15),(20,15)])
        self.assertFalse(self.scan())
