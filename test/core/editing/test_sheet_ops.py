# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""GTK-free selection operations."""

from dataclasses import replace

import pytest
from exqui.core.base.address import MAX_COLS, MAX_ROWS, Axis, Range
from exqui.core.editing import navigation, sheet_ops
from exqui.core.editing.clipboard import copy_block
from exqui.core.editing.commands import SetCells, SetMerges
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.text import formatting
from exqui.core.text.localization import NumberLocale
from helpers import make, raw, val

R = Range.parse
DE = NumberLocale(",", ".", "dmy", ".")


def test_restyle_and_clear_style():
    wb, sheet = make({"A1": "1", "B1": "x"})
    wb.execute(sheet_ops.restyle(sheet, R("A1:C1"), bold=True))
    assert all(sheet.style(0, c).bold for c in range(3))
    assert sheet_ops.restyle(sheet, R("A1:C1"), bold=True) is None  # nothing changes
    wb.execute(sheet_ops.clear_style(sheet, R("A1:C1")))
    assert not sheet.style(0, 0).bold and raw(sheet, "A1") == "1"


def test_style_range_clips_huge_selections():
    _wb, sheet = make({"B3": "x"})
    assert sheet_ops.style_range(sheet, R("A1:B2")) == R("A1:B2")
    whole = Range(0, 0, MAX_ROWS - 1, 1)
    assert sheet_ops.style_range(sheet, whole) == R("A1:B3")


def test_clear_contents_keeps_style():
    wb, sheet = make({"A1": "1"})
    wb.execute(sheet_ops.restyle(sheet, R("A1"), italic=True))
    wb.execute(sheet_ops.clear_contents(sheet, R("A1:B2")))
    assert raw(sheet, "A1") == "" and sheet.style(0, 0).italic
    assert sheet_ops.clear_contents(sheet, R("A1:B2")) is None


def test_operations_on_several_ranges():
    """A multiple selection: one command over all ranges, overlaps counted once."""
    wb, sheet = make({"A1": "1", "B2": "x", "D4": "2", "E5": "3"})
    ranges = [R("A1:B2"), R("B2:B3"), R("D4")]
    wb.execute(sheet_ops.restyle(sheet, ranges, bold=True))
    assert all(sheet.style(*rc).bold for rc in ((0, 0), (1, 1), (2, 1), (3, 3)))
    assert not sheet.style(4, 4).bold
    wb.undo()  # one step
    assert not any(sheet.style(*rc).bold for rc in ((0, 0), (2, 1), (3, 3)))
    wb.execute(sheet_ops.step_values(sheet, ranges, 1))
    assert val(sheet, "A1") == 2 and val(sheet, "D4") == 3 and val(sheet, "E5") == 3
    wb.execute(sheet_ops.clear_contents(sheet, ranges))
    assert raw(sheet, "A1") == raw(sheet, "B2") == raw(sheet, "D4") == "" and val(sheet, "E5") == 3
    wb.undo()
    assert raw(sheet, "B2") == "x" and val(sheet, "D4") == 3


def test_borders_on_several_ranges():
    wb, sheet = make({})
    wb.execute(sheet_ops.apply_borders(sheet, [R("A1:B2"), R("D4")], "outside", "thin"))
    assert sheet.style(0, 0).border_top and sheet.style(1, 1).border_bottom
    assert sheet.style(3, 3).border_left and sheet.style(3, 3).border_right
    assert not sheet.style(0, 0).border_bottom  # each range gets its own outline
    # applied again: removed from all
    wb.execute(sheet_ops.apply_borders(sheet, [R("A1:B2"), R("D4")], "outside", "thin"))
    assert not sheet.style(0, 0).border_top and not sheet.style(3, 3).border_left


def test_cell_input_localized_and_invalid():
    wb, sheet = make({"A1": "2"})
    wb.execute(sheet_ops.cell_input(sheet, 0, 1, "=A1*1,5", DE))
    assert raw(sheet, "B1") == "=A1*1.5" and val(sheet, "B1") == 3
    assert sheet_ops.cell_input(sheet, 0, 1, "=A1*1,5", DE) is None  # unchanged
    with pytest.raises(sheet_ops.ParseError):
        sheet_ops.cell_input(sheet, 0, 2, "=SUM(", DE)


