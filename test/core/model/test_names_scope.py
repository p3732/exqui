# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet-scoped names, named constants/formulas and relative names."""

from exqui.core.base.address import Axis
from exqui.core.base.values import CellError
from exqui.core.editing.commands import (
    AddSheet,
    InsertLines,
    RemoveSheet,
    RenameName,
    RenameSheet,
    SetName,
)
from exqui.core.model import names
from exqui.core.model.sheet import Sheet
from helpers import make, open_native, put, raw, reload_xlsx, val


def define(wb, name, text, scope=None, sheet_name="Sheet1", row=0, col=0):
    wb.execute(SetName(name, names.parse_definition(text, sheet_name, row, col), scope=scope))


def two_sheets():
    wb, s1 = make({"A1": "10"})
    s2 = Sheet("Sheet2")
    wb.execute(AddSheet(s2, 1))
    return wb, s1, s2


def test_constants_and_formulas():
    wb, sheet = make({"A1": "10", "A2": "20"})
    define(wb, "Rate", "0.5")
    define(wb, "Total", "=SUM($A$1:$A$2)")
    define(wb, "Twice", "=Total*2")  # names using names
    put(wb, sheet, {"B1": "=Rate*A1", "B2": "=Twice"})
    assert val(sheet, "B1") == 5 and val(sheet, "B2") == 60
    put(wb, sheet, {"A2": "30"})
    assert val(sheet, "B2") == 80  # dependencies through two names
    define(wb, "Rate", "0.1")
    assert val(sheet, "B1") == 1
    define(wb, "Loop", "=Loop+1")
    put(wb, sheet, {"B3": "=Loop"})
    assert val(sheet, "B3") == CellError("#CIRC!")


def test_local_names_hide_workbook_names():
    wb, s1, s2 = two_sheets()
    define(wb, "Rate", "2")
    define(wb, "Rate", "3", scope=s2)
    put(wb, s1, {"B1": "=Rate", "B2": "=Sheet2!Rate"})
    put(wb, s2, {"B1": "=Rate", "B2": "=Sheet1!Rate"})
    assert val(s1, "B1") == 2 and val(s1, "B2") == 3
    assert val(s2, "B1") == 3 and val(s2, "B2") == 2  # Sheet1 has none: the workbook's
    define(wb, "Rate", "4", scope=s1)  # a new local name recalculates its users
    assert val(s1, "B1") == 4 and val(s2, "B2") == 4
    wb.undo()
    assert val(s1, "B1") == 2


def test_relative_names_move_with_the_cell():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "3"})
    # defined while B2 is active: "the cell left of me"
    define(wb, "Left", "=A2", row=1, col=1)
    assert wb.workbook.names["left"].ref_text() == "Sheet1!XFD1"  # stored relative to A1, wrapped
    put(wb, sheet, {"B1": "=Left*10", "B3": "=Left*10"})
    assert val(sheet, "B1") == 10 and val(sheet, "B3") == 30
    put(wb, sheet, {"A3": "7"})
    assert val(sheet, "B3") == 70  # dependency at the cell's own offset
    assert names.definition_text(wb.workbook.names["left"], 4, 2) == "=Sheet1!B5"


def test_rename_respects_scopes():
    wb, s1, s2 = two_sheets()
    define(wb, "Rate", "2")
    define(wb, "Rate", "3", scope=s2)
    put(wb, s1, {"B1": "=Rate"})
    put(wb, s2, {"B1": "=Rate", "B2": "=Sheet1!Rate"})
    wb.execute(RenameName("Rate", "Tax"))  # the workbook's
    assert raw(s1, "B1") == "=Tax" and raw(s2, "B1") == "=Rate"  # hidden on Sheet2
    wb.execute(RenameName("Rate", "Local", scope=s2))
    assert raw(s2, "B1") == "=Local" and val(s2, "B1") == 3
    wb.undo()
    wb.undo()
    assert raw(s1, "B1") == "=Rate" and val(s1, "B1") == 2


