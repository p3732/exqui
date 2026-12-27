# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: cell, sheet and workbook protection."""

from exqui.core.base.address import Range
from exqui.core.model.operations import Operation
from exqui.core.model.protection import ActionProtection
from gi.repository import Adw, Gio, Gtk

from .util import (
    check,
    check_eq,
    context_labels,
    find_buttons_in,
    frames,
    shot,
    type_text,
    undo,
    undo_mark,
    undo_to,
)


def cells_sheet_workbook(ctx):
    """Locked cells, Sheet Protection dialog, passwords, editable ranges, workbook structure."""
    win = ctx.win
    formula_entry = win.formula_bar.formula_entry
    formula_width = formula_entry.get_width()  # no lock yet
    from exqui.core.features import protection_checks
    from exqui.core.model.protection import (
        DEFAULT_ALLOWED,
        LOCK_CELLS,
        EditRange,
        Password,
        SheetProtection,
    )
    from exqui.ui.dialog.protect_dialog import (
        ConfirmUnprotectDialog,
        ProtectDialog,
        UnprotectDialog,
    )

    grid = win.grid()
    sheet = grid.sheet
    history_before = undo_mark(win)
    grid.select_range(Range.parse("U2"))
    type_text(grid, "=1+1")
    grid.select_range(Range.parse("U2"))
    yield

    def lock_buttons():
        return [
            b.get_action_name()
            for b in find_buttons_in(win.toolbar.cells.cell_buttons)
            if b.get_visible() and b.get_action_name() in ("win.lock-cells", "win.unlock-cells")
        ]

    check_eq(lock_buttons(), ["win.lock-cells"], "cells are not locked by default")
    win.activate_action("win.lock-cells", None)
    yield
    check(
        sheet.protection == LOCK_CELLS
        and sheet.style(1, 20).locked is True
        and lock_buttons() == ["win.unlock-cells"],
        "Lock Cells locks and protects",
    )
    check(
        any(
            b.get_action_name() == "win.lock-cells"
            for b in find_buttons_in(win.toolbar.borders_group)
        ),
        "lock toggle in the cells section of the toolbar",
    )
    check_eq(
        formula_entry.get_icon_name(Gtk.EntryIconPosition.PRIMARY),
        "exqui-lock-symbolic",
        "lock icon in the formula entry for a locked cell",
    )
    yield from frames(2)
    check_eq(
        formula_entry.get_width(), formula_width, "formula entry keeps its width with the lock icon"
    )
    yield from shot(win, "24a-locked-cell")

    def lock_entries(rng):
        grid.select_range(Range.parse(rng))
        labels = context_labels(grid)
        section = grid.protection_section
        shown = [
            section.get_item_attribute_value(i, "label", None).get_string()
            for i in range(section.get_n_items())
        ]
        return shown, _("_Protect Cells") in labels

    # T2:U3: the active cell is not locked
    check_eq(
        {rng: lock_entries(rng) for rng in ("U2", "T2:U3", "T2")},
        {
            "U2": ([_("_Unprotect Cells")], False),
            "T2:U3": ([_("_Unprotect Cells"), _("_Protect Cells")], False),
            "T2": ([], True),
        },
        "context menu: Unprotect Cells for locked cells, both entries for mixed ones",
    )
    more = grid.more_menu
    actions = [
        more.get_item_attribute_value(i, "action", None).get_string()
        for i in range(more.get_n_items())
    ]
    check(
        "win.lock-cells" in actions and win.lookup_action("lock-cells").get_state_type() is None,
        "context menu: Protect Cells in the submenu without a checkmark",
    )
    menu = grid.grid_menu
    sections = [menu.get_item_link(i, Gio.MENU_LINK_SECTION) for i in range(menu.get_n_items())]
    before = sections[sections.index(grid.protection_section) - 1]
    check_eq(
        before.get_item_attribute_value(1, "label", None).get_string(),
        _("D_elete Columns"),
        "context menu: Unprotect Cells right below the delete entries",
    )
    mark = undo_mark(win)
    lock_entries("T2:U3")
    grid.context_menu.set_pointing_to(grid.to_widget(100, 100))
    grid.context_menu.popup()
    yield from frames(2)
    yield from shot(grid.context_menu, "24e-context-menu-locked")
    grid.context_menu.popdown()
    win.activate_action("win.unlock-cells", None)
    check(
        sheet.protection is None and not sheet.style(1, 20).locked,
        "Unprotect Cells unlocks all selected cells",
    )
    undo_to(win, mark)
    lock_entries("U2:V3")
    check_eq(
        lock_buttons(),
        ["win.unlock-cells", "win.lock-cells"],
        "toolbar: both buttons for a mixed selection",
    )
    group = win.toolbar.borders_group
    was_collapsed = group.props.collapsed
    for collapsed in (True, False):
        if group.props.collapsed != collapsed:
            win.activate_action("win.collapse-border-buttons", None)
        yield from frames(3)
        if collapsed:
            group.popover.set_autohide(False)
            group.summary.popup()
        yield from frames(20)
        shown = [b for b in find_buttons_in(win.toolbar.cells.cell_buttons) if b.get_mapped()]
        yield from shot(
            group.popover if collapsed else win.toolbar.cells,
            f"24f-lock-buttons-{'menu' if collapsed else 'toolbar'}",
        )
        check_eq(
            [b.get_action_name() for b in shown][-3:],
            ["win.unlock-cells", "win.lock-cells", "win.protect-sheet"],
            f"both protection buttons shown ({'menu' if collapsed else 'toolbar'})",
        )
        check(
            all(b.is_sensitive() for b in shown[-3:]),
            f"protection buttons can be used ({'menu' if collapsed else 'toolbar'})",
        )
        if collapsed:
            group.popover.popdown()
            group.popover.set_autohide(True)
    if group.props.collapsed != was_collapsed:
        win.activate_action("win.collapse-border-buttons", None)
    win.activate_action("win.lock-cells", None)
    check(
        all(sheet.style(r, c).locked is True for r in (1, 2) for c in (20, 21)),
        "Protect Cells locks all selected cells",
    )
    check_eq(lock_entries("U2:V3"), ([_("_Unprotect Cells")], False), "all locked: one entry")
    undo_to(win, mark)
    grid.select_range(Range.parse("U2"))
    yield
    check(
        sheet.style(1, 20).locked is True and not sheet.style(1, 21).locked,
        "locking and unlocking undone",
    )
    check(win._pages[sheet].get_icon() is not None, "lock icon on the tab")
    check_eq(
        win.formula_bar.formula_entry.get_text(),
        "=1+1",
        "a locked cell still shows its formula",
    )
    # whole columns: locked beyond the used area, unlocked again
    grid.selection.select_cols(22)
    grid._selection_changed(scroll=False)
    win.activate_action("win.lock-cells", None)
    check(
        protection_checks.is_locked(sheet, 50000, 22)
        and not protection_checks.is_locked(sheet, 50000, 23),
        "locking a whole column locks it beyond the used area",
    )
    win.activate_action("win.unlock-cells", None)
    check(
        not protection_checks.is_locked(sheet, 50000, 22) and sheet.style(1, 20).locked is True,
        "unlocking the column again",
    )
    grid.select_range(Range.parse("U2"))
    check(
        not any(
            win.lookup_action(a).get_enabled()
            for a in (
                "bold",
                "italic",
                "align",
                "valign",
                "wrap",
                "borders",
                "clear-style",
            )
        )
        and not win.toolbar.numbers_group.get_sensitive()
        and not win.toolbar.font_group.get_sensitive()
        and not win.formula_bar.number_format.get_sensitive(),
        "locked cell: no style, alignment, border, color, font or number format changes",
    )
    grid.apply_style("Bold", bold=True)
    check(not sheet.style(1, 20).bold, "bold refused for a locked cell")
    grid.select_range(Range.parse("W2"))
    check(
        win.lookup_action("bold").get_enabled() and win.toolbar.font_group.get_sensitive(),
        "unlocked cell: formatting possible",
    )
    grid.select_range(Range.parse("U2"))
    check(
        not win.lookup_action("create-table").get_enabled()
        and protection_checks.blocked(sheet, Operation.TABLE, Range.parse("W2:X3")) is None,
        "tables only without locked cells",
    )
    check(
        not win.lookup_action("clear").get_enabled()
        and not win.formula_bar.formula_entry.get_editable(),
        "locked cell cannot be cleared or edited in the formula bar",
    )
    type_text(grid, "x")
    check(
        sheet.raw(1, 20) == "=1+1" and not grid.editing,
        "typing into a locked cell is refused",
    )
    grid.select_range(Range.parse("V2"))
    yield
    type_text(grid, "free")
    check_eq(sheet.raw(1, 21), "free", "other cells stay editable")
    grid.select_range(Range.parse("U2"))
    yield from frames(2)
    yield from shot(win, "24b-protected")
    win.activate_action("win.unlock-cells", None)
    yield
    check(
        sheet.style(1, 20).locked is False
        and sheet.protection is None
        and win._pages[sheet].get_icon() is None,
        "nothing left to protect: protection removed",
    )
    # locked cells: unprotecting asks first and keeps the lock flags
    for rng in ("Y1", "Y3:Z4", "AB1", "AD1"):
        grid.select_range(Range.parse(rng))
        win.activate_action("win.lock-cells", None)
    win.activate_action("win.sheet-protection", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ProtectDialog)
        and dialog.active_row.get_active()
        and dialog.active_row.get_sensitive(),
        "locked cells: protection can be switched off",
    )
    if isinstance(dialog, ProtectDialog):
        dialog.active_row.set_active(False)
        yield from frames(20)
        confirm = win.get_visible_dialog()
        check(
            isinstance(confirm, ConfirmUnprotectDialog)
            and "Y1, AB1, AD1, …" in confirm.get_body()
            and sheet.protection is not None,
            "locked cells: unprotecting asks first",
        )
        yield from shot(win, "24d-confirm-unprotect")
        confirm.emit("response", "cancel")
        confirm.force_close()
        yield
        check(
            sheet.protection is not None and dialog.active_row.get_active(),
            "canceled: protection and switch stay on",
        )
        dialog.active_row.set_active(False)
        yield
        confirm = win.get_visible_dialog()
        confirm.emit("response", "unprotect")
        confirm.force_close()
        yield
        check(
            sheet.protection is None
            and not dialog.active_row.get_active()
            and not protection_checks.is_locked(sheet, 0, 24),
            "confirmed: sheet unprotected, locked cells can be changed",
        )
        dialog.active_row.set_active(True)
        check(
            protection_checks.is_locked(sheet, 0, 24)
            and not protection_checks.is_locked(sheet, 0, 0),
            "protected again: the same cells are locked",
        )
        dialog.close()
    yield
    undo(win, 6)
    check(
        sheet.protection is None and not protection_checks.locked_ranges(sheet),
        "locks undone",
    )
    # Sheet Protection: Active switch and permissions, no password
    grid.select_range(Range.parse("V2"))
    grid._rebuild_context_menu()
    labels = context_labels(grid)
    check(
        "_Sheet Protection…" not in labels
        and _("_Protect Cells") in labels
        and _("_Freeze Panes") not in labels,
        f"context menu entries ({labels})",
    )
    win.activate_action("win.sheet-protection", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ProtectDialog)
        and not dialog.active_row.get_active()
        and not dialog.permissions_group.get_sensitive()
        and dialog.select_locked_cells.get_active()
        and not dialog.format_cells.get_active()
        and not hasattr(dialog, "password_row"),
        "sheet protection dialog: inactive, Excel's defaults, no password",
    )
    if dialog is not None:
        dialog.active_row.set_active(True)
        check(
            dialog.permissions_group.get_sensitive() and sheet.protection is not None,
            "turning it on protects at once; permissions editable",
        )
        yield from frames(20)  # dialog opening animation
        yield from shot(dialog, "24-protect-sheet")
        dialog.close()
    yield
    check(
        protection_checks.cells_only(sheet)
        and win.lookup_action("protect-sheet").get_state().get_boolean()
        and not win.lookup_action("bold").get_enabled()
        and not win.toolbar.cells.borders_button.get_sensitive()
        and win.lookup_action("freeze").get_enabled(),
        "formatting forbidden, freezing allowed",
    )
    # protect-sheet opens the dialog too; permissions apply at once
    win.activate_action("win.protect-sheet", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, ProtectDialog) and dialog.active_row.get_active(),
        "dialog shows the protection",
    )
    if dialog is not None:
        dialog.format_cells.set_active(True)
        check(
            sheet.protection is not None
            and sheet.protection.allows(ActionProtection.FORMAT_CELLS)
            and win.lookup_action("bold").get_enabled(),
            "permissions changed at once",
        )
        dialog.active_row.set_active(False)  # no password: off at once
        check(
            sheet.protection is None and not dialog.permissions_group.get_sensitive(),
            "unprotected at once",
        )
        dialog.close()
    yield
    # password protection (from Excel): password or Skip
    sheet.protection = SheetProtection(password=Password.make("pw"))
    win._update_cell_ui()
    win.activate_action("win.sheet-protection", None)
    yield
    protect_dialog = win.get_visible_dialog()
    if isinstance(protect_dialog, ProtectDialog):
        protect_dialog.active_row.set_active(False)
    yield
    dialog = win.get_visible_dialog()
    check(isinstance(dialog, UnprotectDialog), "password asked to unprotect")
    if dialog is not None:
        yield from shot(dialog, "24c-unprotect")
        dialog.password_row.set_text("wrong")
        dialog.emit("response", "unprotect")
        dialog.force_close()
    yield
    check(
        sheet.protection is not None
        and isinstance(protect_dialog, ProtectDialog)
        and protect_dialog.active_row.get_active(),
        "wrong password keeps the protection (switch back on)",
    )
    if isinstance(protect_dialog, ProtectDialog):
        protect_dialog.active_row.set_active(False)
    yield
    dialog = win.get_visible_dialog()
    if isinstance(dialog, UnprotectDialog):
        dialog.emit("response", "skip")
        dialog.force_close()
    yield
    check(
        isinstance(protect_dialog, ProtectDialog) and not protect_dialog.active_row.get_active(),
        "Skip: switch stays off",
    )
    if isinstance(protect_dialog, ProtectDialog):
        protect_dialog.close()
    yield
    check(
        sheet.protection is None and win.lookup_action("bold").get_enabled(),
        "Skip removes the protection",
    )
    # insert/delete of whole rows follows row permissions
    grid = win.grid()
    sheet.protection = SheetProtection(allowed=DEFAULT_ALLOWED | {ActionProtection.INSERT_ROWS})
    grid.selection.select_rows(40)
    win._update_cell_ui()
    check(
        win.lookup_action("insert-cells").get_enabled()
        and win.lookup_action("insert-rows-above").get_enabled()
        and not win.lookup_action("delete-cells").get_enabled(),
        "protection allowing row inserts: Ctrl+plus enabled, Ctrl+minus not",
    )
    sheet.protection = None
    # editable ranges: dialog adds the selection; a password range asks before editing
    from exqui.core.editing import sheet_ops
    from exqui.core.editing.commands import SetEditRanges, SetName
    from exqui.core.model.names import target_for_range

    grid.select_range(Range.parse("X5:Y6"))
    dialog = ProtectDialog(win, sheet)
    dialog.present(win)
    yield from frames(20)
    yield from shot(dialog, "24d-editable-ranges-row")
    navigation = dialog.active_row.get_ancestor(Adw.NavigationView)
    dialog.active_row.get_next_sibling().emit("activate")
    yield from frames(20)
    check(
        navigation.get_visible_page().get_tag() == "edit-ranges",
        "the row below the switch opens the editable ranges",
    )
    placeholder = dialog.edit_ranges_group.get_next_sibling()
    check(
        placeholder.get_mapped() and not dialog.edit_ranges_group.get_visible(),
        "placeholder instead of the list without editable ranges",
    )
    yield from shot(dialog, "24d-editable-ranges-empty")
    find_buttons_in(placeholder)[0].emit("clicked")
    check(
        [(e.name, e.ranges) for e in sheet.edit_ranges] == [("Range1", (Range.parse("X5:Y6"),))]
        and dialog.edit_range_entries.get_n_items() == 1
        and dialog.edit_ranges_group.get_visible()
        and not placeholder.get_visible(),
        "protection dialog adds the selection as an editable range",
    )
    yield from frames(2)
    row = dialog.edit_ranges_group.get_row(0)
    check(
        (row.get_title(), row.get_text()) == (_("Unnamed Range"), "X5:Y6")
        and row.get_delegate().has_focus()
        and tuple(row.get_selection_bounds())[-2:] == (0, 5),
        "the added range is selected for typing over it",
    )
    yield from shot(dialog, "24d-editable-ranges")
    history = undo_mark(win)

    def type_over(typed):
        row.select_region(0, -1)
        row.get_delegate().emit("backspace")
        for char in typed:
            row.get_delegate().emit("insert-at-cursor", char)

    def visible_apply_button():
        buttons = [b for b in find_buttons_in(row) if b.has_css_class("suggested-action")]
        return buttons[0] if buttons[0].get_mapped() else None

    type_over("x5:")
    yield
    visible_apply_button().emit("clicked")
    check(
        row.has_css_class("error") and row.get_text() == "x5:" and undo_mark(win) == history,
        "an invalid range is not applied",
    )
    type_over("")
    yield from frames(2)
    check(
        row.get_title() == _("Enter Range") and not row.has_css_class("error"),
        "an empty row asks for a range",
    )
    yield from shot(dialog, "24d-editable-ranges-no-text")
    visible_apply_button().emit("clicked")
    check_eq(row.get_text(), "X5:Y6", "an empty row gets its range back")
    type_over("x5:y6; $aa7")
    yield from frames(2)
    yield from shot(dialog, "24d-editable-ranges-changed")
    visible_apply_button().emit("clicked")
    yield
    check(
        sheet.edit_ranges[0].ranges == (Range.parse("X5:Y6"), Range.parse("AA7"))
        and row.get_text() == "X5:Y6, AA7"
        and not row.has_css_class("error")
        and visible_apply_button() is None,
        "the range row changes the cells",
    )
    type_over("X5:Y6,AA7")
    yield
    visible_apply_button().emit("clicked")
    check_eq(undo_mark(win), history + 1, "applying the same cells changes nothing")
    win.document.execute(SetName("Input", target_for_range(sheet.name, Range.parse("X5:Y6"))))
    type_over("input")
    yield
    visible_apply_button().emit("clicked")
    yield from frames(2)
    check(
        sheet.edit_ranges[0].ranges == (Range.parse("X5:Y6"),)
        and (row.get_title(), row.get_text()) == ("Input", "X5:Y6"),
        "a defined name is accepted and shown",
    )
    yield from shot(dialog, "24d-editable-ranges-named")
    dialog.force_close()
    yield
    sheet.protection = SheetProtection()  # Excel's: everything locked
    secret = EditRange("Secret", (Range.parse("Z9"),), Password.make("pw"))
    win.document.execute(SetEditRanges(sheet, [*sheet.edit_ranges, secret]))
    dialog = ProtectDialog(win, sheet)
    dialog.present(win)
    dialog.active_row.get_next_sibling().emit("activate")
    yield from frames(20)
    rows = [dialog.edit_ranges_group.get_row(i) for i in range(2)]
    check_eq(
        [(r.has_password, r.get_title()) for r in rows],
        [(False, "Input"), (True, "Secret")],
        "password ranges have a lock icon, titles from Excel are kept",
    )
    yield from shot(dialog, "24d-editable-ranges-password")
    dialog.force_close()
    yield
    win.document.execute(sheet_ops.set_cell_protection(sheet, Range.parse("X5:Z9"), locked=True))
    check(
        protection_checks.is_locked(sheet, 4, 23) and protection_checks.is_locked(sheet, 8, 25),
        "editable range test cells are locked",
    )
    grid.select_range(Range.parse("X5"))
    grid.start_edit("1")
    check(grid.editing, "an editable range's locked cell can be edited")
    grid.cancel_edit()
    grid.select_range(Range.parse("Z9"))
    grid.start_edit("2")
    yield
    alert = win.get_visible_dialog()
    check(
        not grid.editing
        and isinstance(alert, Adw.AlertDialog)
        and alert.get_heading() == _("Edit “{name}”?").format(name="Secret"),
        "a password range asks before the first edit",
    )
    if alert is not None:
        alert.emit("response", "edit")
        alert.force_close()
    yield
    check(
        grid.editing and grid.editor.get_text() == "2" and "Secret" in sheet.opened_edit_ranges,
        "confirmed: editing starts, the range stays open",
    )
    grid.cancel_edit()
    sheet.protection = None
    grid.select_range(Range.parse("A1"))
    win._update_cell_ui()
    # workbook structure: no dialog
    win.activate_action("win.protect-workbook", None)
    yield
    sheets = len(win.workbook.sheets)
    check(
        win.workbook.protection is not None and not win.lookup_action("add-sheet").get_enabled(),
        "workbook structure protected at once",
    )
    win.activate_action("win.add-sheet", None)
    check_eq(len(win.workbook.sheets), sheets, "adding sheets refused")
    win.activate_action("win.protect-workbook", None)
    yield
    check(
        win.workbook.protection is None and win.lookup_action("add-sheet").get_enabled(),
        "workbook unprotected",
    )
    undo_to(win, history_before)
    check(sheet.raw(1, 20) == "" and sheet.protection is None, "undo protection steps")
    yield
    ctx.grid, ctx.sheet = grid, sheet
