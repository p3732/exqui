# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formatting toolbar; buttons activate window actions, font and color controls emit signals."""

from gi.repository import GObject, Gtk, Pango

from ..widgets import color_button  # noqa: F401  (registers ExquiColorButton)
from ..widgets.color_blob import ColorBlob


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/toolbar.ui")
class Toolbar(Gtk.Box):
    __gtype_name__ = "ExquiToolbar"
    __gsignals__ = {
        "font-family-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "font-size-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "bg" or "fg": which color button changed
        "color-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    # groups that can be shown or hidden
    edit_group = Gtk.Template.Child()
    alignment_group = Gtk.Template.Child()
    numbers_group = Gtk.Template.Child()
    borders_group = Gtk.Template.Child()
    data_group = Gtk.Template.Child()
    insert_group = Gtk.Template.Child()
    font_group = Gtk.Template.Child()
    hide_note_button = Gtk.Template.Child()
    # collapsible sections: buttons, collapsed overview button and its content
    edit_content = Gtk.Template.Child()
    edit_summary = Gtk.Template.Child()
    edit_overview = Gtk.Template.Child()
    alignment_content = Gtk.Template.Child()
    alignment_summary = Gtk.Template.Child()
    alignment_overview = Gtk.Template.Child()
    numbers_content = Gtk.Template.Child()
    numbers_summary = Gtk.Template.Child()
    numbers_overview = Gtk.Template.Child()
    borders_content = Gtk.Template.Child()
    borders_summary = Gtk.Template.Child()
    borders_overview = Gtk.Template.Child()
    data_content = Gtk.Template.Child()
    data_summary = Gtk.Template.Child()
    data_overview = Gtk.Template.Child()
    insert_content = Gtk.Template.Child()
    insert_summary = Gtk.Template.Child()
    insert_overview = Gtk.Template.Child()
    font_content = Gtk.Template.Child()
    font_summary = Gtk.Template.Child()
    font_overview = Gtk.Template.Child()
    # controls with values
    font_button = Gtk.Template.Child()
    font_size = Gtk.Template.Child()
    bg_color = Gtk.Template.Child()
    fg_color = Gtk.Template.Child()
    borders_button = Gtk.Template.Child()
    borders_popover = Gtk.Template.Child()
    border_color = Gtk.Template.Child()
    last_border_button = Gtk.Template.Child()
    valign_button = Gtk.Template.Child()
    valign_popover = Gtk.Template.Child()

    VALIGN = {
        "top": ("exqui-valign-top-symbolic", "Top"),
        "center": ("exqui-valign-center-symbolic", "Middle"),
        "bottom": ("exqui-valign-bottom-symbolic", "Bottom"),
    }

    def show_valign(self, valign: str) -> None:
        """As the button's icon and tooltip."""
        icon, label = self.VALIGN.get(valign, self.VALIGN["center"])
        self.valign_button.set_icon_name(icon)
        self.valign_button.set_tooltip_text(_("Vertical Alignment: {label}").format(label=label))

    @Gtk.Template.Callback()
    def on_border_color_clicked(self, *_args):
        # the color chooser opens without the menu in front of it
        self.borders_popover.popdown()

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

    @Gtk.Template.Callback()
    def on_border_color_reset(self, *_args):
        self.border_color.set_rgba(None)

    @Gtk.Template.Callback()
    def on_valign_chosen(self, *_args):
        self.valign_popover.popdown()

    # section (as in win.collapse-<section>-buttons) -> widget name prefix
    SECTIONS = {
        "edit": "edit",
        "alignment": "alignment",
        "number": "numbers",
        "border": "borders",
        "data": "data",
        "insert": "insert",
        "font": "font",
    }
    MORE = "view-more-horizontal-symbolic"

    def set_collapsed(self, section: str, collapsed: bool) -> None:
        """Show the section's buttons, or the single overview button instead."""
        prefix = self.SECTIONS[section]
        getattr(self, f"{prefix}_content").set_visible(not collapsed)
        getattr(self, f"{prefix}_summary").set_visible(collapsed)

    def show_overview(self, section: str, items: list[tuple[str, str]], first_icon: str) -> None:
        """Fill a collapsed section's button: items ("icon", name), ("text", text) or
        ("color", ColorButton.content()), else `first_icon`; then a 'more' icon."""
        box = getattr(self, f"{self.SECTIONS[section]}_overview")
        items = (items or [("icon", first_icon)]) + [("icon", self.MORE)]
        if getattr(box, "_shown", None) == items:
            return
        box._shown = items
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        for kind, value in items:
            if kind == "icon":
                box.append(Gtk.Image(icon_name=value))
            elif kind == "color":  # drawn like the color button itself
                blob = ColorBlob()
                blob.show_color(*value)
                box.append(blob)
            else:
                box.append(
                    Gtk.Label(label=value, ellipsize=Pango.EllipsizeMode.END, max_width_chars=16)
                )
