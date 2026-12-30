# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell type (number format) menu button; its popover lists the types with an example each."""

from gi.repository import GLib, GObject, Gtk

from ...core.text.formatting import (
    CELL_TYPE_SAMPLES,
    cell_type,
    cell_type_format,
    currency_symbol,
    format_value,
)
from .cell_type_icon import CellTypeIcon


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_row.ui")
class CellTypeRow(Gtk.ListBoxRow):
    __gtype_name__ = "ExquiCellTypeRow"

    type_icon: CellTypeIcon = Gtk.Template.Child()
    example_label: Gtk.Label = Gtk.Template.Child()

    kind = GObject.Property(type=str, default="")
    title = GObject.Property(type=str, default="")
    current = GObject.Property(type=bool, default=False)  # checked: the cell's type

    @Gtk.Template.Callback()
    def check_opacity(self, _image, current: bool) -> float:
        return 1.0 if current else 0.0


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_button.ui")
class CellTypeButton(Gtk.MenuButton):
    __gtype_name__ = "ExquiCellTypeButton"

    popover: Gtk.Popover = Gtk.Template.Child()
    type_icon: CellTypeIcon = Gtk.Template.Child()
    further_entries: Gtk.Box = Gtk.Template.Child()  # below the types

    def rows(self) -> list[CellTypeRow]:
        out = []
        box = self.popover.get_child().get_child()
        if isinstance(box, Gtk.Viewport):
            box = box.get_child()
        child = box.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.ListBox):
                row = child.get_first_child()
                while row is not None:
                    if isinstance(row, CellTypeRow):
                        out.append(row)
                    row = row.get_next_sibling()
            child = child.get_next_sibling()
        return out

    def set_locale(self, loc) -> None:
        """Examples in the locale's conventions (currency, date order)."""
        self.locale = loc
        for row in self.rows():
            sample = CELL_TYPE_SAMPLES.get(row.kind)
            text = ""
            if sample is not None:
                text = format_value(sample, cell_type_format(row.kind, loc), loc).strip()
            row.example_label.set_label(text)
            row.type_icon.props.currency = loc.currency_symbol

    def show_format(self, number_format: str) -> None:
        """Show its type, "Custom" if it has none."""
        kind = cell_type(number_format, self.locale)
        title = _("Custom")  # the menu entry has an ellipsis
        for row in self.rows():
            row.current = row.kind == kind
            if row.current:
                title = row.title
        self.type_icon.props.kind = kind or "custom"
        self.type_icon.props.currency = (
            currency_symbol(number_format, self.locale) or self.locale.currency_symbol
        )
        text = _("Cell Type: {type}").format(type=title)
        self.set_tooltip_text(text)
        self.update_property([Gtk.AccessibleProperty.LABEL], [text])

    def choose(self, kind: str) -> None:
        self.popover.popdown()
        self.activate_action("win.cell-type", GLib.Variant.new_string(kind))

    @Gtk.Template.Callback()
    def on_row_activated(self, _listbox, row):
        self.choose(row.kind)
