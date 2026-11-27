"""Selection model (core.editing.selection): ranges, rows/columns, clamping, moving and
wrapping inside a selection."""

from exqui.core.editing.selection import Selection
from exqui.core.model.address import MAX_COLS, MAX_ROWS, Range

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
    for _step in range(4):  # Tab: along the rows, then back to the start
        s.move_within(0, 1)
        steps.append(s.active)
    assert steps == [(0, 1), (1, 0), (1, 1), (0, 0)]
    steps = []
    for _step in range(4):  # Enter: down the columns
        s.move_within(1, 0)
        steps.append(s.active)
    assert steps == [(1, 0), (0, 1), (1, 1), (0, 0)]
    assert s.range == R("A1:B2")  # the selection stays
    s.set(0, 0)
    s.move_within(1, 0)  # a single cell just moves
    assert s.range == R("A2")
