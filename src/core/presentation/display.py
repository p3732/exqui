# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Displayed cells: stored style + table look + conditional formatting (wins
over table look)."""

from dataclasses import dataclass, field

from ..base.address import Range
from ..features.conditional_formatting import shown
from ..model.sheet import Cell, Sheet
from . import table_styles


def changes(sheet: Sheet, region: Range, cf) -> dict[tuple[int, int], dict]:
    """{(row, col): style changes} for region; cf: conditional_formatting.Evaluator or None."""
    out = table_styles.display_changes(sheet, region) if sheet.tables else {}
    if cf is not None and sheet.conditional:
        for pos, own in cf.styles(sheet, region).items():
            out[pos] = {**out.get(pos, {}), **own}
    return out


def cell(sheet: Sheet, row: int, col: int, cf) -> Cell | None:
    """One cell as displayed."""
    return shown(sheet.cell(row, col), changes(sheet, Range.cell(row, col), cf).get((row, col)))


@dataclass(slots=True)
class Region:
    """The displayed cells of a region."""

    # (row, col, cell): stored cells and empty cells with a display background
    cells: list[tuple[int, int, Cell]]
    merges: list[Range]  # merges overlapping the region (they may extend beyond it)
    merged: set[tuple[int, int]]  # cells of the region covered by a merge
    anchors: dict[Range, Cell | None] = field(default_factory=dict)  # merge -> its top-left cell


def region(sheet: Sheet, rng: Range, cf) -> Region:
    """Cells, merges and merge anchors of rng as displayed."""
    styled = changes(sheet, rng, cf)
    cells = [(r, c, shown(x, styled.get((r, c)))) for r, c, x in sheet.iter_range(rng)]
    stored = sheet.cells
    cells += [  # empty cells with a display background
        (r, c, shown(None, ch))
        for (r, c), ch in styled.items()
        if "bg" in ch and (r, c) not in stored
    ]
    merges = sheet.merges_in(rng) if sheet.merges else []
    merged: set[tuple[int, int]] = set()
    anchors = {}
    for m in merges:
        merged.update(m.intersect(rng).cells())
        if rng.contains(m.top, m.left):
            anchors[m] = shown(sheet.cell(m.top, m.left), styled.get((m.top, m.left)))
        else:
            anchors[m] = cell(sheet, m.top, m.left, cf)
    return Region(cells, merges, merged, anchors)
