"""float64 screening backend.

The authoritative price path is decimal128. A float64 mirror is kept because a
risk system typically needs a cheap pre-trade filter before it commits to exact
numbers. The two backends are held together by an explicit parity invariant
(see ``tests/test_invariants.py::test_fast_path_parity``) rather than by trust.
"""

from __future__ import annotations

import math
from decimal import Decimal
from datetime import date
from typing import Sequence

from . import daycount
from .curve import YieldCurve
from .numeric import fraction_to_decimal, price_from_paise
from .pricer import InstrumentPlan, present_value_from_curve, solve_yield_to_maturity


def fast_dirty_price(
    plan: InstrumentPlan, settlement: date, curve: YieldCurve, spread_bp: Decimal = Decimal(0)
) -> float:
    spread = float(spread_bp) / 10000.0
    total = 0.0
    for flow in plan.future_cashflows(settlement):
        t = float(fraction_to_decimal(daycount.act_365f(settlement, flow.payment)))
        total += (
            flow.amount_paise
            * curve.df_fast(fraction_to_decimal(daycount.act_365f(curve.anchor, flow.payment)))
            * math.exp(-spread * t)
        )
    return total


def fast_yield(
    plan: InstrumentPlan, settlement: date, dirty_target: float, *, iterations: int = 80
) -> float:
    terms = [(float(t), amount) for t, amount in plan.yield_terms(settlement)]
    lo, hi = -0.95, 2.5

    def pv(y: float) -> float:
        return math.fsum(amount * math.exp(-y * t) for t, amount in terms)

    for _ in range(iterations):
        mid = 0.5 * (lo + hi)
        if pv(mid) > dirty_target:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-14:
            break
    return 0.5 * (lo + hi)


def parity_report(
    plans: Sequence[InstrumentPlan], settlement: date, curve: YieldCurve
) -> dict[str, float]:
    """Worst-case deviation between the exact and float64 backends."""
    max_price = 0.0
    max_yield = 0.0
    for plan in plans:
        exact = plan
        dirty_exact = present_value_from_curve(exact, settlement, curve, exact.bond.credit_spread_bp)
        dirty_fast = fast_dirty_price(exact, settlement, curve, exact.bond.credit_spread_bp)
        price_exact = float(price_from_paise(dirty_exact, exact.bond.face_paise))
        price_fast = dirty_fast / exact.bond.face_paise * 100.0
        max_price = max(max_price, abs(price_exact - price_fast))
        ytm_exact = solve_yield_to_maturity(exact, settlement, dirty_exact)
        ytm_fast = fast_yield(exact, settlement, dirty_fast)
        max_yield = max(max_yield, abs(float(ytm_exact) - ytm_fast))
    return {"max_clean_price_diff": max_price, "max_yield_diff": max_yield}
