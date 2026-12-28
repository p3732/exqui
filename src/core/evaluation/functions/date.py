# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Date and time functions: DATE, TODAY, EDATE, NETWORKDAYS, DATEDIF, ..."""

import calendar
import datetime as dt
import math

from ...base import dates
from ...base.values import NUM, VALUE, FormulaError, is_number
from ...formula.function_names import FunctionName as F
from ...text.formatting import parse_input
from ..evaluator import Grid
from ._registry import builtin, integer, num, text


def _date_of(ctx, v) -> dt.datetime:
    try:
        serial = num(ctx, v)
    except FormulaError as e:
        if e.error != VALUE:
            raise
        serial = _parsed_serial(ctx, v)  # "2024-03-05", "12:34:56"
    if serial < 0:
        raise FormulaError(NUM)
    return dates.from_serial(serial)


@builtin(F.DATE, 3, 3)
def _date(ctx, y, m, d):
    year = integer(ctx, y)
    if 0 <= year < 1900:
        year += 1900
    try:
        return dates.make_date(year, integer(ctx, m), integer(ctx, d))
    except ValueError, OverflowError:
        raise FormulaError(NUM) from None


@builtin(F.TIME, 3, 3)
def _time(ctx, h, m, s):
    total = integer(ctx, h) * 3600 + integer(ctx, m) * 60 + integer(ctx, s)
    if total < 0:
        raise FormulaError(NUM)
    return (total % 86400) / 86400


@builtin(F.TODAY, 0, 0, volatile=True)
def _today(ctx):
    return dates.to_serial(dt.date.today())


@builtin(F.NOW, 0, 0, volatile=True)
def _now(ctx):
    return dates.to_serial(dt.datetime.now())


@builtin(F.YEAR, 1, 1)
def _year(ctx, d):
    return float(_date_of(ctx, d).year)


@builtin(F.MONTH, 1, 1)
def _month(ctx, d):
    return float(_date_of(ctx, d).month)


@builtin(F.DAY, 1, 1)
def _day(ctx, d):
    return float(_date_of(ctx, d).day)


@builtin(F.HOUR, 1, 1)
def _hour(ctx, d):
    return float(_date_of(ctx, d).hour)


@builtin(F.MINUTE, 1, 1)
def _minute(ctx, d):
    return float(_date_of(ctx, d).minute)


@builtin(F.SECOND, 1, 1)
def _second(ctx, d):
    return float(_date_of(ctx, d).second)


@builtin(F.WEEKDAY, 1, 2)
def _weekday(ctx, d, kind=1.0):
    wd = _date_of(ctx, d).isoweekday()  # Mon=1..Sun=7
    k = integer(ctx, kind)
    if k == 1:
        return float(wd % 7 + 1)  # Sun=1..Sat=7
    if k == 2:
        return float(wd)  # Mon=1..Sun=7
    if k == 3:
        return float(wd - 1)  # Mon=0..Sun=6
    if 11 <= k <= 17:
        return float((wd - (k - 10)) % 7 + 1)  # 11: Mon=1 … 17: Sun=1
    raise FormulaError(NUM)


def _add_months(d: dt.datetime, months: int) -> tuple[int, int]:
    index = d.year * 12 + (d.month - 1) + months
    return index // 12, index % 12 + 1


@builtin(F.EDATE, 2, 2)
def _edate(ctx, start, months):
    d = _date_of(ctx, start)
    year, month = _add_months(d, integer(ctx, months))

    day = min(d.day, calendar.monthrange(year, month)[1])
    return dates.to_serial(dt.date(year, month, day))


@builtin(F.EOMONTH, 2, 2)
def _eomonth(ctx, start, months):
    d = _date_of(ctx, start)
    year, month = _add_months(d, integer(ctx, months))

    return dates.to_serial(dt.date(year, month, calendar.monthrange(year, month)[1]))


@builtin(F.DAYS, 2, 2)
def _days(ctx, end, start):
    return float(math.floor(num(ctx, end)) - math.floor(num(ctx, start)))


def _holidays(ctx, holidays) -> set[int]:
    if holidays is None:
        return set()
    if isinstance(holidays, Grid):
        return {math.floor(v) for v in holidays.values() if is_number(v)}
    return {math.floor(num(ctx, holidays))}


@builtin(F.NETWORKDAYS, 2, 3)
def _networkdays(ctx, start, end, holidays=None):
    a, b = math.floor(num(ctx, start)), math.floor(num(ctx, end))
    sign = 1
    if a > b:
        a, b, sign = b, a, -1
    skip = _holidays(ctx, holidays)
    count = 0
    for serial in range(a, b + 1):
        if dates.from_serial(serial).weekday() < 5 and serial not in skip:
            count += 1
    return float(sign * count)


@builtin(F.WORKDAY, 2, 3)
def _workday(ctx, start, days, holidays=None):
    serial, n = math.floor(num(ctx, start)), integer(ctx, days)
    step = 1 if n >= 0 else -1
    skip = _holidays(ctx, holidays)
    while n:
        serial += step
        if dates.from_serial(serial).weekday() < 5 and serial not in skip:
            n -= step
    return float(serial)


def _parsed_serial(ctx, value) -> float:

    parsed = parse_input(text(ctx, value).strip())
    if (
        parsed.kind != "value"
        or not is_number(parsed.value)
        or not parsed.number_format
        or not any(ch in parsed.number_format for ch in "dmyh")
    ):
        raise FormulaError(VALUE)
    return parsed.value


@builtin(F.DATEVALUE, 1, 1)
def _datevalue(ctx, value):
    return float(math.floor(_parsed_serial(ctx, value)))


@builtin(F.TIMEVALUE, 1, 1)
def _timevalue(ctx, value):
    serial = _parsed_serial(ctx, value)
    return serial - math.floor(serial)


@builtin(F.DATEDIF, 3, 3)
def _datedif(ctx, start, end, unit):
    a, b = _date_of(ctx, start), _date_of(ctx, end)
    if a > b:
        raise FormulaError(NUM)
    u = text(ctx, unit).upper()
    months = (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)
    if u == "Y":
        return float(months // 12)
    if u == "M":
        return float(months)
    if u == "D":
        return float((b.date() - a.date()).days)
    if u == "YM":
        return float(months % 12)
    if u == "MD":
        anchor_month = b.month - (1 if b.day < a.day else 0)
        anchor_year = b.year + (anchor_month - 1) // 12 if anchor_month >= 1 else b.year - 1
        anchor_month = (anchor_month - 1) % 12 + 1
        # allow days to overflow like DATE(): 31 Feb -> 2 Mar
        anchor = dt.date(anchor_year, anchor_month, 1) + dt.timedelta(days=a.day - 1)
        return float((b.date() - anchor).days)
    if u == "YD":
        year = b.year if (b.month, b.day) >= (a.month, a.day) else b.year - 1
        day = min(a.day, calendar.monthrange(year, a.month)[1])
        return float((b.date() - dt.date(year, a.month, day)).days)
    raise FormulaError(NUM)
