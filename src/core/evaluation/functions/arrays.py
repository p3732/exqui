# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Dynamic array functions: SEQUENCE, FILTER, SORT, SORTBY, UNIQUE, TEXTSPLIT, TRANSPOSE,
VSTACK, HSTACK. Results spill; omitted arguments arrive as None."""

import re
from functools import cmp_to_key

from ...base.address import MAX_COLS, MAX_ROWS
from ...base.values import (
    CALC,
    NA,
    NUM,
    VALUE,
    CellError,
    FormulaError,
    compare_sort_keys,
    sort_key,
    to_bool,
    to_number,
)
from ...formula.function_names import FunctionName as F
from ..evaluator import ARRAY_COMPUTE_LIMIT, ArrayValue, Grid, as_matrix, scalar
from ._registry import builtin, integer, text, value


def matrix(ctx, v) -> list[list]:
    """Any argument as rows of values (scalar: 1×1)."""
    if isinstance(v, Grid):
        m = as_matrix(v)
        if m is not None:
            return m
    v = scalar(v, ctx)
    return [[v]]


def _result(rows: list[list]) -> ArrayValue:
    if not rows or not rows[0]:
        raise FormulaError(CALC)  # empty arrays cannot be shown
    return ArrayValue(rows)


def _transpose(rows: list[list]) -> list[list]:
    return [list(col) for col in zip(*rows, strict=True)]


def _flag(ctx, v, default: bool = False) -> bool:
    return default if v is None else to_bool(scalar(v, ctx))


def _whole(ctx, v, default: int) -> int:
    return default if v is None else integer(ctx, v)


@builtin(F.SEQUENCE, 1, 4)
def _sequence(ctx, rows, cols=None, start=None, step=None):
    n, m = _whole(ctx, rows, 1), _whole(ctx, cols, 1)
    if n < 0 or m < 0:
        raise FormulaError(VALUE)
    if n == 0 or m == 0:
        raise FormulaError(CALC)
    if n > MAX_ROWS or m > MAX_COLS:
        raise FormulaError(VALUE)
    if n * m > ARRAY_COMPUTE_LIMIT:
        raise FormulaError(NUM)
    first = 1.0 if start is None else to_number(value(ctx, start))
    inc = 1.0 if step is None else to_number(value(ctx, step))
    return ArrayValue([[first + (i * m + j) * inc for j in range(m)] for i in range(n)])


def _include(ctx, v, rows: int, cols: int) -> tuple[list[bool], bool]:
    """FILTER's include argument: (flags, flags select columns)."""
    m = matrix(ctx, v)
    if len(m[0]) == 1 and len(m) == rows:
        line, by_col = [r[0] for r in m], False
    elif len(m) == 1 and len(m[0]) == cols:
        line, by_col = m[0], True
    else:
        raise FormulaError(VALUE)
    flags = []
    for x in line:
        if isinstance(x, CellError):
            raise FormulaError(x)
        flags.append(False if x is None or x == "" else to_bool(x))
    return flags, by_col


@builtin(F.FILTER, 2, 3)
def _filter(ctx, array, include, if_empty=None):
    rows = matrix(ctx, array)
    flags, by_col = _include(ctx, include, len(rows), len(rows[0]))
    if by_col:
        out = [[x for x, keep in zip(row, flags, strict=True) if keep] for row in rows]
        out = out if out[0] else []
    else:
        out = [row for row, keep in zip(rows, flags, strict=True) if keep]
    if not out:
        if if_empty is None:
            raise FormulaError(CALC)
        return if_empty
    return ArrayValue(out)


def _descending_flags(ctx, v, count: int) -> list[bool]:
    """Sort orders (1 asc, -1 desc) as descending flags."""
    line = [1.0] if v is None else [x for row in matrix(ctx, v) for x in row]
    out = []
    for x in line:
        n = to_number(x)
        if n not in (1, -1):
            raise FormulaError(VALUE)
        out.append(n == -1)
    if len(out) == 1:
        out *= count
    if len(out) != count:
        raise FormulaError(VALUE)
    return out


def _sorted(rows: list[list], keys: list[tuple[list, bool]]) -> list[list]:
    """Stable sort; keys: ([key value per row], descending)."""
    prepared = [([sort_key(k[i]) for k, _d in keys], i) for i in range(len(rows))]

    def compare(a, b):
        for ka, kb, (_values, descending) in zip(a[0], b[0], keys, strict=True):
            result = compare_sort_keys(ka, kb, descending)
            if result:
                return result
        return 0

    return [rows[i] for _k, i in sorted(prepared, key=cmp_to_key(compare))]


@builtin(F.SORT, 1, 4)
def _sort(ctx, array, sort_index=None, sort_order=None, by_col=None):
    rows = matrix(ctx, array)
    horizontal = _flag(ctx, by_col)
    if horizontal:
        rows = _transpose(rows)
    indexes = [1.0] if sort_index is None else [x for r in matrix(ctx, sort_index) for x in r]
    columns = []
    for x in indexes:
        k = int(to_number(x))
        if not 1 <= k <= len(rows[0]):
            raise FormulaError(VALUE)
        columns.append(k - 1)
    orders = _descending_flags(ctx, sort_order, len(columns))
    out = _sorted(rows, [([r[c] for r in rows], d) for c, d in zip(columns, orders, strict=True)])
    return ArrayValue(_transpose(out) if horizontal else out)


