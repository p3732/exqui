# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sidebar to add, edit, show and delete scenarios; summary report (core.scenarios)."""

from contextlib import contextmanager

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ...core.base.address import Range
from ...core.editing import guards
from ...core.features import scenarios
from ...core.model.operations import Operation
from ...core.model.scenario import Scenario
from ...core.model.sheet import Sheet
from ...core.text.localization import CANONICAL
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak, weak_callback
from ..util.list_entry import ListEntry, show_entries
from .sidebar import SidebarContent


def _author() -> str:
    """Real user name, or "" if unknown."""
    name = GLib.get_real_name()
    return "" if name in ("", "Unknown") else name


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/scenario_row.ui")
class ScenarioRow(Adw.ActionRow):
    """Item value: the Scenario. Emits "show-scenario", "edit" and "delete"."""

    __gtype_name__ = "ExquiScenarioRow"
    __gsignals__ = {
        name: (GObject.SignalFlags.RUN_FIRST, None, ())
        for name in ("show-scenario", "edit", "delete")
    }

    item = GObject.Property(type=ListEntry)  # shown via Blueprint bindings
    editable = GObject.Property(type=bool, default=True)

    @Gtk.Template.Callback()
    def on_show(self, _button):
        self.emit("show-scenario")

    @Gtk.Template.Callback()
    def on_edit(self, _button):
        self.emit("edit")

    @Gtk.Template.Callback()
    def on_delete(self, _button):
        self.emit("delete")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/scenario_sidebar.ui")