def test_hide_lines_keeps_one_visible():
    wb, sheet = make({})
    wb.execute(sheet_ops.hide_lines(sheet, Axis.ROW, R("A2:A3"), hide=True))
    assert sheet.rows.hidden == {1, 2}
    assert sheet_ops.hide_lines(sheet, Axis.ROW, R("A2:A3"), hide=True) is None
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.hide_lines(sheet, Axis.COL, Range(0, 0, 0, sheet.cols.count - 1), hide=True)
    wb.execute(sheet_ops.hide_lines(sheet, Axis.ROW, R("A1:A5"), hide=False))
    assert sheet.rows.hidden == set()
    wb.execute(sheet_ops.hide_lines(sheet, Axis.ROW, [R("A2"), R("A5:A6")], hide=True))
    assert sheet.rows.hidden == {1, 4, 5}
    count = sheet.cols.count
    with pytest.raises(sheet_ops.OperationError):  # the ranges together cover all
        sheet_ops.hide_lines(
            sheet, Axis.COL, [Range(0, 0, 0, 1), Range(0, 2, 0, count - 1)], hide=True
        )
    wb.execute(sheet_ops.hide_lines(sheet, Axis.ROW, [R("A1:A2"), R("A6")], hide=False))
    assert sheet.rows.hidden == {4}


def test_toggle_merge():
    wb, sheet = make({"A1": "keep", "B2": "gone"})
    command, removed = sheet_ops.toggle_merge(sheet, R("A1:B2"))
    wb.execute(command)
    assert removed == 1 and sheet.merges == [R("A1:B2")] and raw(sheet, "B2") == ""
    command, removed = sheet_ops.toggle_merge(sheet, R("B2"))  # unmerge
    wb.execute(command)
    assert sheet.merges == [] and removed == 0
    assert sheet_ops.toggle_merge(sheet, R("C3")) == (None, 0)


def test_toggle_freeze():
    wb, sheet = make({})
    wb.execute(sheet_ops.toggle_freeze(sheet, (0, 0)))  # A1: freezes the top row
    assert (sheet.freeze_rows, sheet.freeze_cols) == (1, 0)
    wb.execute(sheet_ops.toggle_freeze(sheet, (4, 2)))  # frozen: unfreezes
    assert (sheet.freeze_rows, sheet.freeze_cols) == (0, 0)


def test_insert_and_delete_lines():
    wb, sheet = make({"A1": "1", "A2": "=A1"})
    wb.execute(sheet_ops.insert_lines(sheet, Axis.ROW, R("B1:C2"), after=True))
    assert raw(sheet, "A2") == "=A1" and raw(sheet, "A4") == ""
    wb.execute(sheet_ops.insert_lines(sheet, Axis.ROW, R("A1"), after=False))
    assert raw(sheet, "A3") == "=A2"
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.insert_lines(sheet, Axis.ROW, Range(0, 0, MAX_ROWS - 1, 0), after=False)
    wb.execute(sheet_ops.delete_lines(sheet, Axis.ROW, R("A1")))
    assert raw(sheet, "A2") == "=A1"


@pytest.mark.parametrize(
    ("axis", "whole_lines"),
    [
        (Axis.ROW, Range(0, 1, MAX_ROWS - 1, 1)),  # column B: spans all rows
        (Axis.COL, Range(1, 0, 1, MAX_COLS - 1)),  # row 2
    ],
)
def test_all_lines_cannot_be_deleted(axis, whole_lines):
    wb, sheet = make({"A1": "1", "B2": "2"})
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.delete_lines(sheet, axis, whole_lines)
    wb.execute(sheet_ops.delete_lines(sheet, axis.other, whole_lines))  # the column or row itself
    assert raw(sheet, "A1") == "1" and raw(sheet, "B2") == ""


def test_paste_text_and_block():
    wb, sheet = make({"A1": "1", "B1": "=A1+1"})
    command, pasted = sheet_ops.paste_text(sheet, 2, 0, "1,5\tx\n=1+\t", DE)
    wb.execute(command)
    assert pasted == R("A3:B4")
    assert (val(sheet, "A3"), raw(sheet, "B3"), raw(sheet, "A4")) == (1.5, "x", "'=1+")

    command, pasted = sheet_ops.paste_block(sheet, 5, 1, copy_block(sheet, R("A1:B1")))
    wb.execute(command)
    assert pasted == R("B6:C6") and raw(sheet, "C6") == "=B6+1"


