"""Objects drawn above the cells (GTK-free): pictures and charts.

As in Excel, the top-left corner is a cell plus px offset; the bottom-right is
another cell plus offset (two-cell anchor) or a px size (one-cell anchor), so
two-cell objects grow with their rows/columns. `behaviour` on row/column
insert/delete:
  "move_and_size"  both corners follow their cells (Excel's default),
  "move"           moves with the top-left cell, size kept,
  "fixed"          anchor cells unchanged.
"""

from dataclasses import dataclass, replace

from ..model.address import Axis, Range
from ..positioning.positions import move_list

BEHAVIOURS = ("move_and_size", "move", "fixed")
NO_CROP = (0.0, 0.0, 0.0, 0.0)
MAX_CROP = 0.95  # max left + right (top + bottom): keep >= 5 % of the image


@dataclass(frozen=True, slots=True)
class Marker:
    """Cell plus px offset from its top-left."""

    row: int
    col: int
    dx: float = 0.0
    dy: float = 0.0


@dataclass(frozen=True, slots=True)
class Anchor:
    start: Marker
    end: Marker | None = None  # two-cell anchor
    size: tuple[float, float] | None = None  # (width, height) in px without end
    behaviour: str = "move_and_size"


@dataclass(frozen=True, slots=True)
class Image:
    """Raw image file data (PNG, JPEG, GIF, SVG, …)."""

    data: bytes
    extension: str  # "png", "jpeg", …; used for file names in containers


@dataclass(frozen=True, slots=True)
class Drawing:
    anchor: Anchor
    image: Image | None = None
    name: str = ""
    alt_text: str = ""
    chart: object | None = None  # core.charts.Chart (instead of an image)
    # fractions cut at left, top, right, bottom (Excel crop); anchor frames the rest
    crop: tuple[float, float, float, float] = NO_CROP
    rotation: float = 0.0  # degrees clockwise, around the frame's centre
    link: object | None = None  # core.links.Link
    flip_h: bool = False  # applied before rotation
    flip_v: bool = False
    border: tuple | None = None  # ("#rrggbb", width in px) around the frame


_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"BM", "bmp"),
    (b"RIFF", "webp"),  # checked further in image_type
)


def image_type(data: bytes) -> str | None:
    """Extension sniffed from the data's first bytes; None if unknown."""
    head = data[:512]
    for signature, extension in _SIGNATURES:
        if head.startswith(signature):
            if extension == "webp" and head[8:12] != b"WEBP":
                continue
            return extension
    text = head.lstrip().lower()
    if text.startswith(b"<svg") or (text.startswith(b"<?xml") and b"<svg" in text):
        return "svg"
    return None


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
    """drawing with a new crop; the image keeps position and scale, the
    frame adapts."""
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
    anchor = anchored(sheet, nx, ny, nw, nh, drawing.anchor.behaviour)
    return replace(drawing, anchor=anchor, crop=crop)


def _marker_at(lines, along: float) -> tuple[int, float]:
    """(line index, px offset) for a px position along one axis."""
    index = lines.index_at(max(0.0, along))
    return index, along - lines.position(index)


def anchored(
    sheet, x: float, y: float, w: float, h: float, behaviour: str = "move_and_size"
) -> Anchor:
    """Two-cell anchor for a px rectangle."""
    r1, dy1 = _marker_at(sheet.rows, y)
    c1, dx1 = _marker_at(sheet.cols, x)
    r2, dy2 = _marker_at(sheet.rows, y + h)
    c2, dx2 = _marker_at(sheet.cols, x + w)
    return Anchor(Marker(r1, c1, dx1, dy1), Marker(r2, c2, dx2, dy2), None, behaviour)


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
        # the offset along the axis: dy for rows, dx for columns
        return replace(moved, **{"dy" if axis is Axis.ROW else "dx": 0.0})
    return marker


def _changed(drawing: Drawing, change, axis: Axis, index: int, count: int) -> Drawing:
    anchor = drawing.anchor
    if anchor.behaviour == "fixed":
        return drawing
    start = change(anchor.start, axis, index, count)
    end = anchor.end
    if end is not None:
        if anchor.behaviour == "move_and_size":
            end = change(end, axis, index, count)
        else:  # "move": end moves as far as start
            end = _shift(end, axis, _coord(start, axis) - _coord(anchor.start, axis))
    return replace(drawing, anchor=replace(anchor, start=start, end=end))


def insert_lines(drawings: list, axis: Axis, index: int, count: int) -> list:
    return [_changed(d, _inserted, axis, index, count) for d in drawings]


def delete_lines(drawings: list, axis: Axis, index: int, count: int) -> list:
    """Objects inside deleted lines are kept, collapsed (as in Excel)."""
    return [_changed(d, _deleted, axis, index, count) for d in drawings]


def move(
    src_items: list, src: Range, dst_items: list, drow: int, dcol: int, same_sheet: bool
) -> tuple[list, list]:
    """Move non-fixed objects whose top-left cell is in src by (drow, dcol).
    Returns new (source, destination) lists (identical when same_sheet)."""

    def moves(d) -> bool:
        start = d.anchor.start
        return src.contains(start.row, start.col) and d.anchor.behaviour != "fixed"

    def shift(d):
        a = d.anchor
        start = replace(a.start, row=a.start.row + drow, col=a.start.col + dcol)
        end = a.end and replace(a.end, row=a.end.row + drow, col=a.end.col + dcol)
        return replace(d, anchor=replace(a, start=start, end=end))

    return move_list(src_items, src, dst_items, drow, dcol, same_sheet, moves=moves, shift=shift)


# --------------------------------------------------------- serialisation


def anchor_to_dict(anchor: Anchor) -> dict:
    from ..model.address import cell_name

    out = {"from": cell_name(anchor.start.row, anchor.start.col)}
    if anchor.start.dx or anchor.start.dy:
        out["from_offset"] = [anchor.start.dx, anchor.start.dy]
    if anchor.end is not None:
        out["to"] = cell_name(anchor.end.row, anchor.end.col)
        if anchor.end.dx or anchor.end.dy:
            out["to_offset"] = [anchor.end.dx, anchor.end.dy]
    else:
        out["size"] = list(anchor.size or (0.0, 0.0))
    if anchor.behaviour != "move_and_size":
        out["behaviour"] = anchor.behaviour
    return out


def anchor_from_dict(data: dict) -> Anchor:
    from ..model.address import parse_cell

    def marker(cell_key: str, offset_key: str) -> Marker:
        r, c = parse_cell(data[cell_key])
        dx, dy = data.get(offset_key, (0.0, 0.0))
        return Marker(r, c, float(dx), float(dy))

    behaviour = data.get("behaviour", "move_and_size")
    if behaviour not in BEHAVIOURS:
        raise ValueError(f"unknown anchor behaviour {behaviour!r}")
    if "to" in data:
        return Anchor(marker("from", "from_offset"), marker("to", "to_offset"), None, behaviour)
    w, h = data["size"]
    return Anchor(marker("from", "from_offset"), None, (float(w), float(h)), behaviour)
