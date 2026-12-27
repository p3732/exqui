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
    borders_popover: Gtk.PopoverMenu = Gtk.Template.Child()
    border_lines: Gtk.Box = Gtk.Template.Child()  # CheckButton each
    border_color = Gtk.Template.Child()
    border_blob = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.show_border_line("thin")  # as win.border-line

    def overview(self, frozen: bool, merged: bool, locked: bool) -> list[tuple[str, object]]:
        icons = {
            "exqui-freeze-panes-symbolic": frozen,
            "exqui-merge-cells-symbolic": merged,
            "exqui-lock-symbolic": locked,
        }
        return [("icon", name) for name, on in icons.items() if on]

    def show_border_line(self, line: str) -> None:
        """Also leaves the submenu with the line styles."""
        button = self.border_lines.get_first_child()
        while button.get_action_target_value().get_string() != line:
            button = button.get_next_sibling()
        # HACK: text of GTK's private menu item; changing the menu model instead would
        # rebuild the submenu and also change its title
        row = self._submenu_row(self.borders_popover)
        if row is not None:
            row.set_property("text", button.get_label().replace("_", ""))
        self.borders_popover.set_property("visible-submenu", "main")

    def _submenu_row(self, widget: Gtk.Widget) -> Gtk.Widget | None:
        """First menu item: opens the line styles."""
        if widget.get_css_name() == "modelbutton":
            return widget
        child = widget.get_first_child()
        while child is not None:
            if (row := self._submenu_row(child)) is not None:
                return row
            child = child.get_next_sibling()
        return None

    @Gtk.Template.Callback()
    def on_border_color_changed(self, *_args):
        self.border_blob.show_color(*self.border_color.content())

    @Gtk.Template.Callback()
    def on_border_color_reset(self, *_args):
        self.border_color.set_rgba(None)
