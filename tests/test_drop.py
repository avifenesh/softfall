"""The drop as numbers: when it moves, when it stops, when it takes clicks."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

try:
    from drop import Motion
except ImportError:  # no cairo here
    Motion = None


@unittest.skipUnless(Motion, "needs cairo")
class Rest(unittest.TestCase):
    def run_for(self, d, start, seconds):
        moves = True
        for i in range(int(seconds * 60)):
            moves = d.step(start + i / 60)
        return moves

    def test_a_change_of_place_on_the_way_lets_it_rest(self):
        d = Motion()
        d.fixed, d.home = False, (100.0, 100.0)
        d.point(900, 700, (925, 727), 1.0)
        self.assertTrue(self.run_for(d, 1.0, 0.05))
        d.fixed, d.armed, d.home = True, True, (500.0, 50.0)
        self.assertFalse(self.run_for(d, 1.1, 12))

    def test_it_takes_clicks_after_the_pointer_rests_on_it(self):
        d = Motion()
        d.fixed, d.home = False, (100.0, 100.0)
        d.point(101, 101, (126, 128), 1.0)
        self.run_for(d, 1.0, 0.2)
        self.assertFalse(d.armed)
        self.run_for(d, 1.2, 0.2)
        self.assertTrue(d.armed)
        d.point(300, 300, (325, 327), 2.0)
        self.assertFalse(d.armed)


if __name__ == "__main__":
    unittest.main()
