# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: scenarios, pivot tables, validation, tables, sort and filter."""

from exqui.core.base.address import MAX_COLS, MAX_ROWS, Range
from exqui.core.features import filters
from exqui.core.model.filter_state import CONDITIONS
from gi.repository import Adw, Gdk, GLib, Gtk

from .util import (
    FakeGesture,
    check,
    check_eq,
    choose_condition,
    context_labels,
    direct_children,
    find_buttons_in,
    first_value_check,
    frames,
    iter_controllers,
    key,
    put,
    shot,
    type_text,
    undo,
    undo_mark,
    undo_to,
    until,
)


def scenarios(ctx):
    """Add one for Z1:Z2, show it, summary sheet; all undone."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetCells as _SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE as _STYLE

    sheets_before = len(wb.sheets)
    win.document.execute(
        _SetCells(
            sheet, {(0, 25): ("10", _STYLE), (1, 25): ("3", _STYLE), (2, 25): ("=Z1*Z2", _STYLE)}
        )
    )
    grid.select_range(Range.parse("Z1:Z2"))
    win.activate_action("win.scenarios", None)
    yield
    sidebar = win.scenario_sidebar
    rows = sidebar._value_rows
    check(
        win.sidebar.props.content is sidebar
        and not sidebar.list_group.get_visible()
        and list(rows) == [(0, 25), (1, 25)]
        and [r.get_text() for r in rows.values()] == ["10", "3"],
        "scenario sidebar: the selection's cells with their current values",
    )
    sidebar.name_row.set_text("Best")
    rows[(0, 25)].set_text("12")
    check(sidebar.save_button.get_sensitive(), "a named scenario with constants can be added")
    sidebar.on_save()
    check(
        len(sheet.scenarios) == 1
        and sheet.scenarios[0].cells == (((0, 25), "12"), ((1, 25), "3"))
        and sidebar.list_group.get_visible(),
        f"scenario added ({sheet.scenarios})",
    )
    sidebar.scenario_list.get_row_at_index(0).emit("show-scenario")
    check_eq(sheet.value(2, 25), 36, "Show writes the scenario's values")
    undo(win)
    check_eq(sheet.value(2, 25), 30, "showing a scenario is undoable")
    sidebar.result_row.set_text("Z3")
    check(sidebar.summary_button.get_sensitive(), "summary needs result cells")
    yield from shot(win, "07c-scenarios")
    sidebar.on_summary()
    yield
    report = wb.sheets[wb.sheets.index(sheet) + 1]
    check(
        report.name.startswith("Scenario Summary")
        and win.current_sheet() is report
        and [report.value(6, c) for c in (1, 2, 3)] == ["Z3", 30, 36],
        f"summary sheet compares the result cells ({[report.value(6, c) for c in range(4)]})",
    )
    undo(win, 3)  # summary, scenario, cells
    yield
    check(
        len(wb.sheets) == sheets_before and sheet.scenarios == [] and not sheet.cells.get((0, 25)),
        "scenario steps undone",
    )
    win.select_sheet(sheet)
    yield


def scenario_sidebar(ctx):
    """Following the selection, typed inputs, editing, undo, protection."""
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import InsertLines, SetSheetAttr
    from exqui.core.model.protection import SheetProtection

    win, grid, sheet, loc = ctx.win, ctx.grid, ctx.sheet, ctx.loc
    sidebar = win.scenario_sidebar

    def cells():
        return sidebar.cells_row.get_text(), [r.get_text() for r in sidebar._value_rows.values()]

    grid.select_range(Range.parse("C2"))
    grid.grab_focus()
    win.activate_action("win.names", None)
    yield from frames(2)
    width = win.sidebar.get_width()
    win.activate_action("win.scenarios", None)
    yield from frames(2)
    check(win.sidebar.get_width() == width, f"as wide as other pages ({width})")
    check(cells() == ("C2", ["4"]) and win.get_focus() is grid, f"for the active cell ({cells()})")
    sidebar.name_row.set_text("High")
    grid.select_range(Range.parse("C2:C4"))
    check_eq(cells(), ("C2:C4", ["4", "12", "7"]), "the cells follow the selection, the name stays")
    grid.set_cell_text(1, 2, "5")
    check_eq(cells()[1], ["5", "12", "7"], "and so do their values")
    grid.select_range(Range.parse("A1:Z99"))
    check_eq(cells()[0], "C2:C4", "too many cells keep the last ones")
    sidebar._value_rows[(1, 2)].set_text("50")
    grid.select_range(Range.parse("B2"))
    check(
        cells() == ("C2:C4", ["50", "12", "7"]) and sidebar.cancel_button.get_visible(),
        "typed values stay with their cells",
    )
    sidebar.cells_row.set_text("C2, B3")
    check_eq(cells()[1], ["50", f"0{loc.decimal}25"], "typed cells keep the typed values")
    sidebar.save_button.emit("clicked")
    scenario = sheet.scenarios[0]
    check(
        scenario.name == "High"
        and scenario.cells == (((1, 2), "50"), ((2, 1), "0.25"))
        and cells() == ("B2", [f"1{loc.decimal}5"])
        and sidebar.name_row.get_text() == "",
        f"added, the inputs are for the selection again ({scenario})",
    )
    row = sidebar.scenario_list.get_row_at_index(0)
    row.emit("show-scenario")
    title = GLib.markup_escape_text(_("Showing scenario “{name}”").format(name="High"))
    check(
        sheet.value(1, 2) == 50 and win._last_toast.get_title() == title,
        "show: its values in the sheet, with a message",
    )
    undo(win)
    yield
    row.emit("edit")
    check(
        cells() == ("C2, B3", ["50", f"0{loc.decimal}25"])
        and win.get_focus().is_ancestor(sidebar.name_row)
        and sidebar.save_button.get_label() == _("_Save"),
        "edit: loads the scenario and goes to its name",
    )
    sidebar.comment_row.set_text("best case")
    grid.select_range(Range.parse("A1"))
    check(cells()[0] == "C2, B3", "an edited scenario keeps its cells")
    sidebar.save_button.emit("clicked")
    check(
        len(sheet.scenarios) == 1 and sheet.scenarios[0].comment == "best case",
        "saving replaces it",
    )
    sidebar.edit(sheet.scenarios[0])
    undo(win)
    check(
        sidebar.editing is None and sidebar.name_row.get_text() == "",
        "undo ends editing a changed scenario",
    )
    sidebar.edit(sheet.scenarios[0])
    win.document.execute(InsertLines(sheet, Axis.ROW, 9, 1))
    check(sidebar.editing is sheet.scenarios[0], "other changes do not")
    win.activate_action("win.add-sheet", None)
    yield
    check(
        sidebar.editing is None and not sidebar.list_group.get_visible(),
        "another sheet has its own scenarios",
    )
    sidebar._value_rows[(0, 0)].set_text("typed")
    win.select_sheet(sheet)
    yield
    check(
        cells() == ("A1", ["Item"]) and not sidebar.cancel_button.get_visible(),
        f"typed values are dropped on another sheet ({cells()})",
    )
    win.document.execute(SetSheetAttr(sheet, "protection", SheetProtection()))
    row = sidebar.scenario_list.get_row_at_index(0)
    buttons = [b.is_sensitive() for b in find_buttons_in(row)]
    check(
        not sidebar.edit_group.is_sensitive() and buttons == [True, False, False],
        f"protected sheet: scenarios are only shown ({buttons})",
    )
    undo(win)
    sidebar.scenario_list.get_row_at_index(0).emit("delete")
    check(not sheet.scenarios and not sidebar.list_group.get_visible(), "deleted")
    undo(win)
    sidebar.name_row.set_text("Unsaved")
    win.activate_action("win.scenarios", None)
    closed = not win.sidebar_split.get_show_sidebar()
    win.activate_action("win.scenarios", None)
    check(closed and sidebar.name_row.get_text() == "", "closing drops the inputs")
    win.set_default_size(360, 500)
    yield from frames(4)
    x = win.sidebar.compute_bounds(win)[1].get_x()
    check(x >= 60, f"narrow: fits into the sidebar ({x})")
    yield from shot(win, "07g-scenarios-narrow")
    sidebar.summary_button.emit("clicked")
    yield from frames(2)
    check(
        win.current_sheet() is not sheet and not win.sidebar_split.get_show_sidebar(),
        "narrow: the sidebar makes room for the summary",
    )


def pivot_tables(ctx):
    """Create from the selection, output protected, throttled refresh."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetCells as _SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE as _STYLE

    sheets_before = len(wb.sheets)
    from exqui.core.editing import pivot_refresh

    data = {
        (0, 26): "Region",
        (0, 27): "Sales",
        (1, 26): "North",
        (1, 27): "10",
        (2, 26): "South",
        (2, 27): "20",
        (3, 26): "North",
        (3, 27): "5",
    }
    win.document.execute(_SetCells(sheet, {p: (v, _STYLE) for p, v in data.items()}))
    grid.select_range(Range.parse("AA1:AB4"))
    win.activate_action("win.pivot-table", None)
    yield
    sidebar = win.pivot_sidebar
    check(
        win.sidebar.props.content is sidebar
        and sidebar.source_row.get_text() == "AA1:AB4"
        and [f.role for f in sidebar._fields] == ["rows", "values"]
        and sidebar.apply_button.get_sensitive(),
        "pivot sidebar proposes rows of the text column and the sum of the number column",
    )
    yield from shot(win, "07d-pivot-sidebar")
    sidebar.apply_button.emit("clicked")
    yield
    pivot_sheet = win.current_sheet()
    pgrid = win.grid()
    check(
        pivot_sheet is not sheet
        and pivot_sheet.pivots
        and [[pivot_sheet.value(r, c) for c in (0, 1)] for r in range(4)]
        == [["Region", "Sum of Sales"], ["North", 15], ["South", 20], ["Grand Total", 35]],
        "the pivot table appears on a new sheet",
    )
    check(
        sidebar.editing is pivot_sheet.pivots[0]
        and sidebar.data_group.get_title() == _("Edit Pivot Table")
        and sidebar.delete_button.get_visible()
        and not sidebar.apply_button.get_sensitive(),
        "the sidebar then shows its settings",
    )
    yield from shot(win, "07e-pivot-settings")
    pgrid.select_range(Range.parse("B2"))
    type_text(pgrid, "99")
    check_eq(pivot_sheet.value(1, 1), 15, "pivot output cannot be typed over")
    pivot_refresh.MIN_INTERVAL = 0.3  # faster
    win.document.execute(_SetCells(sheet, {(1, 27): ("100", _STYLE)}))
    check(
        pivot_sheet.value(1, 1) == 15 and win._pivot_refresher._source.added,
        "a data change right after a refresh waits for the minimum interval",
    )
    yield from until(lambda: pivot_sheet.value(1, 1) == 105, 200)
    check_eq(pivot_sheet.value(1, 1), 105, "the pivot table follows its data by itself")
    check(not win._pivot_refresher._source.added, "no refresh pending without changes")
    pivot_refresh.MIN_INTERVAL = 5.0
    win.activate_action("win.pivot-table", None)
    check(not win.sidebar_split.get_show_sidebar(), "the same action closes the sidebar")
    undo(win, 3)  # data change, pivot, data
    yield
    check(len(wb.sheets) == sheets_before and not sheet.cells.get((0, 26)), "pivot steps undone")
    win.select_sheet(sheet)
    yield


