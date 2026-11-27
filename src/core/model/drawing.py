# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Objects drawn above the cells, as stored: pictures and charts.

As in Excel, the top-left corner is a cell plus px offset; the bottom-right is
another cell plus offset (two-cell anchor, grows with its rows/columns) or a px
size (one-cell anchor). `behavior` on row/column insert/delete:
  "move_and_size"  both corners follow their cells (Excel's default),
  "move"           moves with the top-left cell, size kept,
  "fixed"          anchor cells unchanged.
"""

from dataclasses import dataclass

from ..base.address import cell_name, parse_cell
from .chart import Chart
from .hyperlink import Hyperlink

BEHAVIORS = ("move_and_size", "move", "fixed")
NO_CROP = (0.0, 0.0, 0.0, 0.0)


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
    behavior: str = "move_and_size"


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
    chart: Chart | None = None  # instead of an image
    # fractions cut at left, top, right, bottom (Excel crop); anchor frames the rest
    crop: tuple[float, float, float, float] = NO_CROP
    rotation: float = 0.0  # degrees clockwise, around the frame's center
    link: Hyperlink | None = None
    flip_h: bool = False  # applied before rotation
    flip_v: bool = False
    border: tuple | None = None  # ("#rrggbb", width in px) around the frame


# --------------------------------------------------------- serialization


def anchor_to_dict(anchor: Anchor) -> dict:
    out = {"from": cell_name(anchor.start.row, anchor.start.col)}
    if anchor.start.dx or anchor.start.dy:
        out["from_offset"] = [anchor.start.dx, anchor.start.dy]
    if anchor.end is not None:
        out["to"] = cell_name(anchor.end.row, anchor.end.col)
        if anchor.end.dx or anchor.end.dy:
            out["to_offset"] = [anchor.end.dx, anchor.end.dy]
    else:
        out["size"] = list(anchor.size or (0.0, 0.0))
    if anchor.behavior != "move_and_size":
        out["behavior"] = anchor.behavior
    return out


def anchor_from_dict(data: dict) -> Anchor:
    def marker(cell_key: str, offset_key: str) -> Marker:
        r, c = parse_cell(data[cell_key])
        dx, dy = data.get(offset_key, (0.0, 0.0))
        return Marker(r, c, float(dx), float(dy))

    behavior = data.get("behavior", "move_and_size")
    if behavior not in BEHAVIORS:
        raise ValueError(f"unknown anchor behavior {behavior!r}")
    if "to" in data:
        return Anchor(marker("from", "from_offset"), marker("to", "to_offset"), None, behavior)
    w, h = data["size"]
    return Anchor(marker("from", "from_offset"), None, (float(w), float(h)), behavior)
