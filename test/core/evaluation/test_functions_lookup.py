# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Lookup and reference functions."""

import pytest
from exqui.core.base.values import NA, REF, VALUE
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
    ("=INDEX(A1:C1,1,0)", REF),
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
