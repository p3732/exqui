# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Charts, images, links, notes."""

from gi.repository import GObject, Gtk

from .section_button import SectionButton  # noqa: F401  (used in insert_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/insert_section.ui")
class InsertSection(Gtk.Box):
    __gtype_name__ = "ExquiInsertSection"

    POPOVER_STYLES = ("menu", "exqui-button-menu")

    collapsed = GObject.Property(type=bool, default=False)

    def show_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.set_orientation(Gtk.Orientation.VERTICAL if collapsed else Gtk.Orientation.HORIZONTAL)
