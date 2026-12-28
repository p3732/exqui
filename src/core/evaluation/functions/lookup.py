# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Lookup and reference functions: VLOOKUP, INDEX, MATCH, XLOOKUP, OFFSET, ..."""

from ...base.address import MAX_COLS, MAX_ROWS, Range, col_name
from ...base.values import NA, REF, VALUE, CellError, FormulaError, compare, type_rank
from ...formula import r1c1
from ...formula.criteria import wildcard_regex
from ...formula.function_names import FunctionName as F
from ...formula.nodes import Area, Name, Ref
from ..evaluator import ArrayValue, Grid, RangeValue, evaluate_node, scalar
from ._registry import boolean, builtin, integer, range_arg, text, value


def _same_value(v, key) -> bool:
    """Exact lookup match: same kind of value, text case-insensitively."""
    return v is not None and type_rank(v) == type_rank(key) and compare(v, key) == 0


def _lookup_index(values: list, key, mode: int) -> int:
    """mode 0: exact, 1: largest <= key (sorted asc), -1: smallest >= key (desc)."""
    if mode == 0:
        if isinstance(key, str) and any(ch in key for ch in "*?~"):
            rx = wildcard_regex(key)
            for i, v in enumerate(values):
                if isinstance(v, str) and rx.fullmatch(v):
                    return i
            raise FormulaError(NA)
        for i, v in enumerate(values):
            if _same_value(v, key):
                return i
        raise FormulaError(NA)
    best = -1
    for i, v in enumerate(values):
        if v is None or isinstance(v, CellError):
            continue
        if (isinstance(v, str)) != isinstance(key, str):
            continue
        c = compare(v, key)
        if mode == 1:
            if c <= 0:
                best = i
            else:
                break
        else:
            if c >= 0:
                best = i
            else:
                break
    if best < 0:
        raise FormulaError(NA)
    return best


def _table_lookup(ctx, key, table, index, approx, vertical: bool):
    """VLOOKUP (vertical)/HLOOKUP: key in first column/row, result from column/row `index`."""
    table = range_arg(table)
    k = value(ctx, key)
    n = integer(ctx, index)
    if n < 1:
        raise FormulaError(VALUE)
    rows, cols = table.used_shape()
    if vertical:
        first = [table.get(i, 0) for i in range(rows)]
    else:
        first = [table.get(0, j) for j in range(cols)]
    i = _lookup_index(first, k, 1 if boolean(ctx, approx) else 0)
    if n > (table.cols if vertical else table.rows):
        raise FormulaError(REF)
    return table.get(i, n - 1) if vertical else table.get(n - 1, i)


@builtin(F.VLOOKUP, 3, 4)
def _vlookup(ctx, key, table, col, approx=True):
    return _table_lookup(ctx, key, table, col, approx, vertical=True)


@builtin(F.HLOOKUP, 3, 4)
def _hlookup(ctx, key, table, row, approx=True):
    return _table_lookup(ctx, key, table, row, approx, vertical=False)


@builtin(F.MATCH, 2, 3)
def _match(ctx, key, rng, mode=1.0):
    k = value(ctx, key)
    m = integer(ctx, mode)
    m = 0 if m == 0 else (1 if m > 0 else -1)
    return float(_lookup_index(range_arg(rng).line(), k, m) + 1)


@builtin(F.INDEX, 2, 3)
def _index(ctx, rng, row, col=None):
    rng = range_arg(rng)
    r = integer(ctx, row)
    c = integer(ctx, col) if col is not None else 1
    if col is None and rng.rows == 1:  # INDEX(A1:E1, 3) indexes the row
        r, c = 1, r
    if not (0 <= r <= rng.rows and 0 <= c <= rng.cols):
        raise FormulaError(REF)
    if r and c:
        return rng.get(r - 1, c - 1)
    # 0 refers to the whole column/row
    top, bottom = (0, rng.rows - 1) if r == 0 else (r - 1, r - 1)
    left, right = (0, rng.cols - 1) if c == 0 else (c - 1, c - 1)
    if isinstance(rng, RangeValue):
        base = rng.range
        part = Range(base.top + top, base.left + left, base.top + bottom, base.left + right)
        return RangeValue(rng.sheet, part)
    return ArrayValue(
        [[rng.get(i, j) for j in range(left, right + 1)] for i in range(top, bottom + 1)]
    )


@builtin(F.ROW, 0, 1)
def _row(ctx, ref=None):
    if ref is None:
        return float(ctx.row + 1)
    return float(range_arg(ref).range.top + 1)


@builtin(F.COLUMN, 0, 1)
def _column(ctx, ref=None):
    if ref is None:
        return float(ctx.col + 1)
    return float(range_arg(ref).range.left + 1)


@builtin(F.ROWS, 1, 1)
def _rows(ctx, ref):
    return float(_shape(ctx, ref)[0])


@builtin(F.COLUMNS, 1, 1)
def _columns(ctx, ref):
    return float(_shape(ctx, ref)[1])


def _shape(ctx, v) -> tuple[int, int]:
    if isinstance(v, Grid):
        return v.rows, v.cols
    value(ctx, v)  # errors stay errors
    return 1, 1


def _next_value(values: list, order, key, mode: int) -> int | None:
    """Index of next smaller (mode -1) or larger (1) value of key's kind; first in search
    order among equals."""
    best = None
    for i in order:
        v = values[i]
        if v is None or isinstance(v, CellError) or type_rank(v) != type_rank(key):
            continue
        c = compare(v, key)
        if mode == -1 and c < 0 and (best is None or compare(v, values[best]) > 0):
            best = i
        if mode == 1 and c > 0 and (best is None or compare(v, values[best]) < 0):
            best = i
    return best


