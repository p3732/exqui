# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Dynamic array functions."""

import pytest
from exqui.core.base.values import CALC, DIV0, NA, NUM, VALUE
from exqui.core.evaluation.functions import arrays
from helpers import make, val

AT = 7  # results in column H


def spill(formula, rows, cols, **cells):
    _doc, sheet = make({**cells, "H1": formula})
    return [[sheet.value(r, AT + c) for c in range(cols)] for r in range(rows)]


def ev(formula, **cells):
    _doc, sheet = make({**cells, "H1": formula})
    return val(sheet, "H1")


GRID = {"A1": "1", "B1": "2", "C1": "3", "A2": "4", "B2": "5", "C2": "6", "D1": "1", "D2": "=1/0"}


@pytest.mark.parametrize(("formula", "expected"), [
    ("=SEQUENCE(-1)", VALUE),
    ("=SEQUENCE(1,0)", CALC),
    ("=SEQUENCE(1048577)", VALUE),  # more rows than the sheet
    ("=ROWS(SEQUENCE(1000,1001))", 1000),  # larger only matters when spilling
    ("=SEQUENCE(2049,2049)", NUM),  # over Exqui's result cell limit
    ("=FILTER(A1:A3,{TRUE,FALSE})", VALUE),  # include fits neither way
    ("=FILTER(A1:A2,D1:D2)", DIV0),  # error in include
    ("=FILTER(A1:C1,{FALSE,FALSE,FALSE})", CALC),
    ('=FILTER(A1:C1,{FALSE,FALSE,FALSE},"none")', "none"),
    ("=SORT(A1:B2,1,2)", VALUE),
    ("=SORT(A1:B2,{1,2},{1,-1,1})", VALUE),  # more orders than indexes
    ("=SORT(A1:B2,3)", VALUE),
    ("=SORT(A1:B2,0)", VALUE),
    ("=SORTBY({1;2;3},{1;2})", VALUE),
    ("=SORTBY({1,2;3,4},{2;1},1,{2,1},1)", VALUE),  # rows, then columns
    ("=UNIQUE({1;1},,TRUE)", CALC),  # nothing occurs once
    ('=TEXTSPLIT("abc","")', VALUE),
    ('=TEXTSPLIT("abc",)', VALUE),  # no delimiter at all
    ("=COLUMNS(HSTACK(SEQUENCE(1,16384),1))", 16385),  # more columns than the sheet
    ("=ROWS(HSTACK(SEQUENCE(20000),1))", 20000),  # taller than the column limit
])  # fmt: skip
def test_errors(formula, expected):
    assert ev(formula, **GRID) == expected


def test_vstack_row_limit(monkeypatch):
    monkeypatch.setattr(arrays, "MAX_ROWS", 100)  # a million rows take seconds
    assert ev("=ROWS(VSTACK(SEQUENCE(90),SEQUENCE(10)))") == 100
    assert ev("=VSTACK(SEQUENCE(90),SEQUENCE(11))") == NUM


def test_filter_columns():
    assert spill("=FILTER(A1:C2,{TRUE,FALSE,TRUE})", 2, 2, **GRID) == [[1, 3], [4, 6]]


def test_sort_by_column():
    assert spill("=SORT({3,1,2},,,TRUE)", 1, 3) == [[1, 2, 3]]


def test_sortby_columns():
    assert spill('=SORTBY({"a","b","c"},{3,1,2})', 1, 3) == [["b", "c", "a"]]


def test_unique_keys():
    cells = {"A1": "1", "A2": "TRUE", "A3": "=NA()", "A4": "1", "A5": "TRUE", "A6": "=NA()",
             "A7": "x", "A8": "X"}  # fmt: skip
    assert spill("=UNIQUE(A1:A8)", 5, 1, **cells) == [[1], [True], [NA], ["x"], [None]]


def test_unique_by_column():
    assert spill("=UNIQUE({1,2,1},TRUE)", 1, 3) == [[1, 2, None]]


def test_textsplit_rows_only():
    assert spill('=TEXTSPLIT("a,b",,",")', 3, 1) == [["a"], ["b"], [None]]
