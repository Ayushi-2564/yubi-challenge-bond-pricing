"""Price elasticity of demand and inventory-aware quoting.

The brief asks the engine to reason about *price elasticity of demand*. We model
a constant-elasticity (iso-elastic) demand curve for an issue

    q(p) = q0 * (p / p0) ** (-e),        e > 0

so that the own-price elasticity ``-(dq/dp)(p/q)`` is exactly ``e``. The
inverse demand curve is ``p(q) = p0 * (q / q0) ** (-1/e)``, which gives a closed
form for the price impact of absorbing a block of supply:

    p*(Q) / p0 = (Q / q0) ** (-1/e)

This is deliberately analytic rather than fitted: it is a *scenario* primitive,
and its invariants (zero impact as ``e`` grows, monotone impact in size) are
provable, which is what makes it testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext

from .errors import ValidationError
from .numeric import CONTEXT, HUNDRED, ONE, ZERO, as_decimal, exact, format_decimal


@dataclass(frozen=True, slots=True)
class DemandCurve:
    """Iso-elastic demand for one issue: ``q0`` units tradeable at ``p0``."""

    reference_price: Decimal
    reference_quantity: Decimal
    elasticity: Decimal

    def __post_init__(self) -> None:
        if self.reference_price <= 0:
            raise ValidationError("reference_price must be positive")
        if self.reference_quantity <= 0:
            raise ValidationError("reference_quantity must be positive")
        if self.elasticity <= 0:
            raise ValidationError("elasticity must be positive")

    @exact
    def quantity(self, price: Decimal) -> Decimal:
        with localcontext(CONTEXT):
            return self.reference_quantity * (as_decimal(price) / self.reference_price) ** (
                -self.elasticity
            )

    @exact
    def price_for_quantity(self, quantity: Decimal) -> Decimal:
        if quantity <= 0:
            raise ValidationError("quantity must be positive")
        with localcontext(CONTEXT):
            return self.reference_price * (as_decimal(quantity) / self.reference_quantity) ** (
                ONE / -self.elasticity
            )

    def revenue(self, price: Decimal) -> Decimal:
        return as_decimal(price) * self.quantity(price)

    @exact
    def relative_impact(self, quantity: Decimal) -> Decimal:
        """``p*(q)/p0 - 1``: fractional clean-price impact of absorbing ``q``."""
        with localcontext(CONTEXT):
            return (as_decimal(quantity) / self.reference_quantity) ** (
                ONE / -self.elasticity
            ) - ONE

    @exact
    def impact_bp(self, quantity: Decimal) -> Decimal:
        with localcontext(CONTEXT):
            return self.relative_impact(quantity) * HUNDRED * HUNDRED


@dataclass(frozen=True, slots=True)
class ElasticityQuote:
    fair_clean: Decimal
    clearing_clean: Decimal
    impact_bp: Decimal
    fair_yield: Decimal
    clearing_yield: Decimal
    yield_shift_bp: Decimal

    def to_mapping(self) -> dict:
        return {
            "fair_clean": format_decimal(self.fair_clean, 7),
            "clearing_clean": format_decimal(self.clearing_clean, 7),
            "impact_bp": format_decimal(self.impact_bp, 4),
            "fair_yield": format_decimal(self.fair_yield, 8),
            "clearing_yield": format_decimal(self.clearing_yield, 8),
            "yield_shift_bp": format_decimal(self.yield_shift_bp, 4),
        }


@exact
def quote_with_impact(
    *,
    fair_clean: Decimal,
    fair_yield: Decimal,
    demand: DemandCurve,
    offered_quantity: Decimal,
    yield_sensitivity: Decimal,
) -> ElasticityQuote:
    """Shift a model price by the demand-curve clearing impact.

    ``yield_sensitivity`` is ``-dP/dy`` in price units per unit of yield
    (i.e. ``duration * price``); it converts a price impact into the equivalent
    yield move without assuming the bond trades at par.
    """
    impact_bp = demand.impact_bp(offered_quantity)
    with localcontext(CONTEXT):
        clearing_clean = fair_clean * (ONE + impact_bp / (HUNDRED * HUNDRED))
        shift = -impact_bp / (HUNDRED * HUNDRED)
        if yield_sensitivity > 0:
            yield_shift = -(clearing_clean - fair_clean) / yield_sensitivity
        else:
            yield_shift = ZERO
        clearing_yield = fair_yield + yield_shift
        return ElasticityQuote(
            fair_clean=fair_clean,
            clearing_clean=clearing_clean,
            impact_bp=impact_bp,
            fair_yield=fair_yield,
            clearing_yield=clearing_yield,
            yield_shift_bp=yield_shift * HUNDRED * HUNDRED,
        )
