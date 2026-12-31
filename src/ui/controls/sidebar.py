# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Pane beside the sheet."""

from gi.repository import Adw, Gio, GObject, Gtk


class SidebarContent(Adw.Bin):
    """The sidebar shows the heading."""

    __gtype_name__ = "ExquiSidebarContent"

    title = GObject.Property(type=str, default="")
    heading_suffix = GObject.Property(type=Gtk.Widget)
    suffix_margin = GObject.Property(type=int, default=12)  # to align it with the content
    footer = GObject.Property(type=Gtk.Widget)  # below the scrolled area


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sidebar.ui")
class Sidebar(Adw.Bin):
    """Scrolls the shown `content` with its heading, a menu to switch to others."""

    __gtype_name__ = "ExquiSidebar"

    content = GObject.Property(type=SidebarContent)

    scroller: Gtk.ScrolledWindow = Gtk.Template.Child()
    page_button: Gtk.MenuButton = Gtk.Template.Child()
    chart_section: Gio.Menu = Gtk.Template.Child()

    def scroll_to_top(self) -> None:
        self.scroller.get_vadjustment().set_value(0)

    @Gtk.Template.Callback()
    def on_content(self, *_args):
        self.scroll_to_top()

    def offer_chart(self, offered: bool) -> None:
        """Whether the menu has an item for the chart settings."""
        if offered and not self.chart_section.get_n_items():
            self.chart_section.append(_("Chart"), "win.sidebar-page::chart")
        elif not offered:
            self.chart_section.remove_all()