def pivot_sidebar(ctx):
    """Following the selection, changed inputs, undo, deletion."""
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE
    from exqui.ui.controls.pivot_sidebar import ROLES

    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    sidebar = win.pivot_sidebar
    data = {(0, 26): "Region", (0, 27): "Kind", (0, 28): "Sales"}
    for r, row in enumerate((("North", "a", "10"), ("South", "b", "20"), ("North", "b", "5")), 1):
        data |= {(r, 26 + c): text for c, text in enumerate(row)}
    win.document.execute(SetCells(sheet, {p: (v, DEFAULT_STYLE) for p, v in data.items()}))

    def source():
        return sidebar.source_row.get_text()

    grid.select_range(Range.parse("B2"))
    grid.grab_focus()
    win.activate_action("win.pivot-table", None)
    check(source() == "A1:D5" and win.get_focus() is grid, "data around the active cell")
    grid.select_range(Range.parse("AB3"))
    waits = source() == "A1:D5"
    yield from until(lambda: source() != "A1:D5", 60)
    check(waits and source() == "AA1:AC4", f"other data after a short wait ({source()})")
    grid.select_range(Range.parse("AZ90"))
    yield from until(lambda: not sidebar._selection_timer.added, 60)
    check(source() == "AA1:AC4", "an empty cell keeps the source")
    sidebar._fields[1].role_index = ROLES.index("filter")
    switches = sidebar._filter_rows["Kind"][1]
    switches["a"].set_active(False)
    grid.select_range(Range.parse("B2"))
    yield from until(lambda: not sidebar._selection_timer.added, 60)
    check(
        source() == "AA1:AC4"
        and sidebar.cancel_button.get_visible()
        and not sidebar._filter_rows["Kind"][1]["a"].get_active(),
        "changed inputs stay when the selection changes",
    )
    win.document.execute(
        SetCells(sheet, {(4, 26): ("East", DEFAULT_STYLE), (4, 27): ("c", DEFAULT_STYLE)})
    )
    sidebar.source_row.set_text("AA1:AC5")
    shown = {i: row.get_active() for i, row in sidebar._filter_rows["Kind"][1].items()}
    check_eq(shown, {"a": False, "b": True, "c": False}, "a larger source keeps the filter")
    sidebar.source_row.set_text("AA1:")
    check(
        sidebar.source_row.has_css_class("error")
        and not sidebar.apply_button.get_sensitive()
        and len(sidebar._fields) == 3,
        "an incomplete range is marked, the fields stay",
    )
    sidebar.cancel_button.emit("clicked")
    check(
        source() == "A1:D5" and not sidebar.cancel_button.get_visible(),
        "canceling goes back to the selected data",
    )
    grid.select_range(Range.parse("AA1:AC4"))
    yield from until(lambda: source() == "AA1:AC4", 60)
    sidebar.new_sheet_row.set_active(False)
    sidebar.location_row.set_text("AF1")
    sidebar.apply_button.emit("clicked")
    yield
    check(
        [sheet.value(1, 31), sheet.value(1, 32)] == ["North", 15]
        and grid.selection.active == (0, 31)
        and sidebar.editing is sheet.pivots[0],
        "inserted on this sheet and selected",
    )
    sidebar._fields[2].function_index = 1  # count
    win.activate_action("win.add-sheet", None)
    yield
    check(
        sidebar.editing is sheet.pivots[0] and sidebar._fields[2].function == "count",
        "unsaved changes stay on another sheet",
    )
    sidebar.apply_button.emit("clicked")
    yield
    check(
        win.current_sheet() is sheet
        and sheet.value(1, 32) == 2
        and not sidebar.cancel_button.get_visible(),
        f"saving them shows the pivot table ({sheet.value(1, 32)})",
    )
    sidebar.name_row.set_text("Other")
    undo(win)
    yield
    check(
        sidebar.name_row.get_text() == sheet.pivots[0].name
        and sidebar._fields[2].function == "sum"
        and not sidebar.cancel_button.get_visible(),
        "undo shows the settings from before",
    )
    sidebar.delete_button.emit("clicked")
    yield
    check(
        not sheet.pivots and sidebar.editing is None and sheet.value(1, 31) is None,
        "deleted, the sidebar is for a new one",
    )
    undo(win)
    yield
    grid.select_range(Range.parse("AF2"))
    editing = sidebar.editing is not None
    undo(win, 2)  # added sheet, pivot table
    check(editing and sidebar.editing is None and not sheet.pivots, "gone with its insertion")
    sidebar.name_row.set_text("Unsaved")
    win.activate_action("win.sidebar", None)
    win.activate_action("win.sidebar", None)
    check(
        win.sidebar.props.content is sidebar and sidebar.name_row.get_text() != "Unsaved",
        "closing the sidebar drops unsaved changes",
    )
    win.set_default_size(360, 500)
    yield from frames(4)
    bounds = win.sidebar.compute_bounds(win)[1]
    footer = sidebar.footer.compute_bounds(win)[1]
    check(
        bounds.get_x() >= 60
        and sidebar.apply_button.get_mapped()
        and footer.get_y() + footer.get_height() <= bounds.get_y() + bounds.get_height(),
        f"narrow: fits, the buttons stay below the settings ({bounds.get_x()})",
    )
    yield from shot(win, "07f-pivot-narrow")


