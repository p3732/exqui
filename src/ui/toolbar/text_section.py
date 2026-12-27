# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Text style, alignment, wrapping."""

from gi.repository import Gtk

from ...core.model.sheet import Style

TEXT_STYLES = ("bold", "italic", "underline", "strikethrough")  # Style flags


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/text_section.ui")
class TextSection(Gtk.Box):
    __gtype_name__ = "ExquiTextSection"

    valign_row: Gtk.Box = Gtk.Template.Child()
    valign_button = Gtk.Template.Child()
    valign_popover = Gtk.Template.Child()
    valign_box = Gtk.Template.Child()

    ALIGN_ICONS = {
        "left": "format-justify-left-symbolic",
        "center": "format-justify-center-symbolic",
        "right": "format-justify-right-symbolic",
        "justify": "format-justify-fill-symbolic",
    }
    VALIGN = {
        "top": ("exqui-valign-top-symbolic", "Top"),
        "center": ("exqui-valign-center-symbolic", "Middle"),
        "bottom": ("exqui-valign-bottom-symbolic", "Bottom"),
    }

    def show_collapsed(self, collapsed: bool) -> None:
        """Popover: stacked rows, with inline valign buttons."""
        if (self.valign_box.get_parent() is self.valign_row) == collapsed:
            return
        self.set_orientation(Gtk.Orientation.VERTICAL if collapsed else Gtk.Orientation.HORIZONTAL)
        self.valign_popover.popdown()
        self.valign_button.set_visible(not collapsed)
        if collapsed:
            self.valign_popover.set_child(None)
            self.valign_row.prepend(self.valign_box)
        else:
            self.valign_row.remove(self.valign_box)
            self.valign_popover.set_child(self.valign_box)

    def show_valign(self, valign: str) -> None:
        """On the button's icon and tooltip."""
        icon, label = self.VALIGN.get(valign, self.VALIGN["center"])
        self.valign_button.set_icon_name(icon)
        self.valign_button.set_tooltip_text(_("Vertical Alignment: {label}").format(label=label))

    def overview(self, style: Style) -> list[tuple[str, object]]:
        text_style = next((attr for attr in TEXT_STYLES if getattr(style, attr)), None)
        text_icon = (
            f"format-text-{text_style}-symbolic" if text_style else "exqui-text-plain-symbolic"
        )
        align_icon = self.ALIGN_ICONS.get(style.align, self.ALIGN_ICONS["left"])
        return [("icon", text_icon), ("icon", align_icon)]

    @Gtk.Template.Callback()
    def on_valign_chosen(self, *_args):
        self.valign_popover.popdown()
