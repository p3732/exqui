# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""User input parsing and value display formatting (Excel format-code subset).

Supported number format codes:
  General, @ (text), 0, 0.00, #,##0, #,##0.00, 0%, 0.00%, 0.00E+00,
  literal prefixes/suffixes ("€ "#,##0.00, 0.0" kg"),
  date/time codes: yyyy yy mmmm mmm mm m dddd ddd dd d hh h mm ss AM/PM.
Up to four ';' sections, with [colors] and [conditions].
"""

import datetime as dt
import functools
import math
import re
import unicodedata
from contextlib import suppress
from dataclasses import dataclass

from ..base import dates
from ..base.values import (
    CellError,
    Comparison,
    format_general,
    is_number,
)
from .localization import CANONICAL, NumberLocale

GENERAL = "General"
TEXT = "@"


@dataclass(frozen=True, slots=True)
class ParsedInput:
    kind: str  # 'empty', 'formula', 'value'
    value: object = None
    number_format: str | None = None  # suggested format, e.g. '0%'


_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
_TIME_SUFFIX = r"(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?"


@dataclass(frozen=True, slots=True)
class _Patterns:
    number: re.Pattern
    percent: re.Pattern
    date: re.Pattern | None


@functools.cache
def _patterns(loc: NumberLocale) -> _Patterns:
    d, g = re.escape(loc.decimal), "[" + re.escape(loc.group_chars()) + "]"
    number = re.compile(rf"^[+-]?(?:\d{{1,3}}(?:{g}\d{{3}})+|\d+)?(?:{d}\d*)?(?:[eE][+-]?\d+)?$")
    percent = re.compile(rf"^([+-]?(?:\d+{d}?\d*|{d}\d+))\s*%$")
    date = None
    if loc.date_order != "ymd" or loc.date_sep != "-":
        groups = {"d": r"(?P<d>\d{1,2})", "m": r"(?P<m>\d{1,2})", "y": r"(?P<y>\d{4}|\d{2})"}
        body = re.escape(loc.date_sep).join(groups[ch] for ch in loc.date_order)
        date = re.compile("^" + body + _TIME_SUFFIX + "$")
    return _Patterns(number, percent, date)


def _datetime_serial(y, mo, d, h, mi, s) -> float | None:
    year = int(y)
    if len(str(y)) == 2:
        year += 2000 if year < 30 else 1900
    try:
        value = dt.datetime(year, int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None
    return dates.to_serial(value)


def _decimals_format(digits: str, loc: NumberLocale) -> str:
    decimals = len(digits.split(loc.decimal)[1]) if loc.decimal in digits else 0
    return "." + "0" * decimals if decimals else ""


def parse_input(
    text: str, number_format: str = GENERAL, loc: NumberLocale = CANONICAL
) -> ParsedInput:
    """Interpret what the user typed into a cell, following `loc`."""
    if text == "":
        return ParsedInput("empty")
    if text.startswith("=") and len(text) > 1:
        return ParsedInput("formula")
    if number_format == TEXT:
        return ParsedInput("value", text)
    if text.startswith("'"):
        return ParsedInput("value", text[1:])
    s = text.strip()
    up = s.upper()
    if up in ("TRUE", "FALSE"):
        return ParsedInput("value", up == "TRUE")
    pats = _patterns(loc)
    if any(ch.isdigit() for ch in s) and pats.number.match(s):
        canonical = "".join(ch for ch in s if ch not in loc.group_chars()).replace(loc.decimal, ".")
        try:
            value = float(canonical)
        except ValueError:
            pass
        else:
            fmt = None
            if "e" in s.lower():
                fmt = "0.00E+00"
            elif any(ch in loc.group_chars() for ch in s):
                fmt = "#,##0" + _decimals_format(s, loc)
            return ParsedInput("value", value, fmt)
    m = pats.percent.match(s)
    if m:
        value = float(m.group(1).replace(loc.decimal, ".")) / 100
        return ParsedInput("value", value, "0" + _decimals_format(m.group(1), loc) + "%")
    m = _ISO_DATE_RE.match(s)
    if m:
        serial = _datetime_serial(*m.groups())
        if serial is not None:
            fmt = "yyyy-mm-dd" + (" hh:mm" if m.group(4) else "") + (":ss" if m.group(6) else "")
            return ParsedInput("value", serial, fmt)
    m = pats.date.match(s) if pats.date is not None else None
    if m:
        h, mi, sec = m.group(4), m.group(5), m.group(6)
        serial = _datetime_serial(m.group("y"), m.group("m"), m.group("d"), h, mi, sec)
        if serial is not None:
            fmt = loc.date_format + (" hh:mm" if h else "") + (":ss" if sec else "")
            return ParsedInput("value", serial, fmt)
    m = _TIME_RE.match(s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if h < 24 and mi < 60 and sec < 60:
            return ParsedInput(
                "value", (h * 3600 + mi * 60 + sec) / 86400, "hh:mm" + (":ss" if m.group(3) else "")
            )
    return ParsedInput("value", text)


def canonical_number(x: float) -> str:
    """Shortest canonical text that parses back to exactly x."""
    s = format_general(x)
    with suppress(ValueError):
        if float(s) == x:
            return s
    return repr(float(x))


def value_to_raw(
    text: str, number_format: str = GENERAL, loc: NumberLocale = CANONICAL
) -> tuple[str, str | None]:
    """Locale-specific (non-formula) input -> (canonical raw text, suggested format)."""
    parsed = parse_input(text, number_format, loc)
    if parsed.kind == "empty":
        return "", None
    v = parsed.value
    if isinstance(v, bool):
        return ("TRUE" if v else "FALSE"), None
    if is_number(v):
        return canonical_number(v), parsed.number_format
    # text: keep as typed if the canonical parser reads it back unchanged
    back = parse_input(text, number_format, CANONICAL)
    if back.kind == "value" and back.value == v and isinstance(back.value, str):
        return text, None
    return "'" + v, None


def value_edit_text(
    raw: str, value, number_format: str = GENERAL, loc: NumberLocale = CANONICAL
) -> str:
    """Canonical (non-formula) cell content -> text for the editor in `loc`."""
    if is_number(value):
        if number_format not in (GENERAL, TEXT) and is_date_format(number_format.split(";", 1)[0]):
            whole = value == int(value)
            if value < 1 and not whole:
                return format_number(value, "hh:mm:ss", loc)
            return format_number(value, loc.date_format + ("" if whole else " hh:mm:ss"), loc)
        if "%" in number_format:
            return loc.localize_number(format_general(value * 100)) + "%"
        return loc.localize_number(format_general(value))
    if isinstance(value, str):
        # prefix with ' only if the text would otherwise be read as something else
        back = parse_input(value, number_format, loc)
        return value if back.kind == "value" and back.value == value else "'" + value
    return raw


# ------------------------------------------------------------------ display

_DATE_TOKEN_RE = re.compile(
    r'"[^"]*"|\\.|\[h+\]|\[m+\]|\[s+\]|yyyy|yy|mmmmm|mmmm|mmm|mm|m|dddd|ddd|dd|d|hh|h|ss|s|am/pm|a/p|.',
    re.IGNORECASE,
)
_NUM_PART_RE = re.compile(
    r'^(?P<pre>(?:"[^"]*"|\\.|[^0#?.,"\\])*?)'
    r"(?P<num>(?:[0#?][0#?,]*(?:\.[0#?]*)?|\.[0#?]+)(?:[Ee][+-][0#]+)?)"
    r"(?P<post>.*)$"
)


def _strip_literals(s: str) -> str:
    return re.sub(r'"([^"]*)"|\\(.)', lambda m: m.group(1) or m.group(2) or "", s)


def is_date_format(fmt: str) -> bool:
    if re.search(r"\[(h+|m+|s+)\]", fmt, re.IGNORECASE):
        return True  # elapsed time
    plain = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", fmt).lower()
    return any(ch in plain for ch in "ydhs") or ("m" in plain and "0" not in plain)


def _format_date(x: float, fmt: str) -> str:
    if x < 0:
        return "#" * 6
    elapsed = {"h": x * 24, "m": x * 1440, "s": x * 86400}
    try:
        d = dates.from_serial(x)
    except OverflowError:
        return "#" * 6
    tokens = _DATE_TOKEN_RE.findall(fmt)
    ampm = any(t.lower() in ("am/pm", "a/p") for t in tokens)
    out = []
    for i, tok in enumerate(tokens):
        low = tok.lower()
        if low.startswith("[") and len(low) > 2:
            # elapsed time: total hours/minutes/seconds
            total = int(elapsed[low[1]] + 1e-9)
            out.append(str(total).zfill(len(low) - 2))
            continue
        if low.startswith('"'):
            out.append(tok[1:-1])
        elif low.startswith("\\"):
            out.append(tok[1:])
        elif low == "yyyy":
            out.append(f"{d.year:04d}")
        elif low == "yy":
            out.append(f"{d.year % 100:02d}")
        elif low in ("m", "mm"):
            # minutes if directly after hours or before seconds
            prev = next((t.lower() for t in reversed(tokens[:i]) if t.strip(" :.")), "")
            nxt = next((t.lower() for t in tokens[i + 1 :] if t.strip(" :.")), "")
            if prev.lstrip("[").startswith("h") or nxt.lstrip("[").startswith("s"):
                out.append(f"{d.minute:02d}" if low == "mm" else str(d.minute))
            else:
                out.append(f"{d.month:02d}" if low == "mm" else str(d.month))
        elif low == "mmm":
            out.append(d.strftime("%b"))
        elif low == "mmmm":
            out.append(d.strftime("%B"))
        elif low == "mmmmm":
            out.append(d.strftime("%B")[:1])
        elif low == "d":
            out.append(str(d.day))
        elif low == "dd":
            out.append(f"{d.day:02d}")
        elif low == "ddd":
            out.append(d.strftime("%a"))
        elif low == "dddd":
            out.append(d.strftime("%A"))
        elif low in ("h", "hh"):
            h = (d.hour % 12 or 12) if ampm else d.hour
            out.append(f"{h:02d}" if low == "hh" else str(h))
        elif low in ("s", "ss"):
            out.append(f"{d.second:02d}" if low == "ss" else str(d.second))
        elif low == "am/pm":
            out.append("AM" if d.hour < 12 else "PM")
        elif low == "a/p":
            out.append("A" if d.hour < 12 else "P")
        else:
            out.append(tok)
    return "".join(out)


def _grouped(digits: str) -> str:
    head = len(digits) % 3 or 3
    return ",".join([digits[:head]] + [digits[i : i + 3] for i in range(head, len(digits), 3)])


def _format_numeric(x: float, fmt: str, loc: NumberLocale) -> str:
    m = _NUM_PART_RE.match(fmt)
    if m is None:  # no digit placeholders: only literal text
        return _strip_literals(fmt)
    pre, spec, post = m.group("pre"), m.group("num"), m.group("post")
    percent = "%" in pre or "%" in post
    if percent:
        x *= 100
    pre, post = _strip_literals(pre), _strip_literals(post)
    sci = re.search(r"[Ee][+-]", spec)
    if sci:
        mantissa = spec[: sci.start()]
        decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
        exp_digits = len(spec) - sci.end()
        s = f"{x:.{decimals}E}"
        mant, exp = s.split("E")
        sign = "-" if exp.startswith("-") else "+"
        return f"{pre}{loc.localize_number(mant)}E{sign}{abs(int(exp)):0{exp_digits}d}{post}"
    int_part, _, frac_part = spec.partition(".")
    decimals = len(frac_part)
    group = "," in int_part
    s = f"{abs(x):{',' if group else ''}.{decimals}f}"
    head, _, frac = s.partition(".")
    # optional decimals: '#' drops an insignificant zero, '?' shows a space
    digits = list(frac)
    for k in range(decimals - 1, -1, -1):
        if frac_part[k] == "0" or digits[k] != "0":
            break
        digits[k] = "" if frac_part[k] == "#" else " "
    frac = "".join(digits)
    # integer part: no '0' placeholder hides a lone zero; '?' pads with spaces
    min_int = int_part.replace(",", "").count("0")
    q_int = int_part.count("?")
    if min_int == 0 and head == "0":
        head = ""
    plain = head.replace(",", "")
    if len(plain) < min_int:  # '0' padding: 5 in "000" is 005
        plain = plain.rjust(min_int, "0")
        head = _grouped(plain) if group else plain
    pad = min_int + q_int - max(len(head.replace(",", "")), min_int)
    if q_int and pad > 0:
        head = " " * min(pad, q_int) + head
    s = head + ("." + frac if frac else "")
    negative = x < 0 and any(ch in "123456789" for ch in s)
    return f"{'-' if negative else ''}{pre}{loc.localize_number(s)}{post}"


# ----------------------------------------------------- format sections

# [Red] etc. use the GNOME palette so they stay readable in dark mode
_NAMED_COLORS = {
    "black": "#000000",
    "white": "#ffffff",
    "red": "#e01b24",
    "green": "#26a269",
    "blue": "#1c71d8",
    "yellow": "#e5a50a",
    "magenta": "#c061cb",
    "cyan": "#1a9a9a",
}
_INDEXED_COLORS = [
    "#000000",
    "#ffffff",
    "#e01b24",
    "#26a269",
    "#1c71d8",
    "#e5a50a",
    "#c061cb",
    "#1a9a9a",
]  # [Color1]..[Color8]
_CONDITION_RE = re.compile(r"^(<=|>=|<>|<|>|=)\s*(-?\d+(?:\.\d*)?)$")


# Marks a fill character ("*x"): kept with fill=True for renderers to repeat to
# cell width; otherwise shown once.
FILL = "\x1f"


def _finish(text: str, fill: bool) -> str:
    return text if fill else text.replace(FILL, "")


@dataclass(frozen=True, slots=True)
class _Section:
    code: str  # cleaned code (no colors, conditions, padding)
    color: str | None = None
    condition: tuple[Comparison, float] | None = None


# format code tokens: quoted literals and backslash escapes (shared by all
# scanners), "_x"/"*x" padding and fill, [tags], single characters;
# unterminated quotes and tags run to the end
_LITERAL = r'"[^"]*"?|\\.'
_SECTION_TOKENS = re.compile(_LITERAL + r"|\[[^\]]*\]?|.", re.DOTALL)
_CODE_TOKENS = re.compile(_LITERAL + r"|[_*].|\[[^\]]*\]?|.", re.DOTALL)


def _split_sections(fmt: str) -> list[str]:
    sections, current = [], []
    for tok in _SECTION_TOKENS.findall(fmt):
        if tok == ";":
            sections.append("".join(current))
            current = []
        else:
            current.append(tok)
    sections.append("".join(current))
    return sections


@functools.lru_cache(maxsize=512)
def _parse_section(text: str) -> _Section:
    color = condition = None
    out = []
    for tok in _CODE_TOKENS.findall(text):
        if len(tok) == 2 and tok[0] == "_":
            out.append(" ")  # space as wide as the next character
        elif len(tok) == 2 and tok[0] == "*":
            out.append(FILL + '"' + tok[1].replace('"', "") + '"')
        elif tok[0] == "[":
            inner = tok[1:-1]
            low = inner.lower()
            if low in _NAMED_COLORS:
                color = _NAMED_COLORS[low]
            elif low.startswith("color") and low[5:].isdigit():
                n = int(low[5:])
                color = _INDEXED_COLORS[n - 1] if 1 <= n <= len(_INDEXED_COLORS) else None
            elif _CONDITION_RE.match(inner):
                m = _CONDITION_RE.match(inner)
                condition = (Comparison(m.group(1)), float(m.group(2)))
            elif inner.startswith("$"):
                symbol = inner[1:].split("-", 1)[0]  # [$€-407] -> €, [$-407] -> ""
                if symbol:
                    out.append('"' + symbol.replace('"', "") + '"')
            elif re.fullmatch(r"[hms]+", low):
                out.append("[" + low + "]")  # elapsed time
            # other tags ([DBNum1], …) are ignored
        else:
            out.append(tok)
    return _Section("".join(out), color, condition)


def _condition_holds(cond: tuple[Comparison, float], x: float) -> bool:
    op, v = cond
    return op.test_numbers(x, v)


def _choose_section(fmt: str, x: float) -> tuple[_Section, bool]:
    """Section for number x and whether its absolute value is formatted."""
    raw_sections = _split_sections(fmt)
    numeric = [_parse_section(t) for t in raw_sections[:3]]
    if any(sec.condition for sec in numeric):
        for sec in numeric:
            if sec.condition and _condition_holds(sec.condition, x):
                return sec, False
        rest = [sec for sec in numeric if not sec.condition]
        return (rest[0] if rest else numeric[-1]), False
    if len(numeric) == 1 or (x > 0) or (x == 0 and len(numeric) == 2):
        return numeric[0], False
    if x < 0:
        return numeric[1], True
    return numeric[2], False


def _split_code(code: str, keyword: str) -> list[str]:
    """Split at `keyword` (case-insensitive) outside literals and escapes."""
    parts, start = [], 0
    pattern = _LITERAL + "|(" + re.escape(keyword) + ")"
    for m in re.finditer(pattern, code, re.IGNORECASE | re.DOTALL):
        if m.group(1):
            parts.append(code[start : m.start()])
            start = m.end()
    parts.append(code[start:])
    return parts


def _format_section(x: float, sec: _Section, loc: NumberLocale) -> str:
    code = sec.code
    if not code.strip():
        return ""
    parts = _split_code(code, "general")
    if len(parts) > 1:
        return (
            _strip_literals(parts[0])
            + loc.localize_number(format_general(x))
            + _strip_literals("".join(parts[1:]))
        )
    if is_date_format(code):
        return _format_date(x, code)
    return _format_numeric(x, code, loc)


def format_number(x: float, fmt: str, loc: NumberLocale = CANONICAL, fill: bool = False) -> str:
    if not fmt or fmt == GENERAL or fmt == TEXT:
        return loc.localize_number(format_general(x))
    sec, use_abs = _choose_section(fmt, x)
    return _finish(_format_section(abs(x) if use_abs else x, sec, loc), fill)


def format_text(text: str, fmt: str, fill: bool = False) -> str:
    """Strings use the fourth section (or an '@' section) if there is one."""
    if not fmt or fmt in (GENERAL, TEXT):
        return text
    sections = _split_sections(fmt)
    candidate = sections[3] if len(sections) >= 4 else (sections[0] if len(sections) == 1 else None)
    if candidate is None or "@" not in candidate:
        return text
    parts = _split_code(_parse_section(candidate).code, "@")
    if len(parts) == 1:
        return text  # '@' only inside literals
    return _finish(text.join(_strip_literals(p) for p in parts), fill)


def format_color(value, fmt: str) -> str | None:
    """Color from the number format ([Red] etc.) for value."""
    if not fmt or fmt in (GENERAL, TEXT) or "[" not in fmt:
        return None
    if is_number(value):
        return _choose_section(fmt, float(value))[0].color
    if isinstance(value, str):
        sections = _split_sections(fmt)
        if len(sections) >= 4:
            return _parse_section(sections[3]).color
    return None


def format_value(
    value, number_format: str = GENERAL, loc: NumberLocale = CANONICAL, fill: bool = False
) -> str:
    """Display text of a value; numbers use the separators of `loc`.
    fill=True keeps FILL markers for renderers that expand them."""
    if value is None:
        return ""
    if isinstance(value, CellError):
        return value.code
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if is_number(value):
        return format_number(float(value), number_format, loc, fill)
    return format_text(str(value), number_format, fill)


ROUNDED = "~ "  # prefix of rounded compact numbers


def compact_number(
    x: float, loc: NumberLocale = CANONICAL, digits: int = 6, chars: int = 10
) -> str:
    """x in at most `digits` digits (exponent included), in scientific notation
    when too large or small; ROUNDED prefix when rounded. Fewer digits if longer than
    `chars` characters, the prefix counting as one."""
    exact = float(f"{x:.15g}")  # float noise is no rounding
    for n in range(digits, 0, -1):
        text = _fixed(exact, n) or _scientific(exact, n)
        rounded = float(text) != exact
        if len(text) + rounded <= chars:
            break
    text = text.replace(".", loc.decimal)
    return ROUNDED + text if rounded else text


def _trim_zeros(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


def _fixed(x: float, digits: int) -> str | None:
    if x == 0:
        return "0"
    exp = math.floor(math.log10(abs(x)))
    if not -3 <= exp < digits:
        return None
    text = f"{x:.{digits - max(exp + 1, 1)}f}"  # a leading 0 counts as digit
    if len(text.lstrip("-").replace(".", "")) > digits:  # rounded up to 10^digits
        return None
    return _trim_zeros(text)


def _scientific(x: float, digits: int) -> str:
    exp_len = len(str(abs(math.floor(math.log10(abs(x))))))
    while True:
        mantissa, exp = f"{x:.{max(digits - 1 - exp_len, 0)}e}".split("e")
        exp = int(exp)
        if len(str(abs(exp))) == exp_len:  # else rounding changed the exponent
            return f"{_trim_zeros(mantissa)}E{exp}"
        exp_len = len(str(abs(exp)))


def default_alignment(value) -> str:
    if isinstance(value, (bool, CellError)):
        return "center"
    if is_number(value):
        return "right"
    return "left"


# cell types in display order; their codes depend on the locale (date order, currency)
CELL_TYPES = (
    "automatic",
    "text",
    "number",
    "percent",
    "scientific",
    "accounting",
    "financial",
    "currency",
    "date",
    "time",
    "datetime",
    "duration",
)
# example value per type
CELL_TYPE_SAMPLES = {
    "automatic": None,
    "text": None,
    "number": 1000.12,
    "percent": 0.1012,
    "scientific": 1000.12,
    "accounting": -1000.12,
    "financial": -1000.12,
    "currency": 1000.12,
    "date": 39717.66597222222,  # 2008-09-26 15:59:00
    "time": 39717.66597222222,
    "datetime": 39717.66597222222,
    "duration": 1.0006944444444446,  # 24:01:00
}


def currency_code(
    loc: NumberLocale,
    decimals: int = 2,
    symbol: str | None = None,
    before: bool | None = None,
    accounting: bool = False,
) -> str:
    """Currency format code; symbol/position default to the locale's, spacing
    too when at the locale's position. Other symbols get a [$kr] tag, as quoted
    they could be any text."""
    symbol = loc.currency_symbol if symbol is None else symbol
    before = loc.currency_before if before is None else before
    if before == loc.currency_before and loc.currency_space is not None:
        space = " " if loc.currency_space else ""
    else:
        space = "" if before else " "
    if symbol in ("", loc.currency_symbol) or any(ch in symbol for ch in '-[]"'):
        shown = '"' + symbol.replace('"', '""') + '"'
    else:
        shown = f"[${symbol}]"
    number = "#,##0" + ("." + "0" * decimals if decimals > 0 else "")
    if accounting:
        dashes = '"-"' + "?" * decimals
        if before:
            return f"_({shown}* {number}_);_({shown}* ({number});_({shown}* {dashes}_);_(@_)"
        return f"_-* {number} {shown}_-;-* {number} {shown}_-;_-* {dashes} {shown}_-;_-@_-"
    return f"{shown}{space}{number}" if before else f"{number}{space}{shown}"


def cell_type_format(kind: str, loc: NumberLocale = CANONICAL) -> str:
    """Format code of a cell type in `loc`."""
    return {
        "automatic": GENERAL,
        "text": TEXT,
        "number": "#,##0.00",
        "percent": "0.00%",
        "scientific": "0.00E+00",
        "accounting": currency_code(loc, accounting=True),
        "financial": "#,##0.00;(#,##0.00)",
        "currency": currency_code(loc),
        "date": loc.date_format,
        "time": "hh:mm:ss",
        "datetime": loc.date_format + " hh:mm:ss",
        "duration": "[h]:mm:ss",
    }[kind]


def currency_symbol(number_format: str, loc: NumberLocale = CANONICAL) -> str | None:
    """Symbol or code of a format's currency, None without one."""
    # quoted texts and [$€-407] currency tags
    literals = re.findall(r'"([^"]*)"|\[\$([^\]-]*)', number_format)
    for _quoted, tag in literals:
        if tag.strip():
            return tag.strip()
    for quoted, _tag in literals:
        sign = next((i for i, ch in enumerate(quoted) if unicodedata.category(ch) == "Sc"), None)
        if sign is not None:
            letters = re.search(r"[A-Z]{0,3}$", quoted[:sign]).group()  # US$
            return letters + quoted[sign]
        if (code := re.search(r"[A-Z]{3}", quoted)) is not None:
            return code.group()
        if loc.currency_symbol in quoted:
            return loc.currency_symbol
    return None


def cell_type(number_format: str, loc: NumberLocale = CANONICAL) -> str | None:
    """Cell type of a format: exact match, else by kind ("0%" percent, "hh:mm"
    time, "#,##0.0 [$€]" currency); None if none fits."""
    for kind in CELL_TYPES:
        if cell_type_format(kind, loc) == number_format:
            return kind
    stripped = number_format.strip()
    if number_format == GENERAL or stripped.lower() in ("", "general"):
        return "automatic"
    if stripped == TEXT:
        return "text"
    first = number_format.split(";", 1)[0]
    if is_date_format(first):
        plain = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", first).lower()
        if re.search(r"\[(h+|m+|s+)\]", first, re.IGNORECASE):
            return "duration"
        has_date = "y" in plain or "d" in plain
        has_time = "h" in plain or "s" in plain
        if has_date and has_time:
            return "datetime"
        return "time" if has_time or not has_date else "date"
    plain = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", number_format).lower()
    if currency_symbol(number_format, loc) is not None:
        if "*" in number_format:
            return "accounting"
        return "currency"
    if "e+" in plain or "e-" in plain:
        return "scientific"
    if "%" in plain:
        return "percent"
    if ";(" in plain:
        return "financial"
    if "0" in plain or "#" in plain or "?" in plain:
        return "number"
    return None


MAX_DECIMALS = 15


def _section_decimals(section: str, delta: int) -> str:
    """Change first number's decimals by `delta`; literals, [tags], _x/*x/\\x
    untouched."""
    tokens = _CODE_TOKENS.findall(section)
    placeholders = set("0#?")
    start = next((i for i, t in enumerate(tokens) if t in placeholders), None)
    if start is None:
        return section
    end = start  # the number: placeholders, group separators, one decimal point
    while end < len(tokens) and (tokens[end] in placeholders or tokens[end] in ",."):
        end += 1
    number = "".join(tokens[start:end])
    if set(number) == {"?"}:  # accounting's zero ("-"??): room for the decimals
        number = number + "?" * delta if delta > 0 else number[: max(1, len(number) + delta)]
        return "".join(tokens[:start]) + number + "".join(tokens[end:])
    whole, point, frac = number.partition(".")
    frac = frac.rstrip(",")  # trailing commas scale; keep them after the decimals
    scale = number[len(whole) + len(point) + len(frac) :] if point else ""
    if not point:
        stripped = whole.rstrip(",")
        whole, scale = stripped, whole[len(stripped) :]
    if delta > 0:
        frac = (frac + "0" * delta)[:MAX_DECIMALS]
    else:
        frac = frac[: max(0, len(frac) + delta)]
    number = whole + ("." + frac if frac else "") + scale
    return "".join(tokens[:start]) + number + "".join(tokens[end:])


def change_decimals(number_format: str, delta: int, value=None) -> str:
    """Change decimals by `delta` in every section. General starts from the
    places shown for `value`; text and date/time formats are unchanged."""
    fmt = number_format or GENERAL
    stripped = fmt.strip()
    if stripped == TEXT or is_date_format(fmt):
        return number_format
    if stripped.lower() == "general":
        shown = 0
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            mantissa = format_value(value, GENERAL).lower().split("e", 1)[0]
            shown = len(mantissa.partition(".")[2])
        decimals = max(0, min(MAX_DECIMALS, shown + delta))
        return "0." + "0" * decimals if decimals else "0"
    return ";".join(_section_decimals(s, delta) for s in _split_sections(fmt))
