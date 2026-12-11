# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""LAMBDA, functions applying one (MAP, REDUCE, SCAN, BYROW, BYCOL, MAKEARRAY), ISOMITTED."""

from ...base.address import MAX_COLS, MAX_ROWS
from ...base.values import CALC, NA, NUM, VALUE, FormulaError
from ...formula.function_names import FunctionName as F
from ...formula.nodes import Name, Optional
from ..evaluator import ARRAY_CELL_LIMIT, ArrayValue, Grid, Lambda, is_multi, scalar
from ._registry import fn, integer
from .arrays import matrix


@fn(F.LAMBDA, 1, 254, lazy=True)
def _lambda(ctx, *args):
    params = args[:-1]
    required = 0
    for i, p in enumerate(params):
        if isinstance(p, Name) and p.sheet is None:
            if required != i:  # optional parameters come last
                raise FormulaError(VALUE)
            required += 1
        elif not isinstance(p, Optional):
            raise FormulaError(VALUE)
    names = tuple(p.name.casefold() for p in params)
    if len(set(names)) != len(names):
        raise FormulaError(VALUE)
    captured = dict(ctx.locals) if ctx.locals else None
    return Lambda(names, args[-1], captured, required)


@fn(F.ISOMITTED, 1, 1, lazy=True)
def _isomitted(ctx, arg):
    """True for MyFn(1,) and an omitted optional [y]: MyFn(1)."""
    if not isinstance(arg, Name) or ctx.locals is None:
        return False
    folded = arg.name.casefold()
    return folded in ctx.locals and ctx.locals[folded] is None


def _function(v) -> Lambda:
    if not isinstance(v, Lambda):
        raise FormulaError(VALUE)
    return v


def _one(ctx, v):
    """LAMBDA result as one array element (nested arrays: #CALC!)."""
    if is_multi(v):
        raise FormulaError(CALC)
    v = scalar(v, ctx)
    if isinstance(v, Lambda):
        raise FormulaError(CALC)
    return v


def _element(ctx, f: Lambda, args: list):
    try:
        return _one(ctx, f.call(ctx, args))
    except FormulaError as e:
        return e.error


@fn(F.MAP, 2, None)
def _map(ctx, *args):
    f = _function(args[-1])
    if not all(isinstance(a, Grid) for a in args[:-1]):
        raise FormulaError(VALUE)
    arrays = [matrix(ctx, a) for a in args[:-1]]
    rows = max(len(m) for m in arrays)
    cols = max(len(m[0]) for m in arrays)

    def item(m, i, j):
        if len(m) == 1 and len(m[0]) == 1:
            return m[0][0]
        return m[i][j] if i < len(m) and j < len(m[0]) else NA

    return ArrayValue(
        [
            [_element(ctx, f, [item(m, i, j) for m in arrays]) for j in range(cols)]
            for i in range(rows)
        ]
    )


def _accumulate(ctx, initial, array, function, keep: bool):
    f = _function(function)
    acc = initial
    out = []
    for row in matrix(ctx, array):
        line = []
        for v in row:
            acc = _one(ctx, f.call(ctx, [acc, v]))
            line.append(acc)
        out.append(line)
    return ArrayValue(out) if keep else acc


@fn(F.REDUCE, 3, 3)
def _reduce(ctx, initial, array, function):
    return _accumulate(ctx, initial, array, function, keep=False)


@fn(F.SCAN, 3, 3)
def _scan(ctx, initial, array, function):
    return _accumulate(ctx, initial, array, function, keep=True)


@fn(F.BYROW, 2, 2)
def _byrow(ctx, array, function):
    f = _function(function)
    return ArrayValue([[_element(ctx, f, [ArrayValue([row])])] for row in matrix(ctx, array)])


@fn(F.BYCOL, 2, 2)
def _bycol(ctx, array, function):
    f = _function(function)
    rows = matrix(ctx, array)
    cols = [[[r[j]] for r in rows] for j in range(len(rows[0]))]
    return ArrayValue([[_element(ctx, f, [ArrayValue(col)]) for col in cols]])


@fn(F.MAKEARRAY, 3, 3)
def _makearray(ctx, rows, cols, function):
    n, m, f = integer(ctx, rows), integer(ctx, cols), _function(function)
    if n < 1 or m < 1:
        raise FormulaError(VALUE)
    if n > MAX_ROWS or m > MAX_COLS or n * m > ARRAY_CELL_LIMIT:
        raise FormulaError(NUM)
    return ArrayValue(
        [[_element(ctx, f, [float(i + 1), float(j + 1)]) for j in range(m)] for i in range(n)]
    )
