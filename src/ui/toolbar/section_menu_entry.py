# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Toolbar menu row: collapse a section."""

from gi.repository import Adw, GObject, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/section_menu_entry.ui")
class SectionMenuEntry(Adw.ActionRow):
    __gtype_name__ = "ExquiSectionMenuEntry"

    state_image: Gtk.Image = Gtk.Template.Child()

    section = GObject.Property(type=str)  # as in win.collapse-<section>-buttons
    # of the section, bound in toolbar.blp
    collapsed = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.on_collapsed()

    @Gtk.Template.Callback()
    def on_collapsed(self, *_args):
        # for screen
        self.update_state([Gtk.AccessibleState.EXPANDED], [int(not self.props.collapsed)])

    @Gtk.Template.Callback()
    def tooltip(self, _row, collapsed: bool) -> str:
        return _("Expand Section") if collapsed else _("Collapse Section")

    @Gtk.Template.Callback()
    def collapse_icon(self, _row, collapsed: bool) -> str:
        return f"exqui-section-{'collapsed' if collapsed else 'expanded'}-symbolic"

    @Gtk.Template.Callback()
    def collapse_action(self, _row, section: str | None) -> str | None:
        return f"win.collapse-{section}-buttons" if section else None
