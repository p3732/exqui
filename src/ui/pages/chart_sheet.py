# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Tab page of a chart sheet: the chart fills it."""

from gi.repository import Gdk, Gio, GLib, Gtk

from ..paint import chart_drawing
from ..util.lifetime import weak_callback

MARGIN = 24  # px around the chart


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/chart_sheet_view.ui")
class ChartSheetView(Gtk.Box):
    __gtype_name__ = "ExquiChartSheetView"

    area: Gtk.DrawingArea = Gtk.Template.Child()
    menu: Gtk.PopoverMenu = Gtk.Template.Child()
    worksheets_section: Gio.Menu = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.wb = self.sheet = None
        self.locale = None
        self.area.set_draw_func(weak_callback(self._draw))  # GTK keeps it below the page

    def bind(self, workbook, sheet, locale) -> None:
        self.wb, self.sheet, self.locale = workbook, sheet, locale
        self.area.queue_draw()

    def refresh(self) -> None:
        self.area.queue_draw()

    def _draw(self, area, cr, width, height):
        chart = self.sheet.chart if self.sheet is not None else None
        if chart is None or width <= 2 * MARGIN or height <= 2 * MARGIN:
            return
        cr.translate(MARGIN, MARGIN)
        chart_drawing.draw_for_widget(
            cr,
            area,
            self.wb,
            self.sheet,
            chart,
            width - 2 * MARGIN,
            height - 2 * MARGIN,
            self.locale,
        )

    @Gtk.Template.Callback()
    def on_pressed(self, _gesture, n_press, _x, _y):
        self.area.grab_focus()
        if n_press == 2:
            self.activate_action("win.edit-chart", None)

    @Gtk.Template.Callback()
    def on_context_menu(self, _gesture, _n_press, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self._fill_worksheets()
        self.menu.set_pointing_to(rect)
        self.menu.popup()

    def _fill_worksheets(self) -> None:
        """Visible non-chart sheets as move targets."""
        self.worksheets_section.remove_all()
        for sheet in self.wb.visible_sheets():
            if sheet.chart is None:
                item = Gio.MenuItem.new(sheet.name.replace("_", "__"), None)
                item.set_action_and_target_value(
                    "win.chart-to-worksheet", GLib.Variant.new_string(sheet.name)
                )
                self.worksheets_section.append_item(item)
