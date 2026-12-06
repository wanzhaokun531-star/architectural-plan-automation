import unittest

from p0_openings import inventory


def wall(h, a, b, width=240):
    padding = (width/2, 0) if a[0] == b[0] else (0, width/2)
    bounds = [[min(a[i], b[i])-padding[i] for i in (0, 1)],
              [max(a[i], b[i])+padding[i] for i in (0, 1)]]
    return dict(type='TDbWall', handle=h, grips=[a,b], bounds=bounds)


def opening(h, x, y):
    return dict(type='TDbOpening', handle=h, kind='door', grips=[[x,y],[x-450,y],[x+450,y]])


def column(h, outline):
    edges = [dict(type='AcDbLine', a=a, b=b) for a, b in zip(outline, outline[1:]+outline[:1])]
    return dict(type='TDbColumn', handle=h, geometry={'children': edges})


class PhysicalWallJunctions(unittest.TestCase):
    def setUp(self):
        # Two rooms; upper room closes on its own, while the lower room joins
        # the south wall through two columns. The shared door is in wall M.
        self.walls = [wall('N',[0,5000],[6000,5000]), wall('E',[6000,5000],[6000,180]),
                      wall('W',[0,5000],[0,180]), wall('S',[0,0],[6000,0]),
                      wall('M',[0,2600],[6000,2600])]
        self.door = opening('D', 3000, 2600)
        self.outer = opening('O', 3000, 0)
        self.columns = [column(str(x), [(x-300,-120),(x+300,-120),(x+300,480),(x-300,480)])
                        for x in [0,6000]]

    def test_real_column_sections_bridge_two_180_mm_axis_gaps(self):
        found = inventory(self.walls + self.columns + [self.door, self.outer])
        self.assertEqual(found['D']['side'], 'interior')
        self.assertEqual(found['O']['side'], 'exterior')

    def test_actual_open_gaps_do_not_turn_internal_doors_into_exterior_doors(self):
        found = inventory(self.walls + [self.door, self.outer])
        self.assertEqual(found['D']['side'], 'unknown')
        self.assertEqual(found['O']['side'], 'unknown')

    def test_unproven_column_bounds_do_not_close_a_gap(self):
        cols = [dict(type='TDbColumn', handle=str(x), bounds=[[x-300,-120],[x+300,480]])
                for x in [0,6000]]
        self.assertEqual(inventory(self.walls + cols + [self.door])['D']['side'], 'unknown')

    def test_measured_wall_face_contact_closes_without_columns(self):
        walls = self.walls.copy()
        walls[1] = wall('E', [6000,5000], [6000,120])
        walls[2] = wall('W', [0,5000], [0,120])
        self.assertEqual(inventory(walls + [self.door])['D']['side'], 'interior')
        # Flip a biased wall face away: the axis is still close but the wall
        # material no longer reaches either end.
        walls[3] = dict(walls[3], bounds=[[0,-240],[6000,0]])
        self.assertEqual(inventory(walls + [self.door])['D']['side'], 'unknown')


if __name__ == '__main__':
    unittest.main()
