# -*- coding: utf-8 -*-
import unittest

import support  # noqa: F401  (sets sys.path)

from app.lut_calibrator import (
    CalibrationSession,
    LUTError,
    VolumeLUT,
    build_lut_from_measurements,
    isotonic_fit,
)

EXAMPLE = [[4, -100.0], [5, -83.0], [10, -65.0], [20, -50.0], [50, -25.0], [80, -9.0], [100, 0.0]]


class VolumeLUTTests(unittest.TestCase):
    def setUp(self):
        self.lut = VolumeLUT.from_pairs(EXAMPLE)

    def test_exact_points_round_trip(self):
        for pct, db in EXAMPLE:
            self.assertAlmostEqual(self.lut.pct_to_db(pct), db, places=2)
            self.assertAlmostEqual(self.lut.db_to_pct(db), pct, places=1)

    def test_linear_interpolation_between_points(self):
        self.assertAlmostEqual(self.lut.pct_to_db(35), -37.5, places=2)  # halfway 20..50
        self.assertAlmostEqual(self.lut.pct_to_db(7.5), -74.0, places=2)

    def test_forward_is_monotonic_over_full_range(self):
        prev = None
        for i in range(0, 1001):
            db = self.lut.pct_to_db(i / 10)
            if prev is not None:
                self.assertGreaterEqual(db, prev)
            prev = db

    def test_inverse_of_forward_is_identity_within_tolerance(self):
        for i in range(40, 1001, 7):
            pct = i / 10
            self.assertAlmostEqual(self.lut.db_to_pct(self.lut.pct_to_db(pct)), pct, delta=0.11)

    def test_clamps_out_of_range_inputs(self):
        self.assertEqual(self.lut.pct_to_db(-20), -100.0)
        self.assertEqual(self.lut.pct_to_db(250), 0.0)
        self.assertEqual(self.lut.db_to_pct(-500), 4)
        self.assertEqual(self.lut.db_to_pct(+6), 100)

    def test_rejects_unsorted_percent(self):
        with self.assertRaises(LUTError):
            VolumeLUT.from_pairs([[0, -60], [50, -20], [40, -10]])

    def test_rejects_decreasing_db(self):
        with self.assertRaises(LUTError):
            VolumeLUT.from_pairs([[0, -60], [50, -20], [100, -30]])

    def test_rejects_garbage_values(self):
        for bad in ([[0, -60]], [[0, "x"], [100, 0]], [[0, float("nan")], [100, 0]], [[-1, -60], [100, 0]],
                    [[0, -60], [100, 99]], [[0, True], [100, 0]], [[0, -10], [100, -10]]):
            with self.subTest(bad=bad), self.assertRaises(LUTError):
                VolumeLUT.from_pairs(bad)

    def test_flat_segment_inverse_returns_lowest_percent(self):
        lut = VolumeLUT.from_pairs([[0, -60], [40, -20], [60, -20], [100, 0]])
        self.assertEqual(lut.db_to_pct(-20), 40)


class CalibrationTests(unittest.TestCase):
    def test_isotonic_fit_smooths_noise(self):
        self.assertEqual(isotonic_fit([1, 3, 2, 4]), [1.0, 2.5, 2.5, 4.0])
        out = isotonic_fit([-60, -40, -45, -30, -31, 0])
        self.assertEqual(out, sorted(out))

    def test_build_from_noisy_duplicated_measurements(self):
        lut = build_lut_from_measurements([[50, -25], [0, -60], [50, -27], [100, 0], [60, -28]])
        pcts = [p for p, _ in lut.points]
        self.assertEqual(pcts, [0, 50, 60, 100])
        dbs = [d for _, d in lut.points]
        self.assertEqual(dbs, sorted(dbs))

    def test_session_walks_targets_and_builds_lut(self):
        s = CalibrationSession("left", targets=(0, 50, 100))
        self.assertEqual(s.next_target(), 0.0)
        s.capture(0, -60)
        s.capture(50, -20)
        self.assertEqual(s.progress, (2, 3))
        s.capture(100, 0)
        self.assertIsNone(s.next_target())
        self.assertEqual(s.to_lut().pct_to_db(25), -40.0)


if __name__ == "__main__":
    unittest.main()
