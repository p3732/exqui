# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""GridView mixin for pictures and charts over the cells: drawing per pane, selecting,
moving/resizing/cropping, inserting, clipboard."""

import math
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol

from gi.repository import Gdk, GLib, GObject, Graphene

from ...core.base.address import Range
from ...core.editing.commands import SetDrawings
from ...core.editing.preview import PREVIEW_TIMEOUT
from ...core.features import anchoring, chart_series
from ...core.model.drawing import Anchor, Drawing, Image
from ...core.model.operations import Operation
from ..paint import chart_drawing, images
from .modes import DragMode

if TYPE_CHECKING:
    from ...core.editing.clipboard import ClipboardState
    from ...core.editing.document import Document
    from ...core.editing.selection import Selection
    from ...core.model.sheet import Sheet
    from ...core.model.workbook import Workbook

HANDLE = 8  # px size of the resize handles
MIN_SIZE = 4.0
MAX_INSERT_WIDTH = 640  # inserted pictures larger than this are scaled down
CHART_WIDTH, CHART_HEIGHT = 480.0, 288.0  # size of new charts
# handle -> which edges it moves: (left, top, right, bottom)
_HANDLES = {
    "nw": (1, 1, 0, 0),
    "n": (0, 1, 0, 0),
    "ne": (0, 1, 1, 0),
    "e": (0, 0, 1, 0),
    "se": (0, 0, 1, 1),
    "s": (0, 0, 0, 1),
    "sw": (1, 0, 0, 1),
    "w": (1, 0, 0, 0),
}
_CURSORS = {
    "nw": "nw-resize",
    "se": "se-resize",
    "ne": "ne-resize",
    "sw": "sw-resize",
    "n": "n-resize",
    "s": "s-resize",
    "e": "e-resize",
    "w": "w-resize",
}


class GridDrawingsHost(Protocol):
    """What GridDrawingsMixin needs from its host beyond Gtk.Widget."""

    sheet: Sheet
    doc: Document
    wb: Workbook
    selection: Selection
    drawing: int | None  # selected index in sheet.drawings
    cropping: int | None  # index of the picture in crop mode
    clipboard_state: ClipboardState | None  # GridView class attribute
    _drag: dict | None
    _spans: Callable[[], tuple]
    col_x: Callable[[int], float]
    row_y: Callable[[int], float]
    allowed: Callable[..., bool]
    _frozen_size: Callable[[], tuple[float, float]]
    _hadj: object  # Gtk.Adjustment
    _selection_changed: Callable[..., None]


def _rotate(x: float, y: float, cx: float, cy: float, degrees: float) -> tuple[float, float]:
    """(x, y) turned by degrees (clockwise on screen) around (cx, cy)."""
    a = math.radians(degrees)
    dx, dy = x - cx, y - cy
    return cx + dx * math.cos(a) - dy * math.sin(a), cy + dx * math.sin(a) + dy * math.cos(a)


def _rect(x, y, w, h) -> Graphene.Rect:
    r = Graphene.Rect()
    r.init(x, y, w, h)
    return r


class GridDrawingsMixin:
    # ------------------------------------------------------------ geometry

    def _offset_at(self, x: float, y: float) -> tuple[float, float] | None:
        """Widget minus sheet px in the (frozen or scrolled) pane at (x, y)."""
        row_spans, col_spans = self._spans()
        ox = oy = None
        for c0, _c1, cx0, cx1 in col_spans:
            if cx0 <= x < cx1:
                ox = self.col_x(c0) - self.sheet.cols.position(c0)
        for r0, _r1, cy0, cy1 in row_spans:
            if cy0 <= y < cy1:
                oy = self.row_y(r0) - self.sheet.rows.position(r0)
        return None if ox is None or oy is None else (ox, oy)

    def drawing_rect(self, index: int) -> tuple[float, float, float, float]:
        """Sheet px of a picture, or the preview while it is dragged."""
        drag = self._drag
        if drag and drag.get("mode") == DragMode.DRAWING and drag["index"] == index:
            return drag["rect"]
        return anchoring.rect(self.sheet, self.sheet.drawings[index].anchor)

    def _local(self, index: int, sx: float, sy: float) -> tuple[float, float]:
        """Sheet point (sx, sy) in the unrotated frame of a rotated picture."""
        d = self.sheet.drawings[index]
        if not d.rotation or d.chart is not None:
            return sx, sy
        x, y, w, h = self.drawing_rect(index)
        return _rotate(sx, sy, x + w / 2, y + h / 2, -d.rotation)

    def drawing_at(self, x: float, y: float) -> tuple[int, str | None] | None:
        """(index, handle or None) of the topmost picture at widget (x, y), honoring rotation."""
        offset = self._offset_at(x, y) if self.sheet.drawings else None
        if offset is None:
            return None
        sx, sy = x - offset[0], y - offset[1]
        if self.drawing is not None and self.drawing < len(self.sheet.drawings):
            lx, ly = self._local(self.drawing, sx, sy)
            handle = self._handle_at(self.drawing_rect(self.drawing), lx, ly)
            if handle is not None:
                return self.drawing, handle
        for index in range(len(self.sheet.drawings) - 1, -1, -1):
            dx, dy, w, h = self.drawing_rect(index)
            lx, ly = self._local(index, sx, sy)
            if dx <= lx <= dx + w and dy <= ly <= dy + h and w > 0 and h > 0:
                return index, None
        return None

    @staticmethod
    def _handles(rect) -> dict[str, tuple[float, float]]:
        x, y, w, h = rect
        return {
            "nw": (x, y),
            "n": (x + w / 2, y),
            "ne": (x + w, y),
            "e": (x + w, y + h / 2),
            "se": (x + w, y + h),
            "s": (x + w / 2, y + h),
            "sw": (x, y + h),
            "w": (x, y + h / 2),
        }

    def _handle_at(self, rect, sx: float, sy: float) -> str | None:
        for name, (hx, hy) in self._handles(rect).items():
            if abs(sx - hx) <= HANDLE and abs(sy - hy) <= HANDLE:
                return name
        return None

    def drawing_cursor(self, x: float, y: float) -> str | None:
        hit = self.drawing_at(x, y)
        if hit is None:
            return None
        return _CURSORS[hit[1]] if hit[1] else "move"

    # ------------------------------------------------------------- drawing

    def _draw_drawings(self, snapshot, region: Range, accent) -> None:
        """Pictures over one pane (caller clips), the selected one framed."""
        sheet = self.sheet
        ox = self.col_x(region.left) - sheet.cols.position(region.left)
        oy = self.row_y(region.top) - sheet.rows.position(region.top)
        for index, d in enumerate(sheet.drawings):
            x, y, w, h = self.drawing_rect(index)
            if w <= 0 or h <= 0:
                continue
            area = _rect(x + ox, y + oy, w, h)
            if d.chart is not None:
                self._draw_chart(snapshot, d.chart, area, x + ox, y + oy, w, h)
                if index == self.drawing:
                    self._draw_selected(snapshot, (x + ox, y + oy, w, h), accent)
                continue
            snapshot.save()
            cx, cy = x + ox + w / 2, y + oy + h / 2
            if d.rotation:  # around the frame's center, like Excel
                snapshot.translate(Graphene.Point().init(cx, cy))
                snapshot.rotate(d.rotation)
                snapshot.translate(Graphene.Point().init(-cx, -cy))
            tex = images.texture(d.image) if d.image is not None else None
            if tex is not None:
                drag = self._drag
                crop = d.crop
                if drag and drag.get("mode") == DragMode.DRAWING and drag["index"] == index:
                    crop = drag["crop"]  # the preview while cropping
                full = anchoring.image_rect(x + ox, y + oy, w, h, crop)
                flip = (-1 if d.flip_h else 1, -1 if d.flip_v else 1)
                if self.cropping == index:  # the parts cut away, faded
                    snapshot.push_opacity(0.3)
                    self._append_flipped(snapshot, tex, full, (cx, cy), flip)
                    snapshot.pop()
                snapshot.push_clip(area)  # the cropped part of the image
                self._append_flipped(snapshot, tex, full, (cx, cy), flip)
                snapshot.pop()
            else:  # unreadable image data: a gray box
                gray = Gdk.RGBA()
                gray.parse("rgba(128,128,128,0.3)")
                snapshot.append_color(gray, area)
            if d.border is not None:  # inside the frame
                color = Gdk.RGBA()
                color.parse(d.border[0])
                bw = min(max(0.5, d.border[1]), w / 2, h / 2)
                fx, fy = x + ox, y + oy
                for edge in (
                    (fx, fy, w, bw),
                    (fx, fy + h - bw, w, bw),
                    (fx, fy, bw, h),
                    (fx + w - bw, fy, bw, h),
                ):
                    snapshot.append_color(color, _rect(*edge))
            if index == self.drawing:
                self._draw_selected(snapshot, (x + ox, y + oy, w, h), accent)
            snapshot.restore()

    @staticmethod
    def _append_flipped(snapshot, tex, full, center, flip) -> None:
        snapshot.save()
        if flip != (1, 1):  # mirrored inside the frame
            snapshot.translate(Graphene.Point().init(*center))
            snapshot.scale(*flip)
            snapshot.translate(Graphene.Point().init(-center[0], -center[1]))
        snapshot.append_texture(tex, _rect(*full))
        snapshot.restore()

    def _draw_chart(self, snapshot, chart, area, x, y, w, h) -> None:
        cr = snapshot.append_cairo(area)
        cr.translate(x, y)
        chart_drawing.draw_for_widget(cr, self, self.wb, self.sheet, chart, w, h, self.locale)

    def _draw_selected(self, snapshot, rect, accent) -> None:
        x, y, w, h = rect
        for edge in (
            (x, y, w, 2),
            (x, y + h - 2, w, 2),
            (x, y, 2, h),
            (x + w - 2, y, 2, h),
        ):
            snapshot.append_color(accent, _rect(*edge))
        white = Gdk.RGBA()
        white.parse("white")
        for hx, hy in self._handles(rect).values():
            snapshot.append_color(accent, _rect(hx - HANDLE / 2, hy - HANDLE / 2, HANDLE, HANDLE))
            snapshot.append_color(
                white,
                _rect(hx - HANDLE / 2 + 2, hy - HANDLE / 2 + 2, HANDLE - 4, HANDLE - 4),
            )

    # ----------------------------------------------------------- selection

    def select_drawing(self, index: int | None) -> None:
        if index != self.drawing:
            self.cropping = None
            self.drawing = index
            self.queue_draw()
            self.emit("drawing-selected")

    def selected_drawing(self) -> Drawing | None:
        index = self.drawing
        if index is None or index >= len(self.sheet.drawings):
            return None
        return self.sheet.drawings[index]

    def _keep_drawing_valid(self) -> None:
        if self.drawing is not None and self.drawing >= len(self.sheet.drawings):
            self.select_drawing(None)

    # --------------------------------------------------- mouse and keyboard

    def press_drawing(self, x: float, y: float, n_press: int = 1) -> bool:
        """Select and start dragging the picture at (x, y); double-click edits a chart.
        False if none there."""
        hit = self.drawing_at(x, y)
        if hit is None:
            if self.drawing is not None:
                self.select_drawing(None)
            return False
        index, handle = hit
        self.select_drawing(index)
        if n_press == 2 and self.sheet.drawings[index].chart is not None:
            self.activate_action("win.edit-chart", None)
            return True
        d = self.sheet.drawings[index]
        if self.cropping is not None and self.cropping != index:
            self.cropping = None  # another picture ends cropping
        start = anchoring.rect(self.sheet, d.anchor)
        self._drag = {
            "mode": DragMode.DRAWING,
            "index": index,
            "handle": handle,
            "start": start,
            "rect": start,
            "rotation": d.rotation if d.chart is None else 0.0,
            "crop": d.crop,
            "cropping": self.cropping == index,
            "image": anchoring.image_rect(*start, d.crop),  # fixed while cropping
        }
        return True

    def drag_drawing(self, dx: float, dy: float, keep_ratio: bool) -> None:
        drag = self._drag
        x, y, w, h = drag["start"]
        handle = drag["handle"]
        if handle is None:
            if not drag["cropping"]:  # while cropping the picture stays
                drag["rect"] = (max(0.0, x + dx), max(0.0, y + dy), w, h)
            self.queue_draw()
            return
        angle = drag["rotation"]
        # mouse movement in the picture's unrotated frame
        ldx, ldy = _rotate(dx, dy, 0.0, 0.0, -angle) if angle else (dx, dy)
        left, top, right, bottom = _HANDLES[handle]
        nx = x + ldx * left
        ny = y + ldy * top
        nw = max(MIN_SIZE, w + ldx * (right - left))
        nh = max(MIN_SIZE, h + ldy * (bottom - top))
        if drag["cropping"]:
            # the edges stay on the image, which does not move
            fx, fy, fw, fh = drag["image"]
            x0, y0 = (
                max(fx, min(nx, x + w - MIN_SIZE)),
                max(fy, min(ny, y + h - MIN_SIZE)),
            )
            x1 = min(fx + fw, max(nx + nw, x0 + MIN_SIZE)) if right else x + w
            y1 = min(fy + fh, max(ny + nh, y0 + MIN_SIZE)) if bottom else y + h
            x0 = x0 if left else x
            y0 = y0 if top else y
            nx, ny, nw, nh = x0, y0, x1 - x0, y1 - y0
            drag["crop"] = (
                (nx - fx) / fw,
                (ny - fy) / fh,
                (fx + fw - nx - nw) / fw,
                (fy + fh - ny - nh) / fh,
            )
        elif keep_ratio and w > 0 and h > 0 and (left or right) and (top or bottom):
            scale = max(nw / w, nh / h)
            nw, nh = w * scale, h * scale
            nx = x + w - nw if left else x
            ny = y + h - nh if top else y
        if angle:
            # keep the unmoved edges where they are on screen: the new frame's
            # center is the old one plus the (turned) shift of the center
            cx, cy = x + w / 2, y + h / 2
            ox, oy = _rotate(nx + nw / 2 - cx, ny + nh / 2 - cy, 0.0, 0.0, angle)
            nx, ny = cx + ox - nw / 2, cy + oy - nh / 2
        drag["rect"] = (max(0.0, nx), max(0.0, ny), nw, nh)
        self.queue_draw()

    def end_drawing_drag(self, drag: dict) -> None:
        if drag["rect"] != drag["start"]:
            if drag["cropping"]:
                self._crop_to(drag["index"], drag["rect"], drag["crop"])
            else:
                label = _("Move Picture") if drag["handle"] is None else _("Resize Picture")
                self.place_drawing(drag["index"], drag["rect"], label)
        self.queue_draw()

    def _crop_to(self, index: int, rect, crop) -> None:
        if not self.allowed(Operation.DRAWING):
            return
        d = self.sheet.drawings[index]
        crop = tuple(min(anchoring.MAX_CROP, max(0.0, v)) for v in crop)
        anchor = anchoring.anchored(self.sheet, *rect, d.anchor.behavior)
        changed = list(self.sheet.drawings)
        changed[index] = replace(d, anchor=anchor, crop=crop)
        self.doc.execute(SetDrawings(self.sheet, changed, _("Crop Picture")))

    def start_cropping(self) -> None:
        """Enter crop mode (handle drags crop) for the selected picture."""
        d = self.selected_drawing()
        if d is not None and d.image is not None and self.allowed(Operation.DRAWING):
            self.cropping = self.drawing
            self.queue_draw()

    def place_drawing(self, index: int, rect, label: str, preview: bool = False) -> None:
        """Re-anchor a picture at a px rectangle, keeping its anchor kind. `preview`: one undo
        step for this and the next calls for the picture."""
        if not self.allowed(Operation.DRAWING):
            return

        def build() -> SetDrawings | None:
            d = self.sheet.drawings[index]
            old = anchoring.rect(self.sheet, d.anchor)
            # moving back and forth may not restore fractions exactly
            if all(abs(a - b) < 0.01 for a, b in zip(rect, old, strict=True)):
                return None
            x, y, w, h = rect
            new = anchoring.anchored(self.sheet, x, y, w, h, d.anchor.behavior)
            if d.anchor.end is None:  # one-cell anchor: a size, no end cell
                new = Anchor(new.start, None, (w, h), d.anchor.behavior)
            changed = list(self.sheet.drawings)
            changed[index] = replace(d, anchor=new)
            return SetDrawings(self.sheet, changed, label)

        if preview:
            self.doc.preview.show(build, (self.sheet, "drawing", index), PREVIEW_TIMEOUT)
        elif (command := build()) is not None:
            self.doc.execute(command)

    def drawing_key(self, keyval: int, state) -> bool:
        """Keys while a picture is selected: arrows nudge (Ctrl: 10 px), Delete removes,
        Escape returns to the cells."""
        if self.selected_drawing() is None:
            return False
        step = 10.0 if state & Gdk.ModifierType.CONTROL_MASK else 1.0
        nudges = {
            Gdk.KEY_Left: (-step, 0),
            Gdk.KEY_Right: (step, 0),
            Gdk.KEY_Up: (0, -step),
            Gdk.KEY_Down: (0, step),
        }
        if keyval in nudges:
            x, y, w, h = anchoring.rect(self.sheet, self.selected_drawing().anchor)
            ddx, ddy = nudges[keyval]
            self.place_drawing(
                self.drawing,
                (max(0.0, x + ddx), max(0.0, y + ddy), w, h),
                _("Move Picture"),
                preview=True,
            )
            return True
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete, Gdk.KEY_BackSpace):
            self.delete_drawing()
            return True
        if self.cropping is not None and keyval in (
            Gdk.KEY_Escape,
            Gdk.KEY_Return,
            Gdk.KEY_KP_Enter,
        ):
            self.cropping = None  # the picture stays selected
            self.queue_draw()
            return True
        if keyval == Gdk.KEY_Escape:
            self.select_drawing(None)
            return True
        return False

    # -------------------------------------------------------------- actions

    def _set_drawings(self, changed: list, label: str, select: int | None) -> None:
        if not self.allowed(Operation.DRAWING):
            return
        self.doc.execute(SetDrawings(self.sheet, changed, label))
        if select == self.drawing:  # the same picture, changed (e.g. its link)
            self.emit("drawing-selected")
        self.select_drawing(select)

    def delete_drawing(self) -> None:
        if self.selected_drawing() is None:
            return
        changed = list(self.sheet.drawings)
        del changed[self.drawing]
        self._set_drawings(changed, _("Delete Picture"), None)

    def reorder_drawing(self, to_front: bool) -> None:
        d = self.selected_drawing()
        if d is None:
            return
        changed = [x for i, x in enumerate(self.sheet.drawings) if i != self.drawing]
        if to_front:
            changed.append(d)
        else:
            changed.insert(0, d)
        label = _("Bring to Front") if to_front else _("Send to Back")
        self._set_drawings(changed, label, len(changed) - 1 if to_front else 0)

    def reset_drawing_size(self) -> None:
        """Natural size of the picture's cropped part."""
        d = self.selected_drawing()
        size = images.natural_size(d.image) if d is not None and d.image else None
        if size is None:
            return
        x, y, _w, _h = anchoring.rect(self.sheet, d.anchor)
        left, top, right, bottom = d.crop
        w, h = float(size[0]) * (1 - left - right), float(size[1]) * (1 - top - bottom)
        self.place_drawing(self.drawing, (x, y, w, h), _("Reset Size"))

    def _change_picture(self, change, label: str, pictures_only: bool = True) -> None:
        """Replace the selected drawing by change(drawing) as one undo step; pictures_only:
        charts stay unchanged."""
        d = self.selected_drawing()
        if d is None or (pictures_only and d.image is None):
            return
        new = change(d)
        if new != d:
            changed = list(self.sheet.drawings)
            changed[self.drawing] = new
            self._set_drawings(changed, label, self.drawing)

    def rotate_drawing(self, degrees: float) -> None:
        self._change_picture(
            lambda d: replace(d, rotation=(d.rotation + degrees) % 360),
            _("Rotate Picture"),
        )

    def crop_drawing(self, crop) -> None:
        self._change_picture(lambda d: anchoring.cropped(self.sheet, d, crop), _("Crop Picture"))

    def flip_drawing(self, horizontal: bool) -> None:
        if horizontal:
            self._change_picture(lambda d: replace(d, flip_h=not d.flip_h), _("Flip Picture"))
        else:
            self._change_picture(lambda d: replace(d, flip_v=not d.flip_v), _("Flip Picture"))

    def set_drawing_border(self, border) -> None:
        self._change_picture(lambda d: replace(d, border=border), _("Picture Border"))

    def set_drawing_link(self, link) -> None:
        self._change_picture(lambda d: replace(d, link=link), _("Picture Link"))

    def set_drawing_alt_text(self, text: str) -> None:
        """Pictures and charts."""
        self._change_picture(lambda d: replace(d, alt_text=text), _("Alt Text"), False)

    def insert_image(self, image: Image, name: str = "", alt_text: str = "") -> bool:
        """Add a picture at the active cell, scaled down if very wide; False if unreadable."""
        size = images.natural_size(image)
        if size is None:
            return False
        w, h = float(size[0]), float(size[1])
        if w > MAX_INSERT_WIDTH:
            w, h = MAX_INSERT_WIDTH, h * MAX_INSERT_WIDTH / w
        r, c = self.selection.active
        x, y = self.sheet.cols.position(c), self.sheet.rows.position(r)
        anchor = anchoring.anchored(self.sheet, x, y, w, h)
        existing = {d.name for d in self.sheet.drawings}
        n = len(self.sheet.drawings) + 1
        while not name and f"Picture {n}" in existing:
            n += 1
        drawing = Drawing(anchor, image, name or f"Picture {n}", alt_text)
        changed = [*self.sheet.drawings, drawing]
        self._set_drawings(changed, _("Insert Picture"), len(changed) - 1)
        return True

    def insert_chart(self, chart, data: Range | None = None) -> None:
        """Add a chart beside its data (else at the active cell) and select it."""
        sheet = self.sheet
        if data is not None:
            x, y = sheet.cols.position(data.right + 2), sheet.rows.position(data.top)
        else:
            r, c = self.selection.active
            x, y = sheet.cols.position(c), sheet.rows.position(r)
        anchor = anchoring.anchored(sheet, x, y, CHART_WIDTH, CHART_HEIGHT)
        existing = {d.name for d in sheet.drawings}
        n = 1 + sum(1 for d in sheet.drawings if d.chart is not None)
        while f"Chart {n}" in existing:
            n += 1
        changed = [*sheet.drawings, Drawing(anchor, None, f"Chart {n}", chart=chart)]
        self._set_drawings(changed, _("Insert Chart"), len(changed) - 1)

    def edit_chart(self, index: int, chart) -> None:
        """Changes shortly after one another are one undo step."""
        if not self.allowed(Operation.DRAWING):
            return

        def build() -> SetDrawings | None:
            changed = list(self.sheet.drawings)
            if changed[index].chart == chart:
                return None
            changed[index] = replace(changed[index], chart=chart)
            return SetDrawings(self.sheet, changed, _("Edit Chart"))

        self.doc.preview.show(build, (self.sheet, "chart", index), PREVIEW_TIMEOUT)

    def scroll_to_drawing(self) -> None:
        """Scroll sideways to show the selected picture, at least its left edge."""
        x, _y, w, _h = self.drawing_rect(self.drawing)
        left = x - self._frozen_size()[0]
        value, page = self._hadj.get_value(), self._hadj.get_page_size()
        if left < value:
            self._hadj.set_value(left)
        elif left + w > value + page:
            self._hadj.set_value(min(left, left + w - page))

    # ------------------------------------------------------------ clipboard

    def copy_drawing(self, cut: bool) -> Drawing | None:
        """Copy (or cut) the selected picture, its image to the system clipboard. Returns the
        picture; None if none is selected or cutting is not allowed."""
        d = self.selected_drawing()
        if d is None or (cut and not self.allowed(Operation.DRAWING)):
            return None
        if d.chart is not None:  # charts: rendered as they are shown
            _x, _y, w, h = anchoring.rect(self.sheet, d.anchor)
            font = self.get_pango_context().get_font_description()
            shown = chart_series.data(self.wb, self.sheet, d.chart, self.locale)
            tex = chart_drawing.texture(d.chart, shown, w, h, font, self.locale)
        else:
            tex = images.texture(d.image) if d.image is not None else None
        if tex is not None:
            # as plain GdkTexture (not a subclass) so GTK offers image formats like image/png
            value = GObject.Value()
            value.init(Gdk.Texture)
            value.set_object(tex)
            self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(value))
        if cut:
            self.delete_drawing()
        return d

    def paste_drawing(self) -> bool:
        """Paste our own picture, or an external image if the clipboard has no text.
        False: paste text instead."""
        gdk_clipboard = self.get_clipboard()
        own = self.clipboard_state.drawing if self.clipboard_state is not None else None
        if own is not None and gdk_clipboard.is_local():
            x = self.sheet.cols.position(self.selection.active[1])
            y = self.sheet.rows.position(self.selection.active[0])
            _x, _y, w, h = anchoring.rect(self.sheet, own.anchor)
            anchor = anchoring.anchored(self.sheet, x, y, w, h, own.anchor.behavior)
            changed = [*self.sheet.drawings, replace(own, anchor=anchor)]
            self._set_drawings(changed, _("Paste Picture"), len(changed) - 1)
            return True
        formats = gdk_clipboard.get_formats()
        if formats.contain_gtype(Gdk.Texture) and not formats.contain_mime_type("text/plain"):
            gdk_clipboard.read_texture_async(None, self._on_paste_texture)
            return True
        return False

    def _on_paste_texture(self, clipboard, result):
        try:
            tex = clipboard.read_texture_finish(result)
        except GLib.Error as e:
            self.emit("message", _("Cannot paste: {error}").format(error=e.message))
            return
        if tex is not None:
            self.insert_image(images.png_image(tex))
