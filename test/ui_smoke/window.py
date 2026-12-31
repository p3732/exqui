# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: window mixin contracts, dialogs, zoom, dark mode, smallest size."""

import annotationlib
import contextlib
import gc
import gettext
import logging
import os
import weakref

from exqui.core.base.address import Range
from exqui.core.editing.commands import RenameSheet, SetNotes
from exqui.core.formula.nodes import Number
from exqui.core.model.names import DefinedName
from exqui.core.model.notes import Note
from gi.repository import Adw, GLib, Gtk

from .util import (
    check,
    check_eq,
    find_buttons_in,
    first_value_check,
    frames,
    iter_children,
    shot,
    undo,
    until,
)


def mixin_contracts(ctx):
    """Window and grid provide what their mixins need."""
    win, grid = ctx.win, ctx.grid
    from exqui.ui.grid import drawings, editor, geometry, render
    from exqui.ui.window import file_watch, files, search, sidebar, workbook_links
    from exqui.ui.window import format as fmt  # not the builtin

    for host, protocol in (
        (grid, render.GridRenderHost),
        (grid, editor.GridEditHost),
        (grid, geometry.GridGeometryHost),
        (win, files.FilesHost),
        (win, file_watch.FileWatchHost),
        (win, fmt.FormatHost),
        (win, search.SearchHost),
        (win, sidebar.SidebarHost),
        (win, workbook_links.LinksHost),
        (grid, drawings.GridDrawingsHost),
    ):
        names = annotationlib.get_annotations(protocol, format=annotationlib.Format.FORWARDREF)
        missing = [name for name in names if not hasattr(host, name)]
        check(not missing, f"{type(host).__name__} provides {protocol.__name__} {missing or ''}")


def about_and_shortcuts(ctx):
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


def preferences(ctx):
    app, win, grid = ctx.app, ctx.win, ctx.grid
    check_eq(
        app.get_accels_for_action("app.preferences"), ["<Control>comma"], "Ctrl+, opens preferences"
    )
    win.document.execute(SetNotes(ctx.sheet, {(0, 0): Note("on the selected cell")}))
    other = app.new_window()
    other.present()
    win.present()
    yield from frames(2)
    menu = win.main_menu_button.get_popover()
    win.main_menu_button.popup()
    yield from frames(2)
    label = _("_Preferences").replace("_", "")
    next(
        item
        for item in iter_children(menu)
        if item.get_css_name() == "modelbutton" and item.props.text == label
    ).emit("clicked")
    yield from frames(3)
    dialog = win.get_visible_dialog()
    check(type(dialog).__name__ == "PreferencesDialog", "the main menu opens the preferences")
    rows = [row for row in iter_children(dialog) if isinstance(row, Adw.PreferencesRow)]
    check_eq(
        [(row.get_title(), row.get_active()) for row in rows],
        [(_("_Show Notes When Selecting Cells"), True)],
        "one setting: show notes when selecting cells, on by default",
    )
    yield from shot(win, "10b-preferences")
    app.activate_action("preferences", None)
    yield from frames(2)
    check_eq(win.get_dialogs().get_n_items(), 1, "Ctrl+, does not open a second dialog on top")
    for shown in (False, True):
        rows[0].activate()
        yield from frames(2)
        check(
            rows[0].get_active() == shown
            and bool(grid._active_cell_markups()) == shown
            and other.grid().show_active_note == shown,
            f"setting switched {'on' if shown else 'off'}: applied at once, also in other windows",
        )
    win.set_default_size(360, 294)
    yield from frames(4)
    bounds = rows[0].compute_bounds(win)[1]
    check(
        bounds.get_x() >= 0
        and bounds.get_x() + bounds.get_width() <= win.get_width()
        and bounds.get_y() + bounds.get_height() <= win.get_height(),
        f"preferences fit the smallest window ({win.get_width()}x{win.get_height()})",
    )
    yield from shot(win, "10c-preferences-narrow")
    dialog.close()
    yield from frames(3)
    check(win.get_focus() is grid, "closing the preferences returns the focus to the grid")
    other.close()
    yield


