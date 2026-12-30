# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: rows, sheets, frozen panes, merges, hidden lines and sheets."""

from exqui.core.base.address import Range
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk

from .util import (
    center,
    check,
    check_eq,
    click,
    context_labels,
    direct_children,
    frames,
    key,
    shot,
    type_text,
    undo,
    until,
)


def insert_rows(ctx):
    """Insert/delete with undo."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.selection.select_rows(1)
    win.activate_action("win.insert-rows-above", None)
    check_eq(sheet.raw(5, 3), "=SUM(D3:D5)", "insert row rewrites SUM")
    undo(win)
    check_eq(sheet.raw(4, 3), "=SUM(D2:D4)", "undo insert")
    win.activate_action("win.redo", None)
    undo(win)
    toasts, toast = [], win.toast
    win.toast = toasts.append
    for select, action in (
        (grid.selection.select_rows, "cols"),
        (grid.selection.select_cols, "rows"),
    ):
        select(1)
        win.activate_action(f"win.delete-{action}", None)
    win.toast = toast
    check_eq(toasts, [_("Cannot delete all columns"), _("Cannot delete all rows")], "refused")
    check_eq(sheet.raw(4, 3), "=SUM(D2:D4)", "whole rows or columns selected: sheet not emptied")


def sheets(ctx):
    """Second sheet, cross-sheet references, renaming."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    win.add_sheet()
    check(len(wb.sheets) == 2 and win.tab_view.get_n_pages() == 2, "sheet added")
    grid2 = win.grid()
    check(grid2 is not grid, "new sheet selected")
    type_text(grid2, "=Sheet1!D5*2")
    check_eq(grid2.sheet.value(0, 0), 60, "cross-sheet reference")
    from exqui.core.editing.commands import RenameSheet

    win.document.execute(RenameSheet(sheet, "Data"))
    check_eq(grid2.sheet.raw(0, 0), "=Data!D5*2", "rename rewrites references")
    check_eq(win.tab_view.get_nth_page(0).get_title(), "Data", "tab title follows rename")
    wanted = Adw.TabViewShortcuts.ALT_DIGITS | Adw.TabViewShortcuts.ALT_ZERO
    check_eq(win.tab_view.get_shortcuts() & wanted, wanted, "Alt+1–9 and Alt+0 switch sheets")
    win.tab_view.set_selected_page(win.tab_view.get_nth_page(0))
    yield


def close_sheet_tab(ctx):
    """Deletes the sheet; undo."""
    win, wb = ctx.win, ctx.wb
    win.add_sheet()
    yield
    page2 = win.tab_view.get_nth_page(1)
    win.tab_view.close_page(page2)
    yield
    check(len(wb.sheets) == 1 and win.tab_view.get_n_pages() == 1, "close tab deletes sheet")
    undo(win)
    check(len(wb.sheets) == 2 and win.tab_view.get_n_pages() == 2, "undo restores sheet")
    yield


def frozen_panes(ctx):
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.selection.set(1, 1)  # B2: freeze row 1 and column A
    win.activate_action("win.freeze", None)
    check_eq((sheet.freeze_rows, sheet.freeze_cols), (1, 1), "freeze at active cell")
    check(win.lookup_action("freeze").get_state().get_boolean(), "freeze toggle state")
    grid.select_range(Range.parse("M60"))
    yield
    check(grid.row_y(0) == 26 and grid.col_x(0) == grid._rhw, "frozen row/column stay in place")
    check(grid.row_y(59) > grid.row_y(0), "scrolled rows below frozen row")
    fx, fy = grid._rhw + 5, grid.row_y(59) + 3
    check_eq(grid.hit(fx, fy), ("cell", 59, 0), "hit test in frozen column")
    hx = grid.col_x(12) + 5
    check_eq(grid.hit(hx, 30), ("cell", 0, 12), "hit test in frozen row")
    yield from shot(win, "08-frozen")
    # last frozen row/column keeps its content while scrolled
    win.activate_action("win.freeze", None)
    grid.selection.set(2, 2)  # C3: freeze rows 1-2, columns A-B
    win.activate_action("win.freeze", None)
    grid._vadj.set_value(300)
    grid._hadj.set_value(300)
    yield
    row_spans, col_spans = grid._spans()
    check(row_spans[0][:2] == (0, 1) and col_spans[0][:2] == (0, 1), "two frozen rows and columns")
    check(
        grid.row_y(1) == 26 + sheet.rows.size(0)
        and grid.col_x(1) == grid._rhw + sheet.cols.size(0),
        "last frozen row/column stays in place",
    )
    yield from shot(win, "08b-frozen-2x2")
    win.activate_action("win.freeze", None)
    check_eq((sheet.freeze_rows, sheet.freeze_cols), (0, 0), "unfreeze")
    grid.select_range(Range.parse("A1"))
    yield


