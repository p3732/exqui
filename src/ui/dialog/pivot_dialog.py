# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Create or edit a pivot table (core.pivots): source, place, column roles, filters, totals."""

from gi.repository import Adw, Gio, GObject, Gtk

from ...core.base.address import MAX_COLS, cell_name, parse_cell
from ...core.editing import book_ops
from ...core.editing.commands import OperationError
from ...core.editing.navigation import current_region
from ...core.features import pivots
from ...core.model.pivot_table import PivotTable
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak
from .document_dialog import DocumentDialog

ROLES = ("none", "rows", "cols", "values", "filter")  # entries of the role rows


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


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/pivot_dialog.ui")
class PivotDialog(DocumentDialog):
    __gtype_name__ = "ExquiPivotDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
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
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, pivot: PivotTable | None = None, **kwargs):
        super().__init__(window, **kwargs)
        grid = window.grid()
        self.sheet = grid.sheet
        self.editing = pivot
        self._source = None  # pivots.Source of the typed range
        self._field_rows: list[Adw.ComboRow] = []  # role and function row per field
        self._filter_rows: dict[str, tuple[Adw.ExpanderRow, dict[str, Adw.SwitchRow]]] = {}
        self._loading = True
        if pivot is None:
            sel = grid.selection.range
            rng = sel if not sel.is_cell else current_region(self.sheet, *grid.selection.active)
            self.source_row.set_text(rng.to_a1())
            self.name_row.set_text(pivots.unique_name(self.workbook))
            # beside the data, one column apart
            self.location_row.set_text(cell_name(rng.top, min(rng.right + 2, MAX_COLS - 1)))
            self.window_title.set_title(_("New Pivot Table"))
        else:
            self.source_row.set_text(_local(pivot.source_text, self.sheet.name))
            self.name_row.set_text(pivot.name)
            self.new_sheet_row.set_active(False)
            self.new_sheet_row.set_visible(False)
            self.location_row.set_text(cell_name(*pivot.anchor))
            self.row_totals_row.set_active(pivot.row_totals)
            self.col_totals_row.set_active(pivot.col_totals)
            self.delete_button.set_visible(True)
            self.apply_button.set_label(_("_Save"))
            self.window_title.set_title(_("Edit Pivot Table"))
        self.window_title.set_subtitle(self.sheet.name)
        self._loading = False
        self.on_source_changed()

    def on_document_changed(self) -> None:
        self.on_changed()

    @property
    def _fields(self) -> list[PivotField]:
        return list(self.field_entries)

    # -------------------------------------------------------------- fields

    def _parsed_source(self):
        try:
            area = pivots.parse_source(self.source_row.get_text(), self.sheet.name)
        except ValueError:
            return None, None
        probe = PivotTable("", area, (0, 0))
        return area, pivots.read_source(self.workbook, probe)

    @Gtk.Template.Callback()
    def on_source_changed(self, *_args):
        _area, source = self._parsed_source()
        mark_error(self.source_row, source is None)
        if source is not None and (self._source is None or source.fields != self._source.fields):
            self._source = source
            self._rebuild_fields()
        elif source is not None:
            self._source = source
        self.on_changed()

    def _rebuild_fields(self) -> None:
        """Rows for the source's columns; roles kept by name (else from the edited pivot,
        else first text column as rows, last numeric one as values)."""
        old = {f.field: (f.role, f.function) for f in self._fields}
        for row in self._field_rows:
            self.fields_group.remove(row)
        self._field_rows = []
        defaults = self._default_roles()
        entries = []
        for field in self._source.fields:
            role, function = old.get(field) or defaults.get(field, ("none", "sum"))
            entries.append(
                PivotField(
                    field=field,
                    role_index=ROLES.index(role),
                    function_index=pivots.FUNCTIONS.index(function),
                )
            )
        self.field_entries.splice(0, self.field_entries.get_n_items(), entries)
        for item in entries:
            connect_weak(item, "notify::role-index", self.on_roles_changed)
            connect_weak(item, "notify::function-index", self.on_changed)
            for row in (PivotRoleRow(item=item), PivotFunctionRow(item=item)):
                self.fields_group.add(row)
                self._field_rows.append(row)
        self.on_roles_changed()

    def _default_roles(self) -> dict:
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

    def on_roles_changed(self, *_args):
        self._rebuild_filters()
        self.on_changed()

    def _rebuild_filters(self) -> None:
        shown_before = {
            f: {i for i, row in items.items() if row.get_active()}
            for f, (_exp, items) in self._filter_rows.items()
        }
        if self.editing is not None and not self._filter_rows:
            shown_before = {f: set(items) for f, items in self.editing.filters}
        for expander, _items in self._filter_rows.values():
            self.filters_group.remove(expander)
        self._filter_rows = {}
        for rows in self._fields:
            if rows.role != "filter":
                continue
            items = pivots.items(self._source, rows.field)
            shown = shown_before.get(rows.field)
            expander = Adw.ExpanderRow(title=rows.field)
            switches = {}
            for item in items:
                switch = Adw.SwitchRow(title=item, active=shown is None or item in shown)
                connect_weak(switch, "notify::active", self.on_changed)
                expander.add_row(switch)
                switches[item] = switch
            self.filters_group.add(expander)
            self._filter_rows[rows.field] = (expander, switches)
        self.filters_group.set_visible(bool(self._filter_rows))

    # ---------------------------------------------------------- the result

    def _pivot(self) -> PivotTable | None:
        area, source = self._parsed_source()
        if source is None or not self._fields:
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
            if area.sheet.casefold() == self.sheet.name.casefold() and area.range.contains(*anchor):
                return None  # the output would overwrite its own data
        filters = []
        for field, (_expander, switches) in self._filter_rows.items():
            shown = tuple(item for item, row in switches.items() if row.get_active())
            if len(shown) < len(switches):
                filters.append((field, shown))
        return PivotTable(
            name,
            area,
            anchor,
            tuple(f.field for f in by_role["rows"]),
            tuple(f.field for f in by_role["cols"]),
            tuple((f.field, f.function) for f in by_role["values"]),
            tuple(filters),
            self.row_totals_row.get_active(),
            self.col_totals_row.get_active(),
        )

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if self._loading:
            return
        self.location_row.set_sensitive(not self.new_sheet_row.get_active())
        for expander, switches in self._filter_rows.values():
            n = sum(1 for row in switches.values() if row.get_active())
            expander.set_subtitle(
                _("{shown} of {count} shown").format(shown=n, count=len(switches))
            )
        self.apply_button.set_sensitive(self._pivot() is not None)

    def _execute(self, build) -> bool:
        try:
            command = build()
        except OperationError as e:
            self.window.toast(str(e))
            return False
        self.document.execute(command)
        return True

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        pivot = self._pivot()
        if pivot is None:
            return
        target = []

        def build():
            if self.editing is not None:
                target.append(self.sheet)
                return book_ops.change_pivot(self.sheet, self.editing, pivot)
            command, sheet = book_ops.add_pivot(
                self.workbook, self.sheet, pivot, self.new_sheet_row.get_active()
            )
            target.append(sheet)
            return command

        if self._execute(build):
            self.window.refresh_pivots()
            self.window.select_sheet(target[0])
            self.close()

    @Gtk.Template.Callback()
    def on_delete(self, *_args):
        if self.editing is not None and self._execute(
            lambda: book_ops.delete_pivot(self.sheet, self.editing)
        ):
            self.close()


def _local(text: str, sheet_name: str) -> str:
    """Drop the sheet prefix for the shown sheet's own ranges."""
    sheet_text, bang, rest = text.rpartition("!")
    name = sheet_text.strip("'").replace("''", "'")
    return rest.replace("$", "") if bang and name.casefold() == sheet_name.casefold() else text