def closed_dialogs_freed(ctx):
    """Children's signals connect to dialog methods: a cycle through C only dispose breaks."""
    app, win = ctx.app, ctx.win
    refs = {}
    for group, action in (
        (win, "win.edit-note"),
        (win, "win.add-name"),  # a DocumentDialog
        (win, "win.validation"),
        (win, "win.sort-dialog"),
        (app, "preferences"),
        (app, "about"),  # not an Exqui class
    ):
        group.activate_action(action, None)
        yield
        dialog = win.get_visible_dialog()
        check(dialog is not None, f"{action} opens a dialog")
        if dialog is None:
            continue
        refs[type(dialog).__name__] = weakref.ref(dialog)
        dialog.close()
        del dialog
        yield
    check(win.get_visible_dialog() is None, "all dialogs closed")

    def all_freed():
        gc.collect()
        return all(ref() is None for ref in refs.values())

    yield from until(all_freed, 30)
    alive = [name for name, ref in refs.items() if ref() is not None]
    check(not alive, f"closed dialogs freed {alive or ''}")


def closed_window_freed(ctx):
    """Including its grid, toolbar and workbook."""
    app = ctx.app
    win = app.new_window()
    win.present()
    win.workbook.names["rate"] = DefinedName("Rate", Number(1.0))
    win.activate_action("win.names", None)
    yield
    row = win.names_sidebar.names_list.get_row_at_index(0)
    check(row is not None, "the window lists a name")
    refs = {
        "ExquiWindow": weakref.ref(win),
        "DefinedNameRow": weakref.ref(row),
        "GridView": weakref.ref(win.grid()),
        "Toolbar": weakref.ref(win.toolbar),
        "Workbook": weakref.ref(win.workbook),
    }
    win.close()  # pristine: closes without asking
    del win, row

    def all_freed():
        gc.collect()
        return all(ref() is None for ref in refs.values())

    yield from until(all_freed, 30)
    alive = [name for name, ref in refs.items() if ref() is not None]
    check(not alive, f"closed window freed {alive or ''}")


def sidebar_menu(ctx):
    """Heading of the sidebar: menu to switch between its contents."""
    win, grid = ctx.win, ctx.grid
    sidebar = win.sidebar
    contents = {
        "names": win.names_sidebar,
        "conditional": win.conditional_sidebar,
        "pivot-table": win.pivot_sidebar,
        "scenarios": win.scenario_sidebar,
    }

    def items():
        """(target, label) of the menu."""
        model, out = sidebar.page_button.get_menu_model(), []
        for k in range(model.get_n_items()):
            section = model.get_item_link(k, "section")
            for i in range(section.get_n_items()):
                target, label = (
                    section.get_item_attribute_value(i, name, None).get_string()
                    for name in ("target", "label")
                )
                out.append((target, label))
        return out

    grid.select_range(Range.parse("A1:B2"))
    grid.grab_focus()
    win.activate_action("win.names", None)
    yield from frames(2)
    check_eq([target for target, _label in items()], [*contents], "an item for each content")
    state = win.lookup_action("sidebar-page").get_state
    left, wrong = None, []
    for target, label in reversed(items()):
        sidebar.page_button.popup()
        yield from frames(3)
        win.activate_action("win.sidebar-page", GLib.Variant.new_string(target))
        sidebar.page_button.popdown()
        yield from frames(3)
        x = sidebar.page_button.compute_bounds(sidebar)[1].get_x()
        left = x if left is None else left
        if (
            sidebar.props.content is not contents[target]
            or sidebar.page_button.get_label() != label
            or state().get_string() != target
            or not win.lookup_action(target).get_state().get_boolean()
            or win.get_focus() is not grid
            or x != left
        ):
            wrong.append((target, sidebar.page_button.get_label(), x, win.get_focus()))
    check(
        not wrong, f"switches to it, the heading stays in place, the grid has the focus ({wrong})"
    )
    win.activate_action("win.sidebar-page", GLib.Variant.new_string("names"))
    check(
        sidebar.props.content is win.names_sidebar and win.sidebar_split.get_show_sidebar(),
        "the shown one stays when chosen again",
    )
    sidebar.page_button.popup()
    yield from frames(20)
    yield from shot(sidebar.page_button.get_popover(), "38-sidebar-menu")
    sidebar.page_button.popdown()
    yield from frames(3)
    win.activate_action("win.insert-chart", None)
    yield
    chart = items()[-1]
    check(
        chart == ("chart", _("Chart")) and state().get_string() == "chart",
        f"with a chart it has an item too ({chart})",
    )
    win.activate_action("win.sidebar-page", GLib.Variant.new_string("scenarios"))
    others = sidebar.props.content is win.scenario_sidebar
    win.activate_action("win.sidebar-page", GLib.Variant.new_string("chart"))
    check(others and sidebar.props.content is win.chart_sidebar, "switching from and to the chart")
    grid.select_drawing(None)
    check(
        len(items()) == len(contents) and sidebar.props.content is win.scenario_sidebar,
        "without a selected chart its item is gone",
    )
    win.activate_action("win.sidebar", None)
    check_eq(state().get_string(), "", "closed: none is chosen")


