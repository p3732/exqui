# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: typing, selection indicator, formula bar, committing input."""

from exqui.core.base.address import Range
from exqui.core.editing.navigation import SelectionStats
from exqui.core.text.formatting import compact_number
from gi.repository import Gdk, Gtk

from .util import (
    check,
    check_eq,
    find_buttons_in,
    frames,
    iter_children,
    key,
    shot,
    type_text,
    undo,
    undo_mark,
    undo_to,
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
        and win.selection_indicator.sum_label.get_text() == "60"
        and win.selection_indicator.average_label.get_text() == "15",
        f"selection indicator ({win.selection_indicator.count_label.get_text()!r}, {win.selection_indicator.sum_label.get_text()!r}, "
        f"{win.selection_indicator.average_label.get_text()!r})",
    )
    check(
        win.selection_slot.get_next_sibling() is win.name_box_slot
        and win.name_box_slot.get_next_sibling() is win.sheet_switcher
        and win.selection_slot.get_parent().get_last_child() is win.zoom_button,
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
    button = win.selection_button

    def bounds(widget):
        rect = widget.compute_bounds(win)[1]
        return rect.get_x(), rect.get_width(), rect.get_height()

    with_sum, tabs = bounds(button), bounds(win.sheet_switcher)
    check(
        not win.selection_indicator.sum_label.get_layout().is_ellipsized(),
        "sum and average fit beside the sheet tabs",
    )
    for cells, count in (("A1:D1", "4"), ("B2", "1"), ("H9", "")):  # texts, one cell
        grid.select_range(Range.parse(cells))
        yield from frames(2)
        x, width, height = bounds(button)
        frame_x, frame_width, _height = bounds(frame)
        check(
            win.selection_indicator.count_label.get_text() == count
            and not win.selection_indicator.values_box.get_visible()
            and frame_x - x == x + width - (frame_x + frame_width),
            f"{cells}: the button only encloses the selection frame ({x}, {width}, {frame_x}, {frame_width})",
        )
        check(
            (x, height) == (with_sum[0], with_sum[2])
            and width < with_sum[1]
            and bounds(win.sheet_switcher) == tabs,
            f"{cells}: narrower button, sheet tabs keep their place",
        )
    check_eq(with_sum[2], bounds(win.zoom_button)[2], "same height as the zoom button")
    status = win.selection_indicator.status_label
    win.selection_indicator.show_text("12345 of 1048576 rows")
    yield from frames(2)
    check(
        status.get_layout().is_ellipsized() and bounds(win.sheet_switcher) == tabs,
        "long status text: ellipsized, sheet tabs keep their place",
    )
    date = ctx.date_text()
    for text in (
        *(compact_number(x, loc) for x in (-1234567.8, -1.23456e12, -1.23456e-12, -1.2345e-120)),
        date,
        f"{date} 12:30",
    ):
        win.selection_indicator.show_stats(SelectionStats("1048576", None, text))
        yield from frames(2)
        check_eq(bounds(win.sheet_switcher), tabs, f"average {text}: sheet tabs keep their place")
    average = win.selection_indicator.average_label
    win.selection_indicator.show_stats(SelectionStats("2", None, date))
    yield from frames(2)
    check(not average.get_layout().is_ellipsized(), "average date: fits")
    mark = undo_mark(win)
    for row, text in ((49, "1"), (50, "1"), (51, "2")):
        grid.selection.set(row, 25)
        type_text(grid, text)
    grid.select_range(Range.parse("Z50:Z52"))
    yield from frames(2)
    indicator = win.selection_indicator
    tilde = indicator.average_label.create_pango_layout("~").get_pixel_size()[0]
    check(
        (indicator.sum_label.get_text(), indicator.average_label.get_text())
        == ("4", ctx.n("1.33333"))
        and not indicator.sum_rounded.get_visible()
        and indicator.average_rounded.get_visible(),
        f"wavy icon before the rounded average only ({indicator.average_label.get_text()!r})",
    )
    check(
        abs(indicator.average_rounded.get_width() - tilde) <= 1
        and Gtk.IconTheme.get_for_display(win.get_display()).has_icon(
            indicator.average_rounded.get_icon_name()
        ),
        f"icon as wide as a tilde ({indicator.average_rounded.get_width()}, {tilde})",
    )
    yield from shot(win, "01e-selection-indicator-rounded")
    undo_to(win, mark)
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
        not win.selection_indicator.sum_row.get_visible()
        and win.selection_indicator.average_row.get_visible()
        and win.selection_indicator.average_label.get_text() == date_text,
        f"dates: average alone, vertically centered ({win.selection_indicator.average_label.get_text()!r})",
    )
    undo(win, 2)
    check(
        sheet.cell(49, 25) is None and sheet.cell(50, 25) is None, "dates for the indicator undone"
    )


def selection_menu(ctx):
    """The selection indicator opens the grid's context menu."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    button, menu = win.selection_button, win.selection_menu

    def entry(label):
        return next(
            (
                w
                for w in iter_children(menu)
                if w.get_css_name() == "modelbutton" and w.props.text == label.replace("_", "")
            ),
            None,
        )

    button.popup()
    yield from frames(3)
    check(
        menu.get_visible()
        and entry(ngettext("_Delete Row", "_Delete {count} Rows", 1))
        and not entry(_("_Merge Cells")),
        "one cell selected: the grid's context menu without merging",
    )
    button.popdown()
    yield from frames(3)
    check(win.get_focus() is grid, "closing the selection menu returns the focus to the grid")
    grid.select_range(Range.parse("F2:G3"))
    button.popup()
    yield from frames(3)
    yield from shot(win, "01c-selection-menu")
    entry(_("_Merge Cells")).emit("clicked")
    yield from frames(3)
    check(
        sheet.merges == [Range.parse("F2:G3")] and win.get_focus() is grid,
        f"menu entries follow the selection and act on it ({sheet.merges})",
    )
    undo(win)
    grid.selection.set(6, 6)
    for text, committed in (("=1+", False), ("=1+1", True)):
        if not grid.editing:
            key(grid, Gdk.KEY_equal)
        grid.editor.set_text(text)
        button.popup()
        yield from frames(3)
        check(
            (menu.get_visible(), button.get_active(), not grid.editing) == (committed,) * 3,
            f"the menu finishes the edit, stays closed if that fails ({text})",
        )
    check_eq(sheet.raw(6, 6), "=1+1", "the edit is kept")
    button.popdown()
    yield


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
        win.selection_indicator.get_visible_child_name() == "selection"
        and win.selection_indicator.count_label.get_text() == "1"
        and win.selection_indicator.sum_label.get_text() == "",
        "a single cell with a value: only the count",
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