class ScenarioSidebar(SidebarContent):
    """A new scenario is for the selected cells, until other cells or values are typed.

    Emits "show-scenario" and "delete" (scenario), "save" (old one or None, new one), "summary"
    (scenarios, positions of the result cells)."""

    __gtype_name__ = "ExquiScenarioSidebar"
    __gsignals__ = {
        "show-scenario": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "delete": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "save": (GObject.SignalFlags.RUN_FIRST, None, (object, object)),
        "summary": (GObject.SignalFlags.RUN_FIRST, None, (object, object)),
    }

    edit_group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    cells_row: Adw.EntryRow = Gtk.Template.Child()
    comment_row: Adw.EntryRow = Gtk.Template.Child()
    locked_row: Adw.SwitchRow = Gtk.Template.Child()
    hidden_row: Adw.SwitchRow = Gtk.Template.Child()
    values_group: Adw.PreferencesGroup = Gtk.Template.Child()
    cancel_button: Gtk.Button = Gtk.Template.Child()
    save_button: Gtk.Button = Gtk.Template.Child()
    list_group: Adw.PreferencesGroup = Gtk.Template.Child()  # shown while there are entries
    scenario_list: Gtk.ListBox = Gtk.Template.Child()
    scenario_entries: Gio.ListStore = Gtk.Template.Child()
    result_row: Adw.EntryRow = Gtk.Template.Child()
    summary_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sheet: Sheet | None = None
        self.locale = CANONICAL
        self.editing: Scenario | None = None
        self._ranges: tuple[Range, ...] = ()  # selected
        self._listed = None  # what the list shows
        self._loading = False  # inputs are set by code
        self._typed = False  # cells or values
        # (row, col) -> Adw.EntryRow of the changing cells' values
        self._value_rows: dict[tuple[int, int], Adw.EntryRow] = {}
        self.scenario_list.bind_model(self.scenario_entries, weak_callback(self._create_row))

    @contextmanager
    def _load(self):
        self._loading, before = True, self._loading
        try:
            yield
        finally:
            self._loading = before

    def reset(self) -> None:
        """Forget the sheet and all inputs."""
        if self.sheet is None:
            return
        self._stop_editing()
        self.result_row.set_text("")
        self.scenario_entries.remove_all()
        self.sheet = self._listed = None

    def show_scenarios(self, sheet: Sheet, ranges: tuple[Range, ...], locale) -> None:
        """Those of `sheet`, a new one is for the selected `ranges`."""
        if sheet is not self.sheet:
            self.reset()
        self.sheet, self._ranges, self.locale = sheet, ranges, locale
        if self.editing is not None:
            # equal, but another object after undo
            self.editing = next((s for s in sheet.scenarios if s == self.editing), None)
            if self.editing is None:
                self._stop_editing()
        self._list_scenarios()
        self._follow_selection()
        self._update()

    # --------------------------------------------------------------- list

    def _visible(self) -> list[Scenario]:
        """Hidden scenarios are not listed while the sheet is protected."""
        if self.sheet.protection is None:
            return list(self.sheet.scenarios)
        return [s for s in self.sheet.scenarios if not s.hidden]

    def _can_edit(self, scenario: Scenario | None = None) -> bool:
        """Whether protection allows to change the scenarios (or this one)."""
        if guards.blocked(self.sheet, Operation.SCENARIO) is not None:
            return False
        return scenario is None or self.sheet.protection is None or not scenario.locked

    def _list_scenarios(self) -> None:
        listed = [(s, self._can_edit(s)) for s in self._visible()]
        if listed == self._listed:
            return
        self._listed = listed
        entries = []
        for scenario, _editable in listed:
            details = scenarios.cells_text(scenario.positions)
            if scenario.comment:
                details += "\n" + scenario.comment
            entries.append(ListEntry(scenario.name, details, scenario))
        show_entries(self.scenario_entries, entries)

    def _create_row(self, item: ListEntry) -> ScenarioRow:
        row = ScenarioRow(item=item, editable=self._can_edit(item.value))
        connect_weak(row, "show-scenario", self._on_show)
        connect_weak(row, "edit", self._on_edit)
        connect_weak(row, "delete", self._on_delete)
        return row

    def _on_show(self, row: ScenarioRow) -> None:
        self.emit("show-scenario", row.item.value)

    def _on_edit(self, row: ScenarioRow) -> None:
        self.edit(row.item.value)

    def _on_delete(self, row: ScenarioRow) -> None:
        self.emit("delete", row.item.value)

    # ---------------------------------------------------- new / edited one

    def edit(self, scenario: Scenario) -> None:
        """Load `scenario` into the fields; saving replaces it."""
        self.editing, self._typed = scenario, False
        with self._load():
            self.name_row.set_text(scenario.name)
            self.comment_row.set_text(scenario.comment)
            self.locked_row.set_active(scenario.locked)
            self.hidden_row.set_active(scenario.hidden)
            self.cells_row.set_text(scenarios.cells_text(scenario.positions))
            self._show_values(dict(scenario.cells))
        self._update()
        self.name_row.grab_focus()  # also scrolls up to it

    def _stop_editing(self) -> None:
        """Empty inputs, the next update takes the selected cells."""
        self.editing, self._typed = None, False
        with self._load():
            for row in (self.name_row, self.comment_row, self.cells_row):
                row.set_text("")
            self.locked_row.set_active(True)
            self.hidden_row.set_active(False)
            self._show_values({})

    def _follow_selection(self) -> None:
        if self.editing is not None or self._typed:
            return
        if not 0 < sum(r.rows * r.cols for r in self._ranges) <= scenarios.MAX_CELLS:
            return  # keeps the last ones
        positions = [pos for r in self._ranges for pos in r.cells()]
        with self._load():
            self.cells_row.set_text(", ".join(r.to_a1() for r in self._ranges))
            self._show_values(dict(scenarios.current_values(self.sheet, positions)))

    def _show_values(self, values: dict) -> None:
        """A row for each {pos: raw}, or None to keep the text of its row."""
        texts = {
            pos: None if raw is None else scenarios.value_text(self.sheet, pos, raw, self.locale)
            for pos, raw in values.items()
        }
        if list(texts) != list(self._value_rows):
            before = self._value_rows
            for row in before.values():
                self.values_group.remove(row)
            self._value_rows = {}
            for pos, text in texts.items():
                text = before[pos].get_text() if text is None else text
                row = Adw.EntryRow(title=scenarios.cells_text([pos]), text=text)
                connect_weak(row, "changed", self._on_value_changed)
                connect_weak(row, "entry-activated", self.on_save)
                self.values_group.add(row)
                self._value_rows[pos] = row
            return
        for pos, text in texts.items():
            row = self._value_rows[pos]
            if text is not None and row.get_text() != text:
                row.set_text(text)

    def _positions(self) -> list[tuple[int, int]] | None:
        """Typed cells, None if invalid."""
        try:
            return scenarios.parse_cells(self.cells_row.get_text())
        except ValueError:
            return None

    @Gtk.Template.Callback()
    def on_cells_changed(self, *_args):
        if self._loading:
            return
        self._typed = True
        positions = self._positions()
        if positions is not None:
            # typed values stay; new cells start with their current values
            current = dict(scenarios.current_values(self.sheet, positions))
            with self._load():
                self._show_values(
                    {pos: None if pos in self._value_rows else current[pos] for pos in positions}
                )
        self._update()

    def _on_value_changed(self, _row) -> None:
        if not self._loading:
            self._typed = True
            self._update()

    def _inputs(self) -> Scenario | None:
        """The scenario typed in, or None if anything is invalid."""
        name = self.name_row.get_text().strip()
        if scenarios.name_problem(self.sheet.scenarios, name, self.editing) is not None:
            return None
        if not self._value_rows or self._positions() is None:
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

    def _update(self) -> None:
        """Everything that depends on the inputs."""
        edit = self.editing is not None
        self.edit_group.set_title(_("Edit Scenario") if edit else _("New Scenario"))
        self.save_button.set_label(_("_Save") if edit else _("_Add Scenario"))
        self.cancel_button.set_visible(edit or self._typed)
        self.save_button.set_sensitive(self._inputs() is not None)
        for group in (self.edit_group, self.values_group):
            group.set_sensitive(self._can_edit(self.editing))
        name = self.name_row.get_text().strip()
        # an empty name only disables saving
        problem = scenarios.name_problem(self.sheet.scenarios, name, self.editing)
        mark_error(self.name_row, bool(name) and problem is not None)
        typed = bool(self.cells_row.get_text().strip())
        mark_error(self.cells_row, typed and self._positions() is None)
        for row in self._value_rows.values():
            try:
                scenarios.parse_value(row.get_text(), self.locale)
                mark_error(row, False)
            except ValueError:
                mark_error(row, True)
        self.on_result_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if not self._loading:
            self._update()

    @Gtk.Template.Callback()
    def on_save(self, *_args):
        scenario = self._inputs()
        if scenario is None:
            return
        self.emit("save", self.editing, scenario)
        if scenario in self.sheet.scenarios:  # not refused
            self.on_cancel()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self._stop_editing()
        self._follow_selection()
        self._update()

    # ------------------------------------------------------------ summary

    def _results(self) -> list[tuple[int, int]] | None:
        """Result cells; [] for none, None if invalid."""
        text = self.result_row.get_text()
        try:
            return scenarios.parse_cells(text) if text.strip() else []
        except ValueError:
            return None

    @Gtk.Template.Callback()
    def on_result_changed(self, *_args):
        if self.sheet is None:
            return
        results = self._results()
        mark_error(self.result_row, results is None)
        self.summary_button.set_sensitive(results is not None and bool(self._visible()))

    @Gtk.Template.Callback()
    def on_summary(self, *_args):
        results, shown = self._results(), self._visible()
        if results is not None and shown:
            self.emit("summary", shown, results)
