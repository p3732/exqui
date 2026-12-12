# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Evaluate a formula AST against a workbook."""

import math
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..base.address import Range
from ..base.values import (
    CALC,
    CIRC,
    COMPARISONS,
    DIV0,
    NA,
    NAME,
    NULL,
    NUM,
    REF,
    VALUE,
    CellError,
    FormulaError,
    check_number,
    compare,
    is_number,
    to_number,
    to_text,
)
from ..formula.nodes import (
    Area,
    ArrayLit,
    Binary,
    Boolean,
    Call,
    ErrorLit,
    Invoke,
    Missing,
    Name,
    Number,
    Paren,
    Ref,
    Single,
    SpillRef,
    String,
    StructRef,
    Unary,
    Union,
)
from ..model.names import at_cell, lookup
from ..model.tables import find, resolve

if TYPE_CHECKING:
    from ..model.sheet import Sheet
    from ..model.workbook import Workbook


@dataclass(slots=True)
class Context:
    workbook: Workbook
    sheet: Sheet
    row: int
    col: int
    # element-wise operators on ranges/arrays (inside function arguments)
    array: bool = False
    # names bound by LET
    locals: dict | None = None
    # defined names being evaluated (self-use is circular)
    names_in_use: tuple = ()

    def resolve_sheet(self, name: str | None, book: str | None = None) -> Sheet:
        if book is not None:  # values of another workbook, as last read
            linked = self.workbook.external.get(book.casefold())
            sheet = linked.sheet(name) if linked is not None else None
            if sheet is None:
                raise FormulaError(REF)
            return sheet
        if name is None:
            return self.sheet
        sheet = self.workbook.sheet_by_name(name)
        if sheet is None or sheet.chart is not None:  # chart sheets have no cells
            raise FormulaError(REF)
        return sheet

    def resolve_sheets(self, first: str, last: str) -> list:
        """3D-reference worksheets in workbook order; chart sheets skipped."""
        a, b = self.workbook.sheet_by_name(first), self.workbook.sheet_by_name(last)
        if a is None or b is None:
            raise FormulaError(REF)
        sheets = self.workbook.sheets
        i, j = sorted((sheets.index(a), sheets.index(b)))
        return [s for s in sheets[i : j + 1] if s.chart is None]


class Grid:
    """Rectangular block of values: cells (RangeValue) or an array (ArrayValue)."""

    __slots__ = ("range",)

    range: Range  # cells of a reference; for an array its shape from A1

    @property
    def rows(self) -> int:
        return self.range.rows

    @property
    def cols(self) -> int:
        return self.range.cols

    def get(self, i: int, j: int):
        """Value at offset (i, j)."""
        raise NotImplementedError

    def used_shape(self) -> tuple[int, int]:
        """Rows/cols that can hold values (blanks beyond are skipped)."""
        raise NotImplementedError

    def values(self) -> Iterator:
        """All non-empty values (order unspecified)."""
        raise NotImplementedError

    def line(self) -> list:
        """Values of a single row or column (#VALUE! otherwise)."""
        raise NotImplementedError


class RangeValue(Grid):
    """A reference to cells: lazily reads their values."""

    __slots__ = ("sheet",)

    def __init__(self, sheet: Sheet, rng: Range):
        self.sheet = sheet
        self.range = rng

    def get(self, i: int, j: int):
        return self.sheet.value(self.range.top + i, self.range.left + j)

    def used_shape(self) -> tuple[int, int]:
        """Clipped to the sheet's used extent."""
        ext_rows, ext_cols = self.sheet.extent()
        rows = max(0, min(self.range.bottom + 1, ext_rows) - self.range.top)
        cols = max(0, min(self.range.right + 1, ext_cols) - self.range.left)
        return rows, cols

    def values(self) -> Iterator:
        for _r, _c, cell in self.sheet.iter_range(self.range):
            if cell.value is not None:
                yield cell.value

    def line(self) -> list:
        """Clipped to the used extent."""
        rows, cols = self.used_shape()
        if self.range.cols == 1:
            return [self.get(i, 0) for i in range(rows)]
        if self.range.rows == 1:
            return [self.get(0, j) for j in range(cols)]
        raise FormulaError(VALUE)


