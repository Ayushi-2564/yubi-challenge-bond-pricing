"""Engine-level behaviour: batching, aggregation, scenarios, JSON contract."""

from __future__ import annotations

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from yubi_bond.dataset import Dataset
from yubi_bond.engine import PricingEngine
from yubi_bond.fastpath import parity_report
from yubi_bond.synthetic import DEFAULT_PILLARS, default_curve, generate_dataset


class TestSyntheticDataset(unittest.TestCase):
    def test_generation_is_deterministic(self):
        first = generate_dataset(25, seed=7)
        second = generate_dataset(25, seed=7)
        self.assertEqual(
            [b.instrument_id for b in first.bonds], [b.instrument_id for b in second.bonds]
        )
        self.assertEqual(first.bonds[4], second.bonds[4])

    def test_seed_changes_the_data(self):
        self.assertNotEqual(generate_dataset(25, seed=7).bonds[0], generate_dataset(25, seed=8).bonds[0])

    def test_dataset_covers_conventions_and_structures(self):
        dataset = generate_dataset(150)
        day_counts = {bond.day_count for bond in dataset.bonds}
        frequencies = {bond.frequency for bond in dataset.bonds}
        self.assertGreaterEqual(len(day_counts), 3)
        self.assertGreaterEqual(len(frequencies), 2)
        self.assertTrue(any(bond.amortization for bond in dataset.bonds))
        self.assertTrue(any(bond.coupon_rate == 0 for bond in dataset.bonds))

    def test_curve_pillars_match_declared(self):
        curve = default_curve()
        self.assertEqual(len(curve.pillars), len(DEFAULT_PILLARS))


class TestEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = generate_dataset(80)
        cls.engine = PricingEngine(cls.dataset.market)
        cls.engine.load(cls.dataset)
        cls.batch = cls.engine.price_batch(cls.dataset.bonds)

    def test_counts_and_aggregates(self):
        self.assertEqual(self.batch.count, 80)
        self.assertGreater(self.batch.portfolio.market_value_paise, Decimal(0))
        self.assertGreater(self.batch.portfolio.dv01_paise, Decimal(0))
        self.assertGreater(self.batch.portfolio.weighted_duration, Decimal(0))
        self.assertGreater(self.batch.bonds_per_second, 0)

    def test_periods_total_counts_projected_coupons(self):
        expected = sum(item.periods for item in self.batch.results)
        self.assertEqual(self.batch.periods_total, expected)

    def test_scenario_pnl_symmetric_in_sign(self):
        down = self.engine.scenario_pnl(self.dataset.bonds, Decimal(-100))
        up = self.engine.scenario_pnl(self.dataset.bonds, Decimal(100))
        self.assertGreater(down["pnl_paise"], 0)
        self.assertLess(up["pnl_paise"], 0)
        # convexity: the gain from a rally exceeds the loss from an equal sell-off
        self.assertGreater(abs(down["pnl_paise"]), abs(up["pnl_paise"]))
        # and the magnitude is close to DV01 x 100bp
        expected = self.batch.portfolio.dv01_paise * 100
        self.assertLess(abs(up["pnl_paise"] + expected) / expected, Decimal("0.1"))

    def test_key_rate_profile_covers_every_pillar(self):
        profile = self.engine.key_rate_profile(self.dataset.bonds[0])
        self.assertEqual(len(profile), len(self.dataset.market.curve.pillars))
        self.assertTrue(all(value >= 0 for _, value in profile))

    def test_parallel_shift_matches_analytic_dv01(self):
        bond = self.dataset.bonds[0]
        plan = self.engine.plan(bond)
        profile = sum(value for _, value in self.engine.key_rate_profile(bond))
        analytic = self.batch.results[0].dv01_paise
        self.assertGreater(float(profile), 0)
        self.assertLess(abs(float(profile) - float(analytic)) / float(analytic), 0.25)

    def test_fast_path_matches_exact_path(self):
        parity = parity_report(
            [self.engine.plan(b) for b in self.dataset.bonds[:25]],
            self.engine.settlement,
            self.dataset.market.curve,
        )
        self.assertLess(parity["max_clean_price_diff"], 1e-6)
        self.assertLess(parity["max_yield_diff"], 1e-9)


class TestJsonContract(unittest.TestCase):
    def test_batch_mapping_is_json_serialisable(self):
        dataset = generate_dataset(12)
        engine = PricingEngine(dataset.market)
        batch = engine.price_batch(dataset.bonds)
        payload = batch.to_mapping()
        text = json.dumps(payload)
        restored = json.loads(text)
        self.assertEqual(restored["count"], 12)
        self.assertEqual(len(restored["output_hash"]), 64)
        self.assertIn("clean_price", restored["bonds"][0])
        self.assertIn("dv01_paise_per_100", restored["bonds"][0])
        self.assertEqual(restored["failures"], [])

    def test_dataset_round_trip_through_disk(self):
        dataset = generate_dataset(10)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            dataset.write(path)
            restored = Dataset.from_json(path)
        self.assertEqual(len(restored.bonds), 10)
        self.assertEqual(restored.bonds[0].instrument_id, dataset.bonds[0].instrument_id)
        self.assertEqual(restored.market.as_of, dataset.market.as_of)

    def test_schema_documented_keys_are_stable(self):
        payload = generate_dataset(5).to_mapping()
        self.assertIn("schema_version", payload)
        self.assertIn("market", payload)
        self.assertIn("curve", payload["market"])
        self.assertIn("bonds", payload)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
