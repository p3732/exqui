# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Financial functions."""

import pytest
from exqui.core.base.values import NUM, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "H1": formula})
    return val(sheet, "H1")


@pytest.mark.parametrize(("formula", "expected"), [
    ("=PMT(0.08/12,10,10000)", -1037.0320893591606),  # Excel's documentation examples
    ("=PMT(0.08/12,10,10000,0,1)", -1030.1643271779744),
    ("=PMT(0.06/12,18*12,0,50000)", -129.0811608679954),
    ("=PMT(0,4,1000)", -250),
    ("=PMT(0,4,1000,200)", -300),
    ("=PMT(1E-20,4,1000)", -250),  # rate too small to change anything
    ("=PMT(0.1,10,1000,,1)", -147.95035898410137),  # omitted fv
    ("=PMT(0.1,10,1000,0,5)", -147.95035898410137),  # any non-zero type: beginning
])  # fmt: skip
def test_pmt(formula, expected):
    assert ev(formula) == pytest.approx(expected)


@pytest.mark.parametrize(("formula", "expected"), [
    ("=PMT(0.1,0,1000)", NUM),
    ("=PMT(-1,10,1000,0,1)", NUM),
    ("=PMT(-2,0.5,1000)", NUM),  # negative growth with a fractional nper
    ("=PMT(10,1E6,1000)", NUM),
    ('=PMT("x",10,1000)', VALUE),
    ("=PMT(0.1,10)", VALUE),
])  # fmt: skip
def test_pmt_errors(formula, expected):
    assert ev(formula) == expected


def test_pmt_is_lifted():
    _doc, sheet = make({"H1": "=PMT({0,0.1},10,1000)"})
    assert val(sheet, "H1") == pytest.approx(-100)
    assert val(sheet, "I1") == pytest.approx(-162.74539488251152)
