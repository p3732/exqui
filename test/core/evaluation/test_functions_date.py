# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Date and time functions."""

import datetime as dt

import pytest
from exqui.core.base import dates
from exqui.core.base.values import NUM, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=DATE(99,1,1)", 36161),  # two-digit years count from 1900
    ("=DATE(10000,1,1)", NUM),
    ("=YEAR(-1)", NUM),
    ("=DAY(DATE(2024,2,29))", 29),
    ("=TIME(25,0,0)", 1 / 24),  # wraps past midnight
    ("=TIME(0,-1,0)", NUM),
    ("=HOUR(0.75)", 18),
    ("=MINUTE(TIME(1,2,3))", 2),
    ("=SECOND(TIME(1,2,3))", 3),
    ("=HOUR(DATE(2026,1,1)+TIME(13,30,0))", 13),
    ('=SECOND("12:34:56")', 56),  # date and time text, as in Excel
    ('=YEAR("2024-03-05")', 2024),
    ('=DAY("x")', VALUE),
])  # fmt: skip
def test_date_and_time_parts(formula, expected):
    got = ev(formula)
    if isinstance(expected, float | int):
        assert got == pytest.approx(expected)
    else:
        assert got == expected


@pytest.mark.parametrize(("kind", "expected"), [
    (1, 5), (2, 4), (3, 3), (4, NUM),  # Thursday
    (11, 4), (12, 3), (13, 2), (14, 1), (15, 7), (16, 6), (17, 5), (10, NUM), (18, NUM),
])  # fmt: skip
def test_weekday_kinds(kind, expected):
    assert ev(f"=WEEKDAY(DATE(2026,11,26),{kind})") == expected


def test_today_and_now():
    today = dates.to_serial(dt.date.today())
    assert ev("=TODAY()") in (today, today + 1)  # midnight between the two reads
    assert today <= ev("=NOW()") < today + 2


@pytest.mark.parametrize(("formula", "expected"), [
    ("=NETWORKDAYS(DATE(2026,12,4),DATE(2026,11,30))", -5),  # backwards: negative
    ("=NETWORKDAYS(DATE(2026,11,30),DATE(2026,12,4),A1:A3)", 3),  # range of holidays
    ("=NETWORKDAYS(DATE(2026,11,30),DATE(2026,12,4),DATE(2026,12,1))", 4),  # one holiday
    ("=WORKDAY(DATE(2026,12,4),1,A1:A3)", 46363),  # Fri + 1 → Mon 2026-12-07
    ("=WORKDAY(DATE(2026,12,7),-1)", 46360),  # Mon − 1 → Fri
    ("=WORKDAY(DATE(2026,12,1),0)", 46357),
])  # fmt: skip
def test_working_days(formula, expected):
    cells = {"A1": "=DATE(2026,12,1)", "A2": "=DATE(2026,12,2)", "A3": "text"}
    assert ev(formula, **cells) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ('=DATEVALUE("2026-12-04")', 46360),
    ('=DATEVALUE("2026-12-04 18:00")', 46360),
    ('=DATEVALUE("hello")', VALUE),
    ('=DATEVALUE("5")', VALUE),  # a number, not a date
    ('=TIMEVALUE("18:00")', 0.75),
    ('=TIMEVALUE("2026-12-04 06:00")', 0.25),
])  # fmt: skip
def test_datevalue_timevalue(formula, expected):
    got = ev(formula)
    assert got == (pytest.approx(expected) if isinstance(expected, float | int) else expected)


@pytest.mark.parametrize(("unit", "expected"), [
    ("Y", 1), ("M", 13), ("D", 420), ("YM", 1), ("MD", 23), ("YD", 54),
    ("y", 1),  # case-insensitive
    ("W", NUM),
])  # fmt: skip
def test_datedif_units(unit, expected):
    assert ev(f'=DATEDIF(DATE(2020,1,15),DATE(2021,3,10),"{unit}")') == expected


def test_datedif_md_overflows_the_month_like_excel():
    assert ev('=DATEDIF(DATE(2020,1,31),DATE(2024,3,1),"MD")') == -1


def test_datedif_yd_before_the_anniversary():
    assert ev('=DATEDIF(DATE(2020,6,1),DATE(2021,3,1),"YD")') == 273


def test_datedif_start_after_end():
    assert ev('=DATEDIF(DATE(2021,1,1),DATE(2020,1,1),"D")') == NUM
