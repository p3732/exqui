# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Filter popover: sort by the column, or filter it by a condition or a value checklist.
Changes show at once and become one undo step when the popover closes."""

from dataclasses import replace

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ...core.base.address import Range
from ...core.base.values import is_number
from ...core.editing import sheet_ops
from ...core.features import filters
from ...core.model.filter_state import Criterion
from ...core.model.operations import Operation
from ...core.text.formatting import GENERAL, canonical_number, parse_input


class FilterValue(GObject.Object):
    """A value of the filtered column (`text`, as shown: `label`) and whether it stays shown."""

    __gtype_name__ = "ExquiFilterValue"

    text = GObject.Property(type=str, default="")
    label = GObject.Property(type=str, default="")
    shown = GObject.Property(type=bool, default=True)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/filter_value_check.ui")
class FilterValueCheck(Gtk.CheckButton):
    __gtype_name__ = "ExquiFilterValueCheck"

    item = GObject.Property(type=FilterValue)  # shown via Blueprint bindings

    @Gtk.Template.Callback()
    def on_toggled(self, *_args):
        item, active = self.item, self.get_active()
        if item is not None and item.shown != active:  # a Python property notifies any set
            item.shown = active
            self.get_ancestor(FilterPopover).update_filter()

    @Gtk.Template.Callback()
    def on_query_tooltip(self, label, _x, _y, _keyboard, tooltip) -> bool:
        tooltip.set_text(label.get_text())
        return label.get_layout().is_ellipsized()


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/filter_condition_row.ui")
class FilterConditionRow(Gtk.ListBoxRow):
    """A way to filter, `kind`, `operator` and `percent` as in `Criterion`."""

    __gtype_name__ = "ExquiFilterConditionRow"

    title = GObject.Property(type=str, default="")
    kind = GObject.Property(type=str, default="values")
    operator = GObject.Property(type=str, default="")
    percent = GObject.Property(type=bool, default=False)
    current = GObject.Property(type=bool, default=False)  # checked

    @Gtk.Template.Callback()
    def check_opacity(self, _image, current: bool) -> float:
        return 1.0 if current else 0.0


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/filter_popover.ui")
class FilterPopover(Gtk.Popover):
    __gtype_name__ = "ExquiFilterPopover"

    pages: Adw.NavigationView = Gtk.Template.Child()
    condition_button: Gtk.Button = Gtk.Template.Child()
    condition_box: Gtk.Box = Gtk.Template.Child()
    operand_entry: Gtk.Entry = Gtk.Template.Child()
    operand2_entry: Gtk.Entry = Gtk.Template.Child()
    values_box: Gtk.Box = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    all_check: Gtk.CheckButton = Gtk.Template.Child()
    conditions_list: Gtk.ListBox = Gtk.Template.Child()
    values_window: Gtk.ScrolledWindow = Gtk.Template.Child()
    values_list: Gtk.ListView = Gtk.Template.Child()
    value_entries: Gio.ListStore = Gtk.Template.Child()
    found_values: Gtk.FilterListModel = Gtk.Template.Child()
    shown_values: Gtk.FilterListModel = Gtk.Template.Child()

    condition = GObject.Property(type=FilterConditionRow)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.grid = None
        self.header = (0, 0)  # cell of the filter button
        self.column = 0
        self._opening = False
        # with those not listed as conditions of other columns hide them
        self._all_values: list[FilterValue] = []

    # ---------------------------------------------------------- opening

    def open_for(self, grid, area, column: int, rect) -> None:
        """Show the filter of column (offset in area) pointing at rect."""
        self._opening = True
        self.grid, self.column = grid, column
        self.header = (area.header, area.data.left + column)
        sheet, loc = grid.sheet, grid.locale
        current = area.criterion(column)
        conditions = self.conditions()
        condition = conditions[0]  # values
        if current is not None and current.kind != "values":
            wanted = (current.kind, current.operator, current.percent)
            for row in conditions:
                if (row.kind, row.operator, row.percent) == wanted:
                    condition = row
            operands = [self._shown_operand(o, loc) for o in current.operands]
            self.operand_entry.set_text(operands[0] if operands else "")
            self.operand2_entry.set_text(operands[1] if len(operands) > 1 else "")
        else:
            self.operand_entry.set_text("")
            self.operand2_entry.set_text("")
        self.condition = condition
        self.pages.pop_to_tag("main")
        checked = filters.checked_values(sheet, area, column)
        self.search_entry.set_text("")
        self._all_values = [
            FilterValue(
                text=text,
                label=text or "(Blanks)",
                shown=text.casefold() in checked,
            )
            for text in filters.column_values(sheet, area, column)
        ]
        texts = {v.casefold() for v in filters.listed_values(sheet, area, column)}
        listed = [v for v in self._all_values if v.text.casefold() in texts]
        self.value_entries.splice(0, self.value_entries.get_n_items(), listed)
        self._opening = False
        self.set_pointing_to(rect)
        self.popup()

    @staticmethod
    def _shown_operand(text: str, loc) -> str:
        try:
            return loc.localize_number(canonical_number(float(text)))
        except ValueError:
            return text

    # -------------------------------------------------------- checklist

    def values(self) -> list[FilterValue]:
        return list(self.value_entries)

    @Gtk.Template.Callback()
    def all_shown(self, _check, found: int, shown: int) -> bool:
        return found > 0 and shown == found

    @Gtk.Template.Callback()
    def on_all_toggled(self, *_args):
        active = self.all_check.get_active()
        found, shown = self.found_values.get_n_items(), self.shown_values.get_n_items()
        if active == self.all_shown(None, found, shown):
            return  # the binding showing the values' state, not a click
        # without a search also the values not listed
        searching = self.search_entry.get_text()
        for value in list(self.found_values) if searching else self._all_values:
            value.shown = active
        self.update_filter()

    # -------------------------------------------------------- condition

    def conditions(self) -> list[FilterConditionRow]:
        return list(self.conditions_list.observe_children())

    @Gtk.Template.Callback()
    def on_condition_clicked(self, *_args):
        self.pages.push_by_tag("conditions")
        current = self.condition
        current.grab_focus()
        ticks = 0

        def scroll_to_current(viewport, _clock) -> bool:
            nonlocal ticks
            ticks += 1
            if ticks == 1:  # before the layout, the list still has the size it was last shown with
                return GLib.SOURCE_CONTINUE
            viewport.scroll_to(current)
            return GLib.SOURCE_REMOVE

        self.conditions_list.get_parent().add_tick_callback(scroll_to_current)

    @Gtk.Template.Callback()
    def on_condition_activated(self, _list, row):
        self.condition = row
        self.pages.pop()
        if self.condition_box.get_visible():
            self.operand_entry.grab_focus()

    @Gtk.Template.Callback()
    def on_condition_changed(self, *_args):
        condition = self.condition
        for row in self.conditions():
            row.current = row is condition
        self.values_box.set_visible(condition.kind == "values")
        self.condition_box.set_visible(condition.kind != "values")
        self.operand2_entry.set_visible(condition.operator == "between")
        if condition.kind == "top" and not self.operand_entry.get_text():
            self.operand_entry.set_text("10")
        self.update_filter()

    @Gtk.Template.Callback()
    def on_operand_activate(self, *_args):
        self.popdown()

    # ---------------------------------------------------------- actions

    def _operand(self, text: str) -> str:
        """User text -> canonical operand (numbers, dates and times as numbers)."""
        text = text.strip()
        parsed = parse_input(text, GENERAL, self.grid.locale)
        if (
            parsed.kind == "value"
            and is_number(parsed.value)
            and not isinstance(parsed.value, bool)
        ):
            return canonical_number(float(parsed.value))
        return text

    def _condition_criterion(self) -> Criterion | None:
        condition = self.condition
        operands = [self.operand_entry.get_text()]
        if condition.operator == "between":
            operands.append(self.operand2_entry.get_text())
        if any(not o.strip() for o in operands):
            return None
        return Criterion(
            self.column,
            condition.kind,
            (),
            condition.operator,
            tuple(self._operand(o) for o in operands),
            condition.percent,
        )

    @Gtk.Template.Callback()
    def update_filter(self, *_args) -> None:
        """Preview the filter as set in the popover."""
        if self._opening:
            return
        grid = self.grid
        by_values = self.condition.kind == "values"
        checked = {v.text.casefold() for v in self._all_values if v.shown}
        criterion = None if by_values else self._condition_criterion()

        def build():
            area = grid.filter_area_at_header(*self.header)
            if area is None:
                return None
            if by_values:
                return sheet_ops.set_checked_values(grid.sheet, area, self.column, checked)
            return sheet_ops.set_criterion(grid.sheet, area, self.column, criterion)

        grid.doc.preview.show(build, (grid.sheet, "filter", self.header))

    @Gtk.Template.Callback()
    def on_closed(self, *_args):
        self.grid.doc.preview.confirm()

    def _select_header_unless_in(self, cells: Range) -> None:
        """Sorting works on the data around the active cell."""
        selection = self.grid.selection
        if selection.is_multiple or not cells.contains(*selection.active):
            self.grid.select_range(Range.cell(*self.header))

    def _sort(self, descending: bool) -> None:
        self.popdown()
        self._select_header_unless_in(self.grid.filter_area_at_header(*self.header).range)
        self.grid.sort_by_column(self.header[1], descending)

    @Gtk.Template.Callback()
    def on_custom_sort(self, *_args):
        self.popdown()
        area, column = self.grid.filter_area_at_header(*self.header), self.header[1]
        if self.grid.allowed(Operation.SORT, area.data, retry=self.on_custom_sort):
            # the dialog starts with the active cell's column
            self._select_header_unless_in(replace(area.range, left=column, right=column))
            self.grid.activate_action("win.sort-dialog")

    @Gtk.Template.Callback()
    def on_sort_ascending(self, *_args):
        self._sort(False)

    @Gtk.Template.Callback()
    def on_sort_descending(self, *_args):
        self._sort(True)
