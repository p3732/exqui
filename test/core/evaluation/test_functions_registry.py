# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Shared argument helpers."""

import pytest
from exqui.core.base.values import DIV0, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "H1": formula})
    return val(sheet, "H1")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=VLOOKUP(C1,A1:B2,2,FALSE)", DIV0),  # error as a scalar argument
    ('=COUNTA(1,"x",TRUE)', 3),  # direct arguments
    ("=COUNTIF(5,5)", VALUE),  # not a range
    ('=COUNTIFS(A:A,"x")', 2),  # whole column: used part only
    ('=SUMIFS(B:B,A:A,"x")', 6),
])  # fmt: skip
def test_argument_helpers(formula, expected):
    cells = {"A1": "x", "B1": "1", "A3": "y", "B3": "2", "A5": "x", "B5": "5", "C1": "=1/0"}
    assert ev(formula, **cells) == expected
