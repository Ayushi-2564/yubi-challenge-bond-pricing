"""Cash-flow schedule construction (ISDA style: accrual on unadjusted dates,
payment on business-day-adjusted dates)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from .calendar import BusinessDayCalendar
from .daycount import DayCountFn, days_in_month


@dataclass(frozen=True, slots=True)
class Period:
    index: int
    accrual_start: date  # unadjusted
    accrual_end: date    # unadjusted
    payment: date        # business-day adjusted
    year_fraction: Fraction


def add_months(value: date, months: int, *, eom: bool = False) -> date:
    """Month arithmetic with the end-of-month rule."""
    total = value.year * 12 + (value.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = days_in_month(year, month)
    day = last if (eom and value.day == days_in_month(value.year, value.month)) else min(value.day, last)
    return date(year, month, day)


def coupon_dates(
    maturity: date, frequency: int, issue_date: date, *, eom: bool = False
) -> list[date]:
    """Unadjusted coupon dates in ascending order, anchored on maturity.

    A first stub period is produced when ``issue_date`` is not on the regular
    cycle; the stub simply truncates the earliest period at the issue date.
    """
    if frequency not in (1, 2, 3, 4, 6, 12):
        raise ValueError(f"unsupported coupon frequency {frequency}")
    if maturity <= issue_date:
        raise ValueError("maturity must be after issue date")
    step = 12 // frequency
    dates = [maturity]
    current = maturity
    while True:
        previous = add_months(current, -step, eom=eom)
        if previous <= issue_date:
            break
        dates.append(previous)
        current = previous
    dates.append(issue_date)
    dates.reverse()
    return dates


def build_periods(
    *,
    maturity: date,
    frequency: int,
    issue_date: date,
    day_count: DayCountFn,
    calendar: BusinessDayCalendar,
    business_day_convention: str = "MF",
    eom: bool = False,
) -> tuple[Period, ...]:
    unadjusted = coupon_dates(maturity, frequency, issue_date, eom=eom)
    periods: list[Period] = []
    for index in range(len(unadjusted) - 1):
        start = unadjusted[index]
        end = unadjusted[index + 1]
        periods.append(
            Period(
                index=index,
                accrual_start=start,
                accrual_end=end,
                payment=calendar.adjust(end, business_day_convention),
                year_fraction=day_count(start, end),
            )
        )
    return tuple(periods)
