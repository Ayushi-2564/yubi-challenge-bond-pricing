"""Deterministic synthetic market generator.

The sample evaluation set is generated from a fixed seed, so it is reproducible
byte-for-byte, and the generator is the documented way to produce the
out-of-sample stress sets the brief talks about (``--bonds``/``--seed``).
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from . import daycount
from .calendar import BusinessDayCalendar
from .curve import Pillar, YieldCurve
from .dataset import Dataset, MarketData
from .schedule import build_periods
from .termsheet import Bond

DEFAULT_AS_OF = date(2026, 12, 6)

#: INR-style sovereign zero curve (continuously compounded).
DEFAULT_PILLARS: tuple[tuple[str, str], ...] = (
    ("0.25", "0.0642"),
    ("0.50", "0.0650"),
    ("1", "0.0660"),
    ("2", "0.0672"),
    ("3", "0.0680"),
    ("5", "0.0692"),
    ("7", "0.0700"),
    ("10", "0.0708"),
    ("15", "0.0714"),
    ("20", "0.0717"),
    ("30", "0.0721"),
)

ISSUERS: tuple[tuple[str, str], ...] = (
    ("YUBI_FIN_01", "Yubi Finance Ltd"),
    ("YUBI_FIN_02", "Yubi Housing Finance"),
    ("NBFC_ALPHA", "Alpha Capital NBFC"),
    ("NBFC_BETA", "Beta Credits"),
    ("HFC_GAMMA", "Gamma Housing"),
    ("CORP_DELTA", "Delta Industries"),
    ("CORP_EPSILON", "Epsilon Energy"),
    ("CORP_ZETA", "Zeta Infra"),
    ("CORP_ETA", "Eta Logistics"),
    ("CORP_THETA", "Theta Retail"),
    ("PSU_IOTA", "Iota Power (PSU)"),
    ("PSU_KAPPA", "Kappa Rail (PSU)"),
)

DAY_COUNTS = ("ACT/ACT", "ACT/365F", "30/360", "ACT/360")
FREQUENCIES = (1, 2, 4)


def default_curve(anchor: date | None = None) -> YieldCurve:
    return YieldCurve(
        anchor or DEFAULT_AS_OF,
        [Pillar(Decimal(tenor), Decimal(rate)) for tenor, rate in DEFAULT_PILLARS],
        interpolation="log_linear_df",
        label="INR-SOV-ZERO",
    )


def generate_dataset(
    count: int = 1_000,
    *,
    seed: int = 20261206,
    as_of: date = DEFAULT_AS_OF,
    calendar: BusinessDayCalendar | None = None,
) -> Dataset:
    if count <= 0:
        raise ValueError("count must be positive")
    rng = random.Random(seed)
    cal = calendar or BusinessDayCalendar.india_nse()
    curve = default_curve(as_of)
    bonds: list[Bond] = []
    for index in range(count):
        issuer_id, issuer_name = ISSUERS[index % len(ISSUERS)]
        frequency = FREQUENCIES[rng.randrange(len(FREQUENCIES))]
        day_count = DAY_COUNTS[rng.randrange(len(DAY_COUNTS))]
        tenor_years = rng.choice([1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30])
        maturity = as_of + timedelta(days=int(tenor_years * 365.25) + rng.randrange(-120, 120))
        while maturity.weekday() >= 5:
            maturity -= timedelta(days=1)
        history = rng.randrange(180, 12 * 365)
        issue = maturity - timedelta(days=int(tenor_years * 365.25) + history)
        if issue >= as_of:
            issue = as_of - timedelta(days=400 + rng.randrange(0, 400))
            if issue >= maturity:
                issue = maturity - timedelta(days=400)

        spread_bp = Decimal(rng.choice([15, 25, 40, 55, 70, 85, 110, 140, 175, 210, 260, 325])) / Decimal(10000)
        base_rate = curve.zero_rate_at(Decimal(str(min(max(tenor_years, 0.5), 30))))
        noise = Decimal(rng.randrange(-60, 61)) / Decimal(10000)
        eom = rng.random() < 0.12

        payload: dict = {
            "instrument_id": f"{issuer_id}-{index:05d}",
            "issuer": issuer_name,
            "frequency": frequency,
            "issue_date": issue.isoformat(),
            "maturity": maturity.isoformat(),
            "day_count": day_count,
            "business_day_convention": "MF",
            "currency": "INR",
            "units": rng.randrange(1, 400),
            "credit_spread_bp": str(spread_bp * Decimal(10000)),
            "eom": eom,
        }

        if index % 23 == 0:
            payload["coupon_rate"] = "0"  # zero-coupon / deep discount
        else:
            coupon = base_rate + spread_bp + noise
            payload["coupon_rate"] = str(max(Decimal("0.001"), coupon))

        if index % 11 == 0:
            periods = build_periods(
                maturity=maturity,
                frequency=frequency,
                issue_date=issue,
                day_count=daycount.resolve(day_count),
                calendar=cal,
                business_day_convention="MF",
                eom=eom,
            )
            n = len(periods)
            if n >= 3:
                payload["amortization"] = [
                    {"after_coupon": max(1, n // 3), "percent": "34"},
                    {"after_coupon": max(1, 2 * n // 3), "percent": "33"},
                ]

        bonds.append(Bond.from_mapping(payload))

    market = MarketData(
        as_of=as_of,
        curve=curve,
        calendar=cal,
        settlement_lag_days=1,
        currency="INR",
    )
    return Dataset(market=market, bonds=tuple(bonds))
