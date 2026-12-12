# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Logical functions."""

import pytest
from exqui.core.base.values import DIV0, NA, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


def test_array_if_picks_per_element_and_keeps_errors():
    _doc, sheet = make({"A1": "1", "A2": "=1/0", "A3": "0", "C1": '=IF(A1:A3,"y","n")'})
    assert [val(sheet, n) for n in ("C1", "C2", "C3")] == ["y", DIV0, "n"]


def test_array_if_without_else_gives_false():
    _doc, sheet = make({"A1": "1", "A2": "0", "C1": "=IF(A1:A2>0,A1:A2)"})
    assert [val(sheet, "C1"), val(sheet, "C2")] == [1, False]


@pytest.mark.parametrize(("formula", "cells", "expected"), [
    ('=IFERROR(A1,"x")', {"A1": "=1/0"}, "x"),  # error from a reference
    ('=IFERROR(A1,"x")', {"A1": "7"}, 7),
    ('=IFNA(NA(),"x")', {}, "x"),
    ('=IFNA(A1,"x")', {"A1": "=NA()"}, "x"),
    ('=IFNA(1/0,"x")', {}, DIV0),  # other errors pass through
    ('=IFNA(5,"x")', {}, 5),
    ('=CHOOSE(0,"a","b")', {}, VALUE),
    ('=CHOOSE(3,"a","b")', {}, VALUE),
    ('=CHOOSE(2.9,"a","b")', {}, "b"),  # truncated
])  # fmt: skip
def test_error_fallbacks_and_choose(formula, cells, expected):
    assert ev(formula, **cells) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=AND(A1:A4)", True),  # text and blanks ignored
    ("=OR(A3:A4)", VALUE),  # only text and blanks
    ("=AND(A1:A5)", DIV0),  # error in the range
    ("=AND(A4)", VALUE),  # blank cell only
    ("=AND(TRUE,A4)", True),
    ("=OR(0,A2)", True),
    ("=XOR(TRUE,TRUE)", False),
    ("=XOR(TRUE,TRUE,TRUE)", True),
    ("=XOR(A1:A2,FALSE)", False),
    ("=TRUE()", True),
    ("=FALSE()", False),
])  # fmt: skip
def test_and_or_xor(formula, expected):
    cells = {"A1": "TRUE", "A2": "1", "A3": "text", "A5": "=1/0"}
    assert ev(formula, **cells) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=IFS(FALSE,1,TRUE,2)", 2),
    ("=IFS(FALSE,1,0,2)", NA),  # nothing true
    ("=IFS(TRUE,1,FALSE)", VALUE),  # condition without value
    ('=SWITCH(2,1,"a",2,"b")', "b"),
    ('=SWITCH(3,1,"a",2,"b","other")', "other"),
    ('=SWITCH(3,1,"a",2,"b")', NA),
    ('=SWITCH(1,"1","text","number")', "number"),  # types must match
    ('=SWITCH("A","a","yes","no")', "yes"),  # case-insensitive
    ('=SWITCH(2,NA(),"a",2,"b")', NA),  # an error case is the result
    ('=SWITCH(2,B1,"a",2,"b")', NA),  # also one from a cell
    ("=LET(x,2,y,x*3,x+y)", 8),
    ("=LET(x,1,y,2)", VALUE),  # no result expression
    ("=LET(1,2,3)", VALUE),  # not a name
])  # fmt: skip
def test_ifs_switch_let(formula, expected):
    assert ev(formula, B1="=NA()") == expected