def data_validation(ctx):
    """Whole numbers with alerts, a list with a drop-down."""
    win, loc = ctx.win, ctx.loc
    grid, sheet = ctx.current()
    from exqui.ui.dialog.validation_dialog import ValidationDialog

    grid.select_range(Range.parse("G2:G5"))
    dialog = ValidationDialog(win)
    check(
        not dialog.remove_group.get_visible() and not dialog.value_row.get_visible(),
        "validation dialog starts with 'any value'",
    )
    dialog.kind_row.set_selected(1)  # whole number, between
    dialog.value_row.set_text("1")
    check(
        not dialog.apply_button.get_sensitive() and dialog.value2_row.get_visible(),
        "between needs a maximum",
    )
    dialog.value2_row.set_text("abc")
    check(
        not dialog.apply_button.get_sensitive() and dialog.value2_row.has_css_class("error"),
        "invalid bound is marked",
    )
    dialog.value2_row.set_text("10")
    dialog.prompt_title_row.set_text("Quantity")
    dialog.prompt_row.set_text("A whole number from 1 to 10")
    dialog.severity_row.set_selected(1)  # warning
    dialog.present(win)
    yield from frames(2)
    yield from shot(dialog, "18-validation-dialog")
    dialog.on_apply()
    yield
    rule = sheet.validation[0] if sheet.validation else None
    check(
        rule is not None
        and rule.kind == "whole"
        and rule.values == ("1", "10")
        and rule.severity == "warning"
        and rule.ranges == (Range.parse("G2:G5"),),
        f"validation rule applied ({rule})",
    )
    grid.select_range(Range.parse("G3"))
    yield from frames(2)
    yield from shot(win, "18b-validation-prompt")
    type_text(grid, "42")
    yield
    alert = win.get_visible_dialog()
    check(
        alert is not None and alert.__class__.__name__ == "ValidationAlert" and grid.editing,
        "invalid value: warning alert, still editing",
    )
    if alert is not None:
        yield from shot(alert, "18c-validation-alert")
        alert.emit("response", "no")  # back to editing
        alert.force_close()
    yield
    check(grid.editing and sheet.raw(2, 6) == "", "'No' returns to the editor")
    check(
        win.get_focus() is grid.editor and grid._edit_mode == "correct",
        "'No': focus in the editor, arrow keys stay in the text",
    )
    key(grid, Gdk.KEY_Return)
    yield
    alert = win.get_visible_dialog()
    if alert is not None:
        alert.emit("response", "yes")  # keep it anyway
        alert.force_close()
    yield
    check(
        not grid.editing and sheet.raw(2, 6) == "42" and grid.selection.active == (3, 6),
        "'Yes' keeps the value and moves on",
    )
    type_text(grid, "7")
    yield
    check(win.get_visible_dialog() is None and sheet.raw(3, 6) == "7", "valid value accepted")

    # list with a drop-down
    grid.select_range(Range.parse("H2"))
    dialog = ValidationDialog(win)
    dialog.kind_row.set_selected(3)  # list
    dialog.value_row.set_text(f"Red{loc.arg_sep} Green{loc.arg_sep}Blue")
    check(dialog.apply_button.get_sensitive(), "list rule can be applied")
    dialog.present(win)
    yield
    dialog.on_apply()
    yield
    check_eq(sheet.validation[-1].values, ('"Red,Green,Blue"',), "list items stored canonically")
    grid.select_range(Range.parse("H2"))
    yield from frames(2)
    button = grid.dropdown_rect()
    check(button is not None, "drop-down button next to a list cell")
    if button is not None:
        bx, by, bw, bh = button
        check_eq(grid.hit(bx + bw / 2, by + bh / 2)[0], "dropdown", "drop-down button is hit")
        grid._on_pressed(FakeGesture(bx + bw / 2, by + bh / 2), 1, bx + bw / 2, by + bh / 2)
    yield from frames(2)
    check(grid.list_popover.get_visible() and len(grid._list_items) == 3, "drop-down list opens")
    yield from shot(win, "18d-validation-list")
    grid._on_list_activated(grid.list_box, grid.list_box.get_row_at_index(1))
    yield
    check(
        sheet.raw(1, 7) == "Green" and not grid.list_popover.get_visible(), "item chosen from list"
    )
    check(
        win.lookup_action("choose-from-list") is not None
        and "<Alt>Down"
        in [
            s.get_trigger().to_string()
            for c in iter_controllers(grid)
            if isinstance(c, Gtk.ShortcutController)
            for s in (c.get_item(i) for i in range(c.get_n_items()))
        ],
        "Alt+Down opens the list",
    )
    win.activate_action("win.choose-from-list", None)
    yield
    check(
        grid.list_popover.get_visible() and grid.list_box.get_selected_row().get_index() == 1,
        "list opens at the current value",
    )
    grid.list_popover.popdown()
    yield
    type_text(grid, "Purple")
    yield
    alert = win.get_visible_dialog()
    check(alert is not None and grid.editing, "value outside the list: stop alert")
    if alert is not None:
        alert.emit("response", "retry")  # correct the value
        alert.force_close()
    yield from frames(2)
    check(
        grid.editing and win.get_focus() is grid.editor and grid.editor.get_text() == "Purple",
        "'Retry': the editor has the focus again",
    )
    active = grid.selection.active
    for keyval in (Gdk.KEY_Right, Gdk.KEY_Left, Gdk.KEY_Up, Gdk.KEY_Down):
        handled = key(grid, keyval)
        check(
            grid.editing
            and grid.selection.active == active
            and (handled or keyval in (Gdk.KEY_Left, Gdk.KEY_Right)),
            f"after 'Retry' arrow key {Gdk.keyval_name(keyval)} stays in the text",
        )
    check_eq(grid.editor.get_position(), len("Purple"), "Down moves to the end of the text")
    key(grid, Gdk.KEY_Return)  # still invalid: alert again
    yield
    alert = win.get_visible_dialog()
    check(
        alert is not None and grid.editing and grid.selection.active == active,
        "still invalid after 'Retry': alert again, cell unchanged",
    )
    if alert is not None:
        alert.emit("response", "cancel")  # discard
        alert.force_close()
    yield
    check(not grid.editing and sheet.raw(1, 7) == "Green", "'Cancel' discards the input")
    dialog = ValidationDialog(win)
    check(
        dialog.remove_group.get_visible() and dialog.value_row.get_text().startswith("Red"),
        "dialog shows the existing rule",
    )
    dialog.present(win)
    yield
    dialog.on_remove()
    yield
    check_eq(len(sheet.validation), 1, "remove validation from the selection")
    undo(win, 6)  # remove, pick, list rule, 7, 42, whole-number rule
    check(sheet.validation == [] and sheet.raw(2, 6) == "", "undo data validation")
    yield


