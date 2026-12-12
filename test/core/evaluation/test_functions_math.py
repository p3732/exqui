# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Math functions."""

import math

import pytest
from exqui.core.base.values import DIV0, NUM, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=PRODUCT(2,3,4)", 24),
    ("=PRODUCT(1E200,1E200)", NUM),  # overflow
    ("=ABS(-2.5)", 2.5),
    ("=SIGN(-3)", -1), ("=SIGN(0)", 0), ("=SIGN(0.1)", 1),
    ("=TRUNC(-1.29,1)", -1.2), ("=TRUNC(8.9)", 8),
    ("=ROUND(1234,-2)", 1200),
    ("=ROUNDUP(-1.21,1)", -1.3),
    ("=MOD(5,0)", DIV0), ("=MOD(3,-2)", -1),
    ("=SQRT(16)", 4), ("=SQRT(-1)", NUM),
    ("=EXP(1)", math.e), ("=EXP(1000)", NUM),
    ("=LN(EXP(2))", 2), ("=LN(0)", NUM), ("=LN(-1)", NUM),
    ("=LOG10(1000)", 3), ("=LOG10(0)", NUM),
    ("=PI()", math.pi),
    ("=POWER(2,3)", 8), ("=POWER(0,0)", 1), ("=0^-1", DIV0),
    ("=QUOTIENT(7,2)", 3), ("=QUOTIENT(-7,2)", -3), ("=QUOTIENT(1,0)", DIV0),
])  # fmt: skip
def test_scalar_math(formula, expected):
    got = ev(formula)
    if isinstance(expected, float | int):
        assert got == pytest.approx(expected)
    else:
        assert got == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=CEILING(4.2,2)", 6), ("=CEILING(-4.5,2)", -4), ("=CEILING(-4.5,-2)", -6),
    ("=CEILING(4.5,-2)", NUM), ("=CEILING(4.5,0)", 0), ("=CEILING(0.3,0.1)", 0.3),
    ("=FLOOR(4.8,2)", 4), ("=FLOOR(-4.5,2)", -6), ("=FLOOR(-4.5,-2)", -4),
    ("=FLOOR(5,-2)", NUM), ("=FLOOR(5,0)", DIV0), ("=FLOOR(-5,0)", DIV0), ("=FLOOR(0,0)", 0),
    ("=CEILING.MATH(4.2)", 5), ("=CEILING.MATH(-4.5)", -4), ("=CEILING.MATH(-4.5,1,1)", -5),
    ("=CEILING.MATH(4.5,-2)", 6), ("=CEILING.MATH(-4.5,-2)", -4), ("=CEILING.MATH(4.5,0)", 0),
    ("=FLOOR.MATH(4.8)", 4), ("=FLOOR.MATH(-4.5)", -5), ("=FLOOR.MATH(-4.5,1,1)", -4),
    ("=FLOOR.MATH(4.5,-2)", 4), ("=FLOOR.MATH(-4.5,2,0)", -6), ("=FLOOR.MATH(4.5,1,1)", 4),
    ("=MROUND(10,3)", 9), ("=MROUND(5,2)", 6), ("=MROUND(-5,-2)", -6),
    ("=MROUND(5,-2)", NUM), ("=MROUND(-5,2)", NUM), ("=MROUND(5,0)", 0),
])  # fmt: skip
def test_multiples(formula, expected):
    got = ev(formula)
    if isinstance(expected, float | int):
        assert got == pytest.approx(expected)
    else:
        assert got == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=SUMPRODUCT(A1:A3,B1:B3)", 1 * 4 + 2 * 5 + 0),  # text counts as 0
    ("=SUMPRODUCT(A1:A3)", 3),
    ("=SUMPRODUCT(A1:A4,B1:B4)", DIV0),  # error in a range
    ("=SUMPRODUCT(A1:A3,B1:B2)", VALUE),  # sizes differ
])  # fmt: skip
def test_sumproduct(formula, expected):
    cells = {"A1": "1", "A2": "2", "A3": "x", "A4": "=1/0", "B1": "4", "B2": "5", "B3": "6"}
    assert ev(formula, **cells) == expected


def test_rand_is_in_unit_interval():
    assert 0 <= ev("=RAND()") < 1


def test_randbetween():
    assert ev("=RANDBETWEEN(3,3)") == 3
    assert ev("=RANDBETWEEN(1,6)") in {1, 2, 3, 4, 5, 6}
    assert ev("=RANDBETWEEN(5,1)") == NUM
