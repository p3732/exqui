# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: dynamic arrays, links to other workbooks, named ranges."""

import os

from exqui.core.base.address import Range
from gi.repository import Adw, Gio, Gtk

from .util import (
    check,
    check_eq,
    direct_children,
    find_buttons_in,
    frames,
    shot,
    type_text,
    undo,
    until,
)


def spill(ctx):
    """A dynamic array formula spills into the cells below."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.selection.set(0, 26)
    type_text(grid, "=SEQUENCE(3)")
    check(sheet.value(2, 26) == 3 and sheet.cell(2, 26) is None, "formula result spills (AA1:AA3)")
    grid.select_range(Range.parse("AA2"))
    yield
    yield from shot(win, "26-spill")
    check(
        win.formula_bar.formula_entry.get_text() == "=SEQUENCE(3)"
        and win.formula_bar.formula_entry.has_css_class("dim-label")
        and not win.formula_bar.formula_entry.get_editable(),
        "spilled cell: formula shown dimmed and read-only",
    )
    type_text(grid, "x")
    check_eq(str(sheet.value(0, 26)), "#SPILL!", "typing into the spill area blocks it")
    undo(win)
    check_eq(sheet.value(1, 26), 2, "undo: the formula spills again")
    grid.select_range(Range.parse("AB1"))
    check(
        not win.formula_bar.formula_entry.has_css_class("dim-label")
        and win.formula_bar.formula_entry.get_editable(),
        "other cells: formula bar normal again",
    )
    undo(win)
    check(not sheet.spills and sheet.cell(0, 26) is None, "spilling formula undone")


def external_links(ctx):
    """Banner, update, missing files."""
    win, grid, sheet, outdir = ctx.win, ctx.grid, ctx.sheet, ctx.outdir
    from exqui.core.editing.document import Document
    from exqui.core.fileio import native as native_io
    from exqui.ui.dialog.external_links_dialog import ExternalLinksDialog

    linked = Document().workbook
    linked.set_cell(linked.sheets[0], 0, 0, "42")
    native_io.save(linked, os.path.join(outdir, "linked.exqui"))
    win._link_base = outdir
    check(not win.links_changed_banner.get_revealed(), "no links banner without links")
    grid.selection.set(0, 28)
    type_text(grid, "=[linked.exqui]Sheet1!A1*2")
    check(
        str(sheet.value(0, 28)) == "#REF!" and win.links_changed_banner.get_revealed(),
        "a new link shows the Update Links banner",
    )
    win.activate_action("win.update-links", None)
    yield from until(lambda: sheet.value(0, 28) == 84, 20)
    check(
        sheet.value(0, 28) == 84 and not win.links_changed_banner.get_revealed(),
        f"Update Links reads the linked workbook ({sheet.value(0, 28)!r})",
    )
    yield from shot(win, "27-links")

    # changed on disk: banner names it, Update Links rereads
    linked_path = os.path.join(outdir, "linked.exqui")
    check("linked.exqui" in win._link_monitors, "linked workbook is watched")
    win._link_monitors["linked.exqui"][1].emit(
        "changed", Gio.File.new_for_path(linked_path), None, Gio.FileMonitorEvent.CHANGES_DONE_HINT
    )
    yield from until(lambda: not win._pending_link_check.added, 20)
    check(not win.links_changed_banner.get_revealed(), "unchanged linked file: no banner")
    linked.set_cell(linked.sheets[0], 0, 0, "43")
    native_io.save(linked, linked_path)
    st = os.stat(linked_path)  # coarse mtimes may keep the etag
    os.utime(linked_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    win._link_monitors["linked.exqui"][1].emit(
        "changed", Gio.File.new_for_path(linked_path), None, Gio.FileMonitorEvent.CHANGES_DONE_HINT
    )
    yield from until(lambda: not win._pending_link_check.added, 20)
    title = win.links_changed_banner.get_title()
    check(
        win.links_changed_banner.get_revealed() and "linked.exqui" in title,
        f"changed linked file: banner names it ({title!r})",
    )
    yield from shot(win, "27a-link-changed")
    win.activate_action("win.update-links", None)
    yield from until(lambda: sheet.value(0, 28) == 86, 20)
    check(
        sheet.value(0, 28) == 86 and not win.links_changed_banner.get_revealed(),
        f"Update Links reads the changed file ({sheet.value(0, 28)!r})",
    )
    check("linked.exqui" not in win.links_changed_banner.get_title(), "banner title reset")
    grid.selection.set(1, 28)
    type_text(grid, "=[missing.exqui]Sheet1!A1")
    win.activate_action("win.update-links", None)
    dialog = None
    for _ in range(20):
        yield
        dialog = win.get_visible_dialog()
        if isinstance(dialog, ExternalLinksDialog):
            break
    rows = []
    if isinstance(dialog, ExternalLinksDialog):
        row = dialog.files_list.get_first_child()
        while row is not None:
            rows.append(row.get_title())
            row = row.get_next_sibling()
        yield from shot(dialog, "27b-links-dialog")
    check_eq(rows, ["missing.exqui"], "unreadable linked workbooks are listed to open")
    if isinstance(dialog, ExternalLinksDialog):
        dialog.close()
    yield
    undo(win, 5)  # update (re-read), missing link, update, update, link
    check(sheet.cell(0, 28) is None and not sheet.cells.get((1, 28)), "links undone")
    check(not win.links_changed_banner.get_revealed(), "no links left: banner hidden")


def network_links(ctx):
    """Linked workbooks on other servers aren't touched before the user agrees."""
    win, grid, sheet, outdir = ctx.win, ctx.grid, ctx.sheet, ctx.outdir
    from exqui.core.editing.document import Document
    from exqui.core.features import external
    from exqui.core.fileio import native as native_io
    from exqui.ui.dialog.external_links_dialog import NetworkLinksDialog

    for name in ("netlocal.exqui", "netremote.exqui"):
        linked = Document().workbook
        linked.set_cell(linked.sheets[0], 0, 0, "42")
        native_io.save(linked, os.path.join(outdir, name))
    win._link_base = outdir
    network_server = external.network_server
    # stands in for a Windows network path
    external.network_server = lambda path: "server" if "netremote" in path else None
    try:
        grid.selection.set(0, 28)
        type_text(grid, "=[netlocal.exqui]Sheet1!A1")
        type_text(grid, "=[netremote.exqui]Sheet1!A1")
        check_eq(list(win._link_monitors), ["netlocal.exqui"], "only the local link is watched")
        check(not any("netremote" in p for p in win._link_etags), "the server isn't contacted")

        win.activate_action("win.update-links", None)
        yield
        dialog = win.get_visible_dialog()
        check(isinstance(dialog, NetworkLinksDialog), "Update Links asks before contacting it")
        check_eq(dialog.files_list.get_first_child().get_title(), "netremote.exqui", "it is listed")
        check(dialog.files_list.get_row_at_index(1) is None, "local links aren't listed")
        yield from shot(dialog, "27c-network-links-dialog")
        dialog.close()  # skips
        yield from until(lambda: sheet.value(0, 28) == 42, 20)
        check(
            sheet.value(0, 28) == 42 and str(sheet.value(1, 28)) == "#REF!",
            "Skip reads the local link only",
        )
        check(win.links_changed_banner.get_revealed(), "skipped links keep the banner")
        check("netremote.exqui" not in win._link_monitors, "skipped links aren't watched")

        win.activate_action("win.update-links", None)
        yield
        dialog = win.get_visible_dialog()
        dialog.emit("response", "connect")
        dialog.force_close()
        yield from until(lambda: sheet.value(1, 28) == 42, 20)
        check_eq(sheet.value(1, 28), 42, "Connect reads it")
        check("netremote.exqui" in win._link_monitors, "and watches it")
        check(not win.links_changed_banner.get_revealed(), "all read: banner hidden")
        win.activate_action("win.update-links", None)
        yield
        check(win.get_visible_dialog() is None, "the server is asked about once")
        yield from until(lambda: False, 5)
    finally:
        external.network_server = network_server


