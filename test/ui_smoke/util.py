"""Checks, waiting, input simulation and widget lookups shared by the steps."""

import os
import traceback

from exqui.core.editing.commands import SetCells
from exqui.core.model.address import Range, parse_cell
from exqui.core.model.sheet import DEFAULT_STYLE
from gi.repository import Gdk, Gio, Graphene, Gtk

failures = []  # messages of failed checks
OUTDIR = "."  # screenshots go here (set by runner.run)


def check(cond, message):
    print(("ok   " if cond else "FAIL ") + message)
    if not cond:
        failures.append(message)


def check_eq(actual, expected, message):
    """check(actual == expected); a failure shows both values."""
    ok = actual == expected
    check(ok, message if ok else f"{message} (expected {expected!r}, got {actual!r})")


def put(wb, sheet, cells):
    """Set cells of `sheet` ({"A1": "text"}, canonical) via one undoable command."""
    wb.execute(SetCells(sheet, {parse_cell(k): (v, DEFAULT_STYLE) for k, v in cells.items()}))


def frames(n):
    """Wait for `n` steps (yield from); each continues after the next painted frame."""
    for _ in range(n):
        yield


def until(condition, max_frames):
    """Wait (yield from) until `condition()` holds, for at most `max_frames` steps."""
    for _ in range(max_frames):
        yield
        if condition():
            return


def undo(win, n=1):
    """Undo the last `n` steps through the window's action."""
    for _ in range(n):
        win.activate_action("win.undo", None)


def undo_mark(win):
    """The position in the undo history, for undo_to()."""
    return len(win.workbook.history._undo)


def undo_to(win, mark):
    """Undo everything done since undo_mark() returned `mark`."""
    while len(win.workbook.history._undo) > mark:
        win.activate_action("win.undo", None)


def record_exception(kind, value, tb):
    """Count exceptions PyGObject only prints (signal handlers, vfuncs) as failures."""
    traceback.print_exception(kind, value, tb)
    check(False, f"uncaught {kind.__name__}: {value}")


def shot(widget, name, max_frames: int = 30):
    """Save a screenshot (yield from); waits up to `max_frames` steps for rendered content."""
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
    """Buttons and drop-downs in `widget`, appended to `out`."""
    if isinstance(widget, (Gtk.Button, Gtk.DropDown)):
        out.append(widget)
    child = widget.get_first_child()
    while child is not None:
        find_buttons(child, out)
        child = child.get_next_sibling()
    return out


def context_menu_parts(grid):
    """State-section labels, {submenu label: entry labels}."""
    section = grid.state_section
    main = [
        section.get_item_attribute_value(i, "label", None).get_string()
        for i in range(section.get_n_items())
    ]
    subs = {}
    for i in range(section.get_n_items()):
        sub = section.get_item_link(i, Gio.MENU_LINK_SUBMENU)
        if sub is not None:
            subs[main[i]] = [
                sub.get_item_attribute_value(j, "label", None).get_string()
                for j in range(sub.get_n_items())
            ]
    return main, subs


def context_labels(grid):
    """State-section labels incl. submenu entries, rebuilt first."""
    grid._rebuild_context_menu()
    main, subs = context_menu_parts(grid)
    return main + [label for entries in subs.values() for label in entries]


def type_text(grid, text):
    """Type into the active cell like a user, then Enter."""
    grid._on_key_pressed(None, Gdk.unicode_to_keyval(ord(text[0])), 0, 0)
    grid.editor.set_text(text)
    key(grid, Gdk.KEY_Return)