def merged_cells(ctx):
    """Selection, navigation, editor, context menu, merges across the freeze line."""
    win = ctx.win
    grid, sheet = ctx.current()
    for name, text in (("B12", "Merged title"), ("C12", "lost"), ("E12", "right")):
        grid.select_range(Range.parse(name))
        type_text(grid, text)
    grid.select_range(Range.parse("B12:C13"))
    win.activate_action("win.merge", None)
    yield
    check_eq(sheet.merges, [Range.parse("B12:C13")], "merge selection")
    check(
        sheet.raw(11, 1) == "Merged title" and sheet.raw(11, 2) == "",
        "merge keeps only the top-left value",
    )
    check(
        win.lookup_action("merge").get_state().get_boolean(),
        "merge toggle reflects merged selection",
    )
    click(grid, "C13")
    yield
    check(
        grid.selection.range == Range.parse("B12:C13") and grid.selection.active == (11, 1),
        "clicking a covered cell selects the whole merge",
    )
    key(grid, Gdk.KEY_Right)
    check_eq(grid.selection.active, (11, 3), "arrow key leaves the merge")
    key(grid, Gdk.KEY_Left)
    check_eq(grid.selection.active, (11, 1), "arrow key back onto the merge")
    key(grid, Gdk.KEY_Down)
    check_eq(grid.selection.active, (13, 1), "down from a merge skips its rows")
    grid.select_range(Range.parse("A12:B12"))
    check_eq(grid.selection.range, Range.parse("A12:C13"), "selections grow to whole merges")
    grid.select_range(Range.parse("B12"))
    grid.start_edit()
    yield
    _ex, _ey, ew, eh = grid.merged_rect(11, 1)
    # editor: 5 px side margins, as in ordinary cells
    check(
        grid.editor.get_height() >= eh - 1 and grid.editor.get_width() >= ew - 10,
        f"editor covers the merged range ({grid.editor.get_width()}x{grid.editor.get_height()} vs {ew}x{eh})",
    )
    grid.cancel_edit()
    yield
    yield from shot(win, "14-merged")
    win.activate_action("win.merge", None)
    check_eq(sheet.merges, [], "unmerge")
    undo(win, 2)
    check(
        sheet.merges == [] and sheet.raw(11, 2) == "lost", "undo merge restores the removed value"
    )
    win.activate_action("win.redo", None)
    check_eq(sheet.merges, [Range.parse("B12:C13")], "redo merge")
    grid.select_range(Range.parse("B12"))
    grid.select_range(Range.parse("F2:G3"))
    grid._on_context_menu(None, 1, *center(grid, "F2"))
    yield from frames(2)
    yield from shot(grid.context_menu, "14c-context-menu-table")
    grid.context_menu.popdown()
    # a merge crossing the freeze line is cut: frozen part stays, the rest scrolls
    grid.select_range(Range.parse("C1"))
    win.activate_action("win.freeze", None)
    yield from frames(2)  # scroll ranges update after a frame
    m = Range.parse("B12:C13")
    region = Range(0, 2, 20, 10)  # scrolled columns
    x0 = grid.pane_rect(m, region)[0]
    grid._hadj.set_value(150)
    grid._vadj.set_value(grid.sheet.rows.position(8))
    yield
    frozen_x, scrolled_x = grid.pane_rect(m, Range(0, 0, 20, 1))[0], grid.pane_rect(m, region)[0]
    check(
        frozen_x - scrolled_x == 150 and abs(frozen_x - x0) <= 2,
        f"merge crossing the freeze line is cut into panes ({x0}, {frozen_x}, {scrolled_x})",
    )
    yield from shot(win, "14b-merged-frozen")
    grid._hadj.set_value(0)
    grid._vadj.set_value(0)
    win.activate_action("win.freeze", None)
    grid.select_range(Range.parse("B12"))
    yield from frames(2)


def _descendants(widget):
    yield widget
    for child in direct_children(widget):
        yield from _descendants(child)


def _alphas(widget, y):
    """Opacity (0-255) of the pixels in row `y`."""
    w, h = widget.get_width(), widget.get_height()
    snap = Gtk.Snapshot.new()
    Gtk.WidgetPaintable.new(widget).snapshot(snap, w, h)
    node = snap.to_node()
    renderer = widget.get_native().get_renderer()
    texture = renderer.render_texture(node, Graphene.Rect().init(0, 0, w, h))
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = downloader.download_bytes()
    return list(data.get_data()[y * stride : y * stride + 4 * w][3::4])


