# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formatting toolbar: undo/redo, clear style, collapsible sections."""

from gi.repository import GObject, Gtk

from .alignment_section import AlignmentSection
from .cells_section import CellsSection
from .data_section import DataSection  # noqa: F401  (used in toolbar.blp)
from .font_section import FontSection
from .insert_section import InsertSection  # noqa: F401  (used in toolbar.blp)
from .numbers_section import NumbersSection  # noqa: F401  (used in toolbar.blp)
from .section import ToolbarSection
from .section_menu_entry import SectionMenuEntry  # noqa: F401  (used in toolbar.blp)
from .text_style_section import TextStyleSection  # noqa: F401  (used in toolbar.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/toolbar.ui")
class Toolbar(Gtk.Box):
    __gtype_name__ = "ExquiToolbar"
    __gsignals__ = {
        # from the font section
        "font-family-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "font-size-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "bg" or "fg"
        "color-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    # sections, each can be hidden
    edit_group: ToolbarSection = Gtk.Template.Child()
    alignment_group: ToolbarSection = Gtk.Template.Child()
    numbers_group: ToolbarSection = Gtk.Template.Child()
    borders_group: ToolbarSection = Gtk.Template.Child()
    data_group: ToolbarSection = Gtk.Template.Child()
    insert_group: ToolbarSection = Gtk.Template.Child()
    font_group: ToolbarSection = Gtk.Template.Child()
    # section contents with controls the window uses
    alignment: AlignmentSection = Gtk.Template.Child()
    cells: CellsSection = Gtk.Template.Child()
    font: FontSection = Gtk.Template.Child()
    hide_note_button = Gtk.Template.Child()
    menu_entries: Gtk.Box = Gtk.Template.Child()  # SectionMenuEntry each

    def sections(self) -> list[ToolbarSection]:
        return [
            self.edit_group,
            self.alignment_group,
            self.numbers_group,
            self.borders_group,
            self.data_group,
            self.insert_group,
            self.font_group,
        ]

    def close_popovers(self) -> None:
        for section in self.sections():
            section.popover.popdown()

    @Gtk.Template.Callback()
    def on_font_family(self, *_args):
        self.emit("font-family-changed")

    @Gtk.Template.Callback()
    def on_font_size(self, *_args):
        self.emit("font-size-changed")

    @Gtk.Template.Callback()
    def on_color(self, _section, role: str):
        self.emit("color-changed", role)
