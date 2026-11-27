"""Where grid lines and cell borders go (GTK-free).

Rectangles come from a `rect(Range) -> (x, y, w, h)` callback, so each
renderer keeps its own coordinate system.
"""

from dataclasses import dataclass
from typing import Callable, Iterator

from ..features.borders import SIDES, Border
from ..features.borders import parse as parse_border
from ..model.address import MAX_COLS, MAX_ROWS, Axis, Range
from ..model.sheet import Sheet

Rect = tuple[float, float, float, float]
RectFn = Callable[[Range], Rect]


@dataclass(frozen=True, slots=True)
class BorderLine:
    """One cell border side centred on `pos`, from start to end (the caller
    extends it by half its width so corners join)."""

    border: Border
    horizontal: bool
    pos: float
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class DiagonalLine:
    """A diagonal across the box (x, y, w, h): from its top left corner to
    the bottom right one (down) or from bottom left to top right (up)."""

    border: Border
    down: bool
    box: tuple[float, float, float, float]

    @property
    def ends(self) -> tuple[float, float, float, float]:
        x, y, w, h = self.box
        return (x, y, x + w, y + h) if self.down else (x, y + h, x + w, y)


def segments(start: float, end: float, gaps) -> list[tuple[float, float]]:
    """Parts of the line start..end outside the gaps."""
    out, pos = [], start
    for a, b in sorted(gaps):
        if a > pos:
            out.append((pos, min(a, end)))
        pos = max(pos, b)
        if pos >= end:
            break
    if pos < end:
        out.append((pos, end))
    return out


def inside_merge(m: Range, r: int, c: int, side: str) -> bool:
    """Whether this side of (r, c) lies inside merge m."""
    return {"top": m.top < r, "bottom": r < m.bottom, "left": m.left < c, "right": c < m.right}[
        side
    ]


def grid_line_segments(
    start: float, end: float, merges: list[Range], axis: Axis, line: int, rect: RectFn
) -> list[tuple[float, float]]:
    """Visible parts of the grid line before row/column `line` (ROW:
    horizontal, COL: vertical), interrupted inside merges."""
    gaps = []
    for m in merges:
        first, last = axis.span(m)
        if first < line <= last:
            x, y, w, h = rect(m)
            gaps.append((x, x + w) if axis == Axis.ROW else (y, y + h))
    return segments(start, end, gaps)


def cell_border_lines(
    sheet: Sheet, region: Range, rect: RectFn, offset: float = 0.0
) -> Iterator[BorderLine]:
    """Border lines of the cells in region and of their neighbours (whose
    borders lie on the region's edge). Skips sides inside merges and hidden
    cells; `offset` shifts every line (e.g. to centre on 1 px grid lines)."""
    around = Range(
        max(0, region.top - 1),
        max(0, region.left - 1),
        min(MAX_ROWS - 1, region.bottom + 1),
        min(MAX_COLS - 1, region.right + 1),
    )
    for r, c, cell in sheet.iter_range(around):
        st = cell.style
        if not (st.border_top or st.border_bottom or st.border_left or st.border_right):
            continue
        x, y, w, h = rect(Range.cell(r, c))
        if w == 0 or h == 0:
            continue
        m = sheet.merge_at(r, c) if sheet.merges else None
        for side in SIDES:
            border = parse_border(getattr(st, f"border_{side}"))
            if border is None or (m is not None and inside_merge(m, r, c, side)):
                continue
            if side in ("top", "bottom"):
                pos = y if side == "top" else y + h
                yield BorderLine(border, True, pos + offset, x + offset, x + w + offset)
            else:
                pos = x if side == "left" else x + w
                yield BorderLine(border, False, pos + offset, y + offset, y + h + offset)


def cell_diagonal_lines(
    sheet: Sheet, region: Range, rect: RectFn, offset: float = 0.0
) -> Iterator[DiagonalLine]:
    """Diagonal borders of the cells in region; a merged range's from its
    top-left cell, across the whole range (also when that cell is outside
    region). Skips hidden cells."""
    anchors = {}
    for m in sheet.merges:
        if m.intersect(region) is not None:
            anchors[(m.top, m.left)] = m
    cells = list(sheet.iter_range(region))
    cells += [
        (r, c, cell)
        for (r, c) in anchors
        if not region.contains(r, c) and (cell := sheet.cell(r, c)) is not None
    ]
    for r, c, cell in cells:
        st = cell.style
        border = parse_border(st.border_diagonal)
        if border is None or not (st.diagonal_down or st.diagonal_up):
            continue
        m = sheet.merge_at(r, c) if sheet.merges else None
        if m is not None and (r, c) != (m.top, m.left):
            continue  # Excel ignores the diagonals of covered cells
        x, y, w, h = rect(m if m is not None else Range.cell(r, c))
        if w <= 0 or h <= 0:
            continue
        box = (x + offset, y + offset, w, h)
        if st.diagonal_down:
            yield DiagonalLine(border, True, box)
        if st.diagonal_up:
            yield DiagonalLine(border, False, box)