def used_sidebars_freed(ctx):
    """Own window: rows built in code for pivot tables, scenarios and charts, and a chart sheet's page."""
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE
    from exqui.ui.controls.pivot_sidebar import ROLES

    app = ctx.app
    win = app.new_window()
    win.present()
    yield
    data = {(0, 0): "Region", (0, 1): "Sales"}
    for r, (region, sales) in enumerate((("North", "10"), ("South", "20"), ("North", "5")), 1):
        data[(r, 0)], data[(r, 1)] = region, sales
    win.document.execute(
        SetCells(win.grid().sheet, {p: (v, DEFAULT_STYLE) for p, v in data.items()})
    )
    win.grid().select_range(Range.parse("A1:B4"))
    refs = {}
    win.activate_action("win.pivot-table", None)
    win.pivot_sidebar.field_entries.get_item(0).role_index = ROLES.index("filter")
    check(win.pivot_sidebar._filter_rows, "a filter field gets its switches")
    win.activate_action("win.scenarios", None)
    yield
    rows = win.scenario_sidebar._value_rows
    check(len(rows) == 8, "the selected cells get value rows")
    refs["value row"] = weakref.ref(rows[(0, 0)])
    win.grid().select_range(Range.parse("A1"))
    win.activate_action("win.names", None)
    del rows
    yield

    def freed(names):
        gc.collect()
        return all(refs[n]() is None for n in names)

    yield from until(lambda: freed(["value row"]), 30)
    check(refs["value row"]() is None, "rows of other cells freed")

    win.activate_action("win.insert-chart", None)
    yield
    win.activate_action("win.chart-to-sheet", None)
    yield
    page = win._pages.get(win.current_sheet())
    view = page.get_child() if page is not None else None
    check(view is not None and win.grid() is None, "a chart sheet is shown")
    win.activate_action("win.edit-chart", None)
    yield
    check(len(win.chart_sidebar.rows) == 1, "with its settings")
    refs["ChartSeriesRow"] = weakref.ref(win.chart_sidebar.rows[0])
    refs["ChartSheetView"] = weakref.ref(view)
    refs["ExquiWindow"] = weakref.ref(win)
    del page, view
    win.destroy()  # changed: close() would ask to save
    del win
    rest = ["ChartSheetView", "ChartSeriesRow", "ExquiWindow"]
    yield from until(lambda: freed(rest), 30)
    alive = [n for n in rest if refs[n]() is not None]
    check(not alive, f"a window with a chart sheet freed {alive or ''}")


