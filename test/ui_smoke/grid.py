# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: grid scrolling, mouse, keyboard jumps, context menus, fill handle."""

from dataclasses import replace

from exqui.core.base.address import Axis, Range, parse_cell
from exqui.core.editing.commands import SetCells
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.text.formatting import cell_type_format
from exqui.ui.grid.render import _Pane, _uncovered
from exqui.ui.paint.cells import place_cell_text
from gi.repository import Gdk, Gio, GLib, Gtk

from .util import (
    FakeGesture,
    center,
    check,
    check_eq,
    click,
    drag,
    frames,
    key,
    menu_groups,
    put,
    shot,
    type_text,
    undo,
    undo_mark,
    undo_to,
)


def scrolling(ctx):
    """Scrolling far, a column resize command; structural operations commit an edit."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.select_range(Range.parse("Z500"))
    yield
    check(grid._vadj.get_value() > 10000, "scrolled to Z500")
    y = grid.row_y(499)
    check(y >= 26 and y + sheet.rows.size(499) <= grid.get_height(), "row 500 fully visible")
    x = grid.col_x(25)
    check(x >= grid._rhw and x + sheet.cols.size(25) <= grid.get_width(), "column Z fully visible")
    yield from shot(win, "02-scrolled")
    grid.select_range(Range.parse("A1"))
    yield
    from exqui.core.editing.commands import SetSizes

    win.document.execute(SetSizes(sheet, "col", {0: 160}))
    grid.selection.set(1, 0)
    grid.start_edit()
    yield
    yield from shot(win, "03-editing")
    grid.cancel_edit()

    from exqui.core.base.address import Axis

    grid.selection.set(900, 0)
    grid.start_edit()
    grid.editor.set_text("pending")
    grid.insert_lines(Axis.ROW, False)
    check(
        not grid.editing and sheet.raw(901, 0) == "pending",
        "inserting rows commits the running edit",
    )
    win.document.undo()
    win.document.undo()
    check(sheet.raw(900, 0) == "" and sheet.raw(901, 0) == "", "edit and insert undone")
    grid.select_range(Range.parse("A2"))


def mouse(ctx):
    """Hit testing; clicks, fill handle and column border drags, reference picking."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.select_range(Range.parse("A2"))
    yield
    x, y, w, h = grid.range_rect(Range.parse("A2"))
    check_eq(grid.hit(x + w, y + h)[0], "fill", "fill handle hit test")
    check_eq(grid.hit(grid.col_x(1), 10)[0], "col-border", "column border hit test")
    check_eq(grid.hit(x + 5, y + 5), ("cell", 1, 0), "cell hit test")
    yield

    # click, shift-click, double-click editing
    click(grid, "B3")
    check_eq(grid.selection.active, (2, 1), "click selects cell")
    click(grid, "C4", state=Gdk.ModifierType.SHIFT_MASK)
    check_eq(grid.selection.range, Range.parse("B3:C4"), "shift-click extends")
    click(grid, "C4", n=2)
    check(grid.editing and grid.editor.get_text() == "7", "double-click edits")
    key(grid, Gdk.KEY_Escape)

    # fill handle: clear, select D2, drag down to D4
    grid.select_range(Range.parse("A2:A2"))
    click(grid, "F1")
    type_text(grid, "1")
    type_text(grid, "2")
    grid.select_range(Range.parse("F1:F2"))
    yield
    hx, hy = grid._fill_handle_pos()
    drag(grid, (hx, hy), center(grid, "F5"))
    check_eq(
        [sheet.value(r, 5) for r in range(5)], [1, 2, 3, 4, 5], "fill handle drag continues series"
    )

    # column resize drag (A|B border)
    bx = grid.col_x(1)
    before = sheet.cols.size(0)
    drag(grid, (bx, 10), (bx + 40, 10))
    check_eq(sheet.cols.size(0), before + 40, "column resize by drag")
    undo(win)
    check_eq(sheet.cols.size(0), before, "undo column resize")

    # reference picking while typing a formula
    click(grid, "G1")
    grid._on_key_pressed(None, Gdk.KEY_equal, 0, 0)
    grid.editor.set_text("=SUM(")
    grid.editor.set_position(-1)
    x1, y1 = center(grid, "F1")
    g = FakeGesture(x1, y1)
    grid._on_pressed(g, 1, x1, y1)
    x2, y2 = center(grid, "F5")
    grid._on_drag_update(g, x2 - x1, y2 - y1)
    grid._on_drag_end(g, x2 - x1, y2 - y1)
    check_eq(grid.editor.get_text(), "=SUM(F1:F5", "reference picking")
    grid.editor.set_text(grid.editor.get_text() + ")")
    key(grid, Gdk.KEY_Return)
    check_eq(sheet.value(0, 6), 15, "picked formula evaluates")


