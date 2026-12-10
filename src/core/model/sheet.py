# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet storage: sparse cells, styles and row/column sizes."""

import uuid
from bisect import bisect_left
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import NamedTuple

from ..base.address import MAX_COLS, MAX_ROWS, Axis, Range
from .chart import Chart
from .drawing import Drawing
from .filter_state import AutoFilter
from .format_rule import FormatRule
from .hyperlink import Hyperlink
from .names import DefinedName
from .notes import Note
from .pivot_table import PivotTable
from .protection import EditRange, SheetProtection
from .scenario import Scenario
from .tables import Table
from .validation_rule import ValidationRule

DEFAULT_COL_WIDTH = 100
DEFAULT_ROW_HEIGHT = 26


@dataclass(frozen=True, slots=True)
class Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False
    align: str = "general"  # general, left, center, right, justify
    valign: str = "center"  # top, center, bottom
    wrap: bool = False  # wrap text at the cell width
    font: str | None = None  # font family; None = default UI font
    font_size: float | None = None  # points; None = default size
    number_format: str = "General"
    fg: str | None = None  # '#rrggbb'
    bg: str | None = None
    # borders: "<line>" or "<line> #rrggbb" (model/borders.py)
    border_top: str | None = None
    border_bottom: str | None = None
    border_left: str | None = None
    border_right: str | None = None
    border_diagonal: str | None = None  # one line for both diagonals, as in .xlsx
    diagonal_down: bool = False  # top left to bottom right
    diagonal_up: bool = False  # bottom left to top right
    # only effective on protected sheets; None: row's, else column's, else locked
    locked: bool | None = None

    def cleared(self) -> Style:
        """Default appearance; keeps number format (cell type) and `locked`."""
        return Style(number_format=self.number_format, locked=self.locked)

    def with_(self, **changes) -> Style:
        return replace(self, **changes)

    def to_dict(self) -> dict:
        default = DEFAULT_STYLE
        return {
            k: getattr(self, k)
            for k in self.__dataclass_fields__
            if getattr(self, k) != getattr(default, k)
        }

    @classmethod
    def from_dict(cls, data: dict) -> Style:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


DEFAULT_STYLE = Style()


class Content(NamedTuple):
    """What a cell holds, without its computed value."""

    raw: str
    style: Style = DEFAULT_STYLE
    # see Cell
    fallback: object = None


@dataclass(slots=True)
class Cell:
    raw: str = ""
    style: Style = DEFAULT_STYLE
    formula: object | None = None  # parsed AST if raw is a formula
    value: object = None  # computed / parsed value
    # imported value, shown for formulas Exqui cannot calculate
    fallback: object = None


@dataclass(slots=True)
class Spill:
    """Values of a formula's array result; area starts at the formula cell."""

    area: Range
    values: list[list]

    def value(self, row: int, col: int):
        return self.values[row - self.area.top][col - self.area.left]