def tables(ctx):
    """Create, grow, calculated columns, totals; Ctrl+A; Alt+Plus/Alt+Minus."""
    win = ctx.win
    grid, sheet = ctx.current()
    from exqui.ui.dialog.table_dialog import TableDialog

    history_before = undo_mark(win)
    for cell, text in (
        ("M2", "Item"),
        ("N2", "Price"),
        ("O2", "Qty"),
        ("M3", "Apple"),
        ("N3", "3"),
        ("O3", "4"),
        ("M4", "Pear"),
        ("N4", "2"),
        ("O4", "5"),
    ):
        grid.select_range(Range.parse(cell))
        type_text(grid, text)
    grid.select_range(Range.parse("N3"))
    check(
        "<Control>t"
        in [
            s.get_trigger().to_string()
            for c in iter_controllers(grid)
            if isinstance(c, Gtk.ShortcutController)
            for s in (c.get_item(i) for i in range(c.get_n_items()))
        ],
        "Ctrl+T creates a table",
    )
    win.activate_action("win.create-table", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, TableDialog) and dialog.range_row.get_text() == "M2:O4",
        f"create table dialog proposes the data around the cell ({dialog and dialog.range_row.get_text()})",
    )
    if dialog is not None:
        check_eq(dialog.name_row.get_text(), "Table1", "create table dialog proposes a free name")
        focus = dialog.get_focus()
        check(
            focus is not None and (focus is dialog.name_row or focus.is_ancestor(dialog.name_row)),
            "the name entry has the focus",
        )
        dialog.name_row.set_text("Bad Name")
        check(not dialog.create_button.get_sensitive(), "an invalid table name blocks Create")
        dialog.name_row.set_text("Table1")
        yield from shot(dialog, "21-table-dialog")
        dialog.on_create()
    yield
    table = sheet.tables[0] if sheet.tables else None
    check(
        table is not None
        and table.name == "Table1"
        and [c.name for c in table.columns] == ["Item", "Price", "Qty"],
        f"table created ({table})",
    )
    # typing next to the table grows it; a formula in a new column fills it
    grid.select_range(Range.parse("P2"))
    type_text(grid, "Total")
    grid.select_range(Range.parse("P3"))
    type_text(grid, "=[@Price]*[@Qty]")
    check(
        sheet.tables[0].range == Range.parse("M2:P4") and sheet.value(3, 15) == 10,
        f"grown table with a calculated column ({sheet.tables[0].range}, {sheet.value(3, 15)})",
    )
    grid.select_range(Range.parse("M5"))
    type_text(grid, "Plum")
    check(
        sheet.tables[0].range == Range.parse("M2:P5") and sheet.raw(4, 15) == "=[@Price]*[@Qty]",
        "a row typed below joins the table with its calculated column",
    )
    grid.select_range(Range.parse("P3"))
    yield
    check_eq(
        win.formula_bar.formula_entry.get_text(),
        "=[@Price]*[@Qty]",
        "formula bar shows Excel's notation",
    )
    grid.select_range(Range.parse("N2"))
    type_text(grid, "Unit Price")
    check_eq(sheet.raw(2, 15), "=[@[Unit Price]]*[@Qty]", "renaming a header rewrites formulas")
    grid.select_range(Range.parse("N3"))
    for rng in ("N3", "M2:N3"):
        grid.select_range(Range.parse(rng))
        labels = context_labels(grid)
        check(
            labels.count(_("_Table Options…")) == 1 and _("Create _Table…") not in labels,
            f"context menu in a table ({rng}): options instead of Create Table",
        )
    grid.select_range(Range.parse("N3"))
    win.activate_action("win.table-options", None)
    yield
    dialog = win.get_visible_dialog()
    if dialog is not None:
        dialog.name_row.set_text("Fruit")
        dialog.totals_switch.set_active(True)
        yield from shot(dialog, "21b-table-options")
        dialog.on_apply()
    yield
    table = sheet.tables[0]
    check(
        table.name == "Fruit"
        and table.totals
        and sheet.raw(5, 15) == "=SUBTOTAL(109,Fruit[Total])"
        and sheet.value(5, 15) == 22,
        f"totals row added ({sheet.raw(5, 15)}, {sheet.value(5, 15)})",
    )
    win.formula_bar.name_box.set_text("Fruit")
    win.formula_bar.name_box.emit("activate")
    check_eq(grid.selection.range, Range.parse("M3:P5"), "name box selects the table data")
    grid.select_range(Range.parse("N4"))
    win.activate_action("win.select-all", None)
    check(
        grid.selection.range == table.range and grid.selection.active == (3, 13),
        f"Ctrl+A selects the table first ({grid.selection.range})",
    )
    win.activate_action("win.select-all", None)
    check_eq(
        grid.selection.range, Range(0, 0, MAX_ROWS - 1, MAX_COLS - 1), "Ctrl+A again selects all"
    )
    # outside tables: the data block around the cell, unless no larger than the selection
    from exqui.core.editing.commands import SetCells as _SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE as _PLAIN

    win.document.execute(_SetCells(sheet, {(199, 25): ("1", _PLAIN), (200, 26): ("2", _PLAIN)}))
    grid.select_range(Range.parse("Z200"))
    win.activate_action("win.select-all", None)
    check(
        grid.selection.range == Range.parse("Z200:AA201") and grid.selection.active == (199, 25),
        f"Ctrl+A selects the data around the cell ({grid.selection.range})",
    )
    win.activate_action("win.select-all", None)
    check_eq(
        grid.selection.range, Range(0, 0, MAX_ROWS - 1, MAX_COLS - 1), "Ctrl+A again selects all"
    )
    grid.select_range(Range.parse("Z300"))
    win.activate_action("win.select-all", None)
    check_eq(
        grid.selection.range,
        Range(0, 0, MAX_ROWS - 1, MAX_COLS - 1),
        "Ctrl+A on a lone empty cell selects all at once",
    )
    # increase/decrease value steps numbers
    grid.select_range(Range.parse("Z200"))
    win.activate_action("win.increase-value", None)
    up = sheet.value(199, 25)
    win.activate_action("win.decrease-value", None)
    triggers = [
        sc.get_trigger().to_string()
        for ctrl in grid.observe_controllers()
        if isinstance(ctrl, Gtk.ShortcutController)
        for sc in ctrl
        if isinstance(sc.get_action(), Gtk.NamedAction)
        and sc.get_action().get_action_name() == "win.increase-value"
    ]
    check(
        up == 2 and sheet.value(199, 25) == 1 and any("<Alt>plus" in t for t in triggers),
        f"Alt+Plus/Alt+Minus step the number ({up}, {triggers})",
    )
    mark = undo_mark(win)
    for _press in range(3):
        win.activate_action("win.increase-value", None)
    check(
        sheet.value(199, 25) == 4
        and len(win.document.history._undo) == mark
        and win.document.preview._timer.added,
        "Alt+Plus three times adds three, no undo step until the keys pause",
    )
    for _press in range(2):
        win.activate_action("win.decrease-value", None)
    check(
        sheet.value(199, 25) == 2 and undo_mark(win) == mark + 2,
        "stepping back down is another undo step",
    )
    grid.start_edit("7")
    win.activate_action("win.increase-value", None)
    check(sheet.value(199, 25) == 8, "Alt+Plus while editing adds to the new number")
    undo(win, 2)
    check_eq(sheet.value(199, 25), 2, "undo takes back the step and the edit")
    undo(win)
    check_eq(sheet.value(199, 25), 4, "undo takes back the steps down")
    undo(win)
    check_eq(sheet.value(199, 25), 1, "undo takes back the steps up")
    undo(win, 3)
    grid.select_range(Range.parse("K1"))
    grid.scroll_to(1, 16)
    yield from frames(2)
    yield from shot(win, "21c-table")
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    yield from frames(2)
    yield from shot(win, "21d-table-dark")
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)
    undo_to(win, history_before)
    check(sheet.tables == [] and sheet.raw(1, 12) == "", "undo tables")
    yield


