"""Term-sheet model: parsing, validation and invariants of a bond contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Mapping

from . import daycount
from .calendar import normalise_convention
from .errors import ValidationError
from .numeric import as_decimal, quantize_paise

SUPPORTED_FREQUENCIES = (1, 2, 3, 4, 6, 12)
DEFAULT_FACE_PAISE = 10_000  # 100.00 per unit


@dataclass(frozen=True, slots=True)
class Bond:
    instrument_id: str
    issuer: str
    coupon_rate: Decimal
    frequency: int
    issue_date: date
    maturity: date
    day_count: str = "ACT/ACT"
    business_day_convention: str = "MF"
    currency: str = "INR"
    face_paise: int = DEFAULT_FACE_PAISE
    units: int = 1
    credit_spread_bp: Decimal = Decimal(0)
    eom: bool = False
    #: ``(after_coupon_number, percent_of_original_face)``; 1-based.
    amortization: tuple[tuple[int, Decimal], ...] = field(default=())

    # ------------------------------------------------------------------ derived
    @property
    def day_count_fn(self):
        return daycount.resolve(self.day_count)

    @property
    def coupon_paise(self) -> Decimal:
        return Decimal(self.face_paise) * self.coupon_rate / Decimal(self.frequency)

    def key(self) -> str:
        return self.instrument_id

    # ----------------------------------------------------------------- parsing
    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "Bond":
        errors: list[str] = []
        identifier = str(payload.get("instrument_id", "") or "").strip()
        if not identifier:
            errors.append("instrument_id is required")

        def _date(name: str) -> date | None:
            raw = payload.get(name)
            if raw is None:
                errors.append(f"{name} is required")
                return None
            try:
                return date.fromisoformat(str(raw))
            except ValueError:
                errors.append(f"{name} {raw!r} is not an ISO-8601 date (YYYY-MM-DD)")
                return None

        issue = _date("issue_date")
        maturity = _date("maturity")

        try:
            coupon = as_decimal(payload.get("coupon_rate", "0"))
        except Exception:  # noqa: BLE001 - reported as validation failure
            errors.append("coupon_rate must be a decimal number")
            coupon = Decimal(0)
        if coupon < 0:
            errors.append("coupon_rate must be non-negative")
        if coupon > Decimal(1):
            errors.append("coupon_rate is an annual fraction; 0.0725 means 7.25%")

        try:
            frequency = int(payload.get("frequency", 2))
        except (TypeError, ValueError):
            errors.append("frequency must be an integer number of coupons per year")
            frequency = 2
        if frequency not in SUPPORTED_FREQUENCIES:
            errors.append(f"frequency must be one of {SUPPORTED_FREQUENCIES}")

        day_count = str(payload.get("day_count", "ACT/ACT"))
        try:
            daycount.resolve(day_count)
        except ValueError as exc:
            errors.append(str(exc))

        convention = str(payload.get("business_day_convention", "MF"))
        try:
            normalise_convention(convention)
        except ValueError as exc:
            errors.append(str(exc))

        if issue and maturity and maturity <= issue:
            errors.append("maturity must be strictly after issue_date")

        face_paise = payload.get("face_paise", DEFAULT_FACE_PAISE)
        try:
            face_paise = int(face_paise)
        except (TypeError, ValueError):
            errors.append("face_paise must be an integer number of paise")
            face_paise = DEFAULT_FACE_PAISE
        if face_paise <= 0:
            errors.append("face_paise must be positive")

        units = payload.get("units", 1)
        try:
            units = int(units)
        except (TypeError, ValueError):
            errors.append("units must be an integer")
            units = 1
        if units < 0:
            errors.append("units must be non-negative")

        try:
            spread_bp = as_decimal(payload.get("credit_spread_bp", 0))
        except Exception:  # noqa: BLE001
            errors.append("credit_spread_bp must be a decimal number")
            spread_bp = Decimal(0)

        amortization: list[tuple[int, Decimal]] = []
        raw_amortization = payload.get("amortization") or ()
        if not isinstance(raw_amortization, (list, tuple)):
            errors.append("amortization must be a list of {after_coupon, percent} objects")
            raw_amortization = ()
        total_percent = Decimal(0)
        for entry in raw_amortization:
            if not isinstance(entry, Mapping):
                errors.append("each amortization entry must be an object")
                continue
            try:
                after = int(entry.get("after_coupon", 0))
                percent = as_decimal(entry.get("percent", 0))
            except (TypeError, ValueError):
                errors.append("amortization entries need integer after_coupon and decimal percent")
                continue
            if after < 1:
                errors.append("amortization after_coupon is 1-based and must be >= 1")
            if not (Decimal(0) < percent <= Decimal(100)):
                errors.append("amortization percent must be in (0, 100]")
            total_percent += percent
            amortization.append((after, percent))
        if amortization and total_percent > Decimal(100):
            errors.append("amortization percentages sum to more than 100")

        if errors:
            raise ValidationError(errors, instrument_id=identifier or None)

        assert issue and maturity  # guarded above
        return cls(
            instrument_id=identifier,
            issuer=str(payload.get("issuer", "UNKNOWN")),
            coupon_rate=coupon,
            frequency=frequency,
            issue_date=issue,
            maturity=maturity,
            day_count=day_count,
            business_day_convention=convention,
            currency=str(payload.get("currency", "INR")),
            face_paise=face_paise,
            units=units,
            credit_spread_bp=spread_bp,
            eom=bool(payload.get("eom", False)),
            amortization=tuple(sorted(amortization, key=lambda item: item[0])),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "issuer": self.issuer,
            "coupon_rate": str(self.coupon_rate),
            "frequency": self.frequency,
            "issue_date": self.issue_date.isoformat(),
            "maturity": self.maturity.isoformat(),
            "day_count": self.day_count,
            "business_day_convention": self.business_day_convention,
            "currency": self.currency,
            "face_paise": self.face_paise,
            "units": self.units,
            "credit_spread_bp": str(self.credit_spread_bp),
            "eom": self.eom,
            "amortization": [
                {"after_coupon": after, "percent": str(percent)}
                for after, percent in self.amortization
            ],
        }


def validate_repayment_plan(bond: Bond, period_count: int) -> tuple[int, ...]:
    """Turn percentage amortisation into exact paise repayments.

    Guarantees: every amount is an integer paise, the schedule never repays more
    than the outstanding face, and the repayments sum to the face value exactly
    (the final period always clears the residual).
    """
    amounts: dict[int, int] = {}
    for after, percent in bond.amortization:
        if after > period_count:
            raise ValidationError(
                f"amortization after_coupon={after} exceeds the {period_count}-period schedule",
                instrument_id=bond.instrument_id,
            )
        amounts[after] = amounts.get(after, 0) + quantize_paise(
            Decimal(bond.face_paise) * percent / Decimal(100)
        )
    outstanding = bond.face_paise
    schedule: list[int] = []
    for index in range(1, period_count + 1):
        repayment = 0 if index == period_count else amounts.get(index, 0)
        if index == period_count:
            repayment = outstanding
        if repayment > outstanding:
            raise ValidationError(
                f"amortization repays {repayment} paise against {outstanding} outstanding "
                f"at coupon {index}",
                instrument_id=bond.instrument_id,
            )
        outstanding -= repayment
        schedule.append(repayment)
    return tuple(schedule)
