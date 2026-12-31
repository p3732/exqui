# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Pane beside the sheet."""

from gi.repository import Adw, GObject, Gtk


class SidebarContent(Adw.Bin):
    """The sidebar shows the heading, but only with a `title`."""

    __gtype_name__ = "ExquiSidebarContent"

    title = GObject.Property(type=str, default="")
    heading_suffix = GObject.Property(type=Gtk.Widget)
    heading_margin = GObject.Property(type=int, default=12)  # to align it with the content
    footer = GObject.Property(type=Gtk.Widget)  # below the scrolled area


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sidebar.ui")
class Sidebar(Adw.Bin):
    """Scrolls the shown `content` with its heading."""

    __gtype_name__ = "ExquiSidebar"

    content = GObject.Property(type=SidebarContent)

    scroller: Gtk.ScrolledWindow = Gtk.Template.Child()

    def scroll_to_top(self) -> None:
        self.scroller.get_vadjustment().set_value(0)

    @Gtk.Template.Callback()
    def on_content(self, *_args):
        self.scroll_to_top()

    @Gtk.Template.Callback()
    def has_title(self, _sidebar, title: str | None) -> bool:
        return bool(title)
