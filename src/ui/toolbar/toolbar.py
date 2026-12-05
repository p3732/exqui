# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formatting toolbar: undo/redo, clear style, collapsible sections."""

from gi.repository import GObject, Gtk

from .alignment_section import AlignmentSection
from .cells_section import CellsSection
from .data_section import DataSection
from .font_section import FontSection
from .insert_section import InsertSection
from .numbers_section import NumbersSection
from .section import ToolbarSection
from .text_style_section import TextStyleSection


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

    # each can be hidden
    edit_group: TextStyleSection = Gtk.Template.Child()
    alignment_group: AlignmentSection = Gtk.Template.Child()
    numbers_group: NumbersSection = Gtk.Template.Child()
    borders_group: CellsSection = Gtk.Template.Child()
    data_group: DataSection = Gtk.Template.Child()
    insert_group: InsertSection = Gtk.Template.Child()
    font_group: FontSection = Gtk.Template.Child()
    hide_note_button = Gtk.Template.Child()

    # win.collapse-<section>-buttons -> attribute
    SECTIONS = {
        section.SECTION: name
        for section, name in (
            (TextStyleSection, "edit_group"),
            (AlignmentSection, "alignment_group"),
            (NumbersSection, "numbers_group"),
            (CellsSection, "borders_group"),
            (DataSection, "data_group"),
            (InsertSection, "insert_group"),
            (FontSection, "font_group"),
        )
    }

    def section(self, section: str) -> ToolbarSection:
        return getattr(self, self.SECTIONS[section])

    @Gtk.Template.Callback()
    def on_font_family(self, *_args):
        self.emit("font-family-changed")

    @Gtk.Template.Callback()
    def on_font_size(self, *_args):
        self.emit("font-size-changed")

    @Gtk.Template.Callback()
    def on_color(self, _section, role: str):
        self.emit("color-changed", role)
