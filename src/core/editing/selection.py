# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Selection model: rectangular ranges plus the active cell.

`anchor`: corner where the current range started; `cursor`: corner that moves
on extend; `active`: cell receiving input. `extra`: earlier ranges of a
multiple selection (see `add`); every other way of selecting drops them.
`ranges` never overlap: the current range cuts its cells out of earlier ones;
ranges forming a rectangle together become one. `expander` (optional) grows
ranges, e.g. to whole merges.
"""

from enum import StrEnum

from ..base.address import MAX_COLS, MAX_ROWS, Range, clamp_cell


class SelectionMode(StrEnum):
    CELLS = "cells"
    ROWS = "rows"  # whole rows
    COLS = "cols"  # whole columns


def _joinable(a: Range, b: Range) -> bool:
    """Whether a and b side by side form a rectangle."""
    if a.left == b.left and a.right == b.right:
        return a.bottom + 1 == b.top or b.bottom + 1 == a.top
    if a.top == b.top and a.bottom == b.bottom:
        return a.right + 1 == b.left or b.right + 1 == a.left
    return False


def _join(ranges: list[Range]) -> list[Range]:
    """Disjoint ranges with neighbours forming a rectangle joined; order kept."""
    ranges = list(ranges)
    joined = True
    while joined:
        joined = False
        for i, a in enumerate(ranges):
            for j in range(i + 1, len(ranges)):
                if _joinable(a, ranges[j]):
                    ranges[i] = a.union(ranges.pop(j))
                    joined = True
                    break
            if joined:
                break
    return ranges


class Selection:
    def __init__(self):
        self.anchor = (0, 0)
        self.cursor = (0, 0)
        self.active = (0, 0)
        self.mode = SelectionMode.CELLS
        self.expander = None  # Range -> Range
        self.extra: list[Range] = []  # earlier ranges, expanded, disjoint

    @property
    def raw_range(self) -> Range:
        """Anchor-cursor range, unexpanded."""
        rng = Range.of(*self.anchor, *self.cursor)
        if self.mode == SelectionMode.ROWS:
            return Range(rng.top, 0, rng.bottom, MAX_COLS - 1)
        if self.mode == SelectionMode.COLS:
            return Range(0, rng.left, MAX_ROWS - 1, rng.right)
        return rng

    @property
    def current(self) -> Range:
        """Anchor-cursor range, expanded."""
        rng = self.raw_range
        return self.expander(rng) if self.expander is not None else rng

    @property
    def range(self) -> Range:
        """Selected range holding the current one: itself, or joined with
        earlier ranges into a rectangle (A1, then A2 added: A1:A2)."""
        return self.ranges[-1]

    @property
    def ranges(self) -> list[Range]:
        """All selected ranges, expanded and disjoint; last is `range`."""
        current = self.current
        if not self.extra:
            return [current]
        earlier = [piece for rng in self.extra for piece in rng.subtract(current)]
        ranges = _join([*earlier, current])
        last = next(i for i, rng in enumerate(ranges) if rng.contains_range(current))
        ranges.append(ranges.pop(last))
        return ranges

    @property
    def is_multiple(self) -> bool:
        return len(self.ranges) > 1

    def contains(self, row: int, col: int) -> bool:
        return any(rng.contains(row, col) for rng in self.ranges)

    def add(self, row: int, col: int, mode: SelectionMode = SelectionMode.CELLS) -> None:
        """Keep current range(s), start another at (row, col): a cell, or the
        row/column in that mode."""
        self.extra = self.ranges
        row, col = clamp_cell(row, col)
        if mode == SelectionMode.ROWS:
            col = 0
        elif mode == SelectionMode.COLS:
            row = 0
        self.anchor = self.cursor = self.active = (row, col)
        self.mode = mode

    def state(self) -> tuple:
        """Everything selected, for `restore`."""
        return self.mode, self.anchor, self.cursor, self.active, tuple(self.extra)

    def restore(self, state: tuple) -> None:
        self.mode, self.anchor, self.cursor, self.active, extra = state
        self.extra = list(extra)

    def set(self, row: int, col: int) -> None:
        self.anchor = self.cursor = self.active = clamp_cell(row, col)
        self.mode = SelectionMode.CELLS
        self.extra = []

    def extend(self, row: int, col: int) -> None:
        self.cursor = clamp_cell(row, col)

    def select_range(self, rng: Range) -> None:
        self.anchor = self.active = (rng.top, rng.left)
        self.cursor = (rng.bottom, rng.right)
        self.mode = SelectionMode.CELLS
        self.extra = []

    def select_rows(self, first: int, last: int | None = None, extend: bool = False) -> None:
        last = first if last is None else last
        if extend and self.mode == SelectionMode.ROWS:
            self.cursor = clamp_cell(last, self.cursor[1])
            return
        self.mode = SelectionMode.ROWS
        self.extra = []
        self.anchor = self.active = clamp_cell(first, 0)
        self.cursor = clamp_cell(last, 0)

    def select_cols(self, first: int, last: int | None = None, extend: bool = False) -> None:
        last = first if last is None else last
        if extend and self.mode == SelectionMode.COLS:
            self.cursor = clamp_cell(self.cursor[0], last)
            return
        self.mode = SelectionMode.COLS
        self.extra = []
        self.anchor = self.active = clamp_cell(0, first)
        self.cursor = clamp_cell(0, last)

    def select_all(self) -> None:
        self.mode = SelectionMode.CELLS
        self.extra = []
        self.anchor = self.active = (0, 0)
        self.cursor = (MAX_ROWS - 1, MAX_COLS - 1)

    def move(self, drow: int, dcol: int, extend: bool = False) -> None:
        if extend:
            r, c = self.cursor
            self.cursor = clamp_cell(r + drow, c + dcol)
        else:
            r, c = self.active
            self.set(r + drow, c + dcol)

    def move_within(self, drow: int, dcol: int) -> None:
        """Move the active cell, wrapping within a multi-cell range."""
        rng = self.range
        if rng.is_cell:
            self.move(drow, dcol)
            return
        r, c = self.active
        r, c = r + drow, c + dcol
        if c > rng.right:
            c, r = rng.left, r + 1
        elif c < rng.left:
            c, r = rng.right, r - 1
        if r > rng.bottom:
            r = rng.top
            if dcol == 0:
                c = c + 1 if c < rng.right else rng.left
        elif r < rng.top:
            r = rng.bottom
            if dcol == 0:
                c = c - 1 if c > rng.left else rng.right
        self.active = (r, c)
