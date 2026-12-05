# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Font family and size, background and text color; emits changes."""

from gi.repository import GObject, Gtk

from ..widgets import color_button  # noqa: F401  (registers ExquiColorButton)
from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/font_section.ui")
class FontSection(ToolbarSection):
    __gtype_name__ = "ExquiFontSection"
    SECTION = "font"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
    __gsignals__ = {
        "font-family-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "font-size-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "bg" or "fg"
        "color-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    font_button = Gtk.Template.Child()
    font_size = Gtk.Template.Child()
    bg_color = Gtk.Template.Child()
    fg_color = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def on_font_desc(self, *_args):
        self.emit("font-family-changed")

    @Gtk.Template.Callback()
    def on_font_size(self, *_args):
        self.emit("font-size-changed")

    @Gtk.Template.Callback()
    def on_bg_color(self, *_args):
        self.emit("color-changed", "bg")

    @Gtk.Template.Callback()
    def on_fg_color(self, *_args):
        self.emit("color-changed", "fg")
