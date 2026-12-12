# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Trim references (A1:.B9, A1.:B9, A1.:.B9, A:.A) and TRIMRANGE."""

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.base.values import REF, VALUE
from exqui.core.editing.commands import AddSheet, InsertLines
from exqui.core.formula import parse_formula, to_formula
from exqui.core.formula.nodes import Area
from exqui.core.model.sheet import Sheet
from helpers import make, put, raw, val

R = Range.parse


@pytest.mark.parametrize(
    ("text", "file_form"),
    [
        ("=SUM(A20:.A23)", "=SUM(_xlfn._TRO_TRAILING(A20:A23))"),
        ("=A1.:B5", "=_xlfn._TRO_LEADING(A1:B5)"),
        ("=$A$1.:.$B5", "=_xlfn._TRO_ALL($A$1:$B5)"),
        ("=A:.A", "=_xlfn._TRO_TRAILING(A:A)"),
        ("=A.:.C", "=_xlfn._TRO_ALL(A:C)"),
        ("=1:.3", "=_xlfn._TRO_TRAILING(1:3)"),
        ("=Sheet2!A1:.B9", "=_xlfn._TRO_TRAILING(Sheet2!A1:B9)"),
        ("=SUM(Jan:Mar!A1.:A9)", "=SUM(_xlfn._TRO_LEADING(Jan:Mar!A1:A9))"),
        ("=TRIMRANGE(A1:B9,2)", "=_xlfn.TRIMRANGE(A1:B9,2)"),
    ],
)  # fmt: skip
def test_parse_and_print(text, file_form):
    node = parse_formula(text)
    assert to_formula(node) == text
    assert to_formula(node, file_form=True) == file_form
    # _xlfn. dropped on reading; _TRO_ functions become trim references
    assert to_formula(parse_formula(file_form.replace("_xlfn.", ""))) == text


def test_plain_ranges_and_names_unchanged():
    node = parse_formula("=B9:A1")
    assert isinstance(node, Area) and not node.trim and to_formula(node) == "=A1:B9"
    assert to_formula(parse_formula("=Tax.Rate*2")) == "=Tax.Rate*2"
    assert to_formula(parse_formula("=_TRO_ALL(A1:.B2)")) == "=_TRO_ALL(A1:.B2)"  # not nested


def test_whole_column_trims_to_the_used_part():
    wb, sheet = make({"A2": "1", "A3": "2", "A5": "4", "B1": "=A:.A", "C1": "=ROWS(A:.A)"})
    assert sheet.spills[(0, 1)].area == R("B1:B5")  # trailing blanks only: from row 1
    assert val(sheet, "C1") == 5
    put(wb, sheet, {"C1": "=ROWS(A.:.A)", "C2": "=ROWS(A.:A)", "C3": "=SUM(A.:.A)"})
    assert (val(sheet, "C1"), val(sheet, "C3")) == (4, 7)
    assert val(sheet, "C2") == 1_048_575  # leading only: A2 to the sheet's end
    put(wb, sheet, {"A9": "9"})  # a lower value extends it
    assert sheet.spills[(0, 1)].area == R("B1:B9") and val(sheet, "C1") == 8


def test_cell_ranges_trim_rows_and_columns():
    _wb, sheet = make({"C3": "1", "D5": "2", "A10": "=ROWS(B2:.F8)", "B10": "=COLUMNS(B2:.F8)"})
    assert (val(sheet, "A10"), val(sheet, "B10")) == (4, 3)  # B2:D5
    _wb, sheet = make({"C3": "1", "D5": "2", "A10": "=ROWS(B2.:.F8)", "B10": "=COLUMNS(B2.:F8)"})
    assert (val(sheet, "A10"), val(sheet, "B10")) == (3, 4)  # C3:D5, C3:F8


def test_formulas_giving_empty_text_count_and_blank_ranges_shrink():
    _wb, sheet = make({"A1": "1", "A4": '=""', "B1": "=ROWS(A1:.A9)", "C1": "=SUM(D1:.D9)"})
    assert val(sheet, "B1") == 4  # a formula giving "" is not blank
    assert val(sheet, "C1") == REF  # nothing left


def test_3d_trim_references_are_value_errors():
    wb, sheet = make({"A1": "1"})
    wb.execute(AddSheet(Sheet("Other"), 1))
    put(wb, sheet, {"B1": "=SUM(Sheet1:Other!A1:.A9)", "B2": "=COUNT(Sheet1:Other!A1:.A9)"})
    assert val(sheet, "B1") == VALUE


def test_trimrange():
    _wb, sheet = make({
        "B2": "1", "D4": "2",
        "F1": "=ROWS(TRIMRANGE(A1:E9))", "G1": "=COLUMNS(TRIMRANGE(A1:E9))",
        "F2": "=ROWS(TRIMRANGE(A1:E9,1))", "G2": "=COLUMNS(TRIMRANGE(A1:E9,0,2))",
        "F3": "=ROWS(TRIMRANGE({0,1;0,2},3,1))",
        "F4": "=TRIMRANGE(A1:E9,4)", "F5": "=SUM(TRIMRANGE(A1:E9))",
        "F6": "=ROWS(TRIMRANGE(H11:H19))", "F7": "=ROWS(TRIMRANGE(H11:H19,0,0))",
    })  # fmt: skip
    assert (val(sheet, "F1"), val(sheet, "G1")) == (3, 3)  # B2:D4
    assert (val(sheet, "F2"), val(sheet, "G2")) == (8, 4)  # B2:E9, A1:D9
    assert val(sheet, "F3") == 2  # arrays: nothing blank, all rows stay
    assert val(sheet, "F4") == VALUE and val(sheet, "F5") == 3
    assert val(sheet, "F6") == REF and val(sheet, "F7") == 9  # empty; untrimmed


def test_structure_changes_keep_the_trim():
    wb, sheet = make({"A1": "1", "A2": "2", "C1": "=SUM(A1:.A5)"})
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert raw(sheet, "C2") == "=SUM(A2:.A6)" and val(sheet, "C2") == 3
