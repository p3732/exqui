# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Selection model: ranges, rows/columns, clamping, moving and wrapping inside a selection."""

from exqui.core.base.address import MAX_COLS, MAX_ROWS, Range
from exqui.core.editing.selection import Selection, SelectionMode

R = Range.parse


def test_set_extend_and_clamp():
    s = Selection()
    s.set(2, 1)
    s.extend(4, 3)
    assert s.range == R("B3:D5") and s.active == (2, 1)
    s.set(-5, -5)
    assert s.active == (0, 0)
    s.extend(MAX_ROWS + 10, MAX_COLS + 10)
    assert s.cursor == (MAX_ROWS - 1, MAX_COLS - 1)


def test_rows_columns_and_all():
    s = Selection()
    s.select_rows(1, 3)
    assert s.range == Range(1, 0, 3, MAX_COLS - 1) and s.active == (1, 0)
    s.select_rows(5, extend=True)
    assert s.range == Range(1, 0, 5, MAX_COLS - 1)
    s.select_cols(2)
    assert s.range == Range(0, 2, MAX_ROWS - 1, 2) and s.mode == "cols"
    s.select_all()
    assert s.range == Range(0, 0, MAX_ROWS - 1, MAX_COLS - 1) and s.mode == "cells"


def test_expander_grows_the_range():
    s = Selection()
    s.expander = lambda rng: Range(rng.top, rng.left, rng.bottom + 1, rng.right + 1)
    s.set(0, 0)
    assert s.raw_range == R("A1") and s.range == R("A1:B2")


def test_move_and_extend():
    s = Selection()
    s.set(3, 3)
    s.move(1, 0)
    assert s.range == R("D5")
    s.move(0, 2, extend=True)
    assert s.range == R("D5:F5") and s.active == (4, 3)


def test_move_within_wraps_inside_the_selection():
    s = Selection()
    s.select_range(R("A1:B2"))
    steps = []
    for _step in range(4):  # along the rows, then back to the start
        s.move_within(0, 1)
        steps.append(s.active)
    assert steps == [(0, 1), (1, 0), (1, 1), (0, 0)]
    steps = []
    for _step in range(4):  # down the columns
        s.move_within(1, 0)
        steps.append(s.active)
    assert steps == [(1, 0), (0, 1), (1, 1), (0, 0)]
    assert s.range == R("A1:B2")  # the selection stays
    s.set(0, 0)
    s.move_within(1, 0)  # a single cell just moves
    assert s.range == R("A2")


def test_add_keeps_earlier_ranges():
    s = Selection()
    s.select_range(R("A1:B2"))
    s.add(4, 3)  # D5
    s.extend(5, 4)  # and drag to E6
    assert s.is_multiple and s.ranges == [R("A1:B2"), R("D5:E6")]
    assert s.range == R("D5:E6") and s.active == (4, 3)
    assert s.contains(1, 1) and s.contains(5, 4) and not s.contains(2, 2)
    s.add(7, 0, SelectionMode.ROWS)  # row 8
    assert s.ranges[-1] == Range(7, 0, 7, MAX_COLS - 1)
    s.select_rows(7, 9, extend=True)  # keeps the others
    assert len(s.ranges) == 3 and s.ranges[-1] == Range(7, 0, 9, MAX_COLS - 1)
    s.add(0, 2, SelectionMode.COLS)
    assert s.ranges[-1] == Range(0, 2, MAX_ROWS - 1, 2)


def test_other_selecting_drops_earlier_ranges():
    for select in (
        lambda s: s.set(0, 0),
        lambda s: s.select_range(R("C3")),
        lambda s: s.select_rows(1),
        lambda s: s.select_cols(1),
        lambda s: s.select_all(),
        lambda s: s.move(1, 0),
    ):
        s = Selection()
        s.add(2, 2)
        select(s)
        assert not s.is_multiple and len(s.ranges) == 1
    s = Selection()
    s.add(2, 2)
    s.move(1, 0, extend=True)  # extends the current range only
    assert s.ranges == [R("A1"), R("C3:C4")]


def test_state_and_restore():
    s = Selection()
    s.add(2, 2)
    state = s.state()
    s.set(5, 5)
    s.restore(state)
    assert s.ranges == [R("A1"), R("C3")] and s.active == (2, 2)


def test_expander_applies_to_every_range():
    s = Selection()
    s.expander = lambda rng: rng.union(R("A1:B2")) if rng.contains(0, 0) else rng
    s.add(4, 4)
    assert s.ranges == [R("A1:B2"), R("E5")]


def test_ranges_never_overlap():
    s = Selection()
    s.select_range(R("A1:B2"))
    s.add(1, 1)  # B2 to C3: cut out of A1:B2
    s.extend(2, 2)
    assert s.ranges == [R("A1:B1"), R("A2"), R("B2:C3")]
    s.add(0, 0)  # A1 again: cut out of A1:B1, and the rest joins it again
    assert s.ranges == [R("A2"), R("B2:C3"), R("A1:B1")] and s.range == R("A1:B1")
    cells = [cell for rng in s.ranges for cell in rng.cells()]
    assert len(cells) == len(set(cells))
    s.add(1, 0)  # A2 again: nothing is lost
    assert s.ranges == [R("B2:C3"), R("A1:B1"), R("A2")] and s.is_multiple
    s = Selection()
    s.add(2, 2)  # A1 and C3
    s.extend(0, 0)  # dragged over A1: one range
    assert s.ranges == [R("A1:C3")] and not s.is_multiple


def test_ranges_forming_a_rectangle_are_joined():
    s = Selection()
    s.add(1, 0)  # A1, then A2: A1:A2, holding the current range
    assert s.ranges == [R("A1:A2")] and s.range == R("A1:A2") and not s.is_multiple
    s.add(0, 2)  # C1
    s.add(0, 1)  # B1 joins A1:A2? no: not a rectangle; joins C1
    assert s.ranges == [R("A1:A2"), R("B1:C1")] and s.range == R("B1:C1")
    s.add(1, 1)  # B2, C2: everything is A1:C2
    s.add(1, 2)
    assert s.ranges == [R("A1:C2")] and s.active == (1, 2)
    s.select_rows(4)
    s.add(5, 0, SelectionMode.ROWS)  # rows 5 and 6
    assert s.ranges == [Range(4, 0, 5, MAX_COLS - 1)]
