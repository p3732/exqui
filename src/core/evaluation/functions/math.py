# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Math functions: SUM, ROUND, MOD, POWER, CEILING, SUMPRODUCT, ..."""

import math
import random

from ...base.values import DIV0, NUM, CellError, FormulaError, check_number, is_number
from ...formula.function_names import FunctionName as F
from ..evaluator import power
from ._registry import builtin, integer, iter_numbers, num, range_arg, scan_shape


@builtin(F.SUM, 1)
def _sum(ctx, *args):
    return math.fsum(iter_numbers(args))


@builtin(F.PRODUCT, 1)
def _product(ctx, *args):
    return check_number(math.prod(iter_numbers(args)))


@builtin(F.ABS, 1, 1)
def _abs(ctx, x):
    return abs(num(ctx, x))


@builtin(F.SIGN, 1, 1)
def _sign(ctx, x):
    v = num(ctx, x)
    return float((v > 0) - (v < 0))


def _round_half_away(x: float, digits: int) -> float:
    factor = 10.0**digits
    y = abs(x) * factor
    # compensate binary representation errors (2.675 -> 2.68 like Excel)
    y = math.floor(y + 0.5 + 1e-9)
    return math.copysign(y / factor, x)


@builtin(F.ROUND, 1, 2)
def _round(ctx, x, digits=0.0):
    return _round_half_away(num(ctx, x), integer(ctx, digits))


@builtin(F.ROUNDUP, 1, 2)
def _roundup(ctx, x, digits=0.0):
    v, factor = num(ctx, x), 10.0 ** integer(ctx, digits)
    return math.copysign(math.ceil(round(abs(v) * factor, 9)) / factor, v)


@builtin(F.ROUNDDOWN, 1, 2)
def _rounddown(ctx, x, digits=0.0):
    v, factor = num(ctx, x), 10.0 ** integer(ctx, digits)
    return math.copysign(math.floor(round(abs(v) * factor, 9)) / factor, v)


@builtin(F.TRUNC, 1, 2)
def _trunc(ctx, x, digits=0.0):
    return _rounddown(ctx, x, digits)


@builtin(F.INT, 1, 1)
def _int(ctx, x):
    return float(math.floor(num(ctx, x)))


@builtin(F.MOD, 2, 2)
def _mod(ctx, a, b):
    d = num(ctx, b)
    if d == 0:
        raise FormulaError(DIV0)
    n = num(ctx, a)
    return n - d * math.floor(n / d)


@builtin(F.POWER, 2, 2)
def _power(ctx, a, b):
    return power(num(ctx, a), num(ctx, b))


@builtin(F.SQRT, 1, 1)
def _sqrt(ctx, x):
    v = num(ctx, x)
    if v < 0:
        raise FormulaError(NUM)
    return math.sqrt(v)


@builtin(F.EXP, 1, 1)
def _exp(ctx, x):
    try:
        return math.exp(num(ctx, x))
    except OverflowError:
        raise FormulaError(NUM) from None


@builtin(F.LN, 1, 1)
def _ln(ctx, x):
    v = num(ctx, x)
    if v <= 0:
        raise FormulaError(NUM)
    return math.log(v)


@builtin(F.LOG10, 1, 1)
def _log10(ctx, x):
    v = num(ctx, x)
    if v <= 0:
        raise FormulaError(NUM)
    return math.log10(v)


@builtin(F.PI, 0, 0)
def _pi(ctx):
    return math.pi


@builtin(F.RAND, 0, 0, volatile=True)
def _rand(ctx):
    return random.random()


@builtin(F.RANDBETWEEN, 2, 2, volatile=True)
def _randbetween(ctx, lo, hi):
    a, b = math.ceil(num(ctx, lo)), math.floor(num(ctx, hi))
    if a > b:
        raise FormulaError(NUM)
    return float(random.randint(a, b))


@builtin(F.SUMPRODUCT, 1)
def _sumproduct(ctx, *ranges):
    grids = [range_arg(r) for r in ranges]
    rows, cols = scan_shape(grids)
    total = []
    for i in range(rows):
        for j in range(cols):
            product = 1.0
            for g in grids:
                v = g.get(i, j)
                if isinstance(v, CellError):
                    raise FormulaError(v)
                product *= v if is_number(v) else 0.0
            total.append(product)
    return math.fsum(total)


def _round_to_multiple(ctx, x, significance, up: bool) -> float:
    v = num(ctx, x)
    s = num(ctx, significance) if significance is not None else 1.0
    if s == 0:
        if up or v == 0:
            return 0.0
        raise FormulaError(DIV0)
    if v > 0 and s < 0:
        raise FormulaError(NUM)
    q = v / s
    q = math.ceil(round(q, 9)) if up else math.floor(round(q, 9))
    return q * s


@builtin(F.CEILING, 1, 2)
def _ceiling(ctx, x, significance=None):
    return _round_to_multiple(ctx, x, significance, up=True)


@builtin(F.FLOOR, 1, 2)
def _floor(ctx, x, significance=None):
    return _round_to_multiple(ctx, x, significance, up=False)


def _round_to_multiple_math(ctx, x, significance, mode, up: bool) -> float:
    """Significance sign ignored; mode reverses the direction for negative numbers."""
    v = num(ctx, x)
    s = abs(num(ctx, significance)) if significance is not None else 1.0
    if s == 0:
        return 0.0
    if v < 0 and mode is not None and num(ctx, mode) != 0:
        up = not up
    q = v / s
    q = math.ceil(round(q, 9)) if up else math.floor(round(q, 9))
    return q * s


@builtin(F.CEILING_MATH, 1, 3)
def _ceiling_math(ctx, x, significance=None, mode=None):
    return _round_to_multiple_math(ctx, x, significance, mode, up=True)


@builtin(F.FLOOR_MATH, 1, 3)
def _floor_math(ctx, x, significance=None, mode=None):
    return _round_to_multiple_math(ctx, x, significance, mode, up=False)


@builtin(F.MROUND, 2, 2)
def _mround(ctx, x, multiple):
    v, m = num(ctx, x), num(ctx, multiple)
    if m == 0:
        return 0.0
    if (v > 0 > m) or (v < 0 < m):
        raise FormulaError(NUM)
    return _round_half_away(v / m, 0) * m


@builtin(F.QUOTIENT, 2, 2)
def _quotient(ctx, a, b):
    d = num(ctx, b)
    if d == 0:
        raise FormulaError(DIV0)
    return float(math.trunc(num(ctx, a) / d))
