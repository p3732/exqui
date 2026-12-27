# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Borders, frozen panes, merging, protection."""

from gi.repository import GObject, Gtk

from ..widgets import border_sample, color_blob, color_button  # noqa: F401  (register types)
from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in cells_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cells_section.ui")
class CellsSection(MenuSection):
    __gtype_name__ = "ExquiCellsSection"

    # of the selected cells
    has_locked = GObject.Property(type=bool, default=False)
    has_unlocked = GObject.Property(type=bool, default=True)

    last_border_button = Gtk.Template.Child()
    borders_button = Gtk.Template.Child()
    borders_popover: Gtk.PopoverMenu = Gtk.Template.Child()
    border_sample = Gtk.Template.Child()
    border_color = Gtk.Template.Child()
    border_blob = Gtk.Template.Child()
    cell_buttons: Gtk.Box = Gtk.Template.Child()
    cell_entries: Gtk.Box = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # HACK: GTK's private menu item cannot show a sample: border_line_row instead
        self._submenu_item = self._first_menu_item(self.borders_popover)
        if self._submenu_item is not None:
            self._submenu_item.set_visible(False)
        self.show_border_line("thin")  # as win.border-line

    @property
    def own_popover(self) -> Gtk.PopoverMenu:
        """The borders menu, for ToolbarSection."""
        return self.borders_popover

    def show_collapsed(self, collapsed: bool) -> None:
        super().show_collapsed(collapsed)
        parent = self.cell_entries if collapsed else self
        if self.cell_buttons.get_parent() is not parent:
            self.cell_buttons.get_parent().remove(self.cell_buttons)
            parent.append(self.cell_buttons)
        self.cell_buttons.set_spacing(0 if collapsed else self.get_spacing())
        popover = None if collapsed else self.borders_popover
        if self.borders_button.get_popover() is not popover:
            self.borders_button.set_popover(popover)
        if collapsed and not self.borders_popover.is_sensitive():
            # HACK: GTK keeps the insensitive state inherited from borders_button
            self.borders_popover.set_sensitive(False)
            self.borders_popover.set_sensitive(True)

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
