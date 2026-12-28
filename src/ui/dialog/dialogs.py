# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Adw, Gio, GObject, Gtk

from ...core.editing import book_ops
from ...core.editing.commands import SetName
from ...core.evaluation.evaluator import Context, evaluate
from ...core.formula import to_formula
from ...core.formula.nodes import Name
from ...core.model import names
from ...core.model.names import target_for_range
from ...core.text.formatting import format_value
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak, weak_callback
from ..util.list_entry import ListEntry, show_entries
from .document_dialog import DocumentDialog


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/preferences_dialog.ui")
class PreferencesDialog(Adw.PreferencesDialog):
    """App settings, changed by actions of the window it is presented on."""

    __gtype_name__ = "ExquiPreferencesDialog"


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/rename_dialog.ui")
class RenameDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiRenameDialog"

    entry: Gtk.Entry = Gtk.Template.Child()

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.entry.set_text(name)

    @property
    def name(self) -> str:
        return self.entry.get_text().strip()


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/save_changes_dialog.ui")
class SaveChangesDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiSaveChangesDialog"


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/csv_save_dialog.ui")
class CsvSaveDialog(Adw.AlertDialog):
    """Confirms a CSV save that loses parts of the workbook."""

    __gtype_name__ = "ExquiCsvSaveDialog"

    def __init__(self, name: str, lost: list[str], **kwargs):
        super().__init__(**kwargs)
        items = "\n".join(f"• {item}" for item in lost)
        self.set_body(
            _(
                "“{name}” is a CSV file, which holds only the cell contents of one sheet. Saving it loses:"
            ).format(name=name)
            + "\n\n"
            + items
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/file_changed_dialog.ui")
class FileChangedDialog(Adw.AlertDialog):
    """Asks before a save replaces changes another program made to the file."""

    __gtype_name__ = "ExquiFileChangedDialog"

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{name}” was changed by another program since it was opened or saved. Overwriting it loses those changes."
            ).format(name=name)
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/reload_dialog.ui")
class ReloadDialog(Adw.AlertDialog):
    """Confirms discarding unsaved changes on reload."""

    __gtype_name__ = "ExquiReloadDialog"

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{name}” was changed by another program. Reloading it discards your unsaved changes."
            ).format(name=name)
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/defined_name_row.ui")
class DefinedNameRow(Adw.ActionRow):
    """Item value: (scope, DefinedName). Emits "go-to", "edit" and "delete"."""

    __gtype_name__ = "ExquiDefinedNameRow"
    __gsignals__ = {
        name: (GObject.SignalFlags.RUN_FIRST, None, ()) for name in ("go-to", "edit", "delete")
    }

    item = GObject.Property(type=ListEntry)  # shown via Blueprint bindings

    @Gtk.Template.Callback()
    def is_range(self, _row, item) -> bool:
        return item is not None and item.value[1].is_range

    @Gtk.Template.Callback()
    def on_go_to(self, _button):
        self.emit("go-to")

    @Gtk.Template.Callback()
    def on_edit(self, _button):
        self.emit("edit")

    @Gtk.Template.Callback()
    def on_delete(self, _button):
        self.emit("delete")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/names_dialog.ui")
