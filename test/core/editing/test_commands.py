# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import pytest
from exqui.core.editing.commands import (
    AddSheet,
    Chain,
    HideSheet,
    RemoveSheet,
    RenameSheet,
    SetCells,
    SpliceItems,
    Transaction,
)
from exqui.core.model.sheet import Sheet
from helpers import make, raw

BAD_SPLICE = [(5, 1, [])]  # past the end of an empty list


@pytest.mark.parametrize("wrap", [Transaction, lambda cs: Chain([lambda c=c: c for c in cs])])
def test_failed_step_leaves_no_change(wrap):
    doc, sheet = make({"A1": "1"})
    steps = len(doc.history._undo)
    command = wrap([SetCells(sheet, {(0, 0): ("2",)}), SpliceItems(sheet, "merges", BAD_SPLICE)])
    with pytest.raises(IndexError):
        doc.execute(command)
    assert raw(sheet, "A1") == "1"
    assert len(doc.history._undo) == steps


def test_undo_stack_latest_entry_and_replace():
    doc, sheet = make({})
    history = doc.history
    doc.execute(SetCells(sheet, {(0, 0): ("1",)}))
    sid, inverse = history.latest()
    assert isinstance(inverse, SetCells)
    doc.undo()
    assert history.latest()[0] == sid  # now on the redo stack
    history.replace(sid, SetCells(sheet, {(0, 0): ("2",)}))
    doc.redo()
    assert raw(sheet, "A1") == "2"
    history.replace(-1, inverse)  # unknown: ignored
    history.clear()
    assert history.latest() is None


def test_sheet_commands_keep_the_workbook_valid():
    """Built for an older state, as changes of other copies may be."""
    doc, sheet = make({})
    two = Sheet("Two")
    doc.execute(AddSheet(two, 1))
    for command in (
        AddSheet(Sheet("two"), 2),  # name taken
        RenameSheet(two, "Sheet1"),
        Transaction([HideSheet(sheet), HideSheet(two)]),
        Transaction([RemoveSheet(sheet), RemoveSheet(two)]),
        Transaction([HideSheet(two), RemoveSheet(sheet)]),
    ):
        with pytest.raises(ValueError):
            doc.execute(command)
    assert doc.workbook.sheets == [sheet, two] and not sheet.hidden and not two.hidden


@pytest.mark.parametrize("direction", ["undo", "redo"])
def test_step_that_no_longer_applies_is_dropped(direction):
    doc, _sheet = make({})
    steps = len(doc.history._undo)
    added = Sheet("Two")
    doc.execute(AddSheet(added, 1))
    if direction == "redo":
        doc.undo()
        doc.workbook.insert_sheet(Sheet("Two"), 1)  # as by another copy
    else:
        doc.workbook.remove_sheet(added)
    with pytest.raises(ValueError):
        getattr(doc, direction)()
    assert len(doc.history._undo) == steps and not doc.history.can_redo
