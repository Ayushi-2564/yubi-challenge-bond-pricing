"""Edge cases and adversarial inputs: validation must fail loudly, never silently."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from yubi_bond.calendar import BusinessDayCalendar
from yubi_bond.curve import Pillar, YieldCurve
from yubi_bond.dataset import Dataset
from yubi_bond.engine import PricingEngine
from yubi_bond.errors import PricingError, ValidationError
from yubi_bond.pricer import InstrumentPlan, analyse, clean_price_at_yield
from yubi_bond.termsheet import Bond

CALENDAR = BusinessDayCalendar.us_sifma(2015, 2060)


def base(**overrides) -> dict:
    payload = {
        "instrument_id": "EDGE-1",
        "issuer": "Edge",
        "coupon_rate": "0.07",
        "frequency": 2,
        "issue_date": "2024-06-15",
        "maturity": "2034-06-15",
        "day_count": "ACT/ACT",
    }
    payload.update(overrides)
    return payload


def curve(settlement: date) -> YieldCurve:
    return YieldCurve(
        settlement,
        [
            Pillar(Decimal("0.5"), Decimal("0.065")),
            Pillar(Decimal("1"), Decimal("0.066")),
            Pillar(Decimal("5"), Decimal("0.069")),
            Pillar(Decimal("10"), Decimal("0.071")),
            Pillar(Decimal("30"), Decimal("0.072")),
        ],
    )


class TestTermsheetValidation(unittest.TestCase):
    def test_coupon_given_in_percent_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            Bond.from_mapping(base(coupon_rate="72.5"))
        self.assertIn("annual fraction", str(ctx.exception))

    def test_unsupported_frequency(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(frequency=5))

    def test_maturity_before_issue(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(issue_date="2034-06-15", maturity="2024-06-15"))

    def test_face_value_must_be_positive(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(face_paise=0))

    def test_unknown_day_count(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(day_count="ACT/252"))

    def test_unknown_business_day_convention(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(business_day_convention="nearest"))

    def test_bad_date_format(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(base(maturity="15/06/2034"))

    def test_amortization_over_100_percent(self):
        with self.assertRaises(ValidationError):
            Bond.from_mapping(
                base(amortization=[{"after_coupon": 2, "percent": "60"}] * 2)
            )

    def test_amortization_beyond_schedule(self):
        bond = Bond.from_mapping(base(amortization=[{"after_coupon": 999, "percent": "10"}]))
        with self.assertRaises(ValidationError):
            InstrumentPlan.build(bond, CALENDAR)

    def test_missing_required_field(self):
        payload = base()
        payload.pop("maturity")
        with self.assertRaises(ValidationError):
            Bond.from_mapping(payload)


class TestDatasetValidation(unittest.TestCase):
    def _dataset(self, bonds, **market):
        payload = {
            "market": {
                "as_of": "2026-12-06",
                "curve": {"pillars": [{"tenor_years": "1", "rate": "0.066"}]},
            },
            "bonds": bonds,
        }
        payload["market"].update(market)
        return Dataset.from_mapping(payload)

    def test_duplicate_identifiers(self):
        with self.assertRaises(ValidationError) as ctx:
            self._dataset([base(), base()])
        self.assertIn("duplicate", str(ctx.exception))

    def test_empty_bond_list(self):
        with self.assertRaises(ValidationError):
            self._dataset([])

    def test_newer_schema_is_refused(self):
        with self.assertRaises(ValidationError):
            Dataset.from_mapping(
                {
                    "schema_version": 99,
                    "market": {
                        "as_of": "2026-12-06",
                        "curve": {"pillars": [{"tenor_years": "1", "rate": "0.066"}]},
                    },
                    "bonds": [base()],
                }
            )


class TestPricingEdges(unittest.TestCase):
    def test_settlement_after_maturity(self):
        bond = Bond.from_mapping(base(maturity="2034-06-15"))
        plan = InstrumentPlan.build(bond, CALENDAR)
        with self.assertRaises(PricingError):
            analyse(plan, date(2035, 1, 1), curve(date(2035, 1, 1)))

    def test_settlement_before_issue_has_zero_accrual(self):
        bond = Bond.from_mapping(base(issue_date="2026-06-15"))
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertEqual(plan.accrued_paise(date(2025, 1, 1)), 0)

    def test_leap_day_maturity(self):
        bond = Bond.from_mapping(
            base(issue_date="2024-02-29", maturity="2028-02-29", frequency=1, eom=True)
        )
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertEqual(plan.n_periods, 4)
        self.assertEqual(plan.periods[-1].accrual_end, date(2028, 2, 29))
        price = clean_price_at_yield(plan, date(2025, 2, 28), Decimal("0.07"))
        self.assertGreater(price, Decimal(0))

    def test_month_end_schedule_with_eom(self):
        bond = Bond.from_mapping(
            base(issue_date="2026-02-28", maturity="2031-02-28", frequency=2, eom=True)
        )
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertTrue(all(period.accrual_end.day >= 28 for period in plan.periods))

    def test_short_first_stub_prices(self):
        bond = Bond.from_mapping(base(issue_date="2026-05-20", maturity="2031-06-15"))
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertLess(
            plan.periods[0].year_fraction, plan.periods[1].year_fraction
        )

    def test_single_period_bond(self):
        bond = Bond.from_mapping(base(issue_date="2026-06-15", maturity="2026-12-15"))
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertEqual(plan.n_periods, 1)
        result = analyse(plan, date(2026, 8, 1), curve(date(2026, 8, 1)))
        self.assertGreater(result.clean_price, Decimal(0))

    def test_amortizing_principal_conservation(self):
        bond = Bond.from_mapping(
            base(amortization=[{"after_coupon": 4, "percent": "40"}, {"after_coupon": 8, "percent": "30"}])
        )
        plan = InstrumentPlan.build(bond, CALENDAR)
        self.assertEqual(sum(plan.principal_paise), bond.face_paise)
        self.assertEqual(plan.principal_paise[-1], 3000)

    def test_zero_coupon_deep_discount(self):
        bond = Bond.from_mapping(
            base(coupon_rate="0", issue_date="2026-06-15", maturity="2050-06-15", frequency=1)
        )
        plan = InstrumentPlan.build(bond, CALENDAR)
        result = analyse(plan, date(2026, 6, 15), curve(date(2026, 6, 15)))
        self.assertLess(result.clean_price, Decimal(40))
        self.assertGreater(result.duration, Decimal(20))

    def test_thirty_360_bond_prices(self):
        bond = Bond.from_mapping(base(day_count="30/360"))
        plan = InstrumentPlan.build(bond, CALENDAR)
        result = analyse(plan, date(2026, 8, 31), curve(date(2026, 8, 31)))
        self.assertGreater(result.clean_price, Decimal(0))


class TestEngineRobustness(unittest.TestCase):
    def test_matured_instrument_is_skipped_not_fatal(self):
        dataset = Dataset.from_mapping(
            {
                "market": {
                    "as_of": "2026-12-06",
                    "curve": {"pillars": [{"tenor_years": "10", "rate": "0.07"}]},
                },
                "bonds": [
                    base(instrument_id="LIVE-1"),
                    base(instrument_id="DEAD-1", issue_date="2015-01-01", maturity="2016-01-01"),
                ],
            }
        )
        engine = PricingEngine(dataset.market)
        batch = engine.price_batch(dataset.bonds, on_error="skip")
        self.assertEqual(batch.count, 1)
        self.assertEqual(len(batch.failures), 1)
        self.assertEqual(batch.failures[0][0], "DEAD-1")

    def test_strict_mode_raises(self):
        dataset = Dataset.from_mapping(
            {
                "market": {
                    "as_of": "2026-12-06",
                    "curve": {"pillars": [{"tenor_years": "10", "rate": "0.07"}]},
                },
                "bonds": [
                    base(instrument_id="DEAD-1", issue_date="2015-01-01", maturity="2016-01-01")
                ],
            }
        )
        engine = PricingEngine(dataset.market)
        with self.assertRaises(PricingError):
            engine.price_batch(dataset.bonds)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