def ctrl_arrows(ctx):
    """Jump to data edges."""
    doc, grid, sheet = ctx.doc, ctx.grid, ctx.sheet
    put(doc, sheet, {"A6": "next block"})
    grid.selection.set(0, 0)
    key(grid, Gdk.KEY_Down, Gdk.ModifierType.CONTROL_MASK)
    check_eq(grid.selection.active, (3, 0), "ctrl+down to end of block")
    key(grid, Gdk.KEY_Down, Gdk.ModifierType.CONTROL_MASK)
    check_eq(grid.selection.active, (5, 0), "ctrl+down to next block")


def excel_shortcuts(ctx):
    """Excel selection, border and cell type shortcuts; Ctrl+Shift+<key> by key position."""
    app, win, grid, sheet = ctx.app, ctx.win, ctx.grid, ctx.sheet
    bound = {
        (sc.get_trigger().to_string(), sc.get_action().to_string())
        for c in grid.observe_controllers()
        if isinstance(c, Gtk.ShortcutController)
        for sc in c
    }
    triggers = {(t, a) for full, a in bound for t in full.split("|")}
    for trigger, action in (
        ("<Control>space", "action(win.select-cols)"),
        ("<Shift>space", "action(win.select-rows)"),
    ):
        trigger = Gtk.ShortcutTrigger.parse_string(trigger).to_string()  # GTK's spelling
        check((trigger, action) in triggers, f"{trigger} → {action}")
    check(app.lookup_action("next-window") is not None, "app.next-window exists")

    grid.select_range(Range.parse("B2:C3"))
    key(grid, Gdk.KEY_space, Gdk.ModifierType.SHIFT_MASK)
    check(not grid.editing, "Shift+Space does not start editing")
    win.activate_action("win.select-rows", None)
    check_eq(
        (grid.selection.mode, grid.selection.range.top, grid.selection.range.bottom),
        ("rows", 1, 2),
        "rows of the selection",
    )
    check_eq(grid.selection.active, (1, 1), "active cell kept (rows)")
    grid.select_range(Range.parse("B2:C3"))
    win.activate_action("win.select-cols", None)
    check_eq(
        (grid.selection.mode, grid.selection.range.left, grid.selection.range.right),
        ("cols", 1, 2),
        "columns of the selection",
    )

    def ctrl_shift(base):
        """Ctrl+Shift on the key typing `base`; passes a foreign shifted keyval (US "!",
        Neo "°"): only the key position counts."""
        ok, keys = grid.get_display().map_keyval(base)
        codes = [k.keycode for k in keys if k.level == 0] if ok else []
        check(bool(codes), f"keycode of {Gdk.keyval_name(base)}")
        if codes:
            state = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
            grid._on_key_pressed(None, Gdk.KEY_degree, codes[0], state)

    grid.select_range(Range.parse("B3"))
    ctrl_shift(Gdk.KEY_8)
    check_eq(grid.selection.range, Range.parse("A1:D5"), "Ctrl+Shift+8: data region")
    check_eq(grid.selection.active, (2, 1), "active cell kept (region)")

    mark = undo_mark(win)
    grid.select_range(Range.parse("B2:B3"))
    ctrl_shift(Gdk.KEY_5)
    check_eq(
        sheet.style(2, 1).number_format,
        cell_type_format("percent", win.locale),
        "Ctrl+Shift+5: percent",
    )
    ctrl_shift(Gdk.KEY_7)
    check(sheet.style(1, 1).border_top is not None, "Ctrl+Shift+7: outside border")
    ctrl_shift(Gdk.KEY_minus)
    check(sheet.style(1, 1).border_top is None, "Ctrl+Shift+minus: borders removed")
    undo_to(win, mark)


