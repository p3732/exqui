# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Font family and size, background and text color; emits changes."""

from gi.repository import GObject, Gtk, Pango

from ...core.base.values import format_general
from ...core.model.sheet import Style
from ..util import color_conversion
from ..widgets import color_button, font_button  # noqa: F401  (used in font_section.blp)
from .menu_section import MenuSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/font_section.ui")
class FontSection(MenuSection):
    __gtype_name__ = "ExquiFontSection"

    __gsignals__ = {
        "font-family-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "font-size-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "bg" or "fg"
        "color-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    size_row: Gtk.Box = Gtk.Template.Child()
    font_row: Gtk.Box = Gtk.Template.Child()
    font_button = Gtk.Template.Child()
    font_size = Gtk.Template.Child()
    bg_color = Gtk.Template.Child()
    fg_color = Gtk.Template.Child()

    def show_collapsed(self, collapsed: bool) -> None:
        super().show_collapsed(collapsed)
        row = self.size_row if collapsed else self.font_row
        if self.font_size.get_parent() is not row:
            self.font_size.get_parent().remove(self.font_size)
            row.append(self.font_size)
        if collapsed:
            self.font_button.add_css_class("flat")
            self.font_size.remove_css_class("exqui-compact-spin")
        else:
            self.font_button.remove_css_class("flat")
            self.font_size.add_css_class("exqui-compact-spin")

    @Gtk.Template.Callback()
    def color_tooltip(self, _section, title: str, collapsed: bool) -> str | None:
        return None if collapsed else title

    def show_style(self, style: Style, base: Pango.FontDescription) -> None:
        """`base`: default cell font in points."""
        self.font_button.props.family = style.font or base.get_family()
        self.font_size.set_value(style.font_size or base.get_size() / Pango.SCALE)
        # unset (None): plain icon instead of a color blob
        self.bg_color.set_rgba(color_conversion.rgba(style.bg))
        self.fg_color.set_rgba(color_conversion.rgba(style.fg))

    def overview(self) -> list[tuple[str, object]]:
        """Font size with an icon matching the cell's colors."""
        size = format_general(self.font_size.get_value())
        colors = self.bg_color.get_rgba(), self.fg_color.get_rgba()
        return [("blob", ("exqui-font-size-symbolic", *colors)), ("text", size)]

    @Gtk.Template.Callback()
    def on_font_family(self, *_args):
        self.emit("font-family-changed")

    @Gtk.Template.Callback()
    def on_font_size(self, *_args):
        self.emit("font-size-changed")

    @Gtk.Template.Callback()
    def on_font_size_key(self, spin, _scroll):
        # the window moves the focus to the grid, where the next Up or Down selects a cell
        spin.grab_focus()

    @Gtk.Template.Callback()
    def on_bg_color(self, *_args):
        self.emit("color-changed", "bg")

    @Gtk.Template.Callback()
    def on_fg_color(self, *_args):
        self.emit("color-changed", "fg")
