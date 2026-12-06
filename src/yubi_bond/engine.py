"""Batch pricing engine: planning, pricing, aggregation, determinism hashing."""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Iterable, Sequence

from .curve import YieldCurve
from .dataset import Dataset, MarketData
from .errors import PricingError
from .numeric import CONTEXT, HUNDRED, ZERO, exact, format_price
from .pricer import BondAnalytics, InstrumentPlan, analyse, key_rate_dv01, present_value_from_curve
from .termsheet import Bond


@dataclass(frozen=True, slots=True)
class PortfolioSummary:
    positions: int
    market_value_paise: Decimal
    clean_value_paise: Decimal
    dv01_paise: Decimal
    weighted_duration: Decimal
    weighted_yield: Decimal

    def to_mapping(self) -> dict:
        return {
            "positions": self.positions,
            "market_value_paise": format_price(self.market_value_paise),
            "clean_value_paise": format_price(self.clean_value_paise),
            "dv01_paise": format_price(self.dv01_paise),
            "weighted_duration": format_price(self.weighted_duration),
            "weighted_yield": format_price(self.weighted_yield),
        }


@dataclass(frozen=True, slots=True)
class BatchResult:
    settlement: date
    results: tuple[BondAnalytics, ...]
    elapsed_ns: int
    output_hash: str
    portfolio: PortfolioSummary
    failures: tuple[tuple[str, str], ...] = ()

    @property
    def count(self) -> int:
        return len(self.results)

    @property
    def periods_total(self) -> int:
        return sum(item.periods for item in self.results)

    @property
    def bonds_per_second(self) -> float:
        return self.count / (self.elapsed_ns / 1e9) if self.elapsed_ns else float("inf")

    def to_mapping(self) -> dict:
        return {
            "settlement": self.settlement.isoformat(),
            "count": self.count,
            "elapsed_ns": self.elapsed_ns,
            "bonds_per_second": round(self.bonds_per_second, 2),
            "output_hash": self.output_hash,
            "failures": [{"instrument_id": key, "error": message} for key, message in self.failures],
            "portfolio": self.portfolio.to_mapping(),
            "bonds": [item.to_mapping() for item in self.results],
        }


def result_digest(results: Iterable[BondAnalytics]) -> str:
    """Stable SHA-256 over the canonical result set (order independent)."""
    digest = hashlib.sha256()
    for item in sorted(results, key=lambda r: r.instrument_id):
        digest.update(
            "|".join(
                [
                    item.instrument_id,
                    format_price(item.clean_price),
                    format_price(item.dirty_price),
                    format_price(item.accrued_interest),
                    format_price(item.yield_to_maturity),
                    format_price(item.z_spread_bp),
                    format_price(item.duration),
                    format_price(item.convexity),
                    format_price(item.dv01_paise),
                ]
            ).encode("ascii")
        )
        digest.update(b"\n")
    return digest.hexdigest()


