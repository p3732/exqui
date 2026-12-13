# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Text functions: CONCAT, LEFT, FIND, SUBSTITUTE, TEXT, TEXTBEFORE, ..."""

import re

from ...base.values import NA, VALUE, FormulaError, is_number, to_number, to_text
from ...formula.criteria import wildcard_regex
from ...formula.function_names import FunctionName as F
from ...text.formatting import format_value, parse_input
from ..evaluator import Grid, scalar
from ._registry import boolean, builtin, expand, integer, text


def _texts(args):
    """Args as texts; ranges cell by cell (row-wise, used area)."""
    for a in expand(args):
        if isinstance(a, Grid):
            rows, cols = a.used_shape()
            for i in range(rows):
                for j in range(cols):
                    yield to_text(a.get(i, j))
        else:
            yield to_text(a)


@builtin(F.CONCAT, 1)
def _concat(ctx, *args):
    return "".join(_texts(args))


@builtin(F.CONCATENATE, 1)
def _concatenate(ctx, *args):
    return "".join(text(ctx, a) for a in args)


@builtin(F.TEXTJOIN, 3)
def _textjoin(ctx, delim, ignore_empty, *args):
    sep, skip = text(ctx, delim), boolean(ctx, ignore_empty)
    return sep.join(s for s in _texts(args) if s or not skip)


@builtin(F.LEN, 1, 1)
def _len(ctx, x):
    return float(len(text(ctx, x)))


@builtin(F.LEFT, 1, 2)
def _left(ctx, s, n=1.0):
    k = integer(ctx, n)
    if k < 0:
        raise FormulaError(VALUE)
    return text(ctx, s)[:k]


@builtin(F.RIGHT, 1, 2)
def _right(ctx, s, n=1.0):
    k = integer(ctx, n)
    if k < 0:
        raise FormulaError(VALUE)
    t = text(ctx, s)
    return t[max(len(t) - k, 0) :] if k else ""


@builtin(F.MID, 3, 3)
def _mid(ctx, s, start, n):
    a, k = integer(ctx, start), integer(ctx, n)
    if a < 1 or k < 0:
        raise FormulaError(VALUE)
    return text(ctx, s)[a - 1 : a - 1 + k]


def _per_char(t: str, change) -> str:
    """Change case letter by letter: ß stays ß instead of becoming SS."""
    return "".join(c2 if len(c2 := change(c)) == 1 else c for c in t)


@builtin(F.UPPER, 1, 1)
def _upper(ctx, s):
    return _per_char(text(ctx, s), str.upper)


@builtin(F.LOWER, 1, 1)
def _lower(ctx, s):
    return _per_char(text(ctx, s), str.lower)


@builtin(F.PROPER, 1, 1)
def _proper(ctx, s):
    def word(m):
        w = m.group()
        return _per_char(w[0], str.upper) + w[1:]

    return re.sub(r"[^\W\d_]+", word, _per_char(text(ctx, s), str.lower))


@builtin(F.TRIM, 1, 1)
def _trim(ctx, s):
    return re.sub(r" +", " ", text(ctx, s)).strip(" ")


@builtin(F.REPT, 2, 2)
def _rept(ctx, s, n):
    k = integer(ctx, n)
    if k < 0:
        raise FormulaError(VALUE)
    return text(ctx, s) * k


@builtin(F.FIND, 2, 3)
def _find(ctx, needle, hay, start=1.0):
    i = integer(ctx, start)
    h = text(ctx, hay)
    if i < 1 or i > len(h) + 1:
        raise FormulaError(VALUE)
    pos = h.find(text(ctx, needle), i - 1)
    if pos < 0:
        raise FormulaError(VALUE)
    return float(pos + 1)


@builtin(F.SEARCH, 2, 3)
def _search(ctx, needle, hay, start=1.0):
    i = integer(ctx, start)
    h = text(ctx, hay)
    if i < 1 or i > len(h) + 1:
        raise FormulaError(VALUE)
    m = wildcard_regex(text(ctx, needle)).search(h, i - 1)
    if m is None:
        raise FormulaError(VALUE)
    return float(m.start() + 1)