def named_ranges(ctx):
    """Name box, sheet scope, Names dialog, constants, relative names, renames."""
    win, wb = ctx.win, ctx.wb
    grid, sheet = ctx.current()
    grid.select_range(Range.parse("D2:D4"))
    win.formula_bar.name_box.set_text("Totals")
    win.formula_bar.name_box.emit("activate")
    check("totals" in wb.names, "name box defines a name for the selection")
    check_eq(win.formula_bar.name_box.get_text(), "Totals", "name box shows the name")
    check_eq(
        win.formula_bar.names_button.get_icon_name(),
        "exqui-range-filled-symbolic",
        "ranges button filled for a named range",
    )
    grid.select_range(Range.parse("H1"))
    type_text(grid, "=SUM(Totals)")
    check_eq(sheet.value(0, 7), 30, "formula with name")
    grid.select_range(Range.parse("A1"))
    check_eq(
        win.formula_bar.names_button.get_icon_name(),
        "exqui-range-symbolic",
        "ranges button outlined otherwise",
    )
    win.formula_bar.name_box.set_text("totals")
    win.formula_bar.name_box.emit("activate")
    check_eq(grid.selection.range, Range.parse("D2:D4"), "name box jumps to a name")
    # Sheet!Name defines a sheet-scoped name, then jumps to it
    grid.select_range(Range.parse("B2"))
    win.formula_bar.name_box.set_text(f"'{sheet.name}'!Local")
    win.formula_bar.name_box.emit("activate")
    check(
        "local" in sheet.names and "local" not in wb.names, "name box defines a sheet-scoped name"
    )
    grid.select_range(Range.parse("A1"))
    win.formula_bar.name_box.set_text(f"{sheet.name}!Local")
    win.formula_bar.name_box.emit("activate")
    check_eq(grid.selection.range, Range.parse("B2"), "name box jumps to a sheet-scoped name")
    undo(win)
    grid.select_range(Range.parse("D2:D4"))  # below starts from D2
    from exqui.ui.dialog.name_dialog import NameDialog

    split, sidebar = win.sidebar_split, win.names_sidebar
    names_action = win.lookup_action("names")

    def rows():
        return {r.get_title(): r for r in direct_children(sidebar.names_list)}

    def open_dialog(action=None):
        """Dialog to add a name, or opened by `action`()."""
        if action is None:
            win.formula_bar.names_button.emit("clicked")
        else:
            action()
        dialog = win.get_visible_dialog()
        check(isinstance(dialog, NameDialog), "the name dialog opens")
        return dialog

    saved_names = dict(wb.names)
    wb.names.clear()
    grid.grab_focus()
    bar = win.toolbar_view
    check(
        not split.get_show_sidebar() and bar.get_bottom_bar_style() == Adw.ToolbarStyle.FLAT,
        "the names are hidden at first",
    )
    toggle = win.formula_bar.sidebar_button
    check(
        toggle.get_next_sibling() is None and toggle.get_mapped() and not toggle.get_active(),
        "the formula bar ends with a released sidebar button",
    )
    toggle.emit("clicked")
    yield from frames(2)
    check(toggle.get_active(), "the sidebar button is pressed while the sidebar is shown")
    check(
        split.get_show_sidebar()
        and names_action.get_state().get_boolean()
        and win.get_focus() is grid
        and sidebar.names_list.get_ancestor(Gtk.Stack).get_visible_child_name() == "empty",
        "the names are shown in a sidebar, without names a status page",
    )
    check_eq(
        bar.get_bottom_bar_style(),
        Adw.ToolbarStyle.RAISED_BORDER,
        "a border between the sidebar and the sheet tabs",
    )
    grid_right = grid.compute_bounds(win)[1].get_x() + grid.get_width()
    check(grid_right <= sidebar.compute_bounds(win)[1].get_x(), "the names are right of the grid")
    yield from shot(win, "07a-names-empty")
    wb.names.update(saved_names)
    win.activate_action("win.names", None)
    win.activate_action("win.names", None)
    yield
    check(bool(rows()), "the sidebar lists the names")
    dialog = open_dialog(lambda: sidebar.add_button.emit("clicked"))
    dialog.close()
    yield from frames(2)
    check(win.get_focus() is grid, "adding a name from the sidebar leaves the focus to the grid")
    dialog = open_dialog()
    check(
        dialog.ref_row.get_text() == f"={sheet.name}!$D$2:$D$4"
        and not dialog.save_button.get_sensitive(),
        f"a new name starts with the selection ({dialog.ref_row.get_text()})",
    )
    dialog.name_row.set_text("A1")
    check(not dialog.save_button.get_sensitive(), "cell-like name rejected")
    dialog.name_row.set_text("Qty")
    dialog.ref_row.set_text("$C$2:$C$4")
    check(dialog.save_button.get_sensitive(), "a valid name can be added")
    yield from frames(3)
    yield from shot(win, "07b-name-dialog")
    dialog.on_save()
    yield
    check_eq(wb.names["qty"].ref_text(), f"{sheet.name}!$C$2:$C$4", "dialog defines name")
    check("Qty" in rows() and win.get_visible_dialog() is None, "it closes, the name is listed")
    # sheet-local constant
    dialog = open_dialog()
    dialog.name_row.set_text("Rate")
    dialog.ref_row.set_text("=0" + win.locale.decimal + "5")
    dialog.scope_row.set_selected(1 + wb.sheets.index(sheet))
    check(dialog.save_button.get_sensitive(), "constants are valid definitions")
    dialog.on_save()
    yield
    check("rate" in sheet.names and "rate" not in wb.names, "name defined for the sheet only")
    # relative: the cell left of the user (active cell D2)
    dialog = open_dialog()
    dialog.name_row.set_text("Rate")
    dialog.scope_row.set_selected(1 + wb.sheets.index(sheet))
    check(not dialog.save_button.get_sensitive(), "name taken in that scope")
    dialog.scope_row.set_selected(0)
    check(dialog.save_button.get_sensitive(), "same name allowed for the workbook")
    dialog.name_row.set_text("LeftCell")
    dialog.ref_row.set_text("=C2")
    dialog.on_save()
    yield
    details = rows()["Rate"].get_subtitle()
    check(
        "→ 0" + win.locale.decimal + "5" in details and sheet.name in details,
        f"constant shown with value and scope ({details})",
    )
    kept = rows()["Rate"]
    grid.select_range(Range.parse("J1"))
    check(
        "I1" in rows()["LeftCell"].get_subtitle() and rows()["Rate"] is kept,
        "a relative name follows the active cell, other rows stay",
    )
    type_text(grid, "=Rate*LeftCell")
    grid.select_range(Range.parse("I1"))
    type_text(grid, "8")
    check_eq(sheet.value(0, 9), 4, "local constant and relative name")
    yield
    check(
        rows()["Qty"].get_activatable() and not rows()["Rate"].get_activatable(),
        "only ranges can be gone to",
    )
    rows()["Qty"].emit("activate")
    check(
        grid.selection.range == Range.parse("C2:C4")
        and win.get_focus() is grid
        and split.get_show_sidebar(),
        "a click on a name selects its range",
    )
    # rename + new value; formulas follow
    dialog = open_dialog(lambda: rows()["Rate"].emit("edit"))
    check(
        dialog.save_button.get_label() == _("_Save")
        and dialog.name_row.get_text() == "Rate"
        and dialog.scope_row.get_selected() == 1 + wb.sheets.index(sheet),
        "editing a name starts with its definition",
    )
    dialog.name_row.set_text("Factor")
    dialog.ref_row.set_text("=2")
    dialog.on_save()
    yield
    check(
        sheet.raw(0, 9) == "=Factor*LeftCell" and sheet.value(0, 9) == 16,
        f"rename rewrites formulas, new value used ({sheet.raw(0, 9)}, {sheet.value(0, 9)})",
    )
    rows()["Qty"].emit("delete")
    check("qty" not in wb.names and "Qty" not in rows(), "a name can be deleted")
    undo(win)
    check("qty" in wb.names and "Qty" in rows(), "undo lists the deleted name again")
    yield from frames(2)
    delete_button = find_buttons_in(rows()["Qty"])[-1]
    edges = [
        b.compute_bounds(sidebar)[1].get_x() + b.get_width()
        for b in (sidebar.add_button, delete_button)
    ]
    check(edges[0] == edges[1], f"the add button is aligned with those of the names ({edges})")
    yield from shot(win, "07-names")
    win.set_default_size(360, 500)
    yield from frames(4)
    left = sidebar.compute_bounds(win)[1].get_x()
    check(
        split.get_collapsed()
        and split.get_show_sidebar()
        and left >= 60
        and grid.compute_bounds(win)[1].get_width() == win.get_width(),
        f"narrow: the names lie over the sheet, part of it stays visible ({left})",
    )
    yield from shot(win, "07c-names-narrow")
    rows()["Qty"].emit("activate")
    check(not split.get_show_sidebar(), "narrow: going to a name shows the sheet")
    win.set_default_size(1000, 640)
    yield from frames(4)
    check(
        not split.get_collapsed()
        and not split.get_show_sidebar()
        and not names_action.get_state().get_boolean()
        and not toggle.get_active(),
        "getting wide does not open the names",
    )
    undo(win)  # edit
    check(sheet.raw(0, 9) == "=Rate*LeftCell" and sheet.value(0, 9) == 4, "undo edit name")
    undo(win, 5)  # I1, J1, LeftCell, Rate, Qty
    check(
        "rate" not in sheet.names
        and "leftcell" not in wb.names
        and "qty" not in wb.names
        and sheet.raw(0, 9) == "",
        "undo names",
    )
    yield
