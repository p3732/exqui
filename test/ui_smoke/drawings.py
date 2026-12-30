# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: pictures, charts and chart sheets."""

import os

from exqui.core.base.address import Range
from exqui.core.model.chart import GROUPINGS, LEGENDS, TYPES, Chart
from exqui.core.model.drawing import Image
from exqui.core.model.names import DefinedName, target_for_range
from gi.repository import Adw, Gdk, GLib

from .util import (
    FakeGesture,
    check,
    check_eq,
    frames,
    key,
    shot,
    undo,
    undo_mark,
)


def pictures(ctx):
    """Insert, select, move, resize, keys, copy + paste, alt text, rotate, crop, link, flip,
    border, print."""
    win, grid, sheet, outdir = ctx.win, ctx.grid, ctx.sheet, ctx.outdir
    from exqui.core.features import anchoring

    w_px, h_px = 80, 40
    pixels = bytes([30, 120, 200, 255] * (w_px * h_px))
    tex = Gdk.MemoryTexture.new(
        w_px, h_px, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(pixels), w_px * 4
    )
    png = tex.save_to_png_bytes().get_data()
    from exqui.ui.paint import images

    svg = b"<svg xmlns='http://www.w3.org/2000/svg' width='30' height='20'/>"
    as_png, converted = images.insertable(Image(svg, "svg"))
    same, kept = images.insertable(Image(png, "png"))
    check(
        converted
        and as_png.extension == "png"
        and images.natural_size(as_png) == (30, 20)
        and same.data == png
        and not kept,
        "SVG and WebP become PNG on insert, PNG stays as is",
    )
    grid.select_range(Range.parse("B12"))
    check(
        grid.insert_image(Image(png, "png"))
        and len(sheet.drawings) == 1
        and grid.drawing == 0
        and sheet.drawings[0].name == "Picture 1",
        "picture inserted at the active cell and selected",
    )
    yield
    yield from shot(win, "29-picture")
    x, y, w, h = anchoring.rect(sheet, sheet.drawings[0].anchor)
    offset = grid._offset_at(grid.col_x(1) + 1, grid.row_y(11) + 1)
    cx, cy = x + offset[0] + w / 2, y + offset[1] + h / 2
    check(
        (w, h) == (w_px, h_px)
        and grid.drawing_at(cx, cy) == (0, None)
        and grid.drawing_cursor(cx, cy) == "move",
        f"picture hit at its center ({w}x{h})",
    )
    grid.select_drawing(None)
    check(grid.press_drawing(cx, cy) and grid.drawing == 0, "clicking a picture selects it")
    grid.drag_drawing(30, 10, keep_ratio=False)
    pending, grid._drag = grid._drag, None
    grid.end_drawing_drag(pending)
    check_eq(
        anchoring.rect(sheet, sheet.drawings[0].anchor)[:2],
        (x + 30, y + 10),
        "dragging moves the picture",
    )
    x, y, w, h = anchoring.rect(sheet, sheet.drawings[0].anchor)
    hx, hy = x + w + offset[0], y + h + offset[1]
    check(
        grid.drawing_at(hx, hy) == (0, "se") and grid.drawing_cursor(hx, hy) == "se-resize",
        "corner handle of the selected picture",
    )
    grid.press_drawing(hx, hy)
    grid.drag_drawing(40, 0, keep_ratio=True)
    pending, grid._drag = grid._drag, None
    grid.end_drawing_drag(pending)
    nw, nh = anchoring.rect(sheet, sheet.drawings[0].anchor)[2:]
    check(
        (nw, nh) == (w + 40, h * (w + 40) / w), f"resizing with Shift keeps the ratio ({nw}x{nh})"
    )
    mark = undo_mark(win)
    for keyval in (Gdk.KEY_Right, Gdk.KEY_Down, Gdk.KEY_Down):
        key(grid, keyval)
    moved = anchoring.rect(sheet, sheet.drawings[0].anchor)
    check(
        moved == (x + 1, y + 2, nw, nh)
        and len(ctx.doc.history._undo) == mark
        and ctx.doc.preview._timer.added,
        f"arrow keys nudge the picture, no undo step until they pause ({moved})",
    )
    undo(win)
    check_eq(
        anchoring.rect(sheet, sheet.drawings[0].anchor)[:2],
        (x, y),
        "undo takes back all nudges at once",
    )
    # moving past 256 and back does not restore the fraction exactly
    grid.place_drawing(0, (255.1, y + 0.7, nw, nh), "Move Picture")
    mark = undo_mark(win)
    placed = list(sheet.drawings)
    for keyval in (Gdk.KEY_Right, Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Up):
        key(grid, keyval)
    check(
        sheet.drawings == placed and undo_mark(win) == mark,
        "a picture nudged back to its place leaves nothing to undo",
    )
    grid.place_drawing(0, (5.0, y, nw, nh), "Move Picture")
    mark = undo_mark(win)
    key(grid, Gdk.KEY_Left, Gdk.ModifierType.CONTROL_MASK)
    check(
        anchoring.rect(sheet, sheet.drawings[0].anchor)[0] == 0 and undo_mark(win) == mark + 1,
        "nudging a picture to the sheet's edge is an undo step",
    )
    key(grid, Gdk.KEY_Left)
    check_eq(undo_mark(win), mark + 1, "a picture already at the edge does not move: no undo step")
    undo(win, 3)
    key(grid, Gdk.KEY_Right)
    grid.set_drawing_alt_text("Blue box")
    check_eq(sheet.drawings[0].alt_text, "Blue box", "alt text set")
    grid._on_context_menu(FakeGesture(cx + 30, cy + 10), 1, cx + 30, cy + 10)
    yield
    check(
        grid.context_menu.get_menu_model() is grid.drawing_menu,
        "a picture has its own context menu",
    )
    grid.context_menu.popdown()
    win.activate_action("win.copy", None)
    grid.select_drawing(None)
    grid.select_range(Range.parse("H12"))
    win.activate_action("win.paste", None)
    yield
    check(
        len(sheet.drawings) == 2
        and sheet.drawings[1].anchor.start.col == 7
        and sheet.drawings[1].alt_text == "Blue box",
        "copy + paste duplicates the picture at the active cell",
    )
    mark = undo_mark(win)
    for index in (0, 1):
        grid.select_drawing(index)
        key(grid, Gdk.KEY_Down)
    check_eq(undo_mark(win), mark + 2, "nudging another picture is another undo step")
    undo(win, 2)
    # cut removes the copy, the clipboard state holds it, paste brings it back
    from exqui.ui.grid.view import GridView

    grid.select_drawing(1)
    win.activate_action("win.cut", None)
    yield
    check(
        len(sheet.drawings) == 1
        and GridView.clipboard_state is not None
        and GridView.clipboard_state.drawing is not None
        and GridView.clipboard_state.drawing.alt_text == "Blue box",
        "cut removes the picture and keeps it for pasting",
    )
    grid.select_range(Range.parse("H12"))
    win.activate_action("win.paste", None)
    yield
    check(len(sheet.drawings) == 2, "a cut picture can be pasted")
    undo(win, 2)  # cut + paste: later undo counts expect only the copied picture
    check(len(sheet.drawings) == 2, "cut and paste undone")
    # rotate, crop and link the first picture
    from exqui.ui.dialog.crop_dialog import CropDialog
    from exqui.ui.dialog.link_dialog import LinkDialog

    grid.select_drawing(0)
    win.activate_action("win.drawing-rotate", GLib.Variant.new_string("right"))
    check_eq(sheet.drawings[0].rotation, 90, "Rotate Right turns the picture")
    before = anchoring.rect(sheet, sheet.drawings[0].anchor)
    win.activate_action("win.drawing-crop", None)
    yield
    dialog = win.get_visible_dialog()
    check(isinstance(dialog, CropDialog), "Crop… opens the crop dialog")
    if isinstance(dialog, CropDialog):
        dialog.left_row.set_value(60)
        dialog.right_row.set_value(40)
        check(not dialog.apply_button.get_sensitive(), "cropping away everything is refused")
        dialog.right_row.set_value(0)
        yield from shot(dialog, "29b-crop")
        dialog.on_apply()
    yield
    after = anchoring.rect(sheet, sheet.drawings[0].anchor)
    check(
        sheet.drawings[0].crop == (0.6, 0.0, 0.0, 0.0)
        and round(after[2]) == round(before[2] * 0.4)
        and round(after[0]) == round(before[0] + before[2] * 0.6),
        f"cropping keeps the image in place ({before} -> {after})",
    )
    win.activate_action("win.drawing-crop", None)
    yield
    dialog = win.get_visible_dialog()
    if isinstance(dialog, CropDialog):
        dialog.remove_button.emit("clicked")
    yield
    check(
        sheet.drawings[0].crop == (0.0, 0.0, 0.0, 0.0) and win.get_visible_dialog() is None,
        "Remove Cropping uncrops the picture and closes the dialog",
    )
    undo(win, 1)
    check_eq(sheet.drawings[0].crop, (0.6, 0.0, 0.0, 0.0), "removing the cropping undone")
    check(not win.lookup_action("drawing-open-link").get_enabled(), "no link: Open Link disabled")
    win.activate_action("win.drawing-link", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, LinkDialog) and not dialog.text_row.get_visible(),
        "Link… edits the picture's link (no text row)",
    )
    if isinstance(dialog, LinkDialog):
        dialog.address_row.set_text("#B5")
        dialog.on_apply()
    yield
    check(
        sheet.drawings[0].link is not None
        and sheet.drawings[0].link.target == "#B5"
        and win.lookup_action("drawing-open-link").get_enabled(),
        f"picture link set ({sheet.drawings[0].link}, {grid.drawing})",
    )
    win.activate_action("win.drawing-open-link", None)
    yield
    check_eq(grid.selection.active, (4, 1), "Open Link follows the picture's link")
    # a rotated picture is hit where it is drawn
    rx, ry, rw, rh = anchoring.rect(sheet, sheet.drawings[0].anchor)
    roff = grid._offset_at(grid.col_x(1) + 1, grid.row_y(11) + 1)
    # right of the unrotated frame, inside the turned one, away from handles
    px, py = rx + rw / 2 + (rw / 2 + 4) + roff[0], ry + rh / 2 + 10 + roff[1]
    hit = grid.drawing_at(px, py)
    check(
        rw < 0.9 * rh and hit == (0, None),
        f"a rotated picture is hit by its turned outline ({rw}x{rh}, {hit}, rot {sheet.drawings[0].rotation})",
    )
    # flip and border
    from exqui.ui.dialog.picture_border_dialog import PictureBorderDialog

    grid.select_drawing(0)
    win.activate_action("win.drawing-flip", GLib.Variant.new_string("h"))
    check(sheet.drawings[0].flip_h and not sheet.drawings[0].flip_v, "Flip Horizontally")
    win.activate_action("win.drawing-border", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, PictureBorderDialog) and not dialog.width_row.get_sensitive(),
        "Border… opens the border dialog",
    )
    if isinstance(dialog, PictureBorderDialog):
        dialog.border_row.set_active(True)
        dialog.width_row.set_value(3)
        dialog.on_apply()
    yield
    check_eq(sheet.drawings[0].border, ("#000000", 3.0), "picture border set")
    # crop via the right handle (turned 90°: points down on screen)
    win.activate_action("win.drawing-crop-mode", None)
    check_eq(grid.cropping, 0, "Crop starts cropping by dragging")
    yield from shot(win, "29d-crop-mode")
    before = sheet.drawings[0].crop
    cx0, cy0 = rx + rw / 2 + roff[0], ry + rh / 2 + roff[1]
    grid.press_drawing(cx0, cy0)  # starts a picture drag; use its right handle
    grid._drag["handle"] = "e"
    grid.drag_drawing(0, -8, keep_ratio=False)  # turned 90°: up on screen = narrower
    pending, grid._drag = grid._drag, None
    grid.end_drawing_drag(pending)
    after = sheet.drawings[0].crop
    check(
        after[0] == before[0] and after[2] > before[2],
        f"dragging a handle while cropping cuts the picture ({before} -> {after})",
    )
    key(grid, Gdk.KEY_Escape)
    check(
        grid.cropping is None and grid.drawing == 0,
        "Escape ends cropping, the picture stays selected",
    )
    yield from shot(win, "29c-rotated-cropped")
    grid.select_drawing(1)
    pdf3 = os.path.join(outdir, "pictures.pdf")
    if os.path.exists(pdf3):
        os.unlink(pdf3)
    check(win.export_pdf(pdf3) and os.path.getsize(pdf3) > 1000, "PDF export with pictures")
    key(grid, Gdk.KEY_Delete)
    check(len(sheet.drawings) == 1 and grid.drawing is None, "Delete removes the selected picture")
    key(grid, Gdk.KEY_Escape)
    undo(
        win, 13
    )  # delete, drag crop, border, flip, link, crop, rotate, paste, alt text, nudge, resize, move, insert
    check(sheet.drawings == [] and grid.drawing is None, f"pictures undone ({len(sheet.drawings)})")


