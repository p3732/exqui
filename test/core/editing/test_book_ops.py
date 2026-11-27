"""Sheet-level operations (core.book_ops): rules and the commands they build."""

import pytest
from exqui.core.editing import book_ops
from exqui.core.editing.commands import AddSheet, HideSheet, OperationError, SetDrawings
from exqui.core.features import charts, drawings
from exqui.core.features.drawings import Drawing
from exqui.core.features.protection import WorkbookProtection
from exqui.core.model.address import Range
from exqui.core.model.sheet import Sheet
from helpers import make


def three_sheets():
    wb, first = make({"A1": "1"})
    for name in ("B", "C"):
        wb.execute(AddSheet(Sheet(name), len(wb.sheets)))
    return wb, first


def names(wb):
    return [s.name for s in wb.sheets]


def test_delete_and_hide_keep_one_visible_sheet():
    wb, first = make({"A1": "1"})
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb, first)  # the only sheet
    wb.execute(AddSheet(Sheet("B"), 1))
    wb.execute(book_ops.hide_sheet(wb, wb.sheets[1]))
    with pytest.raises(OperationError):
        book_ops.hide_sheet(wb, first)  # the last visible one
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb, first)
    wb.execute(HideSheet(wb.sheets[1], False))
    wb.execute(book_ops.delete_sheet(wb, first))
    assert names(wb) == ["B"]


def test_structure_protection_blocks_sheet_operations():
    wb, first = three_sheets()
    wb.protection = WorkbookProtection()
    with pytest.raises(OperationError):
        book_ops.delete_sheet(wb, wb.sheets[1])
    with pytest.raises(OperationError):
        book_ops.move_sheet_to_tab(wb, first, 2)


def test_move_to_tab_counts_visible_sheets_only():
    wb, first = three_sheets()
    wb.execute(HideSheet(wb.sheets[1]))  # B hidden: tabs are Sheet1, C
    wb.execute(book_ops.move_sheet_to_tab(wb, first, 1))  # behind C
    assert names(wb) == ["B", "C", "Sheet1"]
    assert book_ops.move_sheet_to_tab(wb, first, 1) is None  # already there


def test_chart_to_sheet_and_back():
    wb, sheet = make({"A1": "x", "B1": "y", "A2": "a", "B2": "1"})
    chart = charts.from_range(sheet, Range.parse("A1:B2"))
    anchor = drawings.anchored(sheet, 0, 0, 100, 50)
    wb.execute(SetDrawings(sheet, [Drawing(anchor, None, "Chart 1", chart=chart)]))
    command, chart_sheet = book_ops.chart_to_sheet(wb, sheet, 0)
    wb.execute(command)
    assert names(wb) == ["Sheet1", "Chart2"] and chart_sheet.chart == chart
    assert sheet.drawings == []
    wb.execute(book_ops.chart_to_worksheet(wb, chart_sheet, sheet, 3, 2, (100, 50)))
    assert names(wb) == ["Sheet1"]
    moved = sheet.drawings[0]
    assert moved.chart == chart and (moved.anchor.start.row, moved.anchor.start.col) == (3, 2)
    wb.undo()
    wb.undo()
    assert len(sheet.drawings) == 1 and names(wb) == ["Sheet1"]  # back where it started


def test_name_problems():
    from exqui.core.editing.commands import SetName
    from exqui.core.features import names

    wb, sheet = make({"A1": "1"})
    wb.execute(SetName("Rate", names.parse_definition("0.19", "Sheet1", 0, 0)))
    rate = wb.names["rate"]
    assert book_ops.name_problem(wb, "A1", None) == "invalid"
    assert book_ops.name_problem(wb, "RATE", None) == "taken"
    assert book_ops.name_problem(wb, "RATE", None, editing=rate) is None  # its own spelling
    assert book_ops.name_problem(wb, "Rate", sheet) is None  # a sheet name may hide it


def test_edit_name_renames_and_rescopes_as_one_step():
    from exqui.core.editing.commands import SetName
    from exqui.core.features import names

    wb, sheet = make({"A1": "=Rate*2"})
    wb.execute(SetName("Rate", names.parse_definition("0.5", "Sheet1", 0, 0)))
    old = wb.names["rate"]
    assert book_ops.edit_name(None, old, "Rate", old.target, None, "") is None  # unchanged
    wb.execute(book_ops.edit_name(None, old, "Tax", old.target, sheet, "VAT"))
    assert "rate" not in wb.names and sheet.names["tax"].comment == "VAT"
    assert sheet.cells[(0, 0)].raw == "=Tax*2" and sheet.value(0, 0) == 1
    wb.undo()
    assert "rate" in wb.names and sheet.cells[(0, 0)].raw == "=Rate*2"