class LineSizes:
    """Sizes along one axis: default plus sparse overrides. Hidden lines have
    size 0 but keep their own; `filtered` is apart from `hidden` so either can
    be unhidden separately. position(i) is O(log n) via a cached prefix sum.
    """

    def __init__(self, default: int, count: int):
        self.default = default
        self.count = count
        self.sizes: dict[int, int] = {}
        self.hidden: set[int] = set()
        self.filtered: set[int] = set()
        # cell protection of empty cells, as .xlsx row/column formats
        self.lock: bool | None = None  # all lines; None: unset
        self.locks: dict[int, bool] = {}  # per line, overrides lock
        self._keys: list[int] | None = None
        self._prefix: list[int] = []

    def _invalidate(self) -> None:
        self._keys = None

    def _ensure_prefix(self) -> None:
        if self._keys is None:
            self._keys = sorted(set(self.sizes) | self.hidden | self.filtered)
            acc, prefix = 0, [0]
            for k in self._keys:
                acc += self.size(k) - self.default
                prefix.append(acc)
            self._prefix = prefix

    def size(self, i: int) -> int:
        """Displayed size (0 for hidden lines)."""
        if i in self.hidden or i in self.filtered:
            return 0
        return self.sizes.get(i, self.default)

    def stored_size(self, i: int) -> int:
        """Size of the line when shown, also for hidden lines."""
        return self.sizes.get(i, self.default)

    def is_hidden(self, i: int) -> bool:
        """Not shown: hidden manually or by a filter."""
        return i in self.hidden or i in self.filtered

    def is_filtered(self, i: int) -> bool:
        return i in self.filtered

    def set_filtered(self, filtered) -> set[int]:
        """Returns the old set."""
        old = self.filtered
        self.filtered = set(filtered)
        self._invalidate()
        return old

    def set_hidden(self, hidden) -> set[int]:
        """Returns the old set."""
        old = self.hidden
        self.hidden = set(hidden)
        self._invalidate()
        return old

    def locked(self, i: int) -> bool | None:
        """Lock flag of line i (None: unset)."""
        return self.locks.get(i, self.lock)

    def set_locks(self, lock: bool | None, locks: dict[int, bool]) -> tuple:
        """Returns the old (lock, locks)."""
        old = self.lock, self.locks
        self.lock, self.locks = lock, {i: v for i, v in locks.items() if v != lock}
        return old

    def copy(self) -> LineSizes:
        other = LineSizes(self.default, self.count)
        other.sizes, other.hidden, other.filtered = (
            dict(self.sizes),
            set(self.hidden),
            set(self.filtered),
        )
        other.lock, other.locks = self.lock, dict(self.locks)
        return other

    def next_visible(self, i: int, step: int) -> int:
        """i if visible, else nearest visible line toward step (other way at the edge)."""
        for direction in (step or 1, -(step or 1)):
            j = i
            while 0 <= j < self.count and (j in self.hidden or j in self.filtered):
                j += direction
            if 0 <= j < self.count:
                return j
        return i

    def set_default(self, size: int) -> None:
        """Change the default size (keeps explicit sizes)."""
        self.sizes = {k: v for k, v in self.sizes.items() if v != size}
        self.default = size
        self._invalidate()

    def set_size(self, i: int, size: int | None) -> None:
        if size is None or size == self.default:
            self.sizes.pop(i, None)
        else:
            self.sizes[i] = size
        self._invalidate()

    def position(self, i: int) -> int:
        self._ensure_prefix()
        k = bisect_left(self._keys, i)
        return i * self.default + self._prefix[k]

    def index_at(self, pos: float) -> int:
        """Index of the line containing pixel offset pos."""
        if pos <= 0:
            return 0
        lo, hi = 0, self.count - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.position(mid) <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def insert(self, index: int, count: int) -> None:
        def new(k: int) -> int | None:
            k = k + count if k >= index else k
            return k if k < self.count else None  # pushed past the end

        self._renumber(new)

    def delete(self, index: int, count: int) -> dict[int, int]:
        """Returns the removed explicit sizes (not the hidden state or locks)."""
        removed = {k: v for k, v in self.sizes.items() if index <= k < index + count}

        def new(k: int) -> int | None:
            if index <= k < index + count:
                return None
            return k - count if k >= index + count else k

        self._renumber(new)
        return removed

    def _renumber(self, new: Callable[[int], int | None]) -> None:
        """Move per-line sizes, hidden/filtered state and locks to new(line); None drops."""
        self.sizes = {n: v for k, v in self.sizes.items() if (n := new(k)) is not None}
        self.locks = {n: v for k, v in self.locks.items() if (n := new(k)) is not None}
        self.hidden, self.filtered = (
            {n for k in lines if (n := new(k)) is not None}
            for lines in (self.hidden, self.filtered)
        )
        self._invalidate()


