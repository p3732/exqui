# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sorting rows of a range.

Order: numbers, text (case-insensitive by default, LC_COLLATE collation:
"Äpfel" before "Zebra" in German), FALSE/TRUE, errors; blanks always last,
even descending. Stable.

Rows carry contents, formats, notes and links. Formulas move like copies
(relative refs shift); references from elsewhere are not adjusted.
"""

from dataclasses import dataclass
from functools import cmp_to_key

from ..base.address import Range
from ..base.values import compare_sort_keys, sort_key
from ..formula.refshift import shift_raw
from ..model.sheet import Content
from ..model.tables import explicit_raw


@dataclass(frozen=True, slots=True)
class SortKey:
    column: int  # sheet column
    descending: bool = False


def order(sheet, rng: Range, keys: list[SortKey], case_sensitive: bool = False) -> list[int]:
    """Rows of rng in sorted order; first key most significant."""
    rows = list(range(rng.top, rng.bottom + 1))
    values = {
        (r, key.column): sort_key(sheet.value(r, key.column), case_sensitive)
        for r in rows
        for key in keys
    }

    def compare(a: int, b: int) -> int:
        for key in keys:
            result = compare_sort_keys(
                values[(a, key.column)], values[(b, key.column)], key.descending
            )
            if result:
                return result
        return 0

    return sorted(rows, key=cmp_to_key(compare))


@dataclass(frozen=True, slots=True)
class Sorted:
    """New cell contents (None clears); sheet notes and links with moved
    positions (None if none in range)."""

    cells: dict
    notes: dict | None
    links: dict | None


def sort_rows(sheet, rng: Range, keys: list[SortKey], case_sensitive: bool = False):
    """Rows of rng (table header excluded) sorted by keys; None if unchanged."""
    new_order = order(sheet, rng, keys, case_sensitive)
    if new_order == list(range(rng.top, rng.bottom + 1)):
        return None
    changes: dict[tuple[int, int], Content | None] = {}
    moved_to = {}
    for target, source in zip(range(rng.top, rng.bottom + 1), new_order, strict=True):
        moved_to[source] = target
        for c in range(rng.left, rng.right + 1):
            cell = sheet.cell(source, c)
            if cell is None:
                if sheet.cell(target, c) is not None:
                    changes[(target, c)] = None
                continue
            raw = shift_raw(explicit_raw(cell), target - source, 0)
            changes[(target, c)] = Content(raw, cell.style, cell.fallback)

    def moved(items: dict) -> dict | None:
        if not any(rng.contains(*pos) for pos in items):
            return None
        return {
            ((moved_to[r], c) if rng.contains(r, c) else (r, c)): item
            for (r, c), item in items.items()
        }

    return Sorted(changes, moved(sheet.notes), moved(sheet.links))
