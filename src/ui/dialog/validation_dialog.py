# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Data validation dialog for the selection."""

from gi.repository import Adw, Gtk

from ...core.base.values import BoundaryOperator
from ...core.editing import sheet_ops
from ...core.features import validation
from ...core.model.validation_rule import Severity, ValidationKind, ValidationRule
from ..util.feedback import mark_error

# value_row/value2_row titles: (single, between start, between end)
_DATE_TITLES = {
    ValidationKind.DATE: (_("Date"), _("Start Date"), _("End Date")),
    ValidationKind.TIME: (_("Time"), _("Start Time"), _("End Time")),
}


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/validation_dialog.ui")
class ValidationDialog(Adw.Dialog):
    """Typed formulas are relative to the active cell, as in other spreadsheets."""

    __gtype_name__ = "ExquiValidationDialog"

    criteria_group: Adw.PreferencesGroup = Gtk.Template.Child()
    kind_row: Adw.ComboRow = Gtk.Template.Child()
    operator_row: Adw.ComboRow = Gtk.Template.Child()
    value_row: Adw.EntryRow = Gtk.Template.Child()
    value2_row: Adw.EntryRow = Gtk.Template.Child()
    blank_row: Adw.SwitchRow = Gtk.Template.Child()
    dropdown_row: Adw.SwitchRow = Gtk.Template.Child()
    prompt_switch: Adw.SwitchRow = Gtk.Template.Child()
    prompt_title_row: Adw.EntryRow = Gtk.Template.Child()
    prompt_row: Adw.EntryRow = Gtk.Template.Child()
    error_group: Adw.PreferencesGroup = Gtk.Template.Child()
    error_switch: Adw.SwitchRow = Gtk.Template.Child()
    severity_row: Adw.ComboRow = Gtk.Template.Child()
    error_title_row: Adw.EntryRow = Gtk.Template.Child()
    error_row: Adw.EntryRow = Gtk.Template.Child()
    remove_group: Adw.PreferencesGroup = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.document = window.document
        self.workbook = window.workbook
        self.loc = window.locale
        grid = window.grid()
        self.sheet = grid.sheet
        self.range = grid.selection.range
        self.active = grid.selection.active
        existing = validation.rules_in(self.sheet, self.range)
        self.remove_group.set_visible(bool(existing))
        # applying would replace other rules or leave cells without one
        self._mixed = len(existing) > 1 or (bool(existing) and not self._covers(existing[0]))
        rule = validation.rule_at(self.sheet, *self.active) or (existing[0] if existing else None)
        if rule is not None:
            self._load_rule(rule)
        self.on_kind_changed()

    def _covers(self, rule: ValidationRule) -> bool:
        parts = [self.range]
        for rng in rule.ranges:
            parts = [p for part in parts for p in part.subtract(rng)]
        return not parts

    # ------------------------------------------------------------ inputs

    def _load_rule(self, rule: ValidationRule) -> None:
        self.kind_row.set_selected(list(ValidationKind).index(rule.kind))
        if isinstance(rule.operator, BoundaryOperator):
            self.operator_row.set_selected(list(BoundaryOperator).index(rule.operator))
        top, left = rule.anchor
        values = validation.shift_values(rule.values, self.active[0] - top, self.active[1] - left)
        rows = (self.value_row, self.value2_row)
        for row, text in zip(rows, values[: validation.bound_count(rule)], strict=False):
            row.set_text(validation.value_text(rule.kind, text, self.loc))
        self.blank_row.set_active(rule.ignore_blank)
        self.dropdown_row.set_active(rule.dropdown)
        self.prompt_switch.set_active(rule.show_prompt)
        self.prompt_title_row.set_text(rule.prompt_title)
        self.prompt_row.set_text(rule.prompt)
        self.error_switch.set_active(rule.show_error)
        self.severity_row.set_selected(list(Severity).index(rule.severity))
        self.error_title_row.set_text(rule.error_title)
        self.error_row.set_text(rule.error)

    def _kind(self) -> ValidationKind:
        return list(ValidationKind)[self.kind_row.get_selected()]

    def _operator(self) -> BoundaryOperator:
        return list(BoundaryOperator)[self.operator_row.get_selected()]

    def _values(self) -> tuple[str, ...] | None:
        """Canonical formulas of visible value rows, shifted to the rule's anchor
        (top-left); None if any is invalid (rows marked)."""
        kind = self._kind()
        count = validation.bound_count(ValidationRule((), kind, self._operator()))
        values, ok = [], True
        for row in (self.value_row, self.value2_row)[:count]:
            try:
                values.append(validation.parse_value(kind, row.get_text(), self.loc))
                mark_error(row, False)
            except ValueError:
                ok = False
                mark_error(row, bool(row.get_text().strip()))
        if not ok:
            return None
        return validation.shift_values(
            tuple(values), self.range.top - self.active[0], self.range.left - self.active[1]
        )

    def _rule_from_inputs(self) -> ValidationRule | None:
        values = self._values()
        if values is None:
            return None
        rule = ValidationRule(
            (self.range,),
            self._kind(),
            self._operator(),
            values,
            ignore_blank=self.blank_row.get_active(),
            dropdown=self.dropdown_row.get_active(),
            show_prompt=self.prompt_switch.get_active(),
            prompt_title=self.prompt_title_row.get_text().strip(),
            prompt=self.prompt_row.get_text().strip(),
            show_error=self.error_switch.get_active(),
            severity=list(Severity)[self.severity_row.get_selected()],
            error_title=self.error_title_row.get_text().strip(),
            error=self.error_row.get_text().strip(),
        )
        return rule if validation.is_valid(rule) else None

    @Gtk.Template.Callback()
    def on_kind_changed(self, *_args):
        kind, operator = self._kind(), self._operator()
        between = operator.two_bounds
        self.operator_row.set_visible(kind.bounded)
        self.value_row.set_visible(kind is not ValidationKind.ANY)
        self.value2_row.set_visible(kind.bounded and between)
        self.blank_row.set_visible(kind is not ValidationKind.ANY)
        self.dropdown_row.set_visible(kind is ValidationKind.LIST)
        self.error_group.set_visible(kind is not ValidationKind.ANY)
        if kind.bounded:
            single, first, second = _DATE_TITLES.get(
                kind, ("Length" if kind is ValidationKind.LENGTH else "Value", "Minimum", "Maximum")
            )
            self.value_row.set_title(first if between else single)
            self.value2_row.set_title(second)
        elif kind is ValidationKind.LIST:
            self.value_row.set_title(_("Items or Range"))
        elif kind is ValidationKind.CUSTOM:
            self.value_row.set_title(_("Formula, e.g. =A1>B1"))
        description = _("For the selected cells {range}").format(range=self.range.to_a1())
        if kind is ValidationKind.LIST:
            description += (
                f"\nSeparate items with “{self.loc.arg_sep}” or enter a range such as =$A$1:$A$9"
            )
        elif kind is ValidationKind.CUSTOM or kind.bounded:
            description += "\nFormulas start with “=” and refer to the active cell"
        if self._mixed:
            description += "\nApplying replaces the different rules in the selection"
        self.criteria_group.set_description(description)
        self.on_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.apply_button.set_sensitive(self._rule_from_inputs() is not None)

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        rule = self._rule_from_inputs()
        if rule is None:
            return
        command = sheet_ops.set_validation(self.sheet, self.range, rule)
        if command is not None:
            self.document.execute(command)
        self.close()

    @Gtk.Template.Callback()
    def on_remove(self, *_args):
        command = sheet_ops.set_validation(self.sheet, self.range, None)
        if command is not None:
            self.document.execute(command)
            self.window.toast(_("Removed data validation (Ctrl+Z to undo)"), undo=True)
        self.close()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