def removed_pages_freed(ctx):
    """Window stays open: pages of a deleted sheet and of a chart sheet moved back."""
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE

    app = ctx.app
    win = app.new_window()
    win.present()
    yield
    first = win.current_sheet()
    win.activate_action("win.add-sheet", None)
    yield
    sheet = win.current_sheet()
    check(sheet is not first and win.grid() is not None, "a sheet added")
    refs = {
        "SheetView": weakref.ref(win._pages[sheet].get_child()),
        "GridView": weakref.ref(win.grid()),
    }
    win._delete_sheet(sheet)
    yield

    def freed(names):
        gc.collect()
        return all(refs[n]() is None for n in names)

    names = ["SheetView", "GridView"]
    yield from until(lambda: freed(names), 30)
    alive = [n for n in names if refs[n]() is not None]
    check(not alive, f"a deleted sheet's page freed {alive or ''}")

    data = {(0, 0): "Name", (0, 1): "Value", (1, 0): "a", (1, 1): "1", (2, 0): "b", (2, 1): "2"}
    win.document.execute(SetCells(first, {p: (v, DEFAULT_STYLE) for p, v in data.items()}))
    win.grid().select_range(Range.parse("A1:B3"))
    win.activate_action("win.insert-chart", None)
    yield
    win.activate_action("win.chart-to-sheet", None)
    yield
    chart_sheet = win.current_sheet()
    refs["ChartSheetView"] = weakref.ref(win._pages[chart_sheet].get_child())
    win.activate_action("win.chart-to-worksheet", GLib.Variant.new_string(first.name))
    yield
    check(chart_sheet not in win.workbook.sheets, "the chart moved back onto the worksheet")
    del chart_sheet
    yield from until(lambda: freed(["ChartSheetView"]), 30)
    check(refs["ChartSheetView"]() is None, "a chart sheet's page freed once it is gone")
    win.destroy()  # changed: close() would ask to save
    del win
    yield


def printer_freed(ctx):
    """After a PDF export, incl. the print operation (its handlers point back: a cycle
    Python's GC must see)."""
    win, outdir = ctx.win, ctx.outdir
    printer = win._printer()
    check(printer is not None, "the sheet has a printer")
    if printer is None:
        return
    pdf = os.path.join(outdir, "printer-freed.pdf")
    printer.run(win, pdf_path=pdf)
    refs = {"SheetPrinter": weakref.ref(printer), "PrintOperation": weakref.ref(printer.op)}
    del printer
    yield

    def freed():
        gc.collect()
        return all(ref() is None for ref in refs.values())

    yield from until(freed, 30)
    alive = [name for name, ref in refs.items() if ref() is not None]
    check(not alive, f"printer freed after an export {alive or ''}")


