# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""System locale detection; user text ↔ raw text."""

import ctypes
import locale

import pytest
from exqui.core.base.values import CellError
from exqui.core.formula import parse_formula
from exqui.core.model.sheet import Cell
from exqui.core.text import localization
from exqui.core.text.localization import CANONICAL, FALLBACK_CURRENCY, NumberLocale
from exqui.core.text.userinput import (
    edit_text,
    is_formula_text,
    literal_raw,
    localize_formula,
    value_raw,
)

DE = NumberLocale(",", ".", "dmy", ".", "€", False, True)
FR = NumberLocale(",", " ", "dmy", "/")

# NumberLocale


def test_arg_sep_follows_the_decimal():
    assert CANONICAL.arg_sep == "," and DE.arg_sep == ";"
    assert NumberLocale(".", "'").arg_sep == ","


@pytest.mark.parametrize(
    ("loc", "fmt"),
    [
        (CANONICAL, "yyyy-mm-dd"),
        (DE, "dd.mm.yyyy"),
        (NumberLocale(date_order="mdy", date_sep="/"), "mm/dd/yyyy"),
    ],
)
def test_date_format(loc, fmt):
    assert loc.date_format == fmt


@pytest.mark.parametrize(
    ("loc", "expected"),
    [
        (CANONICAL, "1,234.5"),
        (DE, "1.234,5"),
        (FR, "1 234,5"),
        (NumberLocale(".", "'"), "1'234.5"),
    ],
)
def test_localize_number(loc, expected):
    assert loc.localize_number("1,234.5") == expected


@pytest.mark.parametrize(
    ("group", "accepted"),
    [
        (",", ","),
        (".", "."),
        (" ", " \u00a0\u202f"),  # any space when the group is a space
        ("\u00a0", " \u00a0\u202f"),
        ("\u202f", " \u00a0\u202f"),
    ],
)
def test_group_chars(group, accepted):
    assert NumberLocale(group=group).group_chars() == accepted


# _short_date_strftime / Windows pattern


def test_short_date_strftime_uses_nl_langinfo(monkeypatch):
    monkeypatch.setattr(localization.sys, "platform", "linux")
    # Fake attributes that don't exist on Windows
    d_fmt = object()
    monkeypatch.setattr(locale, "D_FMT", d_fmt, raising=False)
    fake = {d_fmt: "%d.%m.%y"}.__getitem__
    monkeypatch.setattr(locale, "nl_langinfo", fake, raising=False)
    assert localization._short_date_strftime() == "%d.%m.%y"


def fake_windll(monkeypatch, pattern):
    """ctypes.windll whose GetLocaleInfoEx writes `pattern` (None: fails)."""
    calls = []

    def get_locale_info_ex(name, lctype, buffer, size):
        calls.append((name, lctype, size))
        if pattern is None:
            return 0
        buffer.value = pattern
        return len(pattern) + 1

    kernel32 = type("Kernel32", (), {"GetLocaleInfoEx": staticmethod(get_locale_info_ex)})
    windll = type("WinDLL", (), {"kernel32": kernel32})
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    return calls


def test_windows_short_date_pattern(monkeypatch):
    calls = fake_windll(monkeypatch, "dd.MM.yyyy")
    assert localization._windows_short_date_pattern() == "dd.MM.yyyy"
    assert calls == [(None, 0x1F, 80)]  # LOCALE_SSHORTDATE, user default locale


def test_windows_short_date_pattern_failure(monkeypatch):
    fake_windll(monkeypatch, None)
    with pytest.raises(OSError):
        localization._windows_short_date_pattern()


def test_short_date_strftime_on_windows(monkeypatch):
    monkeypatch.setattr(localization.sys, "platform", "win32")
    fake_windll(monkeypatch, "M/d/yyyy")
    assert localization._short_date_strftime() == "%m/%d/%Y"


# from_system


