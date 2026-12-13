# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Logical functions: IF, IFERROR, CHOOSE, AND, OR, IFS, SWITCH, LET, ..."""

import math

from ...base.values import (
    NA,
    VALUE,
    CellError,
    FormulaError,
    compare,
    is_number,
    to_bool,
    to_number,
    type_rank,
)
from ...formula.function_names import FunctionName as F
from ...formula.nodes import Name
from ..evaluator import Grid, broadcast, evaluate_node, is_multi, scalar
from ._registry import boolean, builtin
from ._registry import value as scalar_value  # 'value' is a common local name


@builtin(F.IF, 2, 3, lazy=True)
def _if(ctx, cond, then, otherwise=None):
    cond_value = evaluate_node(cond, ctx)
    if ctx.array and is_multi(cond_value):
        # element-wise, e.g. SUM(IF(A1:A9>0,B1:B9))
        then_value = evaluate_node(then, ctx)
        else_value = evaluate_node(otherwise, ctx) if otherwise is not None else False

        def pick(c, t, e):
            if isinstance(c, CellError):
                return c
            return t if to_bool(c) else e

        return broadcast(pick, [cond_value, then_value, else_value], ctx, propagate_errors=False)
    c = to_bool(scalar(cond_value, ctx))
    if not c and otherwise is None:
        return False
    return evaluate_node(then if c else otherwise, ctx)


@builtin(F.IFERROR, 2, 2, lazy=True)
def _iferror(ctx, value, fallback):
    try:
        v = scalar(evaluate_node(value, ctx), ctx)
    except FormulaError:
        return evaluate_node(fallback, ctx)
    if isinstance(v, CellError):
        return evaluate_node(fallback, ctx)
    return v


@builtin(F.IFNA, 2, 2, lazy=True)
def _ifna(ctx, value, fallback):
    try:
        v = scalar(evaluate_node(value, ctx), ctx)
    except FormulaError as e:
        if e.error is NA:
            return evaluate_node(fallback, ctx)
        raise
    return evaluate_node(fallback, ctx) if v is NA else v


@builtin(F.CHOOSE, 2, None, lazy=True)
def _choose(ctx, index, *options):
    i = math.trunc(to_number(scalar(evaluate_node(index, ctx), ctx)))
    if not 1 <= i <= len(options):
        raise FormulaError(VALUE)
    return evaluate_node(options[i - 1], ctx)


def _bools(args) -> list[bool]:
    out = []
    for a in args:
        if isinstance(a, Grid):
            for v in a.values():
                if isinstance(v, CellError):
                    raise FormulaError(v)
                if isinstance(v, bool) or is_number(v):
                    out.append(bool(v))
        elif a is not None:
            out.append(to_bool(a))
    if not out:
        raise FormulaError(VALUE)
    return out


@builtin(F.AND, 1)
def _and(ctx, *args):
    return all(_bools(args))


@builtin(F.OR, 1)
def _or(ctx, *args):
    return any(_bools(args))


@builtin(F.XOR, 1)
def _xor(ctx, *args):
    return sum(_bools(args)) % 2 == 1


@builtin(F.NOT, 1, 1)
def _not(ctx, x):
    return not boolean(ctx, x)


@builtin(F.TRUE, 0, 0)
def _true(ctx):
    return True


@builtin(F.FALSE, 0, 0)
def _false(ctx):
    return False


@builtin(F.NA, 0, 0)
def _na(ctx):
    raise FormulaError(NA)


@builtin(F.IFS, 2, None, lazy=True)
def _ifs(ctx, *args):
    if len(args) % 2:
        raise FormulaError(VALUE)
    for k in range(0, len(args), 2):
        if to_bool(scalar(evaluate_node(args[k], ctx), ctx)):
            return evaluate_node(args[k + 1], ctx)
    raise FormulaError(NA)


@builtin(F.SWITCH, 3, None, lazy=True)
def _switch(ctx, expr, *args):
    value = scalar_value(ctx, evaluate_node(expr, ctx))
    pairs, default = (args[:-1], args[-1]) if len(args) % 2 else (args, None)
    for k in range(0, len(pairs), 2):
        candidate = scalar(evaluate_node(pairs[k], ctx), ctx)
        if isinstance(candidate, CellError):
            raise FormulaError(candidate)
        if type_rank(candidate) == type_rank(value) and compare(candidate, value) == 0:
            return evaluate_node(pairs[k + 1], ctx)
    if default is None:
        raise FormulaError(NA)
    return evaluate_node(default, ctx)


@builtin(F.LET, 3, None, lazy=True)
def _let(ctx, *args):
    if len(args) % 2 == 0:
        raise FormulaError(VALUE)
    saved = ctx.locals
    ctx.locals = dict(saved or {})
    try:
        for k in range(0, len(args) - 1, 2):
            if not isinstance(args[k], Name):
                raise FormulaError(VALUE)
            ctx.locals[args[k].name.casefold()] = evaluate_node(args[k + 1], ctx)
        return evaluate_node(args[-1], ctx)
    finally:
        ctx.locals = saved
