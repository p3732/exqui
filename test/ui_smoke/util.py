# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Checks, waiting, input simulation and widget lookups for the steps."""

import os
import traceback

from exqui.core.base.address import Range, parse_cell
from exqui.core.editing.commands import SetCells
from exqui.core.model.sheet import DEFAULT_STYLE
from gi.repository import Gdk, Gio, Graphene, Gtk

failures = []
OUTDIR = "."  # for screenshots


def check(cond, message):
    print(("ok   " if cond else "FAIL ") + message)
    if not cond:
        failures.append(message)


def check_eq(actual, expected, message):
    """check(actual == expected), showing both values on failure."""
    ok = actual == expected
    check(ok, message if ok else f"{message} (expected {expected!r}, got {actual!r})")


def put(doc, sheet, cells):
    """Set canonical cells ({"A1": "text"}) via one undoable command."""
    doc.execute(SetCells(sheet, {parse_cell(k): (v, DEFAULT_STYLE) for k, v in cells.items()}))


def frames(n):
    """Wait `n` painted frames (yield from)."""
    for _ in range(n):
        yield


def until(condition, max_frames):
    """Wait (yield from) until `condition()`, at most `max_frames` frames."""
    for _ in range(max_frames):
        yield
        if condition():
            return


def undo(win, n=1):
    """Undo `n` times via the window action."""
    for _ in range(n):
        win.activate_action("win.undo", None)


def undo_mark(win):
    """Undo history position, for undo_to()."""
    win.document.preview.confirm()
    return len(win.document.history._undo)


def undo_to(win, mark):
    """Undo everything since undo_mark()."""
    win.document.preview.confirm()
    while len(win.document.history._undo) > mark:
        win.activate_action("win.undo", None)


def record_exception(kind, value, tb):
    """Count exceptions PyGObject only prints (signal handlers, vfuncs) as failures."""
    traceback.print_exception(kind, value, tb)
    check(False, f"uncaught {kind.__name__}: {value}")


def shot(widget, name, max_frames: int = 30):
    """Save a screenshot (yield from); waits up to `max_frames` frames for content."""
    for _ in range(max_frames):
        w, h = widget.get_width(), widget.get_height()
        paintable = Gtk.WidgetPaintable.new(widget)
        snap = Gtk.Snapshot.new()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            break
        yield
    else:
        print(f"     screenshot {name}: not rendered")
        return
    texture = (
        widget.get_native().get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
    )
    path = os.path.join(OUTDIR, name + ".png")
    texture.save_to_png(path)
    print("     screenshot", path)


def first_value_check(filter_popover):
    """Check button of the first value in the list of a filter popover."""
    return filter_popover.values_list.get_first_child().get_first_child()


def choose_condition(filter_popover, operator, percent=False):
    """Choose a condition ("": by values) on the page of a filter popover."""
    filter_popover.condition_button.emit("clicked")
    for row in filter_popover.conditions():
        if (row.operator, row.percent) == (operator, percent):
            row.activate()


class FakeGesture:
    def __init__(self, x=0, y=0, state=0):
        self.x, self.y, self.state = x, y, state

    def get_current_event_state(self):
        return self.state

    def get_start_point(self):
        return True, self.x, self.y


def center(grid, name):
    x, y, w, h = grid.range_rect(Range.parse(name))
    return x + w / 2, y + h / 2


def click(grid, name, n=1, state=0):
    x, y = center(grid, name)
    grid._on_pressed(FakeGesture(x, y, state), n, x, y)


def drag(grid, start_xy, end_xy):
    sx, sy = start_xy
    g = FakeGesture(sx, sy)
    grid._on_pressed(g, 1, sx, sy)
    grid._on_drag_update(g, end_xy[0] - sx, end_xy[1] - sy)
    grid._on_drag_end(g, end_xy[0] - sx, end_xy[1] - sy)


def iter_children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from iter_children(child)
        child = child.get_next_sibling()


def direct_children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def iter_controllers(widget):
    model = widget.observe_controllers()
    for i in range(model.get_n_items()):
        yield model.get_item(i)


def key(grid, keyval, state=0):
    if grid.editing:
        return grid._on_editor_key(None, keyval, 0, state)
    return grid._on_key_pressed(None, keyval, 0, state)


def find_buttons_in(widget, out=None):
    out = [] if out is None else out
    if isinstance(widget, Gtk.Button):
        out.append(widget)
    child = widget.get_first_child()
    while child is not None:
        find_buttons_in(child, out)
        child = child.get_next_sibling()
    return out


def find_buttons(widget, out):
    """Append buttons and drop-downs to `out`."""
    if isinstance(widget, (Gtk.Button, Gtk.DropDown)):
        out.append(widget)
    child = widget.get_first_child()
    while child is not None:
        find_buttons(child, out)
        child = child.get_next_sibling()
    return out


def menu_groups(menu):
    """Labels of a menu model per section, a submenu as (label, its groups)."""
    groups, entries = [], []
    for i in range(menu.get_n_items()):
        section = menu.get_item_link(i, Gio.MENU_LINK_SECTION)
        if section is not None:
            groups += menu_groups(section)
            continue
        label = menu.get_item_attribute_value(i, "label", None).get_string()
        submenu = menu.get_item_link(i, Gio.MENU_LINK_SUBMENU)
        entries.append(label if submenu is None else (label, menu_groups(submenu)))
    return groups + ([entries] if entries else [])


def context_labels(grid):
    """All labels of the context menu for the selection, incl. submenus."""

    def labels(groups):
        for entry in (entry for group in groups for entry in group):
            if isinstance(entry, tuple):
                yield entry[0]
                yield from labels(entry[1])
            else:
                yield entry

    return list(labels(menu_groups(grid.selection_menu())))


def type_text(grid, text):
    """Type into the active cell like a user, then Enter."""
    grid._on_key_pressed(None, Gdk.unicode_to_keyval(ord(text[0])), 0, 0)
    grid.editor.set_text(text)
    key(grid, Gdk.KEY_Return)