class ArrayValue(Grid):
    """An array constant {1,2;3,4} or a computed array."""

    __slots__ = ("matrix",)

    def __init__(self, matrix: list[list]):
        self.matrix = matrix
        self.range = Range(0, 0, len(matrix) - 1, len(matrix[0]) - 1)

    def get(self, i: int, j: int):
        if 0 <= i < len(self.matrix) and 0 <= j < len(self.matrix[0]):
            return self.matrix[i][j]
        return None

    def used_shape(self) -> tuple[int, int]:
        return len(self.matrix), len(self.matrix[0])

    def values(self) -> Iterator:
        for row in self.matrix:
            for v in row:
                if v is not None:
                    yield v

    def line(self) -> list:
        if len(self.matrix) == 1:
            return list(self.matrix[0])
        if len(self.matrix[0]) == 1:
            return [row[0] for row in self.matrix]
        raise FormulaError(VALUE)


class Lambda:
    """LAMBDA value: casefolded params, body, and captured LET/LAMBDA names."""

    __slots__ = ("body", "captured", "params", "required")

    def __init__(
        self, params: tuple[str, ...], body, captured: dict | None, required: int | None = None
    ):
        self.params, self.body, self.captured = params, body, captured
        # params after the first `required` ones are optional ([x])
        self.required = len(params) if required is None else required

    def call(self, ctx: Context, args: list):
        """Evaluate the body with evaluated arguments (None for omitted ones)."""
        if not self.required <= len(args) <= len(self.params):
            raise FormulaError(VALUE)
        args = list(args) + [None] * (len(self.params) - len(args))
        saved_locals, saved_array = ctx.locals, ctx.array
        ctx.locals = {**(self.captured or {}), **dict(zip(self.params, args))}
        ctx.array = True
        try:
            return evaluate_node(self.body, ctx)
        finally:
            ctx.locals, ctx.array = saved_locals, saved_array


class MultiRange:
    """Several references (3D reference or union)."""

    __slots__ = ("parts",)

    def __init__(self, parts: list[RangeValue]):
        self.parts = parts


def scalar(v, ctx: Context):
    """Reduce a RangeValue to a single value (implicit intersection)."""
    if isinstance(v, MultiRange):
        if len(v.parts) == 1:
            v = v.parts[0]
        else:
            raise FormulaError(VALUE)
    if isinstance(v, ArrayValue):
        return v.matrix[0][0]
    if not isinstance(v, RangeValue):
        return v
    rng = v.range
    if rng.is_cell:
        return v.sheet.value(rng.top, rng.left)
    if v.sheet is ctx.sheet:
        if rng.left == rng.right and rng.top <= ctx.row <= rng.bottom:
            return v.sheet.value(ctx.row, rng.left)
        if rng.top == rng.bottom and rng.left <= ctx.col <= rng.right:
            return v.sheet.value(rng.top, ctx.col)
    raise FormulaError(VALUE)


def power(base: float, exp: float) -> float:
    """base ^ exp; 0 ^ negative is #DIV/0!, complex or overflowing results are #NUM!."""
    if base == 0 and exp < 0:
        raise FormulaError(DIV0)
    try:
        return check_number(base**exp)
    except OverflowError:
        raise FormulaError(NUM)


def _arith(op: str, a: float, b: float) -> float:
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise FormulaError(DIV0)
        return a / b
    if op == "^":
        return power(a, b)
    raise AssertionError(op)


ARRAY_CELL_LIMIT = 1_000_000
ARRAY_COMPUTE_LIMIT = 1 << 22


def _binary_scalar(op: str, a, b):
    if op in COMPARISONS:
        return COMPARISONS[op](compare(a, b))
    if op == "&":
        return to_text(a) + to_text(b)
    return check_number(_arith(op, to_number(a), to_number(b)))


def _unary_scalar(op: str, v):
    x = to_number(v)
    if op == "-":
        return -x
    if op == "%":
        return x / 100
    return x