def scrolled_tabs(ctx):
    """Fade and border where the sheet tabs are cut off."""
    win, bar = ctx.win, ctx.win.sheet_switcher.tab_bar
    scroller = next(
        w
        for w in _descendants(bar)
        if isinstance(w, Gtk.ScrolledWindow) and not w.has_css_class("pinned")
    )
    adjustment = scroller.get_hadjustment()
    for _i in range(14):
        win.add_sheet()

    def end():
        return adjustment.get_upper() - adjustment.get_page_size()

    yield from until(lambda: end() > 200, 60)
    yield from frames(20)  # new tabs grow
    sides = {}
    for name, position in (("start", 0), ("middle", end() / 2), ("end", end())):
        adjustment.set_value(position)
        yield from frames(3)
        alphas = _alphas(scroller, 1)  # above the tabs, nothing else is painted there
        sides[name] = [
            edge[0] > edge[1] > edge[12] > edge[40] == 0 for edge in (alphas, alphas[::-1])
        ]
        yield from shot(bar, f"16d-scrolled-tabs-{name}")
    yield from shot(win, "16e-scrolled-tabs")
    check_eq(
        sides,
        {"start": [False, True], "middle": [True, True], "end": [True, False]},
        "sheet tabs: border and fade only at cut off sides (left, right)",
    )


