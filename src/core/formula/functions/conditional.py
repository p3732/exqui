"""Criteria-based functions: COUNTIF, SUMIF, ..., COUNTIFS, SUMIFS, MAXIFS, ..."""

import math
import re
from typing import Callable

from ...model.values import (
    COMPARISONS,
    DIV0,
    VALUE,
    CellError,
    FormulaError,
    compare,
    compare_numbers,
    is_number,
    number_from_text,
)
from ..evaluator import Grid, scalar
from ._registry import fn, range_arg, scan_shape, wildcard_regex

_CRIT_RE = re.compile(r"^(<=|>=|<>|<|>|=)?(.*)$", re.DOTALL)


def make_criterion(crit) -> Callable[[object], bool]:
    """Build a predicate for COUNTIF-style criteria like '>5', 'a*', 3."""
    if isinstance(crit, CellError):
        raise FormulaError(crit)
    if crit is None:
        crit = ""
    if is_number(crit) or isinstance(crit, bool):
        return lambda v: (
            (is_number(v) or isinstance(v, bool))
            and v == crit
            and isinstance(v, bool) == isinstance(crit, bool)
        )
    m = _CRIT_RE.match(crit)
    op, operand = m.group(1) or "=", m.group(2)
    target = number_from_text(operand)
    if target is not None:

        def pred(v):
            if not is_number(v):
                if op == "<>":
                    return True
                if op == "=" and isinstance(v, str):
                    return number_from_text(v) == target
                return False
            return COMPARISONS[op](compare_numbers(v, target))

        return pred
    if operand.upper() in ("TRUE", "FALSE"):
        b = operand.upper() == "TRUE"
        return lambda v: (isinstance(v, bool) and v == b) == (op == "=")
    if op in ("=", "<>"):
        if operand == "":
            empty = lambda v: v is None or v == ""
            return empty if op == "=" else (lambda v: not empty(v))
        rx = wildcard_regex(operand)
        match = lambda v: isinstance(v, str) and rx.fullmatch(v) is not None
        return match if op == "=" else (lambda v: not match(v))

    def text_pred(v):
        if not isinstance(v, str):
            return False
        return COMPARISONS[op](compare(v, operand))

    return text_pred


def _pairs(rng: Grid, other: Grid | None):
    """(criterion value, value to aggregate) pairs."""
    if not isinstance(rng, Grid):
        raise FormulaError(VALUE)
    rows, cols = rng.used_shape()
    for i in range(rows):
        for j in range(cols):
            v = rng.get(i, j)
            yield v, (other.get(i, j) if other is not None else v)


@fn("COUNTIF", 2, 2)
def _countif(ctx, rng, crit):
    pred = make_criterion(scalar(crit, ctx))
    rng = range_arg(rng)
    hits = sum(1 for v, _ in _pairs(rng, None) if pred(v))
    if pred(None):  # criteria matching blanks also count unused cells
        rows, cols = rng.used_shape()
        hits += rng.range.size - rows * cols
    return float(hits)


@fn("SUMIF", 2, 3)
def _sumif(ctx, rng, crit, sum_rng=None):
    return math.fsum(_if_numbers(ctx, rng, crit, sum_rng))


def _if_numbers(ctx, rng, crit, target) -> list[float]:
    """Numbers of target (default: rng) where rng meets crit; errors in
    matching cells raise, as in Excel."""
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


@fn("AVERAGEIF", 2, 3)
def _averageif(ctx, rng, crit, avg_rng=None):
    vals = _if_numbers(ctx, rng, crit, avg_rng)
    if not vals:
        raise FormulaError(DIV0)
    return math.fsum(vals) / len(vals)


def _criteria_cells(ctx, args) -> list[tuple[int, int]]:
    """Offsets (i, j) satisfying all (range, criterion) pairs in args."""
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


@fn("COUNTIFS", 2)
def _countifs(ctx, *args):
    return float(len(_criteria_cells(ctx, args)))


@fn("SUMIFS", 3)
def _sumifs(ctx, target, *criteria):
    return math.fsum(_ifs_numbers(ctx, target, criteria))


@fn("AVERAGEIFS", 3)
def _averageifs(ctx, target, *criteria):
    values = _ifs_numbers(ctx, target, criteria)
    if not values:
        raise FormulaError(DIV0)
    return math.fsum(values) / len(values)


@fn("MAXIFS", 3)
def _maxifs(ctx, target, *criteria):
    return max(_ifs_numbers(ctx, target, criteria), default=0.0)


@fn("MINIFS", 3)
def _minifs(ctx, target, *criteria):
    return min(_ifs_numbers(ctx, target, criteria), default=0.0)
