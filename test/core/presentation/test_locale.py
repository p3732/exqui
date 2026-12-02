import datetime as dt

import pytest
from exqui.core import dates
from exqui.core.editing.commands import SetCells
from exqui.core.fileio import csv_io
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.model.workbook import Workbook
from exqui.core.presentation import localization
from exqui.core.presentation.formatting import cell_type_format, format_value, parse_input
from exqui.core.presentation.localization import CANONICAL, NumberLocale, _date_convention
from exqui.core.presentation.userinput import edit_text, to_raw

DE = NumberLocale(",", ".", "dmy", ".")
US = NumberLocale(".", ",", "mdy", "/")
FR = NumberLocale(",", " ", "dmy", "/")

NOV26 = dates.to_serial(dt.date(2026, 11, 26))


def test_date_convention():
    assert _date_convention("%d.%m.%Y") == ("dmy", ".")
    assert _date_convention("%m/%d/%Y") == ("mdy", "/")
    assert _date_convention("%Y-%m-%d") == ("ymd", "-")
    assert _date_convention("garbage") == ("ymd", "-")
    assert DE.date_format == "dd.mm.yyyy" and US.date_format == "mm/dd/yyyy"
    assert DE.arg_sep == ";" and US.arg_sep == ","
    assert cell_type_format("date", DE) == "dd.mm.yyyy"


@pytest.mark.parametrize("pattern,order,sep", [
    ("dd.MM.yyyy", "dmy", "."), ("d.M.yy", "dmy", "."), ("M/d/yyyy", "mdy", "/"),
    ("yyyy-MM-dd", "ymd", "-"), ("dd/MM/yyyy", "dmy", "/"), ("yyyy'年'M'月'd'日'", "ymd", "-"),
])  # fmt: skip
def test_windows_date_pattern(pattern, order, sep):
    """Windows short date patterns (GetLocaleInfoEx) give the same conventions;
    unusable ones (only literals between the fields) fall back to ISO."""
    assert _date_convention(localization._windows_date_format(pattern)) == (order, sep)


def test_from_system_without_date_format(monkeypatch):
    """Without a short date format (no nl_langinfo, as on Windows, and no
    replacement) numbers and currency still follow the locale."""
    monkeypatch.setattr(localization.locale, "setlocale", lambda category, value=None: "de_DE")
    monkeypatch.setattr(
        localization.locale,
        "localeconv",
        lambda: {"decimal_point": ",", "thousands_sep": ".", "currency_symbol": "€",
                 "p_cs_precedes": 0, "p_sep_by_space": 1},
    )  # fmt: skip

    def missing():
        raise AttributeError("nl_langinfo")

    monkeypatch.setattr(localization, "_date_format", missing)
    loc = localization.from_system()
    assert (loc.decimal, loc.group) == (",", ".")
    assert (loc.currency_symbol, loc.currency_before) == ("€", False)
    assert (loc.date_order, loc.date_sep) == (CANONICAL.date_order, CANONICAL.date_sep)


@pytest.mark.parametrize("loc,text,value,fmt", [
    (DE, "3,5", 3.5, None), (DE, "-1.234,5", -1234.5, "#,##0.0"), (DE, "1.5", "1.5", None),
    (DE, "12,5%", 0.125, "0.0%"), (DE, "26.11.2026", NOV26, "dd.mm.yyyy"),
    (DE, "26.11.26", NOV26, "dd.mm.yyyy"), (DE, "2026-11-26", NOV26, "yyyy-mm-dd"),
    (DE, "26.11.2026 12:00", NOV26 + 0.5, "dd.mm.yyyy hh:mm"), (DE, "31.02.2026", "31.02.2026", None),
    (US, "1,234.5", 1234.5, "#,##0.0"), (US, "11/26/2026", NOV26, "mm/dd/yyyy"), (US, "3,5", "3,5", None),
    (FR, "1 234,5", 1234.5, "#,##0.0"), (FR, "1 234,5", 1234.5, "#,##0.0"),
    (FR, "26/11/2026", NOV26, "dd/mm/yyyy"),
])  # fmt: skip
def test_parse_localized(loc, text, value, fmt):
    p = parse_input(text, loc=loc)
    if isinstance(value, float):
        assert p.value == pytest.approx(value)
    else:
        assert p.value == value
    assert p.number_format == fmt


@pytest.mark.parametrize("value,fmt,expected", [
    (1234.5, "#,##0.00", "1.234,50"), (3.5, "General", "3,5"), (0.125, "0.00%", "12,50%"),
    (12345.678, "0.00E+00", "1,23E+04"), (NOV26, "dd.mm.yyyy", "26.11.2026"), (True, "General", "TRUE"),
])  # fmt: skip
def test_format_localized(value, fmt, expected):
    assert format_value(value, fmt, DE) == expected