def hidden(ctx):
    """Rows, columns and sheets."""
    win, wb = ctx.win, ctx.wb
    win.add_sheet()  # for hiding sheets
    win.tab_view.set_selected_page(win.tab_view.get_nth_page(0))
    yield
    grid, sheet = ctx.current()
    grid.selection.select_rows(1, 2)
    grid._selection_changed(scroll=False)
    win.activate_action("win.hide-rows", None)
    check(sheet.rows.hidden == {1, 2} and sheet.rows.size(1) == 0, "hide rows")
    grid.select_range(Range.parse("A1"))
    key(grid, Gdk.KEY_Down)
    check_eq(grid.selection.active, (3, 0), "arrow down skips hidden rows")
    key(grid, Gdk.KEY_Up)
    check_eq(grid.selection.active, (0, 0), "arrow up skips hidden rows")
    grid.selection.select_cols(3)
    grid._selection_changed(scroll=False)
    win.activate_action("win.hide-cols", None)
    check_eq(sheet.cols.hidden, {3}, "hide column")
    yield
    grid.select_range(Range.parse("A1"))
    yield
    yield from shot(win, "16-hidden")
    grid.select_all()
    show = {_("_Show Hidden Rows"), _("_Show Hidden Columns")}
    check(not show & set(context_labels(grid)), "no show entries for a cell selection")
    grid.selection.select_rows(0, 5)
    check_eq(show & set(context_labels(grid)), {_("_Show Hidden Rows")}, "show entry for rows")
    grid.selection.select_cols(2, 4)
    check_eq(
        show & set(context_labels(grid)), {_("_Show Hidden Columns")}, "show entry for columns"
    )
    grid.context_menu.set_pointing_to(grid.to_widget(100, 100))
    grid.context_menu.popup()
    yield from frames(2)
    yield from shot(grid.context_menu, "16c-context-menu-columns")
    grid.context_menu.popdown()
    grid.selection.select_rows(0, 5)
    win.activate_action("win.show-rows", None)
    check_eq(sheet.rows.hidden, set(), "show hidden rows")
    undo(win, 3)
    check(not sheet.rows.hidden and not sheet.cols.hidden, "undo hiding")
    # sheets
    first = wb.sheets[0]
    switcher = win.sheet_switcher

    def sheet_menu_actions():
        menu = switcher.menu_button.get_menu_model()
        links = [menu.get_item_link(i, Gio.MENU_LINK_SECTION) for i in range(menu.get_n_items())]
        return [
            [
                section.get_item_attribute_value(i, "action", None).get_string()
                for i in range(section.get_n_items())
            ]
            for section in links
        ]

    menu_actions = [
        ["win.rename-sheet", "win.hide-sheet", "win.unhide-sheet", "win.delete-sheet"],
        ["win.sheet-protection"],
        ["win.protect-workbook"],
    ]
    check_eq(
        sheet_menu_actions(),
        [*menu_actions, []],
        "sheet menu: the tabs' context menu and workbook protection",
    )
    check_eq(win.tab_view.get_menu_model().get_n_items(), 2, "tab context menu unchanged by it")
    check(
        switcher.menu_button.get_visible()
        and win.tab_overview.get_secondary_menu() is switcher.menu_button.get_menu_model(),
        "sheet menu without hidden sheets, also in the tab overview",
    )
    switcher.menu_button.popup()
    yield from frames(2)
    yield from shot(switcher.menu_button.get_popover(), "16a-sheet-menu")
    switcher.menu_button.popdown()
    # the menu's tab is no longer selected when choosing an entry
    second = wb.sheets[1]
    win.tab_view.set_selected_page(win._pages[second])
    yield from frames(2)
    tab = next(w for w in _descendants(switcher.tab_bar) if w.get_css_name() == "tab")
    tab.activate_action("menu.popup", None)  # for the selected tab
    yield from frames(3)
    win.tab_view.set_selected_page(win._pages[first])
    yield
    check(win._menu_page is win._pages[second], "tab context menu open for its tab")
    entry = next(
        w
        for w in _descendants(switcher.tab_bar)
        if w.get_css_name() == "modelbutton"
        and w.get_mapped()
        and w.props.text == _("_Hide").replace("_", "")
    )
    entry.emit("clicked")
    yield from frames(5)
    check(second.hidden and not first.hidden, "tab context menu acts on its tab's sheet")
    check(win._menu_page is None, "closing the tab context menu resets its sheet")
    undo(win)
    yield
    win.on_setup_menu(win.tab_view, win._pages[first])
    win.on_setup_menu(win.tab_view, None)
    check(
        win._menu_sheet() is win.current_sheet(),
        "sheet menu is for the selected sheet after a tab's context menu was closed",
    )
    win.tab_view.set_selected_page(win._pages[first])
    win._menu_page = win._pages[first]
    win.activate_action("win.hide-sheet", None)
    yield
    check(first.hidden and first not in win._pages and win.grid().sheet is not first, "hide sheet")
    check(
        sheet_menu_actions() == [*menu_actions, ["win.show-sheet"]],
        "sheet menu lists the hidden sheet",
    )
    check_eq(
        switcher.menu_button.get_direction(),
        Gtk.ArrowType.UP,
        "sheet menu opens upwards (tab bar at the bottom)",
    )
    switcher.menu_button.popup()
    yield from frames(2)
    yield from shot(switcher.menu_button.get_popover(), "16b-sheet-menu-hidden")
    yield from shot(switcher.menu_button.get_parent().get_parent(), "16c-tab-bar-end")
    switcher.menu_button.popdown()
    win._menu_page = win._pages[wb.sheets[1]]
    win.activate_action("win.hide-sheet", None)
    check(not wb.sheets[1].hidden, "the last visible sheet cannot be hidden")
    state = win.document.history.state
    win.activate_action("win.show-sheet", GLib.Variant.new_string(first.name))
    yield
    check(
        first.hidden
        and win.grid().sheet is first
        and win.tab_view.get_page_position(win._pages[first]) == 0
        and win.document.history.state == state,
        "hidden sheet shown in its place for now, without changing the workbook",
    )
    win.tab_view.set_selected_page(win._pages[wb.sheets[1]])
    yield from frames(2)
    check(first not in win._pages and first.hidden, "hidden sheet's tab goes on leaving it")
    win.activate_action("win.show-sheet", GLib.Variant.new_string(first.name))
    yield
    win.on_setup_menu(win.tab_view, win._pages[first])
    check(
        win.lookup_action("unhide-sheet").get_enabled()
        and not win.lookup_action("hide-sheet").get_enabled(),
        "tab menu of a hidden sheet offers unhiding only",
    )
    win.activate_action("win.unhide-sheet", None)
    yield
    check(
        sheet_menu_actions() == [*menu_actions, []],
        "sheet menu lists no hidden sheets again",
    )
    win.tab_view.set_selected_page(win._pages[wb.sheets[1]])
    yield from frames(2)
    check(
        not first.hidden
        and first in win._pages
        and win.tab_view.get_page_position(win._pages[first]) == 0,
        "unhidden sheet keeps its tab",
    )
    win.on_setup_menu(win.tab_view, win._pages[first])
    check(
        win.lookup_action("hide-sheet").get_enabled()
        and not win.lookup_action("unhide-sheet").get_enabled(),
        "tab menu of a visible sheet offers hiding only",
    )
    win._menu_page = None
    win.tab_view.set_selected_page(win._pages[first])
    yield