def selection_size(ctx):
    """Selecting by keyboard or mouse shows the size in the name box, anything else the cell."""
    win, grid = ctx.win, ctx.grid
    shift = Gdk.ModifierType.SHIFT_MASK

    def shown():
        return win.formula_bar.name_box.get_text()

    def size():
        rng = grid.selection.range
        return _("{rows}R × {cols}C").format(rows=rng.rows, cols=rng.cols)

    click(grid, "B2")
    check_eq(shown(), "B2", "a clicked cell")
    key(grid, Gdk.KEY_Down, shift)
    key(grid, Gdk.KEY_Down, shift)
    key(grid, Gdk.KEY_Right, shift)
    check_eq(shown(), _("{rows}R × {cols}C").format(rows=3, cols=2), "Shift+arrows: size")
    yield
    yield from shot(win, "02b-selection-size")
    key(grid, Gdk.KEY_Tab)
    check_eq(shown(), "C2", "moving inside the selection: cell")
    key(grid, Gdk.KEY_Right)
    check_eq(shown(), "D2", "moving on: cell")
    for keyval, state in (
        (Gdk.KEY_Page_Down, shift),
        (Gdk.KEY_Home, shift),
        (Gdk.KEY_End, shift | Gdk.ModifierType.CONTROL_MASK),
    ):
        click(grid, "D3")
        key(grid, keyval, state)
        check(not grid.selection.range.is_cell and shown() == size(), f"{shown()}: {keyval}")
    for action in ("select-rows", "select-cols", "select-all", "select-region"):
        click(grid, "B2")
        win.activate_action(f"win.{action}", None)
        check(not grid.selection.range.is_cell and shown() == size(), f"{shown()}: {action}")
    drag(grid, center(grid, "B2"), center(grid, "C4"))
    check_eq(shown(), size(), "dragging: size")
    grid.select_range(Range.parse("A1"))
    yield


def multi_selection(ctx):
    """Ctrl+click/drag adds ranges; formatting, clearing, statistics act on all; one-range
    actions refused."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    from exqui.ui.grid.geometry import HEADER_HEIGHT

    ctrl = Gdk.ModifierType.CONTROL_MASK
    mark = undo_mark(win)
    click(grid, "B2")
    click(grid, "C3", state=ctrl)
    g = FakeGesture(*center(grid, "C3"), ctrl)
    end = center(grid, "C4")
    grid._on_drag_update(g, end[0] - g.x, end[1] - g.y)
    grid._on_drag_end(g, end[0] - g.x, end[1] - g.y)
    check_eq(
        grid.selection.ranges,
        [Range.parse("B2"), Range.parse("C3:C4")],
        "Ctrl+click and drag add a range",
    )
    check_eq(grid.selection.active, (2, 2), "the added range holds the active cell")
    click(grid, "C4", state=ctrl)  # inside C3:C4: no overlap, C3 and C4 join again
    click(grid, "B3", state=ctrl)  # beside B2: they join
    check_eq(
        grid.selection.ranges,
        [Range.parse("C3:C4"), Range.parse("B2:B3")],
        "selected ranges never overlap and join into rectangles",
    )
    # touching ranges outlined as one area
    check_eq(_uncovered(0, 9, [(5, 12), (2, 3)]), [(0, 1), (4, 4)], "outline gaps between ranges")
    grid.select_range(Range.parse("A1:B2"))
    grid.selection.add(1, 1)
    grid.selection.extend(2, 2)
    grid._selection_changed(scroll=False)
    yield
    yield from shot(grid, "multi-selection-touching")
    click(grid, "B2")  # again B2 and C3:C4
    click(grid, "C3", state=ctrl)
    click(grid, "C4", state=Gdk.ModifierType.SHIFT_MASK)
    check_eq(grid._fill_handle_pos(), (None, None), "no fill handle on a multiple selection")
    stats = grid.selection_stats()
    check(stats is not None and stats.count == "3", f"statistics count all ranges ({stats})")
    yield
    yield from shot(grid, "multi-selection")

    win.activate_action("win.bold", None)
    bold = [sheet.style(r, c).bold for r, c in ((1, 1), (2, 2), (3, 2), (2, 1))]
    check_eq(bold, [True, True, True, False], "bold applies to every range")
    win.activate_action("win.clear", None)
    check(
        sheet.raw(1, 1) == sheet.raw(2, 2) == "" and sheet.raw(1, 2) != "",
        "clearing empties every range",
    )

    clipboard = grid.clipboard_state
    toasts = []
    orig_toast = win.toast
    win.toast = lambda msg: toasts.append(msg)
    try:
        for action in ("copy", "toggle-merge", "sort-ascending", "insert-rows-above"):
            win.activate_action(f"win.{action}", None)
    finally:
        win.toast = orig_toast
    check_eq(
        toasts,
        [_("This command cannot be used on multiple selections")] * 4,
        "one-range actions are refused",
    )
    check(grid.clipboard_state is clipboard, "nothing was copied")

    # right-click inside an earlier range keeps the selection
    z = grid.zoom
    x, y = center(grid, "B2")
    grid._on_context_menu(None, 1, x * z, y * z)
    check_eq(len(grid.selection.ranges), 2, "right-click in a selected range keeps all ranges")
    grid.context_menu.popdown()

    # Ctrl+click on headers adds whole rows/columns; a plain click starts over
    hx = grid.col_x(4) + 5
    grid._on_pressed(FakeGesture(hx, HEADER_HEIGHT / 2, ctrl), 1, hx, HEADER_HEIGHT / 2)
    check_eq(grid.selection.mode, "cols", "Ctrl+click on a column header adds the column")
    check_eq(len(grid.selection.ranges), 3, "the earlier ranges stay")
    click(grid, "A1")
    check(not grid.selection.is_multiple, "a plain click selects one cell")
    undo_to(win, mark)


def header_context_menu(ctx):
    """Right-click on a highlighted header keeps the selection, on another selects its line."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    from exqui.ui.grid.geometry import HEADER_HEIGHT

    block = Range.parse("B2:C3")
    grid.select_range(block)
    z = grid.zoom
    for name, (hx, hy) in (
        ("column B", (grid.col_x(1) + 5, HEADER_HEIGHT / 2)),
        ("row 3", (5, grid.row_y(2) + 5)),
    ):
        grid._on_context_menu(None, 1, hx * z, hy * z)
        check(
            grid.hit(hx, hy)[0] in ("col", "row")
            and grid.selection.range == block
            and grid.context_menu.get_visible(),
            f"right-click on highlighted {name} header keeps the selection",
        )
        sec = grid.lines_section
        entries = [
            sec.get_item_attribute_value(i, "action", GLib.VariantType.new("s")).get_string()
            for i in range(sec.get_n_items())
        ]
        axis = "cols" if name.startswith("column") else "rows"
        check_eq(
            entries,
            [f"win.hide-{axis}", f"win.delete-{axis}"],
            f"{name} header menu offers hiding and deleting the selection's lines only",
        )
        grid.context_menu.popdown()
    grid._on_context_menu(None, 1, (grid.col_x(1) + 5) * z, HEADER_HEIGHT / 2 * z)
    win.activate_action("win.hide-cols", None)
    check(
        sheet.cols.is_hidden(1) and sheet.cols.is_hidden(2) and grid.selection.range == block,
        "hiding columns from the header menu hides the selection's columns",
    )
    grid.context_menu.popdown()
    undo(win)
    grid._on_context_menu(None, 1, (grid.col_x(4) + 5) * z, HEADER_HEIGHT / 2 * z)
    check(
        grid.selection.mode == "cols" and grid.selection.range.left == 4,
        "right-click on another column header selects that column",
    )
    grid.context_menu.popdown()
    yield


