# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell types of number formats."""

import pytest
from exqui.core.text.formatting import (
    CELL_TYPE_SAMPLES,
    CELL_TYPES,
    cell_type,
    cell_type_format,
    format_value,
)
from exqui.core.text.localization import NumberLocale

GERMAN = NumberLocale(
    decimal=",",
    group=".",
    date_order="dmy",
    date_sep=".",
    currency_symbol="€",
    currency_before=False,
)
US = NumberLocale()


def test_examples_like_google_sheets():
    shown = {
        k: format_value(CELL_TYPE_SAMPLES[k], cell_type_format(k, GERMAN), GERMAN).strip()
        for k in CELL_TYPES
        if CELL_TYPE_SAMPLES[k] is not None
    }
    assert shown == {
        "number": "1.000,12", "percent": "10,12%", "scientific": "1,00E+03",
        "accounting": "- 1.000,12 €", "financial": "(1.000,12)", "currency": "1.000,12 €",
        "date": "26.09.2008", "time": "15:59:00",
        "datetime": "26.09.2008 15:59:00", "duration": "24:01:00",
    }  # fmt: skip
    assert format_value(1000.12, cell_type_format("currency", US), US) == "$1,000.12"


def test_every_type_is_found_and_formats_by_kind():
    for loc in (GERMAN, US):
        for kind in CELL_TYPES:
            assert cell_type(cell_type_format(kind, loc), loc) == kind, (kind, loc)
    kinds = {
        "0": "number", "0.0": "number", "#,##0.0": "number", "0%": "percent",
        "0.0E+00": "scientific", "dd.mm.yy": "date", "yyyy-mm-dd": "date", "mmm yyyy": "date",
        "hh:mm": "time", "[h]:mm": "duration", "yyyy-mm-dd hh:mm": "datetime", "@": "text",
        '#,##0.00 "€"': "currency", '"$"#,##0': "currency",
        '#,##0.00 [$€-407]': "currency", "#,##0;(#,##0)": "financial",
        '_-* #,##0.00 [$€-407]_-;-* #,##0.00 [$€-407]_-;_-* "-"?? [$€-407]_-;_-@_-': "accounting",
        "#,##0.00 [$kr-41D]": "currency", '* 0 "₺"': "accounting", '0 "kr"': "number",
        "General": "automatic", '"x"': None,
    }  # fmt: skip
    for fmt, expected in kinds.items():
        assert cell_type(fmt, GERMAN) == expected, fmt


def test_currency_of_a_format():
    from exqui.core.text.formatting import currency_symbol

    symbols = {
        '#,##0.00 "€"': "€", '"US$"#,##0': "US$", '#,##0.00 [$€-407]': "€", '#,##0 "CHF"': "CHF",
        '0 "€ each"': "€", '_-* 0 "-"??_-;0 "$"': "$", '#,##0;(#,##0)': None, '0.0 "pcs"': None,
        "[$-407]dd.mm.yyyy": None, "#,##0.00 [$kr-41D]": "kr", "[$Fr.] 0": "Fr.", '0 "₺"': "₺",
        '"Sum in USD "0 [$kr]': "kr", '0 "kr"': None, '0 "[$kr]"': "$", '0 "A₿"': "A₿",
    }  # fmt: skip
    for fmt, expected in symbols.items():
        assert currency_symbol(fmt, GERMAN) == expected, fmt
    assert currency_symbol('0 "Kč"', NumberLocale(currency_symbol="Kč")) == "Kč"


def test_custom_currencies_are_found_as_such():
    from exqui.core.text.formatting import currency_code, currency_symbol

    for symbol in ("kr", "Kč", "Fr.", "DM", "₺", "Taler", "$"):
        for accounting in (False, True):
            for before in (False, True):
                code = currency_code(GERMAN, 2, symbol, before, accounting)
                kind = "accounting" if accounting else "currency"
                assert (cell_type(code, GERMAN), currency_symbol(code, GERMAN)) == (kind, symbol)
                assert symbol in format_value(1234.5, code, GERMAN)
    assert currency_code(GERMAN, 2, "kr") == "#,##0.00 [$kr]"
    assert currency_code(GERMAN, 2, "€") == cell_type_format("currency", GERMAN)
    # not possible in a tag
    assert currency_code(GERMAN, 0, "a-b") == '#,##0 "a-b"'
    assert currency_code(GERMAN, 0, "") == '#,##0 ""'


def test_change_decimals():
    from exqui.core.text.formatting import change_decimals

    more = {
        "0": "0.0", "0.00": "0.000", "#,##0.00": "#,##0.000", "0%": "0.0%", "0.0%": "0.00%",
        "0.00E+00": "0.000E+00", "#,##0.00;(#,##0.00)": "#,##0.000;(#,##0.000)",
        '#,##0.00 "€"': '#,##0.000 "€"', '"$"#,##0': '"$"#,##0.0', "#,##0,": "#,##0.0,",
        '_-* #,##0.00 [$€-407]_-;-* #,##0.00 [$€-407]_-;_-* "-"?? [$€-407]_-;_-@_-':
            '_-* #,##0.000 [$€-407]_-;-* #,##0.000 [$€-407]_-;_-* "-"??? [$€-407]_-;_-@_-',
        "@": "@", "dd.mm.yyyy": "dd.mm.yyyy", "[h]:mm:ss": "[h]:mm:ss",
    }  # fmt: skip
    for fmt, expected in more.items():
        assert change_decimals(fmt, 1) == expected, fmt
    fewer = {"0.00": "0.0", "0.0": "0", "0": "0", "0.0%": "0%", "#,##0.0,": "#,##0,"}
    for fmt, expected in fewer.items():
        assert change_decimals(fmt, -1) == expected, fmt
    assert change_decimals("General", 1, 1.25) == "0.000"
    assert change_decimals("General", -1, 1.25) == "0.0"
    assert change_decimals("General", 1, 7) == "0.0"
    assert change_decimals("General", -1, "text") == "0"
    assert change_decimals("0." + "0" * 15, 1).count("0") == 16


@pytest.mark.parametrize(
    ("x", "fmt", "shown"),
    [
        (5, "000", "005"),
        (-5, "000", "-005"),
        (5.5, "000.0", "005.5"),
        (7, "#,000,000", "000,007"),
        (1234, "000", "1234"),
        (5, "?00", " 05"),
    ],
)
def test_zero_placeholders_pad(x, fmt, shown):
    assert format_value(x, fmt) == shown
