# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Commands as data: copies of a document applying each other's commands stay equal."""

import inspect
import json

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import book_ops, commands, sheet_ops, table_ops
from exqui.core.editing.commands import (
    AddSheet,
    Chain,
    Command,
    InsertLines,
    MoveNameScope,
    MoveSheet,
    ReapplyFilters,
    RenameName,
    RenameSheet,
    RenameTable,
    RenameTableColumn,
    SetCells,
    SetConditional,
    SetDrawings,
    SetName,
    SetNotes,
    SetPivots,
    SetSizes,
    SetValidation,
    SetWorkbookProtection,
    Transaction,
    list_splices,
)
from exqui.core.editing.document import Document
from exqui.core.features import filters, pivots
from exqui.core.fileio import native
from exqui.core.model.drawing import Anchor, Drawing, Image, Marker
from exqui.core.model.filter_state import Criterion
from exqui.core.model.format_rule import FormatRule
from exqui.core.model.notes import Note
from exqui.core.model.pivot_table import PivotTable
from exqui.core.model.protection import WorkbookProtection
from exqui.core.model.sheet import Sheet
from exqui.core.model.validation_rule import ValidationRule
from exqui.core.sync import codec
from helpers import make, ref_target

R = Range.parse
DATA = {
    "A1": "Region", "B1": "Sales", "C1": "=SUM(B2:B4)",
    "A2": "North", "B2": "10",
    "A3": "South", "B3": "20",
    "A4": "North", "B4": "5",
    "E1": "Item", "F1": "Price",
    "E2": "Apple", "F2": "1.5",
    "E3": "Pear", "F3": "2",
}  # fmt: skip
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(16))


def via_json(data):
    return json.loads(json.dumps(data))


def copy_of(doc: Document) -> Document:
    return Document(codec.decode_workbook(via_json(codec.encode_workbook(doc.workbook))))


def sent_by(doc: Document) -> list:
    sent: list = []
    doc.connect("applied", lambda doc, command: sent.append(via_json(codec.encode(command))))
    return sent


def deliver(sent: list, doc: Document) -> None:
    for data in sent:
        doc.apply_remote(codec.decode(data, doc.workbook))
    sent.clear()


def state(doc: Document):
    """Stored state with sheet ids, and values."""
    values = {
        (s.id, pos): (type(c.value).__name__, str(c.value))
        for s in doc.workbook.sheets
        for pos, c in s.cells.items()
    }
    return codec.encode_workbook(doc.workbook), values


def _first(doc):
    return doc.workbook.sheets[0]


def _sheet(doc, name):
    return doc.workbook.sheet_by_name(name)


# command builders, run on the current state
STEPS = [
    lambda d: SetCells(_first(d), {(5, 0): ("=C1*2", _first(d).style(0, 0).with_(bold=True))}),
    lambda d: sheet_ops.restyle(_first(d), R("A1:B1"), italic=True),
    lambda d: SetSizes(_first(d), Axis.COL, {1: 150}),
    lambda d: table_ops.create_table(d.workbook, _first(d), R("E1:F3"))[0],
    lambda d: SetCells(_first(d), {(0, 6): ("=SUM(Table1[Price])",)}),
    lambda d: RenameTable("Table1", "Fruit"),
    lambda d: RenameTableColumn("Fruit", "Price", "Cost"),
    lambda d: sheet_ops.set_note(_first(d), 1, 1, "check"),
    lambda d: sheet_ops.set_link(_first(d), 2, 0, "https://example.org"),
    lambda d: SetConditional(
        _first(d), [FormatRule((R("B2:B4"),), "cell", ">", ("15",), (("bold", True),))]
    ),
    lambda d: SetValidation(
        _first(d), [ValidationRule((R("B2:B4"),), "decimal", "between", ("0", "99"))]
    ),
    lambda d: SetName("Tax", ref_target("B2", "Sheet1"), hidden=True, comment="rate"),
    lambda d: RenameName("Tax", "Rate"),
    lambda d: AddSheet(Sheet("Two"), 1),
    lambda d: SetCells(_sheet(d, "Two"), {(0, 0): ("=Sheet1!B2+Rate",)}),
    lambda d: MoveNameScope("Rate", None, _first(d)),
    lambda d: sheet_ops.insert_lines(_first(d), Axis.ROW, R("A3"), False),
    lambda d: sheet_ops.delete_lines(_first(d), Axis.COL, R("D1")),
    lambda d: sheet_ops.move_block(_first(d), R("A5:B5"), _first(d), 9, 0)[0],
    lambda d: sheet_ops.toggle_merge(_first(d), R("H1:I2"))[0],
    lambda d: sheet_ops.toggle_freeze(_first(d), (1, 1)),
    lambda d: sheet_ops.hide_lines(_first(d), Axis.ROW, R("A12"), True),
    lambda d: sheet_ops.toggle_filter(_first(d), R("A1:B5"), (0, 0))[0],
    lambda d: sheet_ops.set_criterion(
        _first(d), filters.area_at(_first(d), 0, 0), 0, Criterion(0, "values", ("North",))
    ),
    lambda d: SetDrawings(
        _first(d), [Drawing(Anchor(Marker(12, 1), None, (40.0, 30.0)), Image(PNG, "png"))]
    ),
    lambda d: book_ops.add_pivot(
        d.workbook,
        _first(d),
        PivotTable(
            "P",
            pivots.make_source("Sheet1", R("A1:B5")),
            (0, 0),
            rows=("Region",),
            values=(("Sales", "sum"),),
        ),
        True,
    )[0],
    lambda d: RenameSheet(_sheet(d, "Two"), "Second"),
    lambda d: MoveSheet(_sheet(d, "Second"), 0),
    lambda d: book_ops.delete_sheet(d.workbook, _sheet(d, "Second")),
    lambda d: sheet_ops.set_cell_protection(
        _first(d), [R("A1:A1048576"), R("B7")], True
    ),  # a Chain
    lambda d: SetWorkbookProtection(WorkbookProtection()),
]