def other_dialogs_freed(ctx):
    """Dialogs no other step opens, built directly on an own window (opening path doesn't
    affect lifetime)."""
    from collections import Counter
    from types import SimpleNamespace

    from exqui.core.editing import table_ops
    from exqui.core.model.validation_rule import ValidationRule
    from exqui.ui.dialog.alt_text_dialog import AltTextDialog
    from exqui.ui.dialog.crop_dialog import CropDialog
    from exqui.ui.dialog.custom_format_dialog import CustomFormatDialog
    from exqui.ui.dialog.dialogs import (
        CsvSaveDialog,
        FileChangedDialog,
        ImportReportDialog,
        ReloadDialog,
        RenameDialog,
        SaveChangesDialog,
    )
    from exqui.ui.dialog.external_links_dialog import ExternalLinksDialog, NetworkLinksDialog
    from exqui.ui.dialog.link_dialog import LinkDialog
    from exqui.ui.dialog.picture_border_dialog import PictureBorderDialog
    from exqui.ui.dialog.protect_dialog import ProtectDialog, UnprotectDialog
    from exqui.ui.dialog.table_dialog import TableDialog, TableOptionsDialog
    from exqui.ui.dialog.text_import_dialog import TextImportDialog
    from exqui.ui.dialog.validation_alert import ValidationAlert

    app = ctx.app
    win = app.new_window()
    win.present()
    yield
    sheet, grid = win.current_sheet(), win.grid()
    for r, (item, qty) in enumerate((("Item", "Qty"), ("a", "1"), ("b", "2"))):
        grid.set_cell_text(r, 0, item)
        grid.set_cell_text(r, 1, qty)
    rng = Range.parse("A1:B3")
    win.document.execute(table_ops.create_table(win.workbook, sheet, rng, True)[0])
    table = table_ops.tables.table_at(sheet, 0, 0)
    check(table is not None, "a table for its options dialog")
    rule = ValidationRule((Range.parse("C1"),), severity="warning")
    builds = (
        lambda: ProtectDialog(win, sheet),
        lambda: TableOptionsDialog(win, table),
        lambda: ValidationAlert(rule),
        lambda: UnprotectDialog("Sheet"),
        lambda: LinkDialog(win),
        lambda: TableDialog(win),
        lambda: CustomFormatDialog("General", win.locale),
        lambda: TextImportDialog("a.csv", b"a;b\n1;2\n", "utf-8", [";", ","]),
        lambda: CropDialog((0.0, 0.0, 0.0, 0.0)),
        lambda: PictureBorderDialog(None),
        lambda: AltTextDialog(""),
        lambda: ImportReportDialog("a.xlsx", SimpleNamespace(skipped=Counter({"Macros": 1}))),
        lambda: ExternalLinksDialog([("b.xlsx", "/nowhere/b.xlsx")]),
        lambda: NetworkLinksDialog([("b.xlsx", r"\\server\share\b.xlsx")]),
        lambda: RenameDialog("Sheet1"),
        lambda: SaveChangesDialog(),
        lambda: CsvSaveDialog("a.csv", ["Formatting"]),
        lambda: FileChangedDialog("a.exqui"),
        lambda: ReloadDialog("a.exqui"),
    )
    refs = {}
    for build in builds:
        dialog = build()
        dialog.present(win)
        yield
        refs[type(dialog).__name__] = weakref.ref(dialog)
        if isinstance(dialog, Adw.AlertDialog):
            dialog.force_close()  # Escape without close response keeps it open
        else:
            dialog.close()
        del dialog
        yield
    check(win.get_visible_dialog() is None, "all dialogs closed")

    def freed():
        gc.collect()
        return all(ref() is None for ref in refs.values())

    yield from until(freed, 30)
    alive = [name for name, ref in refs.items() if ref() is not None]
    check(not alive, f"{len(refs)} other closed dialogs freed {alive or ''}")
    table = None
    win.destroy()  # changed: close() would ask to save
    win = None
    yield


def pane_focus(ctx):
    """F6 / Shift+F6 cycle sheet, sheet tabs, toolbar and formula bar."""
    win, grid = ctx.win, ctx.grid
    app = win.get_application()
    check_eq(app.get_accels_for_action("win.next-pane"), ["F6"], "F6 is win.next-pane")
    check_eq(
        app.get_accels_for_action("win.previous-pane"), ["<Shift>F6"], "Shift+F6 previous pane"
    )

    def pane():
        focus = win.get_focus()
        for name in ("tab_view", "sidebar", "sheet_switcher", "toolbar", "formula_bar"):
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
    win.activate_action("win.names", None)
    grid.grab_focus()
    yield from frames(2)
    win.activate_action("win.next-pane", None)
    yield
    check_eq(pane(), "sidebar", "F6 includes the sidebar while it is shown")
    win.activate_action("win.names", None)
    grid.grab_focus()
    win.activate_action("win.previous-pane", None)
    yield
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


def toasts_replace(ctx):
    """A new message toast dismisses the last one instead of queueing behind it."""
    win = ctx.win
    dismissed = []
    win.toast("first")
    first = win._last_toast
    first.connect("dismissed", lambda _t: dismissed.append(1))
    win.toast("second")
    yield
    check(dismissed and win._last_toast is not first, "second toast replaces the first")
    win._last_toast.dismiss()
    yield
    check(win._last_toast is None, "dismissed toast is forgotten")