def is_multi(v) -> bool:
    """True for ranges/arrays with more than one element."""
    if isinstance(v, ArrayValue):
        return len(v.matrix) * len(v.matrix[0]) > 1
    return isinstance(v, RangeValue) and not v.range.is_cell


def as_matrix(v) -> list[list] | None:
    """Values of a multi-cell range/array as rows; None for scalars."""
    if not is_multi(v):
        return None
    if isinstance(v, ArrayValue):
        return v.matrix
    rows, cols = v.rows, v.cols
    if v.range.size > ARRAY_CELL_LIMIT:  # whole columns/rows: only the used part
        used_rows, used_cols = v.used_shape()
        rows, cols = max(1, min(rows, used_rows)), max(1, min(cols, used_cols))
    return [[v.get(i, j) for j in range(cols)] for i in range(rows)]


def broadcast(fn, operands: list, ctx: Context, propagate_errors: bool = True) -> ArrayValue:
    """Apply fn element-wise; scalars and single rows/cols repeat, positions outside a
    smaller array give #N/A (Excel). propagate_errors=False: fn receives errors."""
    matrices = [as_matrix(v) for v in operands]
    scalars = [
        None if m is not None else scalar(v, ctx) if not isinstance(v, CellError) else v
        for v, m in zip(operands, matrices)
    ]
    rows = max(len(m) for m in matrices if m is not None)
    cols = max(len(m[0]) for m in matrices if m is not None)

    def element(k, i, j):
        m = matrices[k]
        if m is None:
            return scalars[k]
        r = 0 if len(m) == 1 else i
        c = 0 if len(m[0]) == 1 else j
        if r >= len(m) or c >= len(m[0]):
            return NA
        return m[r][c]

    out = []
    for i in range(rows):
        row = []
        for j in range(cols):
            args = [element(k, i, j) for k in range(len(operands))]
            error = (
                next((a for a in args if isinstance(a, CellError)), None)
                if propagate_errors
                else None
            )
            if error is not None:
                row.append(error)
                continue
            try:
                row.append(fn(*args))
            except FormulaError as e:
                row.append(e.error)
            except ZeroDivisionError, OverflowError, ValueError:
                row.append(NUM)
        out.append(row)
    return ArrayValue(out)


def evaluate_node(node, ctx: Context):
    """Evaluate to a scalar value or a RangeValue (for references)."""
    handler = _HANDLERS.get(type(node))
    if handler is None:
        raise TypeError(f"unknown node {node!r}")
    return handler(node, ctx)


def _literal(node, ctx: Context):
    return node.value


def _error(node, ctx: Context):
    raise FormulaError(node.error)


def trimmed_range(sheet: Sheet, rng: Range, rows: int = 3, cols: int = 3) -> Range:
    """TRIMRANGE; an empty rng gives its first cell."""
    if not (rows or cols):
        return rng
    return sheet.trimmed(rng, rows, cols) or Range.cell(rng.top, rng.left)


def _reference(node, ctx: Context):
    """Sheet1:Sheet3!A1 gives a MultiRange; A:.A only each sheet's used part, #REF! if
    there is none."""
    rng = Range.cell(node.row, node.col) if isinstance(node, Ref) else node.range
    trim = node.trim if isinstance(node, Area) else 0

    def used(sheet: Sheet) -> RangeValue | None:
        part = sheet.trimmed(rng, trim, trim) if trim else rng
        return None if part is None else RangeValue(sheet, part)

    if node.sheet_end is None:
        value = used(ctx.resolve_sheet(node.sheet, node.book))
        if value is None:
            raise FormulaError(REF)
        return value
    sheets = ctx.resolve_sheets(node.sheet, node.sheet_end)
    parts = [part for sheet in sheets if (part := used(sheet)) is not None]
    if trim and not parts:
        raise FormulaError(REF)
    return MultiRange(parts)


def _array(node, ctx: Context):
    matrix = []
    for row in node.rows:
        out = []
        for element in row:
            if isinstance(element, ErrorLit):
                out.append(element.error)
            else:
                out.append(evaluate_node(element, ctx))
        matrix.append(out)
    return ArrayValue(matrix)


