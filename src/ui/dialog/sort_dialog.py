# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Multi-column sort dialog."""

from gi.repository import Adw, Gio, GObject, Gtk

from ...core.base.address import Range, col_name
from ...core.editing import sheet_ops
from ...core.editing.sorting import SortKey
from ...core.text.formatting import format_value
from ..util.lifetime import connect_weak, weak_callback


class SortColumn(GObject.Object):
    """A column of the region: offset, shown name, whether a sort level uses it."""

    __gtype_name__ = "ExquiSortColumn"

    column = GObject.Property(type=int)
    title = GObject.Property(type=str, default="")
    used = GObject.Property(type=bool, default=False)


class SortLevel(GObject.Object):
    """A sort level: a column and its order."""

    __gtype_name__ = "ExquiSortLevel"

    item = GObject.Property(type=SortColumn)
    descending = GObject.Property(type=bool, default=False)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sort_level_row.ui")
class SortLevelRow(Adw.ActionRow):
    """Shows a SortLevel, reverses its order when activated; emits "remove"."""

    __gtype_name__ = "ExquiSortLevelRow"
    __gsignals__ = {"remove": (GObject.SignalFlags.RUN_FIRST, None, ())}

    level = GObject.Property(type=SortLevel)  # shown via Blueprint bindings

    order: Adw.ToggleGroup = Gtk.Template.Child()
    remove_button: Gtk.Button = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def order_name(self, _row, descending: bool) -> str:
        return "descending" if descending else "ascending"

    @Gtk.Template.Callback()
    def on_activated(self, _row):
        self.level.descending = not self.level.descending

    @Gtk.Template.Callback()
    def on_order_changed(self, *_args):
        level, descending = self.level, self.order.get_active_name() == "descending"
        if level is not None and level.descending != descending:
            level.descending = descending

    @Gtk.Template.Callback()
    def on_remove(self, _button):
        self.emit("remove")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sort_column_row.ui")
class SortColumnRow(Adw.ActionRow):
    """Shows a SortColumn no level uses."""

    __gtype_name__ = "ExquiSortColumnRow"

    item = GObject.Property(type=SortColumn)  # shown via Blueprint bindings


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
    columns: Gio.ListStore = Gtk.Template.Child()
    level_items: Gio.ListStore = Gtk.Template.Child()
    available_columns: Gtk.FilterListModel = Gtk.Template.Child()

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
        self.columns.splice(0, 0, [SortColumn(column=c) for c in range(self.region.cols)])
        # the ListBoxes keep these functions in C, so they hold the dialog weakly
        self.levels.bind_model(self.level_items, weak_callback(self._create_level_row))
        self.available.bind_model(self.available_columns, weak_callback(self._create_column_row))
        fixed = self.target.table is not None or self.target.autofilter
        self.header_switch.set_active(self.target.header is not None)
        self.header_switch.set_sensitive(not fixed)
        active_col = self.grid.selection.active[1]
        if not data.left <= active_col <= data.right:
            active_col = data.left
        self._add_level(self.columns[active_col - data.left])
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

    def _create_level_row(self, level: SortLevel) -> SortLevelRow:
        row = SortLevelRow(level=level)
        connect_weak(row, "remove", self._on_remove_level)
        return row

    def _create_column_row(self, item: SortColumn) -> SortColumnRow:
        return SortColumnRow(item=item)

    def _add_level(self, item: SortColumn) -> None:
        self.level_items.append(SortLevel(item=item))
        self._sync_levels()

    def _on_remove_level(self, row: SortLevelRow) -> None:
        found, position = self.level_items.find(row.level)
        if found and self.level_items.get_n_items() > 1:
            self.level_items.remove(position)
            self._sync_levels()

    def _sync_levels(self) -> None:
        """Update titles, remove buttons and which columns are used."""
        levels = list(self.level_items)
        used = {level.item.column for level in levels}
        for item in self.columns:
            if item.used != (item.column in used):
                item.used = item.column in used
        for i in range(len(levels)):
            row = self.levels.get_row_at_index(i)
            row.set_title(_("Sort by") if i == 0 else _("Then by"))
            row.remove_button.set_sensitive(len(levels) > 1)

    @Gtk.Template.Callback()
    def on_available_activated(self, _listbox, row: SortColumnRow):
        self._add_level(row.item)

    @Gtk.Template.Callback()
    def on_header_changed(self, *_args):
        self.window_title.set_title(_("Sort"))
        self.window_title.set_subtitle(self._data_range().to_a1())
        for item, name in zip(self.columns, self._column_names(), strict=True):
            item.title = name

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
        left = self.region.left
        keys = [SortKey(left + lvl.item.column, lvl.descending) for lvl in self.level_items]
        try:
            command = sheet_ops.sort(self.sheet, target, keys, self.case_switch.get_active())
        except sheet_ops.OperationError as e:
            self.window.toast(str(e))
            return
        if command is not None:
            self.window.document.execute(command)
        self.close()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
