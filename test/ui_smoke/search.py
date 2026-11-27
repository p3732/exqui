# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: find & replace."""

from exqui.core.base.address import Range
from exqui.ui.controls.formula_bar import FormulaBar
from gi.repository import GLib, Gtk

from .util import (
    check,
    check_eq,
    direct_children,
    iter_controllers,
    shot,
    undo,
    until,
)


def find_and_replace(ctx):
    """Live search, options, replace one/all, closing the search."""
    win, wb = ctx.win, ctx.wb
    grid, _sheet = ctx.current()
    grid.select_range(Range.parse("A1"))
    win.activate_action("win.find", None)
    yield
    check_eq(
        win.formula_bar.formula_stack.get_visible_child_name(),
        "search",
        "search bar replaces the formula entry",
    )
    check(win.get_focus() is win.formula_bar.search_text, "search field has focus")
    check(
        win.formula_bar.search_nav.get_mapped() and not win.formula_bar.number_format.get_visible(),
        "search controls shown",
    )
    check(win.lookup_action("search").get_state().get_boolean(), "search toggle active")
    win.formula_bar.set_search_query("e")
    yield
    found = [(s.name, r, c) for s, r, c in win._search_matches]
    check(len(found) >= 2, f"live search finds matches ({found})")
    check(
        win.selection_indicator.status_label.get_text()
        == _("Match {index} of {count}").format(index=1, count=len(found)),
        f"status shows match ({win.selection_indicator.status_label.get_text()!r})",
    )
    first = grid.selection.active
    win.activate_action("win.find-next", None)
    check(grid.selection.active != first, "next match moves the selection")
    win.activate_action("win.find-previous", None)
    check_eq(grid.selection.active, first, "previous match goes back")
    check(win.get_focus() is win.formula_bar.search_text, "search field keeps focus")
    check(
        win.get_application().get_accels_for_action("win.go-to-cell") == ["<Control>g"],
        "Ctrl+G is win.go-to-cell",
    )
    win.activate_action("win.go-to-cell", None)
    check(grid.selection.active != first, "Ctrl+G in the search field: next match")
    check(win.get_focus() is win.formula_bar.search_text, "search field keeps focus (Ctrl+G)")
    win.activate_action("win.find-previous", None)
    win.activate_action("win.search-replace", None)
    yield
    win.formula_bar.focus_replace()
    win.activate_action("win.go-to-cell", None)
    check(grid.selection.active != first, "Ctrl+G in the replace entry: next match")
    win.activate_action("win.find-previous", None)
    win.activate_action("win.search-replace", None)
    grid.grab_focus()
    win.activate_action("win.go-to-cell", None)
    yield
    name_box = win.formula_bar.name_box
    check(name_box.has_focus() or win.get_focus().is_ancestor(name_box), "Ctrl+G: name box")
    check_eq(grid.selection.active, first, "Ctrl+G outside the search does not search")
    win.activate_action("win.go-to-cell", None)
    check(grid.selection.active != first, "Ctrl+G in the name box: next match")
    win.activate_action("win.find-previous", None)
    win.formula_bar.focus_search()
    yield
    yield from shot(win, "11-search")

    win.formula_bar.set_search_query("zzz-nothing")
    yield
    check(
        win.selection_indicator.status_label.get_text() == _("No results")
        and win.formula_bar.search_field.has_css_class("error"),
        "no results feedback",
    )

    win.formula_bar.set_search_query("apple")
    yield
    n_apple = len(win._search_matches)
    win.activate_action("win.search-match-case", None)
    yield
    check(len(win._search_matches) < n_apple, "match case narrows results")
    win.activate_action("win.search-match-case", None)
    toggles = [
        b for b in direct_children(win.formula_bar.search_field) if type(b) is Gtk.ToggleButton
    ]
    check_eq(len(toggles), 2, "match case / whole word toggles inside the search field")
    win.formula_bar.set_search_query("an")
    yield
    n_an = len(win._search_matches)
    win.activate_action("win.search-whole-word", None)
    yield
    check(
        len(win._search_matches) < n_an,
        f"whole word narrows results ({n_an} -> {len(win._search_matches)})",
    )
    win.activate_action("win.search-whole-word", None)
    win.activate_action("win.search-current-sheet", None)
    check(
        win.formula_bar.filter_button.has_css_class("active-filter"),
        "filter button highlighted when filtering",
    )
    win.activate_action("win.search-current-sheet", None)
    check(
        not win.formula_bar.filter_button.has_css_class("active-filter"),
        "filter highlight removed",
    )
    case_toggle = toggles[0]
    win.activate_action("win.search-match-case", None)
    check(case_toggle.get_active(), "case toggle checked (accent via CSS)")
    win.activate_action("win.search-match-case", None)
    sb = win.formula_bar.search_button.compute_bounds(win.formula_bar)[1]
    nav = win.formula_bar.replace_toggle.compute_bounds(win.formula_bar)[1]
    gap = sb.get_x() - (nav.get_x() + nav.get_width())
    check(abs(gap - 6) < 1, f"6 px between search controls and search button ({gap})")
    shortcuts = [
        sc
        for ctrl in iter_controllers(win.formula_bar)
        if isinstance(ctrl, Gtk.ShortcutController)
        for sc in ctrl
    ]
    triggers = {sc.get_trigger().to_string(): sc.get_action().to_string() for sc in shortcuts}
    check(
        triggers.get("<Alt>c") == "action(win.search-match-case)"
        and triggers.get("<Alt>w") == "action(win.search-whole-word)",
        f"Alt+C / Alt+W bound ({triggers})",
    )
    win.formula_bar.set_search_query("apple")
    yield

    win.activate_action("win.find-replace", None)
    yield
    check(win.formula_bar.replace_row.get_visible(), "replace row shown")
    se = win.formula_bar.search_field.compute_bounds(win.formula_bar)[1]
    re_ = win.formula_bar.replace_entry.compute_bounds(win.formula_bar)[1]
    check(
        abs(se.get_x() - re_.get_x()) < 1 and abs(se.get_width() - re_.get_width()) < 1,
        f"replace entry aligned with search field ({se.get_x()},{se.get_width()} vs {re_.get_x()},{re_.get_width()})",
    )
    win.formula_bar.replace_entry.set_text("Pear")
    win.activate_action("win.replace-all", None)
    yield
    check(
        not any(
            "apple" in (s.raw(r, c) or "").lower()
            for s, r, c in [(sh, *pos) for sh in wb.sheets for pos in sh.cells]
        ),
        "replace all replaced everything",
    )
    undo(win)
    yield
    check(any("Apple" in sh.raw(*pos) for sh in wb.sheets for pos in sh.cells), "undo replace all")
    win.formula_bar.set_search_query("Apple")
    yield
    current_grid = win.grid()
    pos = current_grid.selection.active
    check("apple" in current_grid.sheet.raw(*pos).lower(), "live search selected a match")
    win.activate_action("win.replace-one", None)
    yield
    check(
        "Pear" in current_grid.sheet.raw(*pos),
        f"replace one replaced the current match ({current_grid.sheet.raw(*pos)!r})",
    )
    check(
        win.grid().selection.active != pos or len(win._search_matches) <= 1,
        "replace one moves to the next match",
    )
    undo(win)
    yield
    sb = win.formula_bar.search_button.compute_bounds(win.formula_bar)[1]
    tg = win.formula_bar.replace_toggle.compute_bounds(win.formula_bar)[1]
    check(
        abs(sb.get_x() - (tg.get_x() + tg.get_width()) - 6) < 1,
        "6 px gap also with replace row shown",
    )
    win.activate_action("win.search-match-case", None)
    win.activate_action("win.search-current-sheet", None)
    yield
    yield from shot(win, "12-replace")
    win.activate_action("win.search-match-case", None)
    win.activate_action("win.search-current-sheet", None)

    # narrow window while searching
    win.formula_bar.emit("search-stop")
    yield
    check(
        win.formula_bar.formula_stack.get_visible_child_name() == "formula"
        and not win.formula_bar.replace_row.get_visible(),
        "escape closes search",
    )
    check(not grid._search_hits, "highlights cleared")
    check(win.get_focus() is grid, "focus back in the grid")


def search_field_teardown(ctx):
    """Pending debounced search is dropped when the formula bar leaves its window."""
    bar = FormulaBar()
    holder = Gtk.Window(child=bar)
    holder.present()
    yield
    emitted = []
    bar.connect("search-changed", lambda _b: emitted.append(True))
    bar.search_text.set_text("pending")  # starts the debounce timeout
    check(bar._search_timeout.added, "typing starts the debounce timeout")
    holder.set_child(None)  # unroot
    check(not bar._search_timeout.added, "no timeout pending after the bar left its window")
    holder.destroy()
    waited = []  # real time: frames may come faster than the delay
    GLib.timeout_add(FormulaBar.SEARCH_DELAY_MS * 3, lambda: waited.append(True))
    yield from until(lambda: waited, 600)
    check(waited and not emitted, "no late search-changed")
