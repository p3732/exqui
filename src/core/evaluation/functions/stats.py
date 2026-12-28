# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Statistical functions: MIN, MAX, AVERAGE, COUNT, LARGE, RANK, ..."""

import math
import statistics
from contextlib import suppress

from ...base.values import (
    DIV0,
    NA,
    NUM,
    VALUE,
    CellError,
    FormulaError,
    is_number,
    to_number,
)
from ...formula.function_names import FunctionName as F
from ...formula.nodes import Call, walk
from ..evaluator import Grid, RangeValue, evaluate_node
from ._registry import (
    alias,
    builtin,
    expand,
    integer,
    iter_numbers,
    iter_values,
    num,
    range_arg,
)


@builtin(F.MIN, 1)
def _min(ctx, *args):
    return min(iter_numbers(args), default=0.0)


@builtin(F.MAX, 1)
def _max(ctx, *args):
    return max(iter_numbers(args), default=0.0)


@builtin(F.AVERAGE, 1)
def _average(ctx, *args):
    nums = list(iter_numbers(args))
    if not nums:
        raise FormulaError(DIV0)
    return math.fsum(nums) / len(nums)


@builtin(F.MEDIAN, 1)
def _median(ctx, *args):
    nums = list(iter_numbers(args))
    if not nums:
        raise FormulaError(NUM)
    return float(statistics.median(nums))


@builtin(F.STDEV, 1)
def _stdev(ctx, *args):
    nums = list(iter_numbers(args))
    if len(nums) < 2:
        raise FormulaError(DIV0)
    return statistics.stdev(nums)


def _count_argument(a) -> int:
    if isinstance(a, Grid):
        return sum(1 for v in a.values() if is_number(v))
    if is_number(a) or isinstance(a, bool):
        return 1
    if isinstance(a, str):
        to_number(a)  # needed for exception raising
        return 1
    return 0


@builtin(F.COUNT, 1, lazy=True)
def _count(ctx, *nodes):
    n = 0
    outer, ctx.array = ctx.array, True
    try:
        for node in nodes:
            with suppress(FormulaError):  # errors are not counted
                n += sum(_count_argument(a) for a in expand([evaluate_node(node, ctx)]))
    finally:
        ctx.array = outer
    return float(n)


@builtin(F.COUNTA, 1)
def _counta(ctx, *args):
    return float(sum(1 for v in iter_values(args) if v is not None))


@builtin(F.COUNTBLANK, 1, 1)
def _countblank(ctx, rng):
    if not isinstance(rng, Grid):
        raise FormulaError(VALUE)
    filled = sum(1 for v in rng.values() if v != "")
    return float(rng.range.size - filled)


def _sorted_numbers(args) -> list[float]:
    return sorted(iter_numbers(args))


@builtin(F.LARGE, 2, 2)
def _large(ctx, values, k):
    nums, n = _sorted_numbers([values]), integer(ctx, k)
    if not 1 <= n <= len(nums):
        raise FormulaError(NUM)
    return nums[-n]


@builtin(F.SMALL, 2, 2)
def _small(ctx, values, k):
    nums, n = _sorted_numbers([values]), integer(ctx, k)
    if not 1 <= n <= len(nums):
        raise FormulaError(NUM)
    return nums[n - 1]


@builtin(F.RANK, 2, 3)
def _rank(ctx, number, ref, order=0.0):
    x = num(ctx, number)
    nums = list(iter_numbers([range_arg(ref)]))
    if x not in nums:
        raise FormulaError(NA)
    ascending = integer(ctx, order) != 0
    return float(1 + sum(1 for v in nums if (v < x if ascending else v > x)))


alias(F.RANK_EQ, F.RANK)


# ------------------------------------------------- variance & SUBTOTAL


def _variance(nums: list[float], sample: bool) -> float:
    if len(nums) < (2 if sample else 1):
        raise FormulaError(DIV0)
    return statistics.variance(nums) if sample else statistics.pvariance(nums)


@builtin(F.VAR, 1)
def _var(ctx, *args):
    return _variance(list(iter_numbers(args)), True)


@builtin(F.VARP, 1)
def _varp(ctx, *args):
    return _variance(list(iter_numbers(args)), False)


@builtin(F.STDEVP, 1)
def _stdevp(ctx, *args):
    return math.sqrt(_variance(list(iter_numbers(args)), False))


alias(F.VAR_S, F.VAR)
alias(F.VAR_P, F.VARP)
alias(F.STDEV_S, F.STDEV)
alias(F.STDEV_P, F.STDEVP)


def _is_subtotal(cell) -> bool:

    return cell.formula is not None and any(
        isinstance(n, Call) and n.name in ("SUBTOTAL", "AGGREGATE") for n in walk(cell.formula)
    )


def _subtotal_values(refs, skip_hidden: bool) -> list:
    """Skips other subtotals, filtered rows and (101–111) hidden rows; errors propagate."""
    out = []
    for ref in expand(refs):
        if not isinstance(ref, RangeValue):
            raise FormulaError(VALUE)  # SUBTOTAL only takes references
        sheet = ref.sheet
        for r, _c, cell in sheet.iter_range(ref.range):
            if sheet.rows.is_filtered(r) or (skip_hidden and sheet.rows.is_hidden(r)):
                continue
            if _is_subtotal(cell) or cell.value is None:
                continue
            if isinstance(cell.value, CellError):
                raise FormulaError(cell.value)
            out.append(cell.value)
    return out


@builtin(F.SUBTOTAL, 2, hidden_rows=True)
def _subtotal(ctx, function_num, *refs):
    n = integer(ctx, function_num)
    base, skip_hidden = (n - 100, True) if n > 100 else (n, False)
    if not 1 <= base <= 11:
        raise FormulaError(VALUE)
    values = _subtotal_values(refs, skip_hidden)
    nums = [v for v in values if is_number(v)]
    if base == 1:
        if not nums:
            raise FormulaError(DIV0)
        return math.fsum(nums) / len(nums)
    if base == 2:
        return float(len(nums))
    if base == 3:
        return float(len(values))
    if base == 4:
        return max(nums, default=0.0)
    if base == 5:
        return min(nums, default=0.0)
    if base == 6:
        return math.prod(nums) if nums else 0.0
    if base == 7:
        return math.sqrt(_variance(nums, True))
    if base == 8:
        return math.sqrt(_variance(nums, False))
    if base == 9:
        return math.fsum(nums)
    return _variance(nums, base == 10)
