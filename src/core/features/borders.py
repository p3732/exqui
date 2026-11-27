"""Cell borders (GTK-free).

A border side is stored in the cell style as a string "<line>" or
"<line> #rrggbb" (no colour = automatic, the text colour), so styles stay
hashable and serialise as plain JSON. Each cell keeps its own four sides;
the edge between two cells shows both cells' sides on top of each other.
Diagonals cross the cell (a merged range: its top-left cell's, across it);
both share one line (border_diagonal), flags say which are drawn.
"""

from dataclasses import dataclass

from ..model.address import Range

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


def parse(spec: str | None) -> Border | None:
    if not spec:
        return None
    line, _, color = spec.partition(" ")
    if line not in _WIDTH:
        return None
    return Border(line, color or None)


def style_key(side: str) -> str:
    return f"border_{side}"


def preset_changes(
    rng: Range, preset: str, spec: str | None
) -> dict[tuple[int, int], dict[str, str | bool | None]]:
    """{(row, col): {style field: value}} for applying a border preset to rng.

    Presets: all, outside, inside, inside-vertical, inside-horizontal, top,
    bottom, left, right, diagonal-down, diagonal-up, diagonal-cross (both
    diagonals) in each cell, none (clears sides and diagonals). A diagonal
    preset also sets the line of the diagonal already there.
    """
    diagonals = {
        "diagonal-down": ("diagonal_down",),
        "diagonal-up": ("diagonal_up",),
        "diagonal-cross": DIAGONALS,
    }
    out: dict[tuple[int, int], dict[str, str | bool | None]] = {}

    def put(r, c, side, value):
        out.setdefault((r, c), {})[style_key(side)] = value

    for r, c in rng.cells():
        edges = {
            "top": r == rng.top,
            "bottom": r == rng.bottom,
            "left": c == rng.left,
            "right": c == rng.right,
        }
        for side in SIDES:
            if preset == "none":
                put(r, c, side, None)
            elif preset == "all":
                put(r, c, side, spec)
            elif preset == "outside" and edges[side]:
                put(r, c, side, spec)
            elif preset == "inside" and not edges[side]:
                put(r, c, side, spec)
            elif preset == "inside-vertical" and side in ("left", "right") and not edges[side]:
                put(r, c, side, spec)
            elif preset == "inside-horizontal" and side in ("top", "bottom") and not edges[side]:
                put(r, c, side, spec)
            elif preset == side and edges[side]:
                put(r, c, side, spec)
        if preset == "none":
            out[(r, c)].update(border_diagonal=None, diagonal_down=False, diagonal_up=False)
        elif preset in diagonals:
            out[(r, c)] = {"border_diagonal": spec, **dict.fromkeys(diagonals[preset], True)}
    return out
