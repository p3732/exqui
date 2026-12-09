# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""What a sheet region shows, independent of the drawing target: background fills, grid line
segments, table style lines and laid-out cell texts (borders: core/presentation/border_layout)."""

from collections.abc import Callable, Iterator

from ...core.base.address import Axis, Range
from ...core.model.sheet import Cell, Sheet
from ...core.presentation import display, table_styles
from ...core.presentation.border_layout import grid_line_segments
from ...core.text.formatting import format_color
from ...core.text.localization import NumberLocale
from .cells import LayoutFactory, PlacedText, place_cell_text

Rect = tuple[float, float, float, float]


class SheetArea:
    """Cells of `region` as displayed (table look, conditional formatting) and where they are
    drawn: rect(range) and box(row, col) give target coordinates."""

    def __init__(
        self,
        sheet: Sheet,
        region: Range,
        conditional,
        rect: Callable[[Range], Rect],
        box: Callable[[int, int], Rect] | None = None,
    ):
        self.sheet, self.region, self.rect = sheet, region, rect
        if box is not None:
            self.box = box
        # merges are drawn from their top-left cell, which may lie outside the region
        self.shown = display.region(sheet, region, conditional)

    def box(self, r: int, c: int) -> Rect:
        return self.rect(Range.cell(r, c))


def fills(area: SheetArea) -> Iterator[tuple[Rect, str]]:
    """(rect, color) of backgrounds in drawing order: table style bands, then cell and merged
    range backgrounds."""
    region, shown = area.region, area.shown
    for table in area.sheet.tables:
        if table.range.intersect(region) is None:
            continue
        for band, bg in table_styles.fills(table):
            piece = band.intersect(region)
            if piece is not None:
                yield area.rect(piece), bg
    for r, c, cell in shown.cells:
        if cell.style.bg and (r, c) not in shown.merged:
            yield area.box(r, c), cell.style.bg
    for m in shown.merges:
        anchor = shown.anchors[m]
        if anchor is not None and anchor.style.bg:
            yield area.rect(m), anchor.style.bg


def grid_lines(
    area: SheetArea, xs: list[float], ys: list[float]
) -> Iterator[tuple[Axis, float, float, float]]:
    """(axis, position, start, end) of grid lines, interrupted inside merges; xs/ys: the
    region's column/row edges (left of the first to right of the last)."""
    region, merges = area.region, area.shown.merges
    for i, x in enumerate(xs):
        for a, b in grid_line_segments(ys[0], ys[-1], merges, Axis.COL, region.left + i, area.rect):
            yield Axis.COL, x, a, b
    for i, y in enumerate(ys):
        for a, b in grid_line_segments(xs[0], xs[-1], merges, Axis.ROW, region.top + i, area.rect):
            yield Axis.ROW, y, a, b


def table_lines(area: SheetArea) -> Iterator[tuple[float, float, float, str]]:
    """(x, y, width, color) of table style horizontal lines, y at the line's center. Includes
    a line on the region's bottom edge, so each side of a pane/page break shows its half."""
    region = area.region
    for table in area.sheet.tables:
        for row, color in table_styles.row_lines(table):
            if not region.top <= row <= region.bottom + 1:
                continue
            left, right = max(table.range.left, region.left), min(table.range.right, region.right)
            if left > right:
                continue
            below = row > region.bottom  # bottom edge of the row above
            line = row - 1 if below else row
            x, y, w, h = area.rect(Range(line, left, line, right))
            yield x, y + h if below else y, w, color


def text_color(cell: Cell) -> str | None:
    """Number format color ([Red] etc.) wins over the text color."""
    return format_color(cell.value, cell.style.number_format) or cell.style.fg


def texts(
    area: SheetArea,
    make_layout: LayoutFactory,
    loc: NumberLocale,
    overflow_start: int,
    overflow_end: int,
    skip: tuple[int, int] | None = None,
) -> Iterator[tuple[PlacedText, Cell]]:
    """Laid-out texts of the region's cells, then of its merges (from their top-left cell, no
    overflow). Unwrapped text may overflow into columns overflow_start..overflow_end; the
    cell at `skip` (being edited) is left out and stops overflow."""
    sheet, shown = area.sheet, area.shown
    rows, cols = sheet.rows, sheet.cols
    for r, c, cell in shown.cells:
        if (r, c) == skip or (r, c) in shown.merged or rows.is_hidden(r) or cols.is_hidden(c):
            continue
        placed = place_cell_text(
            make_layout,
            sheet,
            r,
            c,
            cell,
            *area.box(r, c),
            overflow_end,
            loc,
            overflow_start=overflow_start,
            blocked=skip,
        )
        if placed is not None:
            yield placed, cell
    for m in shown.merges:
        cell = shown.anchors[m]
        if cell is None or (m.top, m.left) == skip:
            continue
        placed = place_cell_text(
            make_layout,
            sheet,
            m.top,
            m.left,
            cell,
            *area.rect(m),
            overflow_end,
            loc,
            overflow=False,
        )
        if placed is not None:
            yield placed, cell
