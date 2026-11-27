"""Print / PDF export of a sheet via Gtk.PrintOperation. The used area is paged down, then
across; cells use the on-screen layout rules."""

import math

import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango, PangoCairo  # noqa: E402

from ...core.features import charts, drawings, tables
from ...core.model.address import Axis, Range  # noqa: E402
from ...core.model.sheet import LineSizes, Sheet  # noqa: E402
from ...core.presentation import display  # noqa: E402
from ...core.presentation.border_layout import (
    cell_border_lines,
    cell_diagonal_lines,
    grid_line_segments,
)
from ...core.presentation.formatting import format_color  # noqa: E402
from ...core.presentation.localization import NumberLocale  # noqa: E402
from . import charts as chart_render  # noqa: E402
from . import colors, images  # noqa: E402
from .cells import place_cell_text  # noqa: E402

PX_TO_PT = 72 / 96  # cell sizes are screen pixels at 96 dpi
SCREEN_DPI = 96
FOOTER_HEIGHT = 22  # px reserved at the bottom of each page
GRID_GRAY = 0.8
BORDER_SLACK = 3  # px beyond the page edge for edge borders (thickest line: 3 px)


def _breaks(lines: LineSizes, count: int, limit: float) -> list[tuple[int, int]]:
    """Split lines 0..count-1 into consecutive spans fitting into `limit` px."""
    spans, start, used = [], 0, 0
    for i in range(count):
        size = lines.size(i)
        if used and used + size > limit:
            spans.append((start, i - 1))
            start, used = i, 0
        used += size
    spans.append((start, max(start, count - 1)))
    return spans


