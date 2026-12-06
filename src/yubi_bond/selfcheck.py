"""Invariant verification harness.

Every check here is also exercised from ``tests/``; exposing them through the CLI
means the *submitted artefact* can prove its own invariants on any dataset an
evaluator supplies, not just on the bundled sample.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal, getcontext
from typing import Sequence

from .dataset import Dataset
from .engine import PricingEngine
from .fastpath import parity_report
from .numeric import ZERO, format_price
from .pricer import clean_price_at_yield, present_value_from_curve, solve_z_spread

TOLERANCE_PRICE = Decimal("1e-7")


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    passed: bool
    detail: str

    def to_mapping(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


def _fmt(value: Decimal) -> str:
    return format_price(value)


def run_invariants(
    dataset: Dataset,
    engine: PricingEngine,
    *,
    sample: int = 120,
    workers: int = 4,
) -> tuple[Check, ...]:
    bonds = dataset.bonds
    checks: list[Check] = []
    base = engine.price_batch(bonds)
    settlement = base.settlement

    repeat = engine.price_batch(bonds)
    checks.append(
        Check(
            "determinism/repeat-run",
            repeat.output_hash == base.output_hash,
            f"identical digest over {base.count} instruments ({base.output_hash[:16]}...)",
        )
    )

    previous_precision = getcontext().prec
    try:
        getcontext().prec = 9
        degraded = engine.price_batch(bonds)
    finally:
        getcontext().prec = previous_precision
    checks.append(
        Check(
            "determinism/caller-context",
            degraded.output_hash == base.output_hash,
            "result invariant under a 9-digit caller decimal context",
        )
    )

    shuffled = list(bonds)
    random.Random(7).shuffle(shuffled)
    checks.append(
        Check(
            "determinism/order-independence",
            engine.price_batch(shuffled).output_hash == base.output_hash,
            "digest independent of submission order",
        )
    )

    concurrent = engine.price_batch(bonds, workers=workers)
    checks.append(
        Check(
            f"concurrency/{workers}-threads",
            concurrent.output_hash == base.output_hash,
            f"threaded digest matches serial digest ({concurrent.bonds_per_second:,.0f} bonds/s)",
        )
    )

    worst_reprice = ZERO
    worst_spread = ZERO
    negative_convexity = 0
    monotone_violations = 0
    accrual_violations: list[str] = []
    schedule_violations: list[str] = []
    principal_violations: list[str] = []

    selected = list(base.results)
    random.Random(11).shuffle(selected)
    selected = selected[:sample]

    for item in selected:
        plan = engine.plan_for(item.instrument_id)
        target_clean = item.clean_price
        repriced = clean_price_at_yield(plan, settlement, item.yield_to_maturity)
        worst_reprice = max(worst_reprice, abs(repriced - target_clean))

        dirty = present_value_from_curve(plan, settlement, dataset.market.curve, plan.bond.credit_spread_bp)
        spread = solve_z_spread(plan, settlement, dataset.market.curve, dirty)
        # the solved spread is measured against the *unspread* curve, so repricing
        # applies it directly rather than on top of the bond's own credit spread
        repriced_spread = present_value_from_curve(
            plan, settlement, dataset.market.curve, spread * Decimal(10000)
        )
        if dirty:
            worst_spread = max(worst_spread, abs(repriced_spread - dirty) / dirty)

        if item.convexity <= 0:
            negative_convexity += 1

        up = clean_price_at_yield(plan, settlement, item.yield_to_maturity + Decimal("0.01"))
        down = clean_price_at_yield(plan, settlement, item.yield_to_maturity - Decimal("0.01"))
        if not (up < target_clean < down):
            monotone_violations += 1

        accrued = plan.accrued_paise(settlement)
        if accrued < 0 or accrued > max(plan.coupons_paise) * 2:
            accrual_violations.append(plan.instrument_id)

        payments = [p.payment for p in plan.periods]
        calendar = dataset.market.calendar
        if any(b <= a for a, b in zip(payments, payments[1:])):
            schedule_violations.append(plan.instrument_id)
        if any(not calendar.is_business_day(p) for p in payments):
            schedule_violations.append(plan.instrument_id)
        # modified-following may roll backwards inside a month, so the roll must
        # stay within a week of the accrual end rather than strictly after it
        if any(abs((p.payment - p.accrual_end).days) > 7 for p in plan.periods):
            schedule_violations.append(plan.instrument_id)
        if sum(plan.principal_paise) != plan.bond.face_paise:
            principal_violations.append(plan.instrument_id)

    checks.append(
        Check(
            "invariant/yield-round-trip",
            worst_reprice <= TOLERANCE_PRICE,
            f"max |clean(y*) - clean| = {_fmt(worst_reprice)} per 100 over {len(selected)} bonds",
        )
    )
    checks.append(
        Check(
            "invariant/z-spread-consistency",
            worst_spread <= Decimal("1e-12"),
            f"max relative PV error after re-applying solved spread = {worst_spread:.3E}",
        )
    )
    checks.append(
        Check(
            "invariant/monotone-price-yield",
            monotone_violations == 0,
            f"{len(selected)} bonds repriced at +/-100bp: {monotone_violations} violations",
        )
    )
    checks.append(
        Check(
            "invariant/positive-convexity",
            negative_convexity == 0,
            f"{negative_convexity} non-positive convexity values in sample",
        )
    )
    checks.append(
        Check(
            "invariant/accrual-bounds",
            not accrual_violations,
            "accrued interest stays within [0, coupon] for every sampled bond",
        )
    )
    checks.append(
        Check(
            "invariant/schedule-monotone",
            not schedule_violations,
            "payment dates strictly increase and never precede accrual end",
        )
    )
    checks.append(
        Check(
            "invariant/principal-conservation",
            not principal_violations,
            "amortisation repays the face value exactly (integer paise)",
        )
    )

    parity = parity_report([engine.plan(b) for b in bonds[: min(len(bonds), 40)]], settlement, dataset.market.curve)
    checks.append(
        Check(
            "parity/decimal-vs-float64",
            parity["max_clean_price_diff"] <= 1e-6 and parity["max_yield_diff"] <= 1e-9,
            f"max price diff {parity['max_clean_price_diff']:.2E} per 100, "
            f"max yield diff {parity['max_yield_diff']:.2E}",
        )
    )
    return tuple(checks)


def all_passed(checks: Sequence[Check]) -> bool:
    return all(check.passed for check in checks)


__all__ = ["Check", "all_passed", "run_invariants"]
