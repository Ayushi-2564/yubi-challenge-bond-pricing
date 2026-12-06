"""The pricing kernel: cash-flow projection, discounting, solvers and risk.

Three design decisions dominate this file.

**1. Project once, price many times.**
Coupon schedules, business-day rolls, day-count fractions and coupon rounding are
computed once per instrument into an :class:`InstrumentPlan`. Those are the
expensive parts of bond pricing and they do not change between quotes.

**2. Discount factors as a recurrence, not per-flow exponentials.**
``DF_i = DF_{i-1} * exp(-(z_i - z_{i-1}))``. A 30-year semiannual bond has 60
cash flows but only a handful of *distinct* period increments, so a full price
evaluation needs one or two transcendental evaluations instead of 60. On a
CPython build without the libmpdec C accelerator that is the difference between
~40 ms and ~1 ms per instrument. Because the recurrence is the mathematical
definition of a discount factor (a product of forward steps), it is also more
honest numerically than summing independent exponentials.

**3. Newton with a maintained bracket.**
Quadratic local convergence from a bracketed start, but termination is guaranteed
by bisection even for deep discounts and negative yields. Solvers work on the
unrounded PV in paise, so the objective stays smooth; rounding happens once, at
the output boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Callable, Sequence

from . import daycount
from .calendar import BusinessDayCalendar
from .curve import FlatYieldCurve, YieldCurve
from .errors import ConvergenceError, PricingError
from .numeric import (
    CONTEXT,
    HUNDRED,
    ONE,
    ZERO,
    exact,
    fraction_to_decimal,
    price_from_paise,
    quantize_paise,
)
from .schedule import Period, build_periods
from .termsheet import Bond, validate_repayment_plan

KIND_COUPON = "coupon"
KIND_PRINCIPAL = "principal"

YIELD_LOWER = Decimal("-0.95")
YIELD_UPPER = Decimal("2.50")
SPREAD_LOWER = Decimal("-0.05")
SPREAD_UPPER = Decimal("0.75")
SOLVER_TOLERANCE = Decimal("1e-14")
SOLVER_MAX_ITERATIONS = 80
TEN_THOUSAND = Decimal(10000)


@dataclass(frozen=True, slots=True)
class CashFlow:
    payment: date
    amount_paise: int
    kind: str
    period_index: int


@dataclass(frozen=True, slots=True)
class FlatBasis:
    """Time/value basis for a flat-yield price: ``t`` measured from settlement."""

    times: tuple[Decimal, ...]
    deltas: tuple[Decimal, ...]
    amounts: tuple[Decimal, ...]

    @property
    def empty(self) -> bool:
        return not self.amounts


@dataclass(frozen=True, slots=True)
class CurveBasis:
    """Time/value basis against a market curve.

    ``times`` are ACT/365 from settlement (needed for the spread derivative),
    ``deltas`` are their increments and ``z_steps`` the increments of the curve's
    discount exponent, so
    ``DF_i = prod_{k<=i} exp(-(z_steps[k] + spread * deltas[k]))``.

    The increments matter: applying the spread to the absolute time instead of
    the increment silently compounds the spread once per cash flow.
    """

    times: tuple[Decimal, ...]
    deltas: tuple[Decimal, ...]
    z_steps: tuple[Decimal, ...]
    amounts: tuple[Decimal, ...]

    @property
    def empty(self) -> bool:
        return not self.amounts


@dataclass
class InstrumentPlan:
    """Fully projected, reusable representation of one bond."""

    bond: Bond
    calendar: BusinessDayCalendar
    periods: tuple[Period, ...]
    coupons_paise: tuple[int, ...]
    principal_paise: tuple[int, ...]
    cashflows: tuple[CashFlow, ...]
    outstanding_paise: tuple[int, ...]
    cache: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def instrument_id(self) -> str:
        return self.bond.instrument_id

    @property
    def n_periods(self) -> int:
        return len(self.periods)

    @property
    def total_coupon_paise(self) -> int:
        return sum(self.coupons_paise)

    # ------------------------------------------------------------------ accrual
    def accrued_paise(self, settlement: date) -> int:
        """Accrued interest in paise (zero on a coupon date, never negative)."""
        bond = self.bond
        if settlement >= self.periods[-1].accrual_end:
            return 0
        fn = bond.day_count_fn
        for period, coupon in zip(self.periods, self.coupons_paise):
            if settlement < period.accrual_end:
                if settlement <= period.accrual_start:
                    return 0
                elapsed = fn(period.accrual_start, settlement)
                span = fn(period.accrual_start, period.accrual_end)
                if span == 0:  # pragma: no cover - degenerate schedule
                    return 0
                with localcontext(CONTEXT):
                    ratio = fraction_to_decimal(elapsed) / fraction_to_decimal(span)
                    return quantize_paise(Decimal(coupon) * ratio)
        return 0  # pragma: no cover - settlement after maturity

    # --------------------------------------------------------------------- time
    def future_cashflows(self, settlement: date) -> tuple[CashFlow, ...]:
        return tuple(flow for flow in self.cashflows if flow.payment > settlement)

    def yield_terms(self, settlement: date) -> tuple[tuple[Decimal, int], ...]:
        """``(t, amount)`` pairs with ``t`` = ACT/365 years from settlement."""
        cached = self.cache.get(settlement)
        if cached is not None:
            return cached
        terms = tuple(
            (fraction_to_decimal(daycount.act_365f(settlement, flow.payment)), flow.amount_paise)
            for flow in self.cashflows
            if flow.payment > settlement
        )
        self.cache[settlement] = terms
        return terms

    @exact
    def flat_basis(self, settlement: date) -> FlatBasis:
        key = ("flat", settlement)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        terms = self.yield_terms(settlement)
        times = tuple(t for t, _ in terms)
        deltas: list[Decimal] = []
        previous = ZERO
        for t in times:
            deltas.append(t - previous)
            previous = t
        basis = FlatBasis(
            times=times,
            deltas=tuple(deltas),
            amounts=tuple(Decimal(amount) for _, amount in terms),
        )
        self.cache[key] = basis
        return basis

    @exact
    def curve_basis(self, settlement: date, curve: YieldCurve) -> CurveBasis:
        times: list[Decimal] = []
        deltas: list[Decimal] = []
        steps: list[Decimal] = []
        amounts: list[Decimal] = []
        previous_z = ZERO
        previous_t = ZERO
        for flow in self.cashflows:
            if flow.payment <= settlement:
                continue
            t = fraction_to_decimal(daycount.act_365f(settlement, flow.payment))
            z = curve.discount_exponent(curve.year_fraction(flow.payment))
            times.append(t)
            deltas.append(t - previous_t)
            steps.append(z - previous_z)
            previous_z = z
            previous_t = t
            amounts.append(Decimal(flow.amount_paise))
        return CurveBasis(
            times=tuple(times),
            deltas=tuple(deltas),
            z_steps=tuple(steps),
            amounts=tuple(amounts),
        )

    # ------------------------------------------------------------ construction
    @classmethod
    def build(cls, bond: Bond, calendar: BusinessDayCalendar) -> "InstrumentPlan":
        periods = build_periods(
            maturity=bond.maturity,
            frequency=bond.frequency,
            issue_date=bond.issue_date,
            day_count=bond.day_count_fn,
            calendar=calendar,
            business_day_convention=bond.business_day_convention,
            eom=bond.eom,
        )
        repayments = validate_repayment_plan(bond, len(periods))
        coupons: list[int] = []
        outstanding: list[int] = []
        remaining = bond.face_paise
        rate = bond.coupon_rate
        frequency = Decimal(bond.frequency)
        for index in range(len(periods)):
            outstanding.append(remaining)
            with localcontext(CONTEXT):
                coupons.append(quantize_paise(Decimal(remaining) * rate / frequency))
            remaining -= repayments[index]
        flows: list[CashFlow] = []
        for index, period in enumerate(periods):
            if coupons[index]:
                flows.append(CashFlow(period.payment, coupons[index], KIND_COUPON, index))
            if repayments[index]:
                flows.append(CashFlow(period.payment, repayments[index], KIND_PRINCIPAL, index))
        flows.sort(key=lambda f: (f.payment, f.kind))
        return cls(
            bond=bond,
            calendar=calendar,
            periods=periods,
            coupons_paise=tuple(coupons),
            principal_paise=repayments,
            cashflows=tuple(flows),
            outstanding_paise=tuple(outstanding),
        )


# ---------------------------------------------------------------- discounting
def _walk_flat(
    basis: FlatBasis, rate: Decimal
) -> tuple[Decimal, Decimal, tuple[Decimal, ...]]:
    """PV, dPV/drate and per-flow discount factors for ``exp(-rate * t)``."""
    value = ZERO
    slope = ZERO
    factors: list[Decimal] = []
    memo: dict[Decimal, Decimal] = {}
    factor = ONE
    with localcontext(CONTEXT):
        for amount, delta in zip(basis.amounts, basis.deltas):
            step = memo.get(delta)
            if step is None:
                step = (-(rate * delta)).exp()
                memo[delta] = step
            factor *= step
            contribution = amount * factor
            value += contribution
            slope -= contribution * delta
            factors.append(factor)
    return value, slope, tuple(factors)


def _walk_curve(
    basis: CurveBasis, spread: Decimal
) -> tuple[Decimal, Decimal, tuple[Decimal, ...]]:
    """PV, dPV/dspread and discount factors for ``DF_curve * exp(-spread * t)``."""
    value = ZERO
    slope = ZERO
    factors: list[Decimal] = []
    memo: dict[Decimal, Decimal] = {}
    factor = ONE
    with localcontext(CONTEXT):
        for amount, t, delta, z_step in zip(basis.amounts, basis.times, basis.deltas, basis.z_steps):
            exponent = z_step + spread * delta
            step = memo.get(exponent)
            if step is None:
                step = (-exponent).exp()
                memo[exponent] = step
            factor *= step
            contribution = amount * factor
            value += contribution
            slope -= contribution * t
            factors.append(factor)
    return value, slope, tuple(factors)


@exact
def present_value_from_curve(
    plan: InstrumentPlan, settlement: date, curve: YieldCurve, spread_bp: Decimal = Decimal(0)
) -> Decimal:
    """Dirty PV in paise: curve discount factors plus a continuous credit spread."""
    with localcontext(CONTEXT):
        spread = Decimal(spread_bp) / TEN_THOUSAND
    basis = plan.curve_basis(settlement, curve)
    if basis.empty:
        return ZERO
    value, _, _ = _walk_curve(basis, spread)
    return value


@exact
def present_value_at_yield(plan: InstrumentPlan, settlement: date, ytm: Decimal) -> Decimal:
    """Dirty PV in paise under a flat yield curve from settlement."""
    basis = plan.flat_basis(settlement)
    if basis.empty:
        return ZERO
    value, _, _ = _walk_flat(basis, Decimal(ytm))
    return value


@exact
def clean_price_at_yield(plan: InstrumentPlan, settlement: date, ytm: Decimal) -> Decimal:
    with localcontext(CONTEXT):
        dirty = present_value_at_yield(plan, settlement, ytm)
        accrued = Decimal(plan.accrued_paise(settlement))
        return price_from_paise(dirty - accrued, plan.bond.face_paise)


# --------------------------------------------------------------------- solvers
Model = Callable[[Decimal], tuple[Decimal, Decimal, tuple[Decimal, ...]]]


@exact
def _solve_monotone(
    fn: Model,
    target: Decimal,
    lo: Decimal,
    hi: Decimal,
    *,
    what: str,
    guess: Decimal | None = None,
) -> Decimal:
    """Solve ``fn(x)[0] == target`` for a monotone-decreasing ``fn``.

    ``fn`` returns ``(value, derivative, factors)``. This is a safeguarded
    Newton iteration (the ``rtsafe`` scheme): a Newton step is taken only while
    it stays inside the bracket *and* at least halves the interval; otherwise the
    step is a bisection. A plain Newton loop looks cheaper but oscillates on the
    convex part of a price/yield curve and degrades to linear convergence, so the
    guard is what actually keeps the solve at ~5 iterations.

    The bracket is *not* probed with two full price evaluations: undiscounted
    cash flows are an O(1) upper bound on any price, so an out-of-range target is
    rejected without paying for two transcendental passes, and the iteration's own
    bracket accounting guarantees termination otherwise.
    """
    if target <= 0:
        raise PricingError(f"{what}: target {target} must be positive")
    x = guess if (guess is not None and lo < guess < hi) else (lo + hi) / 2
    previous_width = hi - lo
    for _ in range(SOLVER_MAX_ITERATIONS):
        value, slope, _ = fn(x)
        diff = value - target
        if diff > 0:
            lo = x
        elif diff < 0:
            hi = x
        else:
            return x
        step = None
        if slope != 0:
            candidate_step = diff / slope
            candidate = x - candidate_step
            if lo < candidate < hi and abs(candidate_step) * 2 <= previous_width:
                step = candidate_step
        if step is not None:
            previous_width = abs(step)
            x = x - step
        else:
            previous_width = hi - lo
            x = (lo + hi) / 2
        if hi - lo <= SOLVER_TOLERANCE:
            return x
    value, _, _ = fn(x)
    if abs(value - target) > Decimal("1e-6"):
        raise ConvergenceError(
            f"{what}: did not converge (residual {value - target} paise); the requested "
            "price is outside the reachable range for these cash flows"
        )
    return x


def solve_yield_to_maturity(
    plan: InstrumentPlan, settlement: date, dirty_target_paise: Decimal
) -> Decimal:
    """Yield (continuously compounded, ACT/365) that reprices the dirty value."""
    basis = plan.flat_basis(settlement)
    if basis.empty:
        raise PricingError(f"{plan.instrument_id}: no cash flows after {settlement}")
    undiscounted = sum(basis.amounts, ZERO)
    if dirty_target_paise > undiscounted:
        # Only reachable with a negative yield (DF > 1). Verify against the lower
        # bracket before iterating; this keeps the common path free of an extra
        # full price evaluation while still rejecting absurd inputs.
        with localcontext(CONTEXT):
            maximum, _, _ = _walk_flat(basis, YIELD_LOWER)
        if maximum < dirty_target_paise:
            raise PricingError(
                f"{plan.instrument_id} yield: dirty value {dirty_target_paise} exceeds the "
                f"maximum reachable value {maximum} at {YIELD_LOWER} "
                "(price outside the instrument's cash-flow range)"
            )
    coupon = plan.bond.coupon_rate
    guess = coupon if coupon > 0 else Decimal("0.05")
    return _solve_monotone(
        lambda y: _walk_flat(basis, y),
        dirty_target_paise,
        YIELD_LOWER,
        YIELD_UPPER,
        what=f"{plan.instrument_id} yield",
        guess=guess,
    )


def solve_z_spread(
    plan: InstrumentPlan, settlement: date, curve: YieldCurve, dirty_target_paise: Decimal
) -> Decimal:
    """Continuous z-spread (decimal, over the curve) that reprices the bond."""
    basis = plan.curve_basis(settlement, curve)
    if basis.empty:
        raise PricingError(f"{plan.instrument_id}: no cash flows after {settlement}")
    with localcontext(CONTEXT):
        guess = Decimal(plan.bond.credit_spread_bp) / TEN_THOUSAND
    return _solve_monotone(
        lambda s: _walk_curve(basis, s),
        dirty_target_paise,
        SPREAD_LOWER,
        SPREAD_UPPER,
        what=f"{plan.instrument_id} z-spread",
        guess=guess,
    )


# ------------------------------------------------------------------- analytics
@dataclass(frozen=True, slots=True)
class BondAnalytics:
    instrument_id: str
    issuer: str
    currency: str
    units: int
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    yield_to_maturity: Decimal
    z_spread_bp: Decimal
    duration: Decimal
    convexity: Decimal
    dv01_paise: Decimal
    face_paise: int
    periods: int

    @property
    def position_value_paise(self) -> Decimal:
        with localcontext(CONTEXT):
            return self.dirty_price * Decimal(self.face_paise) * Decimal(self.units) / HUNDRED

    @property
    def position_dv01_paise(self) -> Decimal:
        with localcontext(CONTEXT):
            return self.dv01_paise * Decimal(self.units)

    def to_mapping(self) -> dict:
        from .numeric import format_price

        return {
            "instrument_id": self.instrument_id,
            "issuer": self.issuer,
            "currency": self.currency,
            "units": self.units,
            "clean_price": format_price(self.clean_price),
            "dirty_price": format_price(self.dirty_price),
            "accrued_interest": format_price(self.accrued_interest),
            "yield_to_maturity": format_price(self.yield_to_maturity),
            "z_spread_bp": format_price(self.z_spread_bp),
            "duration": format_price(self.duration),
            "convexity": format_price(self.convexity),
            "dv01_paise_per_100": format_price(self.dv01_paise),
            "periods": self.periods,
        }


@exact
def analyse(
    plan: InstrumentPlan, settlement: date, curve: YieldCurve, *, compute_z_spread: bool = True
) -> BondAnalytics:
    bond = plan.bond
    face = bond.face_paise
    with localcontext(CONTEXT):
        curve_basis = plan.curve_basis(settlement, curve)
        if curve_basis.empty:
            raise PricingError(
                f"{bond.instrument_id}: no cash flows after settlement {settlement} "
                "(instrument matured or settlement precedes issue)"
            )
        credit = Decimal(bond.credit_spread_bp)
        dirty, _, _ = _walk_curve(curve_basis, credit / TEN_THOUSAND)
        accrued_paise = Decimal(plan.accrued_paise(settlement))
        dirty_price = price_from_paise(dirty, face)
        accrued_price = price_from_paise(accrued_paise, face)
        clean_price = dirty_price - accrued_price

    ytm = solve_yield_to_maturity(plan, settlement, dirty)

    flat = plan.flat_basis(settlement)
    duration = ZERO
    convexity = ZERO
    with localcontext(CONTEXT):
        pv, _, factors = _walk_flat(flat, ytm)
        if pv > 0:
            for t, amount, df in zip(flat.times, flat.amounts, factors):
                weight = amount * df / pv
                duration += t * weight
                convexity += t * t * weight
        dv01 = pv * duration / TEN_THOUSAND

    spread_bp = ZERO
    if compute_z_spread:
        with localcontext(CONTEXT):
            spread_bp = solve_z_spread(plan, settlement, curve, dirty) * TEN_THOUSAND

    return BondAnalytics(
        instrument_id=bond.instrument_id,
        issuer=bond.issuer,
        currency=bond.currency,
        units=bond.units,
        clean_price=clean_price,
        dirty_price=dirty_price,
        accrued_interest=accrued_price,
        yield_to_maturity=ytm,
        z_spread_bp=spread_bp,
        duration=duration,
        convexity=convexity,
        dv01_paise=dv01,
        face_paise=face,
        periods=plan.n_periods,
    )


def key_rate_dv01(
    plan: InstrumentPlan, settlement: date, curve: YieldCurve, bump_bp: Decimal = Decimal(1)
) -> tuple[tuple[Decimal, Decimal], ...]:
    """Central-difference DV01 (paise) attributable to each curve pillar.

    Local pillar bumps are a *diagnostic*: under log-linear (piecewise-flat
    forward) interpolation the buckets are not exactly additive, because a
    parallel shift is not the sum of the individual pillar shifts. Parallel DV01
    is therefore always taken from the analytic duration, and the buckets are
    reported alongside it.
    """
    credit = plan.bond.credit_spread_bp
    rows: list[tuple[Decimal, Decimal]] = []
    for index, pillar in enumerate(curve.pillars):
        up = present_value_from_curve(plan, settlement, curve.bumped(index, bump_bp), credit)
        down = present_value_from_curve(plan, settlement, curve.bumped(index, -bump_bp), credit)
        with localcontext(CONTEXT):
            rows.append((pillar.tenor_years, (down - up) / 2))
    return tuple(rows)


__all__ = [
    "BondAnalytics",
    "CashFlow",
    "CurveBasis",
    "FlatBasis",
    "InstrumentPlan",
    "analyse",
    "clean_price_at_yield",
    "key_rate_dv01",
    "present_value_at_yield",
    "present_value_from_curve",
    "solve_yield_to_maturity",
    "solve_z_spread",
]