def _union(node, ctx: Context):
    parts: list[RangeValue] = []
    for item in node.items:
        v = evaluate_node(item, ctx)
        if isinstance(v, MultiRange):
            parts.extend(v.parts)
        elif isinstance(v, RangeValue):
            parts.append(v)
        else:
            raise FormulaError(VALUE)
    return MultiRange(parts)


def _unary(node, ctx: Context):
    raw = evaluate_node(node.operand, ctx)
    if ctx.array and is_multi(raw):
        return broadcast(lambda v: _unary_scalar(node.op, v), [raw], ctx)
    return _unary_scalar(node.op, scalar(raw, ctx))


def _binary(node, ctx: Context):
    if node.op == " ":
        return _intersection(node, ctx)
    a_raw = evaluate_node(node.left, ctx)
    b_raw = evaluate_node(node.right, ctx)
    if ctx.array and (is_multi(a_raw) or is_multi(b_raw)):
        return broadcast(lambda a, b: _binary_scalar(node.op, a, b), [a_raw, b_raw], ctx)
    return _binary_scalar(node.op, scalar(a_raw, ctx), scalar(b_raw, ctx))


def _intersection(node, ctx: Context):
    """Space operator: overlap of two same-sheet references."""
    left, right = evaluate_node(node.left, ctx), evaluate_node(node.right, ctx)
    if (
        not (isinstance(left, RangeValue) and isinstance(right, RangeValue))
        or left.sheet is not right.sheet
    ):
        raise FormulaError(VALUE)
    overlap = left.range.intersect(right.range)
    if overlap is None:
        raise FormulaError(NULL)
    return RangeValue(left.sheet, overlap)


def _call(node, ctx: Context):
    from .functions import FUNCTIONS

    fn = FUNCTIONS.get(node.name)
    if fn is None:
        # a LET variable or defined name holding a LAMBDA: MyFunction(1, 2)
        callee = _name(Name(node.name), ctx)
        if not isinstance(callee, Lambda):
            raise FormulaError(NAME)
        return callee.call(ctx, _arguments(node.args, ctx))
    n = len(node.args)
    if n < fn.min_args or (fn.max_args is not None and n > fn.max_args):
        raise FormulaError(VALUE)
    if fn.lazy:
        return fn.impl(ctx, *node.args)
    args = _arguments(node.args, ctx)
    if fn.lift is not None:
        lifted = [i for i in (range(n) if fn.lift == "all" else fn.lift) if i < n]
        if any(is_multi(args[i]) for i in lifted):
            return _lift(fn, args, lifted, ctx)
    return fn.impl(ctx, *args)


def _lift(fn, args: list, lifted: list[int], ctx: Context):
    """fn per element of lifted args (Excel 365: =ABS(A1:A3) spills); errors reach fn."""

    def apply(*values):
        full = list(args)
        for i, v in zip(lifted, values):
            full[i] = v
        return scalar(fn.impl(ctx, *full), ctx)

    return broadcast(apply, [args[i] for i in lifted], ctx, propagate_errors=False)


def _single(node, ctx: Context):
    """@expr: legacy evaluation, reduced to one value."""
    outer = ctx.array
    ctx.array = False
    try:
        return scalar(evaluate_node(node.expr, ctx), ctx)
    finally:
        ctx.array = outer


def _spill_ref(node, ctx: Context):
    ref = node.ref
    if isinstance(ref, Name):  # Name#: the name must refer to one cell
        defined = lookup(ctx.workbook, ctx.sheet, ref.name, ref.sheet)
        target = at_cell(defined.target, ctx.row, ctx.col) if defined is not None else None
        if not isinstance(target, Ref) or target.sheet_end is not None or target.book:
            raise FormulaError(REF if defined is not None else NAME)
        ref = target
    sheet = ctx.resolve_sheet(ref.sheet)
    spill = sheet.spills.get((ref.row, ref.col))
    if spill is None:
        raise FormulaError(REF)
    return RangeValue(sheet, spill.area)


