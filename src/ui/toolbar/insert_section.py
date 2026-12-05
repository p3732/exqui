# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Charts, images, links, notes."""

from gi.repository import Gtk

from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/insert_section.ui")
class InsertSection(ToolbarSection):
    __gtype_name__ = "ExquiInsertSection"
    SECTION = "insert"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