def fake_system(monkeypatch, conv=None, numeric="de_DE.UTF-8", time="de_DE.UTF-8", d_fmt=""):
    """Fake locale module; an exception class as d_fmt is raised."""
    conv = {} if conv is None else conv
    names = {locale.LC_NUMERIC: numeric, locale.LC_TIME: time}

    def setlocale(category, value=None):
        assert value is None  # only queries
        return names[category]

    def short_date():
        if isinstance(d_fmt, type):
            raise d_fmt("no short date")
        return d_fmt

    monkeypatch.setattr(locale, "localeconv", lambda: conv)
    monkeypatch.setattr(locale, "setlocale", setlocale)
    monkeypatch.setattr(localization, "_short_date_strftime", short_date)


GERMAN_CONV = {
    "decimal_point": ",", "thousands_sep": ".",
    "currency_symbol": "€", "p_cs_precedes": 0, "p_sep_by_space": 1,
}  # fmt: skip


def test_from_system_german(monkeypatch):
    fake_system(monkeypatch, GERMAN_CONV, d_fmt="%d.%m.%Y")
    assert localization.from_system() == NumberLocale(",", ".", "dmy", ".", "€", False, True)


@pytest.mark.parametrize("error", [locale.Error, ValueError])
def test_from_system_unreadable_locale_is_canonical(monkeypatch, error):
    def broken():
        raise error("unsupported locale setting")

    fake_system(monkeypatch, GERMAN_CONV)
    monkeypatch.setattr(locale, "localeconv", broken)
    assert localization.from_system() is CANONICAL


@pytest.mark.parametrize("error", [OSError, AttributeError, ValueError])
def test_from_system_without_short_date_keeps_numbers(monkeypatch, error):
    fake_system(monkeypatch, GERMAN_CONV, d_fmt=error)
    loc = localization.from_system()
    assert (loc.decimal, loc.group, loc.currency_symbol) == (",", ".", "€")
    assert (loc.date_order, loc.date_sep) == (CANONICAL.date_order, CANONICAL.date_sep)


@pytest.mark.parametrize("name", ["C", "POSIX", "C.UTF-8", "C.utf8"])
def test_from_system_c_numeric_locale(monkeypatch, name):
    fake_system(monkeypatch, GERMAN_CONV, numeric=name, d_fmt="%d.%m.%Y")
    loc = localization.from_system()
    assert (loc.decimal, loc.group) == (".", ",")
    assert (loc.date_order, loc.date_sep) == ("dmy", ".")  # LC_TIME still German


@pytest.mark.parametrize("name", ["C", "POSIX", "C.UTF-8", "C.utf8"])
def test_from_system_c_time_locale(monkeypatch, name):
    fake_system(monkeypatch, GERMAN_CONV, time=name, d_fmt="%m/%d/%y")
    loc = localization.from_system()
    assert (loc.date_order, loc.date_sep) == (CANONICAL.date_order, CANONICAL.date_sep)
    assert loc.decimal == ","


@pytest.mark.parametrize(
    ("decimal", "thousands", "expected"),
    [
        (",", ".", (",", ".")),
        (",", " ", (",", " ")),
        (",", "", (",", ".")),  # no group: the other of . and ,
        (".", "", (".", ",")),
        ("", "", (".", ",")),  # no decimal point: "."
        (",", ",", (",", ".")),  # group equal to decimal: replaced
        (".", ".", (".", ",")),
    ],
)  # fmt: skip
def test_from_system_separators(monkeypatch, decimal, thousands, expected):
    fake_system(monkeypatch, {"decimal_point": decimal, "thousands_sep": thousands})
    loc = localization.from_system()
    assert (loc.decimal, loc.group) == expected


def test_from_system_without_monetary_locale_uses_fallback_currency(monkeypatch):
    fake_system(monkeypatch, {"decimal_point": ",", "thousands_sep": "."})
    loc = localization.from_system()
    assert (loc.currency_symbol, loc.currency_before, loc.currency_space) == FALLBACK_CURRENCY


