"""Schedule generation: anchoring, end-of-month rule, stubs, ordering."""

from __future__ import annotations

import unittest
from datetime import date

from yubi_bond import daycount
from yubi_bond.calendar import BusinessDayCalendar
from yubi_bond.schedule import add_months, build_periods, coupon_dates


class TestCouponDates(unittest.TestCase):
    def test_semiannual_regular_schedule(self):
        dates = coupon_dates(date(2028, 6, 15), 2, date(2026, 6, 15))
        self.assertEqual(
            dates,
            [
                date(2026, 6, 15),
                date(2026, 12, 15),
                date(2027, 6, 15),
                date(2027, 12, 15),
                date(2028, 6, 15),
            ],
        )

    def test_end_of_month_rule(self):
        dates = coupon_dates(date(2028, 2, 29), 2, date(2026, 2, 28), eom=True)
        self.assertEqual(
            dates,
            [
                date(2026, 2, 28),
                date(2026, 8, 31),
                date(2027, 2, 28),
                date(2027, 8, 31),
                date(2028, 2, 29),
            ],
        )

    def test_end_of_month_rule_off_clamps_short_months(self):
        # without EOM, a 29-Feb anchor clamps to 28-Feb when the cycle hits February
        dates = coupon_dates(date(2028, 2, 29), 2, date(2026, 2, 28), eom=False)
        self.assertEqual(
            dates,
            [
                date(2026, 2, 28),
                date(2026, 8, 28),
                date(2027, 2, 28),
                date(2027, 8, 29),
                date(2028, 2, 29),
            ],
        )

    def test_short_first_stub(self):
        dates = coupon_dates(date(2028, 6, 15), 2, date(2027, 1, 15))
        self.assertEqual(dates[0], date(2027, 1, 15))
        self.assertEqual(dates[1], date(2027, 6, 15))

    def test_issue_on_cycle_does_not_create_stub(self):
        dates = coupon_dates(date(2028, 6, 15), 2, date(2027, 6, 15))
        self.assertEqual(dates[0], date(2027, 6, 15))

    def test_maturity_before_issue_rejected(self):
        with self.assertRaises(ValueError):
            coupon_dates(date(2026, 1, 1), 2, date(2027, 1, 1))

    def test_add_months_clamps_short_months(self):
        self.assertEqual(add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(add_months(date(2024, 1, 31), 1, eom=True), date(2024, 2, 29))
        self.assertEqual(add_months(date(2024, 3, 31), -1), date(2024, 2, 29))


class TestBuildPeriods(unittest.TestCase):
    def setUp(self):
        self.calendar = BusinessDayCalendar.us_sifma(2024, 2035)

    def _periods(self, **kwargs):
        params = dict(
            maturity=date(2031, 3, 15),
            frequency=4,
            issue_date=date(2026, 1, 15),
            day_count=daycount.act_act_isda,
            calendar=self.calendar,
            business_day_convention="MF",
        )
        params.update(kwargs)
        return build_periods(**params)

    def test_period_count_and_indices(self):
        periods = self._periods()
        self.assertEqual([p.index for p in periods], list(range(len(periods))))
        self.assertEqual(len(periods), 21)  # 2026-01-15 .. 2031-03-15 quarterly, 20 quarters

    def test_payments_are_business_days(self):
        for period in self._periods():
            self.assertTrue(self.calendar.is_business_day(period.payment))

    def test_payment_stays_within_a_week_of_accrual_end(self):
        for period in self._periods():
            self.assertLessEqual(abs((period.payment - period.accrual_end).days), 7)

    def test_year_fractions_positive_and_sum_to_total(self):
        periods = self._periods()
        self.assertTrue(all(p.year_fraction > 0 for p in periods))
        total = sum(p.year_fraction for p in periods)
        self.assertAlmostEqual(
            float(total),
            float(daycount.act_act_isda(date(2026, 1, 15), date(2031, 3, 15))),
            places=12,
        )

    def test_quarterly_fractions_near_a_quarter(self):
        periods = self._periods(issue_date=date(2026, 3, 15))
        for period in periods:
            self.assertAlmostEqual(float(period.year_fraction), 0.25, places=2)

    def test_stub_period_is_shorter_than_a_regular_period(self):
        periods = self._periods()
        self.assertLess(periods[0].year_fraction, periods[1].year_fraction)

    def test_degenerate_schedule_of_one_period(self):
        periods = self._periods(maturity=date(2026, 4, 15), issue_date=date(2026, 1, 15))
        self.assertEqual(len(periods), 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