@builtin(F.SUBSTITUTE, 3, 4)
def _substitute(ctx, s, old, new, instance=None):
    t, o, n = text(ctx, s), text(ctx, old), text(ctx, new)
    if not o:
        return t
    if instance is None:
        return t.replace(o, n)
    k = integer(ctx, instance)
    if k < 1:
        raise FormulaError(VALUE)
    pos = -1
    for _ in range(k):
        pos = t.find(o, pos + 1)
        if pos < 0:
            return t
    return t[:pos] + n + t[pos + len(o) :]


@builtin(F.VALUE, 1, 1)
def _value(ctx, s):

    v = scalar(s, ctx)
    if is_number(v):
        return v
    parsed = parse_input(to_text(v))
    if is_number(parsed.value):
        return parsed.value
    raise FormulaError(VALUE)


@builtin(F.TEXT, 2, 2)
def _text(ctx, value, fmt):

    v = scalar(value, ctx)
    if isinstance(v, str):
        try:
            v = to_number(v)
        except FormulaError:
            return v
    return format_value(v, text(ctx, fmt))


def _text_split_at(ctx, value, delimiter, instance, match_mode, match_end, if_not_found, before):
    t, d = text(ctx, value), text(ctx, delimiter)
    n = integer(ctx, instance) if instance is not None else 1
    match_mode = 0.0 if match_mode is None else match_mode
    match_end = 0.0 if match_end is None else match_end
    if n == 0 or not d:
        raise FormulaError(VALUE)
    hay, needle = (t.lower(), d.lower()) if integer(ctx, match_mode) == 1 else (t, d)
    found, start = [], 0  # (position, delimiter length)
    while True:
        pos = hay.find(needle, start)
        if pos < 0:
            break
        found.append((pos, len(d)))
        start = pos + len(needle)
    if integer(ctx, match_end) == 1:
        # text end counts as an extra empty delimiter (text start for negative instance)
        if n > 0:
            found.append((len(t), 0))
        else:
            found.insert(0, (0, 0))
    if abs(n) > len(found):
        if if_not_found is not None:
            return scalar(if_not_found, ctx)
        raise FormulaError(NA)
    pos, length = found[n - 1] if n > 0 else found[n]
    return t[:pos] if before else t[pos + length :]


@builtin(F.TEXTBEFORE, 2, 6)
def _textbefore(
    ctx, value, delimiter, instance=1.0, match_mode=0.0, match_end=0.0, if_not_found=None
):
    return _text_split_at(
        ctx, value, delimiter, instance, match_mode, match_end, if_not_found, before=True
    )


@builtin(F.TEXTAFTER, 2, 6)
def _textafter(
    ctx, value, delimiter, instance=1.0, match_mode=0.0, match_end=0.0, if_not_found=None
):
    return _text_split_at(
        ctx, value, delimiter, instance, match_mode, match_end, if_not_found, before=False
    )


@builtin(F.EXACT, 2, 2)
def _exact(ctx, a, b):
    return text(ctx, a) == text(ctx, b)


@builtin(F.CLEAN, 1, 1)
def _clean(ctx, s):
    return "".join(ch for ch in text(ctx, s) if ord(ch) >= 32)


@builtin(F.CHAR, 1, 1)
def _char(ctx, n):
    code = integer(ctx, n)
    if not 1 <= code <= 255:
        raise FormulaError(VALUE)
    return bytes([code]).decode("cp1252", errors="replace")


@builtin(F.CODE, 1, 1)
def _code(ctx, s):
    t = text(ctx, s)
    if not t:
        raise FormulaError(VALUE)
    try:
        return float(t[0].encode("cp1252")[0])
    except UnicodeEncodeError:
        return float(ord(t[0]))


@builtin(F.HYPERLINK, 1, 2)
def _hyperlink(ctx, link, friendly=None):
    return scalar(friendly, ctx) if friendly is not None else text(ctx, link)
