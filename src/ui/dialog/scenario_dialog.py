"""Scenario Manager: add, edit, show and delete the sheet's scenarios, and
create a summary report (core.scenarios, core.book_ops)."""

from gi.repository import Adw, GLib, Gtk

from ...core.editing import book_ops
from ...core.editing.commands import OperationError, SetScenarios
from ...core.features import protection, scenarios
from ...core.features.scenarios import Scenario
from ...core.model.address import Range
from ..feedback import mark_error


def _author() -> str:
    """Real user name, or "" if unknown."""
    name = GLib.get_real_name()
    return "" if name in ("", "Unknown") else name


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/scenario_dialog.ui")
class ScenarioDialog(Adw.Dialog):
    __gtype_name__ = "ExquiScenarioDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    edit_group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    cells_row: Adw.EntryRow = Gtk.Template.Child()
    comment_row: Adw.EntryRow = Gtk.Template.Child()
    locked_row: Adw.SwitchRow = Gtk.Template.Child()
    hidden_row: Adw.SwitchRow = Gtk.Template.Child()
    values_group: Adw.PreferencesGroup = Gtk.Template.Child()
    cancel_edit_button: Gtk.Button = Gtk.Template.Child()
    save_button: Gtk.Button = Gtk.Template.Child()
    list_group: Adw.PreferencesGroup = Gtk.Template.Child()
    scenario_list: Gtk.ListBox = Gtk.Template.Child()
    empty_group: Adw.PreferencesGroup = Gtk.Template.Child()
    result_row: Adw.EntryRow = Gtk.Template.Child()
    summary_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.workbook = window.workbook
        self.locale = window.locale
        grid = window.grid()
        self.sheet = grid.sheet
        self.window_title.set_title(self.get_title())
        self.window_title.set_subtitle(self.sheet.name)
        self.editing: Scenario | None = None
        # (row, col) -> Adw.EntryRow of the changing cells' values
        self._value_rows: dict[tuple[int, int], Adw.EntryRow] = {}
        self.cells_row.set_text(grid.selection.range.to_a1())
        self._listener = self.workbook.connect("changed", lambda _wb, _cs: self._refresh())
        self._refresh()

    @Gtk.Template.Callback()
    def on_closed(self, *_args):
        self.workbook.disconnect(self._listener)

    # ------------------------------------------------------------ helpers

    def _visible(self) -> list[Scenario]:
        """Hidden scenarios are not listed while the sheet is protected."""
        if self.sheet.protection is None:
            return list(self.sheet.scenarios)
        return [s for s in self.sheet.scenarios if not s.hidden]

    def _edit_blocked(self, scenario: Scenario | None = None) -> str | None:
        """Why the scenarios (or this one) cannot be changed, else None."""
        message = protection.blocked(self.sheet, "scenario")
        if message is None and scenario is not None and self.sheet.protection is not None:
            if scenario.locked:
                message = protection.SHEET_MESSAGE
        return message

    def _execute(self, build) -> bool:
        """Run build() -> command; OperationError shown as a toast."""
        try:
            command = build()
        except OperationError as e:
            self.window.toast(str(e))
            return False
        if command is not None:
            self.workbook.execute(command)
        return True

    # --------------------------------------------------------------- list

    def _refresh(self) -> None:
        self.scenario_list.remove_all()
        shown = self._visible()
        for scenario in shown:
            details = scenarios.cells_text(scenario.positions)
            if scenario.comment:
                details += "\n" + scenario.comment
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(scenario.name),
                subtitle=GLib.markup_escape_text(details),
            )
            for icon, tooltip, handler in (
                ("media-playback-start-symbolic", _("Show"), self._on_show),
                ("document-edit-symbolic", _("Edit"), self._on_edit),
                ("user-trash-symbolic", _("Delete"), self._on_delete),
            ):
                button = Gtk.Button(
                    icon_name=icon,
                    valign=Gtk.Align.CENTER,
                    tooltip_text=tooltip,
                    css_classes=["flat"],
                )
                button.connect("clicked", handler, scenario)
                row.add_suffix(button)
            self.scenario_list.append(row)
        self.list_group.set_visible(bool(shown))
        self.empty_group.set_visible(not shown)
        self.edit_group.set_sensitive(self._edit_blocked() is None)
        self.values_group.set_sensitive(self._edit_blocked() is None)
        self.on_result_changed()
        self.on_changed()

    def _on_show(self, _button, scenario: Scenario) -> None:
        for pos in scenario.positions:
            message = protection.blocked(self.sheet, "edit", Range.cell(*pos))
            if message is not None:
                self.window.toast(message)
                return
        self.workbook.execute(book_ops.show_scenario(self.sheet, scenario))
        self.window.toast(_("Showing scenario “{name}”").format(name=scenario.name))

    def _on_edit(self, _button, scenario: Scenario) -> None:
        message = self._edit_blocked(scenario)
        if message is not None:
            self.window.toast(message)
            return
        self.editing = scenario
        self.edit_group.set_title(_("Edit Scenario"))
        self.save_button.set_label(_("_Save"))
        self.cancel_edit_button.set_visible(True)
        self.name_row.set_text(scenario.name)
        self.comment_row.set_text(scenario.comment)
        self.locked_row.set_active(scenario.locked)
        self.hidden_row.set_active(scenario.hidden)
        self._set_cells(dict(scenario.cells))
        self.name_row.grab_focus()

    def _on_delete(self, _button, scenario: Scenario) -> None:
        message = self._edit_blocked(scenario)
        if message is not None:
            self.window.toast(message)
            return
        if self.editing is scenario:
            self.on_cancel_edit()
        remaining = [s for s in self.sheet.scenarios if s is not scenario]
        self.workbook.execute(SetScenarios(self.sheet, remaining, "Delete Scenario"))
        self.window.toast(
            _("Deleted scenario “{name}” (Ctrl+Z to undo)").format(name=scenario.name)
        )

    # ---------------------------------------------------- new / edited one

    def _set_cells(self, values: dict) -> None:
        """Show the changing cells (cells_row) with `values` {pos: raw}."""
        self.cells_row.set_text(scenarios.cells_text(values))
        self._rebuild_value_rows(values)

    @Gtk.Template.Callback()
    def on_cells_changed(self, *_args):
        try:
            positions = scenarios.parse_cells(self.cells_row.get_text())
        except ValueError:
            positions = None
        mark_error(self.cells_row, positions is None and bool(self.cells_row.get_text().strip()))
        if positions is not None and positions != list(self._value_rows):
            # typed values stay; new cells start with their current values
            current = dict(scenarios.current_values(self.sheet, positions))
            values = {}
            for pos in positions:
                row = self._value_rows.get(pos)
                values[pos] = row if row is not None else current[pos]
            self._rebuild_value_rows(values)
        self.on_changed()

    def _rebuild_value_rows(self, values: dict) -> None:
        """values: {pos: raw or an existing row (keeps its text)}."""
        for row in list(self._value_rows.values()):
            self.values_group.remove(row)
        rows = {}
        for pos, value in values.items():
            if isinstance(value, Adw.EntryRow):
                text = value.get_text()
            else:
                text = scenarios.value_text(self.sheet, pos, value, self.locale)
            row = Adw.EntryRow(title=scenarios.cells_text([pos]), text=text)
            row.connect("changed", self.on_changed)
            row.connect("entry-activated", self.on_save)
            self.values_group.add(row)
            rows[pos] = row
        self._value_rows = rows

    def _inputs(self) -> Scenario | None:
        """The scenario typed in, or None if anything is invalid."""
        name = self.name_row.get_text().strip()
        if scenarios.name_problem(self.sheet.scenarios, name, self.editing) is not None:
            return None
        if not self._value_rows:
            return None
        cells = []
        for pos, row in self._value_rows.items():
            try:
                cells.append((pos, scenarios.parse_value(row.get_text(), self.locale)))
            except ValueError:
                return None
        user = self.editing.user if self.editing is not None else _author()
        return Scenario(
            name,
            tuple(cells),
            self.comment_row.get_text().strip(),
            user,
            self.locked_row.get_active(),
            self.hidden_row.get_active(),
        )

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.save_button.set_sensitive(self._inputs() is not None)
        name = self.name_row.get_text().strip()
        taken = scenarios.name_problem(self.sheet.scenarios, name, self.editing) == "taken"
        mark_error(self.name_row, taken)
        for pos, row in self._value_rows.items():
            try:
                scenarios.parse_value(row.get_text(), self.locale)
                mark_error(row, False)
            except ValueError:
                mark_error(row, True)

    @Gtk.Template.Callback()
    def on_save(self, *_args):
        scenario = self._inputs()
        if scenario is None:
            return
        message = self._edit_blocked(self.editing)
        if message is not None:
            self.window.toast(message)
            return
        if self.editing is None:
            changed = [*self.sheet.scenarios, scenario]
            label = "Add Scenario"
        else:
            changed = [scenario if s is self.editing else s for s in self.sheet.scenarios]
            label = "Edit Scenario"
        self.workbook.execute(SetScenarios(self.sheet, changed, label))
        self.on_cancel_edit()

    @Gtk.Template.Callback()
    def on_cancel_edit(self, *_args):
        self.editing = None
        self.edit_group.set_title(_("New Scenario"))
        self.save_button.set_label(_("_Add Scenario"))
        self.cancel_edit_button.set_visible(False)
        self.name_row.set_text("")
        self.comment_row.set_text("")
        self.locked_row.set_active(True)
        self.hidden_row.set_active(False)
        self.on_cells_changed()

    # ------------------------------------------------------------ summary

    def _results(self) -> list | None:
        """Result cells (sheet, row, col); [] for none, None if invalid."""
        text = self.result_row.get_text()
        if not text.strip():
            return []
        try:
            return [(self.sheet, r, c) for r, c in scenarios.parse_cells(text)]
        except ValueError:
            return None

    @Gtk.Template.Callback()
    def on_result_changed(self, *_args):
        results = self._results()
        mark_error(self.result_row, results is None)
        self.summary_button.set_sensitive(results is not None and bool(self._visible()))

    @Gtk.Template.Callback()
    def on_summary(self, *_args):
        results = self._results()
        shown = self._visible()
        if results is None or not shown:
            return
        made = []

        def build():
            command, report = book_ops.scenario_summary(self.workbook, self.sheet, shown, results)
            made.append(report)
            return command

        if self._execute(build):
            self.window.select_sheet(made[0])
            self.close()