def toast_undo(ctx):
    """Undo button of toasts."""
    from exqui.core.editing.commands import SetScenarios
    from exqui.core.model.scenario import Scenario

    win, wb, sheet = ctx.win, ctx.wb, ctx.sheet

    def toast_button():
        buttons = find_buttons_in(win.toast_overlay)
        return next((b for b in buttons if b.get_label() == _("Undo")), None)

    win.toast("no button")
    yield from frames(2)
    check(toast_button() is None, "a plain toast has no undo button")
    win.activate_action("win.add-sheet", None)
    added = win.current_sheet()
    win._delete_sheet(added)
    yield from frames(3)
    button = toast_button()
    check(added not in wb.sheets and button is not None, "deleted sheet: toast with undo button")
    yield from shot(win, "36-toast-undo")
    button.grab_focus()
    button.emit("clicked")
    yield from frames(3)
    check(
        added in wb.sheets and win._last_toast is None and win.get_focus() is win.grid(),
        "its button brings the sheet back and leaves the focus to the grid",
    )
    win.select_sheet(sheet)
    yield
    win.document.execute(SetScenarios(sheet, [Scenario("Best", (((1, 1), "5"),))]))
    win.activate_action("win.scenarios", None)
    yield from frames(3)
    win.scenario_sidebar.scenario_list.get_row_at_index(0).emit("delete")
    yield from frames(3)
    button = toast_button()
    check(not sheet.scenarios and button is not None, "deleted scenario: toast with undo button")
    yield from shot(win, "36b-toast-undo-sidebar")
    button.emit("clicked")
    yield from frames(3)
    check(
        len(sheet.scenarios) == 1
        and win.sidebar_split.get_show_sidebar()
        and win.scenario_sidebar.list_group.get_visible(),
        "its button brings the scenario back, also in the sidebar",
    )


def outdated_toasts(ctx):
    """Toasts about undoing go away as soon as that would undo another change."""
    from exqui.core.editing.document import Document

    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.set_cell_text(9, 8, "1")
    yield
    win.toast("plain")
    grid.set_cell_text(9, 9, "1")
    undo(win, 2)
    check(win._last_toast is not None, "a toast about no change stays")
    grid.select_range(Range.parse("H1:H2"))
    win.formula_bar.name_box.set_text("Marker")
    win.formula_bar.name_box.emit("activate")
    defined = "Marker" in win._last_toast.get_title()
    yield
    grid.set_cell_text(9, 9, "1")
    stays = win._last_toast is not None
    undo(win)
    check(
        defined and stays and win._last_toast is not None, "one about a change stays after others"
    )
    undo(win)
    check(win._last_toast is None, "and goes away when its change is undone")

    def merge():
        grid.select_range(Range.parse("A1:B2"))
        win.activate_action("win.merge", None)
        return win._last_toast is not None and bool(sheet.merges)

    merged = merge()
    grid.set_cell_text(9, 9, "2")
    check(merged and win._last_toast is None, "another change dismisses a toast about undoing")
    undo(win, 2)
    merged = merge()
    undo(win)
    check(merged and win._last_toast is None and not sheet.merges, "and so does undoing it")
    merged = merge()
    grid.select_range(Range.parse("D2"))
    win.activate_action("win.more-decimals", None)
    check(merged and win._last_toast is None, "and a change that is not an undo step yet")
    undo(win, 2)
    merged = merge()
    win.toast("plain")
    grid.set_cell_text(9, 9, "3")
    check(merged and win._last_toast is not None, "the next toast is independent of it")
    undo(win, 2)
    merged = merge()
    win.set_document(Document(), None)
    check(merged and win._last_toast is None, "another workbook dismisses it as well")
    yield


