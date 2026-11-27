"""Create or edit a pivot table (core.pivots): source, place, the role of
each source column, filter items and totals."""

from gi.repository import Adw, Gtk

from ...core.editing import book_ops
from ...core.editing.commands import OperationError
from ...core.editing.navigation import current_region
from ...core.features import pivots
from ...core.features.pivots import PivotTable
from ...core.model.address import MAX_COLS, cell_name, parse_cell
from ..feedback import mark_error

ROLES = ("none", "rows", "cols", "values", "filter")


def _role_labels() -> list[str]:
    return [_("Not Used"), _("Rows"), _("Columns"), _("Values"), _("Filter")]


def _function_labels() -> list[str]:
    return [_("Sum"), _("Count"), _("Average"), _("Minimum"), _("Maximum")]  # pivots.FUNCTIONS


class _FieldRows:
    """The role row of a source column and its function row (values only)."""

    def __init__(self, dialog: PivotDialog, field: str, role: str, function: str):
        self.field = field
        self.role_row = Adw.ComboRow(
            title=field, model=Gtk.StringList.new(_role_labels()), css_classes=["property"]
        )
        self.role_row.set_selected(ROLES.index(role))
        self.function_row = Adw.ComboRow(
            title=_("Summarize “{field}” by").format(field=field),
            model=Gtk.StringList.new(_function_labels()),
        )
        self.function_row.set_selected(pivots.FUNCTIONS.index(function))
        self.role_row.connect("notify::selected", dialog.on_roles_changed)
        self.function_row.connect("notify::selected", dialog.on_changed)

    @property
    def role(self) -> str:
        return ROLES[self.role_row.get_selected()]

    @property
    def function(self) -> str:
        return pivots.FUNCTIONS[self.function_row.get_selected()]


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/pivot_dialog.ui")
class PivotDialog(Adw.Dialog):
    __gtype_name__ = "ExquiPivotDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    source_row: Adw.EntryRow = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    new_sheet_row: Adw.SwitchRow = Gtk.Template.Child()
    location_row: Adw.EntryRow = Gtk.Template.Child()
    fields_group: Adw.PreferencesGroup = Gtk.Template.Child()
    filters_group: Adw.PreferencesGroup = Gtk.Template.Child()
    row_totals_row: Adw.SwitchRow = Gtk.Template.Child()
    col_totals_row: Adw.SwitchRow = Gtk.Template.Child()
    delete_button: Gtk.Button = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, pivot: PivotTable | None = None, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.workbook = window.workbook
        grid = window.grid()
        self.sheet = grid.sheet
        self.editing = pivot
        self._source = None  # pivots.Source of the typed range
        self._fields: list[_FieldRows] = []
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
        self._listener = self.workbook.connect("changed", lambda _wb, _cs: self.on_changed())
        self._loading = False
        self.on_source_changed()

    @Gtk.Template.Callback()
    def on_closed(self, *_args):
        self.workbook.disconnect(self._listener)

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
        """Rows for the source's columns; roles kept by name (else from the
        edited pivot, else the first text column as rows and the last
        numeric one as values)."""
        old = {f.field: (f.role, f.function) for f in self._fields}
        for rows in self._fields:
            self.fields_group.remove(rows.role_row)
            self.fields_group.remove(rows.function_row)
        self._fields = []
        defaults = self._default_roles()
        for field in self._source.fields:
            role, function = old.get(field) or defaults.get(field, ("none", "sum"))
            rows = _FieldRows(self, field, role, function)
            self.fields_group.add(rows.role_row)
            self.fields_group.add(rows.function_row)
            self._fields.append(rows)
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
        for rows in self._fields:
            rows.function_row.set_visible(rows.role == "values")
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
                switch.connect("notify::active", self.on_changed)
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
        self.workbook.execute(command)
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
