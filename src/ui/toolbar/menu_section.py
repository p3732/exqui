# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import GObject, Gtk


class MenuSection(Gtk.Box):
    """This becomes a menu while collapsed. Templates of subclasses have to bind `in-menu` of their
    buttons to `collapsed`."""

    __gtype_name__ = "ExquiMenuSection"

    POPOVER_STYLES = ("menu", "exqui-button-menu")

    collapsed = GObject.Property(type=bool, default=False)

    def show_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.set_orientation(Gtk.Orientation.VERTICAL if collapsed else Gtk.Orientation.HORIZONTAL)
