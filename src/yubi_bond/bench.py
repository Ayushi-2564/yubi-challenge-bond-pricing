"""Benchmark harness: throughput, latency percentiles, backend comparison."""

from __future__ import annotations

import math
import time
from decimal import Decimal
from typing import Sequence

from .baseline import cold_path_clean_price
from .dataset import Dataset
from .engine import PricingEngine
from .fastpath import fast_dirty_price, parity_report
from .pricer import analyse, present_value_from_curve


def percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def _latencies(engine: PricingEngine, bonds, settlement, limit: int) -> list[float]:
    plans = [engine.plan(bond) for bond in bonds[:limit]]
    curve = engine.market.curve
    # warm caches so we measure steady-state cost, not first-touch cost
    for plan in plans[:5]:
        analyse(plan, settlement, curve)
    samples: list[float] = []
    for plan in plans:
        started = time.perf_counter_ns()
        analyse(plan, settlement, curve)
        samples.append((time.perf_counter_ns() - started) / 1000.0)
    return samples


def run_benchmarks(
    dataset: Dataset,
    engine: PricingEngine,
    *,
    workers: int = 1,
    throughput_bonds: int | None = None,
    baseline_bonds: int = 400,
    latency_bonds: int = 200,
) -> dict:
    bonds = dataset.bonds
    settlement = engine.settlement
    curve = dataset.market.curve

    n = len(bonds) if throughput_bonds is None else min(throughput_bonds, len(bonds))
    subset = bonds[:n]

    engine.price_batch(subset[: min(50, n)])  # warm-up
    started = time.perf_counter_ns()
    batch = engine.price_batch(subset, workers=workers)
    elapsed = time.perf_counter_ns() - started
    throughput = n / (elapsed / 1e9)

    samples = _latencies(engine, subset, settlement, min(latency_bonds, n))

    plans = [engine.plan(bond) for bond in subset[: min(latency_bonds, n)]]
    fast_started = time.perf_counter_ns()
    for plan in plans:
        dirty = fast_dirty_price(plan, settlement, curve, plan.bond.credit_spread_bp)
        _ = dirty / plan.bond.face_paise * 100.0
    fast_elapsed = time.perf_counter_ns() - fast_started
    fast_throughput = len(plans) / (fast_elapsed / 1e9)

    baseline_subset = bonds[: min(baseline_bonds, len(bonds))]
    for bond in baseline_subset[:3]:  # warm-up
        cold_path_clean_price(bond, settlement, curve, dataset.market.calendar)
    base_started = time.perf_counter_ns()
    for bond in baseline_subset:
        cold_path_clean_price(bond, settlement, curve, dataset.market.calendar)
    baseline_elapsed = time.perf_counter_ns() - base_started
    baseline_throughput = len(baseline_subset) / (baseline_elapsed / 1e9)

    parity = parity_report(plans, settlement, curve) if plans else {}

    down_100 = engine.scenario_pnl(bonds, Decimal(-100))
    up_100 = engine.scenario_pnl(bonds, Decimal(100))

    return {
        "instrument_count": len(bonds),
        "settlement": settlement.isoformat(),
        "engine": {
            "bonds": n,
            "elapsed_s": elapsed / 1e9,
            "bonds_per_second": throughput,
            "microseconds_per_bond": elapsed / 1e3 / n,
            "workers": workers,
            "output_hash": batch.output_hash,
        },
        "latency_microseconds": {
            "samples": len(samples),
            "p50": percentile(samples, 0.50),
            "p95": percentile(samples, 0.95),
            "p99": percentile(samples, 0.99),
            "max": max(samples) if samples else float("nan"),
        },
        "fast_path": {
            "bonds": len(plans),
            "bonds_per_second": fast_throughput,
            "speedup_vs_exact": fast_throughput / throughput if throughput else float("nan"),
            "max_price_diff": parity.get("max_clean_price_diff"),
            "max_yield_diff": parity.get("max_yield_diff"),
        },
        "cold_path_baseline": {
            "bonds": len(baseline_subset),
            "bonds_per_second": baseline_throughput,
            "speedup": throughput / baseline_throughput if baseline_throughput else float("nan"),
        },
        "scenario_pnl_paise": {
            "down_100bp": float(down_100["pnl_paise"]),
            "up_100bp": float(up_100["pnl_paise"]),
            "base_paise": float(down_100["base_paise"]),
        },
    }
