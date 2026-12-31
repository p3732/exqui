# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Axis helpers, Content, and which changes recalculate which formulas."""

import pytest
from exqui.core.base.address import MAX_COLS, MAX_ROWS, Axis, Range
from exqui.core.base.values import NAME
from exqui.core.editing import sheet_ops, table_ops
from exqui.core.editing.commands import (
    AddSheet,
    InsertLines,
    RenameName,
    SetCells,
    SetFiltered,
    SetFreeze,
    SetHidden,
    SetMerges,
    SetName,
    SetSizes,
)
from exqui.core.editing.document import Document
from exqui.core.evaluation import engine as calc
from exqui.core.features import filters
from exqui.core.model.filter_state import Criterion
from exqui.core.model.sheet import DEFAULT_STYLE, Content, Sheet
from helpers import make, put, ref_target, val

# ------------------------------------------------------------------ Axis


def test_axis_helpers():
    rng = Range.parse("B3:D7")
    assert Axis("row") is Axis.ROW and Axis.ROW == "row"
    assert (Axis.ROW.limit, Axis.COL.limit) == (MAX_ROWS, MAX_COLS)
    assert Axis.ROW.other is Axis.COL and Axis.COL.other is Axis.ROW
    assert (Axis.ROW.pick(5, 9), Axis.COL.pick(5, 9)) == (5, 9)
    assert (Axis.ROW.place(5, 9, 1), Axis.COL.place(5, 9, 1)) == ((1, 9), (5, 1))
    assert (Axis.ROW.span(rng), Axis.COL.span(rng)) == ((2, 6), (1, 3))
    assert Axis.ROW.with_span(rng, 0, 1) == Range.parse("B1:D2")
    assert Axis.COL.with_span(rng, 0, 1) == Range.parse("A3:B7")
    assert (Axis.ROW.plural, Axis.COL.plural) == ("Rows", "Columns")


# --------------------------------------------------------------- Content


def test_set_cells_accepts_tuples_and_returns_content():
    wb, sheet = make({})
    wb.execute(SetCells(sheet, {(0, 0): ("1", DEFAULT_STYLE), (0, 1): Content("=A1+1")}))
    assert val(sheet, "B1") == 2
    assert sheet.content(0, 0) == Content("1", DEFAULT_STYLE, None)
    inverse = SetCells(sheet, {(0, 0): None}).apply(wb)
    assert inverse.changes[(0, 0)] == Content("1")


def test_content_keeps_fallback_through_undo():
    wb, sheet = make({})
    wb.execute(SetCells(sheet, {(0, 0): Content("=NOSUCHFUNC()", DEFAULT_STYLE, 42.0)}))
    assert val(sheet, "A1") == 42.0
    wb.execute(SetCells(sheet, {(0, 0): None}))
    wb.undo()
    assert sheet.content(0, 0).fallback == 42.0


def test_fallback_is_dropped_when_an_input_changes():
    wb, sheet = make({"A1": "1"})
    wb.execute(SetCells(sheet, {(0, 1): Content("=NOSUCHFUNC(A1)", DEFAULT_STYLE, 42.0)}))
    wb.execute(InsertLines(sheet, Axis.COL, 5, 1))  # everything recalculated: kept
    assert val(sheet, "B1") == 42.0
    wb.execute(SetCells(sheet, {(0, 0): ("2", DEFAULT_STYLE)}))
    assert val(sheet, "B1") == NAME and sheet.content(0, 1).fallback is None


# ------------------------------------------------- recalculation scope


@pytest.fixture
def evaluations(monkeypatch):
    """Records evaluated cells."""
    seen = []
    original = calc.evaluate_cell

    def counting(tree, ctx):
        seen.append((ctx.row, ctx.col))
        return original(tree, ctx)

    monkeypatch.setattr(calc, "evaluate_cell", counting)
    return seen


def _last_change(wb):
    changes = []
    wb.connect("changed", lambda _wb, cs: changes.append(cs))
    return changes


@pytest.mark.parametrize(
    "command",
    [
        lambda s: SetSizes(s, Axis.COL, {0: 150}),
        lambda s: SetHidden(s, Axis.ROW, {3}),
        lambda s: SetFreeze(s, 1, 1),
        lambda s: SetMerges(s, [Range.parse("D1:E2")]),
    ],
)
def test_layout_changes_do_not_recalculate(command, evaluations):
    wb, sheet = make({"A1": "1", "B1": "=A1*2", "C1": "=SUM(A1:B1)"})
    changes = _last_change(wb)
    evaluations.clear()
    wb.execute(command(sheet))
    assert evaluations == []
    assert changes[-1].structure and not changes[-1].cells
    wb.undo()
    assert evaluations == []


def test_table_filters_recalculate_only_subtotals(evaluations):
    wb, sheet = make({"A1": "Qty", "A2": "1", "A3": "2", "B2": "=Table1[Qty]*2"})
    wb.execute(table_ops.create_table(wb.workbook, sheet, Range.parse("A1:A3"))[0])
    put(wb, sheet, {"C1": "=SUBTOTAL(9,Table1[Qty])"})
    evaluations.clear()
    criterion = Criterion(0, "values", ("1",))
    wb.execute(sheet_ops.set_criterion(sheet, filters.area_at(sheet, 0, 0), 0, criterion))
    assert val(sheet, "C1") == 1 and evaluations == [(0, 2)]
    wb.execute(table_ops.set_table_options(sheet, sheet.tables[0], "Sales", True, False))
    assert sheet.raw(1, 1) == "=Sales[Qty]*2" and (1, 1) in evaluations


