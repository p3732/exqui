"""Function registry and argument helpers shared by all categories."""

import math
import re
from dataclasses import dataclass
from typing import Callable, Iterator

from ...model.values import VALUE, CellError, FormulaError, is_number, to_bool, to_number, to_text
from ..evaluator import Context, Grid, MultiRange, scalar


def expand(args):
    """Arguments with 3D references and unions split into their ranges."""
    for a in args:
        if isinstance(a, MultiRange):
            yield from a.parts
        else:
            yield a


@dataclass(frozen=True, slots=True)
class Function:
    name: str
    impl: Callable
    min_args: int
    max_args: int | None
    lazy: bool = False
    volatile: bool = False
    # argument positions applied per element when given a range/array
    # (Excel 365 lifting); "all": every argument
    lift: tuple[int, ...] | str | None = None


FUNCTIONS: dict[str, Function] = {}


def fn(
    name: str,
    min_args: int = 0,
    max_args: int | None = None,
    *,
    lazy: bool = False,
    volatile: bool = False,
):
    def register(impl):
        FUNCTIONS[name] = Function(name, impl, min_args, max_args, lazy, volatile)
        return impl

    return register


def alias(new: str, existing: str) -> None:
    FUNCTIONS[new] = FUNCTIONS[existing]


def value(ctx: Context, v):
    """A scalar argument of any type; an error value is the result."""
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
    """Numbers for aggregates: in references only numbers count, direct
    arguments are coerced; errors propagate."""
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


def wildcard_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "~" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
        i += 1
    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)


def range_arg(v) -> Grid:
    if not isinstance(v, Grid):
        raise FormulaError(VALUE)
    return v


_FULL_SCAN_LIMIT = 200_000


def scan_shape(ranges: list[Grid]) -> tuple[int, int]:
    """(rows, cols) to scan of equally shaped ranges (#VALUE! otherwise); huge
    ranges (whole columns) only up to the used area of any of them."""
    first = ranges[0]
    if any((r.rows, r.cols) != (first.rows, first.cols) for r in ranges):
        raise FormulaError(VALUE)
    if first.range.size <= _FULL_SCAN_LIMIT:
        return first.rows, first.cols
    return max(r.used_shape()[0] for r in ranges), max(r.used_shape()[1] for r in ranges)
