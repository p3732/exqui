# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""The spreadsheet grid: a scrollable widget drawing the visible cells itself.

Mixins: geometry (positions, panes, scrolling, hit testing), render (drawing), editor
(in-cell editing, ref picking), drawings (pictures); commands from core.editing.sheet_ops.
GObject only picks up do_* vfuncs and template callbacks defined on the class itself, so
those stay here and delegate.
"""

from collections.abc import Callable
from typing import ClassVar

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango

from ...core.base.address import MAX_COLS, MAX_ROWS, Axis, Range, cell_name
from ...core.editing import guards, navigation, sheet_ops
from ...core.editing.clipboard import ClipboardState, clip_to_used, copy_block
from ...core.editing.commands import Command, SetSizes
from ...core.editing.document import ChangeSet, Document
from ...core.editing.preview import PREVIEW_TIMEOUT
from ...core.editing.selection import Selection, SelectionMode
from ...core.editing.sorting import SortKey
from ...core.features import (
    conditional_formatting,
    filters,
    linking,
    protection_checks,
    validation,
)
from ...core.model import merges as merge_rules
from ...core.model import positions, tables
from ...core.model.operations import Operation
from ...core.model.sheet import Sheet
from ...core.model.workbook import Workbook
from ...core.text.formatting import format_value
from ...core.text.localization import CANONICAL, NumberLocale
from ..controls.filter_popover import FilterPopover  # noqa: F401  (type used in grid_view.blp)
from ..paint.cells import PAD, required_height, required_width
from ..util.feedback import present_alert
from ..util.lifetime import weak_callback
from .drawings import GridDrawingsMixin
from .editor import GridEditMixin
from .geometry import DROPDOWN, HEADER_HEIGHT, MIN_ROW_HEADER, GridGeometryMixin
from .modes import DragMode, ProtectedCells
from .render import GridRenderMixin, note_markup

MIN_SIZE = 8  # minimal column width / row height when resizing

# Excel's Ctrl+Shift+<key> shortcuts, by the key's unshifted symbol: with Shift the key types
# another character on every layout ("!" on US and German, "°" on Neo), and GTK triggers
# (grid_view.blp) only match that character, so these cannot be declared there.
SHIFTED_SHORTCUTS: dict[int, tuple[str, str | None]] = {
    Gdk.KEY_grave: ("win.cell-type", "automatic"),
    Gdk.KEY_dead_circumflex: (
        "win.cell-type",
        "automatic",
    ),  # same key on German layouts
    Gdk.KEY_1: ("win.cell-type", "number"),
    Gdk.KEY_2: ("win.cell-type", "time"),
    Gdk.KEY_3: ("win.cell-type", "date"),
    Gdk.KEY_4: ("win.cell-type", "currency"),
    Gdk.KEY_5: ("win.cell-type", "percent"),
    Gdk.KEY_6: ("win.cell-type", "scientific"),
    Gdk.KEY_7: ("win.borders", "outside"),
    Gdk.KEY_8: ("win.select-region", None),
    Gdk.KEY_minus: ("win.borders", "none"),
}


type MenuEntries = list[tuple[str, str]]  # label, action


def _fill(menu: Gio.Menu, entries: MenuEntries) -> None:
    """Replace the entries of menu."""
    menu.remove_all()
    for label, action in entries:
        menu.append(label, action)


def _fill_buttons(menu: Gio.Menu, sources: list[Gio.Menu]) -> None:
    """Replace the entries of menu by copies of those in sources."""
    menu.remove_all()
    for source in sources:
        for i in range(source.get_n_items()):
            menu.append_item(Gio.MenuItem.new_from_model(source, i))


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/grid_view.ui")
class GridView(
    GridGeometryMixin,
    GridRenderMixin,
    GridEditMixin,
    GridDrawingsMixin,
    Gtk.Widget,
    Gtk.Scrollable,
):
    __gtype_name__ = "ExquiGridView"

    # what Exqui put on the clipboard, shared by all grids of all windows: always assigned
    # through the class (GridView.clipboard_state = …), never on an instance
    clipboard_state: ClassVar[ClipboardState | None] = None

    __gsignals__ = {
        # active cell, selection or active cell content changed
        "selection-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # the in-cell editor's text changed
        "edit-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # user-facing message
        "message": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # typed input breaks a validation rule (ValidationRule): the host asks the user,
        # then calls validation_response() and, once the alert is gone, validation_closed()
        "validation-failed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # request one zoom level up (1) or down (-1)
        "zoom-step": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        # a link was clicked (its target)
        "link-activated": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # a picture was selected or deselected (see `drawing`)
        "drawing-selected": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    # ------------------------------------------------ Gtk.Scrollable

    def _get_hadj(self):
        return self._hadj

    def _set_hadj(self, adj):
        self._set_adjustment("_hadj", adj)

    def _get_vadj(self):
        return self._vadj

    def _set_vadj(self, adj):
        self._set_adjustment("_vadj", adj)

    hadjustment = GObject.Property(type=Gtk.Adjustment, getter=_get_hadj, setter=_set_hadj)
    vadjustment = GObject.Property(type=Gtk.Adjustment, getter=_get_vadj, setter=_set_vadj)
    hscroll_policy = GObject.Property(
        type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM
    )
    vscroll_policy = GObject.Property(
        type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM
    )

    def _set_adjustment(self, attr: str, adj: Gtk.Adjustment | None) -> None:
        setattr(self, attr, adj)
        getattr(self, f"{attr}_signals").set_target(adj)  # moves "value-changed" to adj
        if adj is not None:
            self._update_extents()

    # ------------------------------------------------------- setup

    editor: Gtk.Text = Gtk.Template.Child()
    context_menu: Gtk.PopoverMenu = Gtk.Template.Child()
    list_popover: Gtk.Popover = Gtk.Template.Child()
    filter_popover = Gtk.Template.Child()
    list_scroll: Gtk.ScrolledWindow = Gtk.Template.Child()
    list_box: Gtk.ListBox = Gtk.Template.Child()
    grid_menu: Gio.Menu = Gtk.Template.Child()
    insert_section: Gio.Menu = Gtk.Template.Child()
    lines_section: Gio.Menu = Gtk.Template.Child()
    cell_section: Gio.Menu = Gtk.Template.Child()
    range_section: Gio.Menu = Gtk.Template.Child()
    general_section: Gio.Menu = Gtk.Template.Child()
    lines_menu: Gio.Menu = Gtk.Template.Child()
    lines_menu_insert: Gio.Menu = Gtk.Template.Child()
    lines_menu_section: Gio.Menu = Gtk.Template.Child()
    sort_menu: Gio.Menu = Gtk.Template.Child()
    ranges_menu: Gio.Menu = Gtk.Template.Child()
    ranges_section: Gio.Menu = Gtk.Template.Child()
    insert_rows_buttons: Gio.Menu = Gtk.Template.Child()
    insert_cols_buttons: Gio.Menu = Gtk.Template.Child()
    drawing_menu: Gio.Menu = Gtk.Template.Child()
    chart_menu: Gio.Menu = Gtk.Template.Child()

    def __init__(self, **kwargs):
        self._hadj = None
        self._vadj = None
        # "value-changed" of whichever adjustments the scrolled window sets (before
        # super().__init__(): it may set them while constructing); groups hold handlers
        # in C, so weakly (ui/util/lifetime.py)
        self._hadj_signals = GObject.SignalGroup.new(Gtk.Adjustment)
        self._vadj_signals = GObject.SignalGroup.new(Gtk.Adjustment)
        for group in (self._hadj_signals, self._vadj_signals):
            group.connect_closure("value-changed", weak_callback(self._on_scrolled), False)
        # accent color changes; target set while rooted only, as the global
        # StyleManager would keep the grid alive
        self._style_signals = GObject.SignalGroup.new(Adw.StyleManager)
        self._style_signals.connect_closure(
            "notify::accent-color-rgba", weak_callback(self._on_accent_changed), False
        )
        self.doc: Document | None = None
        self.wb: Workbook | None = None  # the document's
        self.sheet: Sheet | None = None
        self.locale: NumberLocale = CANONICAL
        super().__init__(**kwargs)
        self.selection = Selection()
        self._updating_adj = False
        self._scroll_target = None
        self._last_width = 0
        self._rhw = MIN_ROW_HEADER
        self._drag = None  # active drag operation (dict)
        self._show_size = False  # name box: selection's size instead of the active cell
        self.drawing: int | None = None  # selected index in sheet.drawings
        self.cropping: int | None = None  # index of the picture in crop mode
        self.circle_invalid = False  # circle cells breaking their data validation
        self._invalid: set | None = None  # their cache
        self._filtered_columns: dict[tuple, set[int]] = {}  # cache per filter area
        self.editing = False
        self._edit_pos = (0, 0)
        self._edit_mode = "edit"  # 'enter': typed into cell, arrows commit
        self._pick = None  # formula reference picking state
        self._suppress_edit_signal = False
        self._rejected = None  # input awaiting the "validation-failed" answer
        # Selection.state() after the last selection change
        self._last_selection: tuple | None = None
        self._detached = False
        self._search_hits: set[tuple[int, int]] = set()
        self._list_items: list = []  # items shown in list_popover
        # the active cell's note is drawn next to it (else: tooltip only)
        self.show_active_note = True
        self._list_cell = (0, 0)

    def bind(self, document: Document, sheet: Sheet, loc: NumberLocale = CANONICAL) -> None:
        """Show `sheet` of the document's workbook; user text follows `loc`."""
        self.doc = document
        self.wb = workbook = document.workbook
        self.sheet = sheet
        self.locale = loc
        # conditional formatting results, cleared on every model change
        self.conditional = conditional_formatting.Evaluator(workbook)
        # selections always contain merged ranges completely
        self.selection.expander = lambda rng: (
            merge_rules.expand(rng, sheet.merges) if sheet.merges else rng
        )
        self._update_extents()
        self.queue_allocate()
        self.queue_draw()

    def detach(self) -> None:
        """Release children and global connections before the widget is dropped."""
        if self._detached:
            return
        self._detached = True
        self._style_signals.set_target(None)
        self.editor.unparent()
        self.context_menu.unparent()
        self.list_popover.unparent()
        self.filter_popover.unparent()

    def do_root(self):
        Gtk.Widget.do_root(self)
        if not self._detached:
            self._style_signals.set_target(Adw.StyleManager.get_default())

    def _on_accent_changed(self, *_args) -> None:
        self.queue_draw()

    def do_unroot(self):
        self._style_signals.set_target(None)
        Gtk.Widget.do_unroot(self)

    def do_dispose(self):
        self.detach()
        Gtk.Widget.do_dispose(self)

    # ------------------------------------------------ size & drawing

    def do_measure(self, orientation, for_size):
        # small minimum so the window fits the HIG minimum size (360x294)
        minimum = 100 if orientation == Gtk.Orientation.HORIZONTAL else 20
        return minimum, 400, -1, -1

    def do_size_allocate(self, width, height, baseline):
        self._update_extents()
        target, self._scroll_target = self._scroll_target, None
        if target is not None:
            self.scroll_to(*target, _relayout=True)
        if width < self._last_width and self._hadj is not None and self.selected_drawing():
            self.scroll_to_drawing()  # the sidebar with its settings opens
        self._last_width = width
        if not self._detached and self.editor.get_visible():
            r, c = self._edit_pos
            x, y, w, h = self.merged_rect(r, c)
            _min, nat, _b1, _b2 = self.editor.measure(Gtk.Orientation.HORIZONTAL, -1)
            w = max(w, min(nat + 2 * PAD, self.view_width() - x))
            min_h = self.editor.measure(Gtk.Orientation.VERTICAL, -1)[0]
            # logical size, scaled like the grid around it
            z = self.zoom
            transform = Gsk.Transform.new().translate(Graphene.Point().init(x * z, y * z))
            transform = transform.scale(z, z)
            self.editor.allocate(int(max(w, 10)), int(max(h, min_h)), -1, transform)
        if not self._detached:
            self.context_menu.present()
            self.list_popover.present()
            self.filter_popover.present()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        snapshot.save()
        snapshot.scale(self.zoom, self.zoom)
        self._snapshot(snapshot)
        snapshot.restore()
        if not self._detached and self.editor.get_visible():
            self.snapshot_child(self.editor, snapshot)  # its allocation scales it

    def set_zoom(self, zoom: float) -> None:
        """Show the sheet at zoom (1.0 = 100 %), keeping the active cell in view."""
        if zoom == self.zoom:
            return
        self.zoom = zoom
        self._update_extents()
        if self.sheet is not None:
            self.scroll_to(*self.selection.active)
        self.queue_allocate()
        self.queue_draw()

    @Gtk.Template.Callback("on_scroll")
    def _on_scroll(self, controller, _dx, dy):
        """Ctrl+wheel: emit zoom-step."""
        state = controller.get_current_event_state()
        if not state & Gdk.ModifierType.CONTROL_MASK or dy == 0:
            return False
        self.emit("zoom-step", -1 if dy > 0 else 1)
        return True

    # ------------------------------------------------------ mouse input

    @Gtk.Template.Callback("on_query_tooltip")
    def _on_query_tooltip(self, _widget, x, y, _keyboard, tooltip):
        if self.sheet is None:
            return False
        x, y = x / self.zoom, y / self.zoom
        kind, r, c = self.hit(x, y)
        m = self.sheet.merge_at(r, c) if kind == "cell" else None
        if m is not None:
            r, c = m.top, m.left
        if kind != "cell":
            return False
        parts = []
        hit_link = self.link_at_point(x, y)
        if hit_link is not None:
            link = hit_link[2]
            where = link.target[1:] if link.internal else link.target
            text = GLib.markup_escape_text(link.tooltip or where)
            parts.append(f"{text}\n<small>Click to open</small>")
        note = self.sheet.notes.get((r, c))
        already_shown = self.show_active_note and (r, c) == self.selection.active
        if note is not None and not note.visible and not already_shown:
            parts.append(note_markup(note))
        cell = self.sheet.cell(r, c)
        if cell is not None and cell.fallback is not None:
            parts.append(
                _(
                    "Result stored in the imported file – Exqui cannot calculate this formula, so the value is not updated"
                )
            )
        if not parts:
            return False
        tooltip.set_markup("\n\n".join(parts))
        tooltip.set_tip_area(self.to_widget(*self.merged_rect(r, c)))
        return True

    @Gtk.Template.Callback("on_motion")
    def _on_motion(self, _ctrl, x, y):
        x, y = x / self.zoom, y / self.zoom
        drawing_cursor = self.drawing_cursor(x, y) if self._drag is None else None
        if drawing_cursor is not None:
            self.set_cursor_from_name(drawing_cursor)
            return
        kind = self.hit(x, y)[0]
        cursor = {
            "col-border": "col-resize",
            "row-border": "row-resize",
            "fill": "crosshair",
        }.get(kind)
        if cursor is None and kind == "cell" and self._drag is None and self.link_at_point(x, y):
            cursor = "pointer"  # only over the link text, not the whole cell
        self.set_cursor_from_name(cursor)

    @Gtk.Template.Callback("on_pressed")
    def _on_pressed(self, gesture, n_press, x, y):
        x, y = x / self.zoom, y / self.zoom
        kind, r, c = self.hit(x, y)
        state = gesture.get_current_event_state()
        self._drag = None

        if self.editing:
            if kind == "cell" and self._can_pick_ref() and (r, c) != self._edit_pos:
                self._start_pick(r, c)
                self._drag = {"mode": DragMode.PICK}
                return
            if kind == "cell" and (r, c) == self._edit_pos:
                return  # let the editor handle the click
            if not self.commit_edit():
                return
        self.grab_focus()
        # pictures lie above the cells
        if kind in ("cell", "fill", "filter", "dropdown") and self.press_drawing(x, y, n_press):
            return
        handler = getattr(self, self._PRESS_HANDLERS.get(kind, "_press_cell"))
        handler(kind, r, c, n_press, x, y, state)

    # hit() kind -> handler(kind, r, c, n_press, x, y, state)
    _PRESS_HANDLERS = {
        "filter": "_press_filter",
        "dropdown": "_press_dropdown",
        "fill": "_press_fill",
        "col-border": "_press_border",
        "row-border": "_press_border",
        "corner": "_press_corner",
        "col": "_press_header",
        "row": "_press_header",
        "cell": "_press_cell",
    }

    def _press_filter(self, kind, r, c, n_press, x, y, state) -> None:
        self._open_filter(r, c)

    def _press_dropdown(self, kind, r, c, n_press, x, y, state) -> None:
        self.show_list()

    def _press_fill(self, kind, r, c, n_press, x, y, state) -> None:
        self._drag = {"mode": DragMode.FILL, "source": self.selection.range, "target": None}

    def _press_border(self, kind, r, c, n_press, x, y, state) -> None:
        """Start resizing a line; a double-click fits it to its content."""
        axis = Axis.COL if kind == "col-border" else Axis.ROW
        if not self.allowed(
            Operation.FORMAT_COLUMNS if axis == Axis.COL else Operation.FORMAT_ROWS
        ):
            return
        index = c if axis == Axis.COL else r
        if n_press == 2:
            self.autofit_column(c) if axis == Axis.COL else self.autofit_row(r)
            return
        lines = self.sheet.lines(axis)
        self._drag = {
            "mode": DragMode.RESIZE,
            "axis": axis,
            "index": index,
            "start": lines.size(index),
            "orig": lines.sizes.get(index),
        }

    def _press_corner(self, kind, r, c, n_press, x, y, state) -> None:
        self.selection.select_all()
        self._selection_changed(scroll=False, show_size=True)

    def _press_header(self, kind, r, c, n_press, x, y, state) -> None:
        """Select whole columns/rows (Shift extends from the anchor, Ctrl adds them)."""
        cols = kind == "col"
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        sel = self.selection
        if ctrl and not shift:
            if n_press > 1:  # the second click of a double-click added it already
                return
            sel.add(r, c, SelectionMode.COLS if cols else SelectionMode.ROWS)
        elif cols:
            if shift:
                sel.select_cols(sel.anchor[1], c, extend=sel.mode == SelectionMode.COLS)
            else:
                sel.select_cols(c)
        elif shift:
            sel.select_rows(sel.anchor[0], r, extend=sel.mode == SelectionMode.ROWS)
        else:
            sel.select_rows(r)
        self._drag = {"mode": DragMode.COLS if cols else DragMode.ROWS}
        self._selection_changed(scroll=False, show_size=True)

    def _press_cell(self, kind, r, c, n_press, x, y, state) -> None:
        """Open a clicked link, else select (Shift extends, Ctrl adds a range); double-click
        edits."""
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        hit_link = None if (shift or ctrl or n_press != 1) else self.link_at_point(x, y)
        if hit_link is not None:
            lr, lc, link = hit_link
            self.selection.set(lr, lc)
            self._selection_changed(scroll=False)
            self.emit("link-activated", link.target)
            return
        if ctrl and not shift:
            if n_press > 1:  # the second click of a double-click added it already
                return
            self.selection.add(r, c)
        elif shift:
            self.selection.mode = SelectionMode.CELLS
            self.selection.extend(r, c)
        else:
            self.selection.set(r, c)
        self._drag = {"mode": DragMode.CELLS}
        self._selection_changed(scroll=False, show_size=True)
        if n_press == 2 and not shift and not ctrl:
            self.start_edit()

    def _autoscroll(self, x, y):
        w, h = self.view_width(), self.view_height()
        if self._vadj is not None:
            if y > h:
                self._vadj.set_value(self._vadj.get_value() + min(60, y - h))
            elif y < HEADER_HEIGHT and self._drag.get("mode") not in (
                DragMode.COLS,
                DragMode.RESIZE,
            ):
                self._vadj.set_value(max(0, self._vadj.get_value() - min(60, HEADER_HEIGHT - y)))
        if self._hadj is not None:
            if x > w:
                self._hadj.set_value(self._hadj.get_value() + min(60, x - w))
            elif x < self._rhw and self._drag.get("mode") not in (DragMode.ROWS, DragMode.RESIZE):
                self._hadj.set_value(max(0, self._hadj.get_value() - min(60, self._rhw - x)))

    @Gtk.Template.Callback("on_drag_update")
    def _on_drag_update(self, gesture, dx, dy):
        if not self._drag:
            return
        ok, sx, sy = gesture.get_start_point()
        z = self.zoom
        sx, sy, dx, dy = sx / z, sy / z, dx / z, dy / z
        x, y = sx + dx, sy + dy
        mode = self._drag["mode"]
        if mode == DragMode.DRAWING:
            shift = bool(gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK)
            self.drag_drawing(dx, dy, keep_ratio=shift)
            return
        if mode == DragMode.RESIZE:
            axis = self._drag["axis"]
            size = max(MIN_SIZE, int(self._drag["start"] + axis.pick(dy, dx)))
            self.sheet.lines(axis).set_size(self._drag["index"], size)
            self._update_extents()
            self.queue_allocate()
            self.queue_draw()
            return
        self._autoscroll(x, y)
        r, c = self._cell_at_clamped(x, y)
        if mode == DragMode.CELLS:
            if (r, c) != self.selection.cursor:
                self.selection.extend(r, c)
                self._selection_changed(scroll=False, show_size=True)
        elif mode == DragMode.ROWS:
            self.selection.select_rows(self.selection.anchor[0], r, extend=True)
            self._selection_changed(scroll=False, show_size=True)
        elif mode == DragMode.COLS:
            self.selection.select_cols(self.selection.anchor[1], c, extend=True)
            self._selection_changed(scroll=False, show_size=True)
        elif mode == DragMode.PICK:
            self._extend_pick(r, c)
        elif mode == DragMode.FILL:
            src = self._drag["source"]
            down = r - src.bottom if r > src.bottom else (r - src.top if r < src.top else 0)
            right = c - src.right if c > src.right else (c - src.left if c < src.left else 0)
            if down == 0 and right == 0:
                target = None
            elif abs(down) >= abs(right):
                target = Range.of(min(src.top, r), src.left, max(src.bottom, r), src.right)
            else:
                target = Range.of(src.top, min(src.left, c), src.bottom, max(src.right, c))
            self._drag["target"] = target
            self.queue_draw()

    @Gtk.Template.Callback("on_drag_end")
    def _on_drag_end(self, gesture, dx, dy):
        drag, self._drag = self._drag, None
        if not drag:
            return
        if drag["mode"] == DragMode.DRAWING:
            self.end_drawing_drag(drag)
            return
        if drag["mode"] == DragMode.RESIZE:
            axis, index = drag["axis"], drag["index"]
            lines = self.sheet.lines(axis)
            new = lines.size(index)
            lines.set_size(index, drag["orig"])
            if new != drag["start"]:
                self.doc.execute(SetSizes(self.sheet, axis, {index: new}, "Resize"))
        elif drag["mode"] == DragMode.FILL and drag.get("target") is not None:
            self.autofill(drag["source"], drag["target"])
        self.queue_draw()

    @Gtk.Template.Callback("on_context_menu")
    def _on_context_menu(self, gesture, n_press, x, y):
        x, y = x / self.zoom, y / self.zoom
        kind, r, c = self.hit(x, y)
        if self.editing:
            return
        hit_drawing = self.drawing_at(x, y) if kind == "cell" else None
        if hit_drawing is not None:  # the picture's own menu
            self.select_drawing(hit_drawing[0])
            self.grab_focus()
            self.context_menu.set_menu_model(self.selection_menu())
            self.context_menu.set_pointing_to(self.to_widget(x, y))
            self.context_menu.popup()
            return
        self.select_drawing(None)
        ranges = self.selection.ranges
        if kind == "cell" and not self.selection.contains(r, c):
            self.selection.set(r, c)
            self._selection_changed(scroll=False)
        # a highlighted header (its line touches the selection) keeps the selection
        elif kind == "col" and not any(sel.left <= c <= sel.right for sel in ranges):
            self.selection.select_cols(c)
            self._selection_changed(scroll=False)
        elif kind == "row" and not any(sel.top <= r <= sel.bottom for sel in ranges):
            self.selection.select_rows(r)
            self._selection_changed(scroll=False)
        self.grab_focus()
        self.context_menu.set_menu_model(self.selection_menu(kind))
        self.context_menu.set_pointing_to(self.to_widget(x, y))
        self.context_menu.popup()

    def selection_menu(self, kind: str = "cell") -> Gio.Menu:
        """Context menu of the selected picture or chart, else of the selected cells. Opened on a
        header (kind "row" or "col" of hit()) it is for their rows or columns."""
        drawing = self.selected_drawing()
        if drawing is not None:
            return self.chart_menu if drawing.chart is not None else self.drawing_menu
        header, mode = kind in ("row", "col"), self.selection.mode
        rows = kind == "row" if header else mode == SelectionMode.ROWS
        cols = kind == "col" if header else mode == SelectionMode.COLS
        if not self.selection.is_multiple:
            self._fill_grid_menu(rows, cols)
            return self.grid_menu
        entries = self._hide_entries(rows, cols)
        if not (rows or cols):
            links, notes = self._removal_entries()
            entries += links + notes
        _fill(self.ranges_section, entries + self._protection_entries())
        return self.ranges_menu

    def _fill_grid_menu(self, rows: bool, cols: bool) -> None:
        """Entries for the selected range, or for its rows or columns. Toggles use action labels,
        not check marks, so labels stay left-aligned."""
        sheet, rng = self.sheet, self.selection.range
        cells = not (rows or cols)
        one_cell = rng.is_cell or rng == sheet.merge_at(*self.selection.active)
        has = self._cell_entries(rows, cols, one_cell)
        merged = cells and bool(sheet.merges_in(rng))
        locked = self.locked_and_unlocked()[0]
        buttons, lines = [], self._hide_entries(rows, cols)
        if not (cols or rng.is_full_cols):
            buttons.append(self.insert_rows_buttons)
            label = ngettext("_Delete Row", "_Delete {count} Rows", rng.rows)
            lines.append((label.format(count=rng.rows), "win.delete-rows"))
        if not (rows or rng.is_full_rows):
            buttons.append(self.insert_cols_buttons)
            label = ngettext("D_elete Column", "D_elete {count} Columns", rng.cols)
            lines.append((label.format(count=rng.cols), "win.delete-cols"))
        # ranges and cells with own entries: rows and columns in a submenu
        submenu = cells and (bool(has) or merged or locked or not one_cell)
        _fill_buttons(self.insert_section, [] if submenu else buttons)
        _fill(self.lines_section, [] if submenu else lines)
        _fill_buttons(self.lines_menu_insert, buttons)
        _fill(self.lines_menu_section, lines)
        _fill(self.cell_section, has)
        sort_entries = [
            (_("Sort _A–Z"), "win.sort-ascending"),
            (_("Sort _Z–A"), "win.sort-descending"),
            (_("_Custom Sort…"), "win.sort-dialog"),
            (_("Remove _Filter") if self.filter_shown() else _("Add _Filter"), "win.toggle-filter"),
        ]
        _fill(self.sort_menu, sort_entries)
        range_entries = []
        if merged:
            range_entries.append((_("Un_merge Cells"), "win.toggle-merge"))
        elif cells and not (one_cell or rng.is_full_rows or rng.is_full_cols):
            table = tables.table_at(sheet, *self.selection.active)
            if table is None and 1 not in (rng.rows, rng.cols):
                range_entries.append((_("Create _Table…"), "win.create-table"))
            range_entries.append((_("_Merge Cells"), "win.toggle-merge"))
        _fill(self.range_section, range_entries + self._protection_entries())
        section = self.general_section
        section.remove_all()
        if submenu and lines:
            section.append_submenu(_("Row_s and Columns"), self.lines_menu)
        whole_rows = rows or (rng.is_full_rows and not rng.is_full_cols)
        if rng.rows > 1 and not (one_cell or whole_rows):
            section.append_submenu(_("Sort and _Filter"), self.sort_menu)
        if cells and one_cell and self.selection.active not in sheet.notes:
            section.append(_("Add N_ote…"), "win.edit-note")

    def _hide_entries(self, rows: bool, cols: bool) -> MenuEntries:
        """Hide the selected rows or columns, show hidden ones in between."""
        sheet, ranges = self.sheet, self.selection.ranges
        entries = []
        if rows:
            if any(s.top <= i <= s.bottom for s in ranges for i in sheet.rows.hidden):
                entries.append((_("_Show Hidden Rows"), "win.show-rows"))
            if not ranges[-1].is_full_cols:
                count = sum(s.rows for s in ranges)
                entries.append((ngettext("_Hide Row", "_Hide Rows", count), "win.hide-rows"))
        if cols:
            if any(s.left <= i <= s.right for s in ranges for i in sheet.cols.hidden):
                entries.append((_("_Show Hidden Columns"), "win.show-cols"))
            if not ranges[-1].is_full_rows:
                count = sum(s.cols for s in ranges)
                entries.append((ngettext("_Hide Column", "_Hide Columns", count), "win.hide-cols"))
        return entries

    def _protection_entries(self) -> MenuEntries:
        """Both for cells of which only some are protected."""
        locked, unlocked = self.locked_and_unlocked()
        entries = []
        if locked:
            entries.append((_("_Unprotect Cells"), "win.unlock-cells"))
        if unlocked:
            entries.append((_("_Protect Cells"), "win.lock-cells"))
        return entries

    def _removal_entries(self) -> tuple[MenuEntries, MenuEntries]:
        """Entries removing all links and all notes of the selected cells, empty without any."""
        sheet, ranges = self.sheet, self.selection.ranges
        links = len(positions.inside(sheet.links, ranges))
        notes = len(positions.inside(sheet.notes, ranges))
        remove = ngettext("Remove Lin_k", "Remove {count} Lin_ks", links).format(count=links)
        delete = ngettext("Delete Not_e", "Delete {count} Not_es", notes).format(count=notes)
        return (
            [(remove, "win.remove-links")] if links else [],
            [(delete, "win.delete-notes")] if notes else [],
        )

    def _cell_entries(self, rows: bool, cols: bool, one_cell: bool) -> MenuEntries:
        """Entries for what the selected cells have. Links and notes of several cells can only be
        removed. Lists and tables are those of the active cell."""
        sheet, rng, active = self.sheet, self.selection.range, self.selection.active
        cells = not (rows or cols)
        has = []
        links, notes = self._removal_entries()
        if cells and one_cell:
            if linking.link_at(self.wb, sheet, *active) is not None:  # also HYPERLINK()
                has.append((_("Open Li_nk"), "win.open-link"))
            if active in sheet.links:
                has.append((_("Edit _Link…"), "win.edit-link"))
            has += links
            if active in sheet.notes:
                visible = sheet.notes[active].visible
                has.append((_("Edit N_ote…"), "win.edit-note"))
                has.append(
                    (_("_Hide Note") if visible else _("Sho_w Note"), "win.toggle-note-visible")
                )
            has += notes
        elif cells:
            has += links + notes
        if cells and self.list_rule() is not None:
            has.append((_("_Choose from List…"), "win.choose-from-list"))
        if filters.is_orphaned(sheet) or (not rows and filters.is_filtered(sheet, rng)):
            has.append((_("Cle_ar Filters"), "win.clear-filters"))
            has.append((_("Reappl_y Filters"), "win.reapply-filters"))
        if cells and tables.table_at(sheet, *active) is not None:
            has.append((_("_Table Options…"), "win.table-options"))
        return has

    # ---------------------------------------------------- keyboard input

    @Gtk.Template.Callback("on_key_pressed")
    def _on_key_pressed(self, controller, keyval, keycode, state):
        if self.editing:
            return False
        if self.drawing_key(keyval, state):
            return True
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        if ctrl and shift and not alt:
            event = controller.get_current_event() if controller is not None else None
            layout = event.get_layout() if event is not None else 0
            shortcut = SHIFTED_SHORTCUTS.get(self.unshifted_keyval(keycode, layout))
            if shortcut is not None:
                action, target = shortcut
                self.activate_action(action, GLib.Variant.new_string(target) if target else None)
                return True
        K = Gdk
        moves = {
            K.KEY_Up: (-1, 0),
            K.KEY_Down: (1, 0),
            K.KEY_Left: (0, -1),
            K.KEY_Right: (0, 1),
            K.KEY_KP_Up: (-1, 0),
            K.KEY_KP_Down: (1, 0),
            K.KEY_KP_Left: (0, -1),
            K.KEY_KP_Right: (0, 1),
        }
        if keyval in moves and not alt:
            dr, dc = moves[keyval]
            base = self.selection.cursor if shift else self.selection.active
            if ctrl:
                r, c = navigation.jump_to_data_edge(self.sheet, *base, dr, dc)
            else:
                r, c = navigation.merge_edge(self.sheet, *base, dr, dc)
                r, c = r + dr, c + dc
            # hidden rows and columns are skipped
            r = self.sheet.rows.next_visible(min(max(r, 0), MAX_ROWS - 1), dr)
            c = self.sheet.cols.next_visible(min(max(c, 0), MAX_COLS - 1), dc)
            if shift and self.selection.mode != SelectionMode.CELLS:
                self.selection.mode = SelectionMode.CELLS
            self.selection.move(r - base[0], c - base[1], extend=shift)
            self._selection_changed(show_size=shift)
            return True
        if keyval in (K.KEY_Page_Down, K.KEY_Page_Up):
            r0, r1, _c0, _c1 = self._visible()
            step = max(1, r1 - r0 - 1) * (1 if keyval == K.KEY_Page_Down else -1)
            self.selection.move(step, 0, extend=shift)
            if self._vadj is not None:
                self._vadj.set_value(
                    max(0, self._vadj.get_value() + step * self.sheet.rows.default)
                )
            self._selection_changed(show_size=shift)
            return True
        if keyval in (K.KEY_Home, K.KEY_KP_Home):
            r, c = self.selection.cursor if shift else self.selection.active
            target = (0, 0) if ctrl else (r, 0)
            if shift:
                self.selection.extend(*target)
            else:
                self.selection.set(*target)
            self._selection_changed(show_size=shift)
            return True
        if keyval in (K.KEY_End, K.KEY_KP_End) and ctrl:
            rows, cols = self.sheet.extent()
            target = (max(0, rows - 1), max(0, cols - 1))
            if shift:
                self.selection.extend(*target)
            else:
                self.selection.set(*target)
            self._selection_changed(show_size=shift)
            return True
        if keyval in (K.KEY_Return, K.KEY_KP_Enter, K.KEY_ISO_Enter):
            self._move_within(-1 if shift else 1, 0)
            self._selection_changed()
            return True
        if keyval in (K.KEY_Tab, K.KEY_ISO_Left_Tab, K.KEY_KP_Tab) and not ctrl:
            self._move_within(0, -1 if (shift or keyval == K.KEY_ISO_Left_Tab) else 1)
            self._selection_changed()
            return True
        if keyval in (K.KEY_Delete, K.KEY_KP_Delete):
            self.clear_contents()
            return True
        if keyval == K.KEY_BackSpace:
            self.start_edit("", mode="enter")
            return True
        if keyval == K.KEY_F2:
            self.start_edit()
            return True
        if keyval == K.KEY_Escape:
            if self.clipboard_state is not None and self.clipboard_state.cut is not None:
                GridView.clipboard_state = None
                self.queue_draw()
            return True
        # Shift+Space selects rows (win.select-rows) instead of typing a space
        if ctrl or alt or (shift and keyval in (K.KEY_space, K.KEY_KP_Space)):
            return False
        ch = Gdk.keyval_to_unicode(keyval)
        if ch and chr(ch).isprintable():
            self.start_edit(chr(ch), mode="enter")
            return True
        return False

    def unshifted_keyval(self, keycode: int, layout: int = 0) -> int:
        """Symbol the key with `keycode` types without modifiers (0 if unknown)."""
        ok, keyval, *_ = self.get_display().translate_key(
            keycode, Gdk.ModifierType.NO_MODIFIER_MASK, layout
        )
        return keyval if ok else 0

    def _move_within(self, dr: int, dc: int) -> None:
        """Move inside a multi-cell selection (wrapping) or to the next cell, skipping merged-over
        and hidden cells."""
        sel = self.selection
        rows, cols = self.sheet.rows, self.sheet.cols
        if sel.raw_range.is_cell or sel.range == self.sheet.merge_at(*sel.active):
            r, c = navigation.merge_edge(self.sheet, *sel.active, dr, dc)
            r = rows.next_visible(min(max(r + dr, 0), MAX_ROWS - 1), dr)
            c = cols.next_visible(min(max(c + dc, 0), MAX_COLS - 1), dc)
            sel.set(r, c)
            return
        for _ in range(min(sel.range.size, 10_000)):
            sel.move_within(dr, dc)
            r, c = sel.active
            if not (self.sheet.is_covered(r, c) or rows.is_hidden(r) or cols.is_hidden(c)):
                break

    def _keep_selectable(self) -> None:
        """If protection forbids selecting the new active cell, a single step goes on to the next
        selectable cell in its direction; anything else is undone."""
        sel = self.selection
        r, c = sel.active
        last = self._last_selection
        if protection_checks.selectable(self.sheet, r, c) or last is None:
            return
        dr, dc = r - last[3][0], c - last[3][1]
        if (abs(dr), abs(dc)) in ((0, 1), (1, 0)) and sel.raw_range.is_cell:
            rows, cols = self.sheet.rows, self.sheet.cols
            for _ in range(max(self.sheet.extent()) + 1):
                r, c = r + dr, c + dc
                if not (0 <= r < MAX_ROWS and 0 <= c < MAX_COLS):
                    break
                if (
                    protection_checks.selectable(self.sheet, r, c)
                    and not rows.is_hidden(r)
                    and not cols.is_hidden(c)
                    and not self.sheet.is_covered(r, c)
                ):
                    sel.set(r, c)
                    return
        sel.restore(last)

    def _selection_changed(self, scroll: bool = True, show_size: bool = False) -> None:
        if self.sheet.protection is not None:
            self._keep_selectable()
        rows, cols = self.sheet.rows, self.sheet.cols
        if rows.hidden or rows.filtered or cols.hidden:
            # the active cell is never hidden
            r, c = self.selection.active
            self.selection.active = (rows.next_visible(r, 1), cols.next_visible(c, 1))
        m = self.sheet.merge_at(*self.selection.active) if self.sheet.merges else None
        if m is not None:
            # the top-left cell of a merge holds its content
            self.selection.active = (m.top, m.left)
        self._last_selection = self.selection.state()
        self._show_size = show_size
        if scroll:
            self.scroll_to(*self.selection.cursor)
        self._update_extents()
        self.queue_draw()
        self.emit("selection-changed")

    # ------------------------------------------------- editor callbacks

    @Gtk.Template.Callback("on_editor_activate")
    def _on_editor_activate(self, _editor):
        self.commit_edit(move=(1, 0))

    @Gtk.Template.Callback("on_editor_changed")
    def _on_editor_changed(self, editor):
        self._editor_changed(editor)

    @Gtk.Template.Callback("on_editor_key")
    def _on_editor_key(self, _ctrl, keyval, _keycode, state):
        return self._editor_key(keyval, state)

    # ------------------------------------------------------ operations

    def _run_operation(
        self, operation: Operation | None, rng: Range | list[Range] | None, build, preview=None
    ) -> Command | None:
        """Commit a running edit, check protection of `operation` on rng (one range or several;
        None: skip), build the command (OperationError -> message) and execute it, or let
        preview(build) do both. Returns it, or None if nothing done.
        """
        if self.editing and not self.commit_edit():
            return None
        if operation is not None and not self.allowed(
            operation, rng, retry=lambda: self._run_operation(operation, rng, build, preview)
        ):
            return None
        try:
            command = build() if preview is None else preview(build)
        except sheet_ops.OperationError as e:
            self.emit("message", str(e))
            return None
        if command is not None and preview is None:
            self.doc.execute(command)
        return command

    def blocked(
        self, operation: Operation, rng: Range | list[Range] | None = None
    ) -> tuple[str, Range | None] | None:
        """Why protection forbids operation on rng (one range or several), and the range it
        refuses; None if allowed."""
        for part in rng if isinstance(rng, list) else [rng]:
            message = guards.blocked(self.sheet, operation, part)
            if message is not None:
                return message, part
        return None

    def allowed(
        self, operation: Operation, rng: Range | list[Range] | None = None, retry=None
    ) -> bool:
        """Whether protection allows operation on rng (one range or several); else message,
        or, if a password edit range blocks it, a confirmation that opens the range and then
        calls retry()."""
        refusal = self.blocked(operation, rng)
        if refusal is None:
            return True
        message, rng = refusal
        edit = protection_checks.needs_confirmation(self.sheet, rng) if rng is not None else None
        if message == protection_checks.LOCKED_MESSAGE and edit is not None:
            self._confirm_edit_range(edit, retry)
        else:
            self.emit("message", message)
        return False

    def _confirm_edit_range(self, edit, retry) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Edit “{name}”?").format(name=edit.name),
            body=_(
                "This range is protected with a password. Exqui does not check it; "
                "the range stays editable until the workbook is closed."
            ),
        )
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("edit", _("_Edit"))
        dialog.set_response_appearance("edit", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("edit")

        def open_range():
            protection_checks.open_edit_range(self.sheet, edit)
            self.emit("selection-changed")  # lock indicators
            if retry is not None:
                retry()

        present_alert(dialog, self, {"edit": open_range})

    def protected_range(self, cells: ProtectedCells | None) -> Range | list[Range] | None:
        """Cells to check for an action; SELECTION: all ranges of a multiple selection."""
        match cells:
            case None:
                return None
            case ProtectedCells.SELECTION:
                ranges = self.selection.ranges
                return ranges if len(ranges) > 1 else ranges[0]
            case ProtectedCells.ACTIVE:
                return Range.cell(*self.selection.active)
            case ProtectedCells.ROWS:
                return self.lines_range(Axis.ROW)
            case ProtectedCells.COLS:
                return self.lines_range(Axis.COL)
            case ProtectedCells.SORT:
                return self.sort_target().data

    def lines_range(self, axis: Axis) -> Range:
        """Whole rows/columns of the selection."""
        sel = self.selection.range
        if axis == Axis.ROW:
            return Range(sel.top, 0, sel.bottom, MAX_COLS - 1)
        return Range(0, sel.left, MAX_ROWS - 1, sel.right)

    def apply_style(self, label: str = "Format", **changes) -> None:
        self._run_operation(
            Operation.FORMAT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.restyle(self.sheet, self.selection.ranges, label, **changes),
        )

    def preview_style(
        self, label: str, direction: int, timeout: Callable[[], int | None], **changes
    ) -> None:
        """Like `apply_style`, but changing the same attributes of the same cells further in the
        same `direction` (up or down) replaces this change. `timeout`: see `Preview.show`, called
        once protection allows it."""
        ranges = self.selection.ranges
        key = (self.sheet, ranges, list(changes), direction)
        self._run_operation(
            Operation.FORMAT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.restyle(self.sheet, ranges, label, **changes),
            lambda build: self.doc.preview.show(build, key, timeout()),
        )

    def apply_borders(self, preset: str, spec: str | None) -> None:
        """Apply a border preset (core.editing.sheet_ops.preset_changes) to the selection."""
        self._run_operation(
            Operation.FORMAT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.apply_borders(self.sheet, self.selection.ranges, preset, spec),
        )

    def toggle_style(self, attr: str) -> None:
        current = getattr(self.sheet.style(*self.selection.active), attr)
        self.apply_style(**{attr: not current})

    def step_values(self, direction: int) -> None:
        """Step the selected numbers up or down by one unit, one undo step per direction."""
        ranges, preview = self.selection.ranges, self.doc.preview
        key = (self.sheet, "values", ranges, direction)
        self._run_operation(
            Operation.EDIT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.step_values(self.sheet, ranges, direction * preview.count),
            lambda build: preview.show(build, key, PREVIEW_TIMEOUT),
        )

    def clear_contents(self) -> None:
        self._run_operation(
            Operation.EDIT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.clear_contents(self.sheet, self.selection.ranges),
        )

    def clear_style(self) -> None:
        """Reset the appearance of the selected cells (keeps the cell type)."""
        self._run_operation(
            Operation.FORMAT,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.clear_style(self.sheet, self.selection.ranges),
        )

    def select_all(self) -> None:
        """Select the table or data block around the active cell; if already selected, all."""
        active = self.selection.active
        current = self.selection.range
        table = tables.table_at(self.sheet, *active)
        if table is not None:
            area = table.range if current != table.range else None
        else:
            region = navigation.current_region(self.sheet, *active)
            # only if larger than the current selection
            area = region if region.intersect(current) == current and region != current else None
        if area is not None:
            self.selection.select_range(area)
            self.selection.active = active
        else:
            self.selection.select_all()
        self._selection_changed(scroll=False, show_size=True)

    def select_lines(self, axis: Axis) -> None:
        """Select the whole rows (columns) the selection spans; the active cell stays."""
        sel = self.selection
        active, rng = sel.active, sel.range
        if axis == Axis.ROW:
            sel.select_rows(rng.top, rng.bottom)
        else:
            sel.select_cols(rng.left, rng.right)
        sel.active = active
        self._selection_changed(scroll=False, show_size=True)

    def select_region(self) -> None:
        """Select the block of data around the active cell; the active cell stays."""
        active = self.selection.active
        self.selection.select_range(navigation.current_region(self.sheet, *active))
        self.selection.active = active
        self._selection_changed(scroll=False, show_size=True)

    def select_range(self, rng: Range) -> None:
        self.selection.select_range(rng)
        self.scroll_to(rng.top, rng.left)
        self._selection_changed(scroll=False)

    def autofit_column(self, col: int) -> None:
        self._run_operation(Operation.FORMAT_COLUMNS, None, lambda: self._autofit_column(col))

    def _autofit_column(self, col: int) -> Command | None:
        make = self.create_pango_layout
        # merged cells do not count
        widest = max(
            (
                required_width(make, cell, self.locale)
                for (r, c), cell in self.sheet.cells.items()
                if c == col and self.sheet.merge_at(r, c) is None
            ),
            default=0,
        )
        size = max(30, widest) if widest else self.sheet.cols.default
        if size == self.sheet.cols.size(col):
            return None
        return SetSizes(self.sheet, Axis.COL, {col: size}, "Resize Column")

    def autofit_row(self, row: int) -> None:
        self._run_operation(Operation.FORMAT_ROWS, None, lambda: self._autofit_row(row))

    def _autofit_row(self, row: int) -> Command | None:
        make = self.create_pango_layout
        tallest = max(
            (
                required_height(make, cell, self.sheet.cols.size(c), self.locale)
                for (r, c), cell in self.sheet.cells.items()
                if r == row and self.sheet.merge_at(r, c) is None
            ),
            default=0,
        )
        size = max(self.sheet.rows.default, tallest)
        if size == self.sheet.rows.size(row):
            return None
        return SetSizes(self.sheet, Axis.ROW, {row: size}, "Resize Row")

    def hide_lines(self, axis: Axis, hide: bool) -> None:
        """Hide the selected rows/columns or show hidden ones in the selection. Hiding all is
        refused (message)."""
        operation = "format_rows" if axis == Axis.ROW else "format_columns"
        if self._run_operation(
            operation,
            None,
            lambda: sheet_ops.hide_lines(self.sheet, axis, self.selection.ranges, hide),
        ):
            self._selection_changed(scroll=False)

    def toggle_merge(self) -> int:
        """Merge the selection, or unmerge the merged ranges in it.

        Merging keeps only the top-left value; returns the number of other values removed."""
        removed = 0

        def build():
            nonlocal removed
            command, removed = sheet_ops.toggle_merge(self.sheet, self.selection.range)
            return command

        if (
            self._run_operation(
                Operation.MERGE, self.protected_range(ProtectedCells.SELECTION), build
            )
            is None
        ):
            return 0
        sel = self.selection.range
        if self.sheet.merge_at(sel.top, sel.left) == sel:
            self.selection.active = (sel.top, sel.left)
        self._selection_changed(scroll=False)
        return removed

    def toggle_freeze(self) -> None:
        """Freeze above/left of the active cell (top row at A1), or unfreeze."""
        command = self._run_operation(
            None,
            None,
            lambda: sheet_ops.toggle_freeze(self.sheet, self.selection.active),
        )
        if command is None:
            return
        if command.rows or command.cols:
            for adj in (self._hadj, self._vadj):
                if adj is not None:
                    adj.set_value(0)
        self._selection_changed()

    def set_search_hits(self, hits: set[tuple[int, int]]) -> None:
        """Cells to highlight as search matches."""
        if hits != self._search_hits:
            self._search_hits = hits
            self.queue_draw()

    def autofill(self, source: Range, target: Range, series: bool = True) -> None:
        if self.editing and not self.commit_edit():
            return  # before the selection changes below
        if not self.allowed(Operation.EDIT, target):
            return
        self._run_operation(
            None,
            None,
            lambda: sheet_ops.autofill(self.sheet, source, target, series, self.wb),
        )
        self.selection.select_range(target)
        self._selection_changed(scroll=False)

    def fill_direction(self, direction: str) -> None:
        sel = self.selection.range
        if direction == "down" and sel.rows > 1:
            self.autofill(Range(sel.top, sel.left, sel.top, sel.right), sel, series=False)
        elif direction == "right" and sel.cols > 1:
            self.autofill(Range(sel.top, sel.left, sel.bottom, sel.left), sel, series=False)

    def insert_lines(self, axis: Axis, after: bool) -> None:
        operation = "insert_rows" if axis == Axis.ROW else "insert_columns"
        command = self._run_operation(
            operation,
            None,
            lambda: sheet_ops.insert_lines(self.sheet, axis, self.selection.range, after),
        )
        if command is None:
            return
        if after:
            self.selection.move(*axis.place(0, 0, command.count))
        self._selection_changed()

    def delete_lines(self, axis: Axis) -> None:
        operation = Operation.DELETE_ROWS if axis == Axis.ROW else Operation.DELETE_COLUMNS
        if self._run_operation(
            operation,
            self.protected_range(ProtectedCells.ROWS if axis == Axis.ROW else ProtectedCells.COLS),
            lambda: sheet_ops.delete_lines(self.sheet, axis, self.selection.range),
        ):
            self._selection_changed()

    # clipboard --------------------------------------------------------

    def copy(self, cut: bool = False) -> None:
        if self.editing:
            return
        if self.selected_drawing() is not None:
            copied = self.copy_drawing(cut)
            if copied is not None:
                GridView.clipboard_state = ClipboardState("", None, self.sheet, None, copied)
            return
        rng = self.selection.range
        if cut and not self.allowed(Operation.EDIT, rng):
            return
        block = copy_block(self.sheet, rng, self.locale, self.wb)
        GridView.clipboard_state = ClipboardState(
            block.text,
            block,
            self.sheet,
            clip_to_used(self.sheet, rng) if cut else None,
        )
        self.get_clipboard().set(block.text)
        self.queue_draw()

    def paste(self) -> None:
        if self.editing or self.paste_drawing():
            return
        self.get_clipboard().read_text_async(None, self._on_paste_text)

    def _on_paste_text(self, gdk_clipboard, result):
        try:
            text = gdk_clipboard.read_text_finish(result)
        except GLib.Error as e:
            self.emit("message", _("Cannot paste: {error}").format(error=e.message))
            return
        if text is None:
            return
        r, c = self.selection.range.top, self.selection.range.left
        own = (
            self.clipboard_state
            if (self.clipboard_state is not None and text == self.clipboard_state.text)
            else None
        )
        try:
            if own is not None and own.cut is not None and own.sheet in self.wb.sheets:
                # cut + paste moves the cells and updates references to them
                command, pasted = sheet_ops.move_block(own.sheet, own.cut, self.sheet, r, c)
                GridView.clipboard_state = None
            elif own is not None:
                command, pasted = sheet_ops.paste_block(self.sheet, r, c, own.block)
            else:
                command, pasted = sheet_ops.paste_text(self.sheet, r, c, text, self.locale)
        except sheet_ops.OperationError as e:
            self.emit("message", str(e))
            return
        if not self.allowed(Operation.EDIT, pasted):
            return
        if own is not None and own.cut is not None:  # a move also empties the source
            message = guards.blocked(own.sheet, Operation.EDIT, own.cut)
            if message is not None:
                self.emit("message", message)
                return
        self.doc.execute(command)
        self.selection.select_range(pasted)
        self._selection_changed()
        if self.sheet.validation:
            invalid = len(validation.invalid_cells(self.wb, self.sheet, pasted))
            if invalid:
                self.emit(
                    "message",
                    ngettext(
                        "{count} pasted value does not meet the data validation – "
                        "Circle Invalid Data in the toolbar marks it",
                        "{count} pasted values do not meet the data validation – "
                        "Circle Invalid Data in the toolbar marks them",
                        invalid,
                    ).format(count=invalid),
                )

    def invalid_cells(self) -> set[tuple[int, int]]:
        """Cells breaking their validation (cached until the next model change)."""
        if self._invalid is None:
            self._invalid = set(validation.invalid_cells(self.wb, self.sheet))
        return self._invalid

    # ---------------------------------------------------- sort and filter

    def filtered_columns(self, area: filters.Area) -> set[int]:
        """Columns of a filter area showing the filter icon (cached until the next layout
        change). Like the filtered rows, they do not follow every edit."""
        key = area.header, area.data
        if key not in self._filtered_columns:
            self._filtered_columns[key] = filters.filtered_columns(self.sheet, area)
        return self._filtered_columns[key]

    def execute_command(self, command: Command | None) -> None:
        """Commit a running edit, then execute command."""
        self._run_operation(None, None, lambda: command)

    def _open_filter(self, r: int, c: int) -> None:
        area = self.filter_area_at_header(r, c)
        if area is None or not self.allowed(Operation.FILTER):
            return
        rect = self.to_widget(*self.filter_button_rect(self.cell_rect(r, c)))
        self.filter_popover.open_for(self, area, c - area.data.left, rect)

    def sort_target(self) -> sheet_ops.SortTarget:
        return sheet_ops.sort_target(self.sheet, self.selection.range, self.selection.active)

    def sort_by_column(self, col: int, descending: bool) -> None:
        """Sort by a column of the table, filter area or data around the active cell."""
        if self.editing and not self.commit_edit():
            return  # the committed value may change the sort target
        target = self.sort_target()
        if not target.data.left <= col <= target.data.right:
            col = self.selection.active[1]
        built = []

        def build():
            built.append(sheet_ops.sort(self.sheet, target, [SortKey(col, descending)]))
            return built[0]

        if self._run_operation(Operation.SORT, target.data, build) is None and built:
            self.emit("message", _("Already sorted"))

    def toggle_filter(self) -> bool:
        """Filter buttons on/off for the table or range at the active cell."""
        on = self.filter_shown()

        def build():
            nonlocal on
            command, on = sheet_ops.toggle_filter(
                self.sheet, self.selection.range, self.selection.active
            )
            return command

        self._run_operation(
            Operation.FILTER_BUTTONS, self.protected_range(ProtectedCells.SELECTION), build
        )
        return on

    def filter_shown(self) -> bool:
        """Whether the active cell lies in a range with filter buttons."""
        area = filters.area_at(self.sheet, *self.selection.active) if self.sheet else None
        return area is not None and area.buttons

    def remove_links(self) -> None:
        self._run_operation(
            Operation.LINK,
            self.protected_range(ProtectedCells.SELECTION),
            lambda: sheet_ops.remove_links(self.sheet, self.selection.ranges),
        )

    def delete_notes(self) -> None:
        self._run_operation(
            Operation.NOTE,
            None,
            lambda: sheet_ops.delete_notes(self.sheet, self.selection.ranges),
        )

    # ------------------------------------------------- list validation

    def show_list(self) -> bool:
        """Pop up the active cell's list validation items; False if it has none."""
        rule = self.list_rule()
        if rule is None or self._detached:
            return False
        r, c = self.selection.active
        if not self.allowed(Operation.EDIT, Range.cell(r, c)):
            return True
        items = validation.list_items(self.wb, self.sheet, rule, r, c)
        if not items:
            self.emit("message", _("The list of allowed values is empty"))
            return True
        self._list_items, self._list_cell = items, (r, c)
        self.list_box.remove_all()
        current = self.sheet.value(r, c)
        selected = None
        for index, item in enumerate(items):
            text = format_value(item.value, item.number_format or "General", self.locale)
            self.list_box.append(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END))
            if (
                selected is None
                and current is not None
                and validation.same_value(current, item.value)
            ):
                selected = index
        x, y, w, h = self.merged_rect(r, c)
        self.list_scroll.set_size_request(max(int(w) + DROPDOWN, 120), -1)
        self.list_popover.set_pointing_to(self.to_widget(x, y, w, h))
        self.list_popover.popup()
        row = self.list_box.get_row_at_index(selected or 0)
        self.list_box.select_row(row)
        row.grab_focus()
        return True

    @Gtk.Template.Callback("on_list_activated")
    def _on_list_activated(self, _box, row):
        index, items = row.get_index(), self._list_items
        self.list_popover.popdown()  # clears _list_items
        if 0 <= index < len(items):
            r, c = self._list_cell
            self._run_operation(
                None, None, lambda: sheet_ops.pick_item(self.sheet, r, c, items[index])
            )
            self.emit("selection-changed")

    @Gtk.Template.Callback("on_list_closed")
    def _on_list_closed(self, _popover):
        self._list_items = []
        self.grab_focus()

    def on_model_changed(self, cs: ChangeSet) -> None:
        self.conditional.clear()
        self._invalid = None
        self._keep_drawing_valid()
        if cs.structure:
            self._filtered_columns.clear()
            self._update_extents()
            self.queue_allocate()
        self.queue_draw()

    def frozen_and_merged(self) -> tuple[bool, bool]:
        """Whether panes are frozen and whether the selection contains merged cells."""
        sheet = self.sheet
        frozen = bool(sheet.freeze_rows or sheet.freeze_cols)
        return frozen, bool(sheet.merges and sheet.merges_in(self.selection.range))

    def locked_and_unlocked(self) -> tuple[bool, bool]:
        parts = self.selection.ranges
        return (
            any(protection_checks.any_locked(self.sheet, part) for part in parts),
            any(protection_checks.any_unlocked(self.sheet, part) for part in parts),
        )

    def selection_stats(self) -> navigation.SelectionStats | None:
        return navigation.selection_stats(self.sheet, self.selection.ranges, self.locale)

    def filter_status(self) -> str:
        """Rows shown by the filter of the active cell ('' without one)."""
        area = filters.area_at(self.sheet, *self.selection.active)
        if area is None or not area.criteria:
            return ""
        shown, total = filters.row_counts(self.sheet, area)
        return ngettext("{shown} of {total} row", "{shown} of {total} rows", total).format(
            shown=shown, total=total
        )

    def active_cell_name(self) -> str:
        sel = self.selection.range
        single = sel.is_cell or sel == self.sheet.merge_at(*self.selection.active)
        if self._show_size and not single:
            return _("{rows}R × {cols}C").format(rows=sel.rows, cols=sel.cols)
        return cell_name(*self.selection.active)
