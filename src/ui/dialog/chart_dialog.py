# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Insert/edit chart dialog with live preview."""

from dataclasses import replace

from gi.repository import Adw, Gdk, GObject, Gtk

from ...core.base.address import Range
from ...core.base.values import format_general
from ...core.editing import navigation
from ...core.editing.commands import SetSheetAttr
from ...core.features import chart_series
from ...core.formula import ParseError, to_formula
from ...core.formula.nodes import Area, String
from ...core.model.chart import (
    COMBINABLE,
    GROUPINGS,
    LEGENDS,
    TRENDLINES,
    TYPES,
    AxisScale,
    Chart,
    Series,
)
from ...core.text.localization import CANONICAL
from ...core.text.userinput import to_raw
from ..paint import chart_drawing
from ..util import color_conversion
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak, weak_callback


def _reference_text(tree) -> str:
    return to_formula(tree)[1:] if tree is not None else ""


def _palette_rgba(palette) -> Gdk.RGBA:
    """The automatic color (r, g, b) of a series or slice."""
    rgba = Gdk.RGBA()
    rgba.red, rgba.green, rgba.blue, rgba.alpha = *palette, 1.0
    return rgba


def _shown_rgba(color: str | None, automatic: Gdk.RGBA | None) -> Gdk.RGBA:
    """What a row's color button shows: its own color, else the automatic one."""
    if not color:
        return automatic if automatic is not None else Gdk.RGBA()
    rgba = Gdk.RGBA()
    rgba.parse(color)
    return rgba


