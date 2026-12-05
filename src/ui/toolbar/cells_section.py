# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Borders, frozen panes, merging, protection."""

from gi.repository import Gtk

from ..widgets import color_button  # noqa: F401  (registers ExquiColorButton)
from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cells_section.ui")
class CellsSection(ToolbarSection):
    __gtype_name__ = "ExquiCellsSection"
    SECTION = "border"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
    last_border_button = Gtk.Template.Child()
    borders_button = Gtk.Template.Child()
    borders_popover = Gtk.Template.Child()
    border_color = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def on_border_color_clicked(self, *_args):
        # the menu would cover the color chooser
        self.borders_popover.popdown()

    @Gtk.Template.Callback()
    def on_border_color_reset(self, *_args):
        self.border_color.set_rgba(None)
