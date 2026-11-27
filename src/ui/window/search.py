# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin: find & replace across sheets."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from gi.repository import GLib

from ...core.base.address import Range
from ...core.editing.search import SearchOptions, find_all, next_match, replace_command
from ...core.features import protection_checks

if TYPE_CHECKING:
    from gi.repository import Adw

    from ...core.editing.document import Document
    from ...core.model.workbook import Workbook
    from ...core.text.localization import NumberLocale
    from ..controls.formula_bar import FormulaBar
    from ..grid.view import GridView


class SearchHost(Protocol):
    """Host attributes SearchMixin uses beyond Adw.ApplicationWindow."""

    document: Document
    workbook: Workbook
    locale: NumberLocale
    _grids: dict
    _pages: dict
    formula_bar: FormulaBar
    tab_view: Adw.TabView
    _focus_grid: Callable[[], None]
    _update_cell_ui: Callable[[], None]
    _update_status: Callable[[], None]
    _update_toolbar_visibility: Callable[[], None]
    grid: Callable[[], GridView | None]
    toast: Callable[..., None]


class SearchMixin:
    def _search_active(self) -> bool:
        return self.lookup_action("search").get_state().get_boolean()

    def _search_flag(self, name: str) -> bool:
        return self.lookup_action(name).get_state().get_boolean()

    def _search_options(self) -> SearchOptions:
        return SearchOptions(
            match_case=self._search_flag("search-match-case"),
            whole_word=self._search_flag("search-whole-word"),
            whole_cell=self._search_flag("search-whole-cell"),
            in_values=self._search_flag("search-in-values"),
            all_sheets=not self._search_flag("search-current-sheet"),
        )

    def set_search(self, active: bool, replace: bool = False):
        """Show (or hide) the search bar in place of the formula entry."""
        self.lookup_action("search").set_state(GLib.Variant.new_boolean(active))
        self.formula_bar.searching = active
        self._update_toolbar_visibility()
        if active:
            if replace:
                self._show_replace(True)
            self.formula_bar.focus_search()
            self._update_search(select=False)
        else:
            self._show_replace(False)
            self._search_matches = []
            self._search_status = ""
            for grid in self._grids.values():
                grid.set_search_hits(set())
            self._focus_grid()
            self._update_cell_ui()

    def _show_replace(self, show: bool):
        self.lookup_action("search-replace").set_state(GLib.Variant.new_boolean(show))
        self.formula_bar.replace_visible = show
        self._update_toolbar_visibility()
        if show and not self._search_active():
            self.set_search(True)
        if show and self.formula_bar.search_query():
            self.formula_bar.focus_replace()

    def _on_search_option(self, action, _param):
        action.set_state(GLib.Variant.new_boolean(not action.get_state().get_boolean()))
        # highlight filter button while any of its options is on
        filtered = any(
            self._search_flag(n)
            for n in ("search-whole-cell", "search-in-values", "search-current-sheet")
        )
        self.formula_bar.set_filter_active(filtered)
        in_values = self._search_flag("search-in-values")
        for name in ("replace-one", "replace-all"):
            self.lookup_action(name).set_enabled(not in_values)
        self._update_search(select=False)

    def _update_search(self, select: bool):
        """Recompute and highlight matches; select: go to first from the active cell."""
        grid = self.grid()
        query = self.formula_bar.search_query()
        if grid is None or not self._search_active():
            return
        matches = find_all(self.workbook, query, self._search_options(), grid.sheet, self.locale)
        self._search_matches = matches
        hits: dict = {}
        for sheet, r, c in matches:
            hits.setdefault(sheet, set()).add((r, c))
        for sheet, g in self._grids.items():
            g.set_search_hits(hits.get(sheet, set()))
        if query and not matches:
            self.formula_bar.set_search_error(True)
        else:
            self.formula_bar.set_search_error(False)
        if select and matches:
            here = (grid.sheet, *grid.selection.active)
            index = (
                matches.index(here)
                if here in matches
                else next_match(self.workbook, matches, grid.sheet, *grid.selection.active)
            )
            self._goto_match(index)
        else:
            self._set_search_status(self._current_match_index())
        self._update_cell_ui()

    def _current_match_index(self) -> int | None:
        grid = self.grid()
        if grid is None:
            return None
        here = (grid.sheet, *grid.selection.active)
        return self._search_matches.index(here) if here in self._search_matches else None

    def _set_search_status(self, index: int | None):
        n = len(self._search_matches)
        if not self.formula_bar.search_query():
            self._search_status = ""
        elif n == 0:
            self._search_status = _("No results")
        elif index is None:
            self._search_status = ngettext("{count} match", "{count} matches", n).format(count=n)
        else:
            self._search_status = _("Match {index} of {count}").format(index=index + 1, count=n)
        self._update_status()

    def _goto_match(self, index: int):
        sheet, r, c = self._search_matches[index]
        self._jumping_to_match = True
        try:
            if self.grid() is None or self.grid().sheet is not sheet:
                self.tab_view.set_selected_page(self._pages[sheet])
            self._grids[sheet].select_range(Range.cell(r, c))
        finally:
            self._jumping_to_match = False
        self._set_search_status(index)

    def find_step(self, backwards: bool):
        if not self._search_active():
            self.set_search(True)
            return
        if not self._search_matches:
            self._update_search(select=False)
        grid = self.grid()
        if grid is None or not self._search_matches:
            return
        index = next_match(
            self.workbook,
            self._search_matches,
            grid.sheet,
            *grid.selection.active,
            backwards=backwards,
        )
        self._goto_match(index)

    def replace_one(self):
        """Replace in the current match, then go to the next one."""
        index = self._current_match_index()
        if index is None:
            self.find_step(backwards=False)
            return
        match = self._search_matches[index]
        if protection_checks.blocks_editing(*match):
            self.toast(protection_checks.LOCKED_MESSAGE)
            self.find_step(backwards=False)
            return
        cmd, n, skipped = replace_command(
            self.workbook,
            [match],
            self.formula_bar.search_query(),
            self.formula_bar.replace_text(),
            self._search_options(),
            self.locale,
        )
        if cmd is not None:
            self.document.execute(cmd)
        elif skipped:
            self.toast(_("The replacement would create an invalid formula"))
        if self._search_matches:
            grid = self.grid()
            self._goto_match(
                next_match(self.workbook, self._search_matches, grid.sheet, *grid.selection.active)
            )

    def replace_all(self):
        query = self.formula_bar.search_query()
        if not query:
            return
        self._update_search(select=False)
        matches = [m for m in self._search_matches if not protection_checks.blocks_editing(*m)]
        locked = len(self._search_matches) - len(matches)
        cmd, n, skipped = replace_command(
            self.workbook,
            matches,
            query,
            self.formula_bar.replace_text(),
            self._search_options(),
            self.locale,
            "Replace All",
        )
        if cmd is not None:
            self.document.execute(cmd)
        message = (
            ngettext("Replaced in {count} cell", "Replaced in {count} cells", n).format(count=n)
            if n
            else _("Nothing replaced")
        )
        if skipped:
            message += f", skipped {skipped} (invalid formula)"
        if locked:
            message += f", skipped {locked} (locked)"
        self.toast(message)
