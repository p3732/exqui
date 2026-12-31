# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sidebar with the settings of a pivot table (core.pivots): source, place, column roles, filters,
totals."""

from contextlib import contextmanager
from dataclasses import replace

from gi.repository import Adw, Gio, GObject, Gtk

from ...core.base.address import MAX_COLS, Range, cell_name, parse_cell
from ...core.editing.navigation import current_region
from ...core.features import pivots
from ...core.model.pivot_table import PivotTable
from ...core.util.mainloop import SourceId
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak, weak_callback
from .sidebar import SidebarContent

ROLES = ("none", "rows", "cols", "values", "filter")  # entries of the role rows
SELECTION_DELAY = 200  # ms, finding and reading large data takes long


class PivotField(GObject.Object):
    """A column of the source, its role and (values) how it is summarized."""

    __gtype_name__ = "ExquiPivotField"

    field = GObject.Property(type=str, default="")
    role_index = GObject.Property(type=GObject.TYPE_UINT)  # ROLES; like AdwComboRow:selected
    function_index = GObject.Property(type=GObject.TYPE_UINT)  # pivots.FUNCTIONS

    @property
    def role(self) -> str:
        return ROLES[self.role_index]

    @property
    def function(self) -> str:
        return pivots.FUNCTIONS[self.function_index]


def _take_selected(row, name: str) -> None:
    """The selection of `row` (a combo row bound to item.`name`) back into its item."""
    item, selected = row.item, row.get_selected()
    if item is not None and selected not in (item.get_property(name), Gtk.INVALID_LIST_POSITION):
        item.set_property(name, selected)  # only changes: a Python property notifies any set


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/pivot_role_row.ui")
class PivotRoleRow(Adw.ComboRow):
    __gtype_name__ = "ExquiPivotRoleRow"

    item = GObject.Property(type=PivotField)  # shown via Blueprint bindings

    @Gtk.Template.Callback()
    def on_selected(self, *_args):
        _take_selected(self, "role-index")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/pivot_function_row.ui")
class PivotFunctionRow(Adw.ComboRow):
    __gtype_name__ = "ExquiPivotFunctionRow"

    item = GObject.Property(type=PivotField)  # shown via Blueprint bindings

    @Gtk.Template.Callback()
    def summarize_title(self, _row, field: str) -> str:
        return _("Summarize “{field}” by").format(field=field)

    @Gtk.Template.Callback()
    def is_values(self, _row, role_index: int) -> bool:
        return ROLES[role_index] == "values"

    @Gtk.Template.Callback()
    def on_selected(self, *_args):
        _take_selected(self, "function-index")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/pivot_sidebar.ui")
class PivotSidebar(SidebarContent):
    """Follows the active cell: settings of its pivot table, else for a new one with the selected
    data. Changed inputs stay until they are applied or canceled.

    Emits "apply" (sheet, old pivot or None, new pivot, on a new sheet) and "delete" (sheet,
    pivot)."""

    __gtype_name__ = "ExquiPivotSidebar"
    __gsignals__ = {
        "apply": (GObject.SignalFlags.RUN_FIRST, None, (object, object, object, bool)),
        "delete": (GObject.SignalFlags.RUN_FIRST, None, (object, object)),
    }

    data_group: Adw.PreferencesGroup = Gtk.Template.Child()
    source_row: Adw.EntryRow = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    new_sheet_row: Adw.SwitchRow = Gtk.Template.Child()
    location_row: Adw.EntryRow = Gtk.Template.Child()
    fields_group: Adw.PreferencesGroup = Gtk.Template.Child()
    field_entries: Gio.ListStore = Gtk.Template.Child()
    filters_group: Adw.PreferencesGroup = Gtk.Template.Child()
    row_totals_row: Adw.SwitchRow = Gtk.Template.Child()
    col_totals_row: Adw.SwitchRow = Gtk.Template.Child()
    delete_button: Gtk.Button = Gtk.Template.Child()
    cancel_button: Gtk.Button = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._field_rows: list[Adw.ComboRow] = []  # role and function row per field
        self._filter_rows: dict[str, tuple[Adw.ExpanderRow, dict[str, Adw.SwitchRow]]] = {}
        self._loading = False  # inputs are set by code
        self._selection_timer = SourceId()
        self.clear()

    def clear(self) -> None:
        """Forget the workbook."""
        self.workbook = None
        self.reset()
        with self._load():
            self._show_fields({})

    def reset(self) -> None:
        """Drop changed inputs, the next `show_selection` loads them anew."""
        self._selection_timer.remove()
        self._changed = False
        self.sheet = None  # of the pivot table, or of the selection for a new one
        self.editing: PivotTable | None = None
        self._selected = None  # arguments of the last show_selection
        self._data: Range | None = None  # source proposed for the selection
        self._area = self._source = None  # parsed source range and what it holds
        self._outdated = False  # the source's cells changed

    @contextmanager
    def _load(self):
        self._loading, before = True, self._loading
        try:
            yield
        finally:
            self._loading = before

    # ------------------------------------------------------------ what to show

    def show_selection(
        self, workbook, sheet, selection: Range | None, active: tuple[int, int] | None
    ) -> None:
        """`selection` and `active` cell of `sheet`, None on chart sheets."""
        self.workbook = workbook
        selected = sheet, selection, active
        if self._changed:
            if self._still_valid():
                self._selected = selected
                if self._outdated:
                    with self._load():
                        self._read_source()
                self._update()
                return
            self.reset()
        pivot = pivots.at(sheet, *active) if active is not None else None
        if pivot is not None:
            self._selection_timer.remove()
            if self._outdated or sheet is not self.sheet or pivot != self.editing:
                self._load_pivot(sheet, pivot)
        elif self._selected is None or self.editing is not None:
            self._propose(*selected)
        elif selected != self._selected or self._outdated:
            self._selection_timer.add_timeout(
                SELECTION_DELAY, weak_callback(self._propose_selected)
            )
        self._selected = selected

    def data_changed(self, cs) -> None:
        """Changes of the workbook (ChangeSet), before `show_selection`."""
        if self._area is None or cs.structure:
            self._outdated = True
        elif pivots.uses_cells(PivotTable("", self._area, (0, 0)), cs.cells):
            self._outdated = True

    def _still_valid(self) -> bool:
        """Whether the changed inputs belong to something that still exists as it was."""
        if self.sheet not in self.workbook.sheets:
            return False
        if self.editing is None:
            return True
        for pivot in self.sheet.pivots:
            # the area changes with every refresh
            if replace(pivot, area=None) == replace(self.editing, area=None):
                self.editing = pivot
                return True
        return False

    def _load_pivot(self, sheet, pivot: PivotTable) -> None:
        self.sheet, self.editing, self._data, self._changed = sheet, pivot, None, False
        with self._load():
            self.source_row.set_text(_local(pivot.source_text, sheet.name))
            self.name_row.set_text(pivot.name)
            self.new_sheet_row.set_active(False)
            self.location_row.set_text(cell_name(*pivot.anchor))
            self.row_totals_row.set_active(pivot.row_totals)
            self.col_totals_row.set_active(pivot.col_totals)
            self._read_source(keep=False)
        self._update()

    def _propose_selected(self) -> None:
        self._propose(*self._selected)

    def _propose(self, sheet, selection: Range | None, active: tuple[int, int] | None) -> None:
        """A new pivot table of the selection, or of the data around the active cell."""
        if self._changed:
            return
        known = self.editing is None and sheet is self.sheet and not self._outdated
        if known and self._data is not None and selection is not None and selection.is_cell:
            if self._data.contains(*active):
                return
        data = selection
        if selection is not None and selection.is_cell:
            data = current_region(sheet, *active)
        if data is not None and data.rows < 2:
            data = None  # no header and values
        if known and data in (None, self._data):
            return
        self.sheet, self.editing, self._data = sheet, None, data
        with self._load():
            self.source_row.set_text(data.to_a1() if data is not None else "")
            self.name_row.set_text(pivots.unique_name(self.workbook))
            self.new_sheet_row.set_active(True)
            # beside the data, one column apart
            beside = (data.top, min(data.right + 2, MAX_COLS - 1)) if data is not None else (0, 0)
            self.location_row.set_text(cell_name(*beside))
            self.row_totals_row.set_active(True)
            self.col_totals_row.set_active(True)
            self._read_source(keep=False)
        self._update()

    # -------------------------------------------------------------- fields

    @property
    def _fields(self) -> list[PivotField]:
        return list(self.field_entries)

    def _read_source(self, keep: bool = True) -> None:
        """Read the typed range. keep: the roles of columns that are still there."""
        text = self.source_row.get_text()
        try:
            area = pivots.parse_source(text, self.sheet.name)
        except ValueError:
            area = None
        if area != self._area or self._outdated:
            self._area, self._outdated = area, False
            probe = PivotTable("", area, (0, 0)) if area is not None else None
            self._source = pivots.read_source(self.workbook, probe) if probe is not None else None
        mark_error(self.source_row, bool(text.strip()) and self._source is None)
        if self._source is None and keep:
            return  # maybe still typing
        old = {f.field: (f.role, f.function) for f in self._fields} if keep else {}
        fields = self._source.fields if self._source is not None else []
        if not keep or fields != [f.field for f in self._fields]:
            defaults = self._default_roles() if self._source is not None else {}
            self._show_fields({f: old.get(f) or defaults.get(f, ("none", "sum")) for f in fields})
        self._rebuild_filters(keep)

    def _show_fields(self, roles: dict[str, tuple[str, str]]) -> None:
        """Two rows for each field with its role and function."""
        for row in self._field_rows:
            self.fields_group.remove(row)
        self._field_rows = []
        entries = [
            PivotField(
                field=field,
                role_index=ROLES.index(role),
                function_index=pivots.FUNCTIONS.index(function),
            )
            for field, (role, function) in roles.items()
        ]
        self.field_entries.splice(0, self.field_entries.get_n_items(), entries)
        for item in entries:
            connect_weak(item, "notify::role-index", self._on_roles_changed)
            connect_weak(item, "notify::function-index", self.on_changed)
            for row in (PivotRoleRow(item=item), PivotFunctionRow(item=item)):
                self.fields_group.add(row)
                self._field_rows.append(row)
        self.fields_group.set_visible(bool(entries))

    def _default_roles(self) -> dict:
        """Of the edited pivot, else first text column as rows, last numeric one as values."""
        p = self.editing
        if p is not None:
            roles = {f: ("rows", "sum") for f in p.rows}
            roles.update({f: ("cols", "sum") for f in p.cols})
            roles.update({f: ("values", fn) for f, fn in p.values})
            roles.update({f: ("filter", "sum") for f, _items in p.filters if f not in roles})
            return roles
        fields, records = self._source.fields, self._source.records

        def numeric(i):
            return records and all(
                isinstance(r[i], (int, float)) and not isinstance(r[i], bool)
                for r in records
                if r[i] is not None
            )

        roles = {}
        text_cols = [f for i, f in enumerate(fields) if not numeric(i)]
        num_cols = [f for i, f in enumerate(fields) if numeric(i)]
        if text_cols:
            roles[text_cols[0]] = ("rows", "sum")
        if num_cols:
            roles[num_cols[-1]] = ("values", "sum")
        return roles

    def _on_roles_changed(self, *_args):
        if not self._loading:
            self._rebuild_filters()
        self.on_changed()

    def _rebuild_filters(self, keep: bool = True) -> None:
        """keep: the shown items, else those of the edited pivot."""
        shown_before = {f: set(items) for f, items in self.editing.filters} if self.editing else {}
        if keep:
            for field, (_expander, switches) in self._filter_rows.items():
                shown_before[field] = {i for i, row in switches.items() if row.get_active()}
        for expander, _switches in self._filter_rows.values():
            self.filters_group.remove(expander)
        self._filter_rows = {}
        for rows in self._fields:
            if rows.role != "filter" or self._source is None:
                continue
            items = pivots.items(self._source, rows.field)
            shown = shown_before.get(rows.field)
            expander = Adw.ExpanderRow(title=rows.field, use_markup=False)
            switches = {}
            for item in items:
                active = shown is None or item in shown
                switch = Adw.SwitchRow(title=item, use_markup=False, active=active)
                connect_weak(switch, "notify::active", self.on_changed)
                expander.add_row(switch)
                switches[item] = switch
            self.filters_group.add(expander)
            self._filter_rows[rows.field] = (expander, switches)
        self.filters_group.set_visible(bool(self._filter_rows))

    # ---------------------------------------------------------- the result

    def _pivot(self) -> PivotTable | None:
        if self._area is None or self._source is None or not self._fields:
            return None
        name = self.name_row.get_text().strip()
        taken = {
            p.name.casefold()
            for s in self.workbook.sheets
            for p in s.pivots
            if p is not self.editing
        }
        if not name or name.casefold() in taken:
            return None
        by_role = {role: [f for f in self._fields if f.role == role] for role in ROLES}
        if not by_role["values"] and not by_role["rows"]:
            return None
        anchor = (0, 0)
        if not self.new_sheet_row.get_active():
            try:
                anchor = parse_cell(self.location_row.get_text().strip().replace("$", ""))
            except ValueError:
                return None
            own_sheet = self._area.sheet.casefold() == self.sheet.name.casefold()
            if own_sheet and self._area.range.contains(*anchor):
                return None  # the output would overwrite its own data
        filters = []
        for field, (_expander, switches) in self._filter_rows.items():
            shown = tuple(item for item, row in switches.items() if row.get_active())
            if len(shown) < len(switches):
                filters.append((field, shown))
        return PivotTable(
            name,
            self._area,
            anchor,
            tuple(f.field for f in by_role["rows"]),
            tuple(f.field for f in by_role["cols"]),
            tuple((f.field, f.function) for f in by_role["values"]),
            tuple(filters),
            self.row_totals_row.get_active(),
            self.col_totals_row.get_active(),
        )

    def _update(self) -> None:
        """Everything that depends on the inputs."""
        edit = self.editing is not None
        self.data_group.set_title(_("Edit Pivot Table") if edit else _("New Pivot Table"))
        self.data_group.set_description(
            _("Pivot table on “{sheet}”").format(sheet=self.sheet.name)
            if edit
            else _(
                "A range with column names in its first row; the table updates when the data changes"
            )
        )
        self.new_sheet_row.set_visible(not edit)
        self.location_row.set_sensitive(not self.new_sheet_row.get_active())
        for expander, switches in self._filter_rows.values():
            n = sum(1 for row in switches.values() if row.get_active())
            expander.set_subtitle(
                _("{shown} of {count} shown").format(shown=n, count=len(switches))
            )
        self.delete_button.set_visible(edit)
        self.cancel_button.set_visible(self._changed)
        self.apply_button.set_label(_("_Save") if edit else _("_Insert"))
        self.apply_button.set_sensitive((self._changed or not edit) and self._pivot() is not None)

    @Gtk.Template.Callback()
    def on_source_changed(self, *_args):
        if not self._loading:
            with self._load():
                self._read_source()
        self.on_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if not self._loading:
            self._changed = True
            self._selection_timer.remove()
            self._update()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        workbook, selected = self.workbook, self._selected
        self.reset()
        self.show_selection(workbook, *selected)

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        pivot = self._pivot()
        if pivot is not None:
            self.emit("apply", self.sheet, self.editing, pivot, self.new_sheet_row.get_active())

    @Gtk.Template.Callback()
    def on_delete(self, *_args):
        if self.editing is not None:
            self.emit("delete", self.sheet, self.editing)


def _local(text: str, sheet_name: str) -> str:
    """Drop the sheet prefix for the shown sheet's own ranges."""
    sheet_text, bang, rest = text.rpartition("!")
    name = sheet_text.strip("'").replace("''", "'")
    return rest.replace("$", "") if bang and name.casefold() == sheet_name.casefold() else text
