# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Previewed commands: replaced by the next step, one undo step once confirmed."""

import gc
import time
import weakref
from dataclasses import replace

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import book_ops, sheet_ops, table_ops
from exqui.core.editing.commands import (
    AddSheet,
    InsertLines,
    OperationError,
    RemoveSheet,
    SetCells,
    SetDrawings,
    SetPivots,
    SpliceItems,
)
from exqui.core.features import filters, pivots
from exqui.core.model.drawing import Anchor, Drawing, Marker
from exqui.core.model.filter_state import Criterion
from exqui.core.model.pivot_table import PivotTable
from exqui.core.model.sheet import DEFAULT_STYLE, Sheet
from gi.repository import GLib
from helpers import make, put, val


def steps(doc) -> list[str]:
    return [label for _id, label, _inverse in doc.history._undo]


def resize(doc, sheet, size, cells="A1:A2", timeout=None):
    rng = Range.parse(cells)
    return doc.preview.show(
        lambda: sheet_ops.restyle(sheet, rng, "Font Size", font_size=size),
        ("font-size", sheet, rng),
        timeout,
    )


def sizes(sheet):
    return [sheet.style(r, 0).font_size for r in range(2)]


def run_loop(seconds, until=lambda: False):
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    while time.monotonic() < end and not until():
        context.iteration(False)
        time.sleep(0.005)


@pytest.fixture
def styled():
    """A1 and A2 with different font sizes; empty undo history."""
    doc, sheet = make({"A1": "1", "A2": "2", "B1": "=A1*2"})
    doc.execute(sheet_ops.restyle(sheet, Range.parse("A2"), font_size=12))
    doc.history.clear()
    return doc, sheet


@pytest.fixture
def applied(styled):
    commands = []
    styled[0].connect("applied", lambda _doc, command: commands.append(command))
    return commands


@pytest.fixture
def dropped(styled):
    """Whether a preview was still running, per "preview-dropped"."""
    signals = []
    styled[0].connect("preview-dropped", lambda doc: signals.append(doc.history.can_undo))
    return signals


def test_steps_become_one_undo_step(styled, applied):
    doc, sheet = styled
    for size in (12, 13, 14, 14):  # A2 already has 12, both have the second 14
        resize(doc, sheet, size)
        assert sizes(sheet) == [size, size]
    assert steps(doc) == [] and applied == []
    doc.preview.confirm()
    doc.preview.confirm()  # nothing left to confirm
    assert steps(doc) == ["Font Size"] and len(applied) == 1
    doc.undo()
    assert sizes(sheet) == [None, 12]
    doc.redo()
    assert sizes(sheet) == [14, 14]


def test_each_step_changes_the_view_once(styled):
    doc, sheet = styled
    changes = []
    doc.connect("changed", lambda _doc, cs: changes.append(cs.cells))
    resize(doc, sheet, 13)
    resize(doc, sheet, 14)
    assert changes == [{(sheet, 0, 0), (sheet, 1, 0)}] * 2
    doc.preview.confirm()
    assert len(changes) == 2


def test_back_to_the_original_leaves_nothing(styled, applied):
    doc, sheet = styled
    doc.history.mark_saved()
    resize(doc, sheet, 14, "A2")
    assert resize(doc, sheet, 12, "A2") is None
    assert sizes(sheet) == [None, 12] and not doc.history.modified
    doc.preview.confirm()
    assert steps(doc) == [] and applied == []


def test_discard(styled, applied):
    doc, sheet = styled
    doc.preview.show(lambda: SetCells(sheet, {(0, 0): ("5", DEFAULT_STYLE)}), "value")
    assert val(sheet, "B1") == 10
    doc.preview.discard()
    assert val(sheet, "B1") == 2 and steps(doc) == [] and applied == []
    assert not doc.history.can_undo and not doc.history.modified


