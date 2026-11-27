"""Sorting rows of a range (GTK-free).

Order: numbers, text (case-insensitive by default, alphabetical in the
collation of the process locale, LC_COLLATE: "Äpfel" before "Zebra" in
German), FALSE/TRUE, errors; blanks always last, even descending. Stable.

Rows carry contents, formats, notes and links. Formulas move like copies
(relative refs shift); references from elsewhere are not adjusted.
"""

import locale
from dataclasses import dataclass
from functools import cmp_to_key

from ..features.tables import explicit_raw
from ..model.address import Range
from ..model.sheet import Content
from ..model.values import CellError, type_rank
from .clipboard import shift_raw


@dataclass(frozen=True, slots=True)
class SortKey:
    column: int  # sheet column
    descending: bool = False


def _rank(value) -> int:
    """values.type_rank, then errors (3) and blanks (4)."""
    if value is None or value == "":
        return 4
    if isinstance(value, CellError):
        return 3
    return type_rank(value)


def collation_key(text: str) -> str:
    """Case-insensitive key for alphabetical order in the locale's collation."""
    return locale.strxfrm(text.casefold().replace("\0", ""))


def sort_key(value, case_sensitive: bool = False):
    """Key for ascending order (blanks last)."""
    rank = _rank(value)
    if rank == 0 or rank == 2:
        return (rank, float(value), "")
    if rank == 1:
        text = str(value)
        if case_sensitive:  # alphabetical, lowercase before uppercase on ties
            return (rank, 0.0, collation_key(text), text.swapcase())
        return (rank, 0.0, collation_key(text))
    if rank == 3:
        return (rank, 0.0, value.code)
    return (rank, 0.0, "")


def compare_sort_keys(a, b, descending: bool) -> int:
    if a[0] == 4 or b[0] == 4:  # blanks last in both directions
        return (a[0] == 4) - (b[0] == 4)
    result = (a > b) - (a < b)
    return -result if descending else result


def order(sheet, rng: Range, keys: list[SortKey], case_sensitive: bool = False) -> list[int]:
    """Rows of rng in sorted order (the first key is the most important)."""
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
    """Sort result: new cell contents (None clears) and the sheet's notes and
    links with moved positions (None if none in the range)."""

    cells: dict
    notes: dict | None
    links: dict | None


def sort_rows(sheet, rng: Range, keys: list[SortKey], case_sensitive: bool = False):
    """Rows of rng (excluding any header) sorted by keys; None if unchanged."""
    new_order = order(sheet, rng, keys, case_sensitive)
    if new_order == list(range(rng.top, rng.bottom + 1)):
        return None
    changes: dict[tuple[int, int], Content | None] = {}
    moved_to = {}
    for target, source in zip(range(rng.top, rng.bottom + 1), new_order):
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