def context_menu_entries(ctx):
    """Which entries the context menu has for a selection."""
    from exqui.core.editing import sheet_ops, table_ops
    from exqui.core.editing.commands import SetNotes, SetValidation
    from exqui.core.features import filters
    from exqui.core.model.filter_state import Criterion
    from exqui.core.model.notes import Note
    from exqui.core.model.validation_rule import ValidationRule

    win, grid, sheet, run = ctx.win, ctx.grid, ctx.sheet, ctx.win.document.execute
    counted = {}  # English label with a number: translated

    def count(one, several, n):
        label = (one if n == 1 else several).format(count=n)
        counted[label] = ngettext(one, several, n).format(count=n)
        return label

    def rows(n):
        return count("_Delete Row", "_Delete {count} Rows", n)

    def cols(n):
        return count("D_elete Column", "D_elete {count} Columns", n)

    def hide_rows(n):
        return count("_Hide Row", "_Hide Rows", n)

    def hide_cols(n):
        return count("_Hide Column", "_Hide Columns", n)

    clipboard = ["Cut", "Copy", "Paste", "Clear Contents"]
    insert_rows = ["Insert Rows Above", "Insert Rows Below"]
    insert_cols = ["Insert Columns Left", "Insert Columns Right"]
    note, protect = "Add N_ote…", "_Protect Cells"

    def lines(n_rows, n_cols):
        return "Row_s and Columns", [insert_rows + insert_cols, [rows(n_rows), cols(n_cols)]]

    def sort(toggle="Add _Filter"):
        entries = ["Sort _A–Z", "Sort _Z–A", "_Custom Sort…", toggle]
        return "Sort and _Filter", [entries]

    def checkmarks(menu):
        """Labels of entries that GTK shows with a checkmark: those of stateful actions."""
        for i in range(menu.get_n_items()):
            for link in (Gio.MENU_LINK_SECTION, Gio.MENU_LINK_SUBMENU):
                if menu.get_item_link(i, link) is not None:
                    yield from checkmarks(menu.get_item_link(i, link))
            action = menu.get_item_attribute_value(i, "action", None)
            if action is not None:
                name = action.get_string().removeprefix("win.")
                if win.lookup_action(name).get_state() is not None:
                    yield menu.get_item_attribute_value(i, "label", None).get_string()

    def text(label):
        return counted.get(label) or _(label)

    def translated(groups):
        return [
            [(text(e[0]), translated(e[1])) if isinstance(e, tuple) else text(e) for e in group]
            for group in groups
        ]

    def same_keys(groups):
        """Access keys used twice in a menu or one of its submenus."""
        entries = [e for group in groups for e in group]
        labels = [e[0] if isinstance(e, tuple) else e for e in entries]
        keys = [label[label.index("_") + 1].upper() for label in labels if "_" in label]
        twice = [key for key in keys if keys.count(key) > 1]
        return twice + [k for e in entries if isinstance(e, tuple) for k in same_keys(e[1])]

    def is_translated(groups):
        """Whether no text is left in English (else translated and English keys are mixed)."""
        entries = [e if isinstance(e, tuple) else (e, []) for group in groups for e in group]
        return all(text(label) != label and is_translated(sub) for label, sub in entries)

    def check_keys(title, groups):
        languages = [groups, translated(groups)] if is_translated(groups) else [groups]
        check_eq([k for x in languages for k in same_keys(x)], [], f"access keys: {title}")

    together = set()  # entries of single cells and ranges, which can have all of them

    def expect(title, select, *groups, kind="cell"):
        if isinstance(select, str):
            grid.select_range(Range.parse(select))
        else:
            select()
        expected = [clipboard, *groups]
        menu = grid.selection_menu(kind)
        check_eq(menu_groups(menu), translated(expected), f"context menu: {title}")
        check_eq(list(checkmarks(menu)), [], f"no checkmarks: {title}")
        check_keys(title, expected)
        labels = [e[0] if isinstance(e, tuple) else e for group in groups for e in group]
        if "Row_s and Columns" in labels:
            together.update(labels)

    all_buttons = insert_rows + insert_cols
    select = grid.selection
    expect("one cell", "J9", all_buttons, [rows(1), cols(1)], [protect], [note])
    table = "Create _Table…"
    merge = "_Merge Cells"
    expect("range", "B2:D5", [table, merge, protect], [lines(4, 3), sort()])
    expect("range in one row: no sorting", "B2:D2", [merge, protect], [lines(1, 3)])
    expect("range in one column", "B2:B5", [merge, protect], [lines(4, 1), sort()])
    expect(
        "whole row",
        lambda: select.select_rows(2),
        insert_rows,
        [hide_rows(1), rows(1)],
        [protect],
    )
    expect(
        "whole rows: no sorting",
        lambda: select.select_rows(2, 3),
        insert_rows,
        [hide_rows(2), rows(2)],
        [protect],
    )
    expect(
        "whole column",
        lambda: select.select_cols(1),
        insert_cols,
        [hide_cols(1), cols(1)],
        [protect],
        [sort()],
    )
    expect(
        "column header of a range",
        "B2:C3",
        insert_cols,
        [hide_cols(2), cols(2)],
        [protect],
        [sort()],
        kind="col",
    )
    expect(
        "row header of a range",
        "B2:C3",
        insert_rows,
        [hide_rows(2), rows(2)],
        [protect],
        kind="row",
    )
    expect("everything", select.select_all, [protect], [sort()])
    expect("everything, row header", select.select_all, [protect], kind="row")
    run(sheet_ops.hide_lines(sheet, Axis.ROW, Range.parse("A7"), True))
    show_rows = "_Show Hidden Rows"
    expect(
        "rows around a hidden one",
        lambda: select.select_rows(5, 7),
        insert_rows,
        [show_rows, hide_rows(3), rows(3)],
        [protect],
    )
    expect("all rows, one hidden", select.select_all, [show_rows], [protect], kind="row")
    undo(win)

    # what a cell has is in the menu itself, rows and columns move to a submenu
    run(sheet_ops.set_link(sheet, 6, 0, "https://www.gnome.org", "GNOME"))
    put(win.document, sheet, {"A8": '=HYPERLINK("https://www.gnome.org","x")'})
    run(SetNotes(sheet, {(8, 0): Note("a note", "me")}))
    run(SetValidation(sheet, [ValidationRule((Range.parse("A10"),), "list", values=("a", "b"))]))
    link_entries = ["Open Li_nk", "Edit _Link…", "Remove Lin_k"]
    expect("link", "A7", link_entries, [protect], [lines(1, 1), note])
    expect("HYPERLINK()", "A8", link_entries[:1], [protect], [lines(1, 1), note])
    note_entries = ["Edit N_ote…", "Sho_w Note", "Delete Not_e"]
    expect("note", "A9", note_entries, [protect], [lines(1, 1)])
    expect("list", "A10", ["_Choose from List…"], [protect], [lines(1, 1), note])
    run(SetNotes(sheet, {(6, 0): Note("a note", "me")}))
    both = link_entries + note_entries
    expect("link and note", "A7", both, [protect], [lines(1, 1)])
    undo(win)

    # several cells: links and notes can only be removed, those of all cells
    run(sheet_ops.set_link(sheet, 7, 1, "https://www.gnome.org", "GNOME"))
    run(SetNotes(sheet, {(7, 2): Note("1"), (8, 0): Note("2"), (8, 2): Note("3")}))
    remove = count("Remove Lin_k", "Remove {count} Lin_ks", 2)
    delete = count("Delete Not_e", "Delete {count} Not_es", 3)
    expect(
        "links and notes in a range",
        "A7:C9",
        [remove, delete],
        [table, merge, protect],
        [lines(3, 3), sort()],
    )
    mark = undo_mark(win)
    win.activate_action("win.remove-links", None)
    win.activate_action("win.delete-notes", None)
    check(not sheet.links and not sheet.notes, "all links and notes of the range removed")
    check_eq(undo_mark(win), mark + 2, "one undo step each")
    undo(win, 2)

    def cells_with_links():
        select.set(6, 0)
        select.add(7, 1)

    expect("links in several ranges", cells_with_links, [remove, protect])
    undo(win, 2)

    run(sheet_ops.toggle_filter(sheet, Range.parse("A1:D4"), (0, 0))[0])
    area = filters.area_at(sheet, 0, 0)
    run(sheet_ops.set_criterion(sheet, area, 1, Criterion(1, "values", ("3",))))
    filter_entries = ["Cle_ar Filters", "Reappl_y Filters"]
    expect("filtered cell", "A4", filter_entries, [protect], [lines(1, 1), note])
    expect(
        "filtered column",
        lambda: select.select_cols(0),
        insert_cols,
        [hide_cols(1), cols(1)],
        filter_entries,
        [protect],
        [sort("Remove _Filter")],
    )
    expect(
        "filtered rows",
        lambda: select.select_rows(1, 2),
        insert_rows,
        [hide_rows(2), rows(2)],
        [protect],
    )
    expect("cell outside the filter", "J9", all_buttons, [rows(1), cols(1)], [protect], [note])
    run(sheet_ops.delete_lines(sheet, Axis.COL, Range.parse("B1")))
    check(sheet.rows.filtered == {1, 2}, "rows stay filtered after deleting the filter's column")
    expect("rows without their filter", "J9", filter_entries, [protect], [lines(1, 1), note])
    expect(
        "row without its filter",
        lambda: select.select_rows(0),
        insert_rows,
        [hide_rows(1), rows(1)],
        filter_entries,
        [protect],
    )
    win.activate_action("win.clear-filters", None)
    check(not sheet.rows.filtered, "Clear Filters shows them again")
    undo(win, 4)

    run(sheet_ops.toggle_merge(sheet, Range.parse("F12:G13"))[0])
    unmerge = "Un_merge Cells"
    expect("merged cell", "F12", [unmerge, protect], [lines(2, 2), note])
    expect("range with a merge", "F12:H14", [unmerge, protect], [lines(3, 3), sort()])
    run(table_ops.create_table(win.workbook, sheet, Range.parse("A1:D4"))[0])
    options = "_Table Options…"
    expect("cell in a table", "B2", [options], [protect], [lines(1, 1), note])
    expect(
        "range in a table",
        "B2:C3",
        [options],
        [merge, protect],
        [lines(2, 2), sort("Remove _Filter")],
    )

    grid.select_range(Range.parse("F16"))
    win.activate_action("win.lock-cells", None)
    unprotect = "_Unprotect Cells"
    expect("protected cell", "F16", [unprotect], [lines(1, 1), note])
    run(sheet_ops.set_link(sheet, 15, 5, "https://www.gnome.org", "GNOME"))
    expect("protected cell with a link", "F16", link_entries, [unprotect], [lines(1, 1), note])
    undo(win)
    expect(
        "partly protected range",
        "F16:G17",
        [table, merge, unprotect, protect],
        [lines(2, 2), sort()],
    )

    def two_cells():
        select.set(20, 10)
        select.add(22, 12)

    def two_rows():
        select.select_rows(20)
        select.add(23, 0, "rows")

    expect("several ranges", two_cells, [protect])
    expect("several rows", two_rows, [hide_rows(2), protect])
    # except adding what is there already and the entries of several links and notes
    never = {merge, table, note, remove, delete}
    check_keys("a cell with everything", [sorted(together - never)])
    yield


