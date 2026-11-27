# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell addresses and rectangular ranges (0-based internally, A1 externally)."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal, TypeVar

MAX_ROWS = 1_048_576
MAX_COLS = 16_384

_T = TypeVar("_T")


class Axis(StrEnum):
    """Row or column axis; values double as Ref field names."""

    ROW = "row"
    COL = "col"

    @property
    def limit(self) -> int:
        """Number of lines along this axis."""
        return MAX_ROWS if self is Axis.ROW else MAX_COLS

    @property
    def other(self) -> Axis:
        return Axis.COL if self is Axis.ROW else Axis.ROW

    @property
    def plural(self) -> str:
        """'Rows' or 'Columns'."""
        return "Rows" if self is Axis.ROW else "Columns"

    @property
    def full_kind(self) -> str:
        """Area kind spanning this whole axis (ROW -> 'cols'); immune to insert/delete."""
        return "cols" if self is Axis.ROW else "rows"

    def pick(self, row: int, col: int) -> int:
        """The coordinate along this axis."""
        return row if self is Axis.ROW else col

    def place(self, row: int, col: int, value: int) -> tuple[int, int]:
        """(row, col) with the coordinate along this axis replaced."""
        return (value, col) if self is Axis.ROW else (row, value)

    def span(self, rng) -> tuple[int, int]:
        """(first, last) line of a Range or Area along this axis."""
        return (rng.top, rng.bottom) if self is Axis.ROW else (rng.left, rng.right)

    def with_span(self, rng: _T, start: int, end: int) -> _T:
        """Copy of a Range or Area with a new span along this axis."""
        if self is Axis.ROW:
            return replace(rng, top=start, bottom=end)
        return replace(rng, left=start, right=end)

    def with_coord(self, ref: _T, value: int) -> _T:
        """Copy of a Ref with a new coordinate along this axis."""
        return replace(ref, **{self.value: value})


Overflow = Literal["clip", "drop"]


def insert_span(
    start: int, end: int, index: int, count: int, limit: int, overflow: Overflow
) -> tuple[int, int] | None:
    """start..end after inserting `count` lines before `index` (moves if
    index <= start, grows if inside). Beyond `limit`: "clip" cuts it (None if
    start is beyond too), "drop" returns None."""
    if index <= start:
        start, end = start + count, end + count
    elif index <= end:
        end += count
    if end <= limit:
        return start, end
    if overflow == "clip" and start <= limit:
        return start, limit
    return None


def delete_span(start: int, end: int, index: int, count: int) -> tuple[int, int] | None:
    """start..end after deleting `count` lines at `index`; None if all deleted."""
    stop = index + count  # first line after the deleted block
    if end < index:
        return start, end
    if start >= stop:
        return start - count, end - count
    if start >= index and end < stop:
        return None
    return (min(index, start)), (end - count if end >= stop else index - 1)


SpanFn = Callable[[int, int], "tuple[int, int] | None"]


def inserting(index: int, count: int, limit: int, overflow: Overflow) -> SpanFn:
    """insert_span with the inserted lines fixed: (start, end) -> new span."""
    return lambda start, end: insert_span(start, end, index, count, limit, overflow)


def deleting(index: int, count: int) -> SpanFn:
    """delete_span with the deleted lines fixed: (start, end) -> new span."""
    return lambda start, end: delete_span(start, end, index, count)


def respan(rng: _T, axis: Axis, new_span: SpanFn) -> _T | None:
    """Range or Area with its axis span replaced by new_span(start, end); None if dropped."""
    span = new_span(*axis.span(rng))
    return None if span is None else axis.with_span(rng, *span)


_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


def clamp_cell(row: int, col: int) -> tuple[int, int]:
    """(row, col) moved onto the sheet."""
    return min(max(row, 0), MAX_ROWS - 1), min(max(col, 0), MAX_COLS - 1)


def col_name(col: int) -> str:
    """0 -> 'A', 25 -> 'Z', 26 -> 'AA'."""
    name = ""
    col += 1
    while col:
        col, rem = divmod(col - 1, 26)
        name = chr(65 + rem) + name
    return name


