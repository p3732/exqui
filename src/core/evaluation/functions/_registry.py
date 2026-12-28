# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Function registry and argument helpers shared by all categories."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from ...base.values import (
    VALUE,
    CellError,
    FormulaError,
    is_number,
    to_bool,
    to_number,
    to_text,
)
from ...formula.function_names import SINGLE_VALUE_ARGS, FunctionName
from ..evaluator import Context, Grid, MultiRange, scalar


def expand(args):
    """Arguments with 3D refs and unions split into ranges."""
    for a in args:
        if isinstance(a, MultiRange):
            yield from a.parts
        else:
            yield a


@dataclass(frozen=True, slots=True)
class Function:
    name: FunctionName
    impl: Callable
    min_args: int
    max_args: int | None
    lazy: bool = False
    volatile: bool = False
    hidden_rows: bool = False
    # arg positions applied per element of a range/array (Excel 365 lifting); "all": every arg
    lift: tuple[int, ...] | str | None = None


# keys are FunctionName members, which also match their plain str names
FUNCTIONS: dict[FunctionName, Function] = {}


def builtin(
    name: FunctionName,
    min_args: int = 0,
    max_args: int | None = None,
    *,
    lazy: bool = False,
    volatile: bool = False,
    hidden_rows: bool = False,
):
    """Register a decorated callable as `name` that can be used in formulas.
    It accepts `min_args` to `max_args` arguments (None -> unlimited).
    `lazy`: the callable gets unevaluated AST nodes instead of argument values.
    `volatile`: the result is recomputed on every recalculation (e.g. NOW, RAND).
    `hidden_rows`: the result depends on which rows are hidden or filtered.
    """

    def register(impl):
        lift = SINGLE_VALUE_ARGS.get(name)
        FUNCTIONS[name] = Function(
            name, impl, min_args, max_args, lazy, volatile, hidden_rows, lift
        )
        return impl

    return register


def alias(new: FunctionName, existing: FunctionName) -> None:
    FUNCTIONS[new] = FUNCTIONS[existing]


def value(ctx: Context, v):
    """Scalar argument of any type; an error value is raised."""
    v = scalar(v, ctx)
    if isinstance(v, CellError):
        raise FormulaError(v)
    return v


def num(ctx: Context, v) -> float:
    return to_number(scalar(v, ctx))


def text(ctx: Context, v) -> str:
    return to_text(scalar(v, ctx))


def boolean(ctx: Context, v) -> bool:
    return to_bool(scalar(v, ctx))


def integer(ctx: Context, v) -> int:
    return math.trunc(num(ctx, v))


def iter_numbers(args) -> Iterator[float]:
    """Aggregate numbers: only numbers count in references, direct args are coerced;
    errors propagate."""
    for a in expand(args):
        if isinstance(a, Grid):
            for v in a.values():
                if isinstance(v, CellError):
                    raise FormulaError(v)
                if is_number(v):
                    yield v
        elif a is not None:
            yield to_number(a)


def iter_values(args) -> Iterator:
    """All non-empty values (references flattened)."""
    for a in expand(args):
        if isinstance(a, Grid):
            yield from a.values()
        else:
            yield a


def range_arg(v) -> Grid:
    if not isinstance(v, Grid):
        raise FormulaError(VALUE)
    return v


_FULL_SCAN_LIMIT = 200_000


def scan_shape(ranges: list[Grid]) -> tuple[int, int]:
    """(rows, cols) to scan of equally shaped ranges (else #VALUE!); huge ranges (whole
    columns) only up to the largest used area."""
    first = ranges[0]
    if any((r.rows, r.cols) != (first.rows, first.cols) for r in ranges):
        raise FormulaError(VALUE)
    if first.range.size <= _FULL_SCAN_LIMIT:
        return first.rows, first.cols
    return max(r.used_shape()[0] for r in ranges), max(r.used_shape()[1] for r in ranges)
