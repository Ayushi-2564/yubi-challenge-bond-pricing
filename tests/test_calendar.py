"""Business-day calendars and roll conventions."""

from __future__ import annotations

import unittest
from datetime import date

from yubi_bond.calendar import (
    BusinessDayCalendar,
    easter_sunday,
    normalise_convention,
    us_sifma_holidays,
)


class TestEaster(unittest.TestCase):
    def test_known_easter_dates(self):
        self.assertEqual(easter_sunday(2024), date(2024, 3, 31))
        self.assertEqual(easter_sunday(2025), date(2025, 4, 20))
        self.assertEqual(easter_sunday(2026), date(2026, 4, 5))
        self.assertEqual(easter_sunday(2030), date(2030, 4, 21))


class TestSifmaHolidays(unittest.TestCase):
    def setUp(self):
        self.calendar = BusinessDayCalendar.us_sifma(2024, 2030)

    def test_good_friday_is_closed(self):
        self.assertIn(date(2026, 4, 3), us_sifma_holidays(2026))
        self.assertFalse(self.calendar.is_business_day(date(2026, 4, 3)))

    def test_saturday_holiday_is_observed_on_friday(self):
        self.assertEqual(date(2026, 7, 4).weekday(), 5)
        self.assertIn(date(2026, 7, 3), us_sifma_holidays(2026))

    def test_regular_weekday_is_open(self):
        self.assertTrue(self.calendar.is_business_day(date(2026, 7, 2)))

    def test_weekend_is_closed(self):
        self.assertFalse(self.calendar.is_business_day(date(2026, 7, 4)))


class TestAdjust(unittest.TestCase):
    def setUp(self):
        self.calendar = BusinessDayCalendar.us_sifma(2024, 2030)

    def test_following(self):
        self.assertEqual(self.calendar.adjust(date(2026, 7, 4), "F"), date(2026, 7, 6))

    def test_preceding(self):
        self.assertEqual(self.calendar.adjust(date(2026, 7, 4), "P"), date(2026, 7, 2))

    def test_modified_following_rolls_back_across_month_end(self):
        self.assertEqual(date(2026, 10, 31).weekday(), 5)
        self.assertEqual(self.calendar.adjust(date(2026, 10, 31), "MF"), date(2026, 10, 30))

    def test_modified_preceding_crosses_forward_when_needed(self):
        self.assertEqual(self.calendar.adjust(date(2026, 5, 30), "MP"), date(2026, 5, 29))
        self.assertEqual(self.calendar.adjust(date(2026, 1, 1), "MP"), date(2026, 1, 2))

    def test_unadjusted_is_identity(self):
        self.assertEqual(self.calendar.adjust(date(2026, 7, 4), "NONE"), date(2026, 7, 4))

    def test_business_day_is_never_moved(self):
        self.assertEqual(self.calendar.adjust(date(2026, 7, 2), "MF"), date(2026, 7, 2))

    def test_convention_aliases(self):
        self.assertEqual(normalise_convention("modified following"), "MF")
        self.assertEqual(normalise_convention("MODFOLLOWING"), "MF")
        with self.assertRaises(ValueError):
            normalise_convention("nearest")

    def test_next_business_day(self):
        self.assertEqual(self.calendar.next_business_day(date(2026, 7, 2), 1), date(2026, 7, 6))
        self.assertEqual(self.calendar.next_business_day(date(2026, 7, 6), -1), date(2026, 7, 2))


class TestCustomCalendar(unittest.TestCase):
    def test_holiday_list(self):
        calendar = BusinessDayCalendar.from_dates(["2026-07-02"])
        self.assertFalse(calendar.is_business_day(date(2026, 7, 2)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