def preview_dropped(ctx):
    """Another user edits a cell while its font size is being changed."""
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import InsertLines, SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE

    win, doc, sheet = ctx.win, ctx.doc, ctx.sheet
    spin = win.toolbar.font.font_size
    ctx.grid.select_range(Range.parse("B2"))
    yield
    spin.set_value(24)
    doc.apply_remote(SetCells(sheet, {(5, 5): ("elsewhere", DEFAULT_STYLE)}))
    check(
        win._last_toast is None and sheet.style(1, 1).font_size == 24,
        "another user's edit elsewhere leaves the font size, no toast",
    )
    doc.apply_remote(SetCells(sheet, {(1, 1): ("9", DEFAULT_STYLE.with_(font_size=40))}))
    check(
        sheet.raw(1, 1) == "9" and spin.get_value() == 40 and not doc.history.can_undo,
        "another user's edit of the cell replaces the font size, nothing to undo",
    )
    title = GLib.markup_escape_text(_("Change dropped because of another user's edit"))
    check(
        win._last_toast is not None and win._last_toast.get_title() == title,
        "a toast tells that the change was dropped",
    )
    yield from frames(3)
    yield from shot(win, "31-preview-dropped")
    grid, pop = ctx.grid, ctx.grid.filter_popover
    win.activate_action("win.filter", None)
    yield
    grid._open_filter(0, 0)
    yield
    first_value_check(pop).set_active(False)
    filtered = set(sheet.rows.filtered)
    doc.apply_remote(InsertLines(sheet, Axis.ROW, 0, 1))
    check(
        filtered and not sheet.rows.filtered and not pop.get_visible(),
        "a dropped filter closes its popover",
    )


def zoom(ctx):
    """Menu levels, zoom steps."""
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
    win = ctx.win
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    yield from frames(2)
    yield from shot(win, "04-dark")
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)


def _overview_texts(switcher) -> set:
    """Visible texts of the overview's own widgets, not window content."""
    texts = set()
    for w in switcher.overview_internals():
        for getter in ("get_label", "get_title", "get_placeholder_text", "get_tooltip_text"):
            if w.get_mapped() and hasattr(w, getter):
                value = getattr(w, getter)()
                if isinstance(value, str) and value:
                    texts.add(value)
    return texts


