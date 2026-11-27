"""Smoke steps. The window: mixin contracts, dialogs, zoom, dark mode, the smallest size."""

import annotationlib
import contextlib
import gettext
import logging

from exqui.core.editing.commands import RenameSheet
from exqui.core.model.address import Range
from gi.repository import Adw, GLib, Gtk

from .util import (
    check,
    check_eq,
    frames,
    shot,
    undo,
    until,
)


def mixin_contracts(ctx):
    """The window and grid provide what their mixins need."""
    win, grid = ctx.win, ctx.grid
    from exqui.ui.grid import drawings, editor, geometry, render
    from exqui.ui.window import files, links, search
    from exqui.ui.window import format as fmt  # not the builtin

    for host, protocol in (
        (grid, render.GridRenderHost),
        (grid, editor.GridEditHost),
        (grid, geometry.GridGeometryHost),
        (win, files.FilesHost),
        (win, fmt.FormatHost),
        (win, search.SearchHost),
        (win, links.LinksHost),
        (grid, drawings.GridDrawingsHost),
    ):
        names = annotationlib.get_annotations(protocol, format=annotationlib.Format.FORWARDREF)
        missing = [name for name in names if not hasattr(host, name)]
        check(not missing, f"{type(host).__name__} provides {protocol.__name__} {missing or ''}")


def about_and_shortcuts(ctx):
    """The About and Keyboard Shortcuts dialogs."""
    app, win = ctx.app, ctx.win
    app.activate_action("about", None)
    yield
    dialog = win.get_visible_dialog()
    check(dialog is not None and dialog.__class__.__name__ == "AboutDialog", "about dialog opens")
    if dialog is not None:
        dialog.close()
    yield

    # keyboard shortcuts dialog (Adw.Application, from resources)
    check(app.lookup_action("shortcuts") is not None, "app.shortcuts action exists")
    check(
        "<Control>question" in app.get_accels_for_action("app.shortcuts"), "Ctrl+? opens shortcuts"
    )
    app.activate_action("shortcuts", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and dialog.__class__.__name__ == "ShortcutsDialog",
        "shortcuts dialog opens",
    )
    yield from shot(win, "10-shortcuts")
    if dialog is not None:
        dialog.close()
    yield


def pane_focus(ctx):
    """F6 / Shift+F6 move the focus between sheet, sheet tabs, toolbar and formula bar."""
    win, grid = ctx.win, ctx.grid
    app = win.get_application()
    check_eq(app.get_accels_for_action("win.next-pane"), ["F6"], "F6 is win.next-pane")
    check_eq(
        app.get_accels_for_action("win.previous-pane"), ["<Shift>F6"], "Shift+F6 previous pane"
    )

    def pane():
        focus = win.get_focus()
        for name in ("tab_view", "sheet_switcher", "toolbar", "formula_bar"):
            if focus is not None and focus.is_ancestor(getattr(win, name)):
                return name
        return None

    grid.grab_focus()
    yield
    order = []
    for _step in range(4):
        win.activate_action("win.next-pane", None)
        yield
        order.append(pane())
    check_eq(order, ["sheet_switcher", "toolbar", "formula_bar", "tab_view"], "F6 order")
    check(win.get_focus() is grid, "F6 returns to the grid")
    win.activate_action("win.previous-pane", None)
    yield
    check_eq(pane(), "formula_bar", "Shift+F6 goes backwards")
    win.activate_action("win.next-pane", None)
    yield
    grid.start_edit()
    yield
    focus = win.get_focus()
    win.activate_action("win.next-pane", None)
    yield
    check(grid.editing and win.get_focus() is focus, "F6 does nothing while editing a cell")
    grid.cancel_edit()
    yield


