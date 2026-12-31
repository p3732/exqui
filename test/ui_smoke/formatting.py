# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: number formats, styles, borders, table styles, conditional formats."""

import os
from dataclasses import replace

from exqui.core.base.address import Range
from exqui.core.text.formatting import cell_type_format
from gi.repository import Gdk, GLib, Graphene, Gtk

from .util import (
    check,
    check_eq,
    frames,
    key,
    shot,
    type_text,
    undo,
    undo_mark,
    undo_to,
)


def number_formats(ctx):
    """Bold and number formats via actions, cell type menu, custom format dialog."""
    win, grid, sheet, loc = ctx.win, ctx.grid, ctx.sheet, ctx.loc
    grid.select_range(Range.parse("A1:D1"))
    win.activate_action("win.bold", None)
    check(all(sheet.style(0, c).bold for c in range(4)), "bold applied to header row")
    grid.select_range(Range.parse("B2:B4"))
    button = win.toolbar.numbers.cell_type
    button.choose("number")
    check_eq(sheet.style(1, 1).number_format, "#,##0.00", "number format applied")
    # cell type follows the cursor, also for non-preset formats
    from exqui.core.editing.commands import SetCells as _Cells
    from exqui.core.model.sheet import DEFAULT_STYLE as _Plain

    win.document.execute(
        _Cells(
            sheet,
            {
                (19, 0): ("0.05", _Plain.with_(number_format="0%")),
                (20, 0): ("0.5", _Plain.with_(number_format="hh:mm")),
                (21, 0): ("7", _Plain),
                (22, 0): ("8", _Plain.with_(number_format='#,##0.00 "CHF"')),
                (23, 0): ("9", _Plain.with_(number_format='"x"')),
            },
        )
    )

    def current_type():
        checked = [r.kind for r in button.rows() if r.current]
        return (checked[0] if checked else None), button.get_tooltip_text()

    def tooltip(title):
        return _("Cell Type: {type}").format(type=title)

    def sign(icon):
        """Icon name or text shown."""
        page = icon.get_child().get_visible_child()
        return page.get_icon_name() if isinstance(page, Gtk.Image) else page.props.text

    grid.select_range(Range.parse("A20"))
    shown = [current_type()]
    for _step in range(2):
        key(grid, Gdk.KEY_Down)
        shown.append(current_type())
    key(grid, Gdk.KEY_Up)
    shown.append(current_type())
    check_eq(
        shown,
        [
            ("percent", tooltip(_("Percent"))),
            ("time", tooltip(_("Time"))),
            ("automatic", tooltip(_("Automatic"))),
            ("time", tooltip(_("Time"))),
        ],
        "cell type follows the cursor",
    )
    examples = {r.kind: r.example_label.get_label() for r in button.rows()}
    date = {"y": "2008", "m": "09", "d": "26"}  # sample date, locale order
    expected = {
        "number": f"1{loc.group}000{loc.decimal}12",
        "percent": f"10{loc.decimal}12%",
        "duration": "24:01:00",
        "date": loc.date_sep.join(date[part] for part in loc.date_order),
    }
    check_eq({kind: examples[kind] for kind in expected}, expected, "examples in the locale")
    from exqui.core.model.sheet import Cell
    from exqui.ui.paint.cells import PAD, place_cell_text

    code, wrong = cell_type_format("accounting", loc), []
    cell = Cell(value=-1234.5, style=_Plain.with_(number_format=code))
    for width in range(90, 400):
        text = place_cell_text(
            grid.create_pango_layout, sheet, 0, 0, cell, 0, 0, width, 26, 0, loc, overflow=False
        )
        if "#" in text.layout.get_text() or not PAD - 1 <= text.x <= PAD + 5:
            wrong.append((width, text.x))
    check(not wrong, f"accounting fills cells of any width ({wrong})")
    signs = {r.kind: sign(r.type_icon) for r in button.rows()}
    texts = {kind: text for kind, text in signs.items() if not text.endswith("-symbolic")}
    check_eq(
        texts,
        {
            "percent": "%",
            **dict.fromkeys(("accounting", "financial", "currency"), loc.currency_symbol),
        },
        "cell type menu: signs of percent and the locale's currency as text",
    )
    theme = Gtk.IconTheme.get_for_display(win.get_display())
    missing = [name for name in signs.values() if name not in texts.values()]
    missing = [name for name in missing if not theme.has_icon(name)]
    check(not missing, f"cell type menu: icons exist ({missing})")
    shown, widths, texts, cut = {}, set(), [], []
    for kind in (r.kind for r in button.rows() if r.kind != "custom"):
        button.show_format(cell_type_format(kind, loc))
        yield
        shown[kind] = sign(button.type_icon)
        widths.add(button.get_width())
    del signs["custom"]
    check_eq(shown, signs, "cell type button: same signs as in its menu")
    for custom in ('0 "CHF"', '0 "MAD$"', "0 [$USD-409]", "0 [$Taler]", '"x"', '0.0 "pcs"'):
        button.show_format(custom)
        yield
        widths.add(button.get_width())
        page = button.type_icon.get_child().get_visible_child()
        if not isinstance(page, Gtk.Image):
            texts.append(page.props.text)
            needed = page.create_pango_layout(page.props.text).get_pixel_size()[0]
            if needed > page.get_width():
                cut.append(page.props.text)
        if custom in ('0 "CHF"', "0 [$Taler]"):
            yield from shot(button, f"03f-cell-type-{'chf' if 'CHF' in custom else 'taler'}")
    check(len(widths) == 1, f"cell type button: as wide for every type and currency ({widths})")
    check_eq(
        texts, ["CHF", "MA…", "USD", "Ta…"], "cell type button: ellipsis after three characters"
    )
    check(not {"CHF", "USD"} & {*cut}, f"cell type button: room for three characters ({cut})")
    shown = []
    for cell in ("A23", "A24"):
        grid.select_range(Range.parse(cell))
        shown.append((sign(button.type_icon), button.get_tooltip_text()))
    check_eq(
        shown,
        [
            ("CHF", tooltip(_("Currency"))),
            ("document-edit-symbolic", tooltip(_("Custom"))),
        ],
        "cell type button: the cell's own currency, an icon for formats of no type",
    )
    grid.select_range(Range.parse("B2"))
    yield from shot(win.toolbar.numbers, "03d-cell-type-button")
    button.set_locale(replace(loc, currency_symbol="CHF"))
    button.popup()
    yield from frames(3)
    icon_widths = {r.type_icon.get_width() for r in button.rows()}
    check(
        icon_widths == {16}, f"cell type menu: a long currency is as wide as icons ({icon_widths})"
    )
    yield from shot(button.popover, "03e-cell-types-long-currency")
    button.popdown()
    button.set_locale(loc)
    button.popup()
    yield from frames(3)
    yield from shot(button.popover, "03b-cell-types")
    button.popdown()
    from exqui.ui.dialog.custom_format_dialog import CustomFormatDialog
    from exqui.ui.paint.sheet_plan import text_color

    grid.select_range(Range.parse("A22"))
    button.choose("custom")
    yield
    dialog = win.get_visible_dialog()
    check(isinstance(dialog, CustomFormatDialog), "Custom… opens its dialog")
    if isinstance(dialog, CustomFormatDialog):
        check_eq(dialog.page(), "number", "custom number page shown")
        minimum = dialog.get_size_request()
        check(min(minimum) > 0, f"custom format: minimum size for the breakpoints ({minimum})")
        preview = dialog.preview

        def previewed():
            """(text, its left and right distance from the cell) of the drawn cells."""
            out = []
            for text, _cell in preview.placed():
                x, _y, width, _height = text.clip
                right = x + width - text.x - text.layout.get_pixel_size()[0]
                out.append((text.layout.get_text(), text.x - x, right))
            return out

        yield from frames(20)  # dialog opening animation
        dialog.number_row.set_text('0.0 "pcs";[Red]-0.0;"none"')
        cells = previewed()
        check_eq(
            [text for text, _left, _right in cells],
            [f"1234{loc.decimal}5 pcs", f"-1234{loc.decimal}5", "none"],
            "custom format: a cell for each kind of number",
        )
        check(
            all(right == PAD < left for _text, left, right in cells),
            f"custom format: aligned as in the sheet ({cells})",
        )
        colors = [text_color(cell) for _text, cell in preview.placed()]
        check(colors[1] and not colors[0], f"custom format: colors of the sections ({colors})")
        yield from shot(dialog, "03g-custom-number")
        dialog.number_row.set_text("")
        check(
            dialog.preview_stack.get_visible_child() is dialog.invalid_label
            and not dialog.apply_button.get_sensitive(),
            "custom format: a message instead of the cells without a code",
        )
        dialog.stack.set_visible_child_name("datetime")
        dialog.datetime_row.set_text("dddd, d. mmmm yyyy")
        yield
        cells, width = previewed(), preview.get_width()
        check(
            len(cells) == 3 and not any("#" in text for text, _left, _right in cells),
            f"custom format: room for long dates ({cells})",
        )
        yield from shot(dialog, "03h-custom-long-date")
        dialog.datetime_row.set_text('dddd, d. mmmm yyyy hh:mm:ss "and more text"')
        yield
        check(
            preview.get_width() == width == preview.WIDTH
            and all(set(text) == {"#"} for text, _left, _right in previewed()),
            f"custom format: fixed width, longer values as in the sheet ({width})",
        )
        dialog.stack.set_visible_child_name("currency")
        dialog.accounting_row.set_active(True)
        cells = previewed()
        check(
            all(loc.currency_symbol in text and left <= PAD + 4 for text, left, _right in cells)
            and dialog.get_focus() is not None,
            f"currency page: accounting fills the cells ({cells})",
        )
        yield from frames(20)
        yield from shot(dialog, "03c-custom-format")
        win.set_default_size(360, 294)
        yield from frames(20)
        entry = dialog.symbol_row.compute_bounds(dialog)[1]
        entry_end = entry.get_y() + entry.get_height()
        bar_start = dialog.bottom_box.compute_bounds(dialog)[1].get_y()
        check(
            entry_end <= bar_start and preview.get_mapped() and dialog.apply_button.get_mapped(),
            f"custom format: input, cells and button in the smallest window ({entry_end}, {bar_start})",
        )
        check_eq(preview.get_width(), width, "custom format: cells as wide in the smallest window")
        yield from shot(win, "03i-custom-format-narrow")
        win.set_default_size(800, 294)
        yield from frames(20)
        needed = dialog.get_child().measure(Gtk.Orientation.VERTICAL, -1)[0]
        check(needed <= minimum[1], f"custom format: fits into short, wide windows ({needed})")
        win.set_default_size(1000, 640)
        yield from frames(20)
        dialog.stack.set_visible_child_name("number")
        dialog.number_row.set_text('0.0 "pcs"')
        check_eq(dialog.code(), '0.0 "pcs"', "number code kept across pages")
        dialog.on_apply()
    pages = [
        CustomFormatDialog(code, win.locale).page()
        for code in ("dd.mm.yyyy", '#,##0.00 "€"', "0.0")
    ]
    check_eq(pages, ["datetime", "currency", "number"], "custom dialog opens on the fitting page")
    dialog = CustomFormatDialog("General", win.locale, page="currency")
    dialog.symbol_row.set_text("kr")
    button.show_format(dialog.code())
    check_eq(
        (sign(button.type_icon), button.get_tooltip_text()),
        ("kr", tooltip(_("Currency"))),
        "custom currency is shown as a currency",
    )
    win._update_cell_ui()
    symbols = [
        CustomFormatDialog(code, win.locale).symbol_row.get_text()
        for code in (dialog.code(), "0.0", '0 "MAI"yyyy')
    ]
    check_eq(
        symbols,
        ["kr", loc.currency_symbol, loc.currency_symbol],
        "custom dialog starts with the cell's currency, else the locale's",
    )
    yield
    check(
        sheet.style(21, 0).number_format == '0.0 "pcs"'
        and button.get_tooltip_text() == tooltip(_("Number")),
        f"custom format applied ({button.get_tooltip_text()})",
    )
    undo(win, 2)