def context_menu(ctx):
    """Opens; insert entries are icon buttons."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    x, y = center(grid, "B2")
    grid._on_context_menu(None, 1, x, y)
    yield
    check(grid.context_menu.get_visible(), "context menu shown")
    yield
    yield from shot(win, "05-context-menu")
    yield from shot(grid.context_menu, "05b-context-menu-popover")

    def descendants(widget):
        child = widget.get_first_child()
        while child is not None:
            yield child
            yield from descendants(child)
            child = child.get_next_sibling()

    insert_buttons = {}
    for w in descendants(grid.context_menu):
        icon = w.get_gicon().to_string() if isinstance(w, Gtk.Image) and w.get_gicon() else ""
        if icon.startswith("exqui-insert-"):  # menu icons are GIcons
            button = w.get_parent()
            while button is not None and type(button).__name__ != "GtkModelButton":
                button = button.get_parent()
            insert_buttons[icon] = button
    theme = Gtk.IconTheme.get_for_display(grid.get_display())
    check(
        len(insert_buttons) == 4
        and all(theme.has_icon(n) for n in insert_buttons)
        and all(b is not None and b.get_mapped() for b in insert_buttons.values()),
        f"insert entries are icon buttons ({sorted(insert_buttons)})",
    )
    button = insert_buttons.get("exqui-insert-rows-above-symbolic")
    check(
        button is not None and button.get_tooltip_text() == _("Insert Rows Above"),
        "insert buttons have the label as tooltip",
    )
    cut = next(w for w in descendants(grid.context_menu) if w.get_tooltip_text() == _("Cut"))
    top, bottom = (b.compute_bounds(grid.context_menu)[1] for b in (cut, button))
    gap = bottom.get_y() - top.get_y() - top.get_height()
    check_eq(gap, 3, "small gap between the rows of icon buttons")
    entries = [w for w in descendants(grid.context_menu) if type(w).__name__ == "GtkModelButton"]
    tops = [w.compute_bounds(grid.context_menu)[1].get_y() for w in entries if w.get_mapped()]
    end = bottom.get_y() + bottom.get_height()
    check_eq(min(y for y in tops if y >= end) - end, 3, "and below them")
    rows_before = sheet.extent()[0]
    if button is not None:
        button.emit("clicked")
    yield
    check(not grid.context_menu.get_visible(), "insert item closes the context menu")
    check_eq(sheet.extent()[0], rows_before + 1, "insert item inserts a row")
    undo(win)

    def icon_buttons():
        """Shown icon buttons by tooltip."""
        buttons = (w for w in descendants(grid.context_menu) if w.get_css_name() == "button")
        return {b.get_tooltip_text(): b for b in buttons if b.get_mapped() and b.get_tooltip_text()}

    grid.select_range(Range.parse("B2:C3"))
    grid._on_context_menu(None, 1, x, y)
    yield from frames(2)
    yield from shot(grid.context_menu, "05c-context-menu-range")
    insert = _("Insert Rows Below")
    check(insert not in icon_buttons(), "a range: rows and columns not in the menu itself")
    grid.context_menu.set_property("visible-submenu", _("Row_s and Columns"))
    yield from frames(2)
    yield from shot(grid.context_menu, "05d-context-menu-lines")
    buttons = icon_buttons()
    check(insert in buttons, f"but icon buttons in the submenu ({list(buttons)})")
    if insert in buttons:
        buttons[insert].emit("clicked")
    yield
    check_eq(sheet.extent()[0], rows_before + 2, "as many rows inserted as selected")
    undo(win)

    # several ranges: only what works on all of them can be used
    grid.select_range(Range.parse("B2"))
    grid.selection.add(2, 2)
    grid._on_context_menu(None, 1, x, y)
    yield from frames(2)
    yield from shot(grid.context_menu, "05e-context-menu-ranges")
    buttons = icon_buttons()
    check_eq(
        {label: button.get_sensitive() for label, button in buttons.items()},
        {_("Cut"): False, _("Copy"): False, _("Paste"): False, _("Clear Contents"): True},
        "several ranges: cut, copy and paste insensitive",
    )
    buttons[_("Clear Contents")].emit("clicked")
    yield
    check(sheet.raw(1, 1) == sheet.raw(2, 2) == "", "Clear Contents empties all ranges")
    undo(win)
    grid.context_menu.popdown()


def fill_counts_up(ctx):
    """Fill handle drag on a single number counts up."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    grid.select_range(Range.parse("P1"))
    type_text(grid, "7")
    grid.select_range(Range.parse("P1"))
    yield
    hx, hy = grid._fill_handle_pos()
    drag(grid, (hx, hy), center(grid, "P4"))
    check_eq([sheet.value(r, 15) for r in range(4)], [7, 8, 9, 10], "single number fill counts up")
    undo(win, 2)


