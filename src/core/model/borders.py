# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell borders: the format of the Style.border_* fields.

A side is a string "<line>" or "<line> #rrggbb" (no color = automatic: text
color), so styles stay hashable and plain JSON. Each cell keeps its own four
sides; a shared edge shows both cells' sides on top of each other. Diagonals
cross the cell (merged range: its top-left cell's, across it); both share one
line (border_diagonal), flags say which are drawn.
"""

from dataclasses import dataclass

SIDES = ("top", "bottom", "left", "right")
DIAGONALS = ("diagonal_down", "diagonal_up")  # style flags: from the top/bottom left corner

# line width in px and dash pattern (on, off) in px; double = two thin lines
_WIDTH = {"thin": 1, "medium": 2, "thick": 3, "dashed": 1, "dotted": 1, "double": 3}
_DASH = {"dashed": (4, 2), "dotted": (1, 1)}


@dataclass(frozen=True, slots=True)
class Border:
    line: str
    color: str | None = None

    @property
    def width(self) -> int:
        return _WIDTH[self.line]

    @property
    def dash(self) -> tuple[int, int] | None:
        return _DASH.get(self.line)

    def spec(self) -> str:
        return self.line if self.color is None else f"{self.line} {self.color}"


def parse_border(spec: str | None) -> Border | None:
    if not spec:
        return None
    line, _, color = spec.partition(" ")
    if line not in _WIDTH:
        return None
    return Border(line, color or None)


def style_key(side: str) -> str:
    return f"border_{side}"
