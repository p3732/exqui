# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import pytest
from exqui.core.base.address import Range
from exqui.core.base.values import NAME, REF
from exqui.core.editing.commands import (
    AddSheet,
    DeleteLines,
    InsertLines,
    MoveCells,
    RenameName,
    RenameSheet,
    SetCells,
    SetFreeze,
    SetName,
)
from exqui.core.model.names import is_valid_name
from exqui.core.model.sheet import DEFAULT_STYLE, Sheet
from exqui.core.text.localization import NumberLocale
from helpers import make, raw, ref_target, reload_native, snapshot, val

DE = NumberLocale(",", ".", "dmy", ".")


# ------------------------------------------------------------------ names


@pytest.mark.parametrize("name,ok", [
    ("Tax", True), ("_x", True), ("net.total", True), ("Umsatz2026", True), ("A1", False),
    ("XFD1048576", False), ("XFE1", True), ("R1C1", False), ("R", False), ("C", False),
    ("TRUE", False), ("1abc", False), ("my name", False), ("", False),
])  # fmt: skip
def test_valid_names(name, ok):
    assert is_valid_name(name) is ok


def test_named_range_in_formulas():
    wb, sheet = make({"A1": "10", "A2": "20", "A3": "30", "B1": "=SUM(Values)*Rate", "B2": "=Rate"})
    assert val(sheet, "B1") is NAME
    wb.execute(SetName("Values", ref_target("A1:A3", "Sheet1")))
    wb.execute(SetName("Rate", ref_target("$C$1", "Sheet1")))
    make({"C1": "2"}, wb)
    assert val(sheet, "B1") == 120 and val(sheet, "B2") == 2
    make({"A2": "25"}, wb)  # dependency through the name
    assert val(sheet, "B1") == 130
    assert raw(sheet, "B1") == "=SUM(Values)*Rate"
    wb.execute(SetName("Rate", None))
    assert val(sheet, "B1") is NAME
    wb.undo()
    assert val(sheet, "B1") == 130


def test_name_case_and_rename():
    wb, sheet = make({"A1": "5", "B1": "=tax*2"})
    wb.execute(SetName("Tax", ref_target("A1", "Sheet1")))
    assert val(sheet, "B1") == 10
    wb.execute(RenameName("Tax", "VAT"))
    assert raw(sheet, "B1") == "=VAT*2" and val(sheet, "B1") == 10
    wb.undo()
    assert raw(sheet, "B1") == "=Tax*2" and "tax" in wb.workbook.names


def test_names_follow_structure_changes():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "3", "B1": "=SUM(R)"})
    wb.execute(SetName("R", ref_target("A1:A3", "Sheet1")))
    wb.execute(InsertLines(sheet, "row", 0, 2))
    assert wb.workbook.names["r"].ref_text() == "Sheet1!$A$3:$A$5"
    assert val(sheet, "B3") == 6
    wb.undo()
    assert wb.workbook.names["r"].ref_text() == "Sheet1!$A$1:$A$3"
    wb.execute(DeleteLines(sheet, "col", 0, 1))
    assert wb.workbook.names["r"].ref_text() == "#REF!"
    assert val(sheet, "A1") is REF
    wb.undo()
    assert wb.workbook.names["r"].ref_text() == "Sheet1!$A$1:$A$3" and val(sheet, "B1") == 6
    wb.execute(RenameSheet(sheet, "Data"))
    assert wb.workbook.names["r"].ref_text() == "Data!$A$1:$A$3"


def test_names_saved(tmp_path):
    wb, sheet = make({"A1": "4", "B1": "=Base^2"})
    wb.execute(SetName("Base", ref_target("A1", "Sheet1")))
    wb.execute(SetFreeze(sheet, 1, 2))
    wb2 = reload_native(wb.workbook, tmp_path)
    assert snapshot(wb2.workbook) == snapshot(wb.workbook)
    assert wb2.workbook.sheets[0].value(0, 1) == 16


# ------------------------------------------------------------- freezing


