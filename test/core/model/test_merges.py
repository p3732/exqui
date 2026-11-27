# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from exqui.core.base.address import Axis, Range
from exqui.core.editing.commands import (
    AddSheet,
    DeleteLines,
    InsertLines,
    MoveCells,
    SetMerges,
)
from exqui.core.model import merges
from exqui.core.model.sheet import Sheet
from helpers import make, raw, reload_native

R = Range.parse


def test_expand_to_merges():
    ms = [R("B2:C3"), R("E1:E5")]
    assert merges.expand(R("A1"), ms) == R("A1")
    assert merges.expand(R("C3"), ms) == R("B2:C3")
    assert merges.expand(R("A1:B2"), ms) == R("A1:C3")
    # growing into one merge can reach another
    assert merges.expand(R("C3:E3"), ms) == R("B1:E5")


def test_insert_and_delete_lines():
    ms = [R("B2:C3")]
    assert merges.insert_lines(ms, Axis.ROW, 0, 2) == [R("B4:C5")]  # above: moves
    assert merges.insert_lines(ms, Axis.ROW, 2, 1) == [R("B2:C4")]  # inside: grows
    assert merges.insert_lines(ms, Axis.ROW, 3, 1) == [R("B2:C3")]  # below: unchanged
    assert merges.insert_lines(ms, Axis.COL, 1, 1) == [R("C2:D3")]
    assert merges.delete_lines(ms, Axis.ROW, 0, 1) == [R("B1:C2")]
    assert merges.delete_lines(ms, Axis.ROW, 1, 1) == [R("B2:C2")]  # top row of the merge
    assert merges.delete_lines(ms, Axis.ROW, 0, 2) == [R("B1:C1")]
    assert merges.delete_lines(ms, Axis.ROW, 1, 2) == []  # completely deleted
    assert merges.delete_lines([R("B2:B3")], Axis.ROW, 2, 1) == []  # becomes one cell
    assert merges.delete_lines(ms, Axis.COL, 2, 5) == [R("B2:B3")]


def test_cleaned():
    assert merges.cleaned([R("A1"), R("A1:B2"), R("B2:C3"), R("D1:D2")]) == [R("A1:B2"), R("D1:D2")]


def test_merges_follow_row_insert_and_undo():
    wb, sheet = make({"B2": "x"})
    wb.execute(SetMerges(sheet, [R("B2:C3")]))
    assert (
        sheet.merge_at(2, 2) == R("B2:C3") and sheet.is_covered(2, 2) and not sheet.is_covered(1, 1)
    )
    wb.execute(InsertLines(sheet, "row", 0, 1))
    assert sheet.merges == [R("B3:C4")] and raw(sheet, "B3") == "x"
    wb.execute(DeleteLines(sheet, "col", 1, 1))
    assert sheet.merges == [R("B3:B4")]
    wb.undo()
    assert sheet.merges == [R("B3:C4")]
    wb.undo()
    assert sheet.merges == [R("B2:C3")]
    wb.redo()
    wb.redo()
    assert sheet.merges == [R("B3:B4")]
    wb.undo()
    wb.undo()
    wb.undo()
    assert sheet.merges == []


def test_merges_move_with_cut_and_paste():
    wb, sheet = make({"A1": "1"})
    wb.execute(SetMerges(sheet, [R("A1:B1"), R("E5:F5"), R("A3:A4")]))
    # A1:B2 moves to E5: A1:B1 moves along, E5:F5 is overwritten, A3:A4 stays
    wb.execute(MoveCells(sheet, R("A1:B2"), sheet, 4, 4))
    assert sorted(map(str, sheet.merges)) == ["A3:A4", "E5:F5"] and raw(sheet, "E5") == "1"
    assert sheet.merge_at(4, 4) == R("E5:F5")
    wb.undo()
    assert sorted(map(str, sheet.merges)) == ["A1:B1", "A3:A4", "E5:F5"] and raw(sheet, "A1") == "1"
    # moving to another sheet takes the merge along
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(MoveCells(sheet, R("A1:B1"), other, 1, 1))
    assert other.merges == [R("B2:C2")] and R("A1:B1") not in sheet.merges
    wb.undo()
    assert other.merges == [] and R("A1:B1") in sheet.merges


def test_native_roundtrip(tmp_path):
    wb, sheet = make({"A1": "x"})
    wb.execute(SetMerges(sheet, [R("A1:C2")]))
    wb2 = reload_native(wb.workbook, tmp_path)
    assert wb2.workbook.sheets[0].merges == [R("A1:C2")]