def test_move_block():
    wb, sheet = make({"A1": "1", "B1": "=A1"})
    command, moved = sheet_ops.move_block(sheet, R("A1"), sheet, 4, 4)
    wb.execute(command)
    assert moved == R("E5") and raw(sheet, "B1") == "=E5"
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.move_block(sheet, R("A1:A2"), sheet, MAX_ROWS - 1, 0)


def test_navigation():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "3", "A6": "6"})
    assert navigation.jump_to_data_edge(sheet, 0, 0, 1, 0) == (2, 0)  # end of the block
    assert navigation.jump_to_data_edge(sheet, 2, 0, 1, 0) == (5, 0)  # next block
    assert navigation.jump_to_data_edge(sheet, 5, 0, 1, 0) == (MAX_ROWS - 1, 0)
    wb.execute(SetMerges(sheet, [R("C3:D4")]))
    assert navigation.merge_edge(sheet, 2, 2, 1, 0) == (3, 2)
    assert navigation.merge_edge(sheet, 3, 3, 0, -1) == (3, 2)
    assert navigation.merge_edge(sheet, 0, 0, 1, 0) == (0, 0)


def test_selection_stats():
    Stats = navigation.SelectionStats
    wb, sheet = make({"A1": "1", "A2": "2.5", "A3": "x", "B1": "7", "C1": "46023", "C2": "46025"})
    date = replace(DEFAULT_STYLE, number_format="yyyy-mm-dd")
    wb.execute(SetCells(sheet, {(0, 2): ("46023", date), (1, 2): ("46025", date)}))
    assert navigation.selection_stats(sheet, R("A1")) == Stats("1", None, None)
    assert navigation.selection_stats(sheet, R("D1")) is None
    assert navigation.selection_stats(sheet, R("D1:D9")) is None
    assert navigation.selection_stats(sheet, R("A1:A4"), DE) == Stats("3", "3,5", "1,75")
    assert navigation.selection_stats(sheet, R("A3:B3")) == Stats("1", None, None)  # one value
    assert navigation.selection_stats(sheet, R("B1:B2")) == Stats("1", None, None)  # one number
    # dates: no sum, the average as date
    assert navigation.selection_stats(sheet, R("C1:C2")) == Stats("2", None, "2026-01-02")
    # dates mixed with other numbers: no sum, no average
    assert navigation.selection_stats(sheet, R("B1:C2")) == Stats("3", None, None)
    # hidden rows/columns and filtered rows are left out
    sheet.rows.set_hidden({1})
    assert navigation.selection_stats(sheet, R("A1:A4"), DE) == Stats("2", None, None)
    sheet.rows.set_hidden(set())
    sheet.rows.set_filtered({0})
    sheet.cols.set_hidden({1})
    assert navigation.selection_stats(sheet, R("A1:B4"), DE) == Stats("2", None, None)
    sheet.rows.set_filtered(set())
    sheet.cols.set_hidden(set())
    assert navigation.selection_stats(sheet, R("A1:A4"), DE) == Stats("3", "3,5", "1,75")
    # several ranges: each cell once
    ranges = [R("A1:A2"), R("A2:B2"), R("B1")]
    assert navigation.selection_stats(sheet, ranges, DE) == Stats("3", "10,5", "3,5")
    assert navigation.selection_stats(sheet, [R("A1"), R("B1")]) == Stats("2", "8", "4")


def test_compact_number():
    cn = formatting.compact_number
    assert cn(0) == "0"
    assert cn(123456) == "123456"
    assert cn(1234567) == "~ 1.2346E6"
    assert cn(1000000) == "1E6"
    assert cn(999999.7) == "~ 1E6"
    assert cn(-12.5) == "-12.5"
    assert cn(1 / 3) == "~ 0.33333"
    assert cn(0.1 + 0.2) == "0.3"  # float noise is no rounding
    assert cn(0.00123) == "0.00123"
    assert cn(0.0001234) == "1.234E-4"
    assert cn(0.000123456789) == "~ 1.2346E-4"
    assert cn(1.5e300) == "1.5E300"
    assert cn(9.99999e9) == "~ 1E10"
    assert cn(2.5, DE) == "2,5"
    # at most 10 characters, "~ " counts as one
    assert cn(-1234567) == "~ -1.2346E6"
    assert cn(-0.0000123456) == "~ -1.235E-5"
    assert cn(-1.23456e-12) == "~ -1.23E-12"
    assert cn(-1.23456e-120) == "~ -1.2E-120"
    assert cn(-1.234e-12) == "-1.234E-12"
    lengths = {len(cn(s * 1.23456789 * 10.0**e)) for s in (1, -1) for e in range(-300, 300)}
    assert max(lengths) == 11


