# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet-level operations: rules and the commands they build."""

import pytest
from exqui.core.base.address import Range
from exqui.core.editing import book_ops
from exqui.core.editing.commands import AddSheet, HideSheet, OperationError, SetDrawings
from exqui.core.features import anchoring, chart_series
from exqui.core.model.drawing import Drawing
from exqui.core.model.protection import WorkbookProtection
from exqui.core.model.sheet import Sheet
from helpers import make


def three_sheets():
    wb, first = make({"A1": "1"})
    for name in ("B", "C"):
        wb.execute(AddSheet(Sheet(name), len(wb.workbook.sheets)))
    return wb, first


def names(wb):
    return [s.name for s in wb.sheets]


def test_delete_and_hide_keep_one_visible_sheet():
    wb, first = make({"A1": "1"})
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb.workbook, first)  # the only sheet
    wb.execute(AddSheet(Sheet("B"), 1))
    wb.execute(book_ops.hide_sheet(wb.workbook, wb.workbook.sheets[1]))
    with pytest.raises(OperationError):
        book_ops.hide_sheet(wb.workbook, first)  # the last visible one
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb.workbook, first)
    wb.execute(HideSheet(wb.workbook.sheets[1], False))
    wb.execute(book_ops.delete_sheet(wb.workbook, first))
    assert names(wb.workbook) == ["B"]


def test_structure_protection_blocks_sheet_operations():
    wb, first = three_sheets()
    wb.workbook.protection = WorkbookProtection()
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb.workbook, wb.workbook.sheets[1])
    with pytest.raises(OperationError):
        book_ops.move_sheet_to_tab(wb.workbook, first, 2)


def test_move_to_tab_counts_visible_sheets_only():
    wb, first = three_sheets()
    wb.execute(HideSheet(wb.workbook.sheets[1]))  # B hidden: tabs are Sheet1, C
    wb.execute(book_ops.move_sheet_to_tab(wb.workbook, first, 1))  # behind C
    assert names(wb.workbook) == ["B", "C", "Sheet1"]
    assert book_ops.move_sheet_to_tab(wb.workbook, first, 1) is None  # already there


def test_chart_to_sheet_and_back():
    wb, sheet = make({"A1": "x", "B1": "y", "A2": "a", "B2": "1"})
    chart = chart_series.from_range(sheet, Range.parse("A1:B2"))
    anchor = anchoring.anchored(sheet, 0, 0, 100, 50)
    wb.execute(SetDrawings(sheet, [Drawing(anchor, None, "Chart 1", chart=chart)]))
    command, chart_sheet = book_ops.chart_to_sheet(wb.workbook, sheet, 0)
    wb.execute(command)
    assert names(wb.workbook) == ["Sheet1", "Chart2"] and chart_sheet.chart == chart
    assert sheet.drawings == []
    wb.execute(book_ops.chart_to_worksheet(wb.workbook, chart_sheet, sheet, 3, 2, (100, 50)))
    assert names(wb.workbook) == ["Sheet1"]
    moved = sheet.drawings[0]
    assert moved.chart == chart and (moved.anchor.start.row, moved.anchor.start.col) == (3, 2)
    wb.undo()
    wb.undo()
    assert len(sheet.drawings) == 1 and names(wb.workbook) == ["Sheet1"]  # back where it started


def test_name_problems():
    from exqui.core.editing.commands import SetName
    from exqui.core.model import names

    wb, sheet = make({"A1": "1"})
    wb.execute(SetName("Rate", names.parse_definition("0.19", "Sheet1", 0, 0)))
    rate = wb.workbook.names["rate"]
    assert "cell reference" in book_ops.name_problem(wb.workbook, "A1", None)
    assert book_ops.name_problem(wb.workbook, "RATE", None) == "“Rate” is already a defined name"
    assert (
        book_ops.name_problem(wb.workbook, "RATE", None, editing=rate) is None
    )  # its own spelling
    assert book_ops.name_problem(wb.workbook, "Rate", sheet) is None  # a sheet name may hide it
    from exqui.core.editing import table_ops

    wb.execute(table_ops.create_table(wb.workbook, sheet, Range.parse("A1:A2"))[0])
    assert "table" in book_ops.name_problem(wb.workbook, "table1", None)


def test_edit_name_renames_and_rescopes_as_one_step():
    from exqui.core.editing.commands import SetName
    from exqui.core.model import names

    wb, sheet = make({"A1": "=Rate*2"})
    wb.execute(SetName("Rate", names.parse_definition("0.5", "Sheet1", 0, 0)))
    old = wb.workbook.names["rate"]
    assert book_ops.edit_name(None, old, "Rate", old.target, None, "") is None  # unchanged
    wb.execute(book_ops.edit_name(None, old, "Tax", old.target, sheet, "VAT"))
    assert "rate" not in wb.workbook.names and sheet.names["tax"].comment == "VAT"
    assert sheet.cells[(0, 0)].raw == "=Tax*2" and sheet.value(0, 0) == 1
    wb.undo()
    assert "rate" in wb.workbook.names and sheet.cells[(0, 0)].raw == "=Rate*2"
