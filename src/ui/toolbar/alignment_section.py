# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Horizontal and vertical alignment, wrapping."""

from gi.repository import Gtk

from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/alignment_section.ui")
class AlignmentSection(ToolbarSection):
    __gtype_name__ = "ExquiAlignmentSection"
    SECTION = "alignment"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
    valign_button = Gtk.Template.Child()
    valign_popover = Gtk.Template.Child()

    VALIGN = {
        "top": ("exqui-valign-top-symbolic", "Top"),
        "center": ("exqui-valign-center-symbolic", "Middle"),
        "bottom": ("exqui-valign-bottom-symbolic", "Bottom"),
    }

    def show_valign(self, valign: str) -> None:
        """On the button's icon and tooltip."""
        icon, label = self.VALIGN.get(valign, self.VALIGN["center"])
        self.valign_button.set_icon_name(icon)
        self.valign_button.set_tooltip_text(_("Vertical Alignment: {label}").format(label=label))

    @Gtk.Template.Callback()
    def on_valign_chosen(self, *_args):
        self.valign_popover.popdown()
