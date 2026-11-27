"""GridView drawing mixin: cells, headers, borders, selection, markers."""

import math
from typing import TYPE_CHECKING, Any, Callable, Protocol

from gi.repository import Adw, Gdk, GLib, Graphene, Gsk, Gtk, Pango

from ...core.features import filters, links, tables, validation
from ...core.model.address import MAX_COLS, MAX_ROWS, Axis, Range, col_name
from ...core.presentation import display
from ...core.presentation.border_layout import (
    cell_border_lines,
    cell_diagonal_lines,
    grid_line_segments,
)
from ...core.presentation.formatting import format_color
from ..paint import colors
from ..paint.cells import PAD, place_cell_text
from .geometry import FILL_HANDLE, HEADER_HEIGHT

OVERFLOW_REACH = 64  # columns beyond a pane's edge searched for text overflowing into it
_DARK_LINK_FG = "#99c1f1"  # GNOME palette blue 1, shown instead of links.LINK_FG in dark mode
NOTE_ICON = 12  # px size of the note marker

_SEARCH_HIGHLIGHT = Gdk.RGBA()
_SEARCH_HIGHLIGHT.parse("#f6d32d")  # GNOME palette yellow 2


def _subtract(a: Range, b: Range) -> list[Range]:
    """Rectangles covering a minus b (at most four)."""
    inter = a.intersect(b)
    if inter is None:
        return [a]
    pieces = []
    if a.top < inter.top:
        pieces.append(Range(a.top, a.left, inter.top - 1, a.right))
    if inter.bottom < a.bottom:
        pieces.append(Range(inter.bottom + 1, a.left, a.bottom, a.right))
    if a.left < inter.left:
        pieces.append(Range(inter.top, a.left, inter.bottom, inter.left - 1))
    if inter.right < a.right:
        pieces.append(Range(inter.top, inter.right + 1, inter.bottom, a.right))
    return pieces


def _draw_border_line(
    snapshot, color, border, horizontal: bool, pos: float, start: float, end: float
):
    """Border line centred on `pos`, extended by half its width so corners join."""
    width = border.width
    start, end = start - width / 2, end + width / 2
    # double: two 1 px lines with a 1 px gap
    offsets = (
        [(-width / 2, 1), (width / 2 - 1, 1)] if border.line == "double" else [(-width / 2, width)]
    )
    dash = border.dash
    for offset, thickness in offsets:
        a = start
        while a < end:
            b = min(end, a + dash[0]) if dash else end
            if horizontal:
                snapshot.append_color(color, _rect(a, pos + offset, b - a, thickness))
            else:
                snapshot.append_color(color, _rect(pos + offset, a, thickness, b - a))
            a = b + (dash[1] if dash else 0)


def _draw_diagonal(snapshot, color, line) -> None:
    """Diagonal border line, clipped to its cell; double: two 1 px lines."""
    x0, y0, x1, y1 = line.ends
    length = math.hypot(x1 - x0, y1 - y0)
    nx, ny = (y0 - y1) / length, (x1 - x0) / length  # unit normal
    border = line.border
    lines = [(-1, 1), (1, 1)] if border.line == "double" else [(0, border.width)]
    snapshot.push_clip(_rect(*line.box))
    for offset, width in lines:
        builder = Gsk.PathBuilder.new()
        builder.move_to(x0 + nx * offset, y0 + ny * offset)
        builder.line_to(x1 + nx * offset, y1 + ny * offset)
        stroke = Gsk.Stroke.new(width)
        if border.dash:
            stroke.set_dash(list(border.dash))
        snapshot.append_stroke(builder.to_path(), stroke, color)
    snapshot.pop()


def note_markup(note) -> str:
    """Pango markup of a note: the author in bold, then the text."""
    text = GLib.markup_escape_text(note.text)
    if note.author:
        return f"<b>{GLib.markup_escape_text(note.author)}</b>\n{text}"
    return text


def _rect(x, y, w, h) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


def _rgba(base: Gdk.RGBA, alpha: float) -> Gdk.RGBA:
    c = base.copy()
    c.alpha = base.alpha * alpha
    return c