class Sheet:
    """A worksheet; identity-hashed so it can be used in dict keys. `id`: stable
    across renames and document copies."""

    # computed, session-only or copied separately
    _NOT_COPIED = frozenset(
        {"id", "cells", "spills", "spilled", "blocked_spills", "opened_edit_ranges", "_extent"}
    )

    def __init__(self, name: str, sheet_id: str | None = None):
        self.id = sheet_id or uuid.uuid4().hex
        self.name = name
        self.cells: dict[tuple[int, int], Cell] = {}
        self.cols = LineSizes(DEFAULT_COL_WIDTH, MAX_COLS)
        self.rows = LineSizes(DEFAULT_ROW_HEIGHT, MAX_ROWS)
        self.freeze_rows = 0
        self.freeze_cols = 0
        # top-left cell holds the content
        self.merges: list[Range] = []
        # conditional formatting rules, highest priority first
        self.conditional: list[FormatRule] = []
        # data validation rules; first match applies
        self.validation: list[ValidationRule] = []
        self.notes: dict[tuple[int, int], Note] = {}
        self.links: dict[tuple[int, int], Hyperlink] = {}
        # {(row, col): (raw, number format, text)} of CSV fields formatting would
        # not reproduce; written back as text while raw and format are unchanged
        self.source_text: dict[tuple[int, int], tuple[str, str, str]] = {}
        # objects above the cells, back to front
        self.drawings: list[Drawing] = []
        # a chart sheet shows only this chart and has no cells
        self.chart: Chart | None = None
        # cells editable on a protected sheet
        self.edit_ranges: list[EditRange] = []
        # edit ranges with a password confirmed this session (names; not saved)
        self.opened_edit_ranges: set[str] = set()
        self.tables: list[Table] = []
        # named sets of input values
        self.scenarios: list[Scenario] = []
        # pivot tables shown on this sheet
        self.pivots: list[PivotTable] = []
        # filter buttons over a plain range, at most one
        self.autofilter: AutoFilter | None = None
        self.hidden = False  # no tab shown
        # sheet-local names by casefolded name
        self.names: dict[str, DefinedName] = {}
        # set while the sheet is protected
        self.protection: SheetProtection | None = None
        # dynamic arrays (computed): anchor -> Spill, spilled cell (not the
        # anchor) -> anchor, #SPILL! anchor -> the area it needs
        self.spills: dict[tuple[int, int], Spill] = {}
        self.spilled: dict[tuple[int, int], tuple[int, int]] = {}
        self.blocked_spills: dict[tuple[int, int], Range] = {}
        self._extent: tuple[int, int] | None = None

    def __repr__(self) -> str:
        return f"<Sheet {self.name!r}>"

    def copy(self) -> Sheet:
        """Same id and stored state; values recalculate once in a workbook."""
        other = Sheet(self.name, self.id)
        for attr, value in vars(self).items():
            if attr in self._NOT_COPIED:
                continue
            if isinstance(value, LineSizes):
                value = value.copy()
            elif isinstance(value, (list, dict, set)):
                value = type(value)(value)  # items are immutable
            setattr(other, attr, value)
        other.cells = {pos: replace(cell) for pos, cell in self.cells.items()}
        return other

    def lines(self, axis: Axis) -> LineSizes:
        return self.rows if axis == Axis.ROW else self.cols

    def freeze_along(self, axis: Axis) -> int:
        """Frozen rows (Axis.ROW) or columns."""
        return self.freeze_rows if axis == Axis.ROW else self.freeze_cols

    def set_freeze_along(self, axis: Axis, value: int) -> None:
        if axis == Axis.ROW:
            self.freeze_rows = value
        else:
            self.freeze_cols = value

    def invalidate_extent(self) -> None:
        self._extent = None

    def extent(self) -> tuple[int, int]:
        """(rows, cols) of the used area, counted from A1."""
        if self._extent is None:
            rows = cols = 0
            for r, c in self.cells:
                if r >= rows:
                    rows = r + 1
                if c >= cols:
                    cols = c + 1
            for spill in self.spills.values():
                rows = max(rows, spill.area.bottom + 1)
                cols = max(cols, spill.area.right + 1)
            self._extent = (rows, cols)
        return self._extent

    def cell(self, row: int, col: int) -> Cell | None:
        return self.cells.get((row, col))

    def value(self, row: int, col: int):
        cell = self.cells.get((row, col))
        if self.spilled and (cell is None or not cell.raw):
            anchor = self.spilled.get((row, col))
            if anchor is not None:
                return self.spills[anchor].value(row, col)
        return None if cell is None else cell.value

    def drop_spill(self, row: int, col: int) -> set[tuple[int, int]]:
        """Remove the spill of the formula cell; returns the cells it covered."""
        spill = self.spills.pop((row, col), None)
        if spill is None:
            return set()
        out = set()
        for r in range(spill.area.top, spill.area.bottom + 1):
            for c in range(spill.area.left, spill.area.right + 1):
                if self.spilled.get((r, c)) == (row, col):
                    del self.spilled[(r, c)]
                    out.add((r, c))
        self.invalidate_extent()
        return out

    def spill_at(self, row: int, col: int) -> tuple[tuple[int, int], Spill] | None:
        """(anchor, spill) of the spill area containing the cell (anchor included)."""
        if (row, col) in self.spills:
            return (row, col), self.spills[(row, col)]
        anchor = self.spilled.get((row, col))
        return None if anchor is None else (anchor, self.spills[anchor])

    def raw(self, row: int, col: int) -> str:
        cell = self.cells.get((row, col))
        return "" if cell is None else cell.raw

    def filled(self, row: int, col: int) -> bool:
        """Has content or a spilled value."""
        return bool(self.raw(row, col)) or (row, col) in self.spilled

    def style(self, row: int, col: int) -> Style:
        cell = self.cells.get((row, col))
        return DEFAULT_STYLE if cell is None else cell.style

    def content(self, row: int, col: int) -> Content | None:
        cell = self.cells.get((row, col))
        return None if cell is None else Content(cell.raw, cell.style, cell.fallback)

    def merge_at(self, row: int, col: int) -> Range | None:
        """Merged range containing the cell, if any."""
        for m in self.merges:
            if m.top <= row <= m.bottom and m.left <= col <= m.right:
                return m
        return None

    def merges_in(self, rng: Range) -> list[Range]:
        """Merged ranges overlapping rng."""
        return [m for m in self.merges if m.intersect(rng) is not None]

    def is_covered(self, row: int, col: int) -> bool:
        """Hidden by a merge (all but its top-left cell)."""
        m = self.merge_at(row, col)
        return m is not None and (row, col) != (m.top, m.left)

    def iter_range(self, rng: Range) -> Iterator[tuple[int, int, Cell]]:
        """Existing cells in rng (unordered if huge), plus spilled values as
        content-less cells."""
        spilled = self.spilled
        if rng.size <= len(self.cells):
            cells = self.cells
            for r in range(rng.top, rng.bottom + 1):
                for c in range(rng.left, rng.right + 1):
                    cell = cells.get((r, c))
                    if cell is not None and not (spilled and not cell.raw and (r, c) in spilled):
                        yield r, c, cell
        else:
            for (r, c), cell in list(self.cells.items()):
                if rng.top <= r <= rng.bottom and rng.left <= c <= rng.right:
                    if not (spilled and not cell.raw and (r, c) in spilled):
                        yield r, c, cell
        if spilled:
            yield from self._spilled_cells(rng)

    def trimmed(self, rng: Range, rows: int = 3, cols: int = 3) -> Range | None:
        """rng without blank outer rows/columns: rows/cols 1 leading, 2 trailing, 3 both; None if
        all blank. Spilled values and formulas giving "" are not blank."""
        top = left = None
        bottom = right = -1
        for r, c, _cell in self.iter_range(rng):
            if not self.filled(r, c):
                continue
            top = r if top is None or r < top else top
            left = c if left is None or c < left else left
            bottom, right = max(bottom, r), max(right, c)
        if top is None or left is None:
            return None
        return Range(
            top if rows & 1 else rng.top,
            left if cols & 1 else rng.left,
            bottom if rows & 2 else rng.bottom,
            right if cols & 2 else rng.right,
        )

    def _spilled_cells(self, rng: Range) -> Iterator[tuple[int, int, Cell]]:
        for (ar, ac), spill in list(self.spills.items()):
            part = spill.area.intersect(rng)
            if part is None:
                continue
            for r in range(part.top, part.bottom + 1):
                for c in range(part.left, part.right + 1):
                    if (r, c) == (ar, ac):
                        continue
                    own = self.cells.get((r, c))  # formatting of the empty cell
                    yield (
                        r,
                        c,
                        Cell("", own.style if own else DEFAULT_STYLE, None, spill.value(r, c)),
                    )
