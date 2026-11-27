"""Multi-column sort dialog."""

from gi.repository import Adw, Gtk

from ...core.editing import sheet_ops
from ...core.editing.sorting import SortKey
from ...core.model.address import Range, col_name
from ...core.presentation.formatting import format_value


class _Level:
    """One sort level: column combo row, A→Z/Z→A toggle, remove button."""

    def __init__(self, dialog: SortDialog, column: int, descending: bool = False):
        self.column = column
        self.row = Adw.ComboRow(use_subtitle=True, css_classes=["property"])
        self.order = Adw.ToggleGroup(valign=Gtk.Align.CENTER)
        self.order.add(Adw.Toggle(name="ascending", label="A → Z", tooltip="Ascending"))
        self.order.add(Adw.Toggle(name="descending", label="Z → A", tooltip="Descending"))
        self.order.set_active_name("descending" if descending else "ascending")
        self.remove = Gtk.Button(
            icon_name="edit-delete-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Remove Level"),
            css_classes=["flat"],
        )
        self.remove.connect("clicked", dialog._on_remove, self)
        self.row.add_suffix(self.order)
        self.row.add_suffix(self.remove)
        self.row.connect("notify::selected", dialog._on_column_changed, self)

    @property
    def descending(self) -> bool:
        return self.order.get_active_name() == "descending"


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sort_dialog.ui")
class SortDialog(Adw.Dialog):
    """Sort the table, filter area or data around the active cell."""

    __gtype_name__ = "ExquiSortDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    levels: Gtk.ListBox = Gtk.Template.Child()
    available_group: Adw.PreferencesGroup = Gtk.Template.Child()
    available: Gtk.ListBox = Gtk.Template.Child()
    header_switch: Adw.SwitchRow = Gtk.Template.Child()
    case_switch: Adw.SwitchRow = Gtk.Template.Child()
    sort_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.grid = window.grid()
        self.sheet = self.grid.sheet
        self.target = self.grid.sort_target()
        # includes the header row; header_switch decides if it is data
        data = self.target.data
        top = self.target.header if self.target.header is not None else data.top
        self.region = Range(top, data.left, data.bottom, data.right)
        self._levels: list[_Level] = []
        self._syncing = False
        fixed = self.target.table is not None or self.target.autofilter
        self.header_switch.set_active(self.target.header is not None)
        self.header_switch.set_sensitive(not fixed)
        active_col = self.grid.selection.active[1]
        if not data.left <= active_col <= data.right:
            active_col = data.left
        self._add_level(active_col - data.left)
        self.on_header_changed()

    # ------------------------------------------------------------ levels

    def _column_names(self) -> list[str]:
        has_header = self.header_switch.get_active()
        names = []
        for c in range(self.region.left, self.region.right + 1):
            name = ""
            if has_header:
                cell = self.sheet.cell(self.region.top, c)
                if cell is not None and cell.value is not None:
                    name = format_value(cell.value, cell.style.number_format, self.grid.locale)
            names.append(name or _("Column {column}").format(column=col_name(c)))
        return names

    def _add_level(self, column: int) -> None:
        level = _Level(self, column)
        self._syncing = True
        level.row.set_model(Gtk.StringList.new(self._column_names()))
        level.row.set_selected(column)
        self._syncing = False
        self.levels.append(level.row)
        self._levels.append(level)
        self._sync_levels()

    def _on_remove(self, _button, level: _Level) -> None:
        if len(self._levels) <= 1:
            return
        self._levels.remove(level)
        self.levels.remove(level.row)
        self._sync_levels()

    def _on_column_changed(self, row, _pspec, level: _Level) -> None:
        """Columns are unique: picking another level's column swaps the two."""
        if self._syncing:
            return
        new = row.get_selected()
        self._syncing = True
        for other in self._levels:
            if other is not level and other.column == new:
                other.column = level.column
                other.row.set_selected(other.column)
        self._syncing = False
        level.column = new
        self._sync_levels()

    def _sync_levels(self) -> None:
        """Update titles, remove buttons and available columns."""
        for i, level in enumerate(self._levels):
            level.row.set_title(_("Sort by") if i == 0 else _("Then by"))
            level.remove.set_sensitive(len(self._levels) > 1)
        used = {level.column for level in self._levels}
        while (child := self.available.get_first_child()) is not None:
            self.available.remove(child)
        for column, name in enumerate(self._column_names()):
            if column in used:
                continue
            row = Adw.ActionRow(title=name, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="list-add-symbolic", tooltip_text=_("Add Level")))
            row.column = column
            self.available.append(row)
        self.available_group.set_visible(len(used) < self.region.cols)

    @Gtk.Template.Callback()
    def on_available_activated(self, _listbox, row):
        self._add_level(row.column)

    @Gtk.Template.Callback()
    def on_header_changed(self, *_args):
        self.window_title.set_title(_("Sort"))
        self.window_title.set_subtitle(self._data_range().to_a1())
        names = self._column_names()
        self._syncing = True
        for level in self._levels:
            level.row.set_model(Gtk.StringList.new(names))
            level.row.set_selected(level.column)
        self._syncing = False
        self._sync_levels()

    def _data_range(self) -> Range:
        rng = self.region
        if self.header_switch.get_active() and rng.rows > 1:
            return Range(rng.top + 1, rng.left, rng.bottom, rng.right)
        return rng

    # ---------------------------------------------------------- sorting

    @Gtk.Template.Callback()
    def on_sort(self, *_args):
        header = self.region.top if self.header_switch.get_active() else None
        target = sheet_ops.SortTarget(
            self._data_range(), header, self.target.table, self.target.autofilter
        )
        keys = [SortKey(self.region.left + lvl.column, lvl.descending) for lvl in self._levels]
        try:
            command = sheet_ops.sort(self.sheet, target, keys, self.case_switch.get_active())
        except sheet_ops.OperationError as e:
            self.window.toast(str(e))
            return
        if command is not None:
            self.window.workbook.execute(command)
        self.close()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