def col_index(name: str) -> int:
    """'A' -> 0, 'AA' -> 26."""
    n = 0
    for ch in name.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def cell_name(row: int, col: int) -> str:
    return f"{col_name(col)}{row + 1}"


def parse_cell(text: str) -> tuple[int, int]:
    m = _CELL_RE.match(text.strip())
    if not m:
        raise ValueError(f"invalid cell reference: {text!r}")
    row = int(m.group(2)) - 1
    col = col_index(m.group(1))
    if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
        raise ValueError(f"cell reference out of bounds: {text!r}")
    return row, col


@dataclass(frozen=True, slots=True)
class Range:
    top: int
    left: int
    bottom: int
    right: int

    @classmethod
    def of(cls, r1: int, c1: int, r2: int, c2: int) -> Range:
        return cls(min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))

    @classmethod
    def cell(cls, row: int, col: int) -> Range:
        return cls(row, col, row, col)

    @classmethod
    def parse(cls, text: str) -> Range:
        parts = text.split(":")
        if len(parts) == 1:
            return cls.cell(*parse_cell(parts[0]))
        if len(parts) == 2:
            return cls.of(*parse_cell(parts[0]), *parse_cell(parts[1]))
        raise ValueError(f"invalid range: {text!r}")

    @property
    def rows(self) -> int:
        return self.bottom - self.top + 1

    @property
    def cols(self) -> int:
        return self.right - self.left + 1

    @property
    def size(self) -> int:
        return self.rows * self.cols

    @property
    def is_cell(self) -> bool:
        return self.top == self.bottom and self.left == self.right

    @property
    def is_full_cols(self) -> bool:
        return self.top == 0 and self.bottom == MAX_ROWS - 1

    @property
    def is_full_rows(self) -> bool:
        return self.left == 0 and self.right == MAX_COLS - 1

    def contains(self, row: int, col: int) -> bool:
        return self.top <= row <= self.bottom and self.left <= col <= self.right

    def intersect(self, other: Range) -> Range | None:
        top, left = max(self.top, other.top), max(self.left, other.left)
        bottom, right = min(self.bottom, other.bottom), min(self.right, other.right)
        if top > bottom or left > right:
            return None
        return Range(top, left, bottom, right)

    def contains_range(self, other: Range) -> bool:
        """other lies completely inside."""
        return self.contains(other.top, other.left) and self.contains(other.bottom, other.right)

    def subtract(self, cut: Range) -> list[Range]:
        """Parts outside cut (up to four rectangles)."""
        inner = self.intersect(cut)
        if inner is None:
            return [self]
        out = []
        if self.top < inner.top:
            out.append(Range(self.top, self.left, inner.top - 1, self.right))
        if inner.bottom < self.bottom:
            out.append(Range(inner.bottom + 1, self.left, self.bottom, self.right))
        if self.left < inner.left:
            out.append(Range(inner.top, self.left, inner.bottom, inner.left - 1))
        if inner.right < self.right:
            out.append(Range(inner.top, inner.right + 1, inner.bottom, self.right))
        return out

    def union(self, other: Range) -> Range:
        """Smallest range containing both."""
        return Range(
            min(self.top, other.top),
            min(self.left, other.left),
            max(self.bottom, other.bottom),
            max(self.right, other.right),
        )

    def shifted(self, drow: int, dcol: int) -> Range:
        """Moved by drow rows and dcol columns (not clipped)."""
        return Range(self.top + drow, self.left + dcol, self.bottom + drow, self.right + dcol)

    def cells(self) -> Iterator[tuple[int, int]]:
        for r in range(self.top, self.bottom + 1):
            for c in range(self.left, self.right + 1):
                yield r, c

    def to_a1(self) -> str:
        if self.is_cell:
            return cell_name(self.top, self.left)
        return f"{cell_name(self.top, self.left)}:{cell_name(self.bottom, self.right)}"

    def __str__(self) -> str:
        return self.to_a1()