def test_copies_stay_equal_through_steps_undo_and_redo():
    a, _sheet1 = make(DATA)
    b = copy_of(a)
    sent = sent_by(a)
    assert state(b) == state(a)
    for i, step in enumerate(STEPS):
        a.execute(step(a))
        deliver(sent, b)
        assert state(b) == state(a), f"step {i}"
    sheet = _first(a)
    assert [s.name for s in a.workbook.sheets] == ["Sheet1", "Pivot3"]
    assert sheet.rows.filtered and sheet.merges and sheet.drawings and sheet.protection
    assert sheet.cols.locks and sheet.raw(0, 5) == "=SUM(Fruit[Cost])"
    steps = 0
    while a.undo():
        deliver(sent, b)
        assert state(b) == state(a), f"undo {steps}"
        steps += 1
    assert steps == len(STEPS) + 1  # with make()'s cells
    while a.redo():
        deliver(sent, b)
        assert state(b) == state(a)


def test_concurrent_notes_are_kept_and_undo_is_per_note():
    a, sheet = make(DATA)
    b = copy_of(a)
    from_a, from_b = sent_by(a), sent_by(b)
    a.execute(sheet_ops.set_note(sheet, 1, 1, "from a"))
    b.execute(sheet_ops.set_note(_first(b), 2, 2, "from b"))
    deliver(list(from_a), b)
    deliver(list(from_b), a)
    from_a.clear()
    from_b.clear()
    assert state(a) == state(b)
    assert sheet.notes == {(1, 1): Note("from a"), (2, 2): Note("from b")}
    a.undo()  # only a's note
    deliver(from_a, b)
    assert _first(b).notes == {(2, 2): Note("from b")}
    assert state(a) == state(b)


def test_concurrent_rule_edits_are_kept():
    rules = [FormatRule((R(f"A{i}"),), "cell", ">", (str(i),)) for i in (1, 2)]
    a, sheet = make(DATA)
    a.execute(SetConditional(sheet, rules))
    b = copy_of(a)
    from_a, from_b = sent_by(a), sent_by(b)
    edited = FormatRule((R("A1"),), "cell", "<", ("0",))
    added = FormatRule((R("C1"),), "cell", ">", ("3",))
    a.execute(SetConditional(sheet, [edited, rules[1]]))
    b.execute(SetConditional(_first(b), [*_first(b).conditional, added]))
    deliver(list(from_a), b)
    deliver(list(from_b), a)
    assert sheet.conditional == [edited, rules[1], added]
    assert state(a) == state(b)


def test_sheet_attr_lists_change_item_by_item():
    doc, sheet = make({})
    sent = []
    rules = [FormatRule((R(f"A{i}"),), "cell", ">", (str(i),)) for i in range(1, 5)]
    doc.connect("applied", lambda _d, c: sent.append(codec.encode(c)))
    doc.execute(SetConditional(sheet, rules))
    doc.execute(SetConditional(sheet, [rules[0], rules[2], rules[3]]))
    assert sent[-1]["type"] == "SpliceItems" and sent[-1]["splices"] == [[1, 1, []]]
    doc.undo()
    assert sent[-1]["splices"] == [[1, 0, [rules[1].to_dict()]]]
    assert sheet.conditional == rules