@pytest.mark.parametrize(
    ("precedes", "spaced", "before", "space"),
    [
        (1, 0, True, False),
        (1, 1, True, True),
        (0, 2, False, False),  # 2: space next to the sign, not the symbol
        (127, 1, False, True),  # CHAR_MAX: unknown, fallback position
        (1, 127, True, None),  # unknown spacing
    ],
)  # fmt: skip
def test_from_system_currency_position(monkeypatch, precedes, spaced, before, space):
    conv = {"currency_symbol": " £ ", "p_cs_precedes": precedes, "p_sep_by_space": spaced}
    fake_system(monkeypatch, conv)
    loc = localization.from_system()
    assert (loc.currency_symbol, loc.currency_before, loc.currency_space) == ("£", before, space)


def test_system_locale_is_computed_once(monkeypatch):
    calls = []

    def from_system():
        calls.append(1)
        return DE

    localization.system_locale.cache_clear()
    monkeypatch.setattr(localization, "from_system", from_system)
    try:
        assert localization.system_locale() is DE
        assert localization.system_locale() is DE
        assert calls == [1]
    finally:
        localization.system_locale.cache_clear()


# userinput


@pytest.mark.parametrize(
    ("text", "formula"),
    [("=1", True), ("=A1+1", True), ("=", False), ("", False), ("1=1", False), ("'=1", False)],
)
def test_is_formula_text(text, formula):
    assert is_formula_text(text) == formula


@pytest.mark.parametrize(
    ("text", "raw"),
    [
        ("abc", "abc"),
        ("", ""),
        ("5", "'5"),  # would be a number
        ("-2.5", "'-2.5"),
        ("TRUE", "'TRUE"),  # would be a boolean
        ("=1+2", "'=1+2"),  # would be a formula
        ("2026-01-02", "'2026-01-02"),  # would be a date
        ("'x", "'x"),  # already literal
    ],
)  # fmt: skip
def test_literal_raw(text, raw):
    assert literal_raw(text) == raw


@pytest.mark.parametrize(
    ("value", "raw"),
    [
        (None, ""),
        (True, "TRUE"),
        (False, "FALSE"),
        (3, "3"),
        (2.5, "2.5"),
        (-0.125, "-0.125"),
        (CellError("#N/A"), "=#N/A"),
        (CellError("#DIV/0!"), "=#DIV/0!"),
        ("text", "text"),
        ("12", "'12"),  # numeric text stays text
        ("FALSE", "'FALSE"),
    ],
)  # fmt: skip
def test_value_raw(value, raw):
    assert value_raw(value) == raw


def test_edit_text_of_no_cell():
    assert edit_text(None) == "" and edit_text(None, DE) == ""


def test_edit_text_of_a_formula_follows_the_locale():
    cell = Cell(raw="=SUM(1.5,2)", formula=parse_formula("=SUM(1.5,2)"))
    assert edit_text(cell) == "=SUM(1.5,2)"
    assert edit_text(cell, DE) == "=SUM(1,5;2)"


def test_edit_text_of_an_unparsable_formula_is_its_raw_text():
    cell = Cell(raw="=SUM(1.5,", formula=None)
    assert edit_text(cell) == "=SUM(1.5,"
    assert edit_text(cell, DE) == "=SUM(1.5,"  # unparsable: not localized


def test_edit_text_of_a_value():
    cell = Cell(raw="1234.5", value=1234.5)
    assert edit_text(cell) == "1234.5"
    assert edit_text(cell, DE) == "1234,5"


@pytest.mark.parametrize(
    ("raw", "loc", "expected"),
    [
        ("=SUM(1.5,2)", DE, "=SUM(1,5;2)"),
        ("=SUM(1.5,2)", CANONICAL, "=SUM(1.5,2)"),
        ("=IF(A1>0.5,1,0)", DE, "=IF(A1>0,5;1;0)"),
        ("=SUM(1.5,", DE, "=SUM(1.5,"),  # invalid: unchanged
        ("=(", DE, "=("),
    ],
)  # fmt: skip
def test_localize_formula(raw, loc, expected):
    assert localize_formula(raw, loc) == expected
