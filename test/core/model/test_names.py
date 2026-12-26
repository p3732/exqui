# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Defined names: relative names under row/column changes, scope moves, hidden, comments."""

import pytest
from exqui.core.base.address import Axis
from exqui.core.editing.commands import AddSheet, InsertLines, SetCells, SetName
from exqui.core.model import names
from exqui.core.model.names import parse_definition
from exqui.core.model.sheet import DEFAULT_STYLE, Sheet
from helpers import make, open_native, open_xlsx


def parse_target(text, sheet):
    return parse_definition("=" + text, sheet)


def test_relative_names_keep_offsets_absolute_parts_follow():
    from exqui.core.editing.commands import DeleteLines

    wb, sheet = make({"A1": "1", "B1": "2", "C5": "x"})
    wb.execute(SetName("Left", parse_target("Sheet1!A1", "Sheet1")))  # all relative
    wb.execute(SetName("ColA", parse_target("Sheet1!$A1", "Sheet1")))  # column absolute
    wb.execute(InsertLines(sheet, Axis.COL, 0, 1))
    assert names.definition_text(wb.workbook.names["left"]) == "=Sheet1!A1"
    assert names.definition_text(wb.workbook.names["cola"]) == "=Sheet1!$B1"
    wb.execute(DeleteLines(sheet, Axis.COL, 0, 1))
    assert names.definition_text(wb.workbook.names["cola"]) == "=Sheet1!$A1"
    # deleting row 1 (where the relative row offset is stored) keeps the name
    wb.execute(DeleteLines(sheet, Axis.ROW, 0, 1))
    assert names.definition_text(wb.workbook.names["cola"]) == "=Sheet1!$A1"
    # deleting the absolute column itself breaks it
    wb.execute(DeleteLines(sheet, Axis.COL, 0, 1))
    assert names.definition_text(wb.workbook.names["cola"]) == "=#REF!"
    wb.undo()
    assert names.definition_text(wb.workbook.names["cola"]) == "=Sheet1!$A1"


def test_mixed_names_and_moves():
    from exqui.core.base.address import Range
    from exqui.core.editing.commands import MoveCells

    wb, sheet = make({"A1": "1"})
    wb.execute(SetName("RowFive", parse_target("Sheet1!A$5", "Sheet1")))
    wb.execute(SetName("Box", parse_target("Sheet1!$B$2:B4", "Sheet1")))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    assert names.definition_text(wb.workbook.names["rowfive"]) == "=Sheet1!A$7"
    assert names.definition_text(wb.workbook.names["box"]) == "=Sheet1!$B$4:B4"
    wb.execute(MoveCells(sheet, Range.parse("A1"), sheet, 9, 9))  # unrelated move
    assert names.definition_text(wb.workbook.names["rowfive"]) == "=Sheet1!A$7"


def test_moving_a_name_to_another_scope_rewrites_formulas():
    from exqui.core.editing.commands import AddSheet, MoveNameScope

    wb, sheet = make({"A1": "5"})
    other = Sheet("Two")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetName("Rate", parse_target("Sheet1!$A$1", "Sheet1")))
    wb.execute(SetCells(sheet, {(1, 0): ("=Rate*2", DEFAULT_STYLE)}))
    wb.execute(SetCells(other, {(0, 0): ("=Rate+1", DEFAULT_STYLE)}))
    wb.execute(MoveNameScope("Rate", None, sheet))
    assert sheet.raw(1, 0) == "=Rate*2" and other.raw(0, 0) == "=Sheet1!Rate+1"
    assert other.value(0, 0) == 6 and "rate" in sheet.names and "rate" not in wb.workbook.names
    wb.execute(MoveNameScope("Rate", sheet, other))
    assert sheet.raw(1, 0) == "=Two!Rate*2" and other.raw(0, 0) == "=Rate+1"
    assert sheet.value(1, 0) == 10
    wb.undo()
    wb.undo()
    assert other.raw(0, 0) == "=Rate+1" and "rate" in wb.workbook.names and sheet.value(1, 0) == 10


def test_hidden_names_and_comments_are_kept(tmp_path):
    from exqui.core.fileio import native, xlsx_io

    wb, sheet = make({"A1": "5"})
    wb.execute(
        SetName(
            "Secret",
            parse_target("Sheet1!$A$1", "Sheet1"),
            hidden=True,
            comment='Base "rate" & more',
        )
    )
    wb.execute(SetName("Local", parse_target("Sheet1!$A$1", "Sheet1"), scope=sheet, comment="here"))
    for save, load in ((native.save, open_native), (xlsx_io.save, lambda p: open_xlsx(p)[0])):
        path = tmp_path / ("book" + (".exqui" if save is native.save else ".xlsx"))
        save(wb.workbook, str(path))
        back = load(str(path)).workbook
        secret = back.names["secret"]
        assert (secret.hidden, secret.comment) == (True, 'Base "rate" & more'), save
        assert back.sheets[0].names["local"].comment == "here"


def test_parse_ranges():
    doc, sheet = make({"A1": "1"})
    doc.execute(AddSheet(Sheet("Other"), 1))
    for name, target in (
        ("Prices", "Sheet1!$B$2:$C$3"),
        ("Total", "Sheet1!$E$5"),
        ("Elsewhere", "Other!$A$1"),
        ("Relative", "Sheet1!A1"),
        ("Constant", "5"),
    ):
        doc.execute(SetName(name, parse_target(target, "Sheet1")))

    def parse(text):
        return names.ranges_text(names.parse_ranges(doc.workbook, sheet, text))

    assert parse("b2:c3; $E$5, ") == "B2:C3, E5"
    assert parse("prices, D7;Total") == "B2:C3, D7, E5"
    invalid = ("", " , ", "B2:", "B2 C3", "A1:B2:C3")
    for text in (*invalid, "Unknown", "Elsewhere", "Relative", "Constant"):
        with pytest.raises(ValueError):
            parse(text)
