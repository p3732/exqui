# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Scenarios: named sets of constant values for a sheet's input cells, like
Excel's Scenario Manager."""

from dataclasses import replace

from ..base.address import Axis, Range, cell_name, parse_cell
from ..formula import ParseError
from ..model.scenario import Scenario
from ..model.sheet import Sheet
from ..text.formatting import GENERAL, parse_input, value_edit_text
from ..text.localization import CANONICAL, NumberLocale
from ..text.userinput import is_formula_text, to_raw, value_raw

MAX_CELLS = 32  # changing cells per scenario, as in Excel


def is_valid(scenario: Scenario) -> bool:
    return bool(scenario.name) and 0 < len(scenario.cells) <= MAX_CELLS


# ------------------------------------------------- rows and columns


def _renumbered(scenarios: list, new) -> list:
    """new(row, col) -> (row, col) or None (cell gone); scenarios left
    without cells dropped."""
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
    text = text.strip()
    if is_formula_text(text):
        raise ValueError("formula")
    try:
        raw, _fmt = to_raw(text, GENERAL, loc)
    except ParseError as e:
        raise ValueError(str(e)) from e
    return raw


def name_problem(scenarios: list, name: str, editing: Scenario | None = None) -> str | None:
    """User message why `name` is not allowed as scenario name; None if ok."""
    name = name.strip()
    if not name:
        return _("Scenario names cannot be empty")
    folded = name.casefold()
    if any(s.name.casefold() == folded and s is not editing for s in scenarios):
        return _("There is already a scenario called “{name}”").format(name=name)
    return None


def value_of(raw: str):
    """Value a constant raw text stands for."""
    return parse_input(raw).value if raw else None


def current_values(sheet: Sheet, positions) -> tuple:
    """((row, col), raw) pairs holding current values as constants."""
    return tuple((pos, value_raw(sheet.value(*pos))) for pos in positions)


def value_text(sheet: Sheet, pos: tuple[int, int], raw: str, loc: NumberLocale = CANONICAL) -> str:
    """Stored value as typed into that cell (by its number format: dates stay
    dates)."""
    fmt = sheet.style(*pos).number_format
    return value_edit_text(raw, value_of(raw), fmt, loc)