def zoom(ctx):
    """Zoom: menu levels, zoom steps."""
    win = ctx.win
    grid = win.grid()
    section = win.zoom_button.get_menu_model().get_item_link(0, "section")
    zoom_items = [
        section.get_item_attribute_value(i, "label", None).get_string()
        for i in range(section.get_n_items())
    ]
    check(
        zoom_items == ["50%", "75%", "90%", "100%", "125%", "150%", "200%"]
        and win.zoom_button.get_label() == "100%",
        f"zoom levels ({zoom_items})",
    )
    width = grid.get_width()
    win.activate_action("win.zoom", GLib.Variant.new_string("200"))
    yield
    check(
        grid.zoom == 2
        and win.zoom_button.get_label() == "200%"
        and abs(grid.view_width() - width / 2) < 1,
        f"zoomed to 200 % ({grid.zoom}, {grid.view_width()})",
    )
    grid.select_range(Range.parse("B2"))
    x, y, w, h = grid.cell_rect(1, 1)
    check_eq(grid.hit(x + w / 2, y + h / 2)[1:], (1, 1), "hit testing in unzoomed px")
    grid.start_edit()
    yield from frames(2)
    bounds = grid.editor.compute_bounds(grid)[1]
    check(
        abs(bounds.get_x() - x * 2) < 2 and bounds.get_width() >= w * 2 - 2,
        f"editor scaled with the grid ({bounds.get_x()}, {bounds.get_width()} for {x}, {w})",
    )
    yield from shot(win, "35-zoom-200")
    grid.cancel_edit()
    grid.emit("zoom-step", -1)
    check_eq(win.zoom_button.get_label(), "150%", "zooming out one step")
    win.activate_action("win.zoom", GLib.Variant.new_string("100"))
    check_eq(grid.zoom, 1, "back to 100 %")


def dark_mode(ctx):
    """Dark mode screenshot."""
    win = ctx.win
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    yield from frames(2)
    yield from shot(win, "04-dark")
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)


def _overview_texts(switcher) -> set:
    """Visible texts of the overview's own widgets (not of the window content)."""
    texts = set()
    for w in switcher.overview_internals():
        for getter in ("get_label", "get_title", "get_placeholder_text", "get_tooltip_text"):
            if w.get_mapped() and hasattr(w, getter):
                value = getattr(w, getter)()
                if isinstance(value, str) and value:
                    texts.add(value)
    return texts


