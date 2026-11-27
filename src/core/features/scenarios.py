"""Scenarios (GTK-free): named sets of constant values for input cells of a
sheet, like Excel's Scenario Manager. Showing one and the summary report are
commands built in core.book_ops.
"""

from dataclasses import dataclass, replace

from ..formula import ParseError
from ..model.address import Axis, Range, cell_name, parse_cell
from ..model.sheet import Sheet
from ..presentation.formatting import GENERAL, parse_input, value_edit_text
from ..presentation.localization import CANONICAL, NumberLocale
from ..presentation.userinput import is_formula_text, to_raw, value_raw

MAX_CELLS = 32  # changing cells per scenario, as in Excel


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    # ((row, col), canonical raw constant) per changing cell, in input order
    cells: tuple[tuple[tuple[int, int], str], ...]
    comment: str = ""
    user: str = ""
    locked: bool = True  # "Prevent changes" while the sheet is protected
    hidden: bool = False  # not listed while the sheet is protected

    @property
    def positions(self) -> list[tuple[int, int]]:
        return [pos for pos, _raw in self.cells]

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "cells": [[cell_name(*pos), raw] for pos, raw in self.cells],
        }
        for key, default in (("comment", ""), ("user", ""), ("locked", True), ("hidden", False)):
            if getattr(self, key) != default:
                out[key] = getattr(self, key)
        return out

    @classmethod
    def from_dict(cls, data: dict) -> Scenario:
        return cls(
            str(data["name"]),
            tuple((parse_cell(name), str(raw)) for name, raw in data.get("cells", [])),
            str(data.get("comment", "")),
            str(data.get("user", "")),
            bool(data.get("locked", True)),
            bool(data.get("hidden", False)),
        )


def is_valid(scenario: Scenario) -> bool:
    return bool(scenario.name) and 0 < len(scenario.cells) <= MAX_CELLS


# ------------------------------------------------- rows and columns


def _renumbered(scenarios: list, new) -> list:
    """new(row, col) -> (row, col) or None (cell gone); scenarios left
    without cells are dropped."""
    out = []
    for s in scenarios:
        cells = tuple((p, raw) for (r, c), raw in s.cells if (p := new(r, c)) is not None)
        if cells:
            out.append(replace(s, cells=cells))
    return out


def insert_lines(scenarios: list, axis: Axis, index: int, count: int) -> list:
    def new(r, c):
        x = axis.pick(r, c)
        x = x + count if x >= index else x
        return axis.place(r, c, x) if x < axis.limit else None

    return _renumbered(scenarios, new)


def delete_lines(scenarios: list, axis: Axis, index: int, count: int) -> list:
    def new(r, c):
        x = axis.pick(r, c)
        if index <= x < index + count:
            return None
        return axis.place(r, c, x - count if x >= index + count else x)

    return _renumbered(scenarios, new)


# ------------------------------------------------------------ editing


def parse_cells(text: str) -> list[tuple[int, int]]:
    """Changing cells typed as "B2:B4, D7" (also ";"-separated); raises
    ValueError for unreadable references or more than MAX_CELLS cells."""
    out: list[tuple[int, int]] = []
    for part in text.replace(";", ",").split(","):
        part = part.strip().replace("$", "")
        if not part:
            continue
        for pos in Range.parse(part).cells() if ":" in part else [parse_cell(part)]:
            if pos not in out:
                out.append(pos)
            if len(out) > MAX_CELLS:
                raise ValueError(f"more than {MAX_CELLS} cells")
    if not out:
        raise ValueError("no cells")
    return out


def cells_text(positions) -> str:
    return ", ".join(cell_name(*p) for p in positions)


def parse_value(text: str, loc: NumberLocale = CANONICAL) -> str:
    """Typed value -> canonical raw constant; raises ValueError for formulas
    (scenario values are constants, as in Excel)."""
    if is_formula_text(text.strip()):
        raise ValueError("formula")
    try:
        raw, _fmt = to_raw(text.strip(), GENERAL, loc)
    except ParseError as e:
        raise ValueError(str(e)) from e
    return raw


def name_problem(scenarios: list, name: str, editing: Scenario | None = None) -> str | None:
    """ "empty", "taken" (another scenario of the sheet, case-insensitively) or None."""
    if not name.strip():
        return "empty"
    folded = name.strip().casefold()
    if any(s.name.casefold() == folded and s is not editing for s in scenarios):
        return "taken"
    return None


def value_of(raw: str):
    """Value a constant raw text stands for."""
    return parse_input(raw).value if raw else None


def current_values(sheet: Sheet, positions) -> tuple:
    """((row, col), raw) holding the cells' current values as constants."""
    return tuple((pos, value_raw(sheet.value(*pos))) for pos in positions)


def value_text(sheet: Sheet, pos: tuple[int, int], raw: str, loc: NumberLocale = CANONICAL) -> str:
    """A stored value as the user would type it into that cell (its number
    format: dates stay dates)."""
    fmt = sheet.style(*pos).number_format
    return value_edit_text(raw, value_of(raw), fmt, loc)
