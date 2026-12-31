# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin: pane beside the sheet with the defined names, the conditional formatting, the
scenarios or the settings of a pivot table or chart."""

from collections.abc import Callable
from typing import Protocol

from gi.repository import Adw, GLib

from ...core.base.address import Range
from ...core.editing import book_ops, guards, navigation
from ...core.editing.commands import SetConditional, SetName, SetScenarios, SetSheetAttr
from ...core.editing.document import Document
from ...core.editing.preview import PREVIEW_TIMEOUT
from ...core.features import chart_series
from ...core.model.operations import Operation
from ...core.model.scenario import Scenario
from ...core.model.workbook import Workbook
from ..controls.chart_sidebar import ChartSidebar
from ..controls.conditional_sidebar import ConditionalSidebar
from ..controls.names_sidebar import NamesSidebar
from ..controls.pivot_sidebar import PivotSidebar
from ..controls.scenario_sidebar import ScenarioSidebar
from ..controls.sidebar import Sidebar, SidebarContent
from ..dialog.name_dialog import NameDialog
from ..grid.view import GridView


class SidebarHost(Protocol):
    """Host attributes SidebarMixin uses beyond Adw.ApplicationWindow."""

    sidebar_split: Adw.OverlaySplitView
    sidebar: Sidebar
    names_sidebar: NamesSidebar
    chart_sidebar: ChartSidebar
    conditional_sidebar: ConditionalSidebar
    pivot_sidebar: PivotSidebar
    scenario_sidebar: ScenarioSidebar
    document: Document
    workbook: Workbook
    locale: object
    _sidebar_page: str  # of PAGES, last one opened
    _page_open: bool
    _chart_open: bool  # over the page, which comes back once it closes
    _last_chart: tuple | None  # (sheet id, drawing index), to notice another one
    _shown_chart: tuple | None  # (sheet, number of drawings, index, drawing)
    grid: Callable[[], GridView | None]
    current_sheet: Callable
    goto_name: Callable
    toast: Callable[..., None]
    refresh_pivots: Callable[[], None]
    select_sheet: Callable
    _run: Callable[..., bool]
    _finish_edit: Callable[[], bool]  # FilesMixin
    _focus_grid: Callable[[], None]
    _blocked_reason: Callable[[str], str | None]


PAGES = ("names", "conditional", "pivot-table", "scenarios")  # window actions of the same names


class SidebarMixin:
    def _update_sidebar(self) -> None:
        """Show the open page for the current sheet, cell and chart."""
        chart = self._current_chart()
        key = (chart[0].id, chart[1]) if chart is not None else None
        if key != self._last_chart:
            self._last_chart = key
            if self._page_open and not self._chart_open and chart is not None:
                self._chart_open = True  # not again if the user goes back to the page
        editable = chart is not None and not self._blocked_reason("edit-chart")
        self._chart_open = self._chart_open and editable
        self.sidebar.offer_chart(editable)
        self._shown_chart = None
        if self._chart_open:
            sheet, index, _chart = chart
            if index is not None:
                self._shown_chart = sheet, len(sheet.drawings), index, sheet.drawings[index]
            self.chart_sidebar.show_chart(self.workbook, *chart, self.locale)
            self._show_in_sidebar(self.chart_sidebar)
        elif self._page_open:
            {
                "names": self._show_names,
                "conditional": self._show_conditional,
                "pivot-table": self._show_pivot,
                "scenarios": self._show_scenarios,
            }[self._sidebar_page]()
        page = self._sidebar_page if self._page_open else None
        if page != "pivot-table":
            self.pivot_sidebar.reset()
        if page != "scenarios":
            self.scenario_sidebar.reset()
        for name in PAGES:
            state = GLib.Variant.new_boolean(self._is_page_shown(name))
            self.lookup_action(name).set_state(state)
        page = "chart" if self._chart_open else page or ""
        self.lookup_action("sidebar-page").set_state(GLib.Variant.new_string(page))
        shown = self._chart_open or self._page_open
        self.lookup_action("sidebar").set_state(GLib.Variant.new_boolean(shown))
        self.sidebar_split.set_show_sidebar(shown)

    def _show_in_sidebar(self, content: SidebarContent) -> None:
        if self.sidebar.props.content is content:
            return
        focus = self.get_focus()
        in_menu = focus is not None and focus.is_ancestor(self.sidebar.page_button)
        if focus is not None and focus.is_ancestor(self.sidebar) and not in_menu:
            self._focus_grid()  # else no widget has it once the old content is gone
        self.sidebar.props.content = content

    def _on_sidebar_shown(self) -> None:
        if not self.sidebar_split.get_show_sidebar():  # maybe closed by a click beside it
            self._page_open = self._chart_open = False
            self._update_sidebar()

    def _toggle_sidebar(self) -> None:
        """Opens with the settings of the current chart, else with the last page."""
        if self._chart_open or self._page_open:
            self._page_open = self._chart_open = False
            self._update_sidebar()
        elif self._current_chart() is not None and not self._blocked_reason("edit-chart"):
            self._edit_chart()
        else:
            self._toggle_page(self._sidebar_page)

    def _is_page_shown(self, name: str) -> bool:
        return self._page_open and not self._chart_open and self._sidebar_page == name

    def _toggle_page(self, name: str) -> None:
        self._page_open = not self._is_page_shown(name)
        self._sidebar_page = name
        self._chart_open = False
        self._update_sidebar()

    def _switch_page(self, name: str) -> None:
        """One of PAGES or "chart"."""
        if name == "chart":
            self._edit_chart()
        elif not self._is_page_shown(name):
            self._toggle_page(name)

    # ------------------------------------------------------------- names

    def _show_names(self) -> None:
        grid = self.grid()
        # relative names and their values depend on the active cell
        cell = grid.selection.active if grid is not None else (0, 0)
        self.names_sidebar.show_names(self.workbook, self.current_sheet(), *cell, self.locale)
        self._show_in_sidebar(self.names_sidebar)

    def _on_name_go_to(self, item) -> None:
        if not self._finish_edit():
            return
        if self.sidebar_split.get_collapsed():
            self.sidebar_split.set_show_sidebar(False)  # it covers the sheet
        defined = item.value[1]
        self.goto_name(defined.name, defined)

    def _on_name_edit(self, item) -> None:
        if self._finish_edit():
            NameDialog(self, *item.value).present(self)

    def _on_name_delete(self, item) -> None:
        if not self._finish_edit():
            return
        scope, defined = item.value
        self.document.execute(SetName(defined.name, None, "Delete Name", scope))
        self.toast(_("Deleted name “{name}”").format(name=defined.name), undo=True)

    # ------------------------------------------------- conditional formatting

    def _show_conditional(self) -> None:
        grid = self.grid()
        ranges = tuple(grid.selection.ranges) if grid is not None else ()
        self.conditional_sidebar.show_rules(self.current_sheet(), ranges, self.locale)
        allowed = grid is not None and self._blocked_reason("conditional") is None
        self.conditional_sidebar.set_sensitive(allowed)
        self._show_in_sidebar(self.conditional_sidebar)

    def _on_rules_changed(self, rules: list, label: str) -> None:
        if self._finish_edit():
            self.document.execute(SetConditional(self.current_sheet(), rules, label))

    # ------------------------------------------------------------- pivot table

    def _show_pivot(self) -> None:
        grid = self.grid()
        selected = (
            (grid.selection.range, grid.selection.active) if grid is not None else (None, None)
        )
        self.pivot_sidebar.show_selection(self.workbook, self.current_sheet(), *selected)
        self._show_in_sidebar(self.pivot_sidebar)

    def _on_pivot_apply(self, sheet, old, new, on_new_sheet: bool) -> None:
        if not self._finish_edit():
            return
        shown_on = sheet

        def build():
            nonlocal shown_on
            if old is not None:
                return book_ops.change_pivot(sheet, old, new)
            command, shown_on = book_ops.add_pivot(self.workbook, sheet, new, on_new_sheet)
            return command

        if not self._run(build):
            return
        self.pivot_sidebar.reset()
        self.refresh_pivots()
        self.select_sheet(shown_on)
        if old is None:  # shows its settings
            pivot = shown_on.pivots[-1]
            self.grid().select_range(Range.cell(*pivot.anchor))
        self._update_sidebar()

    def _on_pivot_delete(self, sheet, pivot) -> None:
        if self._finish_edit() and self._run(lambda: book_ops.delete_pivot(sheet, pivot)):
            self.pivot_sidebar.reset()
            self._update_sidebar()

    # ------------------------------------------------------------- scenarios

    def _show_scenarios(self) -> None:
        grid = self.grid()
        ranges = tuple(grid.selection.ranges) if grid is not None else ()
        self.scenario_sidebar.show_scenarios(self.current_sheet(), ranges, self.locale)
        self.scenario_sidebar.set_sensitive(grid is not None)
        self._show_in_sidebar(self.scenario_sidebar)

    def _on_scenario_show(self, scenario: Scenario) -> None:
        """Put the scenario's values into its cells (one undo step)."""
        if not self._finish_edit():
            return
        sheet = self.current_sheet()
        for pos in scenario.positions:
            message = guards.blocked(sheet, Operation.EDIT, Range.cell(*pos))
            if message is not None:
                self.toast(message)
                return
        self.document.execute(book_ops.show_scenario(sheet, scenario))
        self.toast(_("Showing scenario “{name}”").format(name=scenario.name))

    def _on_scenario_save(self, old: Scenario | None, new: Scenario) -> None:
        if not self._finish_edit():
            return
        sheet = self.current_sheet()
        if old is None:
            command = SetScenarios(sheet, [*sheet.scenarios, new], "Add Scenario")
        else:
            changed = [new if s is old else s for s in sheet.scenarios]
            command = SetScenarios(sheet, changed, "Edit Scenario")
        self.document.execute(command)

    def _on_scenario_delete(self, scenario: Scenario) -> None:
        if not self._finish_edit():
            return
        sheet = self.current_sheet()
        remaining = [s for s in sheet.scenarios if s is not scenario]
        self.document.execute(SetScenarios(sheet, remaining, "Delete Scenario"))
        self.toast(_("Deleted scenario “{name}”").format(name=scenario.name), undo=True)

    def _on_scenario_summary(self, shown: list, positions: list) -> None:
        if not self._finish_edit():
            return
        sheet, report = self.current_sheet(), None

        def build():
            nonlocal report
            results = [(sheet, *pos) for pos in positions]
            command, report = book_ops.scenario_summary(self.document, sheet, shown, results)
            return command

        if self._run(build):
            self.select_sheet(report)
            if self.sidebar_split.get_collapsed():
                self.sidebar_split.set_show_sidebar(False)  # it covers the summary

    # ------------------------------------------------------------- chart

    def _current_chart(self) -> tuple | None:
        """(sheet, drawing index, chart) of the selected chart or shown chart sheet (index
        None), else of the one with open settings, unless a page is behind them."""
        sheet, grid = self.current_sheet(), self.grid()
        if sheet is not None and sheet.chart is not None:
            return sheet, None, sheet.chart
        drawing = grid.selected_drawing() if grid is not None else None
        if drawing is not None and drawing.chart is not None:
            return sheet, grid.drawing, drawing.chart
        if self._chart_open and not self._page_open:
            return self._find_shown_chart(sheet)
        return None

    def _find_shown_chart(self, sheet) -> tuple | None:
        """Other drawings may have been added, moved or deleted since."""
        if self._shown_chart is None or self._shown_chart[0] is not sheet:
            return None
        _sheet, count, index, shown = self._shown_chart
        drawings = sheet.drawings
        found = next((i for i, d in enumerate(drawings) if d is shown), None)
        if found is None and len(drawings) == count and drawings[index].chart is not None:
            found = index  # edited or moved with its cells
        return (sheet, found, drawings[found].chart) if found is not None else None

    def _insert_chart(self) -> None:
        """Insert a chart of the selection (or the region around the active cell) and open its
        settings."""
        grid = self.grid()
        if grid is None or not self._finish_edit():
            return
        data = grid.selection.range
        if data.is_cell:
            data = navigation.current_region(grid.sheet, *grid.selection.active)
        grid.insert_chart(chart_series.from_range(grid.sheet, data), data)
        self._edit_chart()

    def _edit_chart(self) -> None:
        if self._current_chart() is None or not self._finish_edit():
            return
        self._chart_open = True
        if self.sidebar_split.get_collapsed():
            self._page_open = False  # else closing the chart covers the sheet with it
        self._update_sidebar()
        self.sidebar.scroll_to_top()

    def _on_chart_changed(self, chart) -> None:
        sheet, index, _old = self._current_chart()
        if index is not None:
            self.grid().edit_chart(index, chart)
            return

        def build() -> SetSheetAttr | None:
            if sheet.chart == chart:
                return None
            return SetSheetAttr(sheet, "chart", chart, _("Edit Chart"))

        self.document.preview.show(build, (sheet, "chart", None), PREVIEW_TIMEOUT)