def narrow_window(ctx):
    """The smallest size recommended by the HIG (360x294), at standard scale."""
    win, wb = ctx.win, ctx.wb
    Gtk.Settings.get_default().props.gtk_xft_dpi = 96 * 1024
    bottom_bar = win.sheet_switcher.get_parent()
    yield from frames(2)
    wide_height = bottom_bar.get_height()
    win.set_default_size(360, 294)
    yield from frames(2)
    content = win.get_content()
    min_w = content.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    min_h = content.measure(Gtk.Orientation.VERTICAL, -1)[0]
    check(min_w <= 360 and min_h <= 294, f"fits 360x294 (minimum {min_w}x{min_h})")
    win.activate_action("win.find-replace", None)
    yield from frames(2)
    min_w = content.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    min_h = content.measure(Gtk.Orientation.VERTICAL, -1)[0]
    check(min_w <= 360 and min_h <= 294, f"fits 360x294 while searching (minimum {min_w}x{min_h})")
    yield from shot(win, "09b-narrow-search")
    check(not win.toolbar.get_visible(), "narrow + replace hides the formatting toolbar")
    win.set_search(False)
    check(
        win.lookup_action("print-from-menu").get_enabled(), "narrow layout: print in the main menu"
    )
    check(
        not win.print_button.get_visible() and win.save_content.get_label() == "",
        "narrow layout: icon-only header buttons",
    )
    check(
        win.selection_indicator.get_visible()
        and win.sheet_switcher.get_visible_child_name() == "narrow",
        "narrow layout: selection indicator kept, sheet name + tab button instead of the tab bar",
    )
    check_eq(bottom_bar.get_height(), wide_height, "narrow layout: bottom bar keeps its height")
    check_eq(
        win.sheet_switcher.sheet_label.get_text(),
        wb.sheets[0].name,
        "narrow layout: sheet name shown",
    )
    win.workbook.execute(RenameSheet(wb.sheets[0], "A rather long sheet name for a narrow window"))
    yield from frames(2)
    label = win.sheet_switcher.sheet_label
    check(
        label.get_text() == wb.sheets[0].name
        and label.get_layout().is_ellipsized()
        and label.get_width() < label.measure(Gtk.Orientation.HORIZONTAL, -1)[1],
        "long sheet name follows renames, ellipsized at the end",
    )
    yield from shot(win, "09-narrow")
    undo(win)
    yield
    # the tab button opens the overview; its new-tab button adds a sheet
    sheets = len(wb.sheets)
    win.sheet_switcher.tab_button.activate()
    yield from until(lambda: win.tab_overview.get_open(), 50)
    yield from frames(3)
    check(win.tab_overview.get_open(), "tab button opens the sheet overview")
    # HACK in SheetSwitcher: libadwaita's "tab" texts replaced; a failure
    # here means libadwaita's internals changed (the app keeps working)
    switcher = win.sheet_switcher
    check(switcher.relabel_overview(), "overview: internal text widgets found")
    check_eq(
        win.sheet_switcher.tab_button.get_first_child().get_tooltip_text(),
        _("Show Sheets"),
        "tab button tooltip",
    )
    texts = _overview_texts(switcher)
    check(
        ngettext("{count} Sheet", "{count} Sheets", 1).format(count=1) in texts
        and _("New _Sheet") in texts
        and not texts & _libadwaita_tab_texts(),
        f"overview speaks of sheets ({sorted(texts)})",
    )
    yield from shot(win, "09c-narrow-overview")
    page = win.tab_overview.emit("create-tab")
    check(
        len(wb.sheets) == sheets + 1 and page is win.tab_view.get_selected_page(),
        "overview: new sheet",
    )
    yield from frames(2)
    check(
        ngettext("{count} Sheet", "{count} Sheets", 2).format(count=2) in _overview_texts(switcher),
        "overview title follows the count",
    )
    overview, switcher.overview = switcher.overview, None  # broken on purpose
    with _captured_log("exqui.ui.controls.sheet_switcher") as records:
        check(not switcher.relabel_overview(), "relabelling failures are caught")
    check(
        [r.getMessage() for r in records] == ["relabelling Adw.TabOverview failed"],
        "the caught failure is logged as a warning",
    )
    switcher.overview = overview
    win.tab_overview.set_open(False)
    undo(win)
    yield from frames(2)
    win.set_default_size(1000, 640)
    yield from frames(2)
    check(win.toolbar.get_visible(), "formatting toolbar back after search")
    check(
        win.print_button.get_visible()
        and win.save_content.get_label() != ""
        and win.sheet_switcher.get_visible_child_name() == "wide",
        "wide layout restored",
    )
    check(
        not win.lookup_action("print-from-menu").get_enabled(),
        "wide layout: print not in the main menu",
    )
    wb.history.mark_saved()


@contextlib.contextmanager
def _captured_log(name):
    """Collect the records of logger `name` instead of printing them (expected warnings)."""
    logger = logging.getLogger(name)
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logger.addHandler(handler)
    propagate, logger.propagate = logger.propagate, False
    try:
        yield records
    finally:
        logger.removeHandler(handler)
        logger.propagate = propagate


def _libadwaita_tab_texts() -> set:
    """libadwaita's own "tab" texts of the overview and tab button, in the current language,
    which SheetSwitcher replaces."""
    own = ("New _Tab", "Close Tab", "No Open Tabs", "No Tabs Found", "Search Tabs", "Search tabs")
    texts = {gettext.dgettext("libadwaita", t) for t in (*own, "View Open Tabs")}
    for n in (1, 2):
        texts.add(gettext.dngettext("libadwaita", "%u Tab", "%u Tabs", n).replace("%u", str(n)))
    return texts
