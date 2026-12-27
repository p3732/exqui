# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Toolbar button and menu item, as GTK's own show either an icon or a text."""

from gi.repository import GObject, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/section_button.ui")
class SectionButton(Gtk.ToggleButton):
    __gtype_name__ = "ExquiSectionButton"

    icon = GObject.Property(type=str)
    title = GObject.Property(type=str)
    description = GObject.Property(type=str)
    shortcut = GObject.Property(type=str)  # accelerator, only shown
    in_menu = GObject.Property(type=bool, default=False)
    keep_open = GObject.Property(type=bool, default=False)  # the menu, for repeated clicks

    @Gtk.Template.Callback()
    def shortcut_text(self, _button, shortcut: str | None) -> str:
        if not shortcut:
            return ""
        _ok, key, modifiers = Gtk.accelerator_parse(shortcut)
        return Gtk.accelerator_get_label(key, modifiers)

    @Gtk.Template.Callback()
    def tooltip(
        self,
        _button,
        title: str,
        description: str | None,
        shortcut: str | None,
        in_menu: bool,
    ) -> str | None:
        if in_menu:
            return description or None
        title = description or title
        return f"{title} ({self.shortcut_text(self, shortcut)})" if shortcut else title

    @Gtk.Template.Callback()
    def on_clicked(self, _button):
        if self.props.keep_open:
            return
        popover = self.get_ancestor(Gtk.Popover)
        if popover is not None:
            popover.popdown()
