# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Alerts listing linked workbooks: unreadable ones to open, ones on servers to contact."""

from gi.repository import Adw, Gio, GObject, Gtk

from ..util.list_entry import ListEntry, show_entries


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/linked_file_row.ui")
class LinkedFileRow(Adw.ActionRow):
    __gtype_name__ = "ExquiLinkedFileRow"

    item = GObject.Property(type=ListEntry)  # shown via Blueprint bindings


def _file_row(item: ListEntry) -> LinkedFileRow:
    return LinkedFileRow(item=item)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/external_links_dialog.ui")
class ExternalLinksDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiExternalLinksDialog"

    files_list: Gtk.ListBox = Gtk.Template.Child()
    file_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, files: list[tuple[str, str]], **kwargs):
        """files: (name, path looked up)."""
        super().__init__(**kwargs)
        show_entries(self.file_entries, [ListEntry(name, path) for name, path in files])
        self.files_list.bind_model(self.file_entries, _file_row)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/network_links_dialog.ui")
class NetworkLinksDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiNetworkLinksDialog"

    files_list: Gtk.ListBox = Gtk.Template.Child()
    file_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, files: list[tuple[str, str]], **kwargs):
        """files: (name, network path)."""
        super().__init__(**kwargs)
        show_entries(self.file_entries, [ListEntry(name, path) for name, path in files])
        self.files_list.bind_model(self.file_entries, _file_row)