def charts(ctx):
    """Insert from the selection, follow the cells, edit by double-click; all types draw."""
    win, wb, grid, sheet, outdir = ctx.win, ctx.wb, ctx.grid, ctx.sheet, ctx.outdir
    from exqui.core.features import anchoring, chart_series
    from exqui.ui.dialog.chart_dialog import ChartDialog, ChartSeriesRow

    grid.select_range(Range.parse("B1:C4"))
    win.activate_action("win.insert-chart", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ChartDialog)
        and dialog.range_row.get_text() == "B1:C4"
        and dialog.type_row.get_selected() == 0
        and dialog.apply_button.get_sensitive(),
        "Insert Chart proposes a column chart of the selection",
    )
    if isinstance(dialog, ChartDialog):
        check(
            not dialog.transpose_row.get_active()
            and len(dialog.rows) == 2
            and dialog.apply_button.get_ancestor(Adw.PreferencesPage) is None,
            f"series in columns, Insert in the bottom bar ({len(dialog.rows)})",
        )
        dialog.transpose_row.set_active(True)
        check(
            len(dialog.rows) == 3 and dialog.transpose_row.get_subtitle() == _("Series in rows"),
            f"Transpose reads the series from rows ({len(dialog.rows)})",
        )
        dialog.transpose_row.set_active(False)
        check(all(r.remove_row.get_visible() for r in dialog.rows), "series can be removed")
        dialog.rows[1].emit("remove")
        check(
            len(dialog.rows) == 1 and not dialog.rows[0].remove_row.get_visible(),
            "the last series cannot be removed",
        )
        dialog.rows[0].emit("remove")
        check_eq(len(dialog.rows), 1, "removing the last series is refused")
        dialog.range_row.set_text("B1:C4")  # removing narrowed the range
        dialog.type_row.set_selected(TYPES.index("doughnut"))
        check(not dialog.axes_group.get_visible(), "no axes section for donut charts")
        first = dialog.rows[0]
        check(
            not first.trend_row.get_visible()
            and not first.type_row.get_visible()
            and [r.get_title() for r in first.slice_rows] == ["1", "2", "3"]
            and not dialog.rows[1].slice_rows,
            f"donut: slice colors in the first series ({[r.get_title() for r in first.slice_rows]})",
        )
        blue = Gdk.RGBA()
        blue.parse("#1c71d8")
        first.slice_rows[1].color_button.set_rgba(blue)
        check_eq(
            [r.color for r in first.slice_rows], [None, "#1c71d8", None], "a slice color picked"
        )
        first.slice_rows[1].on_automatic()
        check(
            first.slice_rows[1].color is None
            and first.slice_rows[1].color_button.get_rgba().equal(first.slice_rows[1].automatic),
            "a slice back to its automatic color",
        )
        dialog.type_row.set_selected(0)
        check(
            dialog.axes_group.get_visible() and len(dialog.rows) == 2,
            "axes section for column charts",
        )
        dialog.labels_row.set_active(True)
        yield from frames(20)  # dialog opening animation
        yield from shot(dialog, "30-chart-dialog")
        dialog.labels_row.set_active(False)
        dialog.on_apply()
    yield
    chart_drawing = sheet.drawings[-1] if sheet.drawings else None
    check(
        chart_drawing is not None
        and chart_drawing.chart is not None
        and chart_drawing.name == "Chart 1"
        and grid.drawing == len(sheet.drawings) - 1
        and chart_drawing.anchor.start.col == 4,
        "chart inserted beside its data and selected",
    )
    shown = chart_series.data(wb, sheet, chart_drawing.chart, grid.locale)
    check(
        [s.name for s in shown.series] == ["Price", "Qty"]
        and shown.series[1].values[:3] == [4, 12, 7],
        f"chart series from the header row ({[s.name for s in shown.series]})",
    )
    yield from shot(win, "30b-chart")
    old_qty = sheet.raw(1, 2)
    grid.set_cell_text(1, 2, "40")
    shown = chart_series.data(wb, sheet, sheet.drawings[-1].chart, grid.locale)
    check_eq(shown.series[1].values[0], 40, "the chart follows changed cells")
    undo(win)
    x, y, w, h = anchoring.rect(sheet, sheet.drawings[-1].anchor)
    offset = grid._offset_at(grid.col_x(4) + 1, grid.row_y(0) + 1)
    cx, cy = x + offset[0] + w / 2, y + offset[1] + h / 2
    grid.press_drawing(cx, cy, 2)  # double-click edits
    grid._drag = None
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ChartDialog) and dialog.apply_button.get_label() == _("_Save"),
        "double-clicking a chart opens its editor",
    )
    if isinstance(dialog, ChartDialog):
        dialog.type_row.set_selected(TYPES.index("line"))
        dialog.title_row.set_text("Prices and quantities")
        # series one by one: a color, remove one, add one with its own range
        check(
            len(dialog.rows) == 2 and dialog.rows[1].get_title() == "Qty",
            f"one row per series ({[r.get_title() for r in dialog.rows]})",
        )
        red = Gdk.RGBA()
        red.parse("#c01c28")
        dialog.rows[0].color_button.set_rgba(red)
        check_eq(dialog.range_row.get_text(), "B1:C4", "a color keeps the data range")
        dialog.rows[1].emit("remove")
        check(
            len(dialog.rows) == 1 and dialog.range_row.get_text() == "B1:B4",
            f"removing a series narrows the range ({dialog.range_row.get_text()!r})",
        )
        dialog.on_add_series()
        check(not dialog.apply_button.get_sensitive(), "a new series needs values")
        dialog.rows[1].values_row.set_text("C2:C4")
        dialog.rows[1].name_row.set_text("Quantity")
        check(
            dialog.apply_button.get_sensitive()
            and dialog.range_row.get_text() == ""
            and dialog.rows[1].get_title() == "Quantity",
            "a series with its own range: no common data range",
        )
        # chart type per series, secondary axis, trend line, axis bounds
        dialog.type_row.set_selected(TYPES.index("column"))
        check(
            dialog.rows[1].type_row.get_visible()
            and dialog.rows[1].trend_row.get_visible()
            and not dialog.secondary_axis_row.get_visible(),
            "column chart: series options shown",
        )
        dialog.rows[1].type_row.set_selected(2)  # line
        dialog.rows[1].secondary_row.set_active(True)
        trend = dialog.rows[0].trend_order_row
        dialog.rows[0].trend_row.set_selected(ChartSeriesRow.TRENDS.index("polynomial"))
        check(
            trend.get_visible() and trend.get_adjustment().get_upper() == 6,
            "a polynomial trend line asks for its order",
        )
        dialog.rows[0].trend_row.set_selected(ChartSeriesRow.TRENDS.index("moving_average"))
        check(
            trend.get_title() == _("_Period") and trend.get_adjustment().get_upper() == 100,
            "a moving average asks for its period",
        )
        dialog.rows[0].trend_row.set_selected(1)  # linear
        check(not trend.get_visible(), "a linear trend line has no order")
        check(dialog.secondary_axis_row.get_visible(), "a secondary series shows its axis")
        dialog.value_axis_row.max_row.set_text("abc")
        check(not dialog.apply_button.get_sensitive(), "an invalid axis bound blocks saving")
        dialog.value_axis_row.max_row.set_text("20")
        yield from shot(dialog, "30d-chart-series")
        dialog.on_apply()
    yield
    combo = sheet.drawings[-1].chart
    check(
        combo.kind == "column"
        and combo.series[1].kind == "line"
        and combo.series[1].secondary
        and combo.series[0].trendline == "linear"
        and combo.value_axis.max == 20,
        f"combined chart with secondary axis, trend line and bound ({combo.series[1]})",
    )
    yield from shot(win, "30e-chart-combo")
    undo(win)
    grid.select_drawing(len(sheet.drawings) - 1)
    win.activate_action("win.edit-chart", None)
    yield
    dialog = win.get_visible_dialog()
    if isinstance(dialog, ChartDialog):
        dialog.type_row.set_selected(TYPES.index("line"))
        dialog.title_row.set_text("Prices and quantities")
        red = Gdk.RGBA()
        red.parse("#c01c28")
        dialog.rows[0].color_button.set_rgba(red)
        dialog.rows[1].emit("remove")
        dialog.on_add_series()
        dialog.rows[1].values_row.set_text("C2:C4")
        dialog.rows[1].name_row.set_text("Quantity")
        dialog.on_apply()
    yield
    edited = sheet.drawings[-1].chart
    check(edited.kind == "line" and edited.title == "Prices and quantities", "chart edited")
    check(
        [s.color for s in edited.series] == ["#c01c28", None]
        and chart_series.data(wb, sheet, edited, grid.locale).series[1].name == "Quantity",
        "series edited one by one",
    )
    yield from shot(win, "30c-chart-line")
    grid._on_context_menu(FakeGesture(cx, cy), 1, cx, cy)
    check(grid.context_menu.get_menu_model() is grid.chart_menu, "a chart has its own context menu")
    grid.context_menu.popdown()
    win.selection_button.popup()
    check(
        win.selection_menu.get_menu_model() is grid.chart_menu,
        "the selection indicator opens the selected chart's menu",
    )
    win.selection_button.popdown()
    pdf4 = os.path.join(outdir, "chart.pdf")
    if os.path.exists(pdf4):
        os.unlink(pdf4)
    check(win.export_pdf(pdf4) and os.path.getsize(pdf4) > 1000, "PDF export with a chart")
    undo(win, 2)  # edit, insert
    check(sheet.drawings == [] and sheet.raw(1, 2) == old_qty, "charts undone")
    # every type and grouping draws (offscreen), also with data labels and gaps
    from dataclasses import replace as dc_replace

    import cairo
    from exqui.ui.paint import chart_drawing

    base = chart_series.from_range(sheet, Range.parse("B1:C4"))
    font = grid.get_pango_context().get_font_description()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1440, 1500)
    cr = cairo.Context(surface)
    failed = []
    variants = [
        (k, g)
        for k in TYPES
        for g in (GROUPINGS if k in ("column", "bar", "line", "area") else ("clustered",))
    ]
    for i, (kind_, grouping) in enumerate(variants):
        chart = dc_replace(
            base,
            kind=kind_,
            grouping=grouping,
            data_labels=True,
            title=f"{kind_} {grouping}",
            x_title="x",
            y_title="y",
            legend=LEGENDS[i % len(LEGENDS)],
        )
        cr.save()
        cr.translate((i % 3) * 480, (i // 3) * 300)
        try:
            chart_drawing.draw(
                cr,
                chart,
                chart_series.data(wb, sheet, chart, grid.locale),
                480,
                300,
                font,
                (0, 0, 0),
                (1, 1, 1),
                grid.locale,
            )
        except Exception as e:  # report which variant breaks
            failed.append((kind_, grouping, repr(e)))
        cr.restore()
    empty = Chart("pie", ())
    chart_drawing.draw(
        cr, empty, chart_series.data(wb, sheet, empty), 100, 100, font, (0, 0, 0), (1, 1, 1)
    )
    surface.write_to_png(os.path.join(outdir, "30d-chart-types.png"))
    check(not failed, f"all chart types draw ({len(variants)} variants, failed: {failed})")


def chart_sheets(ctx):
    """Move a chart to its own sheet, edit and print it there, move it back."""
    win, wb, grid, sheet, outdir = ctx.win, ctx.wb, ctx.grid, ctx.sheet, ctx.outdir
    from exqui.ui.dialog.chart_dialog import ChartDialog
    from exqui.ui.dialog.name_dialog import NameDialog
    from exqui.ui.pages.chart_sheet import ChartSheetView

    grid.select_range(Range.parse("B1:C4"))
    win.activate_action("win.insert-chart", None)
    yield
    dialog = win.get_visible_dialog()
    if isinstance(dialog, ChartDialog):
        dialog.on_apply()
    yield
    sheets_before = len(wb.sheets)
    win.activate_action("win.chart-to-sheet", None)
    yield
    chart_sheet = win.current_sheet()
    check(
        len(wb.sheets) == sheets_before + 1
        and chart_sheet.chart is not None
        and chart_sheet.name.startswith("Chart")
        and not sheet.drawings
        and win.grid() is None,
        "a chart moves to its own chart sheet",
    )
    wb.names["qty"] = DefinedName("Qty", target_for_range(sheet.name, Range.parse("C2:C4")))
    win.activate_action("win.names", None)
    row = win.names_sidebar.names_list.get_row_at_index(0)
    check(
        row is not None and not win.lookup_action("add-name").get_enabled(),
        "names are listed next to a chart sheet, adding one needs a cell",
    )
    row.emit("edit")
    check(isinstance(win.get_visible_dialog(), NameDialog), "a name can be edited there")
    win.get_visible_dialog().close()
    win.activate_action("win.names", None)
    del wb.names["qty"]
    yield
    page = win._pages[chart_sheet]
    check(
        isinstance(page.get_child(), ChartSheetView)
        and page.get_icon() is not None
        and page.get_icon().get_names()[0] == "exqui-chart-symbolic",
        "the chart sheet has its own page and tab icon",
    )
    check(
        win.formula_bar.name_box.get_text() == ""
        and win.formula_bar.formula_entry.get_text() == ""
        and not win.formula_bar.formula_entry.get_editable()
        and not win.selection_button.get_visible(),
        "chart sheet: no cell shown in the formula bar, no selection menu",
    )
    yield from shot(win, "31-chart-sheet")
    win.activate_action("win.edit-chart", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ChartDialog)
        and dialog.chart_sheet is chart_sheet
        and dialog.range_row.get_text() == "Sheet1!B1:C4",
        "Edit Chart on a chart sheet",
    )
    if isinstance(dialog, ChartDialog):
        dialog.title_row.set_text("On its own sheet")
        dialog.on_apply()
    check_eq(chart_sheet.chart.title, "On its own sheet", "chart sheet edited")
    pdf5 = os.path.join(outdir, "chart-sheet.pdf")
    if os.path.exists(pdf5):
        os.unlink(pdf5)
    check(win.export_pdf(pdf5) and os.path.getsize(pdf5) > 1000, "PDF export of a chart sheet")
    # and back onto a worksheet
    view = win._pages[chart_sheet].get_child()
    view._fill_worksheets()
    targets = [
        view.worksheets_section.get_item_attribute_value(i, "target", None).get_string()
        for i in range(view.worksheets_section.get_n_items())
    ]
    check_eq(
        targets,
        [s.name for s in wb.visible_sheets() if s.chart is None],
        "Move to Sheet lists the worksheets",
    )
    win.activate_action("win.chart-to-worksheet", GLib.Variant.new_string(sheet.name))
    yield
    moved = sheet.drawings[-1] if sheet.drawings else None
    check(
        chart_sheet not in wb.sheets
        and moved is not None
        and moved.chart.title == "On its own sheet"
        and win.grid() is not None
        and win.grid().selected_drawing() is moved,
        "a chart sheet's chart moves onto a worksheet",
    )
    undo(win)
    yield
    check(chart_sheet in wb.sheets and not sheet.drawings, "moving back undone")
    undo(win, 3)  # edit, move to own sheet, insert
    yield
    check(
        len(wb.sheets) == sheets_before and not sheet.drawings and win.grid() is not None,
        "chart sheet undone",
    )
    ctx.grid = win.grid()
