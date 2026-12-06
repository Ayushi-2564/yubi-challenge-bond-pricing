"""A deliberately naive cold-path pricer used as a benchmark baseline.

This exists to *measure* the value of the engine's design decisions
(pre-projected cash flows, cached discount factors, analytic Newton solve),
not to be a straw man: it computes the same numbers with the same decimal
semantics, but rebuilds the schedule, the day counts and a 64-step bisection on
every single quote — the shape of code you get when pricing is written inline in
a script.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from . import daycount
from .calendar import BusinessDayCalendar
from .curve import YieldCurve
from .numeric import CONTEXT, ZERO, fraction_to_decimal, price_from_paise, quantize_paise
from .schedule import add_months
from .termsheet import Bond


def _naive_dates(bond: Bond) -> list[date]:
    step = 12 // bond.frequency
    dates = [bond.maturity]
    current = bond.maturity
    while True:
        previous = add_months(current, -step, eom=bond.eom)
        if previous <= bond.issue_date:
            break
        dates.append(previous)
        current = previous
    dates.append(bond.issue_date)
    dates.reverse()
    return dates


def cold_path_clean_price(
    bond: Bond, settlement: date, curve: YieldCurve, calendar: BusinessDayCalendar
) -> Decimal:
    unadjusted = _naive_dates(bond)
    fn = bond.day_count_fn
    coupon = quantize_paise(Decimal(bond.face_paise) * bond.coupon_rate / Decimal(bond.frequency))
    flows: list[tuple[date, Decimal]] = []
    for index in range(len(unadjusted) - 1):
        payment = calendar.adjust(unadjusted[index + 1], bond.business_day_convention)
        amount = Decimal(coupon)
        if index == len(unadjusted) - 2:
            amount += Decimal(bond.face_paise)
        flows.append((payment, amount))

    def pv(ytm: Decimal) -> Decimal:
        total = ZERO
        with localcontext(CONTEXT):
            for payment, amount in flows:
                if payment <= settlement:
                    continue
                t = fraction_to_decimal(daycount.act_365f(settlement, payment))
                total += amount * (-(ytm * t)).exp()
        return total

    accrued = ZERO
    for index in range(len(unadjusted) - 1):
        start, end = unadjusted[index], unadjusted[index + 1]
        if start <= settlement < end:
            with localcontext(CONTEXT):
                ratio = fraction_to_decimal(fn(start, settlement)) / fraction_to_decimal(fn(start, end))
            accrued = Decimal(coupon) * ratio
            break

    target = pv(Decimal("0.07"))
    lo, hi = Decimal("-0.95"), Decimal("2.5")
    for _ in range(64):
        mid = (lo + hi) / 2
        if pv(mid) > target:
            lo = mid
        else:
            hi = mid
    ytm = (lo + hi) / 2
    dirty = pv(ytm)
    return price_from_paise(dirty - accrued, bond.face_paise)