def test_hidden_rows_recalculate_subtotals(evaluations):
    wb, sheet = make(
        {
            "A1": "1",
            "A2": "2",
            "A3": "4",
            "B1": "=SUBTOTAL(9,A1:A3)",
            "B2": "=SUBTOTAL(109,A1:A3)",
            "B3": "=B2*10",
            "C1": "=SUM(A1:A3)",
        }
    )

    def results():
        return [val(sheet, name) for name in ("B1", "B2", "B3")]

    evaluations.clear()
    changes = _last_change(wb)
    wb.execute(SetHidden(sheet, Axis.ROW, {1}))
    assert results() == [7, 5, 50]
    assert (sheet, 2, 1) in changes[-1].cells
    wb.execute(SetFiltered(sheet, {2}))
    assert results() == [3, 1, 10]
    wb.undo()
    assert results() == [7, 5, 50]
    wb.undo()
    assert results() == [7, 7, 70]
    assert (0, 2) not in evaluations  # SUM counts hidden rows

    evaluations.clear()
    wb.execute(SetHidden(sheet, Axis.COL, {0}))
    assert evaluations == []


def test_hidden_rows_recalculate_only_readers_of_the_sheet(evaluations):
    wb, data = make({"A1": "1", "A2": "2", "B1": "3", "B2": "4"})
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetName("amounts", ref_target("A1:A2", data.name)))
    put(
        wb,
        other,
        {
            "A1": f"=SUBTOTAL(9,{data.name}!A1:A2)",
            "A2": "=SUBTOTAL(9,amounts)",
            "A3": "=SUBTOTAL(9,B1:B2)",
        },
    )
    evaluations.clear()
    wb.execute(SetFiltered(data, {1}))
    assert val(other, "A1") == val(other, "A2") == 1
    assert sorted(evaluations) == [(0, 0), (1, 0)]

    put(wb, other, {"A1": "5"})  # no longer a subtotal
    evaluations.clear()
    wb.execute(SetFiltered(data, set()))
    assert val(other, "A1") == 5 and val(other, "A2") == 3
    assert evaluations == [(1, 0)]


def test_inserting_lines_still_recalculates(evaluations):
    wb, sheet = make({"A1": "1", "B1": "=A1*2"})
    evaluations.clear()
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert evaluations == [(1, 1)]
    assert val(sheet, "B2") == 2


def test_defining_a_name_recalculates_only_its_users(evaluations):
    wb, sheet = make({"A1": "5", "B1": "=rate*2", "C1": "=A1+1"})
    assert val(sheet, "B1") == NAME
    evaluations.clear()
    wb.execute(SetName("rate", ref_target("A1", sheet.name)))
    assert val(sheet, "B1") == 10
    assert evaluations == [(0, 1)]

    # the new dependency on A1 is registered
    wb.execute(SetCells(sheet, {(0, 0): ("7", DEFAULT_STYLE)}))
    assert val(sheet, "B1") == 14

    evaluations.clear()
    wb.undo()  # A1 back to 5
    wb.undo()  # name removed again
    assert val(sheet, "B1") == NAME
    assert (0, 2) not in evaluations[-1:]


def test_redefining_a_name_moves_the_dependency():
    wb, sheet = make({"A1": "5", "A2": "100", "B1": "=rate"})
    wb.execute(SetName("rate", ref_target("A1", sheet.name)))
    wb.execute(SetName("rate", ref_target("A2", sheet.name)))
    assert val(sheet, "B1") == 100
    wb.execute(SetCells(sheet, {(0, 0): ("6", DEFAULT_STYLE), (1, 0): ("200", DEFAULT_STYLE)}))
    assert val(sheet, "B1") == 200


def test_renaming_a_name_updates_users(evaluations):
    wb, sheet = make({"A1": "5", "B1": "=rate*2", "C1": "=tax", "D1": "=A1"})
    wb.execute(SetName("rate", ref_target("A1", sheet.name)))
    evaluations.clear()
    wb.execute(RenameName("rate", "tax"))
    assert sheet.raw(0, 1) == "=tax*2"
    assert val(sheet, "B1") == 10
    assert val(sheet, "C1") == 5  # used the new name before it existed
    assert (0, 3) not in evaluations  # unrelated formula
    wb.execute(SetCells(sheet, {(0, 0): ("6", DEFAULT_STYLE)}))
    assert (val(sheet, "B1"), val(sheet, "C1")) == (12, 6)
    wb.undo()
    wb.undo()
    assert sheet.raw(0, 1) == "=rate*2"
    assert val(sheet, "B1") == 10
    # known limitation: undo renames back by text, so C1 (=tax) becomes =rate, not #NAME?


def test_calculating_a_new_document_can_be_given_up():
    doc, sheet = make({"A1": "=1", "A2": "=A1+1", "A3": "=A2+1", "B1": "5"})
    calls = []
    again = Document(doc.workbook, lambda: calls.append(1))
    assert len(calls) == 3
    put(again, sheet, {"A1": "=2"})
    assert val(sheet, "A3") == 4 and len(calls) == 3  # only while loading
    calls.clear()

    def give_up():
        calls.append(1)
        if len(calls) == 2:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        Document(doc.workbook, give_up)
    assert len(calls) == 2
