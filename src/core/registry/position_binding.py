# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet attributes tied to cell positions, following row/column insert/delete
and cut + paste like cells. A new position-bound attribute only needs an entry.
"""

from ..features import (
    anchoring,
    chart_series,
    conditional_formatting,
    filters,
    linking,
    pivots,
    scenarios,
    validation,
)
from ..model import merges, positions, rule_ranges, tables
from ..model.positions import PositionBinding


def _rewrite_drawings(items: list, fn) -> list:
    """Chart series and picture link targets."""
    if any(d.chart is not None for d in items):
        items = chart_series.rewrite_formulas(items, fn)
    if any(d.link is not None for d in items):
        items = linking.rewrite_drawing_links(items, fn)
    return items


BINDINGS: tuple[PositionBinding, ...] = (
    PositionBinding("merges", merges.insert_lines, merges.delete_lines, merges.move),
    PositionBinding(
        "conditional",
        conditional_formatting.insert_lines,
        conditional_formatting.delete_lines,
        None,
        all_sheets=True,
        rewrite=conditional_formatting.rewrite_formulas,
    ),
    # carried by cut + paste (formulas move with the cells)
    PositionBinding(
        "validation",
        validation.insert_lines,
        validation.delete_lines,
        None,
        all_sheets=True,
        rewrite=validation.rewrite_formulas,
        take=validation.take,
        put=validation.put,
    ),
    # anchors follow rows/columns; sources (any sheet) follow like formulas
    PositionBinding(
        "pivots",
        pivots.insert_lines,
        pivots.delete_lines,
        None,
        all_sheets=True,
        rewrite=pivots.rewrite_sources,
    ),
    # their input cells follow rows/columns; like rules not moved by cut + paste
    PositionBinding("scenarios", scenarios.insert_lines, scenarios.delete_lines, None),
    # EditRange lists; like rules, not moved by cut + paste
    PositionBinding("edit_ranges", rule_ranges.insert_lines, rule_ranges.delete_lines, None),
    PositionBinding("notes", positions.insert_lines, positions.delete_lines, positions.move),
    # in-workbook targets follow like references (unlike Excel)
    PositionBinding(
        "links",
        positions.insert_lines,
        positions.delete_lines,
        positions.move,
        all_sheets=True,
        rewrite=linking.rewrite_links,
    ),
    PositionBinding("source_text", positions.insert_lines, positions.delete_lines, positions.move),
    # insert writes header and calculated-column cells: done by Workbook
    PositionBinding("tables", None, tables.delete_lines, tables.move),
    PositionBinding("autofilter", filters.insert_lines, filters.delete_lines, None),
    PositionBinding(
        "drawings",
        anchoring.insert_lines,
        anchoring.delete_lines,
        anchoring.move,
        all_sheets=True,
        rewrite=_rewrite_drawings,
    ),
    # chart sheet's chart: only its series references change
    PositionBinding(
        "chart",
        None,
        lambda chart, *_args: chart,
        None,
        all_sheets=True,
        rewrite=chart_series.rewrite_chart,
    ),
)


def snapshot(workbook, *sheets) -> list[tuple]:
    """(sheet, attr, value) of BINDINGS for `sheets` (all_sheets bindings: every sheet)."""
    out = []
    for binding in BINDINGS:
        for sheet in workbook.sheets if binding.all_sheets else dict.fromkeys(sheets):
            out.append((sheet, binding.attr, getattr(sheet, binding.attr)))
    return out
