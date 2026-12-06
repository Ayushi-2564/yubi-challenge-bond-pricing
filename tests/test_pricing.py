"""Pricing mechanics: par identity, discounting, solvers and risk measures."""

from __future__ import annotations

import unittest
from decimal import Decimal

from yubi_bond.calendar import BusinessDayCalendar
from yubi_bond.curve import Pillar, YieldCurve
from yubi_bond.pricer import (
    InstrumentPlan,
    analyse,
    clean_price_at_yield,
    present_value_at_yield,
    present_value_from_curve,
    solve_yield_to_maturity,
)
from yubi_bond.termsheet import Bond
from datetime import date

CALENDAR = BusinessDayCalendar.us_sifma(2020, 2060)


def make_bond(**overrides) -> Bond:
    payload = {
        "instrument_id": "TEST-1",
        "issuer": "Test Issuer",
        "coupon_rate": "0.07",
        "frequency": 2,
        "issue_date": "2024-06-15",
        "maturity": "2034-06-15",
        "day_count": "ACT/ACT",
        "face_paise": 10000,
    }
    payload.update(overrides)
    return Bond.from_mapping(payload)


def plan_for(bond: Bond) -> InstrumentPlan:
    return InstrumentPlan.build(bond, CALENDAR)


class TestParIdentity(unittest.TestCase):
    def test_single_period_at_continuous_par_yield_is_100(self):
        coupon = Decimal("0.08").exp() - Decimal(1)
        bond = make_bond(
            coupon_rate=str(coupon),
            frequency=1,
            issue_date="2026-06-15",
            maturity="2027-06-15",
            day_count="ACT/365F",
        )
        plan = plan_for(bond)
        price = clean_price_at_yield(plan, date(2026, 6, 15), Decimal("0.08"))
        # coupon rounds to the paise, so allow 1/100 of a price point
        self.assertLess(abs(price - Decimal(100)), Decimal("0.01"))

    def test_zero_coupon_is_a_pure_discount_factor(self):
        bond = make_bond(
            coupon_rate="0",
            frequency=1,
            issue_date="2025-03-01",
            maturity="2027-03-01",
            day_count="ACT/365F",
        )
        plan = plan_for(bond)
        price = clean_price_at_yield(plan, date(2025, 3, 1), Decimal("0.05"))
        expected = Decimal(100) * (-(Decimal("0.05") * 2)).exp()
        self.assertLess(abs(price - expected), Decimal("1e-9"))

    def test_price_at_zero_yield_equals_undiscounted_cash_flows(self):
        bond = make_bond()
        plan = plan_for(bond)
        settlement = date(2026, 8, 1)
        price = clean_price_at_yield(plan, settlement, Decimal(0))
        total = sum(flow.amount_paise for flow in plan.future_cashflows(settlement))
        net = total - plan.accrued_paise(settlement)
        expected = Decimal(net) / Decimal(bond.face_paise) * Decimal(100)
        self.assertLess(abs(price - expected), Decimal("1e-9"))


class TestSolvers(unittest.TestCase):
    def setUp(self):
        self.bond = make_bond()
        self.plan = plan_for(self.bond)
        self.settlement = date(2026, 8, 1)

    def test_yield_round_trip(self):
        for target_yield in ("0.035", "0.07", "0.115", "-0.01"):
            dirty = present_value_at_yield(self.plan, self.settlement, Decimal(target_yield))
            solved = solve_yield_to_maturity(self.plan, self.settlement, dirty)
            self.assertLess(abs(solved - Decimal(target_yield)), Decimal("1e-12"))

    def test_negative_yield_supported(self):
        dirty = present_value_at_yield(self.plan, self.settlement, Decimal("-0.02"))
        solved = solve_yield_to_maturity(self.plan, self.settlement, dirty)
        self.assertLess(abs(solved + Decimal("0.02")), Decimal("1e-12"))

    def test_price_above_reachable_range_is_rejected(self):
        with self.assertRaises(Exception) as ctx:
            solve_yield_to_maturity(self.plan, self.settlement, Decimal("1e9"))
        self.assertIn("reachable", str(ctx.exception))

    def test_zero_or_negative_target_rejected(self):
        with self.assertRaises(Exception):
            solve_yield_to_maturity(self.plan, self.settlement, Decimal(0))

    def test_monotone_and_convex_in_yield(self):
        grid = [Decimal(x) / Decimal(1000) for x in range(10, 130, 10)]
        prices = [clean_price_at_yield(self.plan, self.settlement, y) for y in grid]
        for left, right in zip(prices, prices[1:]):
            self.assertGreater(left, right)
        second_differences = [
            after - Decimal(2) * mid + before
            for before, mid, after in zip(prices, prices[1:], prices[2:])
        ]
        self.assertTrue(all(diff > 0 for diff in second_differences))


