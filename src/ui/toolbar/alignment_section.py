# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Horizontal and vertical alignment, wrapping."""

from gi.repository import Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/alignment_section.ui")
class AlignmentSection(Gtk.Box):
    __gtype_name__ = "ExquiAlignmentSection"

    valign_button = Gtk.Template.Child()
    valign_popover = Gtk.Template.Child()
    valign_box = Gtk.Template.Child()

    VALIGN = {
        "top": ("exqui-valign-top-symbolic", "Top"),
        "center": ("exqui-valign-center-symbolic", "Middle"),
        "bottom": ("exqui-valign-bottom-symbolic", "Bottom"),
    }

    def show_collapsed(self, collapsed: bool) -> None:
        """Inline valign buttons when shown in popover."""
        if (self.valign_box.get_parent() is self) == collapsed:
            return
        self.valign_popover.popdown()
        self.valign_button.set_visible(not collapsed)
        if collapsed:
            self.valign_popover.set_child(None)
            self.append(self.valign_box)
        else:
            self.remove(self.valign_box)
            self.valign_popover.set_child(self.valign_box)

    def show_valign(self, valign: str) -> None:
        """On the button's icon and tooltip."""
        icon, label = self.VALIGN.get(valign, self.VALIGN["center"])
        self.valign_button.set_icon_name(icon)
        self.valign_button.set_tooltip_text(_("Vertical Alignment: {label}").format(label=label))

    @Gtk.Template.Callback()
    def on_valign_chosen(self, *_args):
        self.valign_popover.popdown()
