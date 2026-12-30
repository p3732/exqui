# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell type, decimal places."""

from gi.repository import Gtk

from .cell_type_button import CellTypeButton
from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in numbers_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/numbers_section.ui")
class NumbersSection(MenuSection):
    __gtype_name__ = "ExquiNumbersSection"

    cell_type: CellTypeButton = Gtk.Template.Child()
    digit_buttons: Gtk.Box = Gtk.Template.Child()

    @property
    def own_popover(self) -> Gtk.Popover:
        """The cell type menu, for ToolbarSection."""
        return self.cell_type.popover

    def show_collapsed(self, collapsed: bool) -> None:
        super().show_collapsed(collapsed)
        menu_box = self.cell_type.further_entries
        parent = menu_box if collapsed else self
        if self.digit_buttons.get_parent() is not parent:
            self.digit_buttons.get_parent().remove(self.digit_buttons)
            parent.append(self.digit_buttons)
        menu_box.set_visible(collapsed)
        popover = None if collapsed else self.own_popover
        if self.cell_type.get_popover() is not popover:
            self.cell_type.set_popover(popover)

    def overview(self) -> list[tuple[str, object]]:
        icon = self.cell_type.type_icon.props
        return [("cell-type", (icon.kind, icon.currency))]