class _Pane:
    """Drawing state of one (frozen or scrolled) region: colours, cell edges, displayed cells."""

    def __init__(self, grid, region: Range, fg, accent, grid_color):
        self.region, self.fg, self.accent, self.grid_color = region, fg, accent, grid_color
        r0, c0, r1, c1 = region.top, region.left, region.bottom, region.right
        sheet = grid.sheet
        # the last edge comes from the last line's own position, since the next line
        # may belong to the other (frozen/scrolled) region
        self.xs = [grid.col_x(c) for c in range(c0, c1 + 1)]
        self.xs.append(self.xs[-1] + sheet.cols.size(c1))
        self.ys = [grid.row_y(r) for r in range(r0, r1 + 1)]
        self.ys.append(self.ys[-1] + sheet.rows.size(r1))
        # cells as displayed (table look, conditional formatting); merges are drawn from
        # their top-left cell, which may lie outside this region
        self.shown = display.region(sheet, region, grid.conditional)

    def box(self, r: int, c: int) -> tuple[float, float, float, float]:
        """(x, y, width, height) of a cell of the region."""
        i, j = c - self.region.left, r - self.region.top
        return self.xs[i], self.ys[j], self.xs[i + 1] - self.xs[i], self.ys[j + 1] - self.ys[j]


if TYPE_CHECKING:
    from ...core.editing.clipboard import ClipboardState
    from ...core.editing.selection import Selection
    from ...core.features.conditional import Evaluator
    from ...core.model.sheet import Sheet
    from ...core.model.workbook import Workbook
    from ...core.presentation.localization import NumberLocale


class GridRenderHost(Protocol):
    """What GridRenderMixin needs from its host besides the Gtk.Widget API."""

    # model and state
    sheet: Sheet
    wb: Workbook
    selection: Selection
    conditional: Evaluator
    locale: NumberLocale
    editing: bool
    editor: Gtk.Widget
    show_notes: bool
    circle_invalid: bool
    invalid_cells: Callable[[], set]
    _detached: bool
    _drag: dict | None
    _edit_pos: tuple[int, int] | None
    _pick: dict | None
    _search_hits: set[tuple[int, int]]
    clipboard_state: ClipboardState | None  # GridView class attribute
    # geometry (GridGeometryMixin)
    _rhw: float
    _spans: Any
    _fill_handle_pos: Callable[[], tuple]
    _frozen_size: Callable[..., Any]
    _visible: Callable[[], tuple]
    cell_rect: Callable[..., tuple]
    col_x: Callable[[int], float]
    dropdown_rect: Callable[..., Any]
    filter_button_rect: Callable[..., tuple]
    hit: Callable[[float, float], tuple[str, int, int]]
    merged_rect: Callable[..., tuple]
    pane_rect: Callable[..., tuple]
    range_rect: Callable[..., tuple]
    row_y: Callable[[int], float]


