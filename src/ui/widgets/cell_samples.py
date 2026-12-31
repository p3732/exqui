# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from collections.abc import Iterator

from gi.repository import Graphene, Gtk

from ...core.model.sheet import (
    DEFAULT_COL_WIDTH,
    DEFAULT_ROW_HEIGHT,
    DEFAULT_STYLE,
    Cell,
    Sheet,
)
from ...core.text.formatting import format_value
from ..paint.cells import PlacedText, place_cell_text
from ..paint.sheet_plan import text_color
from ..util import color_conversion


def _rect(x: float, y: float, w: float, h: float) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


class CellSamples(Gtk.Widget):
    """Values in a number format, drawn as cells of a grid column."""

    __gtype_name__ = "ExquiCellSamples"

    WIDTH = 2 * DEFAULT_COL_WIDTH  # room for a long date
    GRID_ALPHA = 0.12  # as in the grid

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._sheet = Sheet("")
        self._cells: list[Cell] = []
        self._locale = None

    def show_values(self, values, number_format: str, loc) -> None:
        """Raises an exception if the format cannot be used."""
        style = DEFAULT_STYLE.with_(number_format=number_format)
        texts = [format_value(value, number_format, loc) for value in values]
        self._cells = [Cell(value=value, style=style) for value in values]
        self._locale = loc
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION], ["\n".join(texts)])
        self.queue_resize()

    def placed(self) -> Iterator[tuple[PlacedText, Cell]]:
        for row, cell in enumerate(self._cells):
            text = place_cell_text(
                self.create_pango_layout,
                self._sheet,
                row,
                0,
                cell,
                0,
                row * DEFAULT_ROW_HEIGHT,
                self.get_width(),
                DEFAULT_ROW_HEIGHT,
                0,
                self._locale,
                overflow=False,
            )
            if text is not None:
                yield text, cell

    def do_measure(self, orientation, _for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            size = self.WIDTH
        else:
            size = len(self._cells) * DEFAULT_ROW_HEIGHT
        return size, size, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        color = self.get_color()
        line_color = color.copy()
        line_color.alpha *= self.GRID_ALPHA
        for x in (0, width - 1):
            snapshot.append_color(line_color, _rect(x, 0, 1, height))
        for i in range(len(self._cells) + 1):
            y = min(i * DEFAULT_ROW_HEIGHT, height - 1)
            snapshot.append_color(line_color, _rect(0, y, width, 1))
        for text, cell in self.placed():
            snapshot.push_clip(_rect(*text.clip))
            snapshot.save()
            snapshot.translate(Graphene.Point().init(text.x, text.y))
            snapshot.append_layout(text.layout, color_conversion.rgba(text_color(cell)) or color)
            snapshot.restore()
            snapshot.pop()
