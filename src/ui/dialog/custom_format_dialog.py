# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Custom number format dialog: format code, date/time code or currency."""

from gi.repository import Adw, GObject, Gtk

from ...core.text.formatting import (
    CELL_TYPE_SAMPLES,
    cell_type,
    currency_code,
    currency_symbol,
)
from ..util.feedback import mark_error
from ..widgets.cell_samples import CellSamples

# three per page so the preview height stays constant
_SAMPLES = {
    "number": (1234.5, -1234.5, 0.0),
    "datetime": (CELL_TYPE_SAMPLES["datetime"], 45000.25, 1.5),
    "currency": (1234.5, -1234.5, 0.0),
}
_DATE_TYPES = ("date", "time", "datetime", "duration")
_CURRENCY_TYPES = ("accounting", "currency")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/custom_format_dialog.ui")
class CustomFormatDialog(Adw.Dialog):
    """page: "number", "datetime", "currency" or None (fit to current format).
    Emits "chosen" with the visible page's format code."""

    __gtype_name__ = "ExquiCustomFormatDialog"
    __gsignals__ = {"chosen": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    stack: Adw.ViewStack = Gtk.Template.Child()
    number_row: Adw.EntryRow = Gtk.Template.Child()
    datetime_row: Adw.EntryRow = Gtk.Template.Child()
    symbol_row: Adw.EntryRow = Gtk.Template.Child()
    position_row: Adw.ComboRow = Gtk.Template.Child()
    decimals_row: Adw.SpinRow = Gtk.Template.Child()
    accounting_row: Adw.SwitchRow = Gtk.Template.Child()
    bottom_box: Gtk.Box = Gtk.Template.Child()
    preview_stack: Gtk.Stack = Gtk.Template.Child()
    preview: CellSamples = Gtk.Template.Child()
    invalid_label: Gtk.Label = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, current: str, loc, page: str | None = None, **kwargs):
        super().__init__(**kwargs)
        self.loc = loc
        self._ready = False
        kind = cell_type(current, loc)
        plain = current and current != "General"
        self.number_row.set_text(current if plain and kind not in _DATE_TYPES else "#,##0.00")
        self.datetime_row.set_text(current if kind in _DATE_TYPES else loc.date_format + " hh:mm")
        symbol = currency_symbol(current, loc) if kind in _CURRENCY_TYPES else None
        self.symbol_row.set_text(symbol or loc.currency_symbol)
        self.position_row.set_selected(0 if loc.currency_before else 1)
        if page is None:
            dated, money = kind in _DATE_TYPES, kind in _CURRENCY_TYPES
            page = "datetime" if dated else "currency" if money else "number"
        self.stack.set_visible_child_name(page)
        self.props.focus_widget = self._first_row()
        self._ready = True
        self.on_changed()

    def page(self) -> str:
        return self.stack.get_visible_child_name()

    def _first_row(self) -> Gtk.Widget:
        return {"number": self.number_row, "datetime": self.datetime_row}.get(
            self.page(), self.symbol_row
        )

    def code(self) -> str:
        page = self.page()
        if page == "number":
            return self.number_row.get_text().strip()
        if page == "datetime":
            return self.datetime_row.get_text().strip()
        return currency_code(
            self.loc,
            int(self.decimals_row.get_value()),
            self.symbol_row.get_text().strip(),
            self.position_row.get_selected() == 0,
            self.accounting_row.get_active(),
        )

    @Gtk.Template.Callback()
    def on_page_changed(self, *_args):
        if self._ready:
            self.on_changed()
            if self.get_mapped():
                self._first_row().grab_focus()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if not self._ready:
            return
        code, page = self.code(), self.page()
        try:
            self.preview.show_values(_SAMPLES[page], code, self.loc)
            valid = bool(code)
        except Exception:  # unparsable code
            valid = False
        for row, name in ((self.number_row, "number"), (self.datetime_row, "datetime")):
            mark_error(row, not valid and page == name)
        self.apply_button.set_sensitive(valid)
        self.preview_stack.set_visible_child(self.preview if valid else self.invalid_label)

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        if self.apply_button.get_sensitive():
            self.emit("chosen", self.code())
            self.close()