def text_overflow(ctx):
    """Into empty neighbors following alignment (centered: both sides); a filled neighbor stops it."""
    win, grid, sheet = ctx.win, ctx.grid, ctx.sheet
    long_text = "a rather long text that needs several columns"
    right = replace(DEFAULT_STYLE, align="right")
    center = replace(DEFAULT_STYLE, align="center")
    win.document.execute(
        SetCells(
            sheet,
            {
                parse_cell("B8"): (long_text, DEFAULT_STYLE),
                parse_cell("H9"): (long_text, right),
                parse_cell("E10"): (long_text, center),
                parse_cell("F11"): ("x", DEFAULT_STYLE),
                parse_cell("H11"): (long_text, right),
            },
        )
    )
    yield

    def clip(name):
        r, c = parse_cell(name)
        x, y, w, h = grid.cell_rect(r, c)
        placed = place_cell_text(
            grid.create_pango_layout, sheet, r, c, sheet.cell(r, c), x, y, w, h, 30, ctx.loc
        )
        return (x, w), placed.clip

    (x, w), (cx, _cy, cw, _ch) = clip("B8")
    check(cx == x and cw > w, "left-aligned text overflows to the right")
    (x, w), (cx, _cy, cw, _ch) = clip("H9")
    check(cx < x and cx + cw == x + w, "right-aligned text overflows to the left")
    (x, w), (cx, _cy, cw, _ch) = clip("E10")
    check(cx < x and cx + cw > x + w, "centered text overflows to both sides")
    (x, w), (cx, _cy, _cw, _ch) = clip("H11")
    check_eq(cx, grid.col_x(6), "a filled cell on the left stops the overflow")
    r, c = parse_cell("B8")
    x, y, w, h = grid.cell_rect(r, c)
    placed = place_cell_text(
        grid.create_pango_layout,
        sheet,
        r,
        c,
        sheet.cell(r, c),
        x,
        y,
        w,
        h,
        30,
        ctx.loc,
        blocked=parse_cell("D8"),
    )
    _cx, _cy, cw, _ch = placed.clip
    check_eq(x + cw, grid.col_x(3), "the cell being edited stops the overflow")
    yield from shot(grid, "06-text-overflow")

    # cells beyond a pane edge overflow into it too
    pane = _Pane(grid, Range.parse("C8:F11"), None, None, None)
    outside = {(r, c): box for r, c, _cell, box in grid._outside_texts(pane)}
    check_eq(
        sorted(outside),
        [parse_cell("B8"), parse_cell("H9"), parse_cell("H11")],
        "nearest filled cells beyond the pane's edges",
    )
    check_eq(outside[parse_cell("B8")][0], grid.col_x(1), "left source drawn at its column")
    check_eq(outside[parse_cell("H9")][0], grid.col_x(7), "right source drawn at its column")
    grid.select_range(Range.parse("N8"))  # scrolls B8 off to the left
    yield
    check(grid._visible()[2] > 1, "B scrolled out of view")
    yield from shot(grid, "06b-text-overflow-scrolled")
    grid.select_range(Range.parse("A1"))
    undo(win)