class TestRiskMeasures(unittest.TestCase):
    def setUp(self):
        self.bond = make_bond(credit_spread_bp="80")
        self.plan = plan_for(self.bond)
        self.settlement = date(2026, 8, 1)
        self.curve = YieldCurve(
            self.settlement,
            [
                Pillar(Decimal("1"), Decimal("0.0660")),
                Pillar(Decimal("5"), Decimal("0.0692")),
                Pillar(Decimal("10"), Decimal("0.0708")),
                Pillar(Decimal("30"), Decimal("0.0721")),
            ],
        )

    def test_analysis_fields_are_populated(self):
        result = analyse(self.plan, self.settlement, self.curve)
        self.assertGreater(result.clean_price, Decimal(50))
        self.assertLess(result.clean_price, Decimal(150))
        self.assertGreater(result.duration, Decimal(0))
        self.assertGreater(result.convexity, Decimal(0))
        self.assertGreater(result.dv01_paise, Decimal(0))
        self.assertAlmostEqual(
            float(result.clean_price + result.accrued_interest),
            float(result.dirty_price),
            places=9,
        )

    def test_analytic_dv01_matches_finite_difference(self):
        result = analyse(self.plan, self.settlement, self.curve)
        bump = Decimal("0.0001")
        y = result.yield_to_maturity
        up = present_value_at_yield(self.plan, self.settlement, y - bump)
        down = present_value_at_yield(self.plan, self.settlement, y + bump)
        finite_difference = (up - down) / 2
        relative = abs(finite_difference - result.dv01_paise) / result.dv01_paise
        self.assertLess(relative, Decimal("1e-5"))

    def test_z_spread_recovers_embedding_spread(self):
        result = analyse(self.plan, self.settlement, self.curve)
        self.assertLess(abs(result.z_spread_bp - Decimal(80)), Decimal("0.01"))

    def test_flat_curve_pricing_matches_flat_yield_pricing(self):
        flat = YieldCurve(
            self.settlement,
            [Pillar(Decimal(t), Decimal("0.07")) for t in ("0.5", "1", "2", "5", "10", "30")],
        )
        from_curve = present_value_from_curve(self.plan, self.settlement, flat, Decimal(0))
        from_yield = present_value_at_yield(self.plan, self.settlement, Decimal("0.07"))
        self.assertLess(abs(from_curve - from_yield) / from_curve, Decimal("1e-15"))

    def test_accrued_bounds(self):
        for offset in range(0, 400, 37):
            day = date(2026, 8, 1).toordinal() + offset
            settlement = date.fromordinal(day)
            accrued = Decimal(self.plan.accrued_paise(settlement))
            coupon = Decimal(max(self.plan.coupons_paise))
            self.assertGreaterEqual(accrued, Decimal(0))
            self.assertLessEqual(accrued, coupon)

    def test_accrued_zero_on_period_boundary(self):
        boundary = self.plan.periods[2].accrual_end
        self.assertEqual(self.plan.accrued_paise(boundary), 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
