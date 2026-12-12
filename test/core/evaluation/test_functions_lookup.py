# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Lookup and reference functions."""

import pytest
from exqui.core.base.values import DIV0, NA, REF, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "cells", "expected"), [
    ('=MATCH("z*",A1:A2,0)', {"A1": "apple", "A2": "pear"}, NA),
    ("=MATCH(2,A1:A3)", {"A1": "1", "A3": "3"}, 1),  # blank skipped
    ("=MATCH(2,A1:A3)", {"A1": "1", "A2": "=1/0", "A3": "3"}, 1),  # error skipped
    ("=MATCH(5,A1:A3)", {"A1": "1", "A2": "2", "A3": "x"}, 2),  # text skipped
    ("=MATCH(0,A1:A2)", {"A1": "1", "A2": "2"}, NA),
    ("=MATCH(3,A1:A4,-1)", {"A1": "5", "A2": "4", "A3": "3", "A4": "2"}, 3),
    ("=MATCH(3,A1:A3,-1)", {"A1": "5", "A2": "4", "A3": "2"}, 2),
    ("=MATCH(9,A1:A2,-1)", {"A1": "5", "A2": "4"}, NA),
])  # fmt: skip
def test_match(formula, cells, expected):
    assert ev(formula, **cells) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=INDEX(A1:C1,3)", 30),  # one row: the number picks the column
    ("=INDEX(A1:C1,4)", REF),
    ("=SUM(INDEX(A1:C1,1,0))", 60),  # column 0: the whole row
    ("=SUM(INDEX(A1:C2,0,2))", 20),  # row 0: the whole column
    ("=SUM(INDEX({1,2;3,4},0,1))", 4),
    ("=INDEX(A1:C1,1,-1)", REF),
    ("=ROW(B5)", 5),
    ("=COLUMN()", 26),  # Z99
    ("=XLOOKUP(10,A1:C1,A1:C1,,3)", VALUE),  # bad match mode
    ("=XLOOKUP(10,A1:C1,A1:C1,,0,0)", VALUE),  # bad search mode
    ('=INDIRECT("1+2")', REF),  # not a reference
    ("=OFFSET(A1,-1,0)", REF),
    ("=OFFSET(A1,0,0,0,1)", REF),
])  # fmt: skip
def test_reference_functions(formula, expected):
    assert ev(formula, A1="10", B1="20", C1="30") == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ('=INDIRECT("R1C2",FALSE)', 20),
    ('=INDIRECT("r1c3",FALSE)', 30),
    ('=SUM(INDIRECT("R1C1:R1C3",FALSE))', 60),
    ('=INDIRECT("R[-98]C[-25]",FALSE)', 10),  # relative to Z99
    ('=INDIRECT("R1C[-24]",FALSE)', 20),
    ('=SUM(INDIRECT("R1",FALSE))', 60),  # whole row
    ('=SUM(INDIRECT("C1:C2",FALSE))', 30),  # whole columns
    ('=INDIRECT("Sheet1!R1C1",FALSE)', 10),
    ('=INDIRECT("R[-99]C",FALSE)', REF),  # above row 1
    ('=INDIRECT("R0C1",FALSE)', REF),
    ('=INDIRECT("A1",FALSE)', REF),  # A1 text in R1C1 mode
    ('=INDIRECT("R1C1:R2",FALSE)', REF),  # mixed kinds
    ('=INDIRECT("R1C1:C2",FALSE)', REF),
    ('=ADDRESS(2,3)', "$C$2"),
    ('=ADDRESS(2,3,2)', "C$2"),
    ('=ADDRESS(2,3,3)', "$C2"),
    ('=ADDRESS(2,28,4)', "AB2"),
    ('=ADDRESS(2,3,1,FALSE)', "R2C3"),
    ('=ADDRESS(2,3,2,FALSE)', "R2C[3]"),
    ('=ADDRESS(2,3,3,FALSE)', "R[2]C3"),
    ('=ADDRESS(2,3,4,FALSE)', "R[2]C[3]"),
    ('=ADDRESS(1,1,1,TRUE,"My Sheet")', "'My Sheet'!$A$1"),
    ('=ADDRESS(1,1,1,TRUE,"Data")', "Data!$A$1"),
    ("=ADDRESS(0,1)", VALUE),
    ("=ADDRESS(1,16385)", VALUE),
    ("=ADDRESS(1,1,5)", VALUE),
    ('=INDIRECT(ADDRESS(1,2,1,FALSE),FALSE)', 20),
])  # fmt: skip
def test_r1c1(formula, expected):
    assert ev(formula, A1="10", B1="20", C1="30") == expected


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=VLOOKUP(9,A1:B2,3,FALSE)", NA),  # not found comes before the column check
        ("=VLOOKUP(1,A1:B2,3,FALSE)", REF),
        ("=HLOOKUP(9,A1:B2,3,FALSE)", NA),
        ("=VLOOKUP(1,A1:B2,0,FALSE)", VALUE),
    ],
)
def test_table_lookup_errors(formula, expected):
    assert ev(formula, A1="1", B1="2", A2="3", B2="4") == expected


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=ROWS(5)", 1),
        ("=COLUMNS(5)", 1),
        ('=ROWS("a")', 1),
        ("=ROWS({1;2;3})", 3),
        ("=COLUMNS(A1:C2)", 3),
        ("=ROWS(1/0)", DIV0),
    ],
)
def test_rows_and_columns(formula, expected):
    assert ev(formula) == expected
