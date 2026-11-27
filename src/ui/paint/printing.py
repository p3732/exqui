# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Print/PDF export of a sheet via Gtk.PrintOperation: used area paged down, then across;
cells use the on-screen layout rules."""

import math

from gi.repository import Gtk, Pango, PangoCairo

from ...core.base.address import Axis, Range
from ...core.features import anchoring, chart_series
from ...core.model.sheet import LineSizes, Sheet
from ...core.presentation.border_layout import cell_border_lines, cell_diagonal_lines
from ...core.text.localization import NumberLocale
from ..util import color_conversion
from . import chart_drawing, images, sheet_plan

PX_TO_PT = 72 / 96  # cell sizes are screen pixels at 96 dpi
SCREEN_DPI = 96
FOOTER_HEIGHT = 22  # px reserved at the bottom of each page
GRID_GRAY = 0.8
BORDER_SLACK = 3  # px beyond the page edge for edge borders (thickest line: 3 px)


def _breaks(lines: LineSizes, count: int, limit: float) -> list[tuple[int, int]]:
    """Split lines 0..count-1 into consecutive spans fitting `limit` px."""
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
    """Border line centered on pos (screen px; context is scaled to points)."""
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
    """Diagonal border clipped to its cell; double: two 1 px lines."""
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


class _Page(sheet_plan.SheetArea):
    """Printed page: cairo context, displayed cells, geometry relative to its top-left cell."""

    def __init__(self, cr, sheet: Sheet, page: Range, conditional):
        self.cr = cr
        self.ox, self.oy = sheet.cols.position(page.left), sheet.rows.position(page.top)
        self.width = sheet.cols.position(page.right + 1) - self.ox
        self.height = sheet.rows.position(page.bottom + 1) - self.oy
        super().__init__(sheet, page, conditional, self._rect)

    def _rect(self, rng: Range) -> tuple[float, float, float, float]:
        cols, rows = self.sheet.cols, self.sheet.rows
        x, y = cols.position(rng.left) - self.ox, rows.position(rng.top) - self.oy
        return (
            x,
            y,
            cols.position(rng.right + 1) - self.ox - x,
            rows.position(rng.bottom + 1) - self.oy - y,
        )

    def clip(self, slack: float = 0.0) -> None:
        """Save and clip to the page's cells (keeps edge-crossing merges off margin and
        footer); caller restores."""
        self.cr.save()
        self.cr.rectangle(-slack, -slack, self.width + 2 * slack, self.height + 2 * slack)
        self.cr.clip()


class SheetPrinter:
    """One print or PDF export run of a sheet."""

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
        self.workbook = workbook  # for chart values; no charts without it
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
        shown = chart_series.data(self.workbook, self.sheet, chart, self.loc)
        chart_drawing.draw(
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
        self._draw_table_lines(p)
        self._draw_texts(p, make)
        self._draw_drawings(p)
        self._draw_footer(context, make, page_nr)

    def _draw_drawings(self, p: _Page) -> None:
        """Pictures over the cells, each page showing its part."""
        cr = p.cr
        for d in self.sheet.drawings:
            x, y, w, h = anchoring.rect(self.sheet, d.anchor)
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
            if d.rotation:  # around the frame's center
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
            ix, iy, iw, ih = anchoring.image_rect(fx, fy, w, h, d.crop)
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
        """Table style bands and cell backgrounds (merges from their top-left cell)."""
        cr = p.cr
        p.clip()
        for rect, color in sheet_plan.fills(p):
            rgb = color_conversion.rgb(color)
            if rgb is not None:
                cr.set_source_rgb(*rgb)
                cr.rectangle(*rect)
                cr.fill()
        cr.restore()

    def _draw_lines(self, p: _Page) -> None:
        """Grid lines, then cell borders incl. neighbors' on the page edge (slack keeps the
        outer half of thick edge lines)."""
        cr, sheet, page = p.cr, self.sheet, p.region
        cr.set_source_rgb(GRID_GRAY, GRID_GRAY, GRID_GRAY)
        cr.set_line_width(0.5 / PX_TO_PT)
        xs = [sheet.cols.position(c) - p.ox for c in range(page.left, page.right + 2)]
        ys = [sheet.rows.position(r) - p.oy for r in range(page.top, page.bottom + 2)]
        for axis, pos, a, b in sheet_plan.grid_lines(p, xs, ys):
            if axis == Axis.COL:
                cr.move_to(pos, a)
                cr.line_to(pos, b)
            else:
                cr.move_to(a, pos)
                cr.line_to(b, pos)
        cr.stroke()

        p.clip(slack=BORDER_SLACK)
        for line in cell_border_lines(sheet, page, p.rect):
            rgb = color_conversion.rgb(line.border.color) or (0, 0, 0)
            _cairo_line(cr, rgb, line.border, line.horizontal, line.pos, line.start, line.end)
        for diagonal in cell_diagonal_lines(sheet, page, p.rect):
            _cairo_diagonal(cr, color_conversion.rgb(diagonal.border.color) or (0, 0, 0), diagonal)
        cr.restore()

    def _draw_table_lines(self, p: _Page) -> None:
        """Over grid lines and borders (as on screen)."""
        cr = p.cr
        p.clip()
        for x, y, w, color in sheet_plan.table_lines(p):
            cr.set_source_rgb(*(color_conversion.rgb(color) or (0, 0, 0)))
            cr.rectangle(x, y - 0.5, w, 1)
            cr.fill()
        cr.restore()

    def _draw_texts(self, p: _Page, make) -> None:
        """Merges from their top-left cell, not overflowing; overflow stays on the page."""
        cr, page = p.cr, p.region
        p.clip()
        for placed, cell in sheet_plan.texts(p, make, self.loc, page.left, page.right):
            cx, cy, cw, ch = placed.clip
            cr.save()
            cr.rectangle(cx, cy, min(cw, p.width - cx), ch)
            cr.clip()
            cr.set_source_rgb(*(color_conversion.rgb(sheet_plan.text_color(cell)) or (0, 0, 0)))
            cr.move_to(placed.x, placed.y)
            PangoCairo.show_layout(cr, placed.layout)
            cr.restore()
        cr.restore()

    def _draw_footer(self, context, make, page_nr: int) -> None:
        """Sheet name and page number, centered at the bottom."""
        cr = context.get_cairo_context()
        footer = make(f"{self.sheet.name} — {page_nr + 1} / {len(self.pages)}")
        tw, th = footer.get_pixel_size()
        page_w = context.get_width() / PX_TO_PT
        page_h = context.get_height() / PX_TO_PT
        cr.set_source_rgb(0.4, 0.4, 0.4)
        cr.move_to((page_w - tw) / 2, page_h - th)
        PangoCairo.show_layout(cr, footer)