def test_count_of_updates(styled):
    """For commands adding to the current value."""
    doc, sheet = styled

    def add(direction):
        doc.preview.show(
            lambda: sheet_ops.step_values(
                sheet, Range.parse("A1:A2"), direction * doc.preview.count
            ),
            ("values", direction),
        )
        return val(sheet, "A1"), val(sheet, "A2"), val(sheet, "B1")

    assert [add(1), add(1), add(1)] == [(2, 3, 4), (3, 4, 6), (4, 5, 8)]
    assert [add(-1), add(-1)] == [(3, 4, 6), (2, 3, 4)]
    assert steps(doc) == ["Increase Value"]
    doc.preview.confirm()
    assert add(-1) == (1, 2, 2)  # counts from the start again
    doc.undo()
    doc.undo()
    assert val(sheet, "A1") == 4
    doc.undo()
    assert val(sheet, "A1") == 1 and steps(doc) == []


def test_another_key_confirms(styled):
    doc, sheet = styled
    resize(doc, sheet, 14, "A1")
    resize(doc, sheet, 16, "A2")
    assert sizes(sheet) == [14, 16] and steps(doc) == ["Font Size"]
    doc.undo()  # confirms the second one
    assert sizes(sheet) == [14, 12]


def test_execute_confirms(styled, applied):
    doc, sheet = styled
    resize(doc, sheet, 14)
    doc.execute(SetCells(sheet, {(0, 0): ("5", sheet.style(0, 0))}, "Edit"))
    assert steps(doc)[0] == "Font Size" and applied[0].label == "Font Size"
    resize(doc, sheet, 16)
    doc.preview.discard()
    assert val(sheet, "A1") == 5 and sizes(sheet) == [14, 14]


def test_changes_by_others_keep_the_preview(styled, applied, dropped):
    doc, sheet = styled
    resize(doc, sheet, 14, timeout=60_000)
    changes = []
    doc.connect("changed", lambda _doc, cs: changes.append(cs))
    doc.apply_remote(SetCells(sheet, {(2, 0): ("5", DEFAULT_STYLE)}))
    assert sizes(sheet) == [14, 14] and val(sheet, "A3") == 5 and len(changes) == 1
    assert steps(doc) == applied == dropped == []
    assert doc.history.modified and doc.preview._timer.added
    resize(doc, sheet, 15)
    doc.preview.confirm()
    assert steps(doc) == ["Font Size"] and len(applied) == 1
    doc.undo()
    assert sizes(sheet) == [None, 12] and val(sheet, "A3") == 5


@pytest.mark.parametrize(
    ("change", "content"),
    [
        (lambda s: SetCells(s, {(1, 0): ("5", s.style(1, 0))}), ["1", "5"]),
        (lambda s: sheet_ops.restyle(s, Range.parse("A1"), bold=True), ["1", "2"]),
        (lambda s: InsertLines(s, Axis.ROW, 0, 1), ["", "1"]),
        # empty rows below: moved cells are a conflict even if they look the same
        (lambda s: InsertLines(s, Axis.ROW, 5, 1), ["1", "2"]),
        (lambda s: RemoveSheet(s), ["1", "2"]),
    ],
    ids=["content", "format", "row above", "row below", "sheet"],
)
def test_conflicting_changes_by_others_drop_the_preview(styled, applied, dropped, change, content):
    doc, sheet = styled
    doc.apply_remote(AddSheet(Sheet("Other"), 1))
    command = change(sheet)
    resize(doc, sheet, 14, timeout=60_000)
    doc.apply_remote(command)
    assert [sheet.raw(r, 0) for r in range(2)] == content
    assert 14 not in [sheet.style(r, 0).font_size for r in range(4)]
    assert steps(doc) == applied == [] and dropped == [False]
    assert not doc.history.modified and not doc.preview._timer.added
    doc.preview.confirm()
    assert steps(doc) == []


def test_steps_after_a_conflict_start_from_the_received_value(styled, dropped):
    doc, sheet = styled

    def add():
        doc.preview.show(
            lambda: sheet_ops.step_values(sheet, Range.parse("A1"), doc.preview.count), "values"
        )
        return val(sheet, "A1")

    assert [add(), add()] == [2, 3]
    doc.apply_remote(SetCells(sheet, {(0, 0): ("50", DEFAULT_STYLE)}))
    assert [add(), add()] == [51, 52] and len(dropped) == 1
    doc.undo()
    assert val(sheet, "A1") == 50


