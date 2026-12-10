# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Omitted optional arguments written into formulas."""

import pytest
from exqui.core.editing import sheet_ops
from exqui.core.formula import parse_formula, to_formula
from exqui.core.formula.defaults import with_defaults
from helpers import make, raw, val


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("=ROUND(A1)", "=ROUND(A1,0)"),
        ("=ROUNDUP(2.5)+ROUNDDOWN(ROUND(1))", "=ROUNDUP(2.5,0)+ROUNDDOWN(ROUND(1,0),0)"),
        ("=CEILING(-2.5)", "=CEILING(-2.5,1)"),
        ("=FLOOR(A1)", "=FLOOR(A1,1)"),
        ("=ROUND(A1,2)", "=ROUND(A1,2)"),
        ("=ROUND()", "=ROUND()"),  # too few: unchanged
        ("=SUM(1)", "=SUM(1)"),
    ],
)
def test_with_defaults(typed, stored):
    assert to_formula(with_defaults(parse_formula(typed))) == stored


@pytest.mark.parametrize("formula", ["=ROUND(2.5)", "=CEILING(-2.5)", "=FLOOR(-2.5)"])
def test_written_in_default_keeps_value(formula):
    doc, sheet = make({"A1": formula})  # as from a file
    doc.execute(sheet_ops.cell_input(sheet, 0, 1, formula))
    assert raw(sheet, "B1") == to_formula(with_defaults(parse_formula(formula)))
    assert val(sheet, "B1") == val(sheet, "A1")
