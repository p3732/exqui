# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet and workbook protection dialogs (core.model.protection, features.protection_checks)."""

from collections.abc import Sequence
from dataclasses import replace

from gi.repository import Adw, Gio, Gtk

from ...core.base.address import Range
from ...core.editing.commands import SetEditRanges, SetSheetProtection, Transaction
from ...core.editing.sheet_ops import own_protection
from ...core.features import protection_checks
from ...core.model import names
from ...core.model.protection import DEFAULT_ALLOWED, ActionProtection, EditRange, SheetProtection
from ..util.lifetime import connect_weak, weak_callback
from ..util.list_entry import ListEntry, show_entries
from .editable_range_row import EditableRangeRow

SWITCHES = tuple(ActionProtection)  # in switch order


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/protect_dialog.ui")
class ProtectDialog(Adw.Dialog):
    """Sheet protection on/off and permissions beyond editing unlocked cells.
    Changes apply immediately; disabling asks for a password or, with locked cells, to confirm."""

    __gtype_name__ = "ExquiProtectDialog"

    active_row: Adw.SwitchRow = Gtk.Template.Child()
    permissions_group: Adw.PreferencesGroup = Gtk.Template.Child()
    select_locked_cells: Adw.SwitchRow = Gtk.Template.Child()
    select_unlocked_cells: Adw.SwitchRow = Gtk.Template.Child()
    format_cells: Adw.SwitchRow = Gtk.Template.Child()
    format_columns: Adw.SwitchRow = Gtk.Template.Child()
    format_rows: Adw.SwitchRow = Gtk.Template.Child()
    insert_columns: Adw.SwitchRow = Gtk.Template.Child()
    insert_rows: Adw.SwitchRow = Gtk.Template.Child()
    insert_hyperlinks: Adw.SwitchRow = Gtk.Template.Child()
    delete_columns: Adw.SwitchRow = Gtk.Template.Child()
    delete_rows: Adw.SwitchRow = Gtk.Template.Child()
    sort: Adw.SwitchRow = Gtk.Template.Child()
    autofilter: Adw.SwitchRow = Gtk.Template.Child()
    objects: Adw.SwitchRow = Gtk.Template.Child()
    scenarios: Adw.SwitchRow = Gtk.Template.Child()
    pivot_tables: Adw.SwitchRow = Gtk.Template.Child()
    edit_ranges_group: Adw.PreferencesGroup = Gtk.Template.Child()
    edit_range_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, window, sheet, **kwargs):
        super().__init__(**kwargs)
        self.window, self.sheet = window, sheet
        self._loading = True
        current = sheet.protection
        allowed = current.allowed if current is not None else DEFAULT_ALLOWED
        for action in SWITCHES:
            getattr(self, action).set_active(action in allowed)
        self.active_row.set_active(current is not None)
        self.on_active_changed()
        self._loading = False
        self.edit_ranges_group.bind_model(self.edit_range_entries, weak_callback(self._create_row))
        self._fill_edit_ranges()
        self.props.focus_widget = self.active_row

    def _fill_edit_ranges(self) -> None:
        entries = [
            ListEntry(*self._name_and_cells(edit), index)
            for index, edit in enumerate(self.sheet.edit_ranges)
        ]
        show_entries(self.edit_range_entries, entries)

    def _name_and_cells(self, edit: EditRange) -> tuple[str, str]:
        name = protection_checks.edit_range_name(self.window.workbook, self.sheet, edit)
        return name or "", names.ranges_text(edit.ranges)

    def _create_row(self, item: ListEntry) -> EditableRangeRow:
        edit = self.sheet.edit_ranges[item.value]
        row = EditableRangeRow(
            self.window.workbook, self.sheet, item=item, has_password=edit.password is not None
        )
        connect_weak(row, "apply", self._on_apply_range)
        connect_weak(row, "remove", self._on_remove_range)
        return row

    @Gtk.Template.Callback()
    def on_add_range(self, *_args):
        """Add the selection, ready to edit."""
        grid = self.window.grid()
        if grid is None:
            return
        edit = EditRange(
            protection_checks.next_edit_range_name(self.sheet), tuple(grid.selection.ranges)
        )
        self._execute(SetEditRanges(self.sheet, [*self.sheet.edit_ranges, edit]))
        self._fill_edit_ranges()
        row = self.edit_ranges_group.get_row(len(self.sheet.edit_ranges) - 1)
        row.grab_focus()
        row.select_region(0, -1)

    def _on_apply_range(self, row: EditableRangeRow) -> None:
        """Empty text restores the range."""
        edits, index = list(self.sheet.edit_ranges), row.item.value
        ranges = row.typed_ranges() if row.get_text().strip() else edits[index].ranges
        if ranges is None:
            return
        if ranges != edits[index].ranges:
            edits[index] = replace(edits[index], ranges=ranges)
            self._execute(SetEditRanges(self.sheet, edits))
        row.show_range(*self._name_and_cells(edits[index]))

    def _on_remove_range(self, row: EditableRangeRow) -> None:
        index = row.item.value
        kept = [e for i, e in enumerate(self.sheet.edit_ranges) if i != index]
        self._execute(SetEditRanges(self.sheet, kept))
        self._fill_edit_ranges()

    def allowed(self) -> frozenset[ActionProtection]:
        return frozenset(a for a in SWITCHES if getattr(self, a).get_active())

    @Gtk.Template.Callback()
    def on_select_unlocked_changed(self, *_args):
        """Locked cells can only be selected together with unlocked ones."""
        on = self.select_unlocked_cells.get_active()
        if not on:
            self.select_locked_cells.set_active(False)
        self.select_locked_cells.set_sensitive(on)

    @Gtk.Template.Callback()
    def on_active_changed(self, *_args):
        self.permissions_group.set_sensitive(self.active_row.get_active())
        if self._loading:
            return
        current = self.sheet.protection
        if self.active_row.get_active() and current is None:
            # only explicitly locked cells get locked
            new = SheetProtection(self.allowed(), None)
            label = "Protect Sheet"
            self._execute(Transaction(own_protection(self.sheet, new, label), label))
        elif not self.active_row.get_active() and current is not None:
            # may ask (and be refused): resync afterwards
            locked = protection_checks.locked_ranges(self.sheet)
            unprotect(
                self.window,
                current,
                SetSheetProtection(self.sheet, None),
                self._sync_switch,
                locked,
            )

    @Gtk.Template.Callback()
    def on_permission_changed(self, *_args):
        current = self.sheet.protection
        if self._loading or current is None or not self.active_row.get_active():
            return
        allowed = self.allowed()
        if allowed != current.allowed:
            self._execute(SetSheetProtection(self.sheet, replace(current, allowed=allowed)))

    def _execute(self, command) -> None:
        self.window.document.execute(command)  # the window updates from the change

    def _sync_switch(self) -> None:
        self._loading = True
        self.active_row.set_active(self.sheet.protection is not None)
        self.permissions_group.set_sensitive(self.active_row.get_active())
        self._loading = False
        self.window.update_protection_ui()  # e.g. canceled: no model change


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/unprotect_dialog.ui")
class UnprotectDialog(Adw.AlertDialog):
    """Asks for the password before removing a protection."""

    __gtype_name__ = "ExquiUnprotectDialog"

    password_row: Adw.PasswordEntryRow = Gtk.Template.Child()

    def __init__(self, heading: str, **kwargs):
        super().__init__(**kwargs)
        self.set_heading(heading)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/confirm_unprotect_dialog.ui")
