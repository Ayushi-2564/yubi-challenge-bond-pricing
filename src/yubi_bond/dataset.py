"""Market-data and instrument-file loading with strict schema validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from .calendar import BusinessDayCalendar
from .curve import Pillar, YieldCurve, build_calendar
from .errors import ValidationError
from .termsheet import Bond

SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class MarketData:
    as_of: date
    curve: YieldCurve
    calendar: BusinessDayCalendar
    settlement_lag_days: int = 1
    currency: str = "INR"

    def settlement(self) -> date:
        return self.calendar.next_business_day(self.as_of, self.settlement_lag_days)

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "MarketData":
        errors: list[str] = []
        raw_date = payload.get("as_of")
        try:
            as_of = date.fromisoformat(str(raw_date))
        except (TypeError, ValueError):
            raise ValidationError(f"as_of {raw_date!r} is not an ISO-8601 date")
        curve_block = payload.get("curve") or {}
        if not isinstance(curve_block, Mapping):
            raise ValidationError("curve must be an object")
        try:
            pillars = [Pillar.from_mapping(p) for p in curve_block.get("pillars", ())]
        except ValidationError as exc:
            raise ValidationError(f"curve: {exc}") from exc
        if not pillars:
            raise ValidationError("curve.pillars must contain at least one pillar")
        anchor = curve_block.get("anchor")
        anchor_date = date.fromisoformat(str(anchor)) if anchor else as_of
        try:
            curve = YieldCurve(
                anchor_date,
                pillars,
                interpolation=str(curve_block.get("interpolation", "log_linear_df")),
                label=str(curve_block.get("label", "zero-curve")),
            )
        except ValidationError as exc:
            raise ValidationError(str(exc)) from exc
        calendar = _calendar_from(payload.get("calendar"))
        try:
            lag = int(payload.get("settlement_lag_days", 1))
        except (TypeError, ValueError):
            errors.append("settlement_lag_days must be an integer")
            lag = 1
        if lag < 0:
            errors.append("settlement_lag_days must be non-negative")
        if errors:
            raise ValidationError(errors)
        return cls(
            as_of=as_of,
            curve=curve,
            calendar=calendar,
            settlement_lag_days=lag,
            currency=str(payload.get("currency", "INR")),
        )


def _calendar_from(spec: Any) -> BusinessDayCalendar:
    if spec is None:
        return BusinessDayCalendar.us_sifma()
    if isinstance(spec, str):
        return build_calendar(spec)
    if isinstance(spec, Mapping):
        if "holidays" in spec:
            return BusinessDayCalendar.from_dates(spec["holidays"], str(spec.get("name", "custom")))
        return build_calendar(str(spec.get("name", "US-SIFMA")))
    if isinstance(spec, Sequence):
        return BusinessDayCalendar.from_dates([str(item) for item in spec])
    raise ValidationError(f"unsupported calendar specification {spec!r}")


@dataclass(frozen=True, slots=True)
class Dataset:
    market: MarketData
    bonds: tuple[Bond, ...]

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "Dataset":
        if not isinstance(payload, Mapping):
            raise ValidationError("dataset must be a JSON object")
        version = payload.get("schema_version", SCHEMA_VERSION)
        if int(version) > SCHEMA_VERSION:
            raise ValidationError(
                f"dataset schema_version {version} is newer than supported {SCHEMA_VERSION}"
            )
        market = MarketData.from_mapping(payload.get("market") or payload)
        raw_bonds = payload.get("bonds")
        if not isinstance(raw_bonds, list) or not raw_bonds:
            raise ValidationError("dataset.bonds must be a non-empty list")
        bonds = []
        errors: list[str] = []
        seen: set[str] = set()
        for entry in raw_bonds:
            try:
                bond = Bond.from_mapping(entry)
            except ValidationError as exc:
                errors.extend(exc.errors)
                continue
            if bond.instrument_id in seen:
                errors.append(f"duplicate instrument_id {bond.instrument_id}")
                continue
            seen.add(bond.instrument_id)
            bonds.append(bond)
        if errors:
            raise ValidationError(errors)
        return cls(market=market, bonds=tuple(bonds))

    @classmethod
    def from_json(cls, path: str | Path) -> "Dataset":
        raw = Path(path).read_text(encoding="utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path}: invalid JSON ({exc})") from exc
        return cls.from_mapping(payload)

    def to_mapping(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "market": {
                "as_of": self.market.as_of.isoformat(),
                "settlement_lag_days": self.market.settlement_lag_days,
                "currency": self.market.currency,
                "calendar": {"name": self.market.calendar.name},
                "curve": self.market.curve.to_mapping(),
            },
            "bonds": [bond.to_mapping() for bond in self.bonds],
        }

    def write(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_mapping(), indent=2), encoding="utf-8")
