"""Zero-coupon yield curve: exact discounting with explicit interpolation.

The curve is stored as continuously-compounded zero rates on a tenor grid.
Two interpolation schemes are supported:

``log_linear_df``  (default)
    Linear in ``z(t) = r(t) * t``, i.e. **piecewise-flat instantaneous
    forwards** with flat-forward extrapolation. This is the market-standard
    shape-preserving choice: it cannot produce negative forwards inside the
    pillar range and discount factors stay monotone.

``linear_zero``
    Linear in the zero rate itself; C0 but not forward-continuous, kept for
    spreadsheets/legacy parity checks.

Every discount factor is computed with ``Decimal.exp`` inside a fixed 34-digit
context, so results do not depend on the host's libm.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Iterable, Sequence

from .calendar import BusinessDayCalendar
from .errors import ValidationError
from .numeric import CONTEXT, ONE, ZERO, as_decimal, exact, fraction_to_decimal
from . import daycount

INTERPOLATIONS = ("log_linear_df", "linear_zero")


@dataclass(frozen=True, slots=True)
class Pillar:
    tenor_years: Decimal
    rate: Decimal

    @classmethod
    def from_mapping(cls, payload) -> "Pillar":
        try:
            tenor = as_decimal(payload["tenor_years"])
            rate = as_decimal(payload["rate"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(f"invalid curve pillar {payload!r}") from exc
        if tenor <= 0:
            raise ValidationError("curve pillar tenor must be positive")
        return cls(tenor, rate)


class YieldCurve:
    """Immutable zero curve with a per-instance discount-factor cache."""

    __slots__ = ("anchor", "pillars", "interpolation", "label", "_nodes", "_cache", "_fast_cache")

    def __init__(
        self,
        anchor: date,
        pillars: Sequence[Pillar],
        *,
        interpolation: str = "log_linear_df",
        label: str = "zero-curve",
    ) -> None:
        if not pillars:
            raise ValidationError("curve needs at least one pillar")
        ordered = tuple(sorted(pillars, key=lambda p: p.tenor_years))
        tenors = [p.tenor_years for p in ordered]
        if len(set(tenors)) != len(tenors):
            raise ValidationError("duplicate curve pillar tenor")
        if interpolation not in INTERPOLATIONS:
            raise ValidationError(
                f"interpolation must be one of {INTERPOLATIONS}, got {interpolation!r}"
            )
        self.anchor = anchor
        self.pillars = ordered
        self.interpolation = interpolation
        self.label = label
        if interpolation == "log_linear_df":
            self._nodes: tuple[tuple[Decimal, Decimal], ...] = ((ZERO, ZERO),) + tuple(
                (p.tenor_years, p.rate * p.tenor_years) for p in ordered
            )
        else:
            self._nodes = tuple((p.tenor_years, p.rate) for p in ordered)
        self._cache: dict[Decimal, Decimal] = {}
        self._fast_cache: dict[Decimal, float] = {}

    # ---------------------------------------------------------------- internals
    def _cumulative(self, t: Decimal) -> Decimal:
        """``z(t)``: continuously-compounded growth exponent (``-ln DF``)."""
        with localcontext(CONTEXT):
            nodes = self._nodes
            if t <= nodes[0][0]:
                if self.interpolation == "log_linear_df":
                    slope = nodes[1][1] / nodes[1][0]
                    return slope * t
                return nodes[0][1] * t
            if t >= nodes[-1][0]:
                if self.interpolation == "log_linear_df":
                    t0, z0 = nodes[-2]
                    t1, z1 = nodes[-1]
                    slope = (z1 - z0) / (t1 - t0)
                    return z1 + slope * (t - t1)
                return nodes[-1][1] * t
            for (t0, z0), (t1, z1) in zip(nodes, nodes[1:]):
                if t0 <= t <= t1:
                    if t1 == t0:  # pragma: no cover - tenors are unique
                        return z1
                    weight = (t - t0) / (t1 - t0)
                    return z0 + (z1 - z0) * weight
            raise AssertionError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------ public
    def discount_exponent(self, t: Decimal) -> Decimal:
        """``z(t) = -ln DF(t)``, the quantity the pricing kernel recursions on."""
        return self._cumulative(t)

    @exact
    def zero_rate_at(self, t: Decimal) -> Decimal:
        """Continuously-compounded zero rate at year fraction ``t``."""
        if t == 0:
            return self.zero_rate_at(Decimal("0.0000000001"))
        with localcontext(CONTEXT):
            return self._cumulative(t) / t

    def df_at(self, t: Decimal) -> Decimal:
        cached = self._cache.get(t)
        if cached is not None:
            return cached
        with localcontext(CONTEXT):
            value = (-self._cumulative(t)).exp()
        self._cache[t] = value
        return value

    def df_fast(self, t: Decimal) -> float:
        """float64 mirror of :meth:`df_at` for the screening backend."""
        import math

        cached = self._fast_cache.get(t)
        if cached is not None:
            return cached
        value = math.exp(-float(self._cumulative(t)))
        self._fast_cache[t] = value
        return value

    @exact
    def year_fraction(self, when: date) -> Decimal:
        return fraction_to_decimal(daycount.act_365f(self.anchor, when))

    def df(self, when: date) -> Decimal:
        return self.df_at(self.year_fraction(when))

    def shifted(self, bp: Decimal, *, label: str | None = None) -> "YieldCurve":
        delta = as_decimal(bp) / Decimal(10000)
        return YieldCurve(
            self.anchor,
            [Pillar(p.tenor_years, p.rate + delta) for p in self.pillars],
            interpolation=self.interpolation,
            label=label or f"{self.label}{'+' if delta >= 0 else ''}{bp}bp",
        )

    def bumped(self, index: int, bp: Decimal) -> "YieldCurve":
        if not 0 <= index < len(self.pillars):
            raise IndexError(index)
        target = self.pillars[index].tenor_years
        delta = as_decimal(bp) / Decimal(10000)
        return YieldCurve(
            self.anchor,
            [
                Pillar(p.tenor_years, p.rate + delta if p.tenor_years == target else p.rate)
                for p in self.pillars
            ],
            interpolation=self.interpolation,
            label=f"{self.label}-krd{target}",
        )

    @property
    def tenors(self) -> tuple[Decimal, ...]:
        return tuple(p.tenor_years for p in self.pillars)

    @exact
    def forward_rate(self, start: Decimal, end: Decimal) -> Decimal:
        with localcontext(CONTEXT):
            return (self._cumulative(end) - self._cumulative(start)) / (end - start)

    def to_mapping(self) -> dict:
        return {
            "anchor": self.anchor.isoformat(),
            "interpolation": self.interpolation,
            "label": self.label,
            "pillars": [
                {"tenor_years": str(p.tenor_years), "rate": str(p.rate)} for p in self.pillars
            ],
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"YieldCurve({self.label}, {len(self.pillars)} pillars, {self.interpolation})"


class FlatYieldCurve:
    """Flat continuously-compounded yield from the settlement date.

    This is the definition of yield-to-maturity used by the engine:
    ``DF(t) = exp(-y * t)`` with ``t`` measured in ACT/365 years from
    settlement. It is a *pricing assumption*, not a market curve.
    """

    __slots__ = ("yield_rate", "_cache", "_fast_cache")

    def __init__(self, yield_rate: Decimal) -> None:
        self.yield_rate = as_decimal(yield_rate)
        self._cache: dict[Decimal, Decimal] = {}
        self._fast_cache: dict[Decimal, float] = {}

    def df_at(self, t: Decimal) -> Decimal:
        cached = self._cache.get(t)
        if cached is not None:
            return cached
        with localcontext(CONTEXT):
            value = (-(self.yield_rate * t)).exp()
        self._cache[t] = value
        return value

    def df_fast(self, t: Decimal) -> float:
        import math

        cached = self._fast_cache.get(t)
        if cached is not None:
            return cached
        value = math.exp(-float(self.yield_rate) * float(t))
        self._fast_cache[t] = value
        return value

    def __repr__(self) -> str:  # pragma: no cover
        return f"FlatYieldCurve({self.yield_rate})"


def build_calendar(spec: str | Iterable[str] | None) -> BusinessDayCalendar:
    if spec is None:
        return BusinessDayCalendar.us_sifma()
    if isinstance(spec, str):
        key = spec.strip().upper()
        if key in ("US", "US-SIFMA", "SIFMA"):
            return BusinessDayCalendar.us_sifma()
        if key in ("IN", "IN-NSE", "NSE"):
            return BusinessDayCalendar.india_nse()
        if key in ("NONE", "NULL", ""):
            return BusinessDayCalendar(frozenset(), "none")
        raise ValidationError(f"unknown calendar {spec!r}")
    return BusinessDayCalendar.from_dates(spec)
