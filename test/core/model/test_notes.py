# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
from exqui.core.base.address import Axis, Range
from exqui.core.editing import sheet_ops
from exqui.core.editing.commands import DeleteLines, InsertLines, MoveCells, SetNotes
from exqui.core.fileio import native
from exqui.core.model.notes import Note
from exqui.core.model.sheet import Sheet
from helpers import make, open_xlsx, reload_native, reload_xlsx
from openpyxl.comments import Comment

R = Range.parse


def test_add_edit_delete_and_undo():
    wb, sheet = make({"A1": "x"})
    wb.execute(sheet_ops.set_note(sheet, 0, 0, "Check this", "Ann"))
    assert sheet.notes == {(0, 0): Note("Check this", "Ann")}
    command = sheet_ops.set_note(sheet, 0, 0, "Checked", "Bob")
    assert command.label == "Edit Note"
    wb.execute(command)
    assert sheet.notes[(0, 0)] == Note("Checked", "Ann")  # the author stays
    assert sheet_ops.set_note(sheet, 0, 0, "Checked") is None
    assert sheet_ops.set_note(sheet, 5, 5, "  ") is None
    wb.execute(sheet_ops.set_note(sheet, 0, 0, ""))
    assert sheet.notes == {}
    wb.undo()
    wb.undo()
    assert sheet.notes == {(0, 0): Note("Check this", "Ann")}


def test_delete_notes_of_ranges():
    wb, sheet = make({})
    notes = {(0, 0): Note("A1"), (1, 1): Note("B2"), (4, 2): Note("C5"), (8, 3): Note("D9")}
    wb.execute(SetNotes(sheet, notes))
    assert sheet_ops.delete_notes(sheet, R("E1:F9")) is None
    assert sheet_ops.delete_notes(sheet, R("A1:A9")).label == "Delete Note"
    command = sheet_ops.delete_notes(sheet, [R("A1:B2"), R("C5")])
    assert command.label == "Delete Notes"
    wb.execute(command)
    assert sheet.notes == {(8, 3): Note("D9")}
    wb.undo()
    assert sheet.notes == notes


def test_clear_contents_keeps_notes_and_empty_cells_can_have_notes():
    wb, sheet = make({"A1": "x"})
    wb.execute(sheet_ops.set_note(sheet, 0, 0, "a"))
    wb.execute(sheet_ops.set_note(sheet, 3, 3, "on an empty cell"))
    wb.execute(sheet_ops.clear_contents(sheet, R("A1:D4")))
    assert set(sheet.notes) == {(0, 0), (3, 3)}


def test_insert_delete_lines():
    wb, sheet = make({})
    wb.execute(sheet_ops.set_note(sheet, 1, 1, "B2"))
    wb.execute(sheet_ops.set_note(sheet, 3, 0, "A4"))
    wb.execute(InsertLines(sheet, Axis.ROW, 2, 2))
    assert set(sheet.notes) == {(1, 1), (5, 0)}
    wb.execute(DeleteLines(sheet, Axis.COL, 1, 1))
    assert set(sheet.notes) == {(5, 0)}
    wb.undo()
    wb.undo()
    assert set(sheet.notes) == {(1, 1), (3, 0)}


def test_move_cells():
    wb, sheet = make({"A1": "1"})
    wb.execute(sheet_ops.set_note(sheet, 0, 0, "moves"))
    wb.execute(sheet_ops.set_note(sheet, 0, 3, "overwritten"))
    wb.execute(sheet_ops.set_note(sheet, 5, 5, "stays"))
    wb.execute(MoveCells(sheet, R("A1:B1"), sheet, 0, 3))
    assert sheet.notes == {(0, 3): Note("moves"), (5, 5): Note("stays")}
    other = Sheet("Other")
    wb.workbook.sheets.append(other)
    wb.execute(MoveCells(sheet, R("D1"), other, 2, 2))
    assert sheet.notes == {(5, 5): Note("stays")} and other.notes == {(2, 2): Note("moves")}
    wb.undo()
    wb.undo()
    assert sheet.notes[(0, 0)] == Note("moves") and sheet.notes[(0, 3)] == Note("overwritten")
    assert other.notes == {}


def test_native_round_trip(tmp_path):
    wb, sheet = make({})
    wb.execute(sheet_ops.set_note(sheet, 0, 0, "plain"))
    wb.execute(sheet_ops.set_note(sheet, 2, 1, "two\nlines", "Ann"))
    data = native.to_dict(wb.workbook)["sheets"][0]["notes"]
    assert data == {"A1": "plain", "B3": {"text": "two\nlines", "author": "Ann"}}
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].notes == sheet.notes


def test_xlsx_import_and_export(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    ws["A1"] = 1
    ws["A1"].comment = Comment("Ann:\nPlease check", "Ann")
    ws["C3"].comment = Comment("[Threaded comment]\n\nYour version of Excel …", "tc=x")
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    notes = wb.workbook.sheets[0].notes
    assert notes[(0, 0)] == Note("Ann:\nPlease check", "Ann")
    assert (2, 2) in notes
    assert "threaded comments" in report.summary() and "• comments" not in report.summary()
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0].notes
    assert back[(0, 0)] == Note("Ann:\nPlease check", "Ann")


def test_shown_notes_and_search():
    from exqui.core.editing import search, sheet_ops
    from exqui.core.editing.search import SearchOptions

    wb, sheet = make({"A1": "x", "B2": "plain"})
    wb.execute(SetNotes(sheet, {(0, 0): Note("check the price", "me"), (3, 3): Note("lonely")}))
    found = search.find_all(wb.workbook, "price", SearchOptions(all_sheets=False), sheet)
    assert found == [(sheet, 0, 0)]  # in the note, not in the cell
    assert search.find_all(wb.workbook, "lonely", SearchOptions(all_sheets=False), sheet) == [
        (sheet, 3, 3)
    ]
    wb.execute(sheet_ops.toggle_note_visible(sheet, 0, 0))
    assert sheet.notes[(0, 0)].visible
    wb.execute(sheet_ops.set_note(sheet, 0, 0, "check the date"))
    assert sheet.notes[(0, 0)] == Note("check the date", "me", True)  # editing keeps it shown
    assert Note.from_data(sheet.notes[(0, 0)].to_data()) == sheet.notes[(0, 0)]
    assert Note("short").to_data() == "short"
    wb.undo()
    wb.undo()
    assert not sheet.notes[(0, 0)].visible
