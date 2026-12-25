# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Toolbar menu entry: show and collapse a section."""

from gi.repository import GObject, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/section_menu_entry.ui")
class SectionMenuEntry(Gtk.Box):
    __gtype_name__ = "ExquiSectionMenuEntry"

    show_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    collapse_toggle: Gtk.ToggleButton = Gtk.Template.Child()

    section = GObject.Property(type=str)  # as in win.show-<section>-buttons
    title = GObject.Property(type=str)

    @Gtk.Template.Callback()
    def show_icon(self, _button, shown: bool) -> str:
        return "exqui-eye-symbolic" if shown else "exqui-eye-crossed-symbolic"

    @Gtk.Template.Callback()
    def collapse_icon(self, _button, collapsed: bool) -> str:
        return f"exqui-section-{'collapsed' if collapsed else 'expanded'}-symbolic"

    @Gtk.Template.Callback()
    def show_action(self, _button, section: str | None) -> str | None:
        return f"win.show-{section}-buttons" if section else None

    @Gtk.Template.Callback()
    def collapse_action(self, _button, section: str | None) -> str | None:
        return f"win.collapse-{section}-buttons" if section else None
