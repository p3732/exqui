# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: typing, selection indicator, formula bar, committing input."""

from exqui.core.base.address import Range
from gi.repository import Gdk, Gtk

from .util import (
    check,
    check_eq,
    find_buttons_in,
    key,
    shot,
    type_text,
    undo,
)


def typing(ctx):
    """Typing, navigation, a formula, the fill handle, SUM over the filled range."""
    grid, sheet, n = ctx.grid, ctx.sheet, ctx.n
    for text in ["Item", "Apple", "Banana", "Cherry"]:
        type_text(grid, text)
    key(grid, Gdk.KEY_Right)
    key(grid, Gdk.KEY_Up)
    key(grid, Gdk.KEY_Up)
    key(grid, Gdk.KEY_Up)
    check_eq(grid.selection.active, (1, 1), "navigation lands on B2")
    grid.selection.set(0, 1)
    for text in ["Price", n("1.5"), n("0.25"), "3"]:
        type_text(grid, text)
    grid.selection.set(0, 2)
    for text in ["Qty", "4", "12", "7"]:
        type_text(grid, text)
    grid.selection.set(0, 3)
    type_text(grid, "Total")
    type_text(grid, "=b2*c2")
    check_eq(sheet.raw(1, 3), "=B2*C2", "formula normalized")
    check_eq(sheet.value(1, 3), 6, "formula evaluated")
    yield

    # fill handle: D2 -> D2:D4
    grid.autofill(Range.parse("D2"), Range.parse("D2:D4"))
    check(sheet.value(3, 3) == 21, f"autofill shifts references (D4={sheet.value(3, 3)})")
    grid.selection.set(4, 3)
    type_text(grid, "=SUM(D2:D4)")
    check_eq(sheet.value(4, 3), 30, "SUM over filled range")


def selection_indicator(ctx):
    """Count, sum and average; typed dates."""
    win, grid, sheet, loc = ctx.win, ctx.grid, ctx.sheet, ctx.loc
    grid.select_range(Range.parse("D2:D5"))
    check(
        win.selection_indicator.get_visible_child_name() == "selection"
        and win.selection_indicator.count_label.get_text() == "4"
        and win.selection_indicator.sum_label.get_text() == "Σ 60"
        and win.selection_indicator.average_label.get_text().startswith("∅ "),
        f"selection indicator ({win.selection_indicator.count_label.get_text()!r}, {win.selection_indicator.sum_label.get_text()!r}, "
        f"{win.selection_indicator.average_label.get_text()!r})",
    )
    check(
        win.selection_indicator.get_next_sibling() is win.name_box_slot
        and win.name_box_slot.get_next_sibling() is win.sheet_switcher
        and win.selection_indicator.get_parent().get_last_child() is win.zoom_button,
        "selection indicator before the sheet tabs, zoom in the corner",
    )
    frame = win.selection_indicator.selection_frame
    check(
        frame.has_css_class("exqui-selection-frame")
        and win.selection_indicator.count_label.get_parent() is frame,
        "count framed like a selection",
    )
    yield
    yield from shot(win, "01b-selection-indicator")
    width = win.selection_indicator.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
    grid.select_range(Range.parse("A1:D1"))
    check(
        win.selection_indicator.measure(Gtk.Orientation.HORIZONTAL, -1)[1] == width
        and win.selection_indicator.sum_label.get_text() == ""
        and win.selection_indicator.count_label.get_text() == "4",
        "text only: count without sum/average, same indicator width",
    )
    grid.selection.set(5, 0)
    date_text = ctx.date_text()
    type_text(grid, date_text)
    check_eq(sheet.style(5, 0).number_format, loc.date_format, "date input gets locale date format")
    check_eq(sheet.value(5, 0), 46352, "date input value")
    for row in (49, 50):  # two dates: average only, centered
        grid.selection.set(row, 25)
        type_text(grid, date_text)
    grid.select_range(Range.parse("Z50:Z51"))
    check(
        not win.selection_indicator.sum_label.get_visible()
        and win.selection_indicator.average_label.get_text() == "∅ " + date_text,
        f"dates: average alone, vertically centered ({win.selection_indicator.average_label.get_text()!r})",
    )
    grid.select_range(Range.parse("A1:D1"))
    check(
        win.selection_indicator.sum_label.get_visible(), "count only: sum line kept for the width"
    )
    undo(win, 2)
    check(
        sheet.cell(49, 25) is None and sheet.cell(50, 25) is None, "dates for the indicator undone"
    )


