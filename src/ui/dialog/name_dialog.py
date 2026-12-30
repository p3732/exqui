# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Add or edit a defined name (range, constant, formula) of the workbook or a sheet."""

from gi.repository import Adw, Gtk

from ...core.editing import book_ops
from ...core.editing.commands import SetName
from ...core.formula import to_formula
from ...core.model import names
from ..util.feedback import mark_error
from .document_dialog import DocumentDialog


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/name_dialog.ui")
class NameDialog(DocumentDialog):
    __gtype_name__ = "ExquiNameDialog"

    name_row: Adw.EntryRow = Gtk.Template.Child()
    ref_row: Adw.EntryRow = Gtk.Template.Child()
    comment_row: Adw.EntryRow = Gtk.Template.Child()
    scope_row: Adw.ComboRow = Gtk.Template.Child()
    save_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, scope=None, defined=None, **kwargs):
        """defined: the name of `scope` (sheet, None: workbook) to edit, None: add one for the
        selection."""
        super().__init__(window, **kwargs)
        self.locale = window.locale
        self.sheet = window.current_sheet()
        grid = window.grid()  # None on chart sheets
        self.row, self.col = grid.selection.active if grid is not None else (0, 0)
        self.scope, self.defined = scope, defined
        self._scopes = [None, *self.workbook.sheets]
        labels = [_("Workbook")] + [s.name for s in self.workbook.sheets]
        self.scope_row.set_model(Gtk.StringList.new(labels))
        if defined is not None:
            self.set_title(_("Edit Name"))
            self.save_button.set_label(_("_Save"))
            self.name_row.set_text(defined.name)
            self.ref_row.set_text(names.definition_text(defined, self.row, self.col, self.locale))
            self.comment_row.set_text(defined.comment)
            self.scope_row.set_selected(self._scopes.index(scope))
        else:
            target = names.target_for_range(self.sheet.name, grid.selection.range)
            self.ref_row.set_text(to_formula(target, self.locale))
        self.on_changed()

    def on_document_changed(self) -> None:
        self.on_changed()

    def _name_problem(self, name: str) -> str | None:
        scope = self._scopes[self.scope_row.get_selected()]
        return book_ops.name_problem(self.workbook, name, scope, self.defined)

    def _parse_inputs(self):
        """(name, target, scope), None if invalid."""
        name = self.name_row.get_text().strip()
        if self._name_problem(name) is not None:
            return None
        try:
            target = names.parse_definition(
                self.ref_row.get_text(), self.sheet.name, self.row, self.col, self.locale
            )
        except ValueError:
            return None
        return name, target, self._scopes[self.scope_row.get_selected()]

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.save_button.set_sensitive(self._parse_inputs() is not None)
        name = self.name_row.get_text().strip()
        mark_error(self.name_row, name and self._name_problem(name) is not None)

    @Gtk.Template.Callback()
    def on_save(self, *_args):
        parsed = self._parse_inputs()
        if parsed is None:
            return
        name, target, scope = parsed
        comment = self.comment_row.get_text().strip()
        if self.defined is None:
            command = SetName(name, target, scope=scope, comment=comment)
        else:
            command = book_ops.edit_name(self.scope, self.defined, name, target, scope, comment)
        self.close()
        if command is not None:
            self.document.execute(command)

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