def _take_picked_color(row) -> None:
    """`row.color_button`'s pick becomes `row.color`. Not picks: the automatic color it also
    shows (Blueprint binding) and the row's current color."""
    if row.automatic is None:  # still being built
        return
    shown = row.color_button.get_rgba()
    if not row.color and shown.equal(row.automatic):
        return
    picked = color_conversion.to_hex(shown)
    if not row.color or picked.casefold() != row.color.casefold():
        row.color = picked


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/chart_axis_row.ui")
class ChartAxisRow(Adw.ExpanderRow):
    """Minimum, maximum and number format of a value axis; emits "changed"."""

    __gtype_name__ = "ExquiChartAxisRow"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    min_row: Adw.EntryRow = Gtk.Template.Child()
    max_row: Adw.EntryRow = Gtk.Template.Child()
    format_row: Adw.EntryRow = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.locale = None

    def set_scale(self, scale: AxisScale, locale) -> None:
        self.locale = locale
        for row, v in ((self.min_row, scale.min), (self.max_row, scale.max)):
            row.set_text("" if v is None else locale.localize_number(format_general(v)))
        self.format_row.set_text(scale.number_format)

    def _number(self, row) -> float | None | bool:
        text = row.get_text().strip()
        if not text:
            return None
        try:
            raw, _fmt = to_raw(text, loc=self.locale or CANONICAL)
            return float(raw)
        except ParseError, ValueError:
            return False

    def scale(self) -> AxisScale | None:
        """None (rows marked) if a bound is invalid."""
        low, high = self._number(self.min_row), self._number(self.max_row)
        mark_error(self.min_row, low is False)
        mark_error(self.max_row, high is False)
        crossed = low not in (None, False) and high not in (None, False) and high <= low
        mark_error(self.max_row, high is False or crossed)
        if low is False or high is False or crossed:
            return None
        return AxisScale(low, high, self.format_row.get_text().strip())

    @Gtk.Template.Callback()
    def scale_kind(self, _row, low: str, high: str, number_format: str) -> str:
        automatic = not (low.strip() or high.strip() or number_format.strip())  # == AUTO
        return _("Automatic") if automatic else _("Custom")

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.emit("changed")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/chart_slice_row.ui")
class ChartSliceRow(Adw.ActionRow):
    """The color of one pie slice (its title is the category)."""

    __gtype_name__ = "ExquiChartSliceRow"

    color = GObject.Property(type=str, default=None)  # None: automatic; pass it, else ""
    automatic = GObject.Property(type=Gdk.RGBA)  # shown while color is None

    color_button: Gtk.ColorDialogButton = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def shown_rgba(self, _row, color, automatic) -> Gdk.RGBA:
        return _shown_rgba(color, automatic)

    @Gtk.Template.Callback()
    def is_set(self, _row, color) -> bool:
        return bool(color)

    @Gtk.Template.Callback()
    def on_color(self, *_args):
        _take_picked_color(self)

    @Gtk.Template.Callback()
    def on_automatic(self, *_args):
        self.color = None


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/chart_series_row.ui")
class ChartSeriesRow(Adw.ExpanderRow):
    """One series; emits "changed" and "remove". `chart-kind` decides which options apply."""

    __gtype_name__ = "ExquiChartSeriesRow"
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "remove": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    color = GObject.Property(type=str, default=None)  # None: automatic
    automatic = GObject.Property(type=Gdk.RGBA)  # palette color shown while color is None
    chart_kind = GObject.Property(type=str, default="")
    removable = GObject.Property(type=bool, default=True)

    name_row: Adw.EntryRow = Gtk.Template.Child()
    values_row: Adw.EntryRow = Gtk.Template.Child()
    categories_row: Adw.EntryRow = Gtk.Template.Child()
    color_button: Gtk.ColorDialogButton = Gtk.Template.Child()
    type_row: Adw.ComboRow = Gtk.Template.Child()
    secondary_row: Adw.SwitchRow = Gtk.Template.Child()
    trend_row: Adw.ComboRow = Gtk.Template.Child()
    trend_order_row: Adw.SpinRow = Gtk.Template.Child()
    slices_header: Adw.ActionRow = Gtk.Template.Child()
    remove_row: Adw.ButtonRow = Gtk.Template.Child()

    TYPES = (None, "column", "line", "area")  # type_row entries
    TRENDS = (None, *TRENDLINES)

    def __init__(self, series: Series | None, sheet_name: str, automatic: Gdk.RGBA, **kwargs):
        """automatic: palette color while no color is set. Changes here go unreported (nothing
        connected yet)."""
        super().__init__(**kwargs)
        self.sheet_name = sheet_name
        # set even when None: a str property starts as ""
        self.color = series.color if series is not None else None
        if series is not None:
            if isinstance(series.name, String):
                self.name_row.set_text(series.name.value)
            elif series.name is not None:
                self.name_row.set_text("=" + _reference_text(series.name))
            self.values_row.set_text(_reference_text(series.values))
            self.categories_row.set_text(_reference_text(series.categories))
            self.type_row.set_selected(
                self.TYPES.index(series.kind) if series.kind in self.TYPES else 0
            )
            self.secondary_row.set_active(series.secondary)
            self.trend_row.set_selected(self.TRENDS.index(series.trendline))
            self.trend_order_row.set_value(series.trend_order)
        self.points = tuple(series.points) if series is not None else ()
        self.slice_rows: list[ChartSliceRow] = []
        self.automatic = automatic

    def set_slices(self, slices: list[str] | None) -> None:
        """slices: pie category labels (first series only), else None."""
        self.slices_header.set_visible(slices is not None)
        labels = slices or []
        if [r.get_title() for r in self.slice_rows] != labels:
            colors = [r.color for r in self.slice_rows] or list(self.points)
            for row in self.slice_rows:
                self.remove(row)
            self.slice_rows = []
            for i, label in enumerate(labels):
                row = ChartSliceRow(
                    title=label,
                    color=colors[i] if i < len(colors) else None,
                    automatic=_palette_rgba(chart_drawing.color(i)),
                )
                connect_weak(row, "notify::color", self._on_slice_changed)
                self.slice_rows.append(row)
                self.add_row(row)

    def _on_slice_changed(self, *_args) -> None:
        self.emit("changed")

    def series(self) -> Series | None:
        """None (rows marked) if a reference is invalid."""
        values = chart_series.parse_reference(self.values_row.get_text(), self.sheet_name)
        categories = chart_series.parse_reference(self.categories_row.get_text(), self.sheet_name)
        name_text = self.name_row.get_text()
        stripped = name_text.strip()
        if stripped.startswith("="):
            name = chart_series.parse_reference(name_text, self.sheet_name)
        else:
            name = String(name_text) if stripped else None
        mark_error(self.values_row, values is False)  # empty: not yet typed
        mark_error(self.categories_row, categories is False)
        mark_error(self.name_row, name is False)
        if not values or categories is False or name is False:
            return None
        points = tuple(r.color for r in self.slice_rows) if self.slice_rows else self.points
        return Series(
            values,
            name,
            categories,
            self.color,
            self.secondary_row.get_active(),
            self.TYPES[self.type_row.get_selected()],
            self.TRENDS[self.trend_row.get_selected()],
            int(self.trend_order_row.get_value()),
            points,
        )

    # closures of the Blueprint
    @Gtk.Template.Callback()
    def shown_rgba(self, _row, color, automatic) -> Gdk.RGBA:
        return _shown_rgba(color, automatic)

    @Gtk.Template.Callback()
    def is_set(self, _row, color) -> bool:
        return bool(color)

    @Gtk.Template.Callback()
    def combinable(self, _row, kind: str) -> bool:
        return kind in COMBINABLE

    @Gtk.Template.Callback()
    def not_pie(self, _row, kind: str) -> bool:
        return kind not in ("pie", "doughnut")

    @Gtk.Template.Callback()
    def categories_title(self, _row, kind: str) -> str:
        return _("_X Values") if kind == "scatter" else _("C_ategories")

    @Gtk.Template.Callback()
    def order_shown(self, _row, kind: str, trend: int) -> bool:
        return self.not_pie(_row, kind) and self.TRENDS[trend] in ("polynomial", "moving_average")

    @Gtk.Template.Callback()
    def order_title(self, _row, trend: int) -> str:
        return _("_Period") if self.TRENDS[trend] == "moving_average" else _("_Order")

    @Gtk.Template.Callback()
    def order_upper(self, _row, trend: int) -> float:
        return 6.0 if self.TRENDS[trend] == "polynomial" else 100.0

    # handlers
    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        self.emit("changed")

    @Gtk.Template.Callback()
    def on_color(self, *_args):
        _take_picked_color(self)  # notify::color reports it

    @Gtk.Template.Callback()
    def on_automatic(self, *_args):
        self.color = None

    @Gtk.Template.Callback()
    def on_remove(self, *_args):
        self.emit("remove")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/chart_dialog.ui")
