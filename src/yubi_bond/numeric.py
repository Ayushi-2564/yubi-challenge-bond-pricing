"""Deterministic decimal arithmetic primitives.

Every monetary value in the engine is an **integer number of paise** (1/100 of a
currency unit) and every intermediate computation runs inside an explicit
``decimal.Context`` with 34 significant digits (IEEE 754-2008 ``decimal128``).
Floating point never touches the authoritative price path, which is what makes
the engine bit-for-bit reproducible across machines, runs and thread counts.
"""

from __future__ import annotations

import functools
from decimal import (
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    ROUND_HALF_EVEN,
    localcontext,
)
from fractions import Fraction

from .errors import YubiError

PRECISION = 34

#: The one arithmetic context used by the whole engine. Traps are enabled so a
#: silent NaN can never leak into a price.
CONTEXT = Context(
    prec=PRECISION,
    rounding=ROUND_HALF_EVEN,
    Emin=-6143,
    Emax=6144,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
BASIS_POINT = Decimal("0.0001")
ONE_PAISE = Decimal(1)
PRICE_QUANTUM = Decimal("0.0000001")

try:  # libmpdec C accelerator, present in standard CPython builds
    import _decimal as _c_decimal  # noqa: F401

    C_ACCELERATOR = True
except ImportError:  # pragma: no cover - depends on the interpreter build
    C_ACCELERATOR = False


def exact(func):
    """Run a callable inside :data:`CONTEXT`.

    Guarantees that a caller's ambient decimal precision cannot change a result.
    This is what makes the SHA-256 result digest stable across processes and
    hosts, and it is asserted by ``tests/test_invariants.py``.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with localcontext(CONTEXT):
            return func(*args, **kwargs)

    return wrapper


def as_decimal(value: Decimal | int | str | float) -> Decimal:
    """Coerce a value to Decimal exactly (floats go through ``str``)."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(value)


def fraction_to_decimal(value: Fraction) -> Decimal:
    """Exact-as-possible conversion of a day-count fraction to Decimal."""
    with localcontext(CONTEXT):
        return Decimal(value.numerator) / Decimal(value.denominator)


def quantize_paise(value: Decimal, rounding: str = ROUND_HALF_EVEN) -> int:
    """Round a Decimal amount expressed in paise to a whole paise integer."""
    with localcontext(CONTEXT):
        return int(value.quantize(ONE_PAISE, rounding=rounding))


def price_from_paise(pv_paise: Decimal, face_paise: int) -> Decimal:
    """Convert a paise PV into a price quoted per 100 units of face value."""
    if face_paise <= 0:  # pragma: no cover - guarded by term-sheet validation
        raise ValueError("face value must be positive")
    with localcontext(CONTEXT):
        return pv_paise * HUNDRED / Decimal(face_paise)


def format_price(value: Decimal) -> str:
    """Fixed 7-decimal rendering used by every exported artefact."""
    with localcontext(CONTEXT):
        return str(value.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN))


def format_decimal(value: Decimal, places: int = 6) -> str:
    quantum = Decimal(1).scaleb(-places)
    with localcontext(CONTEXT):
        return str(value.quantize(quantum, rounding=ROUND_HALF_EVEN))
