# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Table creation and options dialogs."""

from gi.repository import Adw, Gtk

from ...core.base.address import Range
from ...core.editing import navigation, sheet_ops, table_ops
from ...core.model import tables
from ...core.presentation import table_styles
from ..util.feedback import mark_error


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/table_dialog.ui")
class TableDialog(Adw.Dialog):
    """Create a table from the selection (or the data around the active cell)."""

    __gtype_name__ = "ExquiTableDialog"

    group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    range_row: Adw.EntryRow = Gtk.Template.Child()
    header_switch: Adw.SwitchRow = Gtk.Template.Child()
    create_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.document = window.document
        self.workbook = window.workbook
        self.grid = window.grid()
        self.sheet = self.grid.sheet
        sel = self.grid.selection.range
        if sel.is_cell:
            sel = navigation.current_region(self.sheet, *self.grid.selection.active)
        self.name_row.set_text(tables.unique_name(self.workbook))
        self.range_row.set_text(sel.to_a1())
        self.on_changed()

    def _range(self) -> Range | None:
        try:
            return Range.parse(self.range_row.get_text().strip())
        except ValueError:
            return None

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        rng = self._range()
        name_problem = tables.name_problem(self.workbook, self.name_row.get_text().strip())
        if rng is None:
            range_problem = _("Enter a range such as A1:D20")
        else:
            range_problem = table_ops.table_range_problem(self.sheet, rng)
        problem = name_problem or range_problem
        self.create_button.set_sensitive(problem is None)
        mark_error(self.name_row, name_problem)
        mark_error(self.range_row, range_problem and self.range_row.get_text().strip())
        self.group.set_description(problem or "")

    @Gtk.Template.Callback()
    def on_create(self, *_args):
        rng = self._range()
        if rng is None or not self.create_button.get_sensitive():
            return
        try:
            command, table_range = table_ops.create_table(
                self.workbook,
                self.sheet,
                rng,
                self.header_switch.get_active(),
                name=self.name_row.get_text().strip(),
            )
        except sheet_ops.OperationError as e:
            self.group.set_description(str(e))
            return
        self.document.execute(command)
        self.grid.select_range(table_range)
        self.close()


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/table_options_dialog.ui")
class TableOptionsDialog(Adw.Dialog):
    """Name, totals row and banded rows of the table at the active cell."""

    __gtype_name__ = "ExquiTableOptionsDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    group: Adw.PreferencesGroup = Gtk.Template.Child()
    name_row: Adw.EntryRow = Gtk.Template.Child()
    header_switch: Adw.SwitchRow = Gtk.Template.Child()
    totals_switch: Adw.SwitchRow = Gtk.Template.Child()
    banded_switch: Adw.SwitchRow = Gtk.Template.Child()
    style_row: Adw.ComboRow = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, table, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.document = window.document
        self.workbook = window.workbook
        self.sheet = window.grid().sheet
        self.table = table
        self.window_title.set_title(_("Table Options"))
        self.window_title.set_subtitle(f"{table.name} ({table.range.to_a1()})")
        self.name_row.set_text(table.name)
        self.header_switch.set_active(table.header)
        self.totals_switch.set_active(table.totals)
        self.banded_switch.set_active(table.banded)
        # presets; a non-preset table style (e.g. from Excel) stays selectable
        labels = [
            _("None"),
            _("Blue"),
            _("Orange"),
            _("Green"),
            _("Gold"),
            _("Gray"),
            _("Blue Header"),
            _("Dark Blue"),
        ]
        self.styles = list(table_styles.PRESETS)
        if table.style not in self.styles:
            self.styles.append(table.style)
            labels.append(_("Current Style"))
        self.style_row.set_model(Gtk.StringList.new(labels))
        self.style_row.set_selected(self.styles.index(table.style))
        self.on_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        name = self.name_row.get_text().strip()
        problem = tables.name_problem(self.workbook, name, current=self.table.name)
        self.apply_button.set_sensitive(problem is None)
        mark_error(self.name_row, problem)
        self.group.set_description(problem or "")

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        if not self.apply_button.get_sensitive():
            return
        try:
            command = table_ops.set_table_options(
                self.sheet,
                self.table,
                self.name_row.get_text().strip(),
                self.totals_switch.get_active(),
                self.banded_switch.get_active(),
                header=self.header_switch.get_active(),
                style=self.styles[self.style_row.get_selected()],
            )
        except sheet_ops.OperationError as e:
            self.group.set_description(str(e))
            return
        if command is not None:
            self.document.execute(command)
        self.close()

    @Gtk.Template.Callback()
    def on_convert(self, *_args):
        self.document.execute(table_ops.convert_to_range(self.workbook, self.sheet, self.table))
        self.window.toast(
            _("Converted “{name}” to a normal range (Ctrl+Z to undo)").format(name=self.table.name),
            undo=True,
        )
        self.close()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
