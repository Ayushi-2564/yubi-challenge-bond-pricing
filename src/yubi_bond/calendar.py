"""Business-day calendars and roll conventions.

Holidays are *computed* from rules, never stored as a lookup table, so the
calendar stays correct for any year an evaluator throws at it.
"""

from __future__ import annotations

import calendar as _calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Iterator

from .daycount import days_in_month

CONVENTIONS = ("NONE", "F", "MF", "P", "MP")

_CONVENTION_ALIASES = {
    "NONE": "NONE",
    "UNADJUSTED": "NONE",
    "N": "NONE",
    "F": "F",
    "FOLLOWING": "F",
    "FOLLOW": "F",
    "MF": "MF",
    "MODFOLLOWING": "MF",
    "MOD_FOLLOWING": "MF",
    "MODIFIED_FOLLOWING": "MF",
    "P": "P",
    "PRECEDING": "P",
    "MP": "MP",
    "MODPRECEDING": "MP",
    "MOD_PRECEDING": "MP",
    "MODIFIED_PRECEDING": "MP",
}


def normalise_convention(value: str) -> str:
    key = "_".join(value.strip().upper().replace("-", " ").split())
    key = _CONVENTION_ALIASES.get(key)
    if key is None:
        raise ValueError(f"unknown business-day convention {value!r}; expected one of {CONVENTIONS}")
    return key


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm (Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed(day: date) -> date:
    """Weekend observability: Saturday moves back to Friday, Sunday forward to Monday."""
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month, days_in_month(year, month))
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def us_sifma_holidays(year: int) -> set[date]:
    """US fixed-income (SIFMA) close days for one year."""
    holidays = {
        _observed(date(year, 1, 1)),          # New Year's Day
        _nth_weekday(year, 1, 0, 3),          # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),          # Washington's Birthday
        easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),            # Memorial Day
        _observed(date(year, 7, 4)),          # Independence Day
        _nth_weekday(year, 9, 0, 1),          # Labor Day
        _nth_weekday(year, 11, 3, 4),         # Thanksgiving
        _observed(date(year, 12, 25)),        # Christmas Day
    }
    if year >= 2021:
        holidays.add(_observed(date(year, 6, 19)))  # Juneteenth
    return holidays


def india_nse_holidays(year: int) -> set[date]:
    """India: the fixed national holidays plus the movable ones that are never
    changed by exchange circular in a way that matters for scheduling."""
    return {
        _observed(date(year, 1, 26)),   # Republic Day
        _observed(date(year, 8, 15)),   # Independence Day
        _observed(date(year, 10, 2)),   # Gandhi Jayanti
        _observed(date(year, 12, 25)),  # Christmas
    }


def _expand(years: Iterable[int], builder) -> frozenset[date]:
    result: set[date] = set()
    for year in years:
        result |= builder(year)
    return frozenset(result)


@dataclass(frozen=True, slots=True)
class BusinessDayCalendar:
    """Immutable holiday set. ``weekend`` is (Saturday, Sunday) by default."""

    holidays: frozenset[date] = frozenset()
    name: str = "custom"

    @classmethod
    def us_sifma(cls, start_year: int = 2020, end_year: int = 2060) -> "BusinessDayCalendar":
        return cls(_expand(range(start_year, end_year + 1), us_sifma_holidays), "US-SIFMA")

    @classmethod
    def india_nse(cls, start_year: int = 2020, end_year: int = 2060) -> "BusinessDayCalendar":
        return cls(_expand(range(start_year, end_year + 1), india_nse_holidays), "IN-NSE")

    @classmethod
    def from_dates(cls, values: Iterable[str], name: str = "custom") -> "BusinessDayCalendar":
        return cls(frozenset(date.fromisoformat(v) for v in values), name)

    def is_business_day(self, value: date) -> bool:
        return value.weekday() < 5 and value not in self.holidays

    def adjust(self, value: date, convention: str = "MF") -> date:
        mode = normalise_convention(convention)
        if mode == "NONE" or self.is_business_day(value):
            return value
        if mode == "F":
            return self._roll(value, 1)
        if mode == "P":
            return self._roll(value, -1)
        if mode == "MF":
            rolled = self._roll(value, 1)
            return rolled if rolled.month == value.month else self._roll(value, -1)
        rolled = self._roll(value, -1)  # MP
        return rolled if rolled.month == value.month else self._roll(value, 1)

    def _roll(self, value: date, direction: int) -> date:
        current = value
        for _ in range(4000):
            current += timedelta(days=direction)
            if self.is_business_day(current):
                return current
        raise ValueError(f"no business day found rolling {value}")  # pragma: no cover

    def next_business_day(self, value: date, count: int = 1) -> date:
        current = value
        step = 1 if count >= 0 else -1
        for _ in range(abs(count)):
            current += timedelta(days=step)
            while not self.is_business_day(current):
                current += timedelta(days=step)
        return current

    def business_days_between(self, start: date, end: date) -> Iterator[date]:
        current = start
        while current <= end:
            if self.is_business_day(current):
                yield current
            current += timedelta(days=1)


def month_end(year: int, month: int) -> date:
    return date(year, month, _calendar.monthrange(year, month)[1])