def test_step_values():
    wb, sheet = make({"A1": "5", "A2": "=A1*2", "A3": "text", "A5": "-0.5"})
    pct, date, time = (DEFAULT_STYLE.with_(number_format=f) for f in ("0%", "yyyy-mm-dd", "hh:mm"))
    wb.execute(
        SetCells(sheet, {(3, 0): ("0.05", pct), (5, 0): ("46095", date), (6, 0): ("0.5", time)})
    )
    wb.execute(sheet_ops.step_values(sheet, Range.parse("A1:A8"), 1))
    # 1, 1 %, a day, an hour; formulas and text stay
    assert raw(sheet, "A1") == "6" and raw(sheet, "A2") == "=A1*2" and raw(sheet, "A3") == "text"
    assert raw(sheet, "A4") == "0.06" and raw(sheet, "A5") == "0.5" and raw(sheet, "A6") == "46096"
    assert val(sheet, "A2") == 12 and abs(val(sheet, "A7") - 13 / 24) < 1e-12
    assert sheet.style(3, 0) == pct  # the format stays
    wb.execute(sheet_ops.step_values(sheet, Range.parse("A1:A8"), -1))
    assert [val(sheet, f"A{i}") for i in (1, 4, 5, 6, 7)] == [5, 0.05, -0.5, 46095, 0.5]
    assert sheet_ops.step_values(sheet, Range.parse("A3"), 1) is None  # text only
    wb.execute(sheet_ops.step_values(sheet, Range.parse("A1:A8"), 24))
    assert [val(sheet, f"A{i}") for i in (1, 4, 5, 6, 7)] == [29, 0.29, 23.5, 46119, 1.5]


@pytest.mark.parametrize(
    ("rng", "active", "more", "fewer"),
    [
        ("A1", "A1", "0.000", "0.0"),
        ("A2", "A2", "0.0", None),
        ("A3", "A3", None, None),
        ("A4", "A4", None, None),
        ("A5", "A5", None, None),
        ("A6", "A6", None, None),
        ("A7", "A7", "0.0%", None),
        ("A8", "A8", "0.000", "0.0"),
        ("A9", "A9", None, None),
        ("A1:A3", "A3", "0.000", "0.0"),  # text active: from the first number
        ("A1:A2", "A2", "0.0", "0"),  # fewer: 7 has none, 1.25 has
        ("A3:A6", "A3", None, None),
        ("C1:C3", "C1", None, None),
        ("C5", "C5", None, None),
        ("A8:C8", "C8", "0.000", "0.0"),  # empty active cell: from the first number
        ("C6", "C6", None, None),
    ],
)
def test_decimals_format(rng, active, more, fewer):
    wb, sheet = make(
        {"A1": "1.25", "A2": "7", "A3": "x", "A5": "TRUE", "A6": "=1/0", "A7": "0.05", "A8": "3"}
    )
    formats = {
        "A4": ("45000", "yyyy-mm-dd"), "A7": ("0.05", "0%"), "A8": ("3", "0.00"),
        "A9": ("5", "@"), "C5": ("", "0.00"), "C6": ("", "yyyy-mm-dd"),
    }  # fmt: skip
    cells = {
        (Range.parse(a).top, Range.parse(a).left): (text, DEFAULT_STYLE.with_(number_format=fmt))
        for a, (text, fmt) in formats.items()
    }
    wb.execute(SetCells(sheet, cells))
    where = Range.parse(active)
    found = [
        sheet_ops.decimals_format(sheet, Range.parse(rng), (where.top, where.left), delta)
        for delta in (1, -1)
    ]
    assert found == [more, fewer]