@builtin(F.SORTBY, 2, None)
def _sortby(ctx, array, *by_and_orders):
    rows = matrix(ctx, array)
    pairs = list(by_and_orders) + ([None] if len(by_and_orders) % 2 else [])
    horizontal = None
    keys = []
    for by, order in zip(pairs[::2], pairs[1::2], strict=True):
        m = matrix(ctx, by)
        if len(m[0]) == 1 and len(m) == len(rows) and horizontal is not True:
            line, horizontal = [r[0] for r in m], False
        elif len(m) == 1 and len(m[0]) == len(rows[0]) and horizontal is not False:
            line, horizontal = m[0], True
        else:
            raise FormulaError(VALUE)
        keys.append((line, _descending_flags(ctx, order, 1)[0]))
    if horizontal:
        return ArrayValue(_transpose(_sorted(_transpose(rows), keys)))
    return ArrayValue(_sorted(rows, keys))


def _unique_key(v):
    """Text case-insensitive (Excel)."""
    if isinstance(v, str):
        return ("s", v.casefold())
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, CellError):
        return ("e", v.code)
    return ("n", 0.0 if v is None else float(v))


@builtin(F.UNIQUE, 1, 3)
def _unique(ctx, array, by_col=None, exactly_once=None):
    rows = matrix(ctx, array)
    horizontal = _flag(ctx, by_col)
    if horizontal:
        rows = _transpose(rows)
    counts: dict[tuple, int] = {}
    first: dict[tuple, list] = {}
    for row in rows:
        key = tuple(_unique_key(v) for v in row)
        counts[key] = counts.get(key, 0) + 1
        first.setdefault(key, row)
    once = _flag(ctx, exactly_once)
    out = [row for key, row in first.items() if not once or counts[key] == 1]
    if not out:
        raise FormulaError(CALC)
    return ArrayValue(_transpose(out) if horizontal else out)


def _delimiters(ctx, v) -> list[str]:
    if v is None:
        return []
    out = [text(ctx, x) if not isinstance(x, str) else x for row in matrix(ctx, v) for x in row]
    if any(d == "" for d in out):
        raise FormulaError(VALUE)
    return out


def _splitter(delims: list[str], ignore_case: bool):
    if not delims:
        return lambda s: [s]
    # longer delimiters first, so "--" wins over "-"
    pattern = re.compile(
        "|".join(re.escape(d) for d in sorted(delims, key=len, reverse=True)),
        re.IGNORECASE if ignore_case else 0,
    )
    return pattern.split


@builtin(F.TEXTSPLIT, 2, 6)
def _textsplit(
    ctx,
    source,
    col_delimiter,
    row_delimiter=None,
    ignore_empty=None,
    match_mode=None,
    pad_with=None,
):
    s = text(ctx, source)
    col_delims, row_delims = _delimiters(ctx, col_delimiter), _delimiters(ctx, row_delimiter)
    if not col_delims and not row_delims:
        raise FormulaError(VALUE)
    ignore_case = _whole(ctx, match_mode, 0) == 1
    skip_empty = _flag(ctx, ignore_empty)
    split_cols, split_rows = _splitter(col_delims, ignore_case), _splitter(row_delims, ignore_case)
    lines = [line for line in split_rows(s) if not (skip_empty and line == "")]
    rows = [[x for x in split_cols(line) if not (skip_empty and x == "")] for line in lines]
    rows = [row for row in rows if row] or [[""]]
    width = max(len(row) for row in rows)
    pad = NA if pad_with is None else value(ctx, pad_with)
    return ArrayValue([row + [pad] * (width - len(row)) for row in rows])


@builtin(F.TRANSPOSE, 1, 1)
def _transpose_fn(ctx, array):
    return _result(_transpose(matrix(ctx, array)))


def _stack(ctx, arrays, vertical: bool) -> ArrayValue:
    parts = [matrix(ctx, a) for a in arrays if a is not None]
    if not vertical:
        parts = [_transpose(p) for p in parts]
    width = max(len(p[0]) for p in parts)
    out = [row + [NA] * (width - len(row)) for p in parts for row in p]
    rows, cols = (len(out), width) if vertical else (width, len(out))
    if rows > MAX_ROWS or rows * cols > ARRAY_COMPUTE_LIMIT:
        raise FormulaError(NUM)
    return ArrayValue(out if vertical else _transpose(out))


@builtin(F.VSTACK, 1, None)
def _vstack(ctx, *arrays):
    return _stack(ctx, arrays, vertical=True)


@builtin(F.HSTACK, 1, None)
def _hstack(ctx, *arrays):
    return _stack(ctx, arrays, vertical=False)
