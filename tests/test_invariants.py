"""System invariants, exercised through the public engine surface."""

from __future__ import annotations

import random
import unittest
from decimal import Decimal, getcontext, localcontext

from yubi_bond.dataset import Dataset
from yubi_bond.engine import PricingEngine, result_digest
from yubi_bond.numeric import CONTEXT
from yubi_bond.pricer import clean_price_at_yield, present_value_from_curve, solve_z_spread
from yubi_bond.selfcheck import all_passed, run_invariants
from yubi_bond.synthetic import generate_dataset


class TestDeterminism(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = generate_dataset(40)
        cls.engine = PricingEngine(cls.dataset.market)
        cls.engine.load(cls.dataset)
        cls.batch = cls.engine.price_batch(cls.dataset.bonds)

    def test_repeat_run_is_identical(self):
        again = self.engine.price_batch(self.dataset.bonds)
        self.assertEqual(again.output_hash, self.batch.output_hash)
        self.assertEqual(len(self.batch.output_hash), 64)

    def test_caller_decimal_context_cannot_change_results(self):
        previous = getcontext().prec
        try:
            getcontext().prec = 7
            degraded = self.engine.price_batch(self.dataset.bonds)
        finally:
            getcontext().prec = previous
        self.assertEqual(degraded.output_hash, self.batch.output_hash)

    def test_order_independence(self):
        shuffled = list(self.dataset.bonds)
        random.Random(3).shuffle(shuffled)
        self.assertEqual(
            self.engine.price_batch(shuffled).output_hash, self.batch.output_hash
        )

    def test_thread_parity(self):
        threaded = self.engine.price_batch(self.dataset.bonds, workers=4)
        self.assertEqual(threaded.output_hash, self.batch.output_hash)

    def test_digest_is_insensitive_to_input_order(self):
        forward = result_digest(self.batch.results)
        backward = result_digest(tuple(reversed(self.batch.results)))
        self.assertEqual(forward, backward)


class TestFinancialInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = generate_dataset(60)
        cls.engine = PricingEngine(cls.dataset.market)
        cls.engine.load(cls.dataset)
        cls.settlement = cls.engine.settlement
        cls.batch = cls.engine.price_batch(cls.dataset.bonds)

    def test_every_instrument_prices(self):
        self.assertEqual(self.batch.count, 60)
        self.assertEqual(self.batch.failures, ())

    def test_yield_reprices_the_clean_price(self):
        for item in self.batch.results:
            plan = self.engine.plan_for(item.instrument_id)
            repriced = clean_price_at_yield(plan, self.settlement, item.yield_to_maturity)
            self.assertLess(abs(repriced - item.clean_price), Decimal("1e-7"))

    def test_z_spread_reprices_the_dirty_price(self):
        for item in list(self.batch.results)[:20]:
            plan = self.engine.plan_for(item.instrument_id)
            dirty = present_value_from_curve(
                plan, self.settlement, self.dataset.market.curve, plan.bond.credit_spread_bp
            )
            spread = solve_z_spread(plan, self.settlement, self.dataset.market.curve, dirty)
            repriced = present_value_from_curve(
                plan, self.settlement, self.dataset.market.curve, spread * Decimal(10000)
            )
            self.assertLess(abs(repriced - dirty) / dirty, Decimal("1e-12"))

    def test_price_decreases_with_yield(self):
        for item in list(self.batch.results)[:25]:
            plan = self.engine.plan_for(item.instrument_id)
            low = clean_price_at_yield(plan, self.settlement, item.yield_to_maturity - Decimal("0.01"))
            high = clean_price_at_yield(plan, self.settlement, item.yield_to_maturity + Decimal("0.01"))
            self.assertGreater(low, high)

    def test_convexity_positive(self):
        for item in self.batch.results:
            self.assertGreater(item.convexity, Decimal(0))

    def test_principal_fully_repaid(self):
        for item in self.batch.results:
            plan = self.engine.plan_for(item.instrument_id)
            self.assertEqual(sum(plan.principal_paise), plan.bond.face_paise)

    def test_accrued_never_negative(self):
        for item in self.batch.results:
            plan = self.engine.plan_for(item.instrument_id)
            self.assertGreaterEqual(plan.accrued_paise(self.settlement), 0)

    def test_portfolio_value_is_the_sum_of_positions(self):
        with localcontext(CONTEXT):
            total = sum(item.position_value_paise for item in self.batch.results)
        self.assertEqual(total, self.batch.portfolio.market_value_paise)

    def test_portfolio_dv01_is_the_sum_of_positions(self):
        with localcontext(CONTEXT):
            total = sum(item.position_dv01_paise for item in self.batch.results)
        self.assertEqual(total, self.batch.portfolio.dv01_paise)


class TestInvariantHarness(unittest.TestCase):
    def test_cli_harness_reports_all_green(self):
        dataset = generate_dataset(30)
        engine = PricingEngine(dataset.market)
        engine.load(dataset)
        checks = run_invariants(dataset, engine, sample=20)
        failures = [c.name for c in checks if not c.passed]
        self.assertEqual(failures, [], msg=f"failing checks: {failures}")
        self.assertTrue(all_passed(checks))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
