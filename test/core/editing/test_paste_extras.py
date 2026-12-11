# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Copy + paste carries merges, notes, links and data validation; autofill skips notes."""

from exqui.core.base.address import Range
from exqui.core.editing import sheet_ops
from exqui.core.editing.clipboard import copy_block
from exqui.core.editing.commands import SetLinks, SetMerges, SetNotes, SetValidation
from exqui.core.model.hyperlink import Hyperlink
from exqui.core.model.notes import Note
from exqui.core.model.validation_rule import ValidationRule
from helpers import make, raw

R = Range.parse


def decorated():
    wb, sheet = make({"A1": "a", "B1": "b", "A2": "1", "B2": "2"})
    wb.execute(SetMerges(sheet, [R("A1:B1")]))
    wb.execute(SetNotes(sheet, {(1, 0): Note("check", "me")}))
    wb.execute(SetLinks(sheet, {(1, 1): Hyperlink("https://example.org")}))
    # custom rule with a relative reference: "the cell left of me is positive"
    wb.execute(SetValidation(sheet, [ValidationRule((R("B2:B2"),), "custom", values=("A2>0",))]))
    return wb, sheet


def test_paste_carries_merges_notes_links_validation():
    wb, sheet = decorated()
    block = copy_block(sheet, R("A1:B2"))
    # D5 already has a note and a merge that the paste replaces
    wb.execute(SetNotes(sheet, {**sheet.notes, (5, 4): Note("old")}))
    wb.execute(SetMerges(sheet, [*sheet.merges, R("D6:E6")]))
    command, pasted = sheet_ops.paste_block(sheet, 4, 3, block)
    wb.execute(command)
    assert pasted == R("D5:E6") and raw(sheet, "D6") == "1"
    assert sheet.merges == [R("A1:B1"), R("D5:E5")]  # D6:E6 was replaced
    assert sheet.notes == {(1, 0): Note("check", "me"), (5, 3): Note("check", "me")}
    assert sheet.links[(5, 4)] == Hyperlink("https://example.org")
    pasted_rule = sheet.validation[-1]
    assert pasted_rule.ranges == (R("E6:E6"),) and pasted_rule.values == ("D6>0",)
    assert len(sheet.validation) == 2  # the original stays
    wb.undo()
    assert sheet.merges == [R("A1:B1"), R("D6:E6")] and (5, 4) in sheet.notes


def test_autofill_repeats_them_but_notes():
    wb, sheet = decorated()
    command = sheet_ops.autofill(sheet, R("A1:B2"), R("A1:B7"))
    wb.execute(command)
    # copies of the 2-row source at rows 3–4 and 5–6; row 7 gets the first row's merge only partly
    assert sheet.merges == [R("A1:B1"), R("A3:B3"), R("A5:B5"), R("A7:B7")]
    assert set(sheet.notes) == {(1, 0)}  # notes stay where they are
    assert set(sheet.links) == {(1, 1), (3, 1), (5, 1)}
    rules = {(r.ranges, r.values) for r in sheet.validation}
    assert ((R("B4:B4"),), ("A4>0",)) in rules and ((R("B6:B6"),), ("A6>0",)) in rules
    wb.undo()
    assert sheet.merges == [R("A1:B1")] and set(sheet.notes) == {(1, 0)}


def test_fill_tiles_backwards_and_clipped():
    tiles = sheet_ops.fill_tiles(R("A5:A6"), R("A2:A9"))
    assert [(d, area) for d, _c, area in tiles] == [
        (2, R("A7:A8")), (4, R("A9:A9")), (-2, R("A3:A4")), (-4, R("A2:A2")),
    ]  # fmt: skip


def test_invalid_cells():
    from exqui.core.editing.commands import SetCells
    from exqui.core.features import validation
    from exqui.core.model.sheet import DEFAULT_STYLE

    wb, sheet = make({"A1": "5", "A2": "50", "A3": "", "A4": "x", "B1": "50"})
    rule = ValidationRule((R("A1:A4"),), "whole", "between", ("1", "10"))
    wb.execute(SetValidation(sheet, [rule]))
    assert validation.invalid_cells(wb.workbook, sheet) == [
        (1, 0),
        (3, 0),
    ]  # 50 and text; blanks do not count
    assert validation.invalid_cells(wb.workbook, sheet, R("A1:A2")) == [(1, 0)]
    wb.execute(SetCells(sheet, {(1, 0): ("7", DEFAULT_STYLE)}))
    assert validation.invalid_cells(wb.workbook, sheet) == [(3, 0)]