def sort_and_filter(ctx):
    """Filter buttons and popover, the Sort dialog."""
    win, history = ctx.win, ctx.doc.history
    grid, sheet = ctx.current()
    history_before = undo_mark(win)
    data = [("Name", "Score"), ("dora", "31"), ("Ben", "12"), ("anna", "25"), ("Carl", "18")]
    for i, (name, score) in enumerate(data):
        for c, text in ((17, name), (18, score)):
            grid.select_range(Range(1 + i, c, 1 + i, c))
            type_text(grid, text)
    grid.select_range(Range.parse("R3"))
    win.activate_action("win.filter", None)
    yield
    check(
        sheet.autofilter is not None
        and sheet.autofilter.range == Range.parse("R2:S6")
        and win.lookup_action("filter").get_state().get_boolean(),
        "filter buttons on the data around the cell",
    )
    grid.scroll_to(1, 19)
    yield from frames(2)
    bx, by, bw, bh = grid.filter_button_rect(grid.cell_rect(1, 18))
    check_eq(grid.hit(bx + bw / 2, by + bh / 2), ("filter", 1, 18), "filter button is hit")
    grid._on_pressed(FakeGesture(bx + bw / 2, by + bh / 2), 1, bx + bw / 2, by + bh / 2)
    yield from frames(2)
    pop = grid.filter_popover
    check(
        pop.get_visible() and [v.text for v in pop.values()] == ["12", "18", "25", "31"],
        f"filter popover lists the values ({[v.text for v in pop.values()]})",
    )
    yield from shot(pop, "22-filter-popover")
    mark = undo_mark(win)
    first_value_check(pop).set_active(False)  # hide 12
    check(not pop.all_check.get_active(), "select all follows the checklist")
    check(
        sheet.rows.filtered == {3}
        and pop.get_visible()
        and len(history._undo) == mark
        and not win.document.preview._timer.added,
        "unchecking a value hides its rows at once, no undo step while the popover is open",
    )
    pop.search_entry.set_text("1")  # 12, 18, 31
    check_eq(pop.found_values.get_n_items(), 3, "the search narrows the checklist")
    pop.all_check.set_active(True)
    check(
        [v.shown for v in pop.values()] == [True, True, True, True] and pop.all_check.get_active(),
        "select all checks the values found",
    )
    check(not sheet.rows.filtered, "all values checked: all rows shown")
    pop.search_entry.set_text("")
    first_value_check(pop).set_active(False)  # hide 12 again
    pop.popdown()
    check_eq(len(history._undo), mark + 1, "closing the popover: one undo step for all changes")
    yield
    check(
        sheet.rows.filtered == {3}
        and grid.filter_status().startswith(
            ngettext("{shown} of {total} row", "{shown} of {total} rows", 4).format(
                shown=3, total=4
            )
        )
        and win.selection_indicator.status_label.get_text() == grid.filter_status()
        and win.selection_indicator.get_visible_child_name() == "text",
        f"filtered by values ({sheet.rows.filtered}, {grid.filter_status()!r})",
    )
    grid._on_pressed(FakeGesture(bx + bw / 2, by + bh / 2), 1, bx + bw / 2, by + bh / 2)
    yield
    choose_condition(pop, ">")
    check(
        pop.pages.get_visible_page().get_tag() == "main"
        and pop.condition.title == _("Greater Than")
        and pop.get_root().get_focus().is_ancestor(pop.operand_entry),
        "choosing a condition leads back, to its value",
    )
    check(not sheet.rows.filtered, "a condition without a value shows all rows")
    pop.operand_entry.set_text("2")
    first = set(sheet.rows.filtered)
    pop.operand_entry.set_text("20")
    check_eq((first, sheet.rows.filtered), (set(), {3, 5}), "filtered by a condition as typed")
    pop.condition_button.emit("clicked")
    yield
    check(
        pop.pages.get_visible_page().get_tag() == "conditions"
        and [c.title for c in pop.conditions() if c.current] == [_("Greater Than")]
        and pop.get_root().get_focus() is pop.condition,
        "the condition button lists all conditions, the current one checked and focused",
    )
    pop.pages.pop()
    check_eq(sheet.rows.filtered, {3, 5}, "going back keeps the condition")
    choose_condition(pop, "")
    values_checked = all(v.shown for v in pop.values()), set(sheet.rows.filtered)
    choose_condition(pop, ">")
    check_eq(
        (values_checked, sheet.rows.filtered),
        ((False, {3}), {3, 5}),
        "switching between values and condition applies either",
    )
    pop.operand_entry.emit("activate")
    check(
        not pop.get_visible() and len(history._undo) == mark + 2,
        "Enter in a condition closes the popover",
    )
    undo(win)
    check_eq(sheet.rows.filtered, {3}, "undo takes back the condition")
    win.activate_action("win.redo", None)
    yield
    for column in (17, 18):  # without a filter, then with one
        grid._open_filter(1, column)
        yield
        check(
            pop.get_visible() and sheet.rows.filtered == {3, 5} and not win.document.preview._step,
            "opening the popover changes nothing",
        )
        check(
            pop.pages.get_visible_page().get_tag() == "main"
            and pop.condition.operator == ("" if column == 17 else ">"),
            "the popover opens with the column's condition, not with the list of all",
        )
        pop.condition_button.emit("clicked")
        pop.popdown()
    check_eq(len(history._undo), mark + 2, "closing it without changes adds no undo step")
    kinds = [(c.kind, c.operator, c.percent) for c in pop.conditions()]
    check_eq(
        kinds,
        [
            ("values", "", False),
            *(("condition", operator, False) for operator in CONDITIONS),
            *(("top", end, percent) for percent in (False, True) for end in ("top", "bottom")),
        ],
        "every condition is offered",
    )
    for percent, title in ((False, _("Top Items")), (True, _("Top Percent"))):
        grid._open_filter(1, 18)
        choose_condition(pop, "top", percent)
        pop.popdown()
        grid._open_filter(1, 18)
        check_eq(pop.condition.title, title, "the popover opens again with the condition chosen")
        pop.popdown()
        undo(win)
    grid._on_pressed(FakeGesture(bx + bw / 2, by + bh / 2), 1, bx + bw / 2, by + bh / 2)
    yield
    pop.on_sort_descending()
    yield
    check(
        [sheet.value(r, 17) for r in range(2, 6)] == ["dora", "anna", "Carl", "Ben"]
        and sheet.rows.filtered == {4, 5}
        and sheet.autofilter.sort == (1, True),
        f"sorted Z–A from the popover, filter applied again ({[sheet.value(r, 17) for r in range(2, 6)]})",
    )
    yield from frames(2)
    yield from shot(win, "22b-filtered")
    from exqui.ui.dialog.sort_dialog import SortDialog

    # the active cell in the base table
    mark = undo_mark(win)
    grid.select_range(Range.parse("A2"))
    base = [sheet.value(r, 0) for r in range(5)]
    grid._open_filter(1, 17)
    pop.on_sort_descending()
    yield
    check(
        sheet.autofilter.sort == (0, True)
        and sheet.value(2, 17) == "dora"
        and [sheet.value(r, 0) for r in range(5)] == base
        and len(history._undo) == mark + 1,
        "sorting from the popover sorts its data, not the data around the active cell",
    )
    undo_to(win, mark)
    for name, column in (("A2", 18), ("R3", 18), ("S3", 17)):
        grid.select_range(Range.parse(name))
        grid._open_filter(1, column)
        yield
        pop.on_custom_sort()
        yield
        dialog = win.get_visible_dialog()
        check(
            isinstance(dialog, SortDialog)
            and not pop.get_visible()
            and dialog.target.autofilter
            and [level.item.column for level in dialog.level_items] == [column - 17],
            f"custom sort from the popover starts with its column, active cell {name}",
        )
        dialog.close()
        yield
    # Sort dialog: by name, A–Z
    grid.select_range(Range.parse("R3"))
    win.activate_action("win.sort-dialog", None)
    yield
    dialog = win.get_visible_dialog()

    def level_columns():
        return [level.item.column for level in dialog.level_items]

    def level_row(i):
        return dialog.levels.get_row_at_index(i)

    check(
        isinstance(dialog, SortDialog)
        and not dialog.header_switch.get_sensitive()
        and level_columns() == [0]
        and level_row(0).get_subtitle() == "Name",
        "sort dialog for the filter area",
    )
    if dialog is not None:
        check(
            not level_row(0).remove_button.get_sensitive(), "the last sort level cannot be removed"
        )
        rows = list(direct_children(dialog.available))
        check_eq(
            [(r.item.column, r.get_title()) for r in rows],
            [(1, "Score")],
            "unused columns are available",
        )
        dialog.on_available_activated(dialog.available, rows[0])
        yield
        check(
            level_columns() == [0, 1]
            and level_row(1).get_subtitle() == "Score"
            and not dialog.available_group.get_visible()
            and level_row(0).remove_button.get_sensitive(),
            "available column added as a level",
        )
        level_row(1).order.set_active_name("descending")
        check(dialog.level_items.get_item(1).descending, "the order toggle sets the level")
        level_row(1).emit("activate")  # as a click or Enter on the row
        check(
            level_row(1).order.get_active_name() == "ascending"
            and not dialog.level_items.get_item(1).descending,
            "activating a level's row reverses its order",
        )
        level_row(1).remove_button.emit("clicked")
        yield
        check(
            level_columns() == [0] and dialog.available_group.get_visible(),
            "removed level's column is available again",
        )
        yield
        yield from shot(dialog, "22c-sort-dialog")
        dialog.on_sort()
    yield
    check_eq(
        [sheet.value(r, 17) for r in range(2, 6)],
        ["anna", "Ben", "Carl", "dora"],
        "sorted with the dialog",
    )
    check(
        any(
            b.get_action_name() == "win.sort-dialog"
            for b in find_buttons_in(win.toolbar.data_group)
        ),
        "data group in the toolbar",
    )
    win.activate_action("win.toggle-filter", None)  # off again, as from the context menu
    check(sheet.autofilter is None and not sheet.rows.filtered, "filter removed")
    # without a filter, the header switch decides the column names
    grid.select_range(Range.parse("R3"))
    win.activate_action("win.sort-dialog", None)
    yield
    dialog = win.get_visible_dialog()
    check(isinstance(dialog, SortDialog) and dialog.header_switch.get_sensitive(), "header switch")
    if isinstance(dialog, SortDialog):
        dialog.header_switch.set_active(True)
        yield
        rows = list(direct_children(dialog.available))
        check_eq(
            (level_row(0).get_subtitle(), [r.get_title() for r in rows]),
            ("Name", ["Score"]),
            "column names from the header row",
        )
        dialog.header_switch.set_active(False)
        yield
        rows = list(direct_children(dialog.available))
        check_eq(
            (level_row(0).get_subtitle(), [r.get_title() for r in rows]),
            (
                _("Column {column}").format(column="R"),
                [_("Column {column}").format(column="S")],
            ),
            "column names without a header row",
        )
        dialog.close()
        yield
    undo_to(win, history_before)
    check(sheet.autofilter is None and sheet.raw(1, 17) == "", "undo sort and filter")
    yield


