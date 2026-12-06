"""Typed error hierarchy. Nothing in the engine raises a bare Exception."""

from __future__ import annotations


class YubiError(Exception):
    """Base class for all engine errors."""


class ValidationError(YubiError):
    """Input data violated the term-sheet / market-data contract."""

    def __init__(self, errors: list[str] | str, *, instrument_id: str | None = None) -> None:
        if isinstance(errors, str):
            errors = [errors]
        self.errors = tuple(errors)
        self.instrument_id = instrument_id
        prefix = f"[{instrument_id}] " if instrument_id else ""
        super().__init__(prefix + "; ".join(self.errors))


class PricingError(YubiError):
    """A numeric solution does not exist for the requested input."""


class ConvergenceError(PricingError):
    """A root finder exhausted its iteration budget without converging."""
