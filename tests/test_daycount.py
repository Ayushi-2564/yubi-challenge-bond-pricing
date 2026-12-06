"""Day-count conventions: exact rational values, including holiday-free edges."""

from __future__ import annotations

import unittest
from datetime import date
from fractions import Fraction

from yubi_bond import daycount


class TestActConventions(unittest.TestCase):
    def test_act_360(self):
        self.assertEqual(daycount.act_360(date(2024, 1, 1), date(2024, 7, 1)), Fraction(182, 360))

    def test_act_365f(self):
        self.assertEqual(daycount.act_365f(date(2024, 1, 1), date(2024, 7, 1)), Fraction(182, 365))

    def test_act_act_leap_year_is_exactly_one(self):
        self.assertEqual(daycount.act_act_isda(date(2024, 1, 1), date(2025, 1, 1)), Fraction(1))

    def test_act_act_ordinary_year_is_exactly_one(self):
        self.assertEqual(daycount.act_act_isda(date(2025, 6, 15), date(2026, 6, 15)), Fraction(1))

    def test_act_act_straddles_year_end(self):
        expected = Fraction(31, 365) + Fraction(60, 366)
        self.assertEqual(daycount.act_act_isda(date(2023, 12, 1), date(2024, 3, 1)), expected)

    def test_act_act_zero_length(self):
        self.assertEqual(daycount.act_act_isda(date(2024, 5, 1), date(2024, 5, 1)), Fraction(0))


class TestThirty360(unittest.TestCase):
    def test_us_january_31_to_february_29(self):
        self.assertEqual(daycount.thirty_360_us(date(2024, 1, 31), date(2024, 2, 29)), Fraction(29, 360))

    def test_us_month_end_february_pair_is_one_year(self):
        self.assertEqual(daycount.thirty_360_us(date(2024, 2, 29), date(2025, 2, 28)), Fraction(1))

    def test_us_both_31_become_30(self):
        self.assertEqual(daycount.thirty_360_us(date(2024, 1, 31), date(2024, 3, 31)), Fraction(60, 360))

    def test_eurobond_basis(self):
        self.assertEqual(daycount.thirty_e_360(date(2024, 1, 31), date(2024, 3, 31)), Fraction(60, 360))

    def test_thirty_e_isda_february_end(self):
        # 29 Feb 2024 is treated as the 30th, so a Feb-to-Feb year is exactly 1
        self.assertEqual(daycount.thirty_e_360_isda(date(2024, 2, 29), date(2025, 2, 28)), Fraction(1))

    def test_thirty_360_whole_years(self):
        self.assertEqual(daycount.thirty_360_us(date(2020, 5, 15), date(2030, 5, 15)), Fraction(10))


class TestRegistry(unittest.TestCase):
    def test_resolve_aliases(self):
        self.assertIs(daycount.resolve("ACT/ACT"), daycount.act_act_isda)
        self.assertIs(daycount.resolve("30/360"), daycount.thirty_360_us)
        self.assertIs(daycount.resolve("act/365f"), daycount.act_365f)

    def test_unknown_convention(self):
        with self.assertRaises(ValueError):
            daycount.resolve("ACT/252")

    def test_backwards_span_rejected(self):
        with self.assertRaises(ValueError):
            daycount.act_360(date(2024, 2, 1), date(2024, 1, 1))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
