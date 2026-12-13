# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Information functions: ISBLANK, ISNUMBER, ISERROR, ISREF, N, T, ISEVEN, ..."""

import math

from ...base.values import NA, CellError, FormulaError, is_number
from ...formula.function_names import FunctionName as F
from ..evaluator import MultiRange, RangeValue, broadcast, evaluate_node, is_multi, scalar
from ._registry import builtin, num, value


def _test(ctx, node, predicate):
    """IS* predicate on a lazy arg; errors (also raised, 1/0) are tested, not propagated.
    Element-wise in array context."""
    try:
        v = evaluate_node(node, ctx)
    except FormulaError as e:
        return predicate(e.error)
    if ctx.array and is_multi(v):
        return broadcast(predicate, [v], ctx, propagate_errors=False)
    try:
        return predicate(scalar(v, ctx))
    except FormulaError as e:
        return predicate(e.error)


@builtin(F.ISBLANK, 1, 1, lazy=True)
def _isblank(ctx, x):
    return _test(ctx, x, lambda v: v is None)


@builtin(F.ISNUMBER, 1, 1, lazy=True)
def _isnumber(ctx, x):
    return _test(ctx, x, is_number)


@builtin(F.ISTEXT, 1, 1, lazy=True)
def _istext(ctx, x):
    return _test(ctx, x, lambda v: isinstance(v, str))


@builtin(F.ISLOGICAL, 1, 1, lazy=True)
def _islogical(ctx, x):
    return _test(ctx, x, lambda v: isinstance(v, bool))


@builtin(F.ISERROR, 1, 1, lazy=True)
def _iserror(ctx, x):
    return _test(ctx, x, lambda v: isinstance(v, CellError))


@builtin(F.ISNA, 1, 1, lazy=True)
def _isna(ctx, x):
    return _test(ctx, x, lambda v: v is NA)


@builtin(F.ISREF, 1, 1, lazy=True)
def _isref(ctx, x):
    """TRUE for a reference (also from a name, INDEX/OFFSET, a union or a 3D reference);
    one result even for a range. An invalid reference (#REF!) is FALSE."""
    try:
        v = evaluate_node(x, ctx)
    except FormulaError:
        return False
    return isinstance(v, (RangeValue, MultiRange))


@builtin(F.N, 1, 1)
def _n(ctx, v):
    v = value(ctx, v)
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    return float(v) if is_number(v) else 0.0


@builtin(F.T, 1, 1)
def _t(ctx, v):
    v = value(ctx, v)
    return v if isinstance(v, str) else ""


@builtin(F.ISEVEN, 1, 1)
def _iseven(ctx, x):
    return math.trunc(num(ctx, x)) % 2 == 0


@builtin(F.ISODD, 1, 1)
def _isodd(ctx, x):
    return math.trunc(num(ctx, x)) % 2 == 1
