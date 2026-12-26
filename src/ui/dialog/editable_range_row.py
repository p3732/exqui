# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Entry row for an editable range."""

from gi.repository import Adw, GObject, Gtk

from ...core.base.address import Range
from ...core.model import names
from ..util.feedback import mark_error
from ..util.list_entry import ListEntry


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/editable_range_row.ui")
class EditableRangeRow(Adw.EntryRow):
    """`item.value`: index in `sheet.edit_ranges`. Emits "remove"."""

    __gtype_name__ = "ExquiEditableRangeRow"
    __gsignals__ = {"remove": (GObject.SignalFlags.RUN_FIRST, None, ())}

    # bound in Blueprint
    item = GObject.Property(type=ListEntry)
    has_password = GObject.Property(type=bool, default=False)

    def __init__(self, workbook, sheet, **kwargs):
        self.workbook, self.sheet = workbook, sheet
        super().__init__(**kwargs)

    def typed_ranges(self) -> tuple[Range, ...] | None:
        """None if invalid."""
        try:
            return names.parse_ranges(self.workbook, self.sheet, self.get_text())
        except ValueError:
            return None

    def show_range(self, name: str, cells: str) -> None:
        self.set_show_apply_button(False)  # or this change shows it
        self.item.title, self.item.subtitle = name, cells
        self.set_show_apply_button(True)
        self.set_position(-1)

    @Gtk.Template.Callback()
    def shown_title(self, _row, text: str, name: str) -> str:
        if not text:
            return _("Enter Range")
        return name or _("Unnamed Range")

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        mark_error(self, bool(self.get_text().strip()) and self.typed_ranges() is None)

    @Gtk.Template.Callback()
    def on_remove(self, _button):
        self.emit("remove")