def table_styles_and_notes(ctx):
    """Border color, table styles, header row; an always-shown note found by search."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    from exqui.core.editing import table_ops as core_table_ops
    from exqui.core.editing.commands import SetNotes
    from exqui.ui.dialog.table_dialog import TableOptionsDialog

    history_mark = undo_mark(win)
    grid.select_range(Range.parse("AH2"))
    red = Gdk.RGBA()
    red.parse("#e01b24")
    win.toolbar.cells.border_color.set_rgba(red)
    win.activate_action("win.borders", GLib.Variant.new_string("bottom"))
    check(
        sheet.style(1, 33).border_bottom.endswith("#e01b24"),
        f"border with the chosen color ({sheet.style(1, 33).border_bottom})",
    )
    win.toolbar.cells.on_border_color_reset()
    check(win.toolbar.cells.border_color.get_rgba() is None, "border color back to automatic")
    for name, rows in (
        ("TableStyleMedium2", "AH4:AI7"),
        ("TableStyleLight9", "AK4:AL7"),
        ("TableStyleDark2", "AN4:AO7"),
        ("TableStyleMedium21", "AQ4:AR7"),
    ):
        rng = Range.parse(rows)
        for r in range(rng.top, rng.bottom + 1):
            grid.set_cell_text(r, rng.left, "Item" if r == rng.top else f"Row {r}")
            grid.set_cell_text(r, rng.right, "Qty" if r == rng.top else str(r * 3))
        win.document.execute(core_table_ops.create_table(wb, sheet, rng, True)[0])
        table = core_table_ops.tables.table_at(sheet, rng.top, rng.left)
        restyle = core_table_ops.set_table_options(
            sheet, table, table.name, False, True, style=name
        )
        if restyle is not None:  # Medium2 is the default
            win.document.execute(restyle)
    grid.select_range(Range.parse("AH9"))
    grid._hadj.set_value(sheet.cols.position(33) - 20)  # tables in view
    yield
    yield from shot(win, "33-table-styles")
    grid.select_range(Range.parse("AH5"))
    dialog = TableOptionsDialog(win, core_table_ops.tables.table_at(sheet, 4, 33))
    check(
        dialog.header_switch.get_active()
        and dialog.styles[dialog.style_row.get_selected()] == "TableStyleMedium2",
        "Table Options show the header row and style",
    )
    dialog.header_switch.set_active(False)
    dialog.style_row.set_selected(dialog.styles.index("TableStyleMedium7"))
    dialog.on_apply()
    table = core_table_ops.tables.table_at(sheet, 4, 33)
    check(
        not table.header and table.style == "TableStyleMedium7" and sheet.cell(3, 33) is None,
        f"header row off and style changed ({table.header}, {table.style})",
    )
    from exqui.core.model.notes import Note as CoreNote

    win.document.execute(
        SetNotes(sheet, {**sheet.notes, (9, 34): CoreNote("restock on Monday", "me")})
    )
    grid.select_range(Range.parse("AI10"))
    win.activate_action("win.toggle-note-visible", None)
    check(sheet.notes[(9, 34)].visible, "a note is shown always")
    grid.select_range(Range.parse("AH12"))
    grid._hadj.set_value(sheet.cols.position(33) - 20)
    yield
    yield from shot(win, "34-shown-note")
    grid.select_range(Range.parse("AI10"))
    win.activate_action("win.show-active-note", None)
    boxes, draw = set(), grid._info_box
    grid._info_box = lambda *args: (boxes.add(args[2:4]), draw(*args))
    grid.queue_draw()
    yield from frames(3)
    del grid._info_box
    yield from shot(win, "34b-shown-note-selected")
    x, y, w, _h = grid.merged_rect(9, 34)
    check_eq(
        boxes,
        {(x + w + 6, y)},
        "a note set to be shown stays visible when selected, also if selecting shows no notes",
    )
    win.activate_action("win.show-active-note", None)
    win.set_search(True)
    win.formula_bar.set_search_query("restock")
    win._update_search(select=True)
    check(
        [(r, c) for _s, r, c in win._search_matches] == [(9, 34)],
        f"search finds text in notes ({win._search_matches})",
    )
    win.set_search(False)
    undo_to(win, history_mark)
    check(
        not core_table_ops.tables.table_at(sheet, 4, 33) and (9, 34) not in sheet.notes,
        "formatting and display checks undone",
    )


def toolbar_styles(ctx):
    """Text styles, alignment, colors, fonts, row autofit, clear style."""
    win = ctx.win
    win.tab_view.set_selected_page(win.tab_view.get_nth_page(0))
    grid = win.grid()
    sheet = grid.sheet
    grid.select_range(Range.parse("A2:A4"))
    for name in ("strikethrough", "wrap"):
        win.activate_action(f"win.{name}", None)
        check(all(getattr(sheet.style(r, 0), name) for r in (1, 2, 3)), f"{name} applied")
    win.activate_action("win.valign", GLib.Variant.new_string("top"))
    check_eq(sheet.style(1, 0).valign, "top", "vertical alignment applied")
    win.activate_action("win.align", GLib.Variant.new_string("justify"))
    check_eq(sheet.style(1, 0).align, "justify", "justify applied")
    yield
    check(win.lookup_action("wrap").get_state().get_boolean(), "wrap toggle reflects cell")
    check_eq(
        win.lookup_action("valign").get_state().get_string(), "top", "valign toggle reflects cell"
    )
    check_eq(
        win.toolbar.text.valign_button.get_icon_name(),
        "exqui-valign-top-symbolic",
        "valign button shows the cell's alignment",
    )

    grid.select_range(Range.parse("B1:D1"))
    yield
    rgba = Gdk.RGBA()
    rgba.parse("#f6d32d")
    win.toolbar.font.bg_color.set_rgba(rgba)
    check_eq(sheet.style(0, 1).bg, "#f6d32d", "background color applied")
    rgba.parse("#1c71d8")
    win.toolbar.font.fg_color.set_rgba(rgba)
    check_eq(sheet.style(0, 2).fg, "#1c71d8", "font color applied")
    blob = win.toolbar.font.fg_color.blob
    check(
        blob.foreground.equal(rgba)
        and blob.background.equal(Gdk.RGBA(red=1, green=1, blue=1, alpha=1)),
        "font color: icon in the color on a white blob for a dark color",
    )
    blob = win.toolbar.font.bg_color.blob
    check(
        blob.background.to_string() == "rgb(246,211,45)" and blob.foreground.red == 0,
        f"background color: blob in the color, black icon for a bright color ({blob.background.to_string()})",
    )
    grid.select_range(Range.parse("A2"))
    yield
    check(
        win.toolbar.font.bg_color.blob.background is None
        and win.toolbar.font.fg_color.blob.background is None,
        "no color set: color buttons show no blob",
    )
    grid.select_range(Range.parse("B1:D1"))
    yield
    win.toolbar.font.font_size.set_value(16)
    check_eq(sheet.style(0, 3).font_size, 16, "font size applied")
    from gi.repository import Pango

    win.toolbar.font.font_button.props.family = "Monospace"
    check_eq(sheet.style(0, 1).font, "Monospace", "font applied")
    grid.autofit_row(0)
    check(
        sheet.rows.size(0) > sheet.rows.default,
        f"row autofit for large font ({sheet.rows.size(0)})",
    )
    grid.select_range(Range.parse("A3"))
    long = "This is a long text that wraps inside the cell"
    type_text(grid, long)
    grid.autofit_row(2)
    check(
        sheet.rows.size(2) > 2 * sheet.rows.default,
        f"row autofit for wrapped text ({sheet.rows.size(2)})",
    )
    grid.select_range(Range.parse("A3"))
    yield
    base = win._base_font(grid).get_size() / Pango.SCALE
    check(
        win.toolbar.font.font_size.get_value() == base,
        f"font size shows default in points ({win.toolbar.font.font_size.get_value()} vs {base})",
    )
    yield from shot(win, "06-style-view")

    grid.select_range(Range.parse("D1"))
    win.activate_action("win.clear-style", None)
    st = sheet.style(0, 3)
    check(st.font_size is None and st.bg is None and not st.bold, "clear style resets appearance")
    undo(win)
    check_eq(sheet.style(0, 3).font_size, 16, "undo clear style")


def _menu_items(widget):
    out = [widget] if widget.get_css_name() == "modelbutton" else []
    child = widget.get_first_child()
    while child is not None:
        out += _menu_items(child)
        child = child.get_next_sibling()
    return out


def borders(ctx):
    """Presets, line styles, borders menu, color, last-used border button."""
    win, outdir = ctx.win, ctx.outdir
    grid, sheet = ctx.current()
    last = win.toolbar.cells.last_border_button
    check(
        last.get_icon_name() == "exqui-border-all-symbolic"
        and last.get_tooltip_text() == _("All Borders"),
        f"last-used border button starts with all borders ({last.get_icon_name()})",
    )
    grid.select_range(Range.parse("H12:I13"))
    last.emit("clicked")
    styles = [sheet.style(r, c) for r in (11, 12) for c in (7, 8)]
    check(
        all(s.border_top and s.border_bottom and s.border_left and s.border_right for s in styles),
        "last-used border button applies all borders at first",
    )
    undo(win)
    grid.select_range(Range.parse("E15:F17"))
    win.activate_action("win.border-line", GLib.Variant.new_string("thick"))
    win.activate_action("win.borders", GLib.Variant.new_string("outside"))
    check(
        sheet.style(14, 4).border_top == "thick"
        and sheet.style(16, 5).border_right == "thick"
        and sheet.style(15, 4).border_right is None,
        "outside borders with the chosen line",
    )
    win.activate_action("win.border-line", GLib.Variant.new_string("dashed"))
    win.activate_action("win.borders", GLib.Variant.new_string("inside"))
    check(
        sheet.style(14, 4).border_bottom == "dashed" and sheet.style(14, 4).border_top == "thick",
        "inside borders keep the outside ones",
    )
    grid.select_range(Range.parse("B12:C13"))  # merged range from above
    win.activate_action("win.border-line", GLib.Variant.new_string("double"))
    win.activate_action("win.borders", GLib.Variant.new_string("all"))
    check_eq(sheet.style(12, 2).border_bottom, "double", "borders on merged cells")
    grid.select_range(Range.parse("H17:I18"))
    win.activate_action("win.border-line", GLib.Variant.new_string("medium"))
    win.activate_action("win.borders", GLib.Variant.new_string("diagonal-cross"))
    check(
        sheet.style(16, 7).border_diagonal == "medium"
        and sheet.style(17, 8).diagonal_down
        and sheet.style(17, 8).diagonal_up,
        "diagonal cross borders",
    )
    check_eq(
        win.toolbar.cells.last_border_button.get_icon_name(),
        "exqui-border-diagonal-cross-symbolic",
        "the diagonal border becomes the repeated one",
    )
    for rng, preset in (("H21:I22", "vertical"), ("K21:L22", "horizontal")):
        grid.select_range(Range.parse(rng))
        win.activate_action("win.borders", GLib.Variant.new_string(preset))
        r, c = grid.selection.active
        styles = [sheet.style(r + i, c + j) for i in (0, 1) for j in (0, 1)]
        lines = {(s.border_left, s.border_right, s.border_top, s.border_bottom) for s in styles}
        check_eq(
            lines,
            {
                ("medium",) * 2 + (None,) * 2
                if preset == "vertical"
                else (None,) * 2 + ("medium",) * 2
            },
            f"{preset} borders: between and around the cells",
        )
        check_eq(
            win.toolbar.cells.last_border_button.get_icon_name(),
            f"exqui-border-{preset}-symbolic",
            f"{preset} borders become the repeated ones",
        )
    grid.select_range(Range.parse("H20"))
    yield
    yield from shot(win, "15-borders")
    borders_button = win.toolbar.cells.borders_button
    borders_button.popup()
    yield from frames(2)
    yield from shot(borders_button.get_popover(), "15b-borders-menu")
    borders_button.popdown()
    pdf2 = os.path.join(outdir, "borders.pdf")
    if os.path.exists(pdf2):
        os.unlink(pdf2)
    check(
        win.export_pdf(pdf2) and os.path.getsize(pdf2) > 1000, "PDF export with borders and merges"
    )
    grid.select_range(Range.parse("E15:F17"))

    def popover_buttons(widget, out):
        if isinstance(widget, (Gtk.Button, Gtk.CheckButton)):
            out.append(widget)
        child = widget.get_first_child()
        while child is not None:
            popover_buttons(child, out)
            child = child.get_next_sibling()
        return out

    borders_button.popup()
    yield
    entries = popover_buttons(borders_button.get_popover(), [])
    by_target = {
        (b.get_action_name(), b.get_action_target_value().get_string()): b
        for b in entries
        if b.get_action_name()
    }
    presets = [target for action, target in by_target if action == "win.borders"]
    check_eq(len(presets), 15, "borders popover has 15 border buttons")
    check_eq(
        {by_target[("win.borders", preset)].get_height() for preset in presets},
        {32},
        "border buttons as high as menu items",
    )

    def preset_row(preset):
        return [
            b.get_action_target_value().get_string()
            for b in popover_buttons(by_target[("win.borders", preset)].get_parent(), [])
        ]

    check(
        preset_row("all") == ["all", "outside", "inside", "inside-vertical", "inside-horizontal"]
        and preset_row("none") == ["none", "top", "bottom", "left", "right"]
        and preset_row("diagonal-up")
        == ["diagonal-down", "diagonal-up", "diagonal-cross", "vertical", "horizontal"],
        f"border rows: all/outside/inside/between columns/between rows, then none and sides, "
        f"then diagonals and all vertical/horizontal lines ({preset_row('all')}, {preset_row('none')}, {preset_row('diagonal-up')})",
    )
    check(
        isinstance(borders_button.get_popover(), Gtk.PopoverMenu)
        and all(b.has_css_class("flat") for k, b in by_target.items() if k[0] == "win.borders"),
        "borders popover is a menu with flat icon buttons",
    )
    styles = [target for action, target in by_target if action == "win.border-line"]
    check_eq(
        styles, ["thin", "medium", "thick", "dashed", "dotted", "double"], "line styles offered"
    )
    popover = borders_button.get_popover()

    cells = win.toolbar.cells
    row = cells.border_sample.get_ancestor(Gtk.Button)

    check(
        row.get_mapped()
        and row.get_child().get_first_child().get_label() == _("Line Style")
        and cells.border_sample.props.line == "medium"
        and not cells.border_color.get_mapped()
        and not any(w.get_mapped() for w in _menu_items(popover)),
        "borders menu: one row with a sample of the line style",
    )
    row.emit("clicked")
    yield from frames(3)
    dashed = by_target[("win.border-line", "dashed")]
    check(
        [w.props.text for w in _menu_items(popover) if w.get_mapped()] == [_("Line Style")]
        and dashed.get_mapped()
        and by_target[("win.border-line", "medium")].get_active()
        and cells.border_color.get_mapped(),
        "line style submenu with its title, the selected one checked, and the color",
    )
    dashed.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
    yield from frames(20)
    yield from shot(popover, "15c-border-lines")
    dashed.unset_state_flags(Gtk.StateFlags.PRELIGHT)
    from exqui.ui.widgets.color_blob import ColorBlob

    color = win.toolbar.cells.border_color
    select = color.get_child().get_first_child()
    automatic = color.get_next_sibling().get_child()
    select_x = select.compute_point(popover, Graphene.Point()).out_point.x
    automatic_x = automatic.compute_point(popover, Graphene.Point()).out_point.x
    red = Gdk.RGBA()
    red.parse("#e01b24")
    color.set_rgba(red)
    check(
        win.toolbar.cells.border_blob.background.equal(red),
        "border color: the blob shows the chosen color",
    )
    samples = [win.toolbar.cells.border_sample, dashed.get_child().get_last_child()]
    check(
        all(sample.props.rgba.equal(red) for sample in samples), "line samples in the chosen color"
    )
    yield from shot(popover, "15e-border-lines-red")
    color.set_rgba(None)
    check(
        isinstance(select.get_next_sibling(), ColorBlob)
        and select.get_label() == _("_Select…")
        and automatic.get_label() == _("_Automatic")
        and select_x == automatic_x,
        f"border color: 'Select…' and blob, 'Automatic' below, aligned ({select_x}, {automatic_x})",
    )
    dashed.grab_focus()
    dashed.activate()
    yield from frames(3)
    check_eq(
        win.lookup_action("border-line").get_state().get_string(), "dashed", "line style chosen"
    )
    focus = win.get_focus()
    check(
        popover.get_visible()
        and row.get_mapped()
        and cells.border_sample.props.line == "dashed"
        and by_target[("win.borders", "none")].get_mapped(),
        "choosing a line style goes back to the borders menu, which shows it",
    )
    check(
        focus is not None and focus.is_ancestor(popover) and focus.get_mapped(),
        f"the focus stays in the borders menu ({type(focus).__name__})",
    )
    yield from shot(popover, "15d-borders-menu-dashed")
    by_target[("win.borders", "none")].emit("clicked")
    yield
    check(
        all(sheet.style(r, c).border_top is None for r in (14, 15, 16) for c in (4, 5)),
        "no borders",
    )
    check(borders_button.get_popover().get_visible(), "borders popover stays open after an entry")
    # color chooser opens without the menu in front
    before = set(Gtk.Window.list_toplevels())
    win.toolbar.cells.border_color.emit("clicked")
    yield
    check(
        not borders_button.get_popover().get_visible(),
        "border color button closes the borders menu",
    )
    for window in set(Gtk.Window.list_toplevels()) - before:
        if isinstance(window, Gtk.Window) and window is not win:
            window.close()  # color chooser
    yield
    borders_button.popdown()
    win.activate_action("win.border-line", GLib.Variant.new_string("double"))
    undo(win)
    check_eq(sheet.style(14, 4).border_top, "thick", "undo borders")
    # last-used border button repeats the last preset ("none" above)
    check(
        last.get_icon_name() == "exqui-border-none-symbolic"
        and last.get_tooltip_text() == _("No Borders"),
        f"last-used border button follows the last preset ({last.get_icon_name()})",
    )
    win.activate_action("win.borders", GLib.Variant.new_string("outside"))
    undo(win)
    check_eq(
        last.get_tooltip_text(), _("Outside Borders"), "last-used border button: outside borders"
    )
    grid.select_range(Range.parse("E15:F17"))
    last.emit("clicked")
    check(
        sheet.style(14, 4).border_top == "double" and sheet.style(15, 4).border_left == "double",
        "last-used border button applies outside borders with the chosen line",
    )
    last.emit("clicked")
    check(
        sheet.style(14, 4).border_top is None
        and sheet.style(15, 4).border_left is None
        and sheet.style(14, 4).border_bottom == "dashed",
        "the same border again removes it",
    )
    undo(win, 2)


def conditional_formatting(ctx):
    """Sidebar, rule order, editing, color scales, drawing, print."""
    win, outdir = ctx.win, ctx.outdir
    grid, sheet = ctx.current()
    from exqui.ui.controls import conditional_sidebar as cfs

    grid.grab_focus()
    grid.select_range(Range.parse("C2:C4"))
    win.activate_action("win.conditional", None)
    yield from frames(2)
    sidebar = win.conditional_sidebar
    check(
        win.sidebar.props.content is sidebar
        and win.sidebar_split.get_show_sidebar()
        and win.lookup_action("conditional").get_state().get_boolean()
        and win.get_focus() is grid
        and sidebar.new_group.get_description() == "C2:C4"
        and not sidebar.list_group.get_visible(),
        "conditional formatting: a sidebar for the selected cells, no list without rules",
    )
    sidebar.type_row.set_selected(0)  # greater than
    sidebar.value_row.set_text("5")
    check(sidebar.add_button.get_sensitive(), "rule can be added")
    sidebar.on_add()
    check(len(sheet.conditional) == 1 and sheet.conditional[0].values == ("5",), "rule added")
    sidebar.type_row.set_selected(6)  # between
    sidebar.value_row.set_text("1")
    check(
        not sidebar.add_button.get_sensitive() and sidebar.value2_row.get_visible(),
        "between needs a second value",
    )
    sidebar.value2_row.set_text("=B2")
    sidebar.on_add()
    check(
        sheet.conditional[0].operator == "between" and sheet.conditional[0].values == ("1", "B2"),
        f"between rule with a formula value ({sheet.conditional[0].values})",
    )
    sidebar.type_row.set_selected(12)  # formula
    sidebar.value_row.set_text("=SUM(")
    check(
        not sidebar.add_button.get_sensitive() and sidebar.value_row.has_css_class("error"),
        "invalid formula is marked",
    )
    yield from frames(2)
    check(sidebar.rules_list.get_row_at_index(1) is not None, "rules are listed")
    first, second = sheet.conditional
    sidebar.activate_action("rules.move", GLib.Variant("(ii)", (0, 1)))
    check_eq(sheet.conditional, [second, first], "move a rule down via its menu")
    sidebar._move(1, 0)  # as a drop does
    check_eq(sheet.conditional, [first, second], "move a rule by drag and drop")
    menu = sidebar._move_menu(0, 2)
    labels = [
        menu.get_item_attribute_value(i, "label", None).get_string()
        for i in range(menu.get_n_items())
    ]
    check_eq(labels, [_("Move _Down"), _("Move to _Bottom")], "first rule cannot move up")
    yield
    yield from shot(win, "17-conditional-sidebar")
    yield from shot(sidebar.rules_list, "17c-conditional-rules")
    # edited rule loads into the fields, saves in its place
    gt_index = next(i for i, r in enumerate(sheet.conditional) if r.operator == ">")
    sidebar.load_rule(gt_index)
    check(
        sidebar.value_row.get_text() == "5"
        and sidebar.add_button.get_label() == _("_Save Rule")
        and sidebar.cancel_button.get_visible(),
        "a rule is loaded for editing",
    )
    sidebar.value_row.set_text("7")
    sidebar.format_row.set_selected(cfs.CUSTOM_FORMAT)  # bold on light blue
    check(
        sidebar.style_row.get_visible() and sidebar.colors_row.get_visible(),
        "custom format rows shown",
    )
    sidebar.bold_toggle.set_active(True)
    blue = Gdk.RGBA()
    blue.parse("#99c1f1")
    sidebar.fill_color.set_rgba(blue)
    sidebar.on_add()
    edited = sheet.conditional[gt_index]
    check(
        len(sheet.conditional) == 2
        and edited.values == ("7",)
        and edited.changes() == {"bold": True, "bg": "#99c1f1"}
        and edited.ranges == (Range.parse("C2:C4"),)
        and not sidebar.cancel_button.get_visible(),
        f"edited rule saved in its place ({edited})",
    )
    sidebar.load_rule(gt_index)
    check(
        sidebar.format_row.get_selected() == cfs.CUSTOM_FORMAT
        and sidebar.bold_toggle.get_active()
        and sidebar.fill_color.get_rgba().equal(blue),
        "a custom format is loaded for editing",
    )
    sidebar.on_cancel_edit()
    # color scale with thresholds
    sidebar.type_row.set_selected(len(cfs.RULE_TYPES) - 1)
    sidebar.scale_row.set_selected(2)  # white – green
    check(
        sidebar.min_type_row.get_visible()
        and not sidebar.mid_type_row.get_visible()
        and not sidebar.min_value_row.get_visible(),
        "threshold rows of a two-color scale",
    )
    sidebar.min_type_row.set_selected(cfs.MIN_KINDS.index("num"))
    sidebar.min_value_row.set_text("3")
    sidebar.on_add()
    scale = sheet.conditional[0]
    check(
        scale.kind == "scale" and scale.thresholds == (("num", "3"), ("max", "")),
        f"color scale with a threshold ({scale.thresholds})",
    )
    sidebar.load_rule(0)
    check(
        sidebar.min_type_row.get_selected() == cfs.MIN_KINDS.index("num")
        and sidebar.min_value_row.get_text() == "3",
        "thresholds are loaded for editing",
    )
    yield from shot(win, "17d-conditional-edit")
    sidebar.on_cancel_edit()
    win.activate_action("win.conditional", None)
    check(not win.sidebar_split.get_show_sidebar(), "the same action closes the sidebar")
    yield
    styled = grid.conditional.styles(sheet, Range.parse("C2:C4"))
    # 12 > 7 bold (edited rule); color scale on top sets the background
    check(
        styled.get((2, 2), {}).get("bold") and styled[(2, 2)].get("bg") == "#63be7b",
        f"value 12 highlighted by both rules ({styled})",
    )
    grid.select_range(Range.parse("E2"))
    grid._vadj.set_value(0)
    yield from frames(2)
    yield from shot(win, "17b-conditional")
    pdf3 = os.path.join(outdir, "conditional.pdf")
    if os.path.exists(pdf3):
        os.unlink(pdf3)
    check(
        win.export_pdf(pdf3) and os.path.getsize(pdf3) > 1000, "PDF export with conditional formats"
    )
    undo(win, 6)  # scale, edit, two moves, two added rules
    check_eq(sheet.conditional, [], "undo conditional formats")
    yield


def conditional_sidebar(ctx):
    """Changes of the selection, sheet or rules while the sidebar is open."""
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import InsertLines, SetConditional, SetSheetAttr
    from exqui.core.model.protection import SheetProtection

    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    sidebar, split = win.conditional_sidebar, win.sidebar_split
    grid.select_range(Range.parse("B2:B4"))
    win.activate_action("win.conditional", None)
    sidebar.value_row.set_text("1")
    grid.selection.set(1, 2)
    grid.selection.add(3, 3)
    grid._selection_changed()
    ranges = tuple(grid.selection.ranges)
    sidebar.on_add()
    check(
        len(ranges) == 2 and sheet.conditional[0].ranges == ranges,
        f"a new rule is for all cells selected by then ({sheet.conditional})",
    )
    yield
    sidebar.rules_list.get_row_at_index(0).emit("activate")
    yield
    check(
        sidebar.cancel_button.get_visible() and win.get_focus().is_ancestor(sidebar.new_group),
        "activating a rule loads it into the fields and goes there",
    )
    sidebar.value_row.set_text("2")
    grid.select_range(Range.parse("A1"))
    check(
        sidebar.value_row.get_text() == "2" and sidebar.new_group.get_description() == "C2, D4",
        "the edited rule keeps its inputs and cells when the selection changes",
    )
    win.document.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    check(
        sidebar.new_group.get_description() == "C3, D5" and sidebar.value_row.get_text() == "2",
        "and follows inserted rows",
    )
    sidebar.on_add()
    check_eq(
        [(r.values, r.ranges[0].to_a1()) for r in sheet.conditional],
        [(("2",), "C3")],
        "saving it changes the moved rule",
    )
    sidebar.load_rule(0)
    undo(win)
    check(
        not sidebar.cancel_button.get_visible() and sidebar.value_row.get_text() == "",
        "editing ends when the rule is changed by undo",
    )
    win.activate_action("win.add-sheet", None)
    yield
    other = win.current_sheet()
    check(not sidebar.list_group.get_visible(), "another sheet: its own rules")
    win.document.execute(SetConditional(other, sheet.conditional, ""))
    win.select_sheet(sheet)
    yield
    sidebar.load_rule(0)
    win.select_sheet(other)
    yield
    check(
        sidebar.sheet is other and not sidebar.cancel_button.get_visible(),
        "editing ends on another sheet, even with the same rule",
    )
    win.select_sheet(sheet)
    yield
    grid = win.grid()
    win.document.execute(SetSheetAttr(sheet, "protection", SheetProtection()))
    check(
        split.get_show_sidebar() and not sidebar.is_sensitive(),
        "protected sheet: the sidebar stays, but nothing can be changed",
    )
    undo(win)
    check(sidebar.is_sensitive(), "and again after undoing it")
    win.activate_action("win.names", None)
    check(
        win.sidebar.props.content is win.names_sidebar
        and not win.lookup_action("conditional").get_state().get_boolean(),
        "the names replace the conditional formatting",
    )
    win.activate_action("win.conditional", None)
    win.activate_action("win.sidebar", None)
    closed = not split.get_show_sidebar()
    win.activate_action("win.sidebar", None)
    check(
        closed and split.get_show_sidebar() and win.sidebar.props.content is sidebar,
        "the sidebar button opens the last page again",
    )
    wide = split.get_sidebar().get_width()
    win.document.execute(SetConditional(sheet, [*sheet.conditional] * 2, ""))
    sidebar.load_rule(0)
    win.set_default_size(360, 500)
    yield from frames(4)
    narrow = win.sidebar.compute_bounds(win)[1]
    check(
        wide <= 360 and narrow.get_x() >= 60 and narrow.get_x() + narrow.get_width() <= 360,
        f"fits into the sidebar, also in narrow windows ({wide}, {narrow.get_x()})",
    )
    yield from shot(win, "17e-conditional-narrow")
