# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: formatting toolbar layout, focus, view menu, collapsible sections."""

from exqui.core.base.address import Range
from gi.repository import Gtk

from .util import (
    check,
    check_eq,
    find_buttons,
    find_buttons_in,
    shot,
    undo,
)


def layout(ctx):
    """Section order and contents; more/fewer decimal places."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    order = []
    child = win.toolbar.alignment_group.get_parent().get_first_child()
    while child is not None:
        order.append(child)
        child = child.get_next_sibling()
    tb = win.toolbar
    check(
        order.index(tb.alignment_group) + 1 == order.index(tb.numbers_group)
        and order.index(tb.numbers_group) + 1 == order.index(tb.borders_group)
        and order.index(tb.borders_group) + 1 == order.index(tb.data_group)
        and order.index(tb.data_group) + 1 == order.index(tb.insert_group)
        and order.index(tb.insert_group) + 1 == order.index(tb.font_group),
        "toolbar order: alignment, numbers, cells, data refinement, charts and images, font and colors",
    )
    font_actions = [b for b in find_buttons_in(tb.font_group.content)]
    check(
        tb.font_group.bg_color in font_actions and tb.font_group.fg_color in font_actions,
        "color buttons in the font section",
    )
    # active cell's format with one more / one fewer decimal
    from exqui.core.text.formatting import change_decimals

    grid.select_range(Range.parse("B2"))
    before = sheet.style(1, 1).number_format
    win.activate_action("win.more-decimals", None)
    after_more = sheet.style(1, 1).number_format
    win.activate_action("win.fewer-decimals", None)
    win.activate_action("win.fewer-decimals", None)
    after_fewer = sheet.style(1, 1).number_format
    check(
        after_more == change_decimals(before, 1, sheet.value(1, 1))
        and after_more != before
        and after_fewer == change_decimals(change_decimals(after_more, -1), -1),
        f"more and fewer digits ({before!r} → {after_more!r} → {after_fewer!r})",
    )
    undo(win, 3)
    check_eq(sheet.style(1, 1).number_format, before, "decimal changes undone")
    data_actions = [b.get_action_name() for b in find_buttons_in(tb.data_group.content)]
    insert_actions = [b.get_action_name() for b in find_buttons_in(tb.insert_group.content)]
    check(
        "win.validation" in data_actions
        and insert_actions
        == [
            "win.insert-chart",
            "win.insert-image",
            "win.edit-link",
            "win.edit-note",
            "win.collapse-insert-buttons",
        ],
        f"validation in data refinement, chart and image section ({data_actions}, {insert_actions})",
    )
    linked = tb.borders_group.content.get_first_child()
    parts = [linked.get_first_child(), linked.get_last_child()]
    # after the linked border buttons, possibly in an inner box
    following = [
        b.get_action_name()
        for b in find_buttons_in(tb.borders_group.content)
        if not b.is_ancestor(linked)
    ]
    check(
        parts[0] is tb.borders_group.last_border_button
        and parts[1] is tb.borders_group.borders_button
        and "linked" in linked.get_css_classes()
        and following
        == [
            "win.freeze",
            "win.merge",
            "win.lock-cells",
            "win.protect-sheet",
            "win.collapse-border-buttons",
        ],
        f"cells section: last used + borders menu (linked), freeze, merge, lock, protect, collapse ({following})",
    )
    yield


def focus_and_view_menu(ctx):
    """Buttons keep the focus in the grid; view menu hides and shows groups."""
    win, grid = ctx.win, ctx.grid
    grid.grab_focus()
    yield
    toolbar_buttons = find_buttons(win.toolbar, []) + find_buttons(win.formula_bar.name_group, [])
    grabby = [
        b.get_tooltip_text()
        for b in toolbar_buttons
        if b.get_focus_on_click()
        and isinstance(b.get_parent(), Gtk.Box)
        and not isinstance(b.get_ancestor(Gtk.SpinButton), Gtk.SpinButton)
    ]
    check(not grabby, f"toolbar buttons do not take focus on click ({grabby})")
    for setting, group in (
        ("show-edit-buttons", win.toolbar.edit_group),
        ("show-alignment-buttons", win.toolbar.alignment_group),
        ("show-border-buttons", win.toolbar.borders_group),
        ("show-data-buttons", win.toolbar.data_group),
        ("show-insert-buttons", win.toolbar.insert_group),
        ("show-number-buttons", win.toolbar.numbers_group),
        ("show-font-buttons", win.toolbar.font_group),
    ):
        win.activate_action(f"win.{setting}", None)
        hidden = (
            not group.get_visible() and not win.lookup_action(setting).get_state().get_boolean()
        )
        win.activate_action(f"win.{setting}", None)
        check(hidden and group.get_visible(), f"view menu toggles {setting}")
    yield
    check(
        win.get_focus() is grid,
        f"toggling toolbar groups keeps grid focus ({type(win.get_focus()).__name__})",
    )
    win.activate_action("win.show-edit-buttons", None)
    undo_buttons = [
        b
        for b in find_buttons(win.toolbar, [])
        if isinstance(b, Gtk.Button) and b.get_action_name() in ("win.undo", "win.redo")
    ]
    check(
        len(undo_buttons) == 2
        and all(b.get_mapped() for b in undo_buttons)
        and not win.toolbar.edit_group.get_visible(),
        "undo/redo stay visible without the edit buttons",
    )
    win.activate_action("win.show-edit-buttons", None)


def collapsible_sections(ctx):
    """Half-wide collapse button, overview when collapsed."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetCells

    colored = sheet.style(0, 1).with_(bg="#f6d32d", fg="#1c71d8")
    win.document.execute(SetCells(sheet, {(0, 1): (sheet.raw(0, 1), colored)}))
    tb = win.toolbar
    for section in tb.SECTIONS:
        group = tb.section(section)
        collapse = group.collapse
        check(
            collapse.get_action_name() == f"win.collapse-{section}-buttons"
            and collapse.has_css_class("exqui-collapse-button")
            and find_buttons_in(group.content)[-1] is collapse,  # possibly in an inner box
            f"{section} section ends with its collapse button",
        )
    yield
    bold = next(b for b in find_buttons(tb, []) if b.get_action_name() == "win.bold")
    collapse_width = tb.edit_group.collapse.get_width()
    check(
        0 < collapse_width <= bold.get_width() * 0.6,
        f"collapse button about half as wide ({collapse_width} vs {bold.get_width()})",
    )
    grid.select_range(Range.parse("A1"))  # bold header cell
    for section in tb.SECTIONS:
        win.activate_action(f"win.collapse-{section}-buttons", None)
    yield
    yield from shot(win, "28-collapsed-toolbar")

    from exqui.ui.widgets.color_blob import ColorBlob

    def overview(section):
        out, child = [], tb.section(section).overview.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Image):
                out.append(child.get_icon_name())
            elif isinstance(child, ColorBlob):
                out.append(("blob", child.icon_name, child.background))
            else:
                out.append(child.get_label())
            child = child.get_next_sibling()
        return out

    check(
        not tb.edit_group.content.get_visible()
        and tb.edit_group.summary.get_visible()
        and overview("edit") == ["format-text-bold-symbolic", "view-more-horizontal-symbolic"],
        f"collapsed basic editing shows the active text style ({overview('edit')})",
    )
    check_eq(
        overview("data"),
        ["exqui-table-symbolic", "view-more-horizontal-symbolic"],
        "nothing to show: first icon, then 'more'",
    )
    check(
        all(overview(s)[-1] == "view-more-horizontal-symbolic" for s in tb.SECTIONS),
        "every collapsed section ends with 'more'",
    )
    colors = overview("font")[1:3]
    bg = tb.font_group.bg_color.get_rgba()
    check(
        [c[1] for c in colors[:2]] == ["exqui-fill-color-symbolic", "exqui-text-color-symbolic"]
        and (colors[0][2] is None if bg is None else bg.equal(colors[0][2])),
        f"collapsed colors show both color buttons as they look ({colors})",
    )
    grid.select_range(Range.parse("B1"))  # yellow background, blue text
    yield
    yield from shot(tb.font_group.summary, "28b-collapsed-colors")
    colors = overview("font")[1:3]
    check(
        colors[0][2] is not None and colors[0][2].equal(tb.font_group.bg_color.get_rgba()),
        f"collapsed colors follow the cell's colors ({colors})",
    )
    grid.select_range(Range.parse("A1"))
    check(
        len(overview("font")) == 4
        and overview("font")[0].strip()
        and overview("font")[3] == "view-more-horizontal-symbolic",
        f"collapsed font shows font and size, then the colors ({overview('font')})",
    )
    win.activate_action("win.bold", None)  # overview follows the cell
    check_eq(
        overview("edit"),
        ["format-text-bold-symbolic", "view-more-horizontal-symbolic"],
        "overview follows the active cell",
    )
    undo(win)
    tb.edit_group.summary.emit("clicked")  # expands again
    check(
        tb.edit_group.content.get_visible() and not tb.edit_group.summary.get_visible(),
        "clicking the overview expands the section",
    )
    for section in tb.SECTIONS:
        if section != "edit":
            win.activate_action(f"win.collapse-{section}-buttons", None)
    check(
        all(tb.section(s).content.get_visible() for s in tb.SECTIONS),
        "all sections expanded again",
    )
