# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Row for an editable range."""

from gi.repository import Adw, GObject, Gtk

from ..util.list_entry import ListEntry


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/editable_range_row.ui")
class EditableRangeRow(Adw.ActionRow):
    """`item.value`: index in `sheet.edit_ranges`. Emits "remove"."""

    __gtype_name__ = "ExquiEditableRangeRow"
    __gsignals__ = {"remove": (GObject.SignalFlags.RUN_FIRST, None, ())}

    item = GObject.Property(type=ListEntry)  # bound in Blueprint

    @Gtk.Template.Callback()
    def on_remove(self, _button):
        self.emit("remove")