class PricingEngine:
    """Owns the curve, the calendar and the instrument plans."""

    def __init__(self, market: MarketData, *, compute_z_spread: bool = True) -> None:
        self.market = market
        self.compute_z_spread = compute_z_spread
        self._plans: dict[str, InstrumentPlan] = {}
        self._settlement = market.settlement()

    # ------------------------------------------------------------------ loading
    def plan(self, bond: Bond) -> InstrumentPlan:
        cached = self._plans.get(bond.instrument_id)
        if cached is not None and cached.bond == bond:
            return cached
        plan = InstrumentPlan.build(bond, self.market.calendar)
        self._plans[bond.instrument_id] = plan
        return plan

    def preload(self, bonds: Sequence[Bond]) -> None:
        for bond in bonds:
            self.plan(bond)

    def load(self, dataset: Dataset) -> None:
        self.preload(dataset.bonds)

    @property
    def settlement(self) -> date:
        return self._settlement

    # ------------------------------------------------------------------ pricing
    def plan_for(self, instrument_id: str) -> InstrumentPlan:
        try:
            return self._plans[instrument_id]
        except KeyError as exc:  # pragma: no cover - callers preload
            raise PricingError(f"unknown instrument {instrument_id!r}") from exc

    def price(self, bond: Bond | str, settlement: date | None = None) -> BondAnalytics:
        if isinstance(bond, str):
            plan = self.plan_for(bond)
        else:
            plan = self.plan(bond)
        return analyse(
            plan,
            settlement or self.settlement,
            self.market.curve,
            compute_z_spread=self.compute_z_spread,
        )

    def price_batch(
        self,
        bonds: Sequence[Bond],
        settlement: date | None = None,
        *,
        workers: int = 1,
        on_error: str = "raise",
    ) -> BatchResult:
        if on_error not in ("raise", "skip"):
            raise ValueError("on_error must be 'raise' or 'skip'")
        when = settlement or self.settlement
        plans = [self.plan(bond) for bond in bonds]
        curve = self.market.curve
        z_spread = self.compute_z_spread

        def price_one(plan: InstrumentPlan):
            # A single unpriceable instrument must not take the batch down: the
            # outcome is returned as data and decided by `on_error` below. This
            # also keeps the threaded path safe, since exceptions raised inside a
            # ThreadPoolExecutor map iterator close the whole iterator.
            try:
                return analyse(plan, when, curve, compute_z_spread=z_spread), None
            except PricingError as exc:
                return None, str(exc)

        started = time.perf_counter_ns()
        if workers <= 1 or len(plans) < 8:
            outcomes = [price_one(plan) for plan in plans]
        else:
            # Deterministic parallel map: results are assembled in submission order.
            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(price_one, plans))
        elapsed = time.perf_counter_ns() - started

        results: list[BondAnalytics] = []
        failures: list[tuple[str, str]] = []
        for plan, (item, error) in zip(plans, outcomes):
            if item is None:
                if on_error == "raise":
                    raise PricingError(f"{plan.instrument_id}: {error}")
                failures.append((plan.instrument_id, error or "unknown pricing error"))
                continue
            results.append(item)
        return BatchResult(
            settlement=when,
            results=tuple(results),
            elapsed_ns=elapsed,
            output_hash=result_digest(results),
            portfolio=summarise(results),
            failures=tuple(failures),
        )

    # ---------------------------------------------------------------- scenarios
    def portfolio_pv(self, bonds: Sequence[Bond], curve: YieldCurve, settlement: date | None = None) -> Decimal:
        when = settlement or self.settlement
        total = ZERO
        with localcontext(CONTEXT):
            for bond in bonds:
                plan = self.plan(bond)
                dirty = present_value_from_curve(plan, when, curve, bond.credit_spread_bp)
                total += dirty * Decimal(bond.units)
        return total

    @exact
    def scenario_pnl(self, bonds: Sequence[Bond], bp: Decimal) -> dict[str, Decimal]:
        """Aggregate mark-to-market change under a parallel curve shift."""
        base_curve = self.market.curve
        base = self.portfolio_pv(bonds, base_curve)
        shifted = self.portfolio_pv(bonds, base_curve.shifted(bp))
        with localcontext(CONTEXT):
            return {
                "shift_bp": bp,
                "base_paise": base,
                "shifted_paise": shifted,
                "pnl_paise": shifted - base,
                "pnl_pct": (shifted - base) / base * HUNDRED if base else ZERO,
            }

    def key_rate_profile(self, bond: Bond, settlement: date | None = None):
        plan = self.plan(bond)
        return key_rate_dv01(plan, settlement or self.settlement, self.market.curve)


def summarise(results: Sequence[BondAnalytics]) -> PortfolioSummary:
    market_value = ZERO
    clean_value = ZERO
    dv01 = ZERO
    duration_weight = ZERO
    yield_weight = ZERO
    with localcontext(CONTEXT):
        for item in results:
            value = item.position_value_paise
            market_value += value
            clean_value += item.clean_price * Decimal(item.face_paise) * Decimal(item.units) / HUNDRED
            dv01 += item.position_dv01_paise
            duration_weight += value * item.duration
            yield_weight += value * item.yield_to_maturity
        weighted_duration = duration_weight / market_value if market_value else ZERO
        weighted_yield = yield_weight / market_value if market_value else ZERO
    return PortfolioSummary(
        positions=len(results),
        market_value_paise=market_value,
        clean_value_paise=clean_value,
        dv01_paise=dv01,
        weighted_duration=weighted_duration,
        weighted_yield=weighted_yield,
    )