def formula_bar_locale(ctx):
    """Formula bar shows dates, numbers and formulas localized; toolbar basics."""
    win, grid, sheet, n, f = ctx.win, ctx.grid, ctx.sheet, ctx.n, ctx.f
    date_text = ctx.date_text()
    grid.selection.set(5, 0)
    type_text(grid, date_text)
    grid.selection.set(5, 0)
    grid.emit("selection-changed")
    check_eq(win.formula_bar.formula_entry.get_text(), date_text, "formula bar shows date")
    grid.selection.set(1, 1)
    grid.emit("selection-changed")
    check_eq(win.formula_bar.formula_entry.get_text(), n("1.5"), "formula bar shows local number")
    grid.selection.set(7, 3)
    type_text(grid, f("=ROUND(B2*3,1)"))
    check(
        sheet.raw(7, 3) == "=ROUND(B2*3,1)" and sheet.value(7, 3) == 4.5,
        "localized formula stored canonically",
    )
    grid.selection.set(7, 3)
    grid.emit("selection-changed")
    check_eq(
        win.formula_bar.formula_entry.get_text(),
        f("=ROUND(B2*3,1)"),
        "formula bar shows localized formula",
    )
    check(
        grid.selection_stats() is None
        and win.selection_indicator.get_visible_child_name() == "text"
        and win.selection_indicator.status_label.get_text() == "",
        "no selection statistics for a single cell",
    )
    check(not win.toolbar.hide_note_button.get_visible(), "note toggle hidden without notes")
    check(
        isinstance(win.toolbar.hide_note_button.get_next_sibling(), Gtk.MenuButton)
        and win.toolbar.hide_note_button.get_next_sibling().get_icon_name()
        == "exqui-sections-symbolic",
        "note toggle before the toolbar buttons menu",
    )
    check(
        any(b.get_action_name() == "win.bold" for b in find_buttons_in(win.toolbar.text_group))
        and not any(
            b.get_action_name() in ("win.cut", "win.copy", "win.paste")
            for b in find_buttons_in(win.toolbar)
        ),
        "text style section, no clipboard buttons in the toolbar",
    )
    check(
        win.formula_bar.formula_entry.get_icon_name(Gtk.EntryIconPosition.PRIMARY) is None,
        "no lock in the formula entry",
    )
    for name in ("name_box", "formula_entry"):
        entry = getattr(win.formula_bar, name)
        text, box = entry.get_delegate(), entry.get_parent()
        bounds = entry.compute_bounds(box)[1]  # with the padding
        middle = bounds.get_y() + bounds.get_height() / 2
        check(
            all(
                box.pick(x, middle, Gtk.PickFlags.DEFAULT) is text
                for x in (bounds.get_x() + 1, bounds.get_x() + bounds.get_width() - 2)
            ),
            f"{name}: clickable from edge to edge",
        )
        start = text.translate_coordinates(box, 0, 0)[0] - bounds.get_x()
        check_eq(start, 9, f"{name}: text starts as in other entries")
    grid.select_range(Range.parse("D8"))
    grid.clear_contents()
    yield
    yield from shot(win, "01-data")


def committing(ctx):
    """Invalid formula keeps editing; Ctrl+Enter; committing from the formula bar."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.selection.set(6, 0)
    type_text(grid, "=SUM(1")
    check(grid.editing, "invalid formula keeps the editor open")
    key(grid, Gdk.KEY_Escape)
    check(not grid.editing and sheet.raw(6, 0) == "", "escape cancels editing")
    # ctrl+enter confirms and stays, in cell and formula bar
    grid._on_key_pressed(None, Gdk.KEY_7, 0, 0)
    grid.editor.set_text("7")
    key(grid, Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)
    check(
        not grid.editing and sheet.value(6, 0) == 7 and grid.selection.active == (6, 0),
        "ctrl+enter confirms and stays",
    )
    win.formula_bar.formula_entry.set_text("8")
    win.formula_bar.on_formula_key(None, Gdk.KEY_Return, 0, Gdk.ModifierType.CONTROL_MASK)
    check(
        sheet.value(6, 0) == 8 and grid.selection.active == (6, 0),
        "formula bar: ctrl+enter confirms and stays",
    )
    undo(win, 2)
    check_eq(sheet.raw(6, 0), "", "ctrl+enter entries undone")

    # formula bar
    grid.selection.set(6, 1)
    win.formula_bar.formula_entry.set_text("=B2+B3")
    win.formula_bar.formula_entry.emit("activate")
    check_eq(sheet.value(6, 1), 1.75, "formula bar commits")
