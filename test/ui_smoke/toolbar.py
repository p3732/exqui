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
    font_actions = [b for b in find_buttons_in(tb.font)]
    check(
        tb.font.bg_color in font_actions and tb.font.fg_color in font_actions,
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
        ],
        f"validation in data refinement, chart and image section ({data_actions}, {insert_actions})",
    )
    linked = tb.cells.get_first_child()
    parts = [linked.get_first_child(), linked.get_last_child()]
    # after the linked border buttons, possibly in an inner box
    following = [
        b.get_action_name() for b in find_buttons_in(tb.cells) if not b.is_ancestor(linked)
    ]
    check(
        parts[0] is tb.cells.last_border_button
        and parts[1] is tb.cells.borders_button
        and "linked" in linked.get_css_classes()
        and following
        == [
            "win.freeze",
            "win.merge",
            "win.lock-cells",
            "win.protect-sheet",
        ],
        f"cells section: last used + borders menu (linked), freeze, merge, lock, protect ({following})",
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
    """Separator before each section; collapsed: overview button with the buttons in a popover."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetCells

    colored = sheet.style(0, 1).with_(bg="#f6d32d", fg="#1c71d8")
    win.document.execute(SetCells(sheet, {(0, 1): (sheet.raw(0, 1), colored)}))
    tb = win.toolbar
    sections = [g.props.section for g in tb.sections()]
    for group in tb.sections():
        separator = group.get_first_child()
        check(
            isinstance(separator, Gtk.Separator)
            and separator.get_next_sibling() is group.summary
            and group.get_last_child() is group.content,
            f"{group.props.section} section: separator, then its buttons",
        )
    yield
    yield from shot(tb, "28a-expanded-toolbar")
    entries = list(tb.menu_entries)
    check_eq(
        [entry.props.section for entry in entries], sections, "toolbar menu: an entry per section"
    )
    menu_button = tb.menu_entries.get_ancestor(Gtk.MenuButton)
    menu_button.popup()
    yield
    icons = {
        "show": {True: "exqui-eye-symbolic", False: "exqui-eye-crossed-symbolic"},
        "collapse": {
            True: "exqui-section-collapsed-symbolic",
            False: "exqui-section-expanded-symbolic",
        },
    }
    for entry, section in zip(entries, sections):
        for kind, toggle in (("show", entry.show_toggle), ("collapse", entry.collapse_toggle)):
            action = win.lookup_action(f"{kind}-{section}-buttons")
            before = action.get_state().get_boolean()
            toggle.emit("clicked")
            changed = (
                action.get_state().get_boolean() != before
                and toggle.get_icon_name() == icons[kind][not before]
            )
            toggle.emit("clicked")
            check(
                changed
                and toggle.get_active() == before
                and toggle.get_icon_name() == icons[kind][before]
                and action.get_state().get_boolean() == before,
                f"toolbar menu toggles {kind} {section}",
            )
    win.activate_action("win.show-insert-buttons", None)  # both states of each toggle
    win.activate_action("win.collapse-data-buttons", None)
    for _frame in range(20):  # button transitions
        yield
    check_eq(
        [entry.collapse_toggle.is_sensitive() for entry in entries],
        [section != "insert" for section in sections],
        "hidden section: collapse toggle disabled",
    )
    yield from shot(tb.menu_entries, "28g-toolbar-menu")
    win.activate_action("win.show-insert-buttons", None)
    win.activate_action("win.collapse-data-buttons", None)
    check(
        all(entry.collapse_toggle.is_sensitive() for entry in entries),
        "shown again: collapse toggle enabled",
    )
    menu_button.popdown()
    yield
    grid.select_range(Range.parse("A1"))  # bold header cell
    for section in sections:
        win.activate_action(f"win.collapse-{section}-buttons", None)
    yield
    yield from shot(win, "28-collapsed-toolbar")

    from exqui.ui.widgets.color_blob import ColorBlob

    def overview(group):
        out, child = [], group.overview.get_first_child()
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
        tb.edit_group.content.is_ancestor(tb.edit_group.popover)
        and tb.edit_group.summary.get_visible()
        and overview(tb.edit_group) == ["format-text-bold-symbolic", "pan-down-symbolic"],
        f"collapsed basic editing shows the active text style ({overview(tb.edit_group)})",
    )
    check(
        tb.alignment.valign_box.get_parent() is tb.alignment
        and not tb.alignment.valign_button.get_visible(),
        "collapsed alignment shows the vertical alignment buttons inline",
    )
    check_eq(
        overview(tb.data_group),
        ["exqui-table-symbolic", "pan-down-symbolic"],
        "nothing to show: first icon, then 'more'",
    )
    check(
        all(overview(g)[-1] == "pan-down-symbolic" for g in tb.sections()),
        "every collapsed section ends with 'more'",
    )
    check(
        all(g.get_first_child().get_mapped() for g in tb.sections()),
        "collapsed sections keep their separator",
    )
    colors = overview(tb.font_group)[1:3]
    bg = tb.font.bg_color.get_rgba()
    check(
        [c[1] for c in colors[:2]] == ["exqui-fill-color-symbolic", "exqui-text-color-symbolic"]
        and (colors[0][2] is None if bg is None else bg.equal(colors[0][2])),
        f"collapsed colors show both color buttons as they look ({colors})",
    )
    grid.select_range(Range.parse("B1"))  # yellow background, blue text
    yield
    yield from shot(tb.font_group.summary, "28b-collapsed-colors")
    colors = overview(tb.font_group)[1:3]
    check(
        colors[0][2] is not None and colors[0][2].equal(tb.font.bg_color.get_rgba()),
        f"collapsed colors follow the cell's colors ({colors})",
    )
    grid.select_range(Range.parse("A1"))
    check(
        len(overview(tb.font_group)) == 4
        and overview(tb.font_group)[0].strip()
        and overview(tb.font_group)[3] == "pan-down-symbolic",
        f"collapsed font shows font and size, then the colors ({overview(tb.font_group)})",
    )
    win.activate_action("win.bold", None)  # overview follows the cell
    check_eq(
        overview(tb.edit_group),
        ["format-text-bold-symbolic", "pan-down-symbolic"],
        "overview follows the active cell",
    )
    undo(win)
    # the overview button shows the buttons in a popover; they work there
    group = tb.edit_group
    group.summary.popup()
    yield
    bold = next(b for b in find_buttons_in(group.content) if b.get_action_name() == "win.bold")
    was_bold = sheet.style(0, 0).bold
    check(
        group.popover.get_visible() and bold.get_mapped() and bold.get_active() == was_bold,
        "overview button opens the section's buttons in a popover",
    )
    wrap = next(
        b for b in find_buttons_in(tb.alignment_group.content) if b.get_action_name() == "win.wrap"
    )
    check(
        wrap.has_css_class("flat")
        and tb.alignment.valign_button.has_css_class("flat")
        and not bold.has_css_class("flat"),
        "buttons flat in the toolbar are flat in the popover too, linked ones stay raised",
    )
    yield from shot(group.popover, "28c-section-popover")
    tb.alignment_group.summary.popup()
    for _frame in range(20):  # button transitions
        yield
    yield from shot(tb.alignment_group.popover, "28d-section-popover-flat")
    win.activate_action("win.wrap", None)  # toggled: as in the toolbar
    for _frame in range(20):
        yield
    yield from shot(tb.alignment_group.popover, "28e-section-popover-toggled")
    undo(win)
    ctx.app.activate_action("about", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and not tb.alignment_group.popover.get_visible(),
        "a dialog closes the section's popover",
    )
    if dialog is not None:
        dialog.close()
    yield
    tb.font_group.summary.popup()
    yield
    before = set(Gtk.Window.list_toplevels())
    tb.font.bg_color.emit("clicked")
    for _frame in range(5):
        yield
    chooser = [w for w in Gtk.Window.list_toplevels() if w not in before and w.get_visible()]
    check(
        chooser and not tb.font_group.popover.get_visible(),
        "a color chooser closes the section's popover",
    )
    for window in chooser:
        window.close()
    yield
    bold.emit("clicked")
    check(sheet.style(0, 0).bold != was_bold, "a button in the popover applies to the cell")
    undo(win)
    group.popover.popdown()
    for section in sections:
        win.activate_action(f"win.collapse-{section}-buttons", None)
    check(
        wrap.has_css_class("flat") and tb.alignment.valign_button.has_css_class("flat"),
        "flat buttons stay flat when expanded again",
    )
    check(
        all(g.content.get_parent() is g for g in tb.sections()),
        "all sections expanded again",
    )
    check(
        tb.alignment.valign_box.is_ancestor(tb.alignment.valign_popover)
        and tb.alignment.valign_button.get_visible(),
        "expanded alignment puts the vertical alignment buttons back in their popover",
    )


def collapsed_at_start(ctx):
    """A section collapsed when the window opens: flat buttons flat in its popover."""
    from exqui.ui.window.window import app_settings

    settings = app_settings()
    if settings is None:
        return
    settings.set_boolean("collapse-insert-buttons", True)
    win = ctx.app.new_window()
    win.present()
    yield
    group = win.toolbar.insert_group
    group.summary.popup()
    yield
    ancestors, widget = [], group.popover.get_parent()
    while widget is not None:
        ancestors.append(widget)
        widget = widget.get_parent()
    buttons = find_buttons_in(group.content)
    check(
        group.popover.get_visible()
        and all(b.has_css_class("flat") for b in buttons)
        and not any(a.has_css_class("linked") for a in ancestors),
        "collapsed at start: popover not below a linked box, its buttons flat",
    )
    check(
        group.popover.get_parent() is group.summary,
        "the popover points to its overview button",
    )
    for _frame in range(20):  # button transitions
        yield
    yield from shot(group.popover, "28f-collapsed-at-start")
    group.popover.popdown()
    yield
    check(not group.summary.get_active(), "closing the popover releases the overview button")
    settings.set_boolean("collapse-insert-buttons", False)
    win.close()


def hidden_at_start(ctx):
    """A section hidden when the window opens: its collapse toggle is disabled."""
    from exqui.ui.window.window import app_settings

    settings = app_settings()
    if settings is None:
        return
    settings.set_boolean("show-insert-buttons", False)
    win = ctx.app.new_window()
    win.present()
    yield
    entries = win.toolbar.menu_entries
    entries.get_ancestor(Gtk.MenuButton).popup()
    yield
    check_eq(
        [entry.collapse_toggle.is_sensitive() for entry in entries],
        [group is not win.toolbar.insert_group for group in win.toolbar.sections()],
        "hidden at start: only its collapse toggle disabled",
    )
    entries.get_ancestor(Gtk.MenuButton).popdown()
    settings.set_boolean("show-insert-buttons", True)
    win.close()