def filters_of_several_columns(ctx):
    """The checklists of all columns show the same filtered rows."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    rows = [("City", "Name"), ("Bonn", "a"), ("Köln", "b"), ("Bonn", "c"), ("Köln", "c")]
    cells = {f"{c}{r}": t for r, row in enumerate(rows, 1) for c, t in zip("GH", row, strict=True)}
    put(win.document, sheet, cells)
    grid.select_range(Range.parse("G2"))
    win.activate_action("win.filter", None)
    yield
    pop = grid.filter_popover

    def value_check(text):
        checks = [row.get_first_child() for row in direct_children(pop.values_list)]
        return next(c for c in checks if c.get_mapped() and c.item.text == text)

    def checked():
        return [v.text for v in pop.values() if v.shown]

    def icons():
        return grid.filtered_columns(filters.area_at(sheet, 0, 6))

    def reopen(column):
        pop.popdown()
        grid._open_filter(0, column)
        yield from frames(3)

    check_eq(icons(), set(), "no filter icon without a filter")
    yield from reopen(6)
    value_check("Köln").set_active(False)
    check_eq((sheet.rows.filtered, icons()), ({2, 4}, {0, 1}), "both columns get the filter icon")
    put(win.document, sheet, {"H2": "a2"})
    before = icons()
    undo(win)
    check(before is icons(), "an edit does not look for filtered columns again")
    mark = undo_mark(win)
    yield from reopen(7)
    check_eq(checked(), ["a", "c"], "a value whose rows another column hides is unchecked")
    yield from frames(2)
    yield from shot(win, "22d-filters-of-several-columns")
    yield from shot(pop, "22d-filter-popover-of-other-column")
    value_check("b").set_active(True)
    check_eq(sheet.rows.filtered, set(), "checking it shows its rows")
    value_check("b").set_active(False)
    check_eq(sheet.rows.filtered, {2, 4}, "unchecking it again hides them as before")
    value_check("a").set_active(False)
    check_eq(sheet.rows.filtered, {1, 2, 4}, "unchecking another value hides its rows, too")
    value_check("b").set_active(True)
    yield from reopen(6)
    check_eq((checked(), sheet.rows.filtered), (["Bonn", "Köln"], {1}), "the other column follows")
    undo_to(win, mark)
    yield from reopen(7)
    pop.all_check.set_active(True)
    check_eq((sheet.rows.filtered, icons()), (set(), set()), "checking all shows all rows")
    undo_to(win, mark)
    undo(win)
    # a condition: its hidden rows are left out of the other lists
    yield from reopen(7)
    choose_condition(pop, "=")
    pop.operand_entry.set_text("a")
    check_eq((sheet.rows.filtered, icons()), ({2, 3, 4}, {1}), "only the condition gets the icon")
    mark = undo_mark(win)
    yield from reopen(6)
    check_eq([v.text for v in pop.values()], ["Bonn"], "values only in its rows are not listed")
    check(pop.all_check.get_active(), "the listed values are checked")
    pop.all_check.set_active(False)
    value_check("Bonn").set_active(True)
    check_eq(
        [(c.kind, c.values) for c in filters.area_at(sheet, 0, 6).criteria],
        [("condition", ()), ("values", ("Bonn",))],
        "unchecking all covers values not listed, the condition stays",
    )
    pop.all_check.set_active(False)
    pop.all_check.set_active(True)
    check_eq(icons(), {1}, "checking all removes the column's own filter")
    pop.popdown()


def filter_popover_layout(ctx):
    """Value list of the filter popover: edges, scrolling, long values, keyboard."""
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE

    grid = ctx.grid
    texts = ["Name", *(f"Value {i:04}" for i in range(1, 1001))]
    texts[500] += " with a text too long for the popover"
    cells = {(r, 6): (text, DEFAULT_STYLE) for r, text in enumerate(texts)}
    ctx.win.document.execute(SetCells(ctx.sheet, cells))
    grid.select_range(Range.parse("G2"))
    ctx.win.activate_action("win.filter", None)
    yield
    grid._open_filter(0, 6)
    yield from frames(3)
    pop = grid.filter_popover
    contents = pop.get_child().get_parent()
    outer = contents.compute_bounds(contents)[1]
    inner = pop.values_window.compute_bounds(contents)[1]
    check_eq(
        (inner.get_x(), inner.get_width(), inner.get_y() + inner.get_height()),
        (outer.get_x(), outer.get_width(), outer.get_y() + outer.get_height()),
        "the value list reaches the side and bottom edges",
    )
    value_check = first_value_check(pop)
    row = value_check.compute_bounds(contents)[1]
    check_eq(
        (row.get_x(), row.get_width()),
        (outer.get_x(), outer.get_width()),
        "values are clickable up to the edges",
    )
    check(
        pop.values_window.has_css_class("undershoot-top")
        and pop.values_window.has_css_class("undershoot-bottom"),
        "scrolled off edges are marked",
    )

    def value_checks():
        rows = direct_children(pop.values_list)
        return [row.get_first_child() for row in rows if row.get_child_visible()]

    for value in list(pop.values())[::3]:
        value.shown = False
    states = [value.shown for value in pop.values()]
    adjustment = pop.values_window.get_vadjustment()
    end = adjustment.get_upper() - adjustment.get_page_size()
    check(end > 0, "a long value list scrolls")
    widths, seen, wrong, shortened = set(), set(), [], set()
    for name, value in (("top", 0), ("middle", end / 2), ("bottom", end)):
        adjustment.set_value(value)
        yield from frames(2)
        widths.add(contents.get_width())
        for value_check in value_checks():
            item, label = value_check.item, value_check.get_child()
            seen.add(item.text)
            if (label.get_text(), value_check.get_active()) != (item.label, item.shown):
                wrong.append(item.text)
            if label.emit("query-tooltip", 0, 0, False, Gtk.Tooltip()):
                shortened.add(item.text)
        yield from shot(pop, f"22c-filter-popover-{name}")
    check({texts[1], texts[500], texts[1000]} <= seen, "scrolling shows the other values")
    check_eq(wrong, [], "reused rows show their value")
    check_eq([v.shown for v in pop.values()], states, "scrolling checks no values")
    check_eq(len(widths), 1, "a long value does not widen the popover while scrolling")
    check_eq(shortened, {texts[500]}, "only a shortened value has a tooltip")
    adjustment.set_value(0)
    yield from frames(2)
    pop.all_check.grab_focus()
    pop.child_focus(Gtk.DirectionType.TAB_FORWARD)
    pop.child_focus(Gtk.DirectionType.DOWN)
    focus = pop.get_root().get_focus()
    check_eq(focus.item and focus.item.text, texts[2], "arrow keys move between the values")
    focus.activate()
    check_eq(pop.values()[1].shown, not states[1], "a focused value can be toggled")
    ctx.win.set_focus_visible(True)
    yield from frames(2)
    yield from shot(pop, "22c-filter-popover-focus")
    pop.child_focus(Gtk.DirectionType.TAB_FORWARD)
    focus = pop.get_root().get_focus()
    check(focus is None or not focus.is_ancestor(pop.values_list), "Tab leaves the value list")
    for name, operator in (("", ""), ("-short", "between")):
        choose_condition(pop, operator)
        yield from frames(3)
        yield from shot(pop, f"22c-filter-popover-main{name}")
        size = pop.get_width(), pop.get_height()
        pop.condition_button.emit("clicked")
        yield from frames(3)
        check_eq(
            (pop.get_width(), pop.get_height()), size, "the conditions are as large as the filter"
        )
        check(pop.get_root().get_focus() is pop.condition, "the current condition has the focus")
        scrolled = pop.conditions_list.get_ancestor(Gtk.ScrolledWindow)
        row = pop.condition.compute_bounds(scrolled)[1]
        check(
            row.get_y() >= 0 and row.get_y() + row.get_height() <= scrolled.get_height(),
            "the current condition is scrolled into view",
        )
        yield from shot(pop, f"22c-filter-popover-conditions{name}")
        pop.pages.pop()
    pop.popdown()
