# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Criteria-based functions: COUNTIF, SUMIF, ..., COUNTIFS, SUMIFS, MAXIFS, ..."""

import math

from ...base.values import DIV0, VALUE, CellError, FormulaError, is_number
from ...formula.criteria import make_criterion
from ...formula.function_names import FunctionName as F
from ..evaluator import Grid, scalar
from ._registry import builtin, range_arg, scan_shape


def _pairs(rng: Grid, other: Grid | None):
    """(criterion value, value to aggregate) pairs."""
    if not isinstance(rng, Grid):
        raise FormulaError(VALUE)
    rows, cols = rng.used_shape()
    for i in range(rows):
        for j in range(cols):
            v = rng.get(i, j)
            yield v, (other.get(i, j) if other is not None else v)


@builtin(F.COUNTIF, 2, 2)
def _countif(ctx, rng, crit):
    pred = make_criterion(scalar(crit, ctx))
    rng = range_arg(rng)
    hits = sum(1 for v, _ in _pairs(rng, None) if pred(v))
    if pred(None):  # criteria matching blanks also count unused cells
        rows, cols = rng.used_shape()
        hits += rng.range.size - rows * cols
    return float(hits)


@builtin(F.SUMIF, 2, 3)
def _sumif(ctx, rng, crit, sum_rng=None):
    return math.fsum(_if_numbers(ctx, rng, crit, sum_rng))


def _if_numbers(ctx, rng, crit, target) -> list[float]:
    """Numbers of target (default: rng) where rng meets crit; errors in matches raise (Excel)."""
    pred = make_criterion(scalar(crit, ctx))
    target = range_arg(target) if target is not None else None
    values = []
    for v, s in _pairs(range_arg(rng), target):
        if pred(v):
            if isinstance(s, CellError):
                raise FormulaError(s)
            if is_number(s):
                values.append(s)
    return values


@builtin(F.AVERAGEIF, 2, 3)
def _averageif(ctx, rng, crit, avg_rng=None):
    vals = _if_numbers(ctx, rng, crit, avg_rng)
    if not vals:
        raise FormulaError(DIV0)
    return math.fsum(vals) / len(vals)


def _criteria_cells(ctx, args) -> list[tuple[int, int]]:
    """Offsets (i, j) meeting all (range, criterion) pairs in args."""
    if len(args) % 2:
        raise FormulaError(VALUE)
    pairs = [
        (range_arg(args[k]), make_criterion(scalar(args[k + 1], ctx)))
        for k in range(0, len(args), 2)
    ]
    rows, cols = scan_shape([rng for rng, _ in pairs])
    hits = []
    for i in range(rows):
        for j in range(cols):
            if all(pred(rng.get(i, j)) for rng, pred in pairs):
                hits.append((i, j))
    return hits


def _ifs_numbers(ctx, target, criteria) -> list[float]:
    target = range_arg(target)
    values = []
    for i, j in _criteria_cells(ctx, criteria):
        v = target.get(i, j)
        if isinstance(v, CellError):
            raise FormulaError(v)
        if is_number(v):
            values.append(v)
    return values


@builtin(F.COUNTIFS, 2)
def _countifs(ctx, *args):
    return float(len(_criteria_cells(ctx, args)))


@builtin(F.SUMIFS, 3)
def _sumifs(ctx, target, *criteria):
    return math.fsum(_ifs_numbers(ctx, target, criteria))


@builtin(F.AVERAGEIFS, 3)
def _averageifs(ctx, target, *criteria):
    values = _ifs_numbers(ctx, target, criteria)
    if not values:
        raise FormulaError(DIV0)
    return math.fsum(values) / len(values)


@builtin(F.MAXIFS, 3)
def _maxifs(ctx, target, *criteria):
    return max(_ifs_numbers(ctx, target, criteria), default=0.0)


@builtin(F.MINIFS, 3)
def _minifs(ctx, target, *criteria):
    return min(_ifs_numbers(ctx, target, criteria), default=0.0)
