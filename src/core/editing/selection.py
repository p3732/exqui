"""Selection model (GTK-free): one rectangular range plus the active cell.

`anchor` is the corner where the selection started, `cursor` the corner that
moves when the selection is extended, `active` the cell that receives input.
`expander` (optional) grows the range, e.g. to whole merged ranges.
"""

from ..model.address import MAX_COLS, MAX_ROWS, Range


def _clamp(r: int, c: int) -> tuple[int, int]:
    return min(max(r, 0), MAX_ROWS - 1), min(max(c, 0), MAX_COLS - 1)


class Selection:
    def __init__(self):
        self.anchor = (0, 0)
        self.cursor = (0, 0)
        self.active = (0, 0)
        self.mode = "cells"  # cells, rows, cols
        self.expander = None  # Range -> Range

    @property
    def raw_range(self) -> Range:
        """The range spanned by anchor and cursor, without expansion."""
        rng = Range.of(*self.anchor, *self.cursor)
        if self.mode == "rows":
            return Range(rng.top, 0, rng.bottom, MAX_COLS - 1)
        if self.mode == "cols":
            return Range(0, rng.left, MAX_ROWS - 1, rng.right)
        return rng

    @property
    def range(self) -> Range:
        rng = self.raw_range
        return self.expander(rng) if self.expander is not None else rng

    def set(self, row: int, col: int) -> None:
        self.anchor = self.cursor = self.active = _clamp(row, col)
        self.mode = "cells"

    def extend(self, row: int, col: int) -> None:
        self.cursor = _clamp(row, col)

    def select_range(self, rng: Range) -> None:
        self.anchor = self.active = (rng.top, rng.left)
        self.cursor = (rng.bottom, rng.right)
        self.mode = "cells"

    def select_rows(self, first: int, last: int | None = None, extend: bool = False) -> None:
        last = first if last is None else last
        if extend and self.mode == "rows":
            self.cursor = _clamp(last, self.cursor[1])
            return
        self.mode = "rows"
        self.anchor = self.active = _clamp(first, 0)
        self.cursor = _clamp(last, 0)

    def select_cols(self, first: int, last: int | None = None, extend: bool = False) -> None:
        last = first if last is None else last
        if extend and self.mode == "cols":
            self.cursor = _clamp(self.cursor[0], last)
            return
        self.mode = "cols"
        self.anchor = self.active = _clamp(0, first)
        self.cursor = _clamp(0, last)

    def select_all(self) -> None:
        self.mode = "cells"
        self.anchor = self.active = (0, 0)
        self.cursor = (MAX_ROWS - 1, MAX_COLS - 1)

    def move(self, drow: int, dcol: int, extend: bool = False) -> None:
        if extend:
            r, c = self.cursor
            self.cursor = _clamp(r + drow, c + dcol)
        else:
            r, c = self.active
            self.set(r + drow, c + dcol)

    def move_within(self, drow: int, dcol: int) -> None:
        """Move the active cell, wrapping around a multi-cell selection."""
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
