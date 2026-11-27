"""Sheet and workbook protection dialogs (core.protection)."""

from dataclasses import replace

from gi.repository import Adw, Gtk

from ...core.editing.commands import SetEditRanges, SetSheetProtection, Transaction
from ...core.editing.sheet_ops import own_protection
from ...core.features import protection
from ...core.features.protection import SheetProtection

# switch order
SWITCHES = (
    "select_locked_cells",
    "select_unlocked_cells",
    "format_cells",
    "format_columns",
    "format_rows",
    "insert_columns",
    "insert_rows",
    "insert_hyperlinks",
    "delete_columns",
    "delete_rows",
    "sort",
    "autofilter",
    "objects",
    "scenarios",
    "pivot_tables",
)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/protect_dialog.ui")
class ProtectDialog(Adw.Dialog):
    """Sheet protection on/off and permissions beyond editing unlocked cells.
    Changes apply immediately; disabling a password protection asks for it."""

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

    def __init__(self, window, sheet, **kwargs):
        super().__init__(**kwargs)
        self.window, self.sheet = window, sheet
        self._loading = True
        current = sheet.protection
        allowed = current.allowed if current is not None else protection.DEFAULT_ALLOWED
        for action in SWITCHES:
            getattr(self, action).set_active(action in allowed)
        self.active_row.set_active(current is not None)
        # locked cell ranges need the protection: it stays on
        locked = protection.locked_ranges(sheet)
        if locked:
            shown = ", ".join(rng.to_a1() for rng in locked[:3])
            if len(locked) > 3:
                shown += ", …"
            self.active_row.set_active(True)
            self.active_row.set_sensitive(False)
            self.active_row.set_subtitle(
                _("Stays on while cells are locked: {ranges}").format(ranges=shown)
            )
        self.on_active_changed()
        self._loading = False
        self._range_rows: list[Adw.ActionRow] = []
        self._fill_edit_ranges()
        self.props.focus_widget = self.active_row

    def _fill_edit_ranges(self) -> None:
        for row in self._range_rows:
            self.edit_ranges_group.remove(row)
        self._range_rows = []
        for index, edit in enumerate(self.sheet.edit_ranges):
            cells = ", ".join(rng.to_a1() for rng in edit.ranges)
            row = Adw.ActionRow(title=edit.name, use_markup=False)
            row.set_subtitle(
                _("{cells} · asks before the first change").format(cells=cells)
                if edit.password is not None
                else cells
            )
            remove = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=_("Remove"),
                valign=Gtk.Align.CENTER,
                css_classes=["flat"],
            )
            remove.connect("clicked", self._on_remove_range, index)
            row.add_suffix(remove)
            self.edit_ranges_group.add(row)
            self._range_rows.append(row)

    @Gtk.Template.Callback()
    def on_add_range(self, *_args):
        grid = self.window.grid()
        if grid is None:
            return
        edit = protection.EditRange(
            protection.next_edit_range_name(self.sheet), (grid.selection.range,)
        )
        self._execute(SetEditRanges(self.sheet, [*self.sheet.edit_ranges, edit]))
        self._fill_edit_ranges()

    def _on_remove_range(self, _button, index: int) -> None:
        kept = [e for i, e in enumerate(self.sheet.edit_ranges) if i != index]
        self._execute(SetEditRanges(self.sheet, kept))
        self._fill_edit_ranges()

    def allowed(self) -> frozenset[str]:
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
            # may ask for a password (and fail): resync afterwards
            unprotect(self.window, current, SetSheetProtection(self.sheet, None), self._sync_switch)

    @Gtk.Template.Callback()
    def on_permission_changed(self, *_args):
        current = self.sheet.protection
        if self._loading or current is None or not self.active_row.get_active():
            return
        # actions without a switch stay as they are
        allowed = (current.allowed - frozenset(SWITCHES)) | self.allowed()
        if allowed != current.allowed:
            self._execute(SetSheetProtection(self.sheet, replace(current, allowed=allowed)))

    def _execute(self, command) -> None:
        self.window.workbook.execute(command)  # the window updates from the change

    def _sync_switch(self) -> None:
        self._loading = True
        self.active_row.set_active(self.sheet.protection is not None)
        self.permissions_group.set_sensitive(self.active_row.get_active())
        self._loading = False
        self.window.update_protection_ui()  # e.g. password prompt cancelled: no model change


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/unprotect_dialog.ui")
class UnprotectDialog(Adw.AlertDialog):
    """Asks for the password before removing a protection."""

    __gtype_name__ = "ExquiUnprotectDialog"

    password_row: Adw.PasswordEntryRow = Gtk.Template.Child()

    def __init__(self, heading: str, **kwargs):
        super().__init__(**kwargs)
        self.set_heading(heading)


def unprotect(window, current, command, done=None) -> None:
    """Run `command` (removing `current`), first asking for its password if set
    (skippable). done() is called afterwards regardless of outcome."""
    if current.password is None:
        window.workbook.execute(command)
        if done is not None:
            done()
        return
    sheet = isinstance(current, SheetProtection)
    dialog = UnprotectDialog(_("Unprotect Sheet") if sheet else _("Unprotect Workbook"))

    def answer(response):
        if response == "skip":
            window.workbook.execute(command)
        elif response == "unprotect":
            if current.password.matches(dialog.password_row.get_text()):
                window.workbook.execute(command)
            else:
                window.toast(_("Incorrect password"))

    def on_response(_dialog, response):
        answer(response)
        if done is not None:
            done()

    dialog.connect("response", on_response)
    dialog.present(window)