def _arguments(nodes, ctx: Context) -> list:
    outer = ctx.array
    ctx.array = True
    try:
        return [evaluate_node(a, ctx) for a in nodes]
    finally:
        ctx.array = outer


def _invoke(node, ctx: Context):
    callee = evaluate_node(node.callee, ctx)
    if not isinstance(callee, Lambda):
        raise FormulaError(VALUE)
    return callee.call(ctx, _arguments(node.args, ctx))


def _struct_ref(node, ctx: Context):
    sheet, rng = resolve(ctx.workbook, ctx.sheet, ctx.row, ctx.col, node)
    return RangeValue(sheet, rng)


def _name(node, ctx: Context):
    """LET variable, defined name, or bare table name (its data)."""
    folded = node.name.casefold()
    if node.sheet is None and ctx.locals is not None and folded in ctx.locals:
        return ctx.locals[folded]
    defined = lookup(ctx.workbook, ctx.sheet, node.name, node.sheet)
    if defined is not None:
        if defined in ctx.names_in_use:
            raise FormulaError(CIRC)
        outer = ctx.names_in_use
        ctx.names_in_use = outer + (defined,)
        try:
            return evaluate_node(at_cell(defined.target, ctx.row, ctx.col), ctx)
        finally:
            ctx.names_in_use = outer
    if node.sheet is not None:
        raise FormulaError(NAME)
    sheet, table = find(ctx.workbook, node.name)
    if table is None:
        raise FormulaError(NAME)
    return RangeValue(sheet, table.data)


_HANDLERS = {
    Number: _literal,
    String: _literal,
    Boolean: _literal,
    ErrorLit: _error,
    Missing: lambda node, ctx: None,
    Ref: _reference,
    Area: _reference,
    ArrayLit: _array,
    Union: _union,
    Paren: lambda node, ctx: evaluate_node(node.expr, ctx),
    Unary: _unary,
    Binary: _binary,
    Call: _call,
    StructRef: _struct_ref,
    Name: _name,
    Single: _single,
    SpillRef: _spill_ref,
    Invoke: _invoke,
}


def _final(v):
    """Value as a cell shows it: empty is 0, numbers are finite floats."""
    if v is None:
        return 0.0
    if isinstance(v, Lambda):
        return CALC  # a function that is not called
    if is_number(v):
        if math.isnan(v) or math.isinf(v):
            return NUM
        return float(v)
    return v


# raised during evaluation: recursive LAMBDAs need many frames per level
# (pure Python calls don't use the C stack since 3.11)
RECURSION_LIMIT = 200_000


def _guarded(compute):
    limit = sys.getrecursionlimit()
    if limit < RECURSION_LIMIT:
        sys.setrecursionlimit(RECURSION_LIMIT)
    try:
        return compute()
    except FormulaError as e:
        return e.error
    except ZeroDivisionError:
        return DIV0
    except OverflowError, ValueError:
        return NUM
    except RecursionError:
        return VALUE
    finally:
        if limit < RECURSION_LIMIT:
            sys.setrecursionlimit(limit)


def evaluate(tree, ctx: Context):
    """Evaluate to one value (implicit intersection); never raises FormulaError."""
    return _final(_guarded(lambda: scalar(evaluate_node(tree, ctx), ctx)))


@dataclass(slots=True)
class ArrayResult:
    """A formula result with several values, to spill from the formula cell."""

    values: list[list]


def evaluate_cell(tree, ctx: Context):
    """Excel 365 style: element-wise operators, multi-value results as ArrayResult;
    never raises FormulaError."""

    def compute():
        ctx.array = True
        v = evaluate_node(tree, ctx)
        if isinstance(v, MultiRange):
            if len(v.parts) != 1:
                raise FormulaError(VALUE)
            v = v.parts[0]
        if is_multi(v):
            return ArrayResult([[_final(x) for x in row] for row in as_matrix(v)])
        return scalar(v, ctx)

    result = _guarded(compute)
    return result if isinstance(result, ArrayResult) else _final(result)