def test_changes_undone_and_redone_are_no_conflict(styled, dropped):
    """As sync does with own changes that sort after a received one."""
    doc, sheet = styled
    own = SetCells(sheet, {(0, 0): ("7", DEFAULT_STYLE)})
    inverse = own.apply(doc)
    doc.flush()
    resize(doc, sheet, 14)
    with doc.preview.suspended():
        inverse.apply(doc)
        assert sheet.raw(0, 0) == "1" and sizes(sheet) == [None, 12]
        own.apply(doc)
    assert sheet.raw(0, 0) == "7" and sizes(sheet) == [14, 14] and dropped == []


def test_failing_changes_by_others_keep_the_preview(styled, dropped):
    doc, sheet = styled
    resize(doc, sheet, 14)
    with pytest.raises(IndexError):
        doc.apply_remote(SpliceItems(sheet, "drawings", [(3, 1, [])]))
    assert sizes(sheet) == [14, 14] and dropped == [] and doc.history.can_undo


def test_other_changed_pictures_are_a_conflict(styled, dropped):
    doc, sheet = styled
    first, second = (Drawing(Anchor(Marker(r, 0), None, (9.0, 9.0)), name=str(r)) for r in (3, 6))
    doc.execute(SetDrawings(sheet, [first, second]))
    moved = replace(first, anchor=Anchor(Marker(4, 0), None, (9.0, 9.0)))
    doc.preview.show(lambda: SetDrawings(sheet, [moved, second]), "drawing")
    doc.apply_remote(SetCells(sheet, {(0, 0): ("5", DEFAULT_STYLE)}))
    assert sheet.drawings == [moved, second] and dropped == []
    doc.apply_remote(SetDrawings(sheet, [first, replace(second, name="renamed")]))
    assert [d.name for d in sheet.drawings] == ["3", "renamed"]
    assert sheet.drawings[0] == first and len(dropped) == 1


@pytest.mark.parametrize("table", [True, False])
def test_filters_and_changes_by_others(table):
    doc, sheet = make({"A1": "City", "A2": "Bonn", "A3": "Kiel", "A4": "Bonn", "B2": "=A2"})
    if table:
        doc.execute(table_ops.create_table(doc.workbook, sheet, Range.parse("A1:A4"))[0])
    else:
        doc.execute(sheet_ops.toggle_filter(sheet, Range.parse("A1:A4"), (0, 0))[0])
    doc.history.clear()
    dropped = []
    doc.connect("preview-dropped", dropped.append)

    def show(*cities):
        area = filters.area_at(sheet, 0, 0)
        return sheet_ops.set_criterion(sheet, area, 0, Criterion(0, "values", cities))

    doc.preview.show(lambda: show("Kiel"), "filter")
    doc.preview.show(lambda: show("Bonn"), "filter")
    assert sheet.rows.filtered == {2} and steps(doc) == []
    doc.apply_remote(SetCells(sheet, {(3, 0): ("Kiel", DEFAULT_STYLE)}))
    assert sheet.rows.filtered == {2, 3} and dropped == []  # filtered by the received value
    doc.apply_remote(show("Kiel"))
    assert sheet.rows.filtered == {1} and len(dropped) == 1
    assert steps(doc) == [] and not doc.history.modified


def test_undo_and_redo_confirm(styled, applied):
    doc, sheet = styled
    put(doc, sheet, {"C1": "x"})
    doc.undo()
    resize(doc, sheet, 14)
    assert not doc.redo()  # a new change, even if previewed, ends redoing
    assert val(sheet, "C1") is None and sizes(sheet) == [14, 14]
    resize(doc, sheet, 16)
    assert doc.undo()
    assert sizes(sheet) == [14, 14] and doc.history.can_redo
    # put, its undo, both sizes, the undo of the last
    assert len(applied) == 5


