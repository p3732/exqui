# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Borders, frozen panes, merging, protection."""

from gi.repository import Gtk

from ..widgets import color_blob, color_button  # noqa: F401  (register ExquiColor*)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cells_section.ui")
class CellsSection(Gtk.Box):
    __gtype_name__ = "ExquiCellsSection"

    last_border_button = Gtk.Template.Child()
    borders_button = Gtk.Template.Child()
    border_color = Gtk.Template.Child()
    border_blob = Gtk.Template.Child()

    def overview(self, frozen: bool, merged: bool, locked: bool) -> list[tuple[str, object]]:
        icons = {
            "exqui-freeze-panes-symbolic": frozen,
            "exqui-merge-cells-symbolic": merged,
            "exqui-lock-symbolic": locked,
        }
        return [("icon", name) for name, on in icons.items() if on]

    @Gtk.Template.Callback()
    def on_border_color_changed(self, *_args):
        self.border_blob.show_color(*self.border_color.content())

    @Gtk.Template.Callback()
    def on_border_color_reset(self, *_args):
        self.border_color.set_rgba(None)