class NamesDialog(DocumentDialog):
    """Workbook- and sheet-scoped names (ranges, constants, formulas)."""

    __gtype_name__ = "ExquiNamesDialog"

    edit_group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    ref_row: Adw.EntryRow = Gtk.Template.Child()
    scope_row: Adw.ComboRow = Gtk.Template.Child()
    comment_row: Adw.EntryRow = Gtk.Template.Child()
    add_button: Gtk.Button = Gtk.Template.Child()
    cancel_edit_button: Gtk.Button = Gtk.Template.Child()
    names_list: Gtk.ListBox = Gtk.Template.Child()
    list_group: Adw.PreferencesGroup = Gtk.Template.Child()  # shown while there are entries
    empty_group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(window, **kwargs)
        self.locale = window.locale
        grid = window.grid()
        self.sheet = grid.sheet
        self.row, self.col = grid.selection.active
        # (scope, DefinedName) being edited; None for a new name
        self.editing = None
        self._scopes: list = []
        self._fill_scopes()
        self._new_definition(grid.selection.range)
        self.names_list.bind_model(self.name_entries, weak_callback(self._create_row))
        self._refresh()

    def on_document_changed(self) -> None:
        self._refresh()

    def _fill_scopes(self) -> None:
        self._scopes = [None, *self.workbook.sheets]
        labels = [_("Workbook")] + [s.name for s in self.workbook.sheets]
        self.scope_row.set_model(Gtk.StringList.new(labels))

    def _scope(self):
        index = self.scope_row.get_selected()
        return self._scopes[index] if 0 <= index < len(self._scopes) else None

    def _new_definition(self, rng) -> None:
        target = target_for_range(self.sheet.name, rng)
        self.ref_row.set_text(to_formula(target, self.locale))
        self.scope_row.set_selected(0)
        self.comment_row.set_text("")

    def _comment(self) -> str:
        return self.comment_row.get_text().strip()

    def _definition(self, defined) -> str:
        return names.definition_text(defined, self.row, self.col, self.locale)

    def _preview(self, defined) -> str:
        """ " → value" of a constant/formula name at the active cell; "" otherwise."""
        if defined.is_range:
            return ""
        ctx = Context(self.workbook, self.sheet, self.row, self.col)
        value = evaluate(Name(defined.name), ctx) if self._visible(defined) else None
        if value is None:
            return ""
        return " → " + format_value(value, "General", self.locale)

    def _visible(self, defined) -> bool:
        return names.lookup(self.workbook, self.sheet, defined.name) is defined

    # --------------------------------------------------------------- list

    def _refresh(self):
        entries = []
        for scope, defined in sorted(
            names.all_names(self.workbook),
            key=lambda e: (e[1].name.casefold(), "" if e[0] is None else e[0].name),
        ):
            scope_label = _("Workbook") if scope is None else scope.name
            details = f"{self._definition(defined)}{self._preview(defined)} · {scope_label}"
            if defined.hidden:  # Excel's hidden names: kept, not in the name box
                details += " · " + _("hidden")
            if defined.comment:
                details += "\n" + defined.comment
            entries.append(ListEntry(defined.name, details, (scope, defined)))
        show_entries(self.name_entries, entries)
        self.on_changed()

    def _create_row(self, item: ListEntry) -> DefinedNameRow:
        row = DefinedNameRow(item=item)
        connect_weak(row, "go-to", self._on_go_to)
        connect_weak(row, "edit", self._on_edit)
        connect_weak(row, "delete", self._on_delete)
        return row

    # ------------------------------------------------------ define / edit

    def _name_problem(self, name: str, scope) -> str | None:
        editing = self.editing[1] if self.editing is not None else None
        return book_ops.name_problem(self.workbook, name, scope, editing)

    def _parse_inputs(self):
        name = self.name_row.get_text().strip()
        scope = self._scope()
        if self._name_problem(name, scope) is not None:
            return None
        try:
            target = names.parse_definition(
                self.ref_row.get_text(), self.sheet.name, self.row, self.col, self.locale
            )
        except ValueError:
            return None
        return name, target, scope

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.add_button.set_sensitive(self._parse_inputs() is not None)
        name = self.name_row.get_text().strip()
        mark_error(self.name_row, name and self._name_problem(name, self._scope()) is not None)

    @Gtk.Template.Callback()
    def on_define(self, *_args):
        parsed = self._parse_inputs()
        if parsed is None:
            return
        name, target, scope = parsed
        if self.editing is None:
            self.document.execute(SetName(name, target, scope=scope, comment=self._comment()))
        else:
            old_scope, old = self.editing
            command = book_ops.edit_name(old_scope, old, name, target, scope, self._comment())
            if command is not None:
                self.document.execute(command)
            self._stop_editing()
        self.name_row.set_text("")
        self._new_definition(self.window.grid().selection.range)

    def _on_edit(self, row: DefinedNameRow) -> None:
        self.edit(*row.item.value)

    def edit(self, scope, defined) -> None:
        """Load `defined` (of `scope`) into the fields; saving replaces it."""
        self.editing = (scope, defined)
        self.edit_group.set_title(_("Edit Name"))
        self.add_button.set_label(_("_Save"))
        self.cancel_edit_button.set_visible(True)
        self.name_row.set_text(defined.name)
        self.ref_row.set_text(self._definition(defined))
        self.scope_row.set_selected(self._scopes.index(scope) if scope in self._scopes else 0)
        self.comment_row.set_text(defined.comment)
        self.name_row.grab_focus()

    def _stop_editing(self):
        self.editing = None
        self.edit_group.set_title(_("New Name"))
        self.add_button.set_label(_("_Add Name"))
        self.cancel_edit_button.set_visible(False)

    @Gtk.Template.Callback()
    def on_cancel_edit(self, *_args):
        self._stop_editing()
        self.name_row.set_text("")
        self._new_definition(self.window.grid().selection.range)

    def _on_go_to(self, row: DefinedNameRow) -> None:
        defined = row.item.value[1]
        self.window.goto_name(defined.name, defined)
        self.close()

    def _on_delete(self, row: DefinedNameRow) -> None:
        scope, defined = row.item.value
        if self.editing is not None and self.editing[1] is defined:
            self.on_cancel_edit()
        self.document.execute(SetName(defined.name, None, "Delete Name", scope))
        self.window.toast(_("Deleted name “{name}” (Ctrl+Z to undo)").format(name=defined.name))


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/import_report_dialog.ui")
class ImportReportDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiImportReportDialog"

    details: Gtk.Label = Gtk.Template.Child()

    def __init__(self, filename: str, report, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{filename}” uses features Exqui does not support yet. The rest of the file was opened; saving creates an Exqui workbook and leaves the original file unchanged."
            ).format(filename=filename)
        )
        lines = [f"• {what}: {n}" for what, n in report.skipped.most_common()]
        self.details.set_label("\n".join(lines))