def test_history_state_during_a_preview(styled):
    doc, sheet = styled
    history = doc.history
    put(doc, sheet, {"C1": "x"})
    doc.undo()
    history.mark_saved()
    notified = []
    for name in ("can-undo", "can-redo", "modified"):
        history.connect(f"notify::{name}", lambda _h, spec: notified.append(spec.name))

    def state():
        return history.props.can_undo, history.props.can_redo, history.props.modified

    assert state() == (False, True, False)
    resize(doc, sheet, 14)
    assert state() == (True, False, True)
    assert sorted(notified) == ["can-redo", "can-undo", "modified"]
    doc.preview.discard()
    assert state() == (False, True, False)  # redoing is possible again
    resize(doc, sheet, 14)
    notified.clear()
    doc.preview.confirm()
    assert state() == (True, False, True) and notified == []


def test_failing_build_restores_the_original(styled):
    doc, sheet = styled

    def fail():
        raise OperationError("no")

    resize(doc, sheet, 14)
    changes = []
    doc.connect("changed", lambda _doc, cs: changes.append(cs))
    with pytest.raises(OperationError):
        doc.preview.show(fail, ("font-size", sheet, Range.parse("A1:A2")))
    assert sizes(sheet) == [None, 12] and len(changes) == 1
    assert steps(doc) == [] and not doc.history.modified


def test_timeout_confirms(styled):
    doc, sheet = styled
    for later in (None, 60_000):
        resize(doc, sheet, 13, timeout=10)
        resize(doc, sheet, 14, timeout=later)  # replaces the earlier timeout
        run_loop(0.05)
        assert steps(doc) == [] and sizes(sheet) == [14, 14]
    resize(doc, sheet, 15, timeout=10)
    run_loop(2, lambda: steps(doc))
    assert steps(doc) == ["Font Size"] and not doc.preview._timer.added
    assert sizes(sheet) == [15, 15]


def test_document_is_freed_during_a_preview():
    doc, sheet = make({"A1": "1"})
    resize(doc, sheet, 14, timeout=10)
    preview, freed = doc.preview, weakref.ref(doc)
    gc.disable()
    try:
        del doc
        assert freed() is None
    finally:
        gc.enable()
    run_loop(2, lambda: not preview._timer.added)  # no error without the document
    assert not preview._timer.added and preview._step is None


def test_touches():
    doc, sheet = make({"A1": "1"})
    assert not doc.preview.touches(sheet, [(0, 0)])
    resize(doc, sheet, 14)
    assert doc.preview.touches(sheet, [(5, 5), (1, 0)]) and not doc.preview.touches(sheet, [(2, 0)])
    doc.preview.show(lambda: InsertLines(sheet, Axis.ROW, 0, 1), "insert")
    assert doc.preview.touches(sheet, [(9, 9)])  # cells moved


def test_pivot_refresh_confirms_only_if_it_writes_to_previewed_cells():
    doc, sheet = make({"A1": "Region", "B1": "Sales", "A2": "North", "B2": "10"})
    source = pivots.make_source(sheet.name, Range.parse("A1:B2"))
    pivot = PivotTable("P", source, (0, 3), rows=("Region",), values=(("Sales", "sum"),))
    doc.execute(SetPivots(sheet, [pivot]))
    book_ops.refresh_pivots(doc)
    doc.history.clear()

    for sales in ("20", "30"):
        change = SetCells(sheet, {(1, 1): (sales, DEFAULT_STYLE)}, "Edit")
        doc.preview.show(lambda change=change: change, "value")
        book_ops.refresh_pivots(doc)
        assert val(sheet, "E2") == int(sales)
    assert steps(doc) == []
    doc.undo()
    book_ops.refresh_pivots(doc)
    assert val(sheet, "B2") == val(sheet, "E2") == 10 and steps(doc) == []

    put(doc, sheet, {"B2": "40"})
    resize(doc, sheet, 14, "E2")
    book_ops.refresh_pivots(doc)
    assert steps(doc)[-1] == "Font Size"
    resize(doc, sheet, 16, "E2")
    doc.preview.discard()
    assert val(sheet, "E2") == 40  # not the value before the refresh
