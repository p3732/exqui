# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: formatting toolbar layout, focus, collapsible sections."""

from exqui.core.base.address import Range
from gi.repository import GLib, Gtk

from .util import (
    check,
    check_eq,
    direct_children,
    find_buttons,
    find_buttons_in,
    frames,
    shot,
    undo,
    undo_mark,
    until,
)


def _expand_sections(win):
    for group in win.toolbar.sections():
        if group.props.collapsed:
            win.activate_action(f"win.collapse-{group.props.section}-buttons", None)


def _menu_buttons(widget):
    for child in direct_children(widget):
        if isinstance(child, Gtk.MenuButton):
            yield child
        yield from _menu_buttons(child)


def layout(ctx):
    """Section order and contents; more/fewer decimal places."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    order = []
    child = win.toolbar.text_group.get_parent().get_first_child()
    while child is not None:
        order.append(child)
        child = child.get_next_sibling()
    tb = win.toolbar
    check_eq(
        order,
        [
            tb.text_group,
            tb.font_group,
            tb.clear_group,
            tb.numbers_group,
            tb.borders_group,
            tb.data_group,
            tb.rules_group,
            tb.insert_group,
        ],
        "toolbar order: text, font and colors, clear style, numbers, cells, data refinement, rules, insert",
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
    undo(win, 2)  # more, fewer
    check_eq(sheet.style(1, 1).number_format, before, "decimal changes undone")
    enabled = {}
    for rng in ("B2", "A1", "D2", "AN60"):
        grid.select_range(Range.parse(rng))
        yield
        enabled[rng] = [b.is_sensitive() for b in find_buttons_in(tb.numbers.digit_buttons)]
    check_eq(
        enabled,
        {"B2": [True, True], "A1": [False, False], "D2": [False, True], "AN60": [False, False]},
        "fewer/more digits only for numbers, fewer only with decimals",
    )
    grid.select_range(Range.parse("B2"))
    data_actions = [b.get_action_name() for b in find_buttons_in(tb.data_group.content)]
    rules_actions = [b.get_action_name() for b in find_buttons_in(tb.rules_group.content)]
    insert_actions = [b.get_action_name() for b in find_buttons_in(tb.insert_group.content)]
    check(
        rules_actions
        == [
            "win.validation",
            "win.conditional",
            "win.circle-invalid",
            "win.scenarios",
            "win.unlock-cells",
            "win.lock-cells",
            "win.protect-sheet",
        ]
        and insert_actions
        == [
            "win.insert-chart",
            "win.insert-image",
            "win.edit-link",
            "win.edit-note",
        ],
        f"conditional formatting, validation, scenarios, protection in the rules section, chart and image section ({rules_actions}, {insert_actions})",
    )
    main = next(
        b.get_popover().get_menu_model()
        for b in _menu_buttons(win)
        if b.get_tooltip_text() == _("Main Menu")
    )
    main_actions = [
        section.get_item_attribute_value(i, "action", None).get_string()
        for section in (main.get_item_link(k, "section") for k in range(main.get_n_items()))
        for i in range(section.get_n_items())
        if section.get_item_attribute_value(i, "action", None) is not None
    ]
    check(
        "win.names" in main_actions
        and not {*rules_actions, *data_actions, "win.protect-workbook"} & set(main_actions)
        and data_actions[:3] == ["win.create-table", "win.pivot-table", "win.filter"],
        f"tables and rules only in the toolbar, not in the main menu ({main_actions})",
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
        ],
        f"cells section: last used + borders menu (linked), freeze, merge ({following})",
    )
    yield


def focus(ctx):
    win, grid = ctx.win, ctx.grid
    grid.grab_focus()
    yield
    toolbar_buttons = find_buttons(win.toolbar, []) + find_buttons(win.formula_bar.name_group, [])
    grabby = [
        b.get_tooltip_text()
        for b in toolbar_buttons
        if b.get_focus_on_click()
        and isinstance(b.get_parent(), (Gtk.Box, Gtk.Revealer))
        and not isinstance(b.get_ancestor(Gtk.SpinButton), Gtk.SpinButton)
    ]
    check(not grabby, f"toolbar buttons do not take focus on click ({grabby})")
    _expand_sections(win)
    for group in win.toolbar.sections():
        action = f"win.collapse-{group.props.section}-buttons"
        win.activate_action(action, None)
        collapsed = group.props.collapsed
        win.activate_action(action, None)
        check(collapsed and not group.props.collapsed, f"{action} collapses and expands")
    yield
    check(
        win.get_focus() is grid,
        f"collapsing toolbar sections keeps grid focus ({type(win.get_focus()).__name__})",
    )
    win.activate_action("win.collapse-text-buttons", None)
    check(
        _button(win, "win.undo").get_mapped()
        and _button(win, "win.redo").get_mapped()
        and win.toolbar.text_group.props.collapsed,
        "undo/redo stay visible with the text section collapsed",
    )
    win.activate_action("win.collapse-text-buttons", None)


def menu_focus(ctx):
    from exqui.core.editing.commands import SetSheetAttr
    from exqui.core.model.protection import SheetProtection

    win, grid, tb = ctx.win, ctx.grid, ctx.win.toolbar

    def protect(protected):
        if protected != (ctx.sheet.protection is not None):
            protection = SheetProtection() if protected else None
            win.document.execute(SetSheetAttr(ctx.sheet, "protection", protection))

    grid.select_range(Range.parse("B2"))
    _expand_sections(win)
    for group in tb.sections():
        win.activate_action(f"win.collapse-{group.props.section}-buttons", None)
    yield from frames(3)
    buttons = {group.props.section: group.summary for group in tb.sections()}
    buttons["main"] = win.main_menu_button
    wrong = []
    for name, button, protected in [
        *((name, button, False) for name, button in buttons.items()),
        ("insert", buttons["insert"], True),  # all entries disabled
    ]:
        protect(protected)
        grid.grab_focus()
        button.popup()
        yield from frames(3)
        in_menu = win.get_focus().is_ancestor(button.get_popover()) != protected
        button.popdown()
        yield from frames(3)
        if not in_menu or win.get_focus() is not grid:
            wrong.append(name)
    protect(False)
    check(not wrong, f"closed toolbar menus return the focus to the grid ({wrong})")
    tb.insert_group.summary.popup()
    yield from frames(3)
    find_buttons_in(tb.insert_group.content)[-1].emit("clicked")
    yield from frames(3)
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and win.get_focus().is_ancestor(dialog),
        "a dialog opened from a toolbar menu has the focus",
    )
    dialog.close()
    yield from frames(3)
    check(win.get_focus() is grid, "closing the dialog returns the focus to the grid")
    _expand_sections(win)
    yield from frames(3)
    buttons["borders"], buttons["valign"] = tb.cells.borders_button, tb.text.valign_button
    buttons["cell type"] = tb.numbers.cell_type
    wrong = []
    for name, button, protected in [
        *((name, button, False) for name, button in buttons.items()),
        ("insert", buttons["insert"], True),
    ]:
        section = name in [group.props.section for group in tb.sections()]
        if section:
            win.activate_action(f"win.collapse-{name}-buttons", None)
        protect(protected)
        yield from frames(3)
        button.grab_focus()
        yield
        focused = win.get_focus().is_ancestor(button)
        button.popup()
        yield from frames(3)
        button.popdown()
        yield from frames(3)
        if not focused or win.get_focus() is not grid:
            wrong.append((name, protected, focused, win.get_focus()))
        if section:
            win.activate_action(f"win.collapse-{name}-buttons", None)
    protect(False)
    check(not wrong, f"menus opened by keyboard return the focus to the grid too ({wrong})")
    tb.cells.borders_button.grab_focus()
    yield from frames(3)
    check(
        win.get_focus().is_ancestor(tb.cells.borders_button),
        "a toolbar menu button can have the focus without opening its menu",
    )
    grid.grab_focus()
    _expand_sections(win)


def _button(win, action):
    return next(
        b
        for b in find_buttons(win.toolbar, [])
        if isinstance(b, Gtk.Button) and b.get_action_name() == action
    )


def redo_button(ctx):
    win, sheet = ctx.win, ctx.sheet
    from exqui.core.editing.commands import SetCells

    redo = _button(win, "win.redo")
    revealer = redo.get_parent()
    yield from frames(2)
    check(redo.get_mapped() and not redo.get_sensitive(), "wide: shown with nothing to redo")
    yield from shot(win.toolbar, "04c-toolbar-redo")
    win.set_default_size(360, 294)
    yield from until(lambda: not redo.get_mapped(), 20)
    yield from frames(2)
    check(
        not redo.get_mapped() and revealer.get_width() == 0, "narrow: hidden with nothing to redo"
    )
    win.document.execute(SetCells(sheet, {(0, 6): ("x", sheet.style(0, 6))}))
    undo(win)
    yield from until(redo.get_mapped, 20)
    yield from frames(2)
    check(redo.get_mapped() and redo.get_sensitive(), "narrow: shown after undo")
    min_w = win.get_content().measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    check(min_w <= 360, f"narrow: fits with the redo button (minimum {min_w})")
    yield from shot(win, "04d-narrow-redo")
    adjustment = win.toolbar.text_group.get_ancestor(Gtk.ScrolledWindow).get_hadjustment()
    adjustment.set_value(60)
    yield from frames(20)
    yield from shot(win, "04e-narrow-scrolled")  # shadow at both sides, border on the left
    adjustment.set_value(0)
    redo.emit("clicked")
    yield from until(lambda: not redo.get_mapped(), 20)
    check(sheet.raw(0, 6) == "x" and not redo.get_mapped(), "narrow: redoes, then hides")
    win.set_default_size(1100, 720)
    yield from until(redo.get_mapped, 20)
    check(redo.get_mapped() and not redo.get_sensitive(), "wide again: shown")


def collapsible_sections(ctx):
    """Separator between sections; collapsed: overview button with the buttons in a popover."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE

    colored = sheet.style(0, 1).with_(bg="#f6d32d", fg="#1c71d8")
    win.document.execute(SetCells(sheet, {(0, 1): (sheet.raw(0, 1), colored)}))
    tb = win.toolbar
    _expand_sections(win)
    sections = [g.props.section for g in tb.sections()]
    for group in tb.sections():
        separator = group.get_first_child()
        check(
            isinstance(separator, Gtk.Separator)
            and separator.get_visible() == (group is not tb.text_group)
            and separator.get_next_sibling() is group.summary
            and group.get_last_child() is group.content,
            f"{group.props.section} section: separator (not in the first), then its buttons",
        )
    yield
    yield from shot(tb, "28a-expanded-toolbar")
    size_text = tb.font.font_size.get_delegate()
    needed = size_text.create_pango_layout("144").get_pixel_size()[0]
    check(
        needed < size_text.get_width() <= needed + 3,
        f"font size entry just fits 3 digits ({needed} px in {size_text.get_width()} px)",
    )
    families = sorted((f.get_name() for f in grid.get_pango_context().list_families()), key=len)
    widths = []
    for family in (families[0], families[-1]):
        styled = DEFAULT_STYLE.with_(font=family)
        win.document.execute(SetCells(sheet, {(0, 0): (sheet.raw(0, 0), styled)}))
        yield
        widths.append(tb.font.font_button.get_width())
        check_eq(
            tb.font.font_button.get_tooltip_text(),
            _("Font: {name}").format(name=family),
            "font button: full name as tooltip",
        )
    styled = DEFAULT_STYLE.with_(font="Liberation Sans Not Installed")
    win.document.execute(SetCells(sheet, {(0, 0): (sheet.raw(0, 0), styled)}))
    yield
    button = tb.font.font_button
    widths.append(button.get_width())
    check(
        button.family_label.get_text() == styled.font
        and button.family_label.get_layout().is_ellipsized()
        and button.missing_icon.get_mapped()
        and button.get_tooltip_text() == _("Font: {name} (not installed)").format(name=styled.font),
        "font button: name and icon of a font that is not installed",
    )
    yield from shot(tb, "28i-long-font-name")
    undo(win, 3)
    check(not button.missing_icon.get_visible(), "font button: no icon for an installed font")
    check(len(set(widths)) == 1, f"font button: fixed width ({widths} for {families[-1]!r})")
    entries = list(win.section_entries)
    check_eq(
        [entry.props.section for entry in entries],
        sections,
        "main menu: an entry per toolbar section",
    )
    menu_button = win.main_menu_button
    menu_button.popup()
    yield from frames(3)
    yield from shot(menu_button.get_popover(), "28q-main-menu")
    menu_button.get_popover().set_property("visible-submenu", _("_Toolbar Sections"))
    yield from frames(3)
    check(all(entry.get_mapped() for entry in entries), "toolbar sections submenu shown")
    icons = {
        True: "exqui-section-collapsed-symbolic",
        False: "exqui-section-expanded-symbolic",
    }
    for entry, section, group in zip(entries, sections, tb.sections(), strict=True):
        before = group.props.collapsed
        for expected in (not before, before):
            entry.emit("activate")
            check(
                group.props.collapsed == expected
                and win.lookup_action(f"collapse-{section}-buttons").get_state().get_boolean()
                == expected
                and entry.state_image.get_icon_name() == icons[expected]
                and entry.get_tooltip_text()
                == (_("Expand Section") if expected else _("Collapse Section")),
                f"toolbar menu: {section} {'collapsed' if expected else 'expanded'}",
            )
    check(menu_button.get_active(), "toolbar menu stays open while toggling")
    check(
        all(
            entry.get_activatable()
            and entry.is_sensitive()
            and Gtk.test_accessible_has_state(entry, Gtk.AccessibleState.EXPANDED)
            for entry in entries
        ),
        "toolbar menu: rows can be clicked and tell their state",
    )
    win.activate_action("win.collapse-data-buttons", None)  # both states
    yield
    tops = [entry.compute_bounds(win.section_entries)[1].get_y() for entry in entries]
    check(tops[1] - tops[0] < 50, f"toolbar menu: compact rows ({tops[1] - tops[0]})")
    yield from shot(menu_button.get_popover(), "28g-toolbar-menu")
    win.activate_action("win.collapse-data-buttons", None)
    menu_button.popdown()
    yield
    grid.select_range(Range.parse("A1"))  # bold header cell
    for section in sections:
        win.activate_action(f"win.collapse-{section}-buttons", None)
    yield
    yield from shot(win, "28-collapsed-toolbar")

    from exqui.ui.toolbar.cell_type_icon import CellTypeIcon
    from exqui.ui.widgets.color_blob import ColorBlob

    def overview(group):
        out, child = [], group.overview.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Image):
                out.append(child.get_icon_name())
            elif isinstance(child, CellTypeIcon):
                out.append((child.props.kind, child.props.currency))
            elif isinstance(child, ColorBlob):
                out.append((child.icon_name, child.background, child.foreground))
            else:
                out.append(child.get_label())
            child = child.get_next_sibling()
        return out

    check(
        tb.text_group.content.is_ancestor(tb.text_group.popover)
        and tb.text_group.summary.get_visible()
        and overview(tb.text_group)
        == ["exqui-text-plain-symbolic", "format-justify-left-symbolic", "pan-down-symbolic"],
        f"collapsed text section: plain icon without a text style ({overview(tb.text_group)})",
    )
    check(
        tb.text.valign_box.get_parent() is tb.text.valign_row
        and tb.text.valign_row.get_prev_sibling().get_first_child().get_action_name() == "win.align"
        and not tb.text.valign_button.get_visible(),
        "collapsed text section shows the vertical alignment buttons inline in an own row",
    )
    check_eq(
        overview(tb.data_group),
        ["exqui-table-symbolic", "pan-down-symbolic"],
        "nothing to show: first icon, then 'more'",
    )
    check_eq(
        overview(tb.rules_group),
        ["exqui-validation-symbolic", "pan-down-symbolic"],
        "collapsed rules section: the validation icon",
    )
    win.activate_action("win.freeze", None)
    check_eq(
        overview(tb.borders_group),
        ["exqui-borders-symbolic", "pan-down-symbolic"],
        "collapsed cells section: always the borders icon, also with frozen panes",
    )
    undo(win)
    check(
        all(overview(g)[-1] == "pan-down-symbolic" for g in tb.sections()),
        "every collapsed section ends with 'more'",
    )
    check(
        all(g.get_first_child().get_mapped() for g in tb.sections()[1:])
        and not tb.text_group.get_first_child().get_mapped(),
        "collapsed sections keep their separator, the first has none",
    )
    clear = tb.clear_group.content
    check(
        tb.clear_group not in tb.sections()
        and clear.get_action_name() == "win.clear-style"
        and clear.get_mapped()
        and tb.clear_group.get_first_child().get_mapped()
        and not tb.clear_group.summary.get_visible(),
        "clear style has its own section that stays expanded",
    )
    size = f"{tb.font.font_size.get_value():g}"
    check_eq(
        overview(tb.font_group),
        [("exqui-font-size-symbolic", None, None), size, "pan-down-symbolic"],
        "collapsed font shows the font size, without colors a plain icon",
    )
    yield from shot(tb.font_group.summary, "28h-collapsed-no-colors")
    widths = {}
    for points in (8, 11, 144):
        styled = DEFAULT_STYLE.with_(font_size=points)
        win.document.execute(SetCells(sheet, {(0, 0): (sheet.raw(0, 0), styled)}))
        yield from frames(2)
        widths[points] = tb.font_group.summary.get_width()
    check(len(set(widths.values())) == 1, f"collapsed font: same width for all sizes ({widths})")
    yield from shot(tb.font_group.summary, "28m-collapsed-144")
    undo(win, 3)
    grid.select_range(Range.parse("B1"))  # yellow background, blue text
    yield
    yield from shot(tb.font_group.summary, "28b-collapsed-colors")
    _icon, bg, fg = overview(tb.font_group)[0]
    check(
        bg is not None
        and fg is not None
        and bg.equal(tb.font.bg_color.get_rgba())
        and fg.equal(tb.font.fg_color.get_rgba()),
        f"collapsed font: icon in the cell's font color on its background color ({bg}, {fg})",
    )
    grid.select_range(Range.parse("A1"))
    styled = DEFAULT_STYLE.with_(
        italic=True, underline=True, align="right", valign="top", wrap=True
    )
    win.document.execute(SetCells(sheet, {(0, 0): (sheet.raw(0, 0), styled)}))
    check_eq(
        overview(tb.text_group),
        ["format-text-italic-symbolic", "format-justify-right-symbolic", "pan-down-symbolic"],
        "overview follows the active cell: one icon for text style, one for alignment",
    )
    yield
    yield from shot(tb, "28c-collapsed-text")
    undo(win)
    # the overview button shows the buttons in a popover; they work there
    group = tb.text_group
    group.summary.popup()
    yield
    bold = next(b for b in find_buttons_in(group.content) if b.get_action_name() == "win.bold")
    was_bold = sheet.style(0, 0).bold
    check(
        group.popover.get_visible() and bold.get_mapped() and bold.get_active() == was_bold,
        "overview button opens the section's buttons in a popover",
    )
    wrap = next(
        b for b in find_buttons_in(tb.text_group.content) if b.get_action_name() == "win.wrap"
    )
    check(
        wrap.has_css_class("flat")
        and tb.text.valign_button.has_css_class("flat")
        and not bold.has_css_class("flat"),
        "buttons flat in the toolbar are flat in the popover too, linked ones stay raised",
    )
    for _frame in range(20):  # button transitions
        yield
    last = [row.get_last_child().compute_bounds(row)[1] for row in direct_children(tb.text)]
    ends = [bounds.get_x() + bounds.get_width() for bounds in last]
    check(len(set(ends)) == 1, f"text popover: rows of the same length ({ends})")
    yield from shot(tb.text_group.popover, "28d-section-popover-flat")
    win.activate_action("win.wrap", None)  # toggled: as in the toolbar
    for _frame in range(20):
        yield
    yield from shot(tb.text_group.popover, "28e-section-popover-toggled")
    undo(win)
    ctx.app.activate_action("about", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and not tb.text_group.popover.get_visible(),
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
    tb.font_group.summary.popup()
    yield
    before = set(Gtk.Window.list_toplevels())
    tb.font.font_button.emit("clicked")
    for _frame in range(5):
        yield
    chooser = [w for w in Gtk.Window.list_toplevels() if w not in before and w.get_visible()]
    check(
        chooser and not tb.font_group.popover.get_visible(),
        "a font chooser closes the section's popover",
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
        wrap.has_css_class("flat") and tb.text.valign_button.has_css_class("flat"),
        "flat buttons stay flat when expanded again",
    )
    check(
        all(g.content.get_parent() is g for g in tb.sections()),
        "all sections expanded again",
    )
    check(
        tb.text.valign_box.is_ancestor(tb.text.valign_popover)
        and tb.text.valign_button.get_visible(),
        "expanded text section puts the vertical alignment buttons back in their popover",
    )


def font_menu(ctx):
    win, sheet = ctx.win, ctx.sheet
    _expand_sections(win)
    group, font = win.toolbar.font_group, win.toolbar.font
    entries = [font.font_button, font.bg_color, font.fg_color]
    yield
    check(
        font.font_size.get_prev_sibling() is font.font_button
        and not font.size_row.get_mapped()
        and font.bg_color.get_tooltip_text() == _("Background Color"),
        "expanded font section: font and size linked, colors with tooltips",
    )
    lefts = [
        w.compute_bounds(font)[1].get_x()
        for w in (font.bg_color, font.fg_color, font.font_button, font.font_size)
    ]
    check(lefts == sorted(lefts), f"expanded font section: colors before the font ({lefts})")
    yield from shot(font, "28k-font-icons")
    win.activate_action("win.collapse-font-buttons", None)
    yield from frames(3)
    group.summary.popup()
    yield from frames(20)
    tops = [
        w.compute_bounds(font)[1].get_y()
        for w in (font.bg_color, font.fg_color, font.font_button, font.font_size)
    ]
    check(
        tops == sorted(tops) and group.popover.has_css_class("menu"),
        f"font menu: background, font color, font, size ({tops})",
    )
    check_eq(
        [e.get_height() for e in entries], [32] * 3, "font menu: entries as high as menu items"
    )
    check(font.bg_color.get_tooltip_text() is None, "font menu: no tooltips repeating texts")
    font.font_size.set_value(20)
    check(
        sheet.style(*ctx.grid.selection.active).font_size == 20 and group.popover.get_visible(),
        "font menu: size applied, the menu stays open",
    )
    font.fg_color.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
    yield from frames(20)
    yield from shot(group.popover, "28j-font-menu")
    font.fg_color.unset_state_flags(Gtk.StateFlags.PRELIGHT)
    colored = sheet.style(0, 0).with_(bg="#f6d32d", fg="#1c71d8", font="Not Installed Sans")
    from exqui.core.editing.commands import SetCells

    win.document.execute(SetCells(sheet, {(0, 0): (sheet.raw(0, 0), colored)}))
    yield from frames(20)
    yield from shot(group.popover, "28j-font-menu-colors")
    group.popover.popdown()
    undo(win, 2)
    win.activate_action("win.collapse-font-buttons", None)
    yield from frames(20)
    check(
        font.font_size.get_prev_sibling() is font.font_button
        and not font.font_button.has_css_class("flat"),
        "expanded again: font and size linked",
    )
    yield from shot(font, "28l-font-icons-again")


def font_size_steps(ctx):
    """Stepping through sizes is one undo step."""
    import os

    from exqui.core.model.protection import (
        ActionProtection,
        EditRange,
        Password,
        SheetProtection,
    )
    from exqui.ui.dialog.dialogs import SaveChangesDialog
    from exqui.ui.window import format as window_format
    from gi.repository import Gio

    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    history, preview = ctx.doc.history, ctx.doc.preview
    _expand_sections(win)
    spin, group = win.toolbar.font.font_size, win.toolbar.font_group

    def size(cell=(1, 1)):
        return sheet.style(*cell).font_size

    def undo_steps():
        return [label for _id, label, _inverse in history._undo]

    timeout, window_format.PREVIEW_TIMEOUT = window_format.PREVIEW_TIMEOUT, 100
    try:
        grid.select_range(Range.parse("B2"))
        yield
        for points in (20, 21, 22):
            spin.set_value(points)
        check(
            size() == 22 and undo_steps() == [] and _button(win, "win.undo").get_sensitive(),
            "font size steps apply at once, are no undo steps yet, but can be undone",
        )
        check(win.get_focus() is grid, "changing the font size returns the focus to the grid")
        yield from until(undo_steps, 300)
        check_eq(undo_steps(), ["Font Size"], "font size steps are one undo step after a while")

        spin.set_value(30)
        spin.set_value(31)
        undo(win)
        check(size() == 22 and history.can_redo, "undo during the steps takes back all of them")
        win.activate_action("win.redo", None)
        check_eq(size(), 31, "redo brings the last size back")
        undo(win, 2)
        check(size() is None and undo_steps() == [], "nothing left to undo")

        for points in (20, 21, 19, 18):
            spin.set_value(points)
        check_eq(undo_steps(), ["Font Size"], "smaller sizes after larger ones: another undo step")
        undo(win)
        check_eq(size(), 21, "undo takes back the smaller sizes only")
        undo(win)

        spin.set_value(20)
        grid.select_range(Range.parse("B3"))
        spin.set_value(24)
        check(
            size() == 20 and size((2, 1)) == 24 and undo_steps() == ["Font Size"],
            "font size of another cell is another undo step",
        )
        undo(win, 2)

        grid.select_range(Range.parse("B2"))
        yield
        start = spin.get_value()
        spin.grab_focus()
        for _ in range(2):
            spin.emit("change-value", Gtk.ScrollType.STEP_UP)
        check(
            size() == start + 2 and win.get_focus().is_ancestor(spin),
            "Up in the font size field keeps the focus there",
        )
        spin.emit("activate")
        check(
            size() == start + 2 and win.get_focus() is grid,
            "Enter in the font size field returns the focus to the grid",
        )
        undo(win)

        history.mark_saved()
        spin.set_value(20)
        win.close()
        yield
        dialog = win.get_visible_dialog()
        check(isinstance(dialog, SaveChangesDialog), "closing asks to save a size just changed")
        dialog.force_close()
        yield
        win.file = Gio.File.new_for_path(os.path.join(ctx.outdir, "font-size.exqui"))
        spin.set_value(21)
        win.save()
        check(
            not history.modified and undo_steps()[-1:] == ["Font Size"],
            "saving a size just changed leaves nothing unsaved",
        )

        win.activate_action("win.collapse-font-buttons", None)
        yield from frames(3)
        group.summary.popup()
        yield from frames(3)
        before = undo_steps()
        spin.set_value(26)
        spin.set_value(27)
        check(
            not preview._timer.added and undo_steps() == before and group.popover.get_visible(),
            "font menu: no undo step while it is open",
        )
        group.popover.popdown()
        check_eq(undo_steps(), [*before, "Font Size"], "closing the font menu adds the undo step")

        sheet.protection = SheetProtection(allowed=frozenset({ActionProtection.FORMAT_CELLS}))
        sheet.edit_ranges = [EditRange("Secret", (Range.parse("B2"),), Password.make("pw"))]
        group.summary.popup()
        yield from frames(3)
        spin.set_value(33)
        yield
        alert = win.get_visible_dialog()
        check(size() == 27 and alert is not None, "a password range asks before changing the size")
        alert.emit("response", "edit")
        alert.force_close()
        check(
            size() == 33 and preview._timer.added,
            "confirmed: the size becomes an undo step by itself, as the menu was closed",
        )
        sheet.protection, sheet.edit_ranges = None, []
        win.activate_action("win.collapse-font-buttons", None)
        yield from frames(3)
    finally:
        window_format.PREVIEW_TIMEOUT = timeout


def numbers_menu(ctx):
    win, sheet = ctx.win, ctx.sheet
    history, preview = ctx.doc.history, ctx.doc.preview
    ctx.grid.select_range(Range.parse("B2"))
    _expand_sections(win)
    group, numbers = win.toolbar.numbers_group, win.toolbar.numbers
    digits = find_buttons_in(numbers.digit_buttons)
    yield
    check(
        numbers.cell_type.get_mapped()
        and all(b.get_mapped() and b.get_tooltip_text() for b in digits),
        "numbers section: cell type and digits",
    )
    win.activate_action("win.collapse-number-buttons", None)
    yield from frames(3)
    adjustment = group.get_ancestor(Gtk.ScrolledWindow).get_hadjustment()
    adjustment.set_value(group.compute_bounds(group.get_parent())[1].get_x())
    yield from frames(3)
    check(
        not numbers.get_mapped() and group.summary.get_mapped(), "collapsed: overview button only"
    )
    icon = group.overview.get_first_child().props
    check_eq(icon.kind, "automatic", "collapsed numbers section: the cell's type")
    widths = {group.summary.get_width()}
    for number_format in ("0%", '0 "CHF"', '"x"'):
        numbers.cell_type.show_format(number_format)
        group.show_overview(numbers.overview(), "")
        yield from frames(2)
        widths.add(group.summary.get_width())
    check(len(widths) == 1, f"collapsed numbers section: same width for all types ({widths})")
    win._update_cell_ui()
    group.summary.popup()
    yield from frames(20)
    rows = numbers.cell_type.rows()
    tops = [w.compute_bounds(group.popover)[1].get_y() for w in (rows[-1], *digits)]
    check(
        group.popover is numbers.cell_type.popover
        and all(w.get_mapped() for w in (*rows, *digits))
        and tops == sorted(tops),
        f"numbers menu: the types, then the digits ({tops})",
    )
    starts = [
        [
            w.compute_bounds(group.popover)[1].get_x()
            for w in list(direct_children(entry.get_child()))[:2]
        ]
        for entry in (rows[0], digits[0])
    ]
    check(starts[0] == starts[1], f"numbers menu: icons and texts aligned ({starts})")
    yield from shot(group.popover, "28j-number-menu")
    for _click in range(3):
        digits[-1].emit("clicked")
    yield
    check(group.popover.get_visible(), "numbers menu: stays open for repeated clicks")
    check(
        history._undo == [] and history.can_undo and not preview._timer.added,
        "numbers menu: no undo step while it is open",
    )
    group.popover.popdown()
    yield
    check_eq(sheet.style(1, 1).number_format, "0.0000", "numbers menu: 1.5 with three more digits")
    check_eq(len(history._undo), 1, "closing the numbers menu adds one undo step for its clicks")
    for _click in range(2):
        win.activate_action("win.more-decimals", None)
    check(
        sheet.style(1, 1).number_format == "0.000000"
        and len(history._undo) == 1
        and preview._timer.added,
        "more digits: no undo step until the clicks pause",
    )
    for _click in range(2):
        win.activate_action("win.fewer-decimals", None)
    check(
        sheet.style(1, 1).number_format == "0.0000" and undo_mark(win) == 3,
        "fewer digits after more digits are another undo step",
    )
    undo(win, 2)
    check_eq(sheet.style(1, 1).number_format, "0.0000", "clicks undone by direction")
    undo(win)
    check_eq(sheet.style(1, 1).number_format, "General", "all clicks in the menu undone at once")
    group.summary.popup()
    yield from frames(3)
    next(r for r in rows if r.kind == "percent").emit("activate")
    yield from frames(3)
    check(
        sheet.style(1, 1).number_format == "0.00%"
        and not group.popover.get_visible()
        and win.get_focus() is ctx.grid,
        "numbers menu: a type is applied, closes the menu and returns the focus to the grid",
    )
    undo(win)
    group.set_sensitive(False)  # as in protected sheets
    win.activate_action("win.collapse-number-buttons", None)
    group.set_sensitive(True)
    yield from frames(3)
    check(
        numbers.cell_type.get_popover() is numbers.cell_type.popover
        and numbers.cell_type.is_sensitive()
        and numbers.cell_type.popover.is_sensitive()
        and all(b.get_mapped() for b in digits),
        "expanded again: the cell type button has its menu back, the digits are beside it",
    )
    numbers.cell_type.popup()
    yield from frames(3)
    check(rows[0].get_mapped() and not digits[0].is_ancestor(group.popover), "expanded: types only")
    numbers.cell_type.popdown()


def cells_menu(ctx):
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    _expand_sections(win)
    group, cells = win.toolbar.borders_group, win.toolbar.cells
    grid.select_range(Range.parse("B2:C3"))
    entries = [b for b in find_buttons_in(cells.cell_buttons) if b.get_visible()]
    yield from shot(cells, "28k-border-icons")
    win.activate_action("win.collapse-border-buttons", None)
    yield from frames(3)
    adjustment = group.get_ancestor(Gtk.ScrolledWindow).get_hadjustment()
    adjustment.set_value(group.compute_bounds(group.get_parent())[1].get_x())
    yield from frames(3)
    check(not cells.get_mapped() and group.summary.get_mapped(), "collapsed: overview button only")
    group.summary.popup()
    yield from frames(20)
    row = cells.border_sample.get_ancestor(Gtk.Button)
    tops = [b.compute_bounds(group.popover)[1].get_y() for b in (row, *entries)]
    check(
        group.popover is cells.borders_popover
        and all(b.get_mapped() for b in (row, *entries))
        and [b - a for a, b in zip(tops, tops[1:], strict=False)] == [45, 32],
        f"cells menu: borders, line style, then the other entries ({tops})",
    )
    yield from shot(group.popover, "28j-border-menu")
    row.emit("clicked")
    yield from frames(3)
    check(
        cells.border_color.get_mapped() and not entries[0].get_mapped(),
        "cells menu: line style submenu",
    )
    win.activate_action("win.border-line", GLib.Variant.new_string("thin"))
    yield from frames(3)
    win.activate_action("win.borders", GLib.Variant.new_string("all"))
    check(
        sheet.style(1, 1).border_top == "thin" and group.popover.get_visible(),
        "cells menu: stays open after applying borders",
    )
    merge = next(b for b in entries if b.get_action_name() == "win.merge")
    merge.emit("clicked")
    yield
    check(
        sheet.merges == [Range.parse("B2:C3")]
        and merge.get_active()
        and not group.popover.get_visible(),
        "cells menu: merge entry merges, is pressed and closes the menu",
    )
    group.summary.popup()
    yield from frames(20)
    check_eq(
        [b.get_action_name() for b in entries if _has_checkmark(b)],
        ["win.merge"],
        "cells menu: checkmark on the enabled entry only",
    )
    yield from shot(group.popover, "28j-border-menu-merged")
    group.popover.popdown()
    undo(win, 2)
    ctx.app.activate_action("about", None)
    yield
    if (dialog := win.get_visible_dialog()) is not None:
        dialog.close()
    yield
    win.activate_action("win.collapse-border-buttons", None)
    yield from frames(20)
    check(
        cells.borders_button.get_popover() is cells.borders_popover
        and all(b.get_mapped() for b in entries)
        and not cells.cell_entries.get_visible(),
        "expanded again: borders button has its menu back, without the entries",
    )
    yield from shot(cells, "28l-border-icons-again")
    cells.borders_button.popup()
    yield from frames(3)
    check(cells.borders_popover.get_visible() and row.get_mapped(), "expanded: borders menu opens")
    cells.borders_popover.popdown()


def data_menu(ctx):
    yield from _section_menu(ctx.win, ctx.win.toolbar.data_group)


def conditional_button(ctx):
    win, grid = ctx.win, ctx.grid
    _expand_sections(win)
    grid.select_range(Range.parse("B2:C3"))
    yield
    button = next(
        b
        for b in find_buttons_in(win.toolbar.rules_group.content)
        if b.get_action_name() == "win.conditional"
    )
    button.emit("clicked")
    yield
    check(
        button.get_active() and win.sidebar.props.content is win.conditional_sidebar,
        "conditional formatting button opens the sidebar and is pressed",
    )
    button.emit("clicked")
    yield
    check(
        not button.get_active() and not win.sidebar_split.get_show_sidebar(),
        "and closes it when released",
    )


def table_button(ctx):
    from exqui.core.editing import table_ops
    from exqui.ui.dialog.table_dialog import TableDialog, TableOptionsDialog

    win, grid = ctx.win, ctx.grid
    _expand_sections(win)
    button = win.toolbar.data.table_button

    def expect(title, dialog_type, when):
        yield
        check(
            button.props.title == title and button.get_tooltip_text().startswith(f"{title} ("),
            f"table button {when}: {title} ({button.get_tooltip_text()})",
        )
        button.emit("clicked")
        yield
        dialog = win.get_visible_dialog()
        check(isinstance(dialog, dialog_type), f"table button {when}: opens {dialog}")
        if dialog is not None:
            dialog.close()
        yield

    create = _("Create Table"), TableDialog
    options = _("Table Options"), TableOptionsDialog
    grid.select_range(Range.parse("AN61"))
    yield from expect(*create, "without a table")
    table_range = Range.parse("AN60:AO62")
    win.document.execute(table_ops.create_table(win.workbook, ctx.sheet, table_range)[0])
    yield from expect(*options, "after creating a table around the cell")
    grid.select_range(Range.parse("AN65"))
    yield from expect(*create, "below the table")
    grid.select_range(Range.parse("AO62"))
    yield from expect(*options, "in the table's last cell")
    win.activate_action("win.collapse-data-buttons", None)
    yield from frames(3)
    win.toolbar.data_group.summary.popup()
    yield from frames(20)
    yield from shot(win.toolbar.data_group.popover, "28o-data-menu-in-table")
    win.toolbar.data_group.popover.popdown()
    win.activate_action("win.collapse-data-buttons", None)
    undo(win, 1)
    yield from expect(*create, "after undoing the table")


def rules_menu(ctx):
    win, group = ctx.win, ctx.win.toolbar.rules_group
    yield from _section_menu(win, group)
    before, separator, protection = direct_children(group.content)
    check(
        isinstance(separator, Gtk.Separator)
        and "linked" in protection.get_css_classes()
        and [b.get_action_name() for b in find_buttons_in(before)][-1] == "win.scenarios"
        and [b.get_action_name() for b in find_buttons_in(protection)]
        == ["win.unlock-cells", "win.lock-cells", "win.protect-sheet"],
        "rules section: protection is a group of its own at the end",
    )
    check(not separator.get_visible(), "rules section: separator only in the menu")
    button = next(
        b for b in find_buttons_in(group.content) if b.get_action_name() == "win.circle-invalid"
    )
    win.activate_action("win.collapse-rules-buttons", None)
    button.emit("clicked")
    yield from frames(3)
    group.summary.popup()
    yield from frames(20)
    check(
        win.grid().circle_invalid and _has_checkmark(button),
        "rules menu: Circle Invalid Data switched on, with a checkmark",
    )
    check(separator.get_mapped(), "rules menu: separator before the protection")
    yield from shot(group.popover, "28p-rules-menu-circle")
    button.emit("clicked")
    yield
    check(
        not win.grid().circle_invalid and not button.get_active(),
        "rules menu: Circle Invalid Data switched off again",
    )
    win.activate_action("win.collapse-rules-buttons", None)


def insert_menu(ctx):
    yield from _section_menu(ctx.win, ctx.win.toolbar.insert_group)


def _has_checkmark(button):
    image = button.check_image
    right = button.get_child().get_width()
    bounds = image.compute_bounds(button.get_child())[1]
    at_end = bounds.get_x() + bounds.get_width() == right
    return image.get_mapped() and image.get_opacity() == 1 and at_end


def _section_menu(win, group):
    _expand_sections(win)
    section = group.props.section
    buttons = [b for b in find_buttons_in(group.content) if b.get_visible()]

    def texts(button):
        labels = (w for w in direct_children(button.get_child()) if isinstance(w, Gtk.Label))
        return [w.get_label() for w in labels if w.get_mapped() and w.get_label()]

    yield
    tooltips = [b.get_tooltip_text() for b in buttons]
    check(
        all(tooltips) and not any(texts(b) for b in buttons),
        f"expanded {section} section: icons with tooltips",
    )
    check_eq(
        [
            b.get_action_name()
            for b in buttons
            if b.get_accessible_role() != Gtk.AccessibleRole.BUTTON
        ],
        {
            "data": ["win.pivot-table", "win.filter"],
            "rules": [
                "win.conditional",
                "win.circle-invalid",
                "win.scenarios",
                "win.protect-sheet",
            ],
        }.get(section, []),
        f"{section} section: only actions with a state are toggles for screen readers",
    )
    yield from shot(group.content, f"28k-{section}-icons")
    win.activate_action(f"win.collapse-{section}-buttons", None)
    yield from frames(3)
    adjustment = group.get_ancestor(Gtk.ScrolledWindow).get_hadjustment()
    adjustment.set_value(group.compute_bounds(group.get_parent())[1].get_x())
    yield from frames(3)
    group.summary.popup()
    yield from until(buttons[0].get_mapped, 20)
    check_eq(
        [f"{t[0]} ({t[1]})" if len(t) > 1 else t[0] for t in map(texts, buttons)],
        tooltips,
        f"{section} menu: the tooltips as texts",
    )
    check(
        group.popover.has_css_class("menu") and not any(b.get_tooltip_text() for b in buttons),
        f"{section} menu: looks like a menu, no tooltips",
    )
    yield from frames(20)  # button transitions
    tops = [b.compute_bounds(group.content)[1].get_y() for b in buttons]
    steps = [b - a for a, b in zip(tops, tops[1:], strict=False)]
    check(
        set(steps) <= {32, 45},  # 45: with a separator
        f"{section} menu: entries as high as menu items ({steps})",
    )
    buttons[1].set_state_flags(Gtk.StateFlags.PRELIGHT, False)
    yield from frames(20)
    yield from shot(group.popover, f"28j-{section}-menu")
    buttons[1].unset_state_flags(Gtk.StateFlags.PRELIGHT)
    buttons[-1].emit("clicked")
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and not group.popover.get_visible(),
        f"{section} menu: an entry runs its action and closes the menu",
    )
    if dialog is not None:
        dialog.close()
    yield
    check(not buttons[-1].get_active(), f"{section} menu: an entry without state is not pressed")
    toggle = next((b for b in buttons if b.get_action_name() == "win.filter"), None)
    if toggle is not None:
        toggle.emit("clicked")
        yield
        check(
            toggle.get_active() and win.grid().sheet.autofilter is not None,
            f"{section} menu: the filter entry is pressed while there is a filter",
        )
        group.summary.popup()
        yield from frames(20)
        check_eq(
            [b.get_action_name() for b in buttons if _has_checkmark(b)],
            ["win.filter"],
            f"{section} menu: checkmark on the enabled entry only",
        )
        ends = []
        for button in (b for b in buttons if b.props.shortcut):
            label = button.check_image.get_prev_sibling()
            bounds = label.compute_bounds(group.content)[1]
            ends.append(bounds.get_x() + bounds.get_width())
        check(ends[0] == ends[1], f"{section} menu: shortcuts aligned ({ends})")
        yield from shot(group.popover, f"28j-{section}-menu-filter")
        toggle.emit("clicked")
        yield
        check(not toggle.get_active(), f"{section} menu: the filter entry is released again")
    win.activate_action(f"win.collapse-{section}-buttons", None)
    yield from frames(20)
    if toggle is not None:
        win.activate_action("win.filter", None)
        yield
        check(
            toggle.get_active() and not toggle.check_image.get_visible(),
            f"{section} expanded: pressed button without a checkmark",
        )
        win.activate_action("win.filter", None)
        yield
    check_eq(
        [b.get_tooltip_text() for b in buttons], tooltips, f"{section} expanded: tooltips back"
    )


def collapsed_at_start(ctx):
    """A section collapsed when the window opens: flat buttons flat in its popover."""
    from exqui.ui.window.window import app_settings

    settings = app_settings()
    if settings is None:
        return
    for section in ("font", "data", "rules", "insert"):
        settings.reset(f"collapse-{section}-buttons")
    win = ctx.app.new_window()
    win.present()
    yield
    check_eq(
        [g.props.section for g in win.toolbar.sections() if g.props.collapsed],
        ["font", "data", "rules", "insert"],
        "font, data, rules and insert sections collapsed by default",
    )
    size = win.toolbar.font_group.overview.get_first_child().get_next_sibling()
    win.set_default_size(360, 294)  # overflowing: sections get their minimum width
    yield
    yield
    check(
        size.get_mapped() and not size.get_layout().is_ellipsized(),
        "collapsed font size not cut off in an overflowing toolbar",
    )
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
    win.close()
