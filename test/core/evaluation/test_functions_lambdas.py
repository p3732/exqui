# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""LAMBDA and the functions applying one."""

import pytest
from exqui.core.base.values import CALC, NUM, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "H1": formula})
    return val(sheet, "H1")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=LAMBDA(A1,1)", VALUE),  # parameter not a name
    ("=LAMBDA(x,X,x)(1,2)", VALUE),  # names are case-insensitive
    ("=LAMBDA(x,ISOMITTED(1))(2)", False),  # not a parameter
    ("=MAP({1,2},1)", VALUE),  # no LAMBDA
    ("=MAP({1,2},LAMBDA(x,LAMBDA(y,y)))", CALC),  # function as element
    ("=MAKEARRAY(0,1,LAMBDA(r,c,r))", VALUE),
    ("=ROWS(MAKEARRAY(1048577,1,LAMBDA(r,c,r)))", 1048577),  # only spilling fails
    ("=MAKEARRAY(2049,2049,LAMBDA(r,c,r))", NUM),  # over the array compute limit
])  # fmt: skip
def test_lambda_functions(formula, expected):
    assert ev(formula) == expected


def test_map_refuses_a_single_value():
    assert ev("=MAP({1,2},5,LAMBDA(a,b,a+b))") == VALUE
    _doc, sheet = make({"A1": "5", "H1": "=MAP({1,2},A1,LAMBDA(a,b,a+b))"})
    assert [val(sheet, "H1"), val(sheet, "I1")] == [6, 7]  # a one-cell range repeats
