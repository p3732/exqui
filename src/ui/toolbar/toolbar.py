# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formatting toolbar: undo/redo, clear style, collapsible sections."""

from gi.repository import Gdk, GObject, Gtk, Pango

from ...core.model.sheet import Style
from .alignment_section import AlignmentSection
from .cells_section import CellsSection
from .data_section import DataSection  # noqa: F401  (used in toolbar.blp)
from .font_section import FontSection
from .insert_section import InsertSection  # noqa: F401  (used in toolbar.blp)
from .numbers_section import NumbersSection  # noqa: F401  (used in toolbar.blp)
from .section import ToolbarSection
from .section_menu_entry import SectionMenuEntry  # noqa: F401  (used in toolbar.blp)
from .text_style_section import TextStyleSection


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

    # sections, each can be collapsed
    edit_group: ToolbarSection = Gtk.Template.Child()
    alignment_group: ToolbarSection = Gtk.Template.Child()
    numbers_group: ToolbarSection = Gtk.Template.Child()
    borders_group: ToolbarSection = Gtk.Template.Child()
    data_group: ToolbarSection = Gtk.Template.Child()
    insert_group: ToolbarSection = Gtk.Template.Child()
    font_group: ToolbarSection = Gtk.Template.Child()
    # section contents
    text_style: TextStyleSection = Gtk.Template.Child()
    alignment: AlignmentSection = Gtk.Template.Child()
    cells: CellsSection = Gtk.Template.Child()
    font: FontSection = Gtk.Template.Child()
    hide_note_button = Gtk.Template.Child()
    menu_entries: Gtk.ListBox = Gtk.Template.Child()  # SectionMenuEntry each

    def sections(self) -> list[ToolbarSection]:
        return [
            self.edit_group,
            self.alignment_group,
            self.numbers_group,
            self.borders_group,
            self.data_group,
            self.insert_group,
            self.font_group,
        ]

    def close_popovers(self) -> None:
        for section in self.sections():
            section.popover.popdown()

    def show_cell(
        self,
        style: Style,
        base_font: Pango.FontDescription,
        *,
        frozen: bool,
        merged: bool,
        filtered: bool,
        locked: bool,
    ) -> None:
        """Show the active cell's settings, also in collapsed sections."""
        self.alignment.show_valign(style.valign)
        self.font.show_style(style, base_font)
        self.edit_group.show_overview(self.text_style.overview(style), "format-text-bold-symbolic")
        self.alignment_group.show_overview(
            self.alignment.overview(style), "format-justify-left-symbolic"
        )
        self.numbers_group.show_overview([], "exqui-decimals-more-symbolic")
        self.borders_group.show_overview(
            self.cells.overview(frozen, merged, locked),
            self.cells.last_border_button.get_icon_name(),
        )
        self.data_group.show_overview(
            [("icon", "exqui-filter-symbolic")] if filtered else [], "exqui-table-symbolic"
        )
        self.insert_group.show_overview([], "exqui-chart-symbolic")
        self.font_group.show_overview(self.font.overview(), "")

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
