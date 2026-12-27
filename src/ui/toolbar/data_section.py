# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Tables, filters, sorting, validation."""

from gi.repository import GObject, Gtk

from .menu_section import MenuSection
from .section_button import SectionButton


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/data_section.ui")
class DataSection(MenuSection):
    __gtype_name__ = "ExquiDataSection"

    table_button: SectionButton = Gtk.Template.Child()

    in_table = GObject.Property(type=bool, default=False)  # the active cell

    @Gtk.Template.Callback()
    def table_title(self, _section, in_table: bool) -> str:
        return _("Table Options") if in_table else _("Create Table")