def paginate(
    sheet: Sheet, page_w: float, page_h: float
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Pages as ((first_row, last_row), (first_col, last_col)), sizes in px."""
    rows, cols = sheet.extent()
    if rows == 0 or cols == 0:
        return [((0, 0), (0, 0))]
    row_spans = _breaks(sheet.rows, rows, page_h)
    col_spans = _breaks(sheet.cols, cols, page_w)
    return [(rs, cs) for cs in col_spans for rs in row_spans]


def _cairo_line(cr, rgb, border, horizontal: bool, pos: float, start: float, end: float) -> None:
    """A border line centred on pos (screen px; the context is scaled to points)."""
    half = border.width / 2
    cr.save()
    cr.set_source_rgb(*rgb)
    cr.set_line_cap(0)  # butt
    cr.set_dash([float(v) for v in border.dash] if border.dash else [])
    offsets = [(-1.0, 1.0), (1.0, 1.0)] if border.line == "double" else [(0.0, float(border.width))]
    for offset, width in offsets:
        cr.set_line_width(width)
        if horizontal:
            cr.move_to(start - half, pos + offset)
            cr.line_to(end + half, pos + offset)
        else:
            cr.move_to(pos + offset, start - half)
            cr.line_to(pos + offset, end + half)
        cr.stroke()
    cr.restore()


def _cairo_diagonal(cr, rgb, line) -> None:
    """A diagonal border clipped to its cell; double: two 1 px lines."""
    x0, y0, x1, y1 = line.ends
    length = math.hypot(x1 - x0, y1 - y0)
    nx, ny = (y0 - y1) / length, (x1 - x0) / length  # unit normal
    border = line.border
    cr.save()
    cr.rectangle(*line.box)
    cr.clip()
    cr.set_source_rgb(*rgb)
    cr.set_line_cap(0)  # butt
    cr.set_dash([float(v) for v in border.dash] if border.dash else [])
    lines = [(-1.0, 1.0), (1.0, 1.0)] if border.line == "double" else [(0.0, float(border.width))]
    for offset, width in lines:
        cr.set_line_width(width)
        cr.move_to(x0 + nx * offset, y0 + ny * offset)
        cr.line_to(x1 + nx * offset, y1 + ny * offset)
        cr.stroke()
    cr.restore()


class _Page:
    """One printed page: cairo context, displayed cells and geometry relative to its top-left
    cell."""

    def __init__(self, cr, sheet: Sheet, page: Range, conditional):
        self.cr, self.sheet, self.page = cr, sheet, page
        self.ox, self.oy = sheet.cols.position(page.left), sheet.rows.position(page.top)
        self.width = sheet.cols.position(page.right + 1) - self.ox
        self.height = sheet.rows.position(page.bottom + 1) - self.oy
        self.shown = display.region(sheet, page, conditional)
        self._cells = {(r, c): cell for r, c, cell in self.shown.cells}

    def cell_at(self, r: int, c: int):
        return self._cells.get((r, c))

    def rect(self, rng: Range) -> tuple[float, float, float, float]:
        cols, rows = self.sheet.cols, self.sheet.rows
        x, y = cols.position(rng.left) - self.ox, rows.position(rng.top) - self.oy
        return (
            x,
            y,
            cols.position(rng.right + 1) - self.ox - x,
            rows.position(rng.bottom + 1) - self.oy - y,
        )

    def clip(self, slack: float = 0.0) -> None:
        """Save the context and clip to the page's cells (keeps edge-crossing merges off margin
        and footer); caller restores."""
        self.cr.save()
        self.cr.rectangle(-slack, -slack, self.width + 2 * slack, self.height + 2 * slack)
        self.cr.clip()


class SheetPrinter:
    """Drives one print or export run for a sheet."""

    def __init__(
        self,
        sheet: Sheet,
        loc: NumberLocale,
        font: Pango.FontDescription,
        title: str,
        settings: Gtk.PrintSettings | None = None,
        page_setup: Gtk.PageSetup | None = None,
        conditional=None,
        workbook=None,
    ):
        self.sheet = sheet
        self.workbook = workbook  # for chart values (charts are left out without it)
        self.conditional = conditional  # core.conditional.Evaluator or None
        self.loc = loc
        self.font = font
        self.pages: list = []
        self.op = Gtk.PrintOperation()
        self.op.set_unit(Gtk.Unit.POINTS)
        self.op.set_job_name(title)
        self.op.set_embed_page_setup(True)
        if settings is not None:
            self.op.set_print_settings(settings)
        if page_setup is not None:
            self.op.set_default_page_setup(page_setup)
        self.op.connect("begin-print", self._on_begin)
        self.op.connect("draw-page", self._on_draw_page)
        self.op.connect("end-print", lambda *_args: images.release_print_cache())

    def run(self, parent: Gtk.Window, pdf_path: str | None = None) -> Gtk.PrintOperationResult:
        if pdf_path is not None:
            self.op.set_export_filename(pdf_path)
            action = Gtk.PrintOperationAction.EXPORT
        else:
            action = Gtk.PrintOperationAction.PRINT_DIALOG
        return self.op.run(action, parent)

    def _on_begin(self, op, context):
        page_w = context.get_width() / PX_TO_PT
        page_h = context.get_height() / PX_TO_PT - FOOTER_HEIGHT
        if self.sheet.chart is not None:  # a chart sheet: one page with the chart
            self.pages = [(page_w, page_h)]
        else:
            self.pages = paginate(self.sheet, page_w, page_h)
        op.set_n_pages(len(self.pages))

    def _make_layout_factory(self, cr):
        def make(text: str) -> Pango.Layout:
            layout = PangoCairo.create_layout(cr)
            PangoCairo.context_set_resolution(layout.get_context(), SCREEN_DPI)
            layout.set_font_description(self.font)
            layout.set_text(text, -1)
            return layout

        return make

    def _draw_chart(self, cr, chart, width, height) -> None:
        """Black on white, at the current origin."""
        shown = charts.data(self.workbook, self.sheet, chart, self.loc)
        chart_render.draw(
            cr, chart, shown, width, height, self.font, (0, 0, 0), (1, 1, 1), self.loc
        )

    def _on_draw_page(self, op, context, page_nr):
        cr = context.get_cairo_context()
        cr.scale(PX_TO_PT, PX_TO_PT)
        make = self._make_layout_factory(cr)
        if self.sheet.chart is not None:
            width, height = self.pages[page_nr]
            if self.workbook is not None:
                self._draw_chart(cr, self.sheet.chart, width, height)
            self._draw_footer(context, make, page_nr)
            return
        (r0, r1), (c0, c1) = self.pages[page_nr]
        p = _Page(cr, self.sheet, Range(r0, c0, r1, c1), self.conditional)
        self._draw_backgrounds(p)
        self._draw_lines(p)
        self._draw_texts(p, make)
        self._draw_drawings(p)
        self._draw_footer(context, make, page_nr)

    def _draw_drawings(self, p: _Page) -> None:
        """Pictures over the cells, each page showing its part."""
        cr = p.cr
        for d in self.sheet.drawings:
            x, y, w, h = drawings.rect(self.sheet, d.anchor)
            if w <= 0 or h <= 0 or x >= p.ox + p.width or y >= p.oy + p.height:
                continue
            if x + w <= p.ox or y + h <= p.oy:
                continue
            if d.chart is not None:
                if self.workbook is not None:
                    p.clip()
                    cr.translate(x - p.ox, y - p.oy)
                    self._draw_chart(cr, d.chart, w, h)
                    cr.restore()
                continue
            image = images.surface(d.image) if d.image is not None else None
            if image is None or image.get_width() == 0 or image.get_height() == 0:
                continue
            p.clip()
            fx, fy = x - p.ox, y - p.oy
            if d.rotation:  # around the frame's centre
                cr.translate(fx + w / 2, fy + h / 2)
                cr.rotate(math.radians(d.rotation))
                cr.translate(-fx - w / 2, -fy - h / 2)
            cr.save()
            cr.rectangle(fx, fy, w, h)  # the cropped part of the image
            cr.clip()
            if d.flip_h or d.flip_v:  # mirrored inside the frame
                cr.translate(fx + w / 2, fy + h / 2)
                cr.scale(-1 if d.flip_h else 1, -1 if d.flip_v else 1)
                cr.translate(-fx - w / 2, -fy - h / 2)
            ix, iy, iw, ih = drawings.image_rect(fx, fy, w, h, d.crop)
            cr.translate(ix, iy)
            cr.scale(iw / image.get_width(), ih / image.get_height())
            cr.set_source_surface(image, 0, 0)
            cr.paint()
            cr.restore()
            if d.border is not None:  # inside the frame
                r, g, b = (int(d.border[0][i : i + 2], 16) / 255 for i in (1, 3, 5))
                bw = min(max(0.5, d.border[1]), w / 2, h / 2)
                cr.set_source_rgb(r, g, b)
                cr.set_line_width(bw)
                cr.rectangle(fx + bw / 2, fy + bw / 2, w - bw, h - bw)
                cr.stroke()
            cr.restore()

    def _draw_backgrounds(self, p: _Page) -> None:
        """Table greys and cell backgrounds (merges from their top-left cell)."""
        cr = p.cr
        p.clip()
        for table in self.sheet.tables:
            for band, bg in tables.fills(table):
                piece = band.intersect(p.page)
                if piece is not None:
                    cr.set_source_rgb(*colors.rgb(bg))
                    cr.rectangle(*p.rect(piece))
                    cr.fill()
            for row, color in tables.row_lines(table):  # the style's lines
                if p.page.top <= row <= p.page.bottom + 1:
                    left = max(table.range.left, p.page.left)
                    right = min(table.range.right, p.page.right)
                    if left <= right:
                        x, _y, w, _h = p.rect(Range(p.page.top, left, p.page.top, right))
                        y = self.sheet.rows.position(row) - p.oy
                        cr.set_source_rgb(*colors.rgb(color))
                        cr.rectangle(x, y - 0.5, w, 1)
                        cr.fill()
        for m in p.shown.merges:
            anchor = p.shown.anchors[m]
            rgb = colors.rgb(anchor.style.bg) if anchor is not None else None
            if rgb:
                cr.set_source_rgb(*rgb)
                cr.rectangle(*p.rect(m))
                cr.fill()
        for r, c in p.page.cells():
            if (r, c) in p.shown.merged:
                continue
            cell = p.cell_at(r, c)
            rgb = colors.rgb(cell.style.bg) if cell else None
            if rgb:
                cr.set_source_rgb(*rgb)
                cr.rectangle(*p.rect(Range.cell(r, c)))
                cr.fill()
        cr.restore()

    def _draw_lines(self, p: _Page) -> None:
        """Grid lines, then cell borders incl. neighbours' on the page edge (slack keeps the outer
        half of thick edge lines)."""
        cr, sheet, page, merges = p.cr, self.sheet, p.page, p.shown.merges
        cr.set_source_rgb(GRID_GRAY, GRID_GRAY, GRID_GRAY)
        cr.set_line_width(0.5 / PX_TO_PT)
        for c in range(page.left, page.right + 2):
            x = sheet.cols.position(c) - p.ox
            for a, b in grid_line_segments(0, p.height, merges, Axis.COL, c, p.rect):
                cr.move_to(x, a)
                cr.line_to(x, b)
        for r in range(page.top, page.bottom + 2):
            y = sheet.rows.position(r) - p.oy
            for a, b in grid_line_segments(0, p.width, merges, Axis.ROW, r, p.rect):
                cr.move_to(a, y)
                cr.line_to(b, y)
        cr.stroke()

        p.clip(slack=BORDER_SLACK)
        for line in cell_border_lines(sheet, page, p.rect):
            rgb = colors.rgb(line.border.color) or (0, 0, 0)
            _cairo_line(cr, rgb, line.border, line.horizontal, line.pos, line.start, line.end)
        for diagonal in cell_diagonal_lines(sheet, page, p.rect):
            _cairo_diagonal(cr, colors.rgb(diagonal.border.color) or (0, 0, 0), diagonal)
        cr.restore()

    def _draw_texts(self, p: _Page, make) -> None:
        """Cell texts; merged ranges from their top-left cell, not overflowing."""
        cr, sheet, page = p.cr, self.sheet, p.page
        hidden_r, hidden_c = sheet.rows.is_hidden, sheet.cols.is_hidden
        items = [
            (r, c, p.cell_at(r, c), Range.cell(r, c), True)
            for r, c in page.cells()
            if (r, c) not in p.shown.merged and not hidden_r(r) and not hidden_c(c)
        ]
        items += [(m.top, m.left, p.shown.anchors[m], m, False) for m in p.shown.merges]
        p.clip()
        for r, c, cell, box, overflow in items:
            if cell is None:
                continue
            placed = place_cell_text(
                make,
                sheet,
                r,
                c,
                cell,
                *p.rect(box),
                page.right,
                self.loc,
                overflow=overflow,
                overflow_start=page.left,
            )
            if placed is None:
                continue
            cx, cy, cw, ch = placed.clip
            cr.save()
            cr.rectangle(cx, cy, min(cw, p.width - cx), ch)
            cr.clip()
            rgb = (
                colors.rgb(format_color(cell.value, cell.style.number_format))
                or colors.rgb(cell.style.fg)
                or (0, 0, 0)
            )
            cr.set_source_rgb(*rgb)
            cr.move_to(placed.x, placed.y)
            PangoCairo.show_layout(cr, placed.layout)
            cr.restore()
        cr.restore()

    def _draw_footer(self, context, make, page_nr: int) -> None:
        """Sheet name and page number, centred at the bottom."""
        cr = context.get_cairo_context()
        footer = make(f"{self.sheet.name} — {page_nr + 1} / {len(self.pages)}")
        tw, th = footer.get_pixel_size()
        page_w = context.get_width() / PX_TO_PT
        page_h = context.get_height() / PX_TO_PT
        cr.set_source_rgb(0.4, 0.4, 0.4)
        cr.move_to((page_w - tw) / 2, page_h - th)
        PangoCairo.show_layout(cr, footer)
