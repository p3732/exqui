# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
from exqui.core.base.address import Range
from exqui.core.editing.commands import (
    AddSheet,
    DeleteLines,
    HideSheet,
    InsertLines,
    SetHidden,
    SetSizes,
)
from exqui.core.fileio import xlsx_io
from exqui.core.model.sheet import LineSizes, Sheet
from helpers import make, open_xlsx, reload_native


def test_axis_hidden_lines():
    ax = LineSizes(10, 100)
    ax.set_size(3, 30)
    ax.set_hidden({2, 3})
    assert ax.size(2) == 0 and ax.size(3) == 0 and ax.stored_size(3) == 30
    assert ax.position(4) == 20 and ax.position(5) == 30
    assert ax.index_at(25) == 4  # hidden lines are skipped
    assert ax.next_visible(2, 1) == 4 and ax.next_visible(3, -1) == 1
    ax.set_hidden({0})
    assert ax.next_visible(0, -1) == 1  # at the edge: other direction
    ax.insert(0, 2)
    assert ax.hidden == {2} and ax.size(5) == 30
    ax.delete(2, 1)
    assert ax.hidden == set()


def test_hide_rows_undo_and_structure_changes():
    wb, sheet = make({"A1": "1", "A5": "5"})
    wb.execute(SetHidden(sheet, "row", {1, 2}))
    assert sheet.rows.hidden == {1, 2}
    wb.execute(InsertLines(sheet, "row", 0, 1))
    assert sheet.rows.hidden == {2, 3}
    wb.execute(DeleteLines(sheet, "row", 2, 1))
    assert sheet.rows.hidden == {2}
    wb.undo()
    assert sheet.rows.hidden == {2, 3}
    wb.undo()
    wb.undo()
    assert sheet.rows.hidden == set()
    wb.redo()
    assert sheet.rows.hidden == {1, 2}
    # resizing a hidden row keeps it hidden
    wb.execute(SetSizes(sheet, "row", {1: 50}))
    assert sheet.rows.size(1) == 0 and sheet.rows.stored_size(1) == 50


def test_hide_sheet_and_files(tmp_path):
    wb, sheet = make({"A1": "x"})
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetHidden(sheet, "col", {1}))
    wb.execute(SetHidden(sheet, "row", {3}))
    wb.execute(HideSheet(other))
    assert other.hidden and wb.workbook.visible_sheets() == [sheet]
    wb2 = reload_native(wb.workbook, tmp_path)
    assert (
        wb2.workbook.sheets[0].cols.hidden == {1}
        and wb2.workbook.sheets[0].rows.hidden == {3}
        and wb2.workbook.sheets[1].hidden
    )

    xpath = tmp_path / "h.xlsx"
    xlsx_io.save(wb.workbook, str(xpath))
    book = openpyxl.load_workbook(xpath)
    assert book["Other"].sheet_state == "hidden" and book["Sheet1"].row_dimensions[4].hidden
    assert book["Sheet1"].column_dimensions["B"].hidden
    wb3, report = open_xlsx(str(xpath))
    assert (
        wb3.workbook.sheets[0].cols.hidden == {1}
        and wb3.workbook.sheets[0].rows.hidden == {3}
        and wb3.workbook.sheets[1].hidden
    )
    assert not report
    wb.undo()
    assert not other.hidden


def test_all_hidden_sheets_are_repaired(tmp_path):
    book = openpyxl.Workbook()
    book.active["A1"] = 1
    book.create_sheet("Two")
    book["Two"].sheet_state = "hidden"
    path = tmp_path / "a.xlsx"
    book.save(path)
    wb, _ = open_xlsx(str(path))
    assert [s.hidden for s in wb.workbook.sheets] == [False, True]
    assert Range.parse("A1")
