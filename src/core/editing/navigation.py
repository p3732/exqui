# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet navigation and selection statistics."""

from collections.abc import Sequence
from dataclasses import dataclass

from ..base.address import MAX_COLS, MAX_ROWS, Range
from ..base.values import is_number
from ..model.sheet import Sheet
from ..text.formatting import compact_number, format_value, is_date_format
from ..text.localization import CANONICAL, NumberLocale


def merge_edge(sheet: Sheet, r: int, c: int, dr: int, dc: int) -> tuple[int, int]:
    """Edge cell of the merge at (r, c) towards (dr, dc), so one more step
    leaves it; (r, c) if unmerged."""
    m = sheet.merge_at(r, c) if sheet.merges else None
    if m is None:
        return r, c
    r = m.bottom if dr > 0 else m.top if dr < 0 else r
    c = m.right if dc > 0 else m.left if dc < 0 else c
    return r, c


def current_region(sheet: Sheet, r: int, c: int) -> Range:
    """Data block around (r, c), grown while a filled cell touches it (also
    diagonally)."""
    rng = Range.cell(r, c)
    rows, cols = sheet.extent()

    def filled(r1, c1, r2, c2) -> bool:
        r1, c1 = max(0, r1), max(0, c1)
        r2, c2 = min(r2, rows - 1), min(c2, cols - 1)
        return any(sheet.filled(rr, cc) for rr in range(r1, r2 + 1) for cc in range(c1, c2 + 1))

    grown = True
    while grown:
        grown = False
        t, lft, b, rt = rng.top, rng.left, rng.bottom, rng.right
        if t > 0 and filled(t - 1, lft - 1, t - 1, rt + 1):
            t, grown = t - 1, True
        if b < rows - 1 and filled(b + 1, lft - 1, b + 1, rt + 1):
            b, grown = b + 1, True
        if lft > 0 and filled(t - 1, lft - 1, b + 1, lft - 1):
            lft, grown = lft - 1, True
        if rt < cols - 1 and filled(t - 1, rt + 1, b + 1, rt + 1):
            rt, grown = rt + 1, True
        rng = Range(t, lft, b, rt)
    return rng


def jump_to_data_edge(sheet: Sheet, r: int, c: int, dr: int, dc: int) -> tuple[int, int]:
    """Target of a step towards (dr, dc) to the data block edge."""

    def filled(rr, cc):
        return sheet.filled(rr, cc)

    def inside(rr, cc):
        return 0 <= rr < MAX_ROWS and 0 <= cc < MAX_COLS

    rows, cols = sheet.extent()
    nr, nc = r + dr, c + dc
    if not inside(nr, nc):
        return r, c
    if filled(r, c) and filled(nr, nc):
        while inside(nr + dr, nc + dc) and filled(nr + dr, nc + dc):
            nr, nc = nr + dr, nc + dc
        return nr, nc
    while inside(nr, nc) and not filled(nr, nc):
        if (dr > 0 and nr >= rows) or (dc > 0 and nc >= cols):
            return (MAX_ROWS - 1 if dr > 0 else nr), (MAX_COLS - 1 if dc > 0 else nc)
        nr, nc = nr + dr, nc + dc
    if not inside(nr, nc):
        return nr - dr, nc - dc
    return nr, nc


@dataclass(frozen=True, slots=True)
class SelectionStats:
    count: str  # filled cells
    sum: str | None  # None: meaningless (fewer than 2 numbers, dates)
    average: str | None


def selection_stats(
    sheet: Sheet, rng: Range | Sequence[Range], loc: NumberLocale = CANONICAL
) -> SelectionStats | None:
    """Count, sum and average texts over one or more ranges, each cell once;
    hidden/filtered cells skipped. None: single cell or empty."""
    ranges = [rng] if isinstance(rng, Range) else list(rng)
    if len(ranges) == 1 and ranges[0].is_cell:
        return None
    nums, count, date_format, plain = [], 0, None, False
    rows, cols = sheet.rows, sheet.cols
    seen = set()
    for r, c, cell in (item for part in ranges for item in sheet.iter_range(part)):
        if rows.is_hidden(r) or cols.is_hidden(c) or (r, c) in seen:
            continue
        seen.add((r, c))
        if cell.value is not None and cell.value != "":
            count += 1
            if is_number(cell.value):
                nums.append(cell.value)
                fmt = cell.style.number_format
                if not is_date_format(fmt):
                    plain = True
                elif date_format is None:
                    date_format = fmt
    if not count:
        return None
    # dates mixed with other numbers: no sum or average
    if len(nums) < 2 or (date_format is not None and plain):
        return SelectionStats(compact_number(count, loc), None, None)
    total = sum(nums)
    average = total / len(nums)
    if date_format is not None:  # average date is meaningful, sum is not
        return SelectionStats(
            compact_number(count, loc), None, format_value(average, date_format, loc)
        )
    return SelectionStats(
        compact_number(count, loc), compact_number(total, loc), compact_number(average, loc)
    )
