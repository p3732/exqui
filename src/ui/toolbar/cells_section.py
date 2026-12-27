# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Borders, frozen panes, merging, protection."""

from gi.repository import Gtk

from ..widgets import border_sample, color_blob, color_button  # noqa: F401  (register types)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cells_section.ui")
class CellsSection(Gtk.Box):
    __gtype_name__ = "ExquiCellsSection"

    last_border_button = Gtk.Template.Child()
    borders_button = Gtk.Template.Child()
    borders_popover: Gtk.PopoverMenu = Gtk.Template.Child()
    border_sample = Gtk.Template.Child()
    border_color = Gtk.Template.Child()
    border_blob = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # HACK: GTK's private menu item cannot show a sample: border_line_row instead
        self._submenu_item = self._first_menu_item(self.borders_popover)
        if self._submenu_item is not None:
            self._submenu_item.set_visible(False)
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
        self.border_sample.props.line = line
        self.borders_popover.set_property("visible-submenu", "main")

    def _first_menu_item(self, widget: Gtk.Widget) -> Gtk.Widget | None:
        if widget.get_css_name() == "modelbutton":
            return widget
        child = widget.get_first_child()
        while child is not None:
            if (item := self._first_menu_item(child)) is not None:
                return item
            child = child.get_next_sibling()
        return None

    @Gtk.Template.Callback()
    def on_border_line_row(self, *_args):
        if self._submenu_item is not None:
            self._submenu_item.emit("clicked")

    @Gtk.Template.Callback()
    def on_border_color_changed(self, *_args):
        self.border_blob.show_color(*self.border_color.content())

    @Gtk.Template.Callback()
    def on_border_color_reset(self, *_args):
        self.border_color.set_rgba(None)
