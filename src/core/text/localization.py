# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Locale conventions for user-facing number, date and formula text.

Cells store canonical text (English formula syntax, '.' decimals, ISO dates);
NumberLocale applies only at the UI boundary (input, editor text, display).
"""

import functools
import locale
import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NumberLocale:
    decimal: str = "."
    group: str = ","
    date_order: str = "ymd"  # short date field order
    date_sep: str = "-"
    currency_symbol: str = "$"
    currency_before: bool = True  # "$1.00" vs "1,00 €"
    currency_space: bool | None = None  # between symbol and number; None: only after it

    @property
    def arg_sep(self) -> str:
        """Function argument separator in formulas."""
        return ";" if self.decimal == "," else ","

    @property
    def date_format(self) -> str:
        """Short date format code (4-digit year)."""
        parts = {"d": "dd", "m": "mm", "y": "yyyy"}
        return self.date_sep.join(parts[ch] for ch in self.date_order)

    def localize_number(self, text: str) -> str:
        """Canonical numeric text ('1,234.5') -> locale text ('1.234,5')."""
        if self.decimal == "." and self.group == ",":
            return text
        return text.translate({ord("."): self.decimal, ord(","): self.group})

    def group_chars(self) -> str:
        """Accepted group separators on input (any space if group is a space)."""
        spaces = " \u00a0\u202f"
        return spaces if self.group in spaces else self.group


CANONICAL = NumberLocale()

_C_LOCALES = {"C", "POSIX", "C.UTF-8", "C.utf8"}
# currency without a monetary locale (LC_MONETARY C or not installed): "1.00 €"
FALLBACK_CURRENCY = ("€", False, True)


def _date_convention(d_fmt: str) -> tuple[str, str]:
    order = "".join(ch.lower() for ch in re.findall(r"%([dmyY])", d_fmt))
    order = "".join(dict.fromkeys(order))
    seps = re.findall(r"%[dmyY]([^%]+)%", d_fmt)
    if sorted(order) != ["d", "m", "y"] or not seps:
        return CANONICAL.date_order, CANONICAL.date_sep
    return order, seps[0]


def from_system() -> NumberLocale:
    """Conventions of the process locale (call locale.setlocale first)."""
    try:
        conv = locale.localeconv()
        numeric = locale.setlocale(locale.LC_NUMERIC)
        time_locale = locale.setlocale(locale.LC_TIME)
        d_fmt = locale.nl_langinfo(locale.D_FMT)
    except locale.Error, AttributeError, ValueError:
        return CANONICAL
    if numeric in _C_LOCALES:
        decimal, group = ".", ","
    else:
        decimal = conv.get("decimal_point") or "."
        group = conv.get("thousands_sep") or ("." if decimal == "," else ",")
        if group == decimal:
            group = "." if decimal == "," else ","
    if time_locale in _C_LOCALES:
        order, sep = CANONICAL.date_order, CANONICAL.date_sep
    else:
        order, sep = _date_convention(d_fmt)
    return NumberLocale(decimal, group, order, sep, *_currency(conv))


def _currency(conv: dict) -> tuple[str, bool, bool | None]:
    """(symbol, before number?, space between) from LC_MONETARY localeconv()."""
    symbol = (conv.get("currency_symbol") or "").strip()
    if not symbol:
        return FALLBACK_CURRENCY
    precedes, spaced = conv.get("p_cs_precedes"), conv.get("p_sep_by_space")
    before = FALLBACK_CURRENCY[1] if precedes not in (0, 1) else bool(precedes)
    # 1: space between symbol and number; 0, 2 (space next to the sign): none
    return symbol, before, None if spaced not in (0, 1, 2) else spaced == 1


@functools.cache
def system_locale() -> NumberLocale:
    return from_system()
