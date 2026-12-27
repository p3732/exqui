# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formatting toolbar: undo/redo, clear style, collapsible sections."""

from gi.repository import Gdk, GObject, Gtk, Pango

from ...core.model.sheet import Style
from .cells_section import CellsSection
from .data_section import DataSection
from .font_section import FontSection
from .insert_section import InsertSection  # noqa: F401  (used in toolbar.blp)
from .numbers_section import NumbersSection  # noqa: F401  (used in toolbar.blp)
from .rules_section import RulesSection  # noqa: F401  (used in toolbar.blp)
from .section import ToolbarSection
from .section_menu_entry import SectionMenuEntry  # noqa: F401  (used in toolbar.blp)
from .text_section import TextSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/toolbar.ui")
class Toolbar(Gtk.Box):
    __gtype_name__ = "ExquiToolbar"
    __gsignals__ = {
        # from the font section
        "font-family-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "font-size-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # "bg" or "fg"
        "color-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    narrow = GObject.Property(type=bool, default=False)  # set by the window's breakpoint

    # sections, each can be collapsed
    text_group: ToolbarSection = Gtk.Template.Child()
    font_group: ToolbarSection = Gtk.Template.Child()
    numbers_group: ToolbarSection = Gtk.Template.Child()
    borders_group: ToolbarSection = Gtk.Template.Child()
    data_group: ToolbarSection = Gtk.Template.Child()
    rules_group: ToolbarSection = Gtk.Template.Child()
    insert_group: ToolbarSection = Gtk.Template.Child()
    # section contents
    text: TextSection = Gtk.Template.Child()
    font: FontSection = Gtk.Template.Child()
    cells: CellsSection = Gtk.Template.Child()
    data: DataSection = Gtk.Template.Child()
    hide_note_button = Gtk.Template.Child()
    menu_entries: Gtk.ListBox = Gtk.Template.Child()  # SectionMenuEntry each

    def sections(self) -> list[ToolbarSection]:
        return [
            self.text_group,
            self.font_group,
            self.numbers_group,
            self.borders_group,
            self.data_group,
            self.rules_group,
            self.insert_group,
        ]

    def close_popovers(self) -> None:
        for section in self.sections():
            section.popover.popdown()

    def show_cell(
        self,
        style: Style,
        base_font: Pango.FontDescription,
        *,
        filtered: bool,
        in_table: bool,
    ) -> None:
        """Show the active cell's settings, also in collapsed sections."""
        self.text.show_valign(style.valign)
        self.font.show_style(style, base_font)
        self.data.props.in_table = in_table
        self.text_group.show_overview(self.text.overview(style), "")
        self.numbers_group.show_overview([], "exqui-decimals-more-symbolic")
        self.borders_group.show_overview([], "exqui-borders-symbolic")
        self.data_group.show_overview(
            [("icon", "exqui-filter-symbolic")] if filtered else [], "exqui-table-symbolic"
        )
        self.rules_group.show_overview([], "exqui-validation-symbolic")
        self.insert_group.show_overview([], "exqui-chart-symbolic")
        self.font_group.show_overview(self.font.overview(), "")

    @Gtk.Template.Callback()
    def shows_redo(self, _toolbar, sensitive: bool, narrow: bool) -> bool:
        return sensitive or not narrow

    @Gtk.Template.Callback()
    def on_scroll(self, controller, _dx: float, dy: float) -> bool:
        """Scroll the sections sideways with a mouse wheel."""
        adjustment = controller.get_widget().get_hadjustment()
        page = adjustment.get_page_size()
        overflowing = adjustment.get_upper() - adjustment.get_lower() > page
        if not overflowing or controller.get_unit() != Gdk.ScrollUnit.WHEEL:
            return Gdk.EVENT_PROPAGATE
        adjustment.set_value(adjustment.get_value() + dy * page ** (2 / 3))  # step as in GTK
        return Gdk.EVENT_STOP

    @Gtk.Template.Callback()
    def on_font_family(self, *_args):
        self.emit("font-family-changed")

    @Gtk.Template.Callback()
    def on_font_size(self, *_args):
        self.emit("font-size-changed")

    @Gtk.Template.Callback()
    def on_color(self, _section, role: str):
        self.emit("color-changed", role)