def narrow_window(ctx):
    """HIG minimum size (360x294), standard scale."""
    win, wb = ctx.win, ctx.wb
    Gtk.Settings.get_default().props.gtk_xft_dpi = 96 * 1024
    bottom_bar = win.sheet_switcher.get_parent()
    yield from frames(2)
    wide_height = bottom_bar.get_height()
    win.window_title.set_subtitle("~/a/folder/whose/path/is/wider/than/the/whole/window")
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
    check(
        win.selection_indicator.get_mapped() and not win.formula_bar.name_group.get_mapped(),
        "narrow + search shows the search status instead of the name box",
    )
    check(not win.formula_bar.sidebar_button.get_mapped(), "narrow + search: no sidebar button")
    win.set_search(False)
    yield
    check(win.formula_bar.sidebar_button.get_mapped(), "narrow: sidebar button without search")
    check(
        win.lookup_action("print-from-menu").get_enabled(), "narrow layout: print in the main menu"
    )
    check(
        not win.print_button.get_visible() and win.save_content.get_label() == "",
        "narrow layout: icon-only header buttons",
    )
    toolbar = win.toolbar
    scroller = toolbar.text_group.get_ancestor(Gtk.ScrolledWindow)
    adjustment = scroller.get_hadjustment()
    wheel = next(
        c
        for c in scroller.observe_controllers()
        if isinstance(c, Gtk.EventControllerScroll)
        and c.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
        and c.get_flags() == Gtk.EventControllerScrollFlags.VERTICAL
    )
    handled = wheel.emit("scroll", 0, 1)
    scrolled = adjustment.get_value()
    wheel.emit("scroll", 0, -1)
    check(
        handled and scrolled > 0 and adjustment.get_value() == 0,
        f"mouse wheel scrolls the overflowing toolbar ({scrolled:.0f} px)",
    )
    adjustment.set_value(adjustment.get_upper())
    yield from frames(2)
    undo_button = next(b for b in find_buttons_in(toolbar) if b.get_action_name() == "win.undo")
    check(
        adjustment.get_value() > 0
        and 0
        <= undo_button.compute_bounds(toolbar)[1].get_x()
        < scroller.compute_bounds(toolbar)[1].get_x(),
        "undo stays in front of the scrolled sections",
    )
    area = scroller.compute_bounds(win)[1]
    last = toolbar.insert_group.compute_bounds(win)[1]
    check_eq(
        (area.get_x() + area.get_width(), last.get_x() + last.get_width()),
        (win.get_width(), win.get_width() - 6),
        "toolbar scrolls up to the window edge, with a margin only after the last section",
    )
    yield from shot(win, "09d-narrow-scrolled")
    adjustment.set_value(0)
    name_group = win.formula_bar.name_group
    check(
        name_group.get_parent() is win.name_box_slot
        and name_group.get_mapped()
        and not win.selection_slot.get_visible(),
        "narrow layout: name box instead of the selection indicator",
    )
    check(
        win.sheet_switcher.get_visible_child_name() == "narrow",
        "narrow layout: sheet name + tab button instead of the tab bar",
    )
    check_eq(bottom_bar.get_height(), wide_height, "narrow layout: bottom bar keeps its height")
    check_eq(
        win.sheet_switcher.sheet_label.get_text(),
        wb.sheets[0].name,
        "narrow layout: sheet name shown",
    )
    win.document.execute(RenameSheet(wb.sheets[0], "A rather long sheet name for a narrow window"))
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
    # tab button opens the overview; its new-tab button adds a sheet
    sheets = len(wb.sheets)
    win.sheet_switcher.tab_button.activate()
    yield from until(lambda: win.tab_overview.get_open(), 50)
    yield from frames(3)
    check(win.tab_overview.get_open(), "tab button opens the sheet overview")
    # SheetSwitcher HACK replaces libadwaita's "tab" texts; failure here: libadwaita
    # internals changed (app keeps working)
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

    def broken():
        raise RuntimeError("broken on purpose")

    switcher.overview_internals = broken
    with _captured_log("exqui.ui.controls.sheet_switcher") as records:
        check(not switcher.relabel_overview(), "relabeling failures are caught")
    check(
        [r.getMessage() for r in records] == ["relabeling Adw.TabOverview failed"],
        "the caught failure is logged as a warning",
    )
    del switcher.overview_internals
    win.tab_overview.set_open(False)
    undo(win)
    yield from frames(2)
    win.set_default_size(1000, 640)
    yield from frames(2)
    check(win.toolbar.get_visible(), "formatting toolbar back after search")
    check(
        win.print_button.get_visible()
        and win.save_content.get_label() != ""
        and win.sheet_switcher.get_visible_child_name() == "wide"
        and win.formula_bar.get_first_child() is name_group
        and win.selection_slot.get_visible()
        and not win.name_box_slot.get_visible(),
        "wide layout restored",
    )
    check(
        not win.lookup_action("print-from-menu").get_enabled(),
        "wide layout: print not in the main menu",
    )
    win.document.history.mark_saved()


@contextlib.contextmanager
def _captured_log(name):
    """Collect logger records instead of printing them (expected warnings)."""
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
    """libadwaita's "tab" texts (overview, tab button) in the current language."""
    own = ("New _Tab", "Close Tab", "No Open Tabs", "No Tabs Found", "Search Tabs", "Search tabs")
    texts = {gettext.dgettext("libadwaita", t) for t in (*own, "View Open Tabs")}
    for n in (1, 2):
        texts.add(gettext.dngettext("libadwaita", "%u Tab", "%u Tabs", n).replace("%u", str(n)))
    return texts
