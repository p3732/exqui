# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Objects drawn above the cells: pictures and charts.

As in Excel, top-left is a cell plus px offset; bottom-right another cell plus
offset (two-cell anchor) or a px size (one-cell anchor), so two-cell objects
grow with their rows/columns. `behavior` on row/column insert/delete:
  "move_and_size"  both corners follow their cells (Excel's default),
  "move"           moves with the top-left cell, size kept,
  "fixed"          anchor cells unchanged.
"""

from dataclasses import replace

from ..base.address import Axis, Range
from ..model.drawing import Anchor, Drawing, Marker
from ..model.positions import move_list

MAX_CROP = 0.95  # max left + right (top + bottom): keep >= 5 % of the image


# ------------------------------------------------------------ geometry


def _point(sheet, marker: Marker) -> tuple[float, float]:
    return sheet.cols.position(marker.col) + marker.dx, sheet.rows.position(marker.row) + marker.dy


def rect(sheet, anchor: Anchor) -> tuple[float, float, float, float]:
    """(x, y, width, height) in px from the sheet's top-left."""
    x, y = _point(sheet, anchor.start)
    if anchor.end is not None:
        x2, y2 = _point(sheet, anchor.end)
        return x, y, max(0.0, x2 - x), max(0.0, y2 - y)
    w, h = anchor.size or (0.0, 0.0)
    return x, y, w, h


def image_rect(x: float, y: float, w: float, h: float, crop) -> tuple[float, float, float, float]:
    """Rect of the uncropped image for frame (x, y, w, h)."""
    left, top, right, bottom = crop
    fw = w / max(1 - MAX_CROP, 1 - left - right)
    fh = h / max(1 - MAX_CROP, 1 - top - bottom)
    return x - left * fw, y - top * fh, fw, fh


def cropped(sheet, drawing: Drawing, crop) -> Drawing:
    """drawing with a new crop; image keeps position and scale, frame
    adapts."""
    left, top, right, bottom = (min(MAX_CROP, max(0.0, float(v))) for v in crop)
    if left + right > MAX_CROP:
        right = MAX_CROP - left
    if top + bottom > MAX_CROP:
        bottom = MAX_CROP - top
    crop = (left, top, right, bottom)
    x, y, w, h = rect(sheet, drawing.anchor)
    fx, fy, fw, fh = image_rect(x, y, w, h, drawing.crop)
    nx, ny = max(0.0, fx + left * fw), max(0.0, fy + top * fh)
    nw, nh = fw * (1 - left - right), fh * (1 - top - bottom)
    anchor = anchored(sheet, nx, ny, nw, nh, drawing.anchor.behavior)
    return replace(drawing, anchor=anchor, crop=crop)


def _marker_at(lines, along: float) -> tuple[int, float]:
    """(line index, px offset) for a px position along one axis."""
    index = lines.index_at(max(0.0, along))
    return index, along - lines.position(index)


def anchored(
    sheet, x: float, y: float, w: float, h: float, behavior: str = "move_and_size"
) -> Anchor:
    """Two-cell anchor for a px rectangle."""
    r1, dy1 = _marker_at(sheet.rows, y)
    c1, dx1 = _marker_at(sheet.cols, x)
    r2, dy2 = _marker_at(sheet.rows, y + h)
    c2, dx2 = _marker_at(sheet.cols, x + w)
    return Anchor(Marker(r1, c1, dx1, dy1), Marker(r2, c2, dx2, dy2), None, behavior)


# ------------------------------------------- rows/columns and cut + paste


def _coord(marker: Marker, axis: Axis) -> int:
    return axis.pick(marker.row, marker.col)


def _shift(marker: Marker, axis: Axis, delta: int) -> Marker:
    return axis.with_coord(marker, min(axis.limit - 1, max(0, _coord(marker, axis) + delta)))


def _inserted(marker: Marker, axis: Axis, index: int, count: int) -> Marker:
    return _shift(marker, axis, count) if _coord(marker, axis) >= index else marker


def _deleted(marker: Marker, axis: Axis, index: int, count: int) -> Marker:
    """Corners in deleted lines move to the next line, offset 0."""
    x = _coord(marker, axis)
    if x >= index + count:
        return _shift(marker, axis, -count)
    if x >= index:
        moved = _shift(marker, axis, index - x)
        return replace(moved, **{"dy" if axis is Axis.ROW else "dx": 0.0})
    return marker


def _changed(drawing: Drawing, change, axis: Axis, index: int, count: int) -> Drawing:
    anchor = drawing.anchor
    if anchor.behavior == "fixed":
        return drawing
    start = change(anchor.start, axis, index, count)
    end = anchor.end
    if end is not None:
        if anchor.behavior == "move_and_size":
            end = change(end, axis, index, count)
        else:  # "move": end moves as far as start
            end = _shift(end, axis, _coord(start, axis) - _coord(anchor.start, axis))
    return replace(drawing, anchor=replace(anchor, start=start, end=end))


def insert_lines(drawings: list, axis: Axis, index: int, count: int) -> list:
    return [_changed(d, _inserted, axis, index, count) for d in drawings]


def delete_lines(drawings: list, axis: Axis, index: int, count: int) -> list:
    """Objects inside deleted lines kept, collapsed (as in Excel)."""
    return [_changed(d, _deleted, axis, index, count) for d in drawings]


def move(
    src_items: list, src: Range, dst_items: list, drow: int, dcol: int, same_sheet: bool
) -> tuple[list, list]:
    """Move non-fixed objects whose top-left cell is in src by (drow, dcol)
    -> new (source, destination) lists (identical when same_sheet)."""

    def moves(d) -> bool:
        start = d.anchor.start
        return src.contains(start.row, start.col) and d.anchor.behavior != "fixed"

    def shift(d):
        a = d.anchor
        start = replace(a.start, row=a.start.row + drow, col=a.start.col + dcol)
        end = a.end and replace(a.end, row=a.end.row + drow, col=a.end.col + dcol)
        return replace(d, anchor=replace(a, start=start, end=end))

    return move_list(src_items, src, dst_items, drow, dcol, same_sheet, moves=moves, shift=shift)
