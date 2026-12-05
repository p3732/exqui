# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Tables, filters, sorting, validation."""

from gi.repository import Gtk

from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/data_section.ui")
class DataSection(ToolbarSection):
    __gtype_name__ = "ExquiDataSection"
    SECTION = "data"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
