"""Filter popover: sort by the column, or filter it by a condition or a value checklist."""

from gi.repository import Gtk

from ...core.editing import sheet_ops
from ...core.features import filters
from ...core.features.filters import Criterion
from ...core.model.values import is_number
from ...core.presentation.formatting import GENERAL, canonical_number, parse_input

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
    values_list: Gtk.ListBox = Gtk.Template.Child()
    clear_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.grid = None
        self.area = None
        self.column = 0
        self._checks: list[tuple[str, Gtk.CheckButton]] = []
        self._updating = False

    # ---------------------------------------------------------- opening

    def open_for(self, grid, area, column: int, rect) -> None:
        """Show the filter of column (offset in area) pointing at rect."""
        self.grid, self.area, self.column = grid, area, column
        sheet, loc = grid.sheet, grid.locale
        current = area.criterion(column)
        self.clear_button.set_sensitive(current is not None)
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
        self.values_list.remove_all()
        self._checks = []
        allowed = None
        if current is not None and current.kind == "values":
            allowed = {v.casefold() for v in current.values}
        for text in filters.column_values(sheet, area, column):
            check = Gtk.CheckButton(label=text or "(Blanks)")
            check.set_active(allowed is None or text.casefold() in allowed)
            check.connect("toggled", self._on_value_toggled)
            self.values_list.append(check)
            self._checks.append((text, check))
        self.search_entry.set_text("")
        self._sync_all_check()
        self.set_pointing_to(rect)
        self.popup()

    @staticmethod
    def _shown_operand(text: str, loc) -> str:
        try:
            return loc.localize_number(canonical_number(float(text)))
        except ValueError:
            return text

    # -------------------------------------------------------- checklist

    def _visible_checks(self):
        query = self.search_entry.get_text().casefold()
        return [(t, c) for t, c in self._checks if query in (t or "(blanks)").casefold()]

    def _sync_all_check(self) -> None:
        visible = self._visible_checks()
        self._updating = True
        self.all_check.set_active(bool(visible) and all(c.get_active() for _t, c in visible))
        self._updating = False

    def _on_value_toggled(self, _check) -> None:
        if not self._updating:
            self._sync_all_check()

    @Gtk.Template.Callback()
    def on_search(self, *_args):
        visible = {id(c) for _t, c in self._visible_checks()}
        for _text, check in self._checks:
            check.get_parent().set_visible(id(check) in visible)  # the ListBoxRow
        self._sync_all_check()

    @Gtk.Template.Callback()
    def on_all_toggled(self, *_args):
        if self._updating:
            return
        active = self.all_check.get_active()
        self._updating = True
        for _text, check in self._visible_checks():
            check.set_active(active)
        self._updating = False

    @Gtk.Template.Callback()
    def on_condition_changed(self, *_args):
        entry = CONDITIONS[self.condition_dropdown.get_selected()]
        self.values_box.set_visible(entry is None)
        self.condition_box.set_visible(entry is not None)
        self.operand2_entry.set_visible(entry is not None and entry[1] == "between")
        if entry is not None and entry[0] == "top" and not self.operand_entry.get_text():
            self.operand_entry.set_text("10")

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
            checked = tuple(t for t, c in self._checks if c.get_active())
            if len(checked) == len(self._checks):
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
    def on_apply(self, *_args):
        command = sheet_ops.set_criterion(
            self.grid.sheet, self.area, self.column, self._criterion()
        )
        self.popdown()
        if command is not None:
            self.grid.wb.execute(command)

    @Gtk.Template.Callback()
    def on_clear(self, *_args):
        command = sheet_ops.set_criterion(self.grid.sheet, self.area, self.column, None)
        self.popdown()
        if command is not None:
            self.grid.wb.execute(command)

    def _sort(self, descending: bool) -> None:
        self.popdown()
        self.grid.sort_by_column(self.area.data.left + self.column, descending)

    @Gtk.Template.Callback()
    def on_sort_ascending(self, *_args):
        self._sort(False)

    @Gtk.Template.Callback()
    def on_sort_descending(self, *_args):
        self._sort(True)
