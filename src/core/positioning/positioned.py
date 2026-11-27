"""Registry of the sheet attributes tied to cell positions (GTK-free).

They follow row/column insert/delete and cut + paste like cells. Workbook
and undo use PARTS, so a new position-bound attribute only needs an entry.
"""

from dataclasses import dataclass
from typing import Callable

from ..features import (
    charts,
    conditional,
    drawings,
    filters,
    links,
    merges,
    pivots,
    scenarios,
    tables,
    validation,
)
from . import positions, rule_ranges


@dataclass(frozen=True, slots=True)
class Positioned:
    attr: str  # Sheet attribute
    # (value, axis, index, count) -> new value; None: done by Workbook
    insert: Callable | None
    delete: Callable
    # (src value, src range, dst value, drow, dcol, same sheet) -> (src, dst);
    # None: not moved, or moved by Workbook
    move: Callable | None
    # may refer to other sheets: undo snapshots cover every sheet
    all_sheets: bool = False
    # (value, fn) -> value with fn(tree) applied to the formulas it holds, so
    # they follow renames, row/column changes and moves (Workbook._rewrite_formulas)
    rewrite: Callable | None = None


def _rewrite_drawings(items: list, fn) -> list:
    """Chart series and picture link targets."""
    if any(d.chart is not None for d in items):
        items = charts.rewrite_formulas(items, fn)
    if any(d.link is not None for d in items):
        items = links.rewrite_drawing_links(items, fn)
    return items


PARTS: tuple[Positioned, ...] = (
    Positioned("merges", merges.insert_lines, merges.delete_lines, merges.move),
    Positioned(
        "conditional",
        conditional.insert_lines,
        conditional.delete_lines,
        None,
        all_sheets=True,
        rewrite=conditional.rewrite_formulas,
    ),
    # moved by Workbook.move_cells (formulas move with the cells)
    Positioned(
        "validation",
        validation.insert_lines,
        validation.delete_lines,
        None,
        all_sheets=True,
        rewrite=validation.rewrite_formulas,
    ),
    # anchors follow rows/columns; sources (any sheet) follow like formulas
    Positioned(
        "pivots",
        pivots.insert_lines,
        pivots.delete_lines,
        None,
        all_sheets=True,
        rewrite=pivots.rewrite_sources,
    ),
    # their input cells follow rows/columns; like rules not moved by cut + paste
    Positioned("scenarios", scenarios.insert_lines, scenarios.delete_lines, None),
    # protection.EditRange lists, like rules: not moved by cut + paste
    Positioned("edit_ranges", rule_ranges.insert_lines, rule_ranges.delete_lines, None),
    Positioned("notes", positions.insert_lines, positions.delete_lines, positions.move),
    # in-workbook targets follow like references (unlike Excel)
    Positioned(
        "links",
        positions.insert_lines,
        positions.delete_lines,
        positions.move,
        all_sheets=True,
        rewrite=links.rewrite_links,
    ),
    Positioned("source_text", positions.insert_lines, positions.delete_lines, positions.move),
    # insert writes header and calculated-column cells: done by Workbook
    Positioned("tables", None, tables.delete_lines, tables.move),
    Positioned("autofilter", filters.insert_lines, filters.delete_lines, None),
    Positioned(
        "drawings",
        drawings.insert_lines,
        drawings.delete_lines,
        drawings.move,
        all_sheets=True,
        rewrite=_rewrite_drawings,
    ),
    # chart sheet's chart: only its series references change
    Positioned(
        "chart",
        None,
        lambda chart, *_args: chart,
        None,
        all_sheets=True,
        rewrite=charts.rewrite_chart,
    ),
)


def snapshot(workbook, *sheets) -> list[tuple]:
    """(sheet, attr, value) of PARTS for `sheets` (all_sheets parts: every
    sheet), for undo."""
    out = []
    for part in PARTS:
        for sheet in workbook.sheets if part.all_sheets else dict.fromkeys(sheets):
            out.append((sheet, part.attr, getattr(sheet, part.attr)))
    return out