@pytest.mark.parametrize(
    "old, new, splices",
    [
        ("abc", "abc", []),
        ("abc", "abxc", [(2, 0, ["x"])]),
        ("abc", "ac", [(1, 1, [])]),
        ("abc", "aXc", [(1, 1, ["X"])]),
        ("abcde", "bce", [(3, 1, []), (0, 1, [])]),
        ("ab", "ba", None),
        ("", "ab", [(0, 0, ["a", "b"])]),
    ],
)
def test_list_splices(old, new, splices):
    got = list_splices(list(old), list(new))
    if splices is not None:
        assert got == [(i, n, list(items)) for i, n, items in splices]
    items = list(old)
    for i, n, inserted in got:
        items[i : i + n] = inserted
    assert items == list(new)


def test_list_splices_with_unhashable_items():
    old, new = [[1], [2], [3]], [[1], [3], [4]]
    items = list(old)
    for i, n, inserted in list_splices(old, new):
        items[i : i + n] = inserted
    assert items == new


def test_added_sheet_is_sent_as_added():
    """A later command of the same step applies once: one pivot, not two."""
    a, _sheet1 = make(DATA)
    b = copy_of(a)
    sent = sent_by(a)
    target = Sheet("P")
    pivot = PivotTable("P", pivots.make_source("Sheet1", R("A1:B4")), (0, 0), rows=("Region",))
    a.execute(Transaction([AddSheet(target, 1), SetPivots(target, [pivot])]))
    deliver(sent, b)
    assert len(_sheet(b, "P").pivots) == 1
    assert _sheet(b, "P").id == target.id
    assert state(a) == state(b)


@pytest.mark.parametrize(
    "command",
    [
        Chain([lambda: None]),
        ReapplyFilters(Sheet("S")),
        AddSheet(Sheet("S"), 0),
        SetNotes(Sheet("S"), {}),
    ],
)
def test_effect_needs_apply(command):
    with pytest.raises(RuntimeError):
        command.effect()


def test_every_command_can_be_sent():
    for _name, cls in inspect.getmembers(commands, inspect.isclass):
        if issubclass(cls, Command) and cls is not Command:
            overrides_effect = cls.effect is not Command.effect
            assert codec.has_codec(cls) or overrides_effect, cls.__name__


@pytest.mark.parametrize(
    "data",
    [
        {"type": "SetCells", "sheet": "nope", "cells": []},
        {"type": "Unknown"},
        {"type": "SetCells"},
        {"type": "SetSheetAttr", "sheet": None, "attr": "cells", "value": 1},
        ["not", "a", "dict"],
    ],
)
def test_bad_data(data):
    doc, _sheet1 = make({})
    with pytest.raises(codec.WireError):
        codec.decode(data, doc.workbook)


def test_workbook_data_keeps_ids():
    doc, sheet = make(DATA)
    doc.execute(AddSheet(Sheet("Two"), 1))
    copy = codec.decode_workbook(via_json(codec.encode_workbook(doc.workbook)))
    assert [s.id for s in copy.sheets] == [s.id for s in doc.workbook.sheets]
    assert copy.sheet_by_id(sheet.id).name == "Sheet1"
    data = codec.encode_workbook(doc.workbook)
    data["sheet_ids"] = [sheet.id, sheet.id]
    with pytest.raises(codec.WireError):
        codec.decode_workbook(data)


def test_sheet_copy_keeps_stored_state():
    doc, sheet = make(DATA)
    for step in STEPS[:12]:
        doc.execute(step(doc))
    copy = sheet.copy()
    assert copy.id == sheet.id and copy is not sheet
    assert native.sheet_to_dict(copy, [], {}, {}) == native.sheet_to_dict(sheet, [], {}, {})
    assert copy.cells[(0, 0)] is not sheet.cells[(0, 0)]
    copy.rows.set_size(3, 99)
    assert sheet.rows.stored_size(3) != 99


def test_undo_of_line_insert_keeps_hidden_names():
    doc, sheet = make({"A5": "1"})
    doc.execute(SetName("Hidden", ref_target("A5", "Sheet1"), hidden=True, comment="note"))
    doc.execute(InsertLines(sheet, Axis.ROW, 1, 2))
    doc.undo()
    defined = doc.workbook.names["hidden"]
    assert defined.hidden and defined.comment == "note"


def test_added_sheet_reuses_sheet_with_same_state():
    doc, _sheet1 = make({})
    sent = sent_by(doc)
    added = Sheet("Two")
    doc.execute(AddSheet(added, 1))
    doc.undo()
    data = sent[0]
    assert codec.decode(data, doc.workbook, {added.id: added}).sheet is added
    added.rows.set_size(0, 99)  # differs from the sent state
    assert codec.decode(data, doc.workbook, {added.id: added}).sheet is not added
    doc.redo()
    with pytest.raises(codec.WireError):  # already in the workbook
        codec.decode(data, doc.workbook, {added.id: added})
