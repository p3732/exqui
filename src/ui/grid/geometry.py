# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""GridView geometry mixin: cell positions, frozen panes, scroll extents, hit testing."""

from typing import TYPE_CHECKING, Any, Protocol

from gi.repository import Gdk

from ...core.base.address import MAX_COLS, MAX_ROWS, Range
from ...core.features import filters, validation
from ..paint.cells import PAD

HEADER_HEIGHT = 26
MIN_ROW_HEADER = 46
GRAB = 4  # px tolerance for resize handles
FILL_HANDLE = 7  # px size of the fill handle square
FILTER_BUTTON = 18  # px size of filter buttons in header cells
DROPDOWN = 18  # px width of the drop-down button next to a cell with a list

Rect = tuple[float, float, float, float]


if TYPE_CHECKING:
    from ...core.editing.selection import Selection
    from ...core.model.sheet import Sheet


class GridGeometryHost(Protocol):
    """What GridGeometryMixin needs from its host beyond Gtk.Widget."""

    sheet: Sheet
    selection: Selection
    editing: bool
    _hadj: Any
    _vadj: Any


class GridGeometryMixin:
    # Unzoomed ("logical") px throughout: drawing scaled once in do_snapshot, event
    # coordinates divided by zoom, positions handed to GTK multiplied by it.
    zoom = 1.0

    def view_width(self) -> float:
        return self.get_width() / self.zoom

    def view_height(self) -> float:
        return self.get_height() / self.zoom

    def to_widget(self, x: float, y: float, w: float = 1, h: float = 1) -> Gdk.Rectangle:
        """Logical rectangle -> widget px."""
        z = self.zoom
        rect = Gdk.Rectangle()
        rect.x, rect.y = int(x * z), int(y * z)
        rect.width, rect.height = max(1, int(w * z)), max(1, int(h * z))
        return rect

    def _offsets(self) -> tuple[float, float]:
        h = self._hadj.get_value() if self._hadj else 0.0
        v = self._vadj.get_value() if self._vadj else 0.0
        return h, v

    # Frozen panes: the first freeze_cols / freeze_rows don't scroll; adjustment values
    # count from the first unfrozen line.

    def _frozen_size(self) -> tuple[int, int]:
        """(width, height) px of the frozen columns / rows."""
        return (
            self.sheet.cols.position(self.sheet.freeze_cols),
            self.sheet.rows.position(self.sheet.freeze_rows),
        )

    def col_x(self, col: int) -> float:
        offset = 0 if col < self.sheet.freeze_cols else self._offsets()[0]
        return self._rhw + self.sheet.cols.position(col) - offset

    def row_y(self, row: int) -> float:
        offset = 0 if row < self.sheet.freeze_rows else self._offsets()[1]
        return HEADER_HEIGHT + self.sheet.rows.position(row) - offset

    def _col_at(self, x: float) -> int:
        rel = max(0.0, x - self._rhw)
        fw = self._frozen_size()[0]
        return self.sheet.cols.index_at(rel if rel < fw else rel + self._offsets()[0])

    def _row_at(self, y: float) -> int:
        rel = max(0.0, y - HEADER_HEIGHT)
        fh = self._frozen_size()[1]
        return self.sheet.rows.index_at(rel if rel < fh else rel + self._offsets()[1])

    def cell_rect(self, row: int, col: int) -> Rect:
        return (
            self.col_x(col),
            self.row_y(row),
            self.sheet.cols.size(col),
            self.sheet.rows.size(row),
        )

    def merged_rect(self, row: int, col: int) -> Rect:
        """Rect of the cell or its merge (positioned by the top-left cell's pane)."""
        m = self.sheet.merge_at(row, col)
        if m is None:
            return self.cell_rect(row, col)
        return self.pane_rect(m, Range.cell(m.top, m.left))

    def pane_rect(self, rng: Range, region: Range) -> Rect:
        """Rectangle of rng as placed by the pane (frozen or scrolled) showing `region`.

        A merge crossing a freeze line is cut there; each pane uses its own scroll offset.
        """
        hval, vval = self._offsets()
        cols, rows = self.sheet.cols, self.sheet.rows
        xo = 0 if region.left < self.sheet.freeze_cols else hval
        yo = 0 if region.top < self.sheet.freeze_rows else vval
        x = self._rhw + cols.position(rng.left) - xo
        y = HEADER_HEIGHT + rows.position(rng.top) - yo
        return (
            x,
            y,
            cols.position(rng.right + 1) - cols.position(rng.left),
            rows.position(rng.bottom + 1) - rows.position(rng.top),
        )

    def range_rect(self, rng: Range) -> Rect:
        x1, y1 = self.col_x(rng.left), self.row_y(rng.top)
        x2 = self.col_x(rng.right) + self.sheet.cols.size(rng.right)
        y2 = self.row_y(rng.bottom) + self.sheet.rows.size(rng.bottom)
        return x1, y1, x2 - x1, y2 - y1

    def _spans(self) -> tuple[list, list]:
        """Visible (first, last, clip_start, clip_end) row and column spans: frozen (if any),
        then scrolled."""
        hval, vval = self._offsets()
        w, h = self.view_width(), self.view_height()
        fw, fh = self._frozen_size()
        fr, fc = self.sheet.freeze_rows, self.sheet.freeze_cols
        cols, rows = self.sheet.cols, self.sheet.rows
        col_spans, row_spans = [], []
        if fc:
            col_spans.append((0, fc - 1, self._rhw, min(w, self._rhw + fw)))
        if self._rhw + fw < w:
            c0 = max(fc, cols.index_at(fw + hval))
            c1 = min(MAX_COLS - 1, cols.index_at(hval + w - self._rhw))
            col_spans.append((c0, max(c0, c1), self._rhw + fw, w))
        if fr:
            row_spans.append((0, fr - 1, HEADER_HEIGHT, min(h, HEADER_HEIGHT + fh)))
        if HEADER_HEIGHT + fh < h:
            r0 = max(fr, rows.index_at(fh + vval))
            r1 = min(MAX_ROWS - 1, rows.index_at(vval + h - HEADER_HEIGHT))
            row_spans.append((r0, max(r0, r1), HEADER_HEIGHT + fh, h))
        return row_spans, col_spans

    def _visible(self) -> tuple[int, int, int, int]:
        """(first_row, last_row, first_col, last_col) of the scrolled area."""
        row_spans, col_spans = self._spans()
        r0, r1 = row_spans[-1][:2] if row_spans else (0, 0)
        c0, c1 = col_spans[-1][:2] if col_spans else (0, 0)
        return r0, r1, c0, c1

    # ------------------------------------------------------- scrolling

    def _row_header_width(self) -> int:
        vval = self._offsets()[1]
        last = self.sheet.rows.index_at(vval + max(0, self.view_height())) + 1
        layout = self.create_pango_layout("8" * len(str(last)))
        return max(MIN_ROW_HEADER, layout.get_pixel_size()[0] + 2 * PAD + 6)

    def _update_extents(self) -> None:
        if self._updating_adj or self.sheet is None:
            return
        self._updating_adj = True
        try:
            self._rhw = self._row_header_width()
            rows, cols = self.sheet.extent()
            ar, ac = self.selection.cursor
            fw, fh = self._frozen_size()
            w = max(1, self.view_width() - self._rhw - fw)
            h = max(1, self.view_height() - HEADER_HEIGHT - fh)
            if self._vadj is not None:
                v = self._vadj.get_value()
                lines = self.sheet.rows
                last = lines.index_at(fh + v + h)
                n = min(
                    MAX_ROWS, max(rows, ar + 1, last + 1) + max(100, last - lines.index_at(fh + v))
                )
                upper = max(1, lines.position(n) - fh)
                self._vadj.configure(min(v, max(0, upper - h)), 0, upper, lines.default, h * 0.9, h)
            if self._hadj is not None:
                v = self._hadj.get_value()
                lines = self.sheet.cols
                last = lines.index_at(fw + v + w)
                n = min(
                    MAX_COLS, max(cols, ac + 1, last + 1) + max(10, last - lines.index_at(fw + v))
                )
                upper = max(1, lines.position(n) - fw)
                self._hadj.configure(min(v, max(0, upper - w)), 0, upper, lines.default, w * 0.9, w)
        finally:
            self._updating_adj = False

    def _on_scrolled(self, _adj) -> None:
        self._update_extents()
        self.queue_allocate()
        self.queue_draw()

    def scroll_to(self, row: int, col: int, _relayout: bool = False) -> None:
        """Scroll minimally to show the cell fully; re-applied at the next allocation in
        case the size changes meanwhile."""
        if not _relayout:
            self._scroll_target = (row, col)
        self._update_extents()
        fw, fh = self._frozen_size()
        if self._vadj is not None and row >= self.sheet.freeze_rows:
            top = self.sheet.rows.position(row) - fh
            bottom = top + self.sheet.rows.size(row)
            v, page = self._vadj.get_value(), self._vadj.get_page_size()
            if top < v:
                self._vadj.set_value(top)
            elif bottom > v + page:
                if bottom > self._vadj.get_upper():
                    self._update_extents()
                self._vadj.set_value(bottom - page)
        if self._hadj is not None and col >= self.sheet.freeze_cols:
            left = self.sheet.cols.position(col) - fw
            right = left + self.sheet.cols.size(col)
            v, page = self._hadj.get_value(), self._hadj.get_page_size()
            if left < v:
                self._hadj.set_value(left)
            elif right > v + page:
                self._hadj.set_value(min(left, right - page))

    # ----------------------------------------------------- hit testing

    def _fill_handle_pos(self):
        if self.editing or self.selection.is_multiple:
            return None, None
        sel = self.selection.range
        if sel.bottom >= MAX_ROWS - 1 or sel.right >= MAX_COLS - 1:
            return None, None
        x, y, w, h = self.range_rect(sel)
        return x + w, y + h

    def list_rule(self):
        """List validation rule offering a drop-down at the active cell."""
        if self.sheet is None or not self.sheet.validation:
            return None
        rule = validation.rule_at(self.sheet, *self.selection.active)
        if rule is None or rule.kind != "list" or not rule.dropdown:
            return None
        return rule

    def dropdown_rect(self) -> Rect | None:
        """Drop-down button right of the active cell; None while editing."""
        if self.editing or self.list_rule() is None:
            return None
        x, y, w, h = self.merged_rect(*self.selection.active)
        if w <= 0 or h <= 0:
            return None
        # top-aligned, so the fill handle at the bottom corner stays reachable
        return x + w, y, DROPDOWN, min(h, DROPDOWN + 2)

    def filter_button_rect(self, cell: Rect) -> Rect:
        """Filter button inside a header cell's rect."""
        x, y, w, h = cell
        size = max(10, min(FILTER_BUTTON, h - 4, w - 4))
        return x + w - size - 2, y + (h - size) / 2, size, size

    def filter_area_at_header(self, r: int, c: int):
        """Filter area whose button row contains (r, c)."""
        if not (self.sheet.tables or self.sheet.autofilter):
            return None
        area = filters.area_at(self.sheet, r, c)
        if area is None or not area.buttons or area.header != r:
            return None
        return area

    def hit(self, x: float, y: float) -> tuple[str, int, int]:
        """(kind, row, col); kind: corner, col, row, col-border, row-border, fill, dropdown,
        filter or cell."""
        rhw = self._rhw
        if y < HEADER_HEIGHT and x < rhw:
            return "corner", -1, -1
        if y < HEADER_HEIGHT:
            c = self._col_at(x)
            left, right = self.col_x(c), self.col_x(c) + self.sheet.cols.size(c)
            # a border at hidden columns belongs to the visible column before them
            if abs(x - right) <= GRAB:
                return "col-border", -1, self.sheet.cols.next_visible(c, -1)
            if abs(x - left) <= GRAB and c > 0:
                return "col-border", -1, self.sheet.cols.next_visible(c - 1, -1)
            return "col", -1, c
        if x < rhw:
            r = self._row_at(y)
            top, bottom = self.row_y(r), self.row_y(r) + self.sheet.rows.size(r)
            if abs(y - bottom) <= GRAB:
                return "row-border", self.sheet.rows.next_visible(r, -1), -1
            if abs(y - top) <= GRAB and r > 0:
                return "row-border", self.sheet.rows.next_visible(r - 1, -1), -1
            return "row", r, -1
        hx, hy = self._fill_handle_pos()
        if hx is not None and abs(x - hx) <= FILL_HANDLE and abs(y - hy) <= FILL_HANDLE:
            return "fill", -1, -1
        button = self.dropdown_rect()
        if button is not None:
            bx, by, bw, bh = button
            if bx <= x < bx + bw and by <= y < by + bh:
                return "dropdown", *self.selection.active
        r, c = self._row_at(y), self._col_at(x)
        if self.filter_area_at_header(r, c) is not None:
            bx, by, bw, bh = self.filter_button_rect(self.cell_rect(r, c))
            if bx <= x < bx + bw and by <= y < by + bh:
                return "filter", r, c
        return "cell", r, c

    def _cell_at_clamped(self, x: float, y: float) -> tuple[int, int]:
        return self._row_at(y), self._col_at(x)
