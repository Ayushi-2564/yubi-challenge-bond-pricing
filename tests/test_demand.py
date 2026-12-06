"""Demand elasticity and inventory-aware quoting."""

from __future__ import annotations

import unittest
from decimal import Decimal

from yubi_bond.demand import DemandCurve, quote_with_impact
from yubi_bond.errors import ValidationError


def curve(elasticity: str = "2.0", quantity: str = "1000", price: str = "100") -> DemandCurve:
    return DemandCurve(
        reference_price=Decimal(price),
        reference_quantity=Decimal(quantity),
        elasticity=Decimal(elasticity),
    )


class TestDemandCurve(unittest.TestCase):
    def test_reference_point_is_on_the_curve(self):
        c = curve()
        self.assertEqual(c.quantity(Decimal(100)), Decimal(1000))

    def test_quantity_falls_as_price_rises(self):
        c = curve()
        self.assertLess(c.quantity(Decimal(101)), c.quantity(Decimal(100)))

    def test_constant_elasticity(self):
        c = curve("2.5")
        # a 1% price increase reduces quantity by ~2.5%
        ratio = c.quantity(Decimal(101)) / c.quantity(Decimal(100))
        self.assertAlmostEqual(float(ratio), pow(1.01, -2.5), places=12)

    def test_inverse_demand_is_consistent(self):
        c = curve("1.7")
        price = c.price_for_quantity(Decimal(400))
        self.assertAlmostEqual(float(c.quantity(price)), 400.0, places=8)

    def test_no_impact_at_reference_quantity(self):
        self.assertEqual(curve().impact_bp(Decimal(1000)), Decimal(0))

    def test_impact_from_excess_supply_is_negative(self):
        self.assertLess(curve().impact_bp(Decimal(4000)), Decimal(0))

    def test_impact_monotone_in_size(self):
        c = curve()
        impacts = [c.impact_bp(Decimal(q)) for q in (1000, 2000, 4000, 8000)]
        for left, right in zip(impacts, impacts[1:]):
            self.assertGreater(left, right)

    def test_elastic_demand_has_near_zero_impact(self):
        elastic = curve(elasticity="6000")
        self.assertLess(abs(elastic.impact_bp(Decimal(2000))), Decimal(5))
        # the impact still grows with size, just far more slowly
        self.assertLess(
            abs(elastic.impact_bp(Decimal(2000))),
            abs(curve(elasticity="6").impact_bp(Decimal(2000))),
        )

    def test_revenue_is_maximised_near_unit_elasticity(self):
        inelastic = curve("0.5")
        elastic = curve("1.5")
        # below unit elasticity, raising price raises revenue; above, it lowers it
        self.assertGreater(inelastic.revenue(Decimal(101)), inelastic.revenue(Decimal(100)))
        self.assertLess(elastic.revenue(Decimal(101)), elastic.revenue(Decimal(100)))

    def test_invalid_parameters(self):
        with self.assertRaises(ValidationError):
            DemandCurve(Decimal(0), Decimal(1000), Decimal(2))
        with self.assertRaises(ValidationError):
            DemandCurve(Decimal(100), Decimal(0), Decimal(2))
        with self.assertRaises(ValidationError):
            DemandCurve(Decimal(100), Decimal(1000), Decimal(-1))


class TestQuoteWithImpact(unittest.TestCase):
    def test_block_offer_pushes_price_down_and_yield_up(self):
        demand = curve()
        quote = quote_with_impact(
            fair_clean=Decimal("99.25"),
            fair_yield=Decimal("0.0705"),
            demand=demand,
            offered_quantity=Decimal(4000),
            yield_sensitivity=Decimal("8.4"),
        )
        self.assertLess(quote.clearing_clean, quote.fair_clean)
        self.assertGreater(quote.clearing_yield, quote.fair_yield)
        self.assertLess(quote.impact_bp, Decimal(0))
        self.assertGreater(quote.yield_shift_bp, Decimal(0))

    def test_impact_is_zero_at_reference_size(self):
        quote = quote_with_impact(
            fair_clean=Decimal("100"),
            fair_yield=Decimal("0.07"),
            demand=curve(),
            offered_quantity=Decimal(1000),
            yield_sensitivity=Decimal("8"),
        )
        self.assertEqual(quote.impact_bp, Decimal(0))
        self.assertEqual(quote.clearing_clean, Decimal("100"))
        self.assertEqual(quote.clearing_yield, Decimal("0.07"))

    def test_bid_for_a_buy_order_is_above_fair(self):
        demand = curve()
        quote = quote_with_impact(
            fair_clean=Decimal("100"),
            fair_yield=Decimal("0.07"),
            demand=demand,
            offered_quantity=Decimal(250),  # absorbing less than the market's reference size
            yield_sensitivity=Decimal("8"),
        )
        self.assertGreater(quote.clearing_clean, quote.fair_clean)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
