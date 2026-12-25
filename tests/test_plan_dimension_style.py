"""Focus on the difference between native dimension and SHX text styles."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/architectural-plan-automation/native"))
from plan_drawing_scope import dimension_style_error


def sample(name, layer_role, scale=100, fixed=0):
    basis = dict(role=layer_role, scale=scale, key=layer_role, points=[[0, 0], [800, 0], [2000, 0]])
    if fixed:
        basis["fixedExtLen"] = fixed
    else:
        basis["visibleExtensionStartMM"] = 1800
    style = dict(name=name + "&&" + str(scale), handle="4B", dimscale=1, textHeight=2.8*scale,
                 arrowSize=scale, arrow="9", extensionTail=2.5*scale, extensionStart=1800,
                 fixedOn=bool(fixed), fixedLength=fixed, gap=scale, lineExtension=1.5*scale,
                 measurementFactor=1, textMove=2, decimals=0, units=2, textAbove=1,
                 textColor=7, lineColor=0, witnessColor=0)
    row = dict(dimensionRootStyle=name, dimensionRootHandle="4A", dimensionScale=scale,
               dimensionSegments=[dict(dimensionStyle=style.copy(), textStyle="_TCH_DIM", textWidthFactor=.7)
                                  for _ in range(2)])
    return row, basis


class DimensionStyleTests(unittest.TestCase):
    def test_three_tiers_and_independent_steps(self):
        groups = {}
        for role in ("opening", "axes", "total"):
            self.assertIsNone(dimension_style_error(*sample("PLAN", role), groups))
        self.assertIsNone(dimension_style_error(*sample("LOCAL", "local", 75, 500), groups))
        self.assertEqual(len(groups), 2)

    def test_same_text_does_not_hide_separate_dimension_styles(self):
        groups = {}
        self.assertIsNone(dimension_style_error(*sample("_TCH_ARCH_WITNESS_1D58", "opening"), groups))
        self.assertIn("不一致", dimension_style_error(*sample("_TCH_ARCH_WITNESS_1D59", "axes"), groups))

    def test_read_actual_child_and_each_segment(self):
        for field, wrong in [("name", "PLAN&&75"), ("extensionStart", 300), ("arrowSize", 75),
                             ("handle", "4C"), ("measurementFactor", .5)]:
            row, basis = sample("PLAN", "total")
            row["dimensionSegments"][1]["dimensionStyle"][field] = wrong
            self.assertIsNotNone(dimension_style_error(row, basis, {}), field)


if __name__ == "__main__":
    unittest.main()
