from gi.repository import Adw, GLib, Gtk

from ...core.editing import book_ops
from ...core.editing.commands import SetName
from ...core.features import names
from ...core.features.names import target_for_range
from ...core.formula import to_formula
from ...core.formula.evaluator import Context, evaluate
from ...core.formula.nodes import Name
from ...core.presentation.formatting import format_value
from ..feedback import mark_error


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


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/names_dialog.ui")
class NamesDialog(Adw.Dialog):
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
    list_group: Adw.PreferencesGroup = Gtk.Template.Child()
    empty_group: Adw.PreferencesGroup = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.workbook = window.workbook
        self.locale = window.locale
        grid = window.grid()
        self.sheet = grid.sheet
        self.row, self.col = grid.selection.active
        # (scope, DefinedName) being edited; None for a new name
        self.editing = None
        self._scopes: list = []
        self._fill_scopes()
        self._new_definition(grid.selection.range)
        self._listener = self.workbook.connect("changed", lambda _wb, _cs: self._refresh())
        self._refresh()

    @Gtk.Template.Callback()
    def on_closed(self, *_args):
        self.workbook.disconnect(self._listener)

    def _fill_scopes(self) -> None:
        self._scopes = [None, *self.workbook.sheets]
        labels = ["Workbook"] + [s.name for s in self.workbook.sheets]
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
        self.names_list.remove_all()
        entries = sorted(
            names.all_names(self.workbook),
            key=lambda e: (e[1].name.casefold(), "" if e[0] is None else e[0].name),
        )
        for scope, defined in entries:
            scope_label = _("Workbook") if scope is None else scope.name
            details = f"{self._definition(defined)}{self._preview(defined)} · {scope_label}"
            if defined.hidden:  # Excel's hidden names: kept, not in the name box
                details += " · " + _("hidden")
            if defined.comment:
                details += "\n" + defined.comment
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(defined.name),
                subtitle=GLib.markup_escape_text(details),
                subtitle_selectable=True,
            )
            if defined.is_range:
                goto = Gtk.Button(
                    icon_name="find-location-symbolic",
                    valign=Gtk.Align.CENTER,
                    tooltip_text=_("Go To"),
                    css_classes=["flat"],
                )
                goto.connect("clicked", self._on_goto, defined)
                row.add_suffix(goto)
            edit = Gtk.Button(
                icon_name="document-edit-symbolic",
                valign=Gtk.Align.CENTER,
                tooltip_text="Edit",
                css_classes=["flat"],
            )
            edit.connect("clicked", self._on_edit, scope, defined)
            delete = Gtk.Button(
                icon_name="user-trash-symbolic",
                valign=Gtk.Align.CENTER,
                tooltip_text="Delete",
                css_classes=["flat"],
            )
            delete.connect("clicked", self._on_delete, scope, defined)
            row.add_suffix(edit)
            row.add_suffix(delete)
            self.names_list.append(row)
        has_names = bool(entries)
        self.list_group.set_visible(has_names)
        self.empty_group.set_visible(not has_names)
        self.on_changed()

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
            self.workbook.execute(SetName(name, target, scope=scope, comment=self._comment()))
        else:
            old_scope, old = self.editing
            command = book_ops.edit_name(old_scope, old, name, target, scope, self._comment())
            if command is not None:
                self.workbook.execute(command)
            self._stop_editing()
        self.name_row.set_text("")
        self._new_definition(self.window.grid().selection.range)

    def _on_edit(self, _button, scope, defined):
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

    def _on_goto(self, _button, defined):
        self.window.goto_name(defined.name, defined)
        self.close()

    def _on_delete(self, _button, scope, defined):
        if self.editing is not None and self.editing[1] is defined:
            self.on_cancel_edit()
        self.workbook.execute(SetName(defined.name, None, "Delete Name", scope))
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