class ConfirmUnprotectDialog(Adw.AlertDialog):
    """Confirms removing the protection of `locked` ranges."""

    __gtype_name__ = "ExquiConfirmUnprotectDialog"

    MAX_SHOWN = 3

    def __init__(self, locked: Sequence[Range], **kwargs):
        super().__init__(**kwargs)
        shown = [rng.to_a1() for rng in locked[: self.MAX_SHOWN]]
        if len(locked) > self.MAX_SHOWN:
            shown.append("…")
        self.set_body(
            _(
                "This unlocks all protected cells: {ranges}\n\n"
                "They are locked again when you turn the protection back on."
            ).format(ranges=", ".join(shown))
        )


def unprotect(window, current, command, done=None, locked: Sequence[Range] = ()) -> None:
    """Run `command` (removing `current`), first asking for its password if set (skippable), else
    to confirm if there are `locked` ranges. done() is called afterwards regardless of outcome."""
    if current.password is not None:
        sheet = isinstance(current, SheetProtection)
        dialog = UnprotectDialog(_("Unprotect Sheet") if sheet else _("Unprotect Workbook"))
    elif locked:
        dialog = ConfirmUnprotectDialog(locked)
    else:
        window.document.execute(command)
        if done is not None:
            done()
        return

    def on_response(_dialog, response):
        wrong = (
            response == "unprotect"
            and current.password is not None
            and not current.password.matches(dialog.password_row.get_text())
        )
        if wrong:
            window.toast(_("Incorrect password"))
        elif response in ("unprotect", "skip"):
            window.document.execute(command)
        if done is not None:
            done()

    dialog.connect("response", on_response)
    dialog.present(window)