def test_sheet_rename_and_removal():
    wb, s1, s2 = two_sheets()
    define(wb, "Rate", "3", scope=s2)
    put(wb, s1, {"B1": "=Sheet2!Rate"})
    wb.execute(RenameSheet(s2, "Other"))
    assert raw(s1, "B1") == "=Other!Rate" and val(s1, "B1") == 3
    wb.execute(RemoveSheet(s2))
    assert val(s1, "B1") == CellError("#NAME?")
    wb.undo()
    assert s2.names["rate"].ref_text() == "3" and val(s1, "B1") == 3


def test_structure_changes():
    wb, sheet = make({"A1": "1", "A2": "2"})
    define(wb, "Fixed", "=$A$2")
    define(wb, "Above", "=A1", row=1)  # the cell above
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert wb.workbook.names["fixed"].ref_text() == "Sheet1!$A$3"
    assert wb.workbook.names["above"].ref_text() == "Sheet1!A1048576"  # relative names stay
    wb.undo()
    assert wb.workbook.names["fixed"].ref_text() == "Sheet1!$A$2"


def test_file_round_trips(tmp_path):
    from exqui.core.fileio import native

    wb, s1, s2 = two_sheets()
    define(wb, "Rate", "0.5")
    define(wb, "Rate", "3", scope=s2)
    define(wb, "Left", "=A2", row=1, col=1)
    define(wb, "Total", "=SUM(Sheet1!$A:$A)", scope=s1)
    put(wb, s1, {"B1": "=Left*Rate", "C1": "=Total"})
    put(wb, s2, {"A1": "=Rate"})
    native.save(wb.workbook, str(tmp_path / "n.exqui"))
    for back in (
        open_native(str(tmp_path / "n.exqui")).workbook,
        reload_xlsx(wb.workbook, tmp_path)[0].workbook,
    ):
        b1, b2 = back.sheets
        assert back.names["rate"].ref_text() == "0.5"
        assert b2.names["rate"].ref_text() == "3" and "rate" not in b1.names
        assert back.names["left"].ref_text() == "Sheet1!XFD1"
        assert b1.names["total"].ref_text() == "SUM(Sheet1!$A:$A)"
        assert b1.value(0, 1) == 5 and b1.value(0, 2) == 10 and b2.value(0, 0) == 3


def test_name_referring_to_name_tracks_dependencies():
    """Users depend on the cells at the end of the name chain."""
    wb, sheet = make({"B1": "2"})
    define(wb, "base", "=Sheet1!$B$1")
    define(wb, "double", "=base*2")
    put(wb, sheet, {"C1": "=double"})
    assert val(sheet, "C1") == 4
    put(wb, sheet, {"B1": "5"})
    assert val(sheet, "C1") == 10


def test_parse_qualified_and_name_for_range():
    from exqui.core.base.address import Range

    wb, sheet = make({"A1": "1"})
    wb.execute(AddSheet(Sheet("My Sheet"), 1))
    other = wb.workbook.sheets[1]
    assert names.parse_qualified(wb.workbook, "'My Sheet'!Total") == (other, "Total")
    assert names.parse_qualified(wb.workbook, "Nope!Total") is None
    assert names.parse_qualified(wb.workbook, "Sheet1!A1") is None  # a cell, not a name
    define(wb, "Block", "$A$1:$B$2")
    define(wb, "Block", "$C$3", scope=sheet)  # the local name hides the workbook one
    assert names.name_for_range(wb.workbook, sheet, Range.parse("C3"), 0, 0) == "Block"
    assert names.name_for_range(wb.workbook, sheet, Range.parse("A1:B2"), 0, 0) is None
    define(wb, "Left", "A1", row=0, col=1)  # relative: not a fixed range
    assert names.name_for_range(wb.workbook, sheet, Range.parse("A1"), 0, 1) is None
