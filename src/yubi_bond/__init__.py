"""yubi-bond — deterministic, high-throughput bond pricing engine.

Public surface: dataset loading, the pricing engine, the pricer primitives and
the demand-elasticity quoting primitive.
"""

from __future__ import annotations

__version__ = "1.0.0"

from .curve import FlatYieldCurve, Pillar, YieldCurve
from .dataset import Dataset, MarketData
from .demand import DemandCurve, ElasticityQuote, quote_with_impact
from .engine import BatchResult, PricingEngine, PortfolioSummary
from .errors import ConvergenceError, PricingError, ValidationError, YubiError
from .pricer import (
    BondAnalytics,
    InstrumentPlan,
    analyse,
    clean_price_at_yield,
    key_rate_dv01,
    present_value_from_curve,
    solve_yield_to_maturity,
    solve_z_spread,
)
from .termsheet import Bond

__all__ = [
    "__version__",
    "BatchResult",
    "Bond",
    "BondAnalytics",
    "ConvergenceError",
    "Dataset",
    "DemandCurve",
    "ElasticityQuote",
    "FlatYieldCurve",
    "InstrumentPlan",
    "MarketData",
    "Pillar",
    "PortfolioSummary",
    "PricingEngine",
    "PricingError",
    "ValidationError",
    "YieldCurve",
    "YubiError",
    "analyse",
    "clean_price_at_yield",
    "key_rate_dv01",
    "present_value_from_curve",
    "quote_with_impact",
    "solve_yield_to_maturity",
    "solve_z_spread",
]
