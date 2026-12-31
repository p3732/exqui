# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sidebar listing the defined names."""

from gi.repository import Adw, Gio, GObject, Gtk

from ...core.evaluation.evaluator import Context, evaluate
from ...core.formula.nodes import Name
from ...core.model import names
from ...core.text.formatting import format_value
from ..util.lifetime import connect_weak, weak_callback
from ..util.list_entry import ListEntry
from .sidebar import SidebarContent


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/defined_name_row.ui")
class DefinedNameRow(Adw.ActionRow):
    """Item value: (scope, DefinedName). Ranges are activatable. Emits "edit" and "delete"."""

    __gtype_name__ = "ExquiDefinedNameRow"
    __gsignals__ = {name: (GObject.SignalFlags.RUN_FIRST, None, ()) for name in ("edit", "delete")}

    item = GObject.Property(type=ListEntry)  # shown via Blueprint bindings

    @Gtk.Template.Callback()
    def is_range(self, _row, item) -> bool:
        return item is not None and item.value[1].is_range

    @Gtk.Template.Callback()
    def on_edit(self, _button):
        self.emit("edit")

    @Gtk.Template.Callback()
    def on_delete(self, _button):
        self.emit("delete")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/names_sidebar.ui")
class NamesSidebar(SidebarContent):
    """Emits "go-to", "edit" and "delete" with the name's ListEntry."""

    __gtype_name__ = "ExquiNamesSidebar"
    __gsignals__ = {
        name: (GObject.SignalFlags.RUN_FIRST, None, (ListEntry,))
        for name in ("go-to", "edit", "delete")
    }

    add_button: Gtk.Button = Gtk.Template.Child()
    names_list: Gtk.ListBox = Gtk.Template.Child()
    name_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.names_list.bind_model(self.name_entries, weak_callback(self._create_row))

    @Gtk.Template.Callback()
    def page(self, _stack, count: int) -> str:
        return "names" if count else "empty"

    @Gtk.Template.Callback()
    def heading(self, _sidebar, count: int) -> str:
        return _("Names") if count else ""

    def _create_row(self, item: ListEntry) -> DefinedNameRow:
        row = DefinedNameRow(item=item)
        connect_weak(row, "edit", self._on_row_signal, "edit")
        connect_weak(row, "delete", self._on_row_signal, "delete")
        return row

    def _on_row_signal(self, row: DefinedNameRow, signal: str) -> None:
        self.emit(signal, row.item)

    @Gtk.Template.Callback()
    def on_row_activated(self, _listbox, row: DefinedNameRow):
        self.emit("go-to", row.item)

    def show_names(self, workbook, sheet, row: int, col: int, locale) -> None:
        """List all names as seen from a cell. Rows of unchanged ones stay, with focus and
        scroll position."""
        new = [
            ListEntry(defined.name, details, (scope, defined))
            for scope, defined in sorted(
                names.all_names(workbook),
                key=lambda e: (e[1].name.casefold(), "" if e[0] is None else e[0].name),
            )
            for details in [_details(workbook, sheet, row, col, locale, scope, defined)]
        ]
        old = list(self.name_entries)
        start = 0
        while start < min(len(old), len(new)) and _same(old[start], new[start]):
            start += 1
        end = 0
        while end < min(len(old), len(new)) - start and _same(old[-1 - end], new[-1 - end]):
            end += 1
        if len(old) - end > start or len(new) - end > start:
            self.name_entries.splice(start, len(old) - end - start, new[start : len(new) - end])


def _same(a: ListEntry, b: ListEntry) -> bool:
    return a.subtitle == b.subtitle and a.value[0] is b.value[0] and a.value[1] is b.value[1]


def _details(workbook, sheet, row: int, col: int, locale, scope, defined) -> str:
    """Definition, value of constants and formulas, sheet of its scope and comment."""
    text = names.definition_text(defined, row, col, locale)
    if not defined.is_range and names.lookup(workbook, sheet, defined.name) is defined:
        value = evaluate(Name(defined.name), Context(workbook, sheet, row, col))
        if value is not None:
            text += " → " + format_value(value, "General", locale)
    if scope is not None:
        text += " · " + scope.name
    if defined.hidden:  # Excel's hidden names: kept, not in the name box
        text += " · " + _("hidden")
    if defined.comment:
        text += "\n" + defined.comment
    return text
