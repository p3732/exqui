# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Filter popover: sort by the column, or filter it by a condition or a value checklist.
Changes show at once and become one undo step when the popover closes."""

from gi.repository import Gio, GObject, Gtk

from ...core.base.values import is_number
from ...core.editing import sheet_ops
from ...core.features import filters
from ...core.model.filter_state import Criterion
from ...core.text.formatting import GENERAL, canonical_number, parse_input

# (kind, operator, percent) per entry of condition_dropdown; None: values
CONDITIONS = [
    None,
    ("condition", "=", False),
    ("condition", "<>", False),
    ("condition", ">", False),
    ("condition", ">=", False),
    ("condition", "<", False),
    ("condition", "<=", False),
    ("condition", "between", False),
    ("condition", "contains", False),
    ("condition", "notContains", False),
    ("condition", "beginsWith", False),
    ("condition", "endsWith", False),
    ("top", "top", False),
    ("top", "bottom", False),
    ("top", "top", True),
    ("top", "bottom", True),
]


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


def _value_check(item: FilterValue) -> FilterValueCheck:
    return FilterValueCheck(item=item)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/filter_popover.ui")
class FilterPopover(Gtk.Popover):
    __gtype_name__ = "ExquiFilterPopover"

    condition_dropdown: Gtk.DropDown = Gtk.Template.Child()
    condition_box: Gtk.Box = Gtk.Template.Child()
    operand_entry: Gtk.Entry = Gtk.Template.Child()
    operand2_entry: Gtk.Entry = Gtk.Template.Child()
    values_box: Gtk.Box = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    all_check: Gtk.CheckButton = Gtk.Template.Child()
    values_window: Gtk.ScrolledWindow = Gtk.Template.Child()
    values_list: Gtk.ListBox = Gtk.Template.Child()
    value_entries: Gio.ListStore = Gtk.Template.Child()
    found_values: Gtk.FilterListModel = Gtk.Template.Child()
    shown_values: Gtk.FilterListModel = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.grid = None
        self.header = (0, 0)  # cell of the filter button
        self.column = 0
        self._opening = False
        self.values_list.bind_model(self.found_values, _value_check)

    # ---------------------------------------------------------- opening

    def open_for(self, grid, area, column: int, rect) -> None:
        """Show the filter of column (offset in area) pointing at rect."""
        self._opening = True
        self.grid, self.column = grid, column
        self.header = (area.header, area.data.left + column)
        sheet, loc = grid.sheet, grid.locale
        current = area.criterion(column)
        index = 0
        if current is not None and current.kind != "values":
            for i, entry in enumerate(CONDITIONS):
                if (
                    entry
                    and entry[:2] == (current.kind, current.operator)
                    and (entry[2] == current.percent)
                ):
                    index = i
            operands = [self._shown_operand(o, loc) for o in current.operands]
            self.operand_entry.set_text(operands[0] if operands else "")
            self.operand2_entry.set_text(operands[1] if len(operands) > 1 else "")
        else:
            self.operand_entry.set_text("")
            self.operand2_entry.set_text("")
        self.condition_dropdown.set_selected(index)
        self.on_condition_changed()
        allowed = None
        if current is not None and current.kind == "values":
            allowed = {v.casefold() for v in current.values}
        self.search_entry.set_text("")
        entries = [
            FilterValue(
                text=text,
                label=text or "(Blanks)",
                shown=allowed is None or text.casefold() in allowed,
            )
            for text in filters.column_values(sheet, area, column)
        ]
        self.value_entries.splice(0, self.value_entries.get_n_items(), entries)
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
        for value in list(self.found_values):
            value.shown = active
        self.update_filter()

    @Gtk.Template.Callback()
    def on_condition_changed(self, *_args):
        entry = CONDITIONS[self.condition_dropdown.get_selected()]
        self.values_box.set_visible(entry is None)
        self.condition_box.set_visible(entry is not None)
        self.operand2_entry.set_visible(entry is not None and entry[1] == "between")
        if entry is not None and entry[0] == "top" and not self.operand_entry.get_text():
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

    def _criterion(self) -> Criterion | None:
        entry = CONDITIONS[self.condition_dropdown.get_selected()]
        if entry is None:
            values = self.values()
            checked = tuple(v.text for v in values if v.shown)
            if len(checked) == len(values):
                return None  # everything shown
            return Criterion(self.column, "values", checked)
        kind, operator, percent = entry
        operands = [self.operand_entry.get_text()]
        if operator == "between":
            operands.append(self.operand2_entry.get_text())
        if any(not o.strip() for o in operands):
            return None
        return Criterion(
            self.column, kind, (), operator, tuple(self._operand(o) for o in operands), percent
        )

    @Gtk.Template.Callback()
    def update_filter(self, *_args) -> None:
        """Preview the filter as set in the popover."""
        if self._opening:
            return
        grid, criterion = self.grid, self._criterion()

        def build():
            area = grid.filter_area_at_header(*self.header)
            if area is None:
                return None
            return sheet_ops.set_criterion(grid.sheet, area, self.column, criterion)

        grid.doc.preview.show(build, (grid.sheet, "filter", self.header))

    @Gtk.Template.Callback()
    def on_closed(self, *_args):
        self.grid.doc.preview.confirm()

    def _sort(self, descending: bool) -> None:
        self.popdown()
        self.grid.sort_by_column(self.header[1], descending)

    @Gtk.Template.Callback()
    def on_sort_ascending(self, *_args):
        self._sort(False)

    @Gtk.Template.Callback()
    def on_sort_descending(self, *_args):
        self._sort(True)