@pytest.mark.parametrize("loc,text,raw,fmt", [
    (DE, "3,5", "3.5", None), (DE, "1.5", "'1.5", None), (DE, "hello", "hello", None),
    (DE, "=ROUND(2,5;0)+SUM(A1:A3;1,5)", "=ROUND(2.5,0)+SUM(A1:A3,1.5)", None),
    (DE, "true", "TRUE", None), (DE, "12,5%", "0.125", "0.0%"), (DE, "26.11.2026", "46352", "dd.mm.yyyy"),
    (US, "3,5", "3,5", None), (US, "=SUM(1,2)", "=SUM(1,2)", None), (CANONICAL, "'007", "'007", None),
])  # fmt: skip
def test_to_raw(loc, text, raw, fmt):
    assert to_raw(text, loc=loc) == (raw, fmt)


def test_german_formula_separator_rejects_comma():
    from exqui.core.formula import ParseError

    with pytest.raises(ParseError):
        to_raw("=SUM(A1,A2)", loc=DE)


@pytest.mark.parametrize("loc", [CANONICAL, DE, US, FR])
@pytest.mark.parametrize("text", [
    "3.5", "3,5", "1.234,5", "1,234.5", "12%", "12,5%", "26.11.2026", "11/26/2026", "2026-11-26 13:45",
    "12:30", "hello", "'007", "007", "TRUE", "1.5", "=SUM(A1:A3)*2", "=ROUND(1,5;0)", "=ROUND(1.5,0)",
    "-0,001", "1e5",
])  # fmt: skip
def test_edit_roundtrip(loc, text):
    """Committing unchanged editor text keeps the cell as is."""
    try:
        raw, fmt = to_raw(text, loc=loc)
    except Exception:
        return  # invalid formula in this locale
    wb = Workbook.new()
    sheet = wb.sheets[0]
    style = DEFAULT_STYLE.with_(number_format=fmt) if fmt else DEFAULT_STYLE
    wb.execute(SetCells(sheet, {(0, 0): (raw, style)}))
    shown = edit_text(sheet.cell(0, 0), loc)
    assert to_raw(shown, style.number_format, loc)[0] == raw, shown


def test_values_are_locale_independent():
    raw_de, _fmt = to_raw("3,5", loc=DE)
    raw_us, _ = to_raw("3.5", loc=US)
    assert raw_de == raw_us == "3.5"


def test_csv_localized(tmp_path):
    path = tmp_path / "de.csv"
    path.write_text("Name;Betrag\nfoo;1,5\nbar;=B2*2\nbaz;1.234,5\n", encoding="utf-8")
    wb = csv_io.load(str(path), DE)
    sheet = wb.sheets[0]
    assert sheet.value(1, 1) == 1.5 and sheet.value(2, 1) == 3 and sheet.value(3, 1) == 1234.5
    out = tmp_path / "out.csv"
    csv_io.save(sheet, str(out), DE)
    assert out.read_text().splitlines() == ["Name;Betrag", "foo;1,5", "bar;3", "baz;1.234,5"]


def test_currency_from_monetary_locale():
    from exqui.core.presentation.localization import FALLBACK_CURRENCY, _currency

    swiss = {"currency_symbol": "CHF", "p_cs_precedes": 1, "p_sep_by_space": 1}
    assert _currency(swiss) == ("CHF", True, True)
    euro = {"currency_symbol": "€", "p_cs_precedes": 0, "p_sep_by_space": 1}
    assert _currency(euro) == ("€", False, True)
    dollar = {"currency_symbol": "$", "p_cs_precedes": 1, "p_sep_by_space": 0}
    assert _currency(dollar) == ("$", True, False)
    # C or uninstalled LC_MONETARY: no symbol, CHAR_MAX values
    empty = {"currency_symbol": "", "p_cs_precedes": 127, "p_sep_by_space": 127}
    assert _currency(empty) == FALLBACK_CURRENCY == ("€", False, True)


def test_currency_code_spacing():
    from exqui.core.presentation.formatting import currency_code

    swiss = NumberLocale(".", "'", currency_symbol="CHF", currency_before=True, currency_space=True)
    assert currency_code(swiss) == '"CHF" #,##0.00'
    assert currency_code(swiss, before=False) == '#,##0.00 "CHF"'
    assert currency_code(CANONICAL) == '"$"#,##0.00'  # no locale spacing: none before
    assert format_value(1234.5, currency_code(swiss), swiss) == "CHF 1'234.50"
