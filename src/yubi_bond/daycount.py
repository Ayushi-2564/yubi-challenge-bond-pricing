"""Day-count conventions implemented in exact rational arithmetic.

A day-count fraction is a *definition*, not a float approximation: 30/360
between two dates is exactly ``n/360``. Everything here returns
``fractions.Fraction`` so that no rounding error can enter a cash-flow
calculation before the deliberate paise quantisation at the very end.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Callable, Dict

DayCountFn = Callable[[date, date], Fraction]


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if is_leap_year(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def is_last_day_of_february(value: date) -> bool:
    return value.month == 2 and value.day == days_in_month(value.year, 2)


def _check(start: date, end: date) -> None:
    if end < start:
        raise ValueError(f"day-count end {end} precedes start {start}")


def act_360(start: date, end: date) -> Fraction:
    _check(start, end)
    return Fraction((end - start).days, 360)


def act_365f(start: date, end: date) -> Fraction:
    _check(start, end)
    return Fraction((end - start).days, 365)


def act_act_isda(start: date, end: date) -> Fraction:
    """ACT/ACT (ISDA): actual days split by calendar year, each divided by its
    own 365/366-day year length."""
    _check(start, end)
    if start == end:
        return Fraction(0)
    total = Fraction(0)
    for year in range(start.year, end.year + 1):
        period_start = max(start, date(year, 1, 1))
        period_end = min(end, date(year + 1, 1, 1))
        if period_end > period_start:
            total += Fraction(
                (period_end - period_start).days, 366 if is_leap_year(year) else 365
            )
    return total


def thirty_360_us(start: date, end: date) -> Fraction:
    """30/360 US (bond basis, ISDA 2006 §4.16(f)) including the February rules."""
    _check(start, end)
    d1, d2 = start.day, end.day
    if is_last_day_of_february(start) and is_last_day_of_february(end):
        d2 = 30
    if is_last_day_of_february(start):
        d1 = 30
    if d2 == 31 and d1 >= 30:
        d2 = 30
    if d1 == 31:
        d1 = 30
    return Fraction(360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1), 360)


def thirty_e_360(start: date, end: date) -> Fraction:
    """30E/360 (Eurobond basis): both 31st become the 30th."""
    _check(start, end)
    d1 = 30 if start.day == 31 else start.day
    d2 = 30 if end.day == 31 else end.day
    return Fraction(360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1), 360)


def _thirty_e_360_isda(start: date, end: date, *, final: bool = False) -> Fraction:
    """30E/360 ISDA: 31st *or* last day of February becomes the 30th; the
    termination date is exempt from the end-date adjustment."""
    _check(start, end)
    d1 = 30 if start.day == 31 or is_last_day_of_february(start) else start.day
    d2 = end.day
    if d2 == 31 or (is_last_day_of_february(end) and not final):
        d2 = 30
    return Fraction(360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1), 360)


def thirty_e_360_isda(start: date, end: date) -> Fraction:
    return _thirty_e_360_isda(start, end)


CONVENTIONS: Dict[str, DayCountFn] = {
    "ACT/360": act_360,
    "ACT/365F": act_365f,
    "ACT/ACT": act_act_isda,
    "ACT/ACT ISDA": act_act_isda,
    "30/360": thirty_360_us,
    "30/360 US": thirty_360_us,
    "30E/360": thirty_e_360,
    "30E/360 ISDA": thirty_e_360_isda,
}

CANONICAL_CONVENTIONS = tuple(sorted(set(CONVENTIONS)))


def resolve(name: str) -> DayCountFn:
    try:
        return CONVENTIONS[name.strip().upper() if name.strip().upper() in CONVENTIONS else name]
    except KeyError as exc:  # pragma: no cover - normalised below
        upper = {k.upper(): v for k, v in CONVENTIONS.items()}
        try:
            return upper[name.strip().upper()]
        except KeyError:
            raise ValueError(
                f"unknown day-count convention {name!r}; expected one of {sorted(CONVENTIONS)}"
            ) from exc