def test_freeze_adjusts_with_lines():
    wb, sheet = make({"A1": "x"})
    wb.execute(SetFreeze(sheet, 2, 1))
    assert (sheet.freeze_rows, sheet.freeze_cols) == (2, 1)
    wb.execute(InsertLines(sheet, "row", 0, 3))
    assert sheet.freeze_rows == 5
    wb.undo()
    assert sheet.freeze_rows == 2
    wb.execute(DeleteLines(sheet, "row", 1, 4))
    assert sheet.freeze_rows == 1
    wb.undo()
    assert sheet.freeze_rows == 2
    wb.execute(InsertLines(sheet, "col", 3, 1))
    assert sheet.freeze_cols == 1
    wb.undo()
    wb.undo()
    assert (sheet.freeze_rows, sheet.freeze_cols) == (0, 0)


# ------------------------------------------------------------ moving cells


def test_move_rewrites_references():
    wb, sheet = make({
        "A1": "1", "A2": "2", "B1": "=A1+A2", "C1": "=SUM(A1:A2)", "C2": "=A1:A2",
        "D1": "=SUM(A1:A3)", "E5": "old", "F1": "=E5", "B2": "=$A$1*10",
    })  # fmt: skip
    wb.execute(SetName("Two", ref_target("A2", "Sheet1")))
    before = snapshot(wb.workbook)
    # move A1:B2 to D4:E5 (overwrites E5)
    wb.execute(MoveCells(sheet, Range.parse("A1:B2"), sheet, 3, 3))
    assert raw(sheet, "A1") == "" and raw(sheet, "B2") == ""
    assert raw(sheet, "E4") == "=D4+D5"  # moved formula, refs into the block follow
    assert raw(sheet, "E5") == "=$D$4*10"
    assert raw(sheet, "C1") == "=SUM(D4:D5)"  # range fully inside the block follows
    assert raw(sheet, "D1") == "=SUM(A1:A3)"  # partial range stays
    assert raw(sheet, "F1") == "=#REF!"  # overwritten target
    assert wb.workbook.names["two"].ref_text() == "Sheet1!$D$5"
    assert val(sheet, "E4") == 3 and val(sheet, "C1") == 3
    wb.undo()
    assert snapshot(wb.workbook) == before
    assert val(sheet, "B1") == 3 and val(sheet, "F1") == "old"
    wb.redo()
    assert raw(sheet, "E4") == "=D4+D5"


def test_move_overlapping():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "=A1+A2", "B1": "=A2"})
    before = snapshot(wb.workbook)
    wb.execute(MoveCells(sheet, Range.parse("A1:A3"), sheet, 1, 0))  # down by one
    assert [raw(sheet, n) for n in ("A1", "A2", "A3", "A4")] == ["", "1", "2", "=A2+A3"]
    assert raw(sheet, "B1") == "=A3" and val(sheet, "A4") == 3
    wb.undo()
    assert snapshot(wb.workbook) == before


def test_move_to_other_sheet():
    wb, sheet = make({"A1": "5", "B1": "=A1*2", "C1": "=B1+X1", "X1": "1"})
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    before = snapshot(wb.workbook)
    wb.execute(MoveCells(sheet, Range.parse("A1:B1"), other, 0, 0))
    assert other.raw(0, 1) == "=A1*2"  # stays relative to its block
    assert raw(sheet, "C1") == "=Other!B1+X1"
    assert other.value(0, 1) == 10 and val(sheet, "C1") == 11
    wb.execute(SetCells(other, {(0, 0): ("7", DEFAULT_STYLE)}))
    assert val(sheet, "C1") == 15
    wb.undo()
    wb.undo()
    assert snapshot(wb.workbook) == before


def test_moved_formula_keeps_pointing_at_old_sheet():
    wb, sheet = make({"A1": "=Z9+1", "Z9": "41"})
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(MoveCells(sheet, Range.parse("A1"), other, 4, 4))
    assert other.raw(4, 4) == "=Sheet1!Z9+1" and other.value(4, 4) == 42
