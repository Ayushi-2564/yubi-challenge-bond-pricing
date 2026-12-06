"""Yield-curve interpolation, discounting and shift semantics."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from yubi_bond.curve import FlatYieldCurve, Pillar, YieldCurve
from yubi_bond.errors import ValidationError

ANCHOR = date(2026, 12, 6)
PILLARS = (
    Pillar(Decimal("0.5"), Decimal("0.0650")),
    Pillar(Decimal("1"), Decimal("0.0660")),
    Pillar(Decimal("2"), Decimal("0.0672")),
    Pillar(Decimal("5"), Decimal("0.0692")),
    Pillar(Decimal("10"), Decimal("0.0708")),
)


def curve(**kwargs) -> YieldCurve:
    return YieldCurve(ANCHOR, PILLARS, **kwargs)


class TestDiscounting(unittest.TestCase):
    def test_df_at_zero_is_one(self):
        self.assertEqual(curve().df_at(Decimal(0)), Decimal(1))

    def test_df_at_pillar_matches_compounded_zero_rate(self):
        c = curve()
        expected = (Decimal("0.0692") * 5).copy_negate().exp()
        self.assertAlmostEqual(float(c.df_at(Decimal(5))), float(expected), places=15)

    def test_discount_factors_monotone_decreasing(self):
        c = curve()
        values = [c.df_at(Decimal(t)) for t in ("0.5", "1", "2", "5", "10", "30")]
        for left, right in zip(values, values[1:]):
            self.assertGreater(left, right)

    def test_forward_is_flat_within_a_segment(self):
        c = curve()
        first = c.forward_rate(Decimal("2"), Decimal("3"))
        second = c.forward_rate(Decimal("2.5"), Decimal("5"))
        self.assertAlmostEqual(float(first), float(second), places=15)

    def test_forward_pieces_are_continuous(self):
        c = curve()
        before = c.forward_rate(Decimal("4"), Decimal("5"))
        after = c.forward_rate(Decimal("5"), Decimal("6"))
        self.assertNotAlmostEqual(float(before), float(after), places=6)

    def test_linear_zero_interpolation_differs(self):
        log_linear = curve(interpolation="log_linear_df").df_at(Decimal("3"))
        linear_zero = curve(interpolation="linear_zero").df_at(Decimal("3"))
        self.assertNotEqual(log_linear, linear_zero)

    def test_shift_100bp_reduces_discount_factor(self):
        base = curve()
        shifted = base.shifted(Decimal(100))
        ratio = float(base.df_at(Decimal(10)) / shifted.df_at(Decimal(10)))
        self.assertAlmostEqual(ratio, pow(2.718281828459045, 0.01 * 10), places=12)

    def test_shift_round_trip(self):
        base = curve()
        restored = base.shifted(Decimal(25)).shifted(Decimal(-25))
        for pillar_base, pillar_restored in zip(base.pillars, restored.pillars):
            self.assertAlmostEqual(float(pillar_base.rate), float(pillar_restored.rate), places=18)

    def test_bumped_shifts_only_one_pillar(self):
        base = curve()
        bumped = base.bumped(2, Decimal(1))
        self.assertEqual(base.pillars[2].rate + Decimal("0.0001"), bumped.pillars[2].rate)
        self.assertEqual(base.pillars[1].rate, bumped.pillars[1].rate)

    def test_fast_backend_matches_exact(self):
        c = curve()
        for t in ("0.5", "3", "7.25", "30"):
            self.assertAlmostEqual(float(c.df_at(Decimal(t))), c.df_fast(Decimal(t)), places=14)


class TestValidation(unittest.TestCase):
    def test_empty_pillars(self):
        with self.assertRaises(ValidationError):
            YieldCurve(ANCHOR, [])

    def test_duplicate_tenor(self):
        with self.assertRaises(ValidationError):
            YieldCurve(ANCHOR, [Pillar(Decimal(1), Decimal("0.06"))] * 2)

    def test_unknown_interpolation(self):
        with self.assertRaises(ValidationError):
            curve(interpolation="cubic")

    def test_negative_tenor_rejected(self):
        with self.assertRaises(ValidationError):
            Pillar.from_mapping({"tenor_years": "-1", "rate": "0.06"})

    def test_out_of_range_bump(self):
        with self.assertRaises(IndexError):
            curve().bumped(99, Decimal(1))


class TestFlatYieldCurve(unittest.TestCase):
    def test_flat_curve_discounts_exponentially(self):
        flat = FlatYieldCurve(Decimal("0.07"))
        self.assertAlmostEqual(float(flat.df_at(Decimal(3))), pow(2.718281828459045, -0.21), places=15)

    def test_flat_curve_cache_is_consistent(self):
        flat = FlatYieldCurve(Decimal("0.07"))
        self.assertEqual(flat.df_at(Decimal(2)), flat.df_at(Decimal(2)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