class ChartDialog(Adw.Dialog):
    __gtype_name__ = "ExquiChartDialog"

    preview: Gtk.DrawingArea = Gtk.Template.Child()
    type_row: Adw.ComboRow = Gtk.Template.Child()
    grouping_row: Adw.ComboRow = Gtk.Template.Child()
    data_group: Adw.PreferencesGroup = Gtk.Template.Child()
    range_row: Adw.EntryRow = Gtk.Template.Child()
    transpose_row: Adw.SwitchRow = Gtk.Template.Child()
    series_group: Adw.PreferencesGroup = Gtk.Template.Child()
    axes_group: Adw.PreferencesGroup = Gtk.Template.Child()
    value_axis_row: ChartAxisRow = Gtk.Template.Child()
    secondary_axis_row: ChartAxisRow = Gtk.Template.Child()
    x_axis_row: ChartAxisRow = Gtk.Template.Child()
    title_row: Adw.EntryRow = Gtk.Template.Child()
    x_title_row: Adw.EntryRow = Gtk.Template.Child()
    y_title_row: Adw.EntryRow = Gtk.Template.Child()
    legend_row: Adw.ComboRow = Gtk.Template.Child()
    labels_row: Adw.SwitchRow = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, chart_sheet=None, **kwargs):
        """Edit chart_sheet's or the selected chart, else create one from the selection (or
        the region around the active cell)."""
        super().__init__(**kwargs)
        self.window = window
        self.locale = window.locale
        self.chart_sheet = chart_sheet
        self.grid = None if chart_sheet is not None else window.grid()
        self.sheet = chart_sheet if chart_sheet is not None else self.grid.sheet
        # sheet for unqualified ranges; never a chart sheet
        self.data_sheet = self.sheet
        if chart_sheet is not None:
            found = chart_series.source(chart_sheet.chart)
            other = window.workbook.sheet_by_name(found[0]) if found else None
            self.data_sheet = other or next(
                (s for s in window.workbook.sheets if s.chart is None), self.sheet
            )
        self.index = None
        selected = self.grid.selected_drawing() if self.grid is not None else None
        self._loading = True
        if chart_sheet is not None or (selected is not None and selected.chart is not None):
            if chart_sheet is None:
                self.index = self.grid.drawing
            self.chart = chart_sheet.chart if chart_sheet is not None else selected.chart
            self.set_title(_("Edit Chart"))
            self.apply_button.set_label(_("_Save"))
            found = chart_series.source(self.chart)
            if found is not None:
                self.range_row.set_text(self._range_text(found[0], found[1]))
                self.transpose_row.set_active(not found[2])
            else:
                self.data_group.set_description(
                    _("The series are set one by one; a range replaces them")
                )
        else:
            sel = self.grid.selection.range
            if sel.is_cell:
                sel = navigation.current_region(self.sheet, *self.grid.selection.active)
            self.chart = chart_series.from_range(self.sheet, sel)
            self.set_title(_("Insert Chart"))
            self.range_row.set_text(sel.to_a1())
            self.transpose_row.set_active(sel.rows < sel.cols)
        c = self.chart
        self.type_row.set_selected(TYPES.index(c.kind))
        self.grouping_row.set_selected(GROUPINGS.index(c.grouping))
        self.title_row.set_text(c.title)
        self.x_title_row.set_text(c.x_title)
        self.y_title_row.set_text(c.y_title)
        self.legend_row.set_selected(LEGENDS.index(c.legend))
        self.labels_row.set_active(c.data_labels)
        self.value_axis_row.set_scale(c.value_axis, self.locale)
        self.secondary_axis_row.set_scale(c.secondary_axis, self.locale)
        self.x_axis_row.set_scale(c.x_axis, self.locale)
        self.rows: list[ChartSeriesRow] = []
        self._rebuild_rows(c.series)
        self._loading = False
        self.preview.set_draw_func(weak_callback(self._draw_preview))
        self.on_changed()

    def _rebuild_rows(self, series) -> None:
        for row in self.rows:
            self.series_group.remove(row)
        self.rows = []
        for s in series:
            self._add_row(s)

    def _add_row(self, series) -> ChartSeriesRow:
        row = ChartSeriesRow(
            series, self.data_sheet.name, _palette_rgba(chart_drawing.color(len(self.rows)))
        )
        connect_weak(row, "changed", self._on_series_changed)
        connect_weak(row, "remove", self._on_series_remove)
        self.rows.append(row)
        self.series_group.add(row)
        return row

    def _on_series_changed(self, _row) -> None:
        self._sync_range()
        self.on_changed()

    def _on_series_remove(self, row) -> None:
        if len(self.rows) < 2:  # a chart keeps at least one series
            return
        self.rows.remove(row)
        self.series_group.remove(row)
        for i, other in enumerate(self.rows):  # automatic colors follow the position
            other.automatic = _palette_rgba(chart_drawing.color(i))
        self._sync_range()
        self.on_changed()

    @Gtk.Template.Callback()
    def on_add_series(self, *_args):
        row = self._add_row(None)
        row.set_expanded(True)
        row.values_row.grab_focus()
        self._sync_range()
        self.on_changed()

    def _sync_range(self) -> None:
        """Show the range the series come from; empty if edited one by one."""
        series = [row.series() for row in self.rows]
        text, by_columns = "", None
        found = chart_series.source(Chart(series=tuple(series))) if None not in series else None
        if found is not None:
            sheet = self.window.workbook.sheet_by_name(found[0])
            if sheet is not None:
                again = chart_series.from_range(sheet, found[1], found[2]).series
                if [replace(s, color=None) for s in series] == list(again):
                    text, by_columns = self._range_text(found[0], found[1]), found[2]
        self._loading = True
        self.range_row.set_text(text)
        if by_columns is not None:
            self.transpose_row.set_active(not by_columns)
        self._loading = False
        self.data_group.set_description(
            ""
            if text or not self.rows
            else _("The series are set one by one; a range replaces them")
        )

    @Gtk.Template.Callback()
    def on_transpose(self, *_args):
        rows = self.transpose_row.get_active()
        self.transpose_row.set_subtitle(_("Series in rows") if rows else _("Series in columns"))
        self.on_range_changed()

    @Gtk.Template.Callback()
    def on_range_changed(self, *_args):
        """Replace the series; colors kept by position."""
        if self._loading:
            return
        found = self._data_range()
        if found:
            sheet, rng = found
            colors = [row.color for row in self.rows]
            series = chart_series.from_range(sheet, rng, not self.transpose_row.get_active()).series
            series = [
                replace(s, color=colors[i]) if i < len(colors) else s for i, s in enumerate(series)
            ]
            self._rebuild_rows(series)
        self.on_changed()

    def _range_text(self, sheet_name: str, rng: Range) -> str:
        text = rng.to_a1()
        # chart sheets hold no data: always qualify
        if sheet_name and (
            self.chart_sheet is not None or sheet_name.casefold() != self.data_sheet.name.casefold()
        ):
            from ...core.formula.parser import quote_sheet

            text = f"{quote_sheet(sheet_name)}!{text}"
        return text

    def _data_range(self):
        """(sheet, range); None if empty, False if invalid."""
        tree = chart_series.parse_reference(self.range_row.get_text())
        if not tree:
            return tree  # None (empty) or False
        sheet = (
            self.data_sheet
            if tree.sheet is None
            else self.window.workbook.sheet_by_name(tree.sheet)
        )
        if sheet is None:
            return False
        rng = tree.range if isinstance(tree, Area) else Range.cell(tree.row, tree.col)
        return sheet, rng

    def _edited_chart(self) -> Chart | None:
        """None if a range, series or axis is invalid."""
        if self._data_range() is False:
            return None
        series = [row.series() for row in self.rows]
        scales = [
            r.scale() for r in (self.value_axis_row, self.secondary_axis_row, self.x_axis_row)
        ]
        if None in series or None in scales:
            return None
        kind = TYPES[self.type_row.get_selected()]
        return replace(
            self.chart,
            series=tuple(series),
            value_axis=scales[0],
            secondary_axis=scales[1],
            x_axis=scales[2],
            kind=kind,
            grouping=GROUPINGS[self.grouping_row.get_selected()],
            title=self.title_row.get_text().strip(),
            x_title=self.x_title_row.get_text().strip(),
            y_title=self.y_title_row.get_text().strip(),
            legend=LEGENDS[self.legend_row.get_selected()],
            data_labels=self.labels_row.get_active(),
        )

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if self._loading:
            return
        chart = self._edited_chart()
        valid = chart is not None and bool(chart.series)
        mark_error(self.range_row, self._data_range() is False)
        for i, row in enumerate(self.rows):
            s = row.series()
            title = (
                chart_series.series_name(self.window.workbook, self.data_sheet, s, i, self.locale)
                if s is not None
                else _("Series {number}").format(number=i + 1)
            )
            row.set_title(title)
        kind = TYPES[self.type_row.get_selected()]
        pie = kind in ("pie", "doughnut")
        slices = None
        if pie and chart is not None and chart.series:
            shown = chart_series.data(self.window.workbook, self.data_sheet, chart, self.locale)
            slices = list(shown.categories[: len(shown.series[0].values)]) if shown.series else []
        for i, row in enumerate(self.rows):
            if row.chart_kind != kind:  # its notification re-runs the row's bindings
                row.chart_kind = kind
            row.set_slices(slices if i == 0 else None)
            row.removable = len(self.rows) > 1
        self.value_axis_row.set_visible(not pie)
        self.secondary_axis_row.set_visible(chart is not None and chart_series.has_secondary(chart))
        self.x_axis_row.set_visible(kind == "scatter")
        self.axes_group.set_visible(
            any(
                r.get_visible()
                for r in (self.value_axis_row, self.secondary_axis_row, self.x_axis_row)
            )
        )
        self.value_axis_row.set_title(
            _("Vertical Value Axis") if kind == "scatter" else _("Value Axis")
        )
        self.apply_button.set_sensitive(valid)
        if chart is not None:
            self.grouping_row.set_sensitive(chart.grouped)
            self.transpose_row.set_sensitive(bool(self.range_row.get_text().strip()))
        self.preview.queue_draw()

    def _draw_preview(self, area, cr, width, height):
        chart = self._edited_chart()
        if chart is None or not chart.series:
            return
        chart_drawing.draw_for_widget(
            cr, area, self.window.workbook, self.sheet, chart, width, height, self.locale
        )

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        chart = self._edited_chart()
        if chart is None or not chart.series or not self.apply_button.get_sensitive():
            return
        if self.chart_sheet is not None:
            if chart != self.chart_sheet.chart:
                self.window.document.execute(
                    SetSheetAttr(self.chart_sheet, "chart", chart, _("Edit Chart"))
                )
        elif self.index is None:
            found = self._data_range()
            self.grid.insert_chart(chart, found[1] if found else None)
        else:
            self.grid.replace_chart(self.index, chart)
        self.close()
