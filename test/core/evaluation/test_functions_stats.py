# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Statistical functions."""

import pytest
from exqui.core.base.values import DIV0, NA, NUM, VALUE
from helpers import make, val

DATA = {f"A{i + 1}": str(v) for i, v in enumerate([2, 4, 4, 4, 5, 5, 7, 9])}


def ev(formula, **cells):
    _doc, sheet = make({**DATA, **cells, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=AVERAGE(B1:B3)", DIV0),
    ("=MEDIAN(B1:B3)", NUM),
    ("=MIN(B1:B3)", 0), ("=MAX(B1:B3)", 0),
    ("=STDEV(A1:A8)", 2.138089935299395),
    ("=STDEV.S(A1:A8)", 2.138089935299395),
    ("=STDEV(5)", DIV0),
    ("=STDEVP(A1:A8)", 2), ("=STDEV.P(A1:A8)", 2),
    ("=VAR(A1:A8)", 32 / 7), ("=VAR.S(A1:A8)", 32 / 7),
    ("=VAR(5)", DIV0),
    ("=VARP(A1:A8)", 4), ("=VAR.P(A1:A8)", 4),
    ("=VARP(B1:B3)", DIV0),
])  # fmt: skip
def test_aggregates(formula, expected):
    got = ev(formula)
    assert got == (pytest.approx(expected) if isinstance(expected, float | int) else expected)


@pytest.mark.parametrize(("formula", "expected"), [
    ('=COUNT(1,TRUE,"2","x")', 3),  # direct: logicals and numeric text count
    ("=COUNT(A1:A8,C1)", 9),
    ("=COUNT(C2:C3)", 0),  # in cells: not
    ("=COUNT(1,1/0,#N/A)", 1),  # errors are not counted
    ("=COUNTBLANK(1)", VALUE),
])  # fmt: skip
def test_count(formula, expected):
    assert ev(formula, C1="1", C2="TRUE", C3="'5") == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=LARGE(A1:A8,1)", 9), ("=LARGE(A1:A8,3)", 5), ("=LARGE(A1:A8,9)", NUM),
    ("=LARGE(A1:A8,0)", NUM),
    ("=SMALL(A1:A8,2)", 4), ("=SMALL(A1:A8,9)", NUM),
    ("=RANK(5,A1:A8)", 3), ("=RANK(5,A1:A8,1)", 5), ("=RANK.EQ(4,A1:A8)", 5),
    ("=RANK(3,A1:A8)", NA),
])  # fmt: skip
def test_large_small_rank(formula, expected):
    assert ev(formula) == expected


@pytest.mark.parametrize(("n", "expected"), [
    (1, 5), (2, 8), (3, 9), (4, 9), (5, 2), (6, 2 * 4 * 4 * 4 * 5 * 5 * 7 * 9),
    (7, 2.138089935299395), (8, 2), (9, 40), (10, 32 / 7), (11, 4),
    (101, 5), (109, 40),
])  # fmt: skip
def test_subtotal_functions(n, expected):
    assert ev(f"=SUBTOTAL({n},A1:A9)", A9="text") == pytest.approx(expected)


@pytest.mark.parametrize(("formula", "expected"), [
    ("=SUBTOTAL(1,B1:B3)", DIV0),
    ("=SUBTOTAL(4,B1:B3)", 0), ("=SUBTOTAL(5,B1:B3)", 0), ("=SUBTOTAL(6,B1:B3)", 0),
    ("=SUBTOTAL(7,A1)", DIV0),
    ("=SUBTOTAL(0,A1:A8)", VALUE), ("=SUBTOTAL(12,A1:A8)", VALUE), ("=SUBTOTAL(100,A1:A8)", VALUE),
    ("=SUBTOTAL(9,5)", VALUE),  # not a reference
    ("=SUBTOTAL(9,C1:C2)", DIV0),  # error in the range
])  # fmt: skip
def test_subtotal_edge_cases(formula, expected):
    assert ev(formula, C1="1", C2="=1/0") == expected


def test_subtotal_skips_other_subtotals():
    assert ev("=SUBTOTAL(9,A1:A10)", A9="=SUBTOTAL(9,A1:A8)", A10="=SUM(A1:A2)") == 46