class GridRenderMixin:
    def _snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.view_width(), self.view_height()
        if width <= 0 or height <= 0 or self.sheet is None:
            return
        fg = self.get_color()
        accent = Adw.StyleManager.get_default().get_accent_color_rgba()
        grid_color = _rgba(fg, 0.12)
        header_bg = _rgba(fg, 0.05)
        rhw = self._rhw
        sel = self.selection.range
        row_spans, col_spans = self._spans()

        # ------------------------------------------- cell area, per region
        for r0, r1, cy0, cy1 in row_spans:
            for c0, c1, cx0, cx1 in col_spans:
                snapshot.push_clip(_rect(cx0, cy0, cx1 - cx0, cy1 - cy0))
                self._draw_region(snapshot, Range(r0, c0, r1, c1), fg, accent, grid_color)
                snapshot.pop()

        # active cell: drop-down button, note and input message (above the panes)
        if self.sheet.validation or (self.show_notes and self.sheet.notes):
            snapshot.push_clip(_rect(rhw, HEADER_HEIGHT, width - rhw, height - HEADER_HEIGHT))
            self._draw_active_cell_info(snapshot, fg, width, height)
            snapshot.pop()

        # ------------------------------------------------------ headers
        sel_color = _rgba(accent, 0.22)
        hidden_color = _rgba(fg, 0.35)
        snapshot.append_color(header_bg, _rect(0, 0, width, HEADER_HEIGHT))
        snapshot.append_color(header_bg, _rect(0, HEADER_HEIGHT, rhw, height - HEADER_HEIGHT))

        for c0, c1, cx0, cx1 in col_spans:
            snapshot.push_clip(_rect(cx0, 0, cx1 - cx0, HEADER_HEIGHT))
            for c in range(c0, c1 + 1):
                x, w = self.col_x(c), self.sheet.cols.size(c)
                if w == 0:
                    # hidden columns: a marker on the border between their neighbours
                    snapshot.append_color(hidden_color, _rect(x - 2, 0, 3, HEADER_HEIGHT))
                    continue
                selected = sel.left <= c <= sel.right
                if selected:
                    snapshot.append_color(sel_color, _rect(x, 0, w, HEADER_HEIGHT))
                self._draw_label(
                    snapshot, fg, col_name(c), x, 0, w, HEADER_HEIGHT, "center", bold=selected
                )
                snapshot.append_color(grid_color, _rect(x + w - 1, 0, 1, HEADER_HEIGHT))
            snapshot.pop()

        for r0, r1, cy0, cy1 in row_spans:
            snapshot.push_clip(_rect(0, cy0, rhw, cy1 - cy0))
            for r in range(r0, r1 + 1):
                y, h = self.row_y(r), self.sheet.rows.size(r)
                if h == 0:
                    snapshot.append_color(hidden_color, _rect(0, y - 2, rhw, 3))
                    continue
                selected = sel.top <= r <= sel.bottom
                if selected:
                    snapshot.append_color(sel_color, _rect(0, y, rhw, h))
                self._draw_label(snapshot, fg, str(r + 1), 0, y, rhw, h, "center", bold=selected)
                snapshot.append_color(grid_color, _rect(0, y + h - 1, rhw, 1))
            snapshot.pop()

        snapshot.append_color(_rgba(fg, 0.2), _rect(0, HEADER_HEIGHT - 1, width, 1))
        snapshot.append_color(_rgba(fg, 0.2), _rect(rhw - 1, 0, 1, height))

        # freeze lines
        fw, fh = self._frozen_size()
        freeze_color = _rgba(fg, 0.45)
        if self.sheet.freeze_cols:
            snapshot.append_color(freeze_color, _rect(rhw + fw - 1, 0, 1.5, height))
        if self.sheet.freeze_rows:
            snapshot.append_color(freeze_color, _rect(0, HEADER_HEIGHT + fh - 1, width, 1.5))

    def _draw_region(self, snapshot, region: Range, fg, accent, grid_color) -> None:
        """Draw the cells of one (frozen or scrolled) region; caller clips."""
        p = _Pane(self, region, fg, accent, grid_color)
        self._draw_backgrounds(snapshot, p)
        self._draw_lines(snapshot, p)
        self._draw_decorations(snapshot, p)
        self._draw_texts(snapshot, p)
        self._draw_overlays(snapshot, p)
        if self.circle_invalid and self.sheet.validation:
            self._draw_invalid(snapshot, p)
        if self.sheet.drawings:
            self._draw_drawings(snapshot, region, accent)

    def _draw_invalid(self, snapshot, p: _Pane) -> None:
        """Red ovals around cells whose value breaks their data validation."""
        red = Gdk.RGBA()
        red.parse("#e01b24")
        stroke = Gsk.Stroke.new(2)
        for r, c in self.invalid_cells():
            if not p.region.contains(r, c):
                continue
            x, y, w, h = p.box(r, c)
            if w <= 4 or h <= 4:
                continue
            builder = Gsk.PathBuilder.new()
            rounded = Gsk.RoundedRect()
            rounded.init_from_rect(_rect(x + 1, y + 1, w - 2, h - 2), min(w, h) / 2 - 1)
            builder.add_rounded_rect(rounded)
            snapshot.append_stroke(builder.to_path(), stroke, red)

    def _draw_backgrounds(self, snapshot, p: _Pane) -> None:
        """Table fills, cell backgrounds, search matches, selection fill."""
        region, accent = p.region, p.accent
        # tables: the style's fills (cell backgrounds go on top)
        if self.sheet.tables:
            for table in self.sheet.tables:
                if table.range.intersect(region) is None:
                    continue
                for band, bg in tables.fills(table):
                    piece = band.intersect(region)
                    if piece is not None:
                        color = colors.rgba(bg)
                        snapshot.append_color(color, _rect(*self.pane_rect(piece, region)))

        for r, c, cell in p.shown.cells:
            if (r, c) in p.shown.merged:
                continue
            bg = colors.rgba(cell.style.bg)
            if bg is not None:
                snapshot.append_color(bg, _rect(*p.box(r, c)))
        for m in p.shown.merges:
            anchor = p.shown.anchors[m]
            bg = colors.rgba(anchor.style.bg) if anchor is not None else None
            if bg is not None:
                snapshot.append_color(bg, _rect(*self.pane_rect(m, region)))

        if self._search_hits:
            hit_color = _rgba(_SEARCH_HIGHLIGHT, 0.45)
            for r, c in self._search_hits:
                if region.contains(r, c):
                    x, y, w, h = self.cell_rect(r, c)
                    snapshot.append_color(hit_color, _rect(x, y, w, h))

        # selection fill (everything except the active cell)
        sel = self.selection.range
        vis = region.intersect(sel)
        if vis is not None and not sel.is_cell:
            fill_color = _rgba(accent, 0.14)
            ar, ac = self.selection.active
            x, y, w, h = self.range_rect(vis)
            active = self.sheet.merge_at(ar, ac) or Range.cell(ar, ac)
            ax, ay, aw, ah = self.pane_rect(active, region)
            if vis.intersect(active) is not None:
                for rx, ry, rw, rh in (
                    (x, y, w, ay - y),
                    (x, ay + ah, w, y + h - ay - ah),
                    (x, ay, ax - x, ah),
                    (ax + aw, ay, x + w - ax - aw, ah),
                ):
                    if rw > 0 and rh > 0:
                        snapshot.append_color(fill_color, _rect(rx, ry, rw, rh))
            else:
                snapshot.append_color(fill_color, _rect(x, y, w, h))

    def _draw_lines(self, snapshot, p: _Pane) -> None:
        """Grid lines (interrupted inside merged ranges), then cell borders centred on them,
        then diagonal borders."""
        region, xs, ys, merges = p.region, p.xs, p.ys, p.shown.merges

        def rect(rng: Range):
            return self.pane_rect(rng, region)

        top, bottom = ys[0], ys[-1]
        left, right = xs[0], xs[-1]
        for i, x in enumerate(xs):
            for a, b in grid_line_segments(top, bottom, merges, Axis.COL, region.left + i, rect):
                snapshot.append_color(p.grid_color, _rect(x - 1, a, 1, b - a))
        for i, y in enumerate(ys):
            for a, b in grid_line_segments(left, right, merges, Axis.ROW, region.top + i, rect):
                snapshot.append_color(p.grid_color, _rect(a, y - 1, b - a, 1))

        for line in cell_border_lines(self.sheet, region, rect, offset=-0.5):
            color = colors.rgba(line.border.color) or p.fg
            _draw_border_line(
                snapshot, color, line.border, line.horizontal, line.pos, line.start, line.end
            )
        for diagonal in cell_diagonal_lines(self.sheet, region, rect, offset=-0.5):
            _draw_diagonal(snapshot, colors.rgba(diagonal.border.color) or p.fg, diagonal)

    def _draw_decorations(self, snapshot, p: _Pane) -> None:
        """Filter buttons, table style lines, markers on non-recalculable imported results."""
        region, fg = p.region, p.fg
        for area in (
            filters.areas(self.sheet) if (self.sheet.tables or self.sheet.autofilter) else ()
        ):
            row = area.header
            if not area.buttons or row is None or not region.top <= row <= region.bottom:
                continue
            for c in range(
                max(area.data.left, region.left), min(area.data.right, region.right) + 1
            ):
                if self.sheet.cols.is_hidden(c):
                    continue
                self._draw_filter_button(snapshot, fg, area, c - area.data.left, p.box(row, c))

        # the table style's lines (also the one above a totals row)
        for table in self.sheet.tables:
            for row, color in tables.row_lines(table):
                top = min(row, MAX_ROWS - 1)
                if not region.top <= top <= region.bottom:
                    continue
                piece = Range(top, table.range.left, top, table.range.right).intersect(region)
                if piece is not None:
                    x, y, w, h = self.pane_rect(piece, region)
                    edge = y + h if row > top else y  # below the last sheet row
                    snapshot.append_color(colors.rgba(color), _rect(x, edge - 0.5, w, 1))

        marker = _rgba(fg, 0.45)
        for r, c, cell in p.shown.cells:
            if cell.fallback is not None and not self.sheet.is_covered(r, c):
                x, y, _w, _h = p.box(r, c)
                builder = Gsk.PathBuilder.new()
                builder.move_to(x, y)
                builder.line_to(x + 6, y)
                builder.line_to(x, y + 6)
                builder.close()
                snapshot.append_fill(builder.to_path(), Gsk.FillRule.WINDING, marker)

    def _draw_texts(self, snapshot, p: _Pane) -> None:
        """Cell texts (merged ranges from their top-left cell), note icons."""
        region, fg, merges = p.region, p.fg, p.shown.merges
        rows, cols = self.sheet.rows, self.sheet.cols
        for r, c, cell in p.shown.cells:
            if (self.editing and (r, c) == self._edit_pos) or (r, c) in p.shown.merged:
                continue
            if rows.is_hidden(r) or cols.is_hidden(c):
                continue
            self._draw_cell_text(
                snapshot, fg, r, c, cell, *p.box(r, c), region.right + 1, start=region.left - 1
            )
        for r, c, cell, box in self._outside_texts(p):
            self._draw_cell_text(
                snapshot, fg, r, c, cell, *box, region.right + 1, start=region.left - 1
            )
        for m in merges:
            cell = p.shown.anchors[m]
            if cell is None or (self.editing and (m.top, m.left) == self._edit_pos):
                continue
            self._draw_cell_text(
                snapshot,
                fg,
                m.top,
                m.left,
                cell,
                *self.pane_rect(m, region),
                region.right + 1,
                overflow=False,
            )

        # notes: an icon in the top-right corner of their cell (merge), unless hidden
        if self.sheet.notes and self.show_notes:
            color = _rgba(fg, 0.6)
            for (r, c), _note in self.sheet.notes.items():
                m = self.sheet.merge_at(r, c) if merges else None
                if m is not None:
                    if (r, c) != (m.top, m.left) or m.intersect(region) is None:
                        continue
                    x, y, w, h = self.pane_rect(m, region)
                elif region.contains(r, c) and not (rows.is_hidden(r) or cols.is_hidden(c)):
                    x, y, w, h = p.box(r, c)
                else:
                    continue
                self._draw_note_icon(snapshot, color, x + w, y, h)

    def _outside_texts(self, p: _Pane):
        """(row, col, cell, box) of the nearest filled cell per row beyond the pane's left and
        right edge (within OVERFLOW_REACH columns), whose text may overflow into the pane.
        Only for the scrolled columns: frozen ones are not next to them on screen."""
        sheet, region = self.sheet, p.region
        fc = sheet.freeze_cols
        if region.left < fc:
            return
        rows, cols = sheet.rows, sheet.cols
        sides = []
        if region.left > fc:
            sides.append(
                (
                    Range(
                        region.top,
                        max(fc, region.left - OVERFLOW_REACH),
                        region.bottom,
                        region.left - 1,
                    ),
                    max,
                )
            )
        if region.right < MAX_COLS - 1:
            sides.append(
                (
                    Range(
                        region.top,
                        region.right + 1,
                        region.bottom,
                        min(MAX_COLS - 1, region.right + OVERFLOW_REACH),
                    ),
                    min,
                )
            )
        left_x = p.xs[0] - cols.position(region.left)
        right_x = p.xs[-1] - cols.position(region.right + 1)
        for strip, nearest in sides:
            found: dict[int, tuple[int, Any]] = {}
            for r, c, cell in display.region(sheet, strip, self.conditional).cells:
                if not sheet.filled(r, c):
                    continue  # an empty cell with a background
                if r not in found or nearest(c, found[r][0]) == c:
                    found[r] = (c, cell)
            for r, (c, cell) in found.items():
                if (
                    rows.is_hidden(r)
                    or cols.is_hidden(c)
                    or (sheet.merges and sheet.merge_at(r, c))
                ):
                    continue
                if self.editing and (r, c) == self._edit_pos:
                    continue
                x = (left_x if c < region.left else right_x) + cols.position(c)
                j = r - region.top
                yield r, c, cell, (x, p.ys[j], cols.size(c), p.ys[j + 1] - p.ys[j])

    def _draw_overlays(self, snapshot, p: _Pane) -> None:
        """Selection border (dotted while cut), active cell, spill area, fill target, ref pick,
        cut outline, fill handle."""
        region, fg, accent = p.region, p.fg, p.accent
        sel = self.selection.range
        cut = self.clipboard_state.cut_in(self.sheet) if self.clipboard_state else None
        sel_is_cut = cut is not None and cut.intersect(sel) is not None
        self._draw_range_outline(snapshot, sel, accent, 2, region, dash=2 if sel_is_cut else 0)
        active = self.sheet.merge_at(*self.selection.active) or Range.cell(*self.selection.active)
        if sel != active:
            self._draw_range_outline(snapshot, active, accent, 1, region)
        # the cells the active cell's formula spills into (or spills from)
        spill = self.sheet.spill_at(*self.selection.active) if self.sheet.spills else None
        if spill is not None and spill[1].area != sel:
            self._draw_range_outline(snapshot, spill[1].area, _rgba(accent, 0.8), 1, region, dash=3)
        if self._drag and self._drag.get("mode") == "fill" and self._drag.get("target"):
            self._draw_range_outline(
                snapshot, self._drag["target"], _rgba(fg, 0.7), 1, region, dash=4
            )
        if self._pick is not None:
            self._draw_range_outline(
                snapshot, self._pick["range"], _rgba(accent, 0.9), 2, region, dash=4
            )
        # cut outline, only around cut cells that are not selected
        if cut is not None:
            for piece in _subtract(cut, sel):
                part = piece.intersect(region)
                if part is not None:
                    self._draw_range_outline(snapshot, cut, _rgba(fg, 0.85), 2, part, dash=2)
        hx, hy = self._fill_handle_pos()
        if hx is not None and region.contains(
            min(sel.bottom, MAX_ROWS - 1), min(sel.right, MAX_COLS - 1)
        ):
            snapshot.append_color(
                accent, _rect(hx - FILL_HANDLE / 2, hy - FILL_HANDLE / 2, FILL_HANDLE, FILL_HANDLE)
            )

    def _draw_filter_button(self, snapshot, fg, area, column: int, cell) -> None:
        x, y, w, h = self.filter_button_rect(cell)
        filtered = area.criterion(column) is not None
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(_rect(x, y, w, h), 3)
        snapshot.push_rounded_clip(rounded)
        snapshot.append_color(_rgba(fg, 0.16 if filtered else 0.08), _rect(x, y, w, h))
        snapshot.pop()
        snapshot.append_border(rounded, [1] * 4, [_rgba(fg, 0.25)] * 4)
        sort = area.sort
        if filtered:
            icon = "exqui-filter-symbolic"
        elif sort is not None and sort[0] == column:
            icon = "exqui-sort-descending-symbolic" if sort[1] else "exqui-sort-ascending-symbolic"
        else:
            cx, cy = x + w / 2, y + h / 2
            builder = Gsk.PathBuilder.new()
            builder.move_to(cx - 3.5, cy - 1.5)
            builder.line_to(cx, cy + 2)
            builder.line_to(cx + 3.5, cy - 1.5)
            snapshot.append_stroke(builder.to_path(), Gsk.Stroke.new(1.5), fg)
            return
        size = int(min(w, h) - 6)
        self._draw_icon(snapshot, icon, x + (w - size) / 2, y + (h - size) / 2, size, fg)

    def _draw_icon(self, snapshot, name: str, x: float, y: float, size: int, color) -> None:
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        icon = theme.lookup_icon(
            name,
            None,
            size,
            self.get_scale_factor(),
            Gtk.TextDirection.NONE,
            Gtk.IconLookupFlags(0),
        )
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x, y))
        icon.snapshot_symbolic(snapshot, size, size, [color])
        snapshot.restore()

    def _draw_note_icon(self, snapshot, color, right: float, top: float, height: float) -> None:
        size = max(6, min(NOTE_ICON, int(height) - 4))
        self._draw_icon(snapshot, "exqui-comment-symbolic", right - size - 2, top + 2, size, color)

    def _active_cell_markups(self) -> list[str]:
        """Pango markup of the active cell's note (if shown) and validation input message."""
        boxes = []
        pos = self.selection.active
        note = self.sheet.notes.get(pos) if self.show_notes else None
        if note is not None:
            boxes.append(note_markup(note))
        rule = validation.rule_at(self.sheet, *pos) if self.sheet.validation else None
        if rule is not None and rule.has_prompt:
            parts = []
            if rule.prompt_title:
                parts.append(f"<b>{GLib.markup_escape_text(rule.prompt_title)}</b>")
            if rule.prompt:
                parts.append(GLib.markup_escape_text(rule.prompt))
            boxes.append("\n".join(parts))
        return boxes

    def _draw_active_cell_info(self, snapshot, fg, width, height) -> None:
        """List drop-down button, always-shown notes, and the active cell's note/input message
        boxes (below the cell, above if no room)."""

        def box(x, y, w, h, radius):
            self._info_box(snapshot, fg, x, y, w, h, radius)

        if self.show_notes:
            self._draw_shown_notes(snapshot, fg, width, height)

        button = self.dropdown_rect()
        if button is not None:
            x, y, w, h = button
            box(x, y, w, h, 3)
            cx, cy = x + w / 2, y + h / 2
            builder = Gsk.PathBuilder.new()
            builder.move_to(cx - 4, cy - 2)
            builder.line_to(cx, cy + 2)
            builder.line_to(cx + 4, cy - 2)
            snapshot.append_stroke(builder.to_path(), Gsk.Stroke.new(1.5), fg)

        markups = self._active_cell_markups()
        if not markups:
            return
        pad, gap = 8, 4
        layouts = []
        for markup in markups:
            layout = self.create_pango_layout(None)
            layout.set_markup(markup, -1)
            layout.set_width(240 * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layouts.append(layout)
        sizes = [(tw + 2 * pad, th + 2 * pad) for tw, th in (lo.get_pixel_size() for lo in layouts)]
        total = sum(bh for _bw, bh in sizes) + gap * len(sizes)
        x, y, w, h = self.merged_rect(*self.selection.active)
        by = y + h + gap
        if by + total > height and y - total >= HEADER_HEIGHT:
            by = y - total  # no room below the cell
        for layout, (bw, bh) in zip(layouts, sizes):
            bx = min(x + PAD, width - bw - 4)
            box(bx, by, bw, bh, 6)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(bx + pad, by + pad))
            snapshot.append_layout(layout, fg)
            snapshot.restore()
            by += bh + gap

    def _info_box(self, snapshot, fg, x, y, w, h, radius) -> None:
        """Popover-like box."""
        dark = Adw.StyleManager.get_default().get_dark()
        bg = Gdk.RGBA()
        bg.parse("#383838" if dark else "#ffffff")  # like popovers
        # keep the struct referenced: init_from_rect() returns a pointer into it
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(_rect(x, y, w, h), radius)
        snapshot.append_outset_shadow(rounded, _rgba(fg, 0.15), 0, 1, 0, 3)
        snapshot.push_rounded_clip(rounded)
        snapshot.append_color(bg, _rect(x, y, w, h))
        snapshot.append_color(_rgba(fg, 0.04), _rect(x, y, w, h))
        snapshot.pop()
        snapshot.append_border(rounded, [1] * 4, [_rgba(fg, 0.25)] * 4)

    def _draw_shown_notes(self, snapshot, fg, width, height) -> None:
        """Always-shown notes, right of their cell (except the active cell's)."""
        pad = 8
        for (r, c), note in self.sheet.notes.items():
            if not note.visible or (r, c) == self.selection.active:
                continue
            if self.sheet.rows.is_hidden(r) or self.sheet.cols.is_hidden(c):
                continue
            x, y, w, h = self.merged_rect(r, c)
            if x > width or y > height or x + w < self._rhw or y + h < HEADER_HEIGHT:
                continue
            layout = self.create_pango_layout(None)
            layout.set_markup(note_markup(note), -1)
            layout.set_width(200 * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            tw, th = layout.get_pixel_size()
            bx, by = x + w + 6, y
            self._info_box(snapshot, fg, bx, by, tw + 2 * pad, th + 2 * pad, 6)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(bx + pad, by + pad))
            snapshot.append_layout(layout, fg)
            snapshot.restore()

    def _label_layout(self, text: str, bold=False) -> Pango.Layout:
        layout = self.create_pango_layout(text)
        if bold:
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
            layout.set_attributes(attrs)
        return layout

    def _draw_label(self, snapshot, color, text, x, y, w, h, align, bold=False):
        layout = self._label_layout(text, bold=bold)
        tw, th = layout.get_pixel_size()
        tx = x + (w - tw) / 2 if align == "center" else x + PAD
        snapshot.save()
        snapshot.translate(Graphene.Point().init(tx, y + (h - th) / 2))
        snapshot.append_layout(layout, _rgba(color, 0.75))
        snapshot.restore()

    def link_at_point(self, x: float, y: float):
        """(row, col, Link) if (x, y) is on a linked cell's drawn text, including overflow."""
        if self.sheet is None or self.editing:
            return None
        kind, r, c = self.hit(x, y)
        if kind != "cell":
            return None
        m = self.sheet.merge_at(r, c) if self.sheet.merges else None
        if m is not None:
            r, c = m.top, m.left
        candidates = [(r, c)]
        if m is None and not self.sheet.filled(r, c):
            # unwrapped text of the nearest cell to the left or right may overflow into this one
            for cols in (range(c - 1, max(-1, c - 30), -1), range(c + 1, c + 30)):
                for cc in cols:
                    if self.sheet.filled(r, cc):
                        candidates.append((r, cc))
                        break
        for rr, cc in candidates:
            link = links.link_at(self.wb, self.sheet, rr, cc)
            cell = display.cell(self.sheet, rr, cc, self.conditional)  # as drawn (e.g. bold)
            if link is None or cell is None:
                continue
            bx, by, bw, bh = self.merged_rect(rr, cc)
            placed = place_cell_text(
                self.create_pango_layout,
                self.sheet,
                rr,
                cc,
                cell,
                bx,
                by,
                bw,
                bh,
                self._visible()[3] + 1,
                self.locale,
                overflow=m is None,
            )
            if placed is None:
                continue
            cx, cy, cw, ch = placed.clip
            if not (cx <= x < cx + cw and cy <= y < cy + ch):
                continue
            inside, _index, _trailing = placed.layout.xy_to_index(
                int((x - placed.x) * Pango.SCALE), int((y - placed.y) * Pango.SCALE)
            )
            if inside:
                return rr, cc, link
        return None

    def _draw_cell_text(
        self, snapshot, fg, r, c, cell, x, y, w, h, overflow_end, overflow=True, start=0
    ):
        placed = place_cell_text(
            self.create_pango_layout,
            self.sheet,
            r,
            c,
            cell,
            x,
            y,
            w,
            h,
            overflow_end,
            self.locale,
            overflow=overflow,
            overflow_start=start,
        )
        if placed is None:
            return
        # a colour from the number format ([Red] etc.) wins over the text colour
        fg_spec = cell.style.fg
        if fg_spec == links.LINK_FG and Adw.StyleManager.get_default().get_dark():
            fg_spec = _DARK_LINK_FG  # Excel's link blue is hard to read on dark grey
        color = (
            colors.rgba(format_color(cell.value, cell.style.number_format))
            or colors.rgba(fg_spec)
            or fg
        )
        snapshot.push_clip(_rect(*placed.clip))
        snapshot.save()
        snapshot.translate(Graphene.Point().init(placed.x, placed.y))
        snapshot.append_layout(placed.layout, color)
        snapshot.restore()
        snapshot.pop()

    def _draw_range_outline(
        self, snapshot, rng: Range, color, width: float, region: Range, dash: int = 0
    ) -> None:
        """Outline of rng within one region; only rng's real edges are drawn, so ranges crossing
        a freeze line look continuous. dash > 0: dash length (equal gaps)."""
        part = rng.intersect(region)
        if part is None:
            return
        x, y, w, h = self.range_rect(part)
        # clamp huge ranges to the widget area (plus a margin for the line width)
        x0, y0 = max(x, self._rhw - 4), max(y, HEADER_HEIGHT - 4)
        x1, y1 = min(x + w, self.view_width() + 4), min(y + h, self.view_height() + 4)
        if x1 <= x0 or y1 <= y0:
            return
        edges = []  # (x, y, w, h)
        half = width / 2
        if part.top == rng.top:
            edges.append((x0 - half, y - half, x1 - x0 + width, width))
        if part.bottom == rng.bottom:
            edges.append((x0 - half, y + h - half, x1 - x0 + width, width))
        if part.left == rng.left:
            edges.append((x - half, y0 - half, width, y1 - y0 + width))
        if part.right == rng.right:
            edges.append((x + w - half, y0 - half, width, y1 - y0 + width))
        for ex, ey, ew, eh in edges:
            if not dash:
                snapshot.append_color(color, _rect(ex, ey, ew, eh))
                continue
            horizontal = ew >= eh
            length = ew if horizontal else eh
            for i in range(int(length // (2 * dash)) + 1):
                start_pos = i * 2 * dash
                seg = min(dash, length - start_pos)
                if seg <= 0:
                    break
                if horizontal:
                    snapshot.append_color(color, _rect(ex + start_pos, ey, seg, eh))
                else:
                    snapshot.append_color(color, _rect(ex, ey + start_pos, ew, seg))