@builtin(F.XLOOKUP, 3, 6)
def _xlookup(ctx, key, lookup, returns, if_not_found=None, match_mode=0.0, search_mode=1.0):
    k = value(ctx, key)
    lookup, returns = range_arg(lookup), range_arg(returns)
    values = lookup.line()
    vertical = lookup.range.cols == 1
    mode, search = integer(ctx, match_mode), integer(ctx, search_mode)
    if mode not in (-1, 0, 1, 2) or search not in (-2, -1, 1, 2):
        raise FormulaError(VALUE)
    order = range(len(values)) if search > 0 else range(len(values) - 1, -1, -1)
    if mode == 2 and isinstance(k, str):
        rx = wildcard_regex(k)
        found = next(
            (i for i in order if isinstance(values[i], str) and rx.fullmatch(values[i])), None
        )
    else:  # wildcards only in mode 2, unlike MATCH/VLOOKUP
        found = next((i for i in order if _same_value(values[i], k)), None)
    if found is None and mode in (-1, 1):
        found = _next_value(values, order, k, mode)
    if found is None:
        if if_not_found is not None:
            return scalar(if_not_found, ctx)
        raise FormulaError(NA)
    return returns.get(found, 0) if vertical else returns.get(0, found)


@builtin(F.INDIRECT, 1, 2, volatile=True)
def _indirect(ctx, ref_text, a1=True):
    from ...formula.parser import ParseError, parse_formula

    ref_text = text(ctx, ref_text).strip()
    r1c1_style = not boolean(ctx, a1)
    if r1c1_style:
        try:
            ref_text = r1c1.to_a1(ref_text, ctx.row, ctx.col)
            r1c1_style = False  # now A1 text
        except r1c1.OutsideSheet:
            raise FormulaError(REF) from None
        except ValueError:
            pass  # names read the same in both styles
    try:
        node = parse_formula("=" + ref_text)
    except ParseError:
        node = None
    if not isinstance(node, Name if r1c1_style else (Ref, Area, Name)):
        raise FormulaError(REF)
    return evaluate_node(node, ctx)


@builtin(F.ADDRESS, 2, 5)
def _address(ctx, row, col, abs_num=1.0, a1=True, sheet=None):
    from ...formula.parser import quote_sheet

    r, c, kind = integer(ctx, row), integer(ctx, col), integer(ctx, abs_num)
    if not (1 <= r <= MAX_ROWS and 1 <= c <= MAX_COLS and 1 <= kind <= 4):
        raise FormulaError(VALUE)
    row_abs, col_abs = kind in (1, 2), kind in (1, 3)
    if boolean(ctx, a1):
        ref = f"{'$' if col_abs else ''}{col_name(c - 1)}{'$' if row_abs else ''}{r}"
    else:
        ref = r1c1.address(r, c, row_abs, col_abs)
    return ref if sheet is None else quote_sheet(text(ctx, sheet)) + "!" + ref


def _trim_lines(lines: list, mode: int) -> tuple[int, int]:
    """(first, end) without blank (all-None) lines: mode 1 leading, 2 trailing, 3 both."""
    filled = [i for i, line in enumerate(lines) if any(v is not None for v in line)]
    if not filled:
        return (0, 1) if mode else (0, len(lines))  # all blank: first only
    return (filled[0] if mode & 1 else 0), (filled[-1] + 1 if mode & 2 else len(lines))


@builtin(F.TRIMRANGE, 1, 3)
def _trimrange(ctx, reference, trim_rows=None, trim_cols=None):
    """Without blank outer rows/columns; trim_rows/trim_cols: 0 none, 1 leading, 2 trailing,
    3 both (default)."""
    rows = 3 if trim_rows is None else integer(ctx, trim_rows)
    cols = 3 if trim_cols is None else integer(ctx, trim_cols)
    if not (0 <= rows <= 3 and 0 <= cols <= 3):
        raise FormulaError(VALUE)
    if isinstance(reference, RangeValue):
        if not (rows or cols):
            return reference
        used = reference.sheet.trimmed(reference.range, rows, cols)
        if used is None:
            raise FormulaError(REF)
        return RangeValue(reference.sheet, used)
    if isinstance(reference, ArrayValue):
        matrix = reference.matrix
        top, bottom = _trim_lines(matrix, rows)
        left, right = _trim_lines([list(col) for col in zip(*matrix, strict=True)], cols)
        return ArrayValue([row[left:right] for row in matrix[top:bottom]])
    if isinstance(reference, CellError):
        raise FormulaError(reference)
    if reference is None or not isinstance(reference, (int, float, str, bool)):
        raise FormulaError(VALUE)  # unions, 3D references
    return reference


@builtin(F.OFFSET, 3, 5, volatile=True)
def _offset(ctx, reference, rows, cols, height=None, width=None):

    if not isinstance(reference, RangeValue):
        raise FormulaError(VALUE)
    base = reference.range
    top, left = base.top + integer(ctx, rows), base.left + integer(ctx, cols)
    h = integer(ctx, height) if height is not None else base.rows
    w = integer(ctx, width) if width is not None else base.cols
    if h < 1 or w < 1 or top < 0 or left < 0 or top + h > MAX_ROWS or left + w > MAX_COLS:
        raise FormulaError(REF)
    return RangeValue(reference.sheet, Range(top, left, top + h - 1, left + w - 1))
