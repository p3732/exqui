# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet and workbook protection.

A protected sheet blocks changes to *locked* cells, hides formulas of
*hidden* cells (Style.hidden) and allows only SheetProtection.allowed. A
cell's lock flag is its Style.locked, else its row's, else its column's
(LineSizes.locked), else locked, as in .xlsx. Exqui's own protection
(cells_only) unlocks all columns, so only explicitly locked cells are locked.
Workbook structure protection blocks sheet add/delete/rename/move/hide/show.

Stored types and cell lock flags: model.protection.
"""

import re
from dataclasses import dataclass

from ..model.names import name_for_range
from ..model.operations import Operation, SheetOperation
from ..model.protection import ActionProtection, EditRange, cell_locked, line_locked

# ------------------------------------------------------------ checks


LOCKED_MESSAGE = _("Locked cells cannot be changed")
SHEET_MESSAGE = _("Not allowed on a protected sheet")
STRUCTURE_MESSAGE = _("The workbook structure is protected")

_GENERATED_NAME = re.compile(r"Range\d+", re.IGNORECASE)


def is_locked(sheet, row: int, col: int) -> bool:
    """Whether the cell is locked on a protected sheet (flag only; with edit
    ranges: blocks_editing)."""
    return sheet.protection is not None and cell_locked(sheet, row, col)


def blocks_editing(sheet, row: int, col: int) -> bool:
    """Whether protection blocks editing the cell: locked and not in an open
    edit range."""
    from ..base.address import Range

    return is_locked(sheet, row, col) and locked_cells_in(sheet, Range.cell(row, col))


def is_open(sheet, edit: EditRange) -> bool:
    """Whether the edit range is editable: no password, or confirmed."""
    return edit.password is None or edit.name in sheet.opened_edit_ranges


def needs_confirmation(sheet, rng) -> EditRange | None:
    """Password edit range whose confirmation would unlock rng's locked cells
    (all such ranges together), else None."""
    if not locked_cells_in(sheet, rng) or locked_cells_in(sheet, rng, all_open=True):
        return None
    return next(
        (
            e
            for e in sheet.edit_ranges
            if not is_open(sheet, e) and any(a.intersect(rng) for a in e.ranges)
        ),
        None,
    )


def open_edit_range(sheet, edit: EditRange) -> None:
    """Confirmed for this session (not saved, not undone)."""
    sheet.opened_edit_ranges.add(edit.name)


def next_edit_range_name(sheet) -> str:
    """First unused of Range1, Range2, … (Excel's naming)."""
    used = {e.name.casefold() for e in sheet.edit_ranges}
    return next(f"Range{n}" for n in range(1, len(used) + 2) if f"range{n}" not in used)


def edit_range_name(wb, sheet, edit: EditRange) -> str | None:
    """Defined names of its cells, else its Excel title."""
    found = [name_for_range(wb, sheet, rng, 0, 0) for rng in edit.ranges]
    if all(found):
        return ", ".join(found)
    return None if _GENERATED_NAME.fullmatch(edit.name) else edit.name


def cells_only(sheet) -> bool:
    """Whether the sheet has Exqui's protection: columns have a lock default
    (unlocked when protecting, so only locked cells are locked)."""
    return sheet.protection is not None and sheet.cols.lock is not None


def _count_locked(lines, first: int, last: int) -> int:
    """Locked lines in first..last (unset counts as locked)."""
    overrides = [v for i, v in lines.locks.items() if first <= i <= last]
    unset = last - first + 1 - len(overrides)
    return sum(1 for v in overrides if v) + (unset if lines.lock is not False else 0)


def locked_cells_in(sheet, rng, all_open: bool = False) -> bool:
    """Whether any cell of rng outside open edit ranges is locked on a
    protected sheet (all_open: treat every edit range as open)."""
    if sheet.protection is None:
        return False

    pieces = [rng]
    for edit in sheet.edit_ranges:
        if all_open or is_open(sheet, edit):
            for area in edit.ranges:
                pieces = [part for piece in pieces for part in piece.subtract(area)]
    return any(_any_cell_flagged(sheet, piece) for piece in pieces)


def any_locked(sheet, rng) -> bool:
    return sheet.protection is not None and _any_cell_flagged(sheet, rng)


def any_unlocked(sheet, rng) -> bool:
    return sheet.protection is None or _any_cell_flagged(sheet, rng, locked=False)


def _any_cell_flagged(sheet, rng, locked: bool = True) -> bool:
    own = [
        (r, c)
        for (r, c), cell in sheet.cells.items()
        if cell.style.locked is not None and rng.contains(r, c)
    ]
    if any(sheet.cells[rc].style.locked is locked for rc in own):
        return True
    # cells without their own flag follow their row or column
    rows = sheet.rows
    if rows.lock is None:  # unset rows follow the columns
        row_flags = [v for r, v in rows.locks.items() if rng.top <= r <= rng.bottom]
        locked_rows, unset_rows = sum(row_flags), rng.rows - len(row_flags)
    else:
        locked_rows, unset_rows = _count_locked(rows, rng.top, rng.bottom), 0
    locked_cols = _count_locked(sheet.cols, rng.left, rng.right)
    positions = locked_rows * rng.cols + unset_rows * locked_cols
    if not locked:
        positions = rng.rows * rng.cols - positions
    covered = sum(1 for r, c in own if line_locked(sheet, r, c) == locked)
    return covered < positions


def locked_ranges(sheet) -> list:
    """Explicitly locked cells as rectangles, top to bottom (row runs merged
    with identical runs below), then locked rows/columns of a cells_only
    sheet."""
    from ..base.address import MAX_COLS, MAX_ROWS, Range

    cells = sorted(rc for rc, cell in sheet.cells.items() if cell.style.locked is True)
    runs: list[list[int]] = []  # [row, left, right] per row
    for r, c in cells:
        if runs and runs[-1][0] == r and runs[-1][2] == c - 1:
            runs[-1][2] = c
        else:
            runs.append([r, c, c])
    open_: dict[tuple[int, int], list[int]] = {}  # (left, right) -> [top, bottom]
    out = []
    for r, left, right in runs:
        block = open_.get((left, right))
        if block is not None and block[1] == r - 1:
            block[1] = r
        else:
            if block is not None:
                out.append(Range.of(block[0], left, block[1], right))
            open_[(left, right)] = [r, r]
    out += [Range.of(top, left, bottom, right) for (left, right), (top, bottom) in open_.items()]
    out.sort(key=lambda rng: (rng.top, rng.left))
    if sheet.cols.lock:
        return [Range.of(0, 0, MAX_ROWS - 1, MAX_COLS - 1)]
    if sheet.cols.lock is False:
        out += [Range.of(r, 0, r, MAX_COLS - 1) for r, v in sorted(sheet.rows.locks.items()) if v]
        out += [Range.of(0, c, MAX_ROWS - 1, c) for c, v in sorted(sheet.cols.locks.items()) if v]
    return out


def selectable(sheet, row: int, col: int) -> bool:
    """Whether the cell is selectable under the sheet's protection."""
    protection = sheet.protection
    if protection is None:
        return True
    if cell_locked(sheet, row, col):
        return protection.allows(ActionProtection.SELECT_LOCKED_CELLS) and protection.allows(
            ActionProtection.SELECT_UNLOCKED_CELLS
        )
    return protection.allows(ActionProtection.SELECT_UNLOCKED_CELLS)


def structure_locked(wb) -> bool:
    return wb.protection is not None and wb.protection.structure


@dataclass(frozen=True, slots=True)
class _Rule:
    action: ActionProtection | None  # required allowed action; None: always allowed
    cells: bool  # affected cells must be unlocked
    never: bool = False  # Excel's protection: never; Exqui's: only without locked cells


def _never(cells: bool = False) -> _Rule:
    return _Rule(None, cells, never=True)


OPERATIONS: dict[Operation, _Rule] = {
    Operation.EDIT: _Rule(None, True),
    Operation.FORMAT: _Rule(ActionProtection.FORMAT_CELLS, True),
    Operation.FORMAT_ROWS: _Rule(ActionProtection.FORMAT_ROWS, False),
    Operation.FORMAT_COLUMNS: _Rule(ActionProtection.FORMAT_COLUMNS, False),
    Operation.INSERT_ROWS: _Rule(ActionProtection.INSERT_ROWS, False),
    Operation.INSERT_COLUMNS: _Rule(ActionProtection.INSERT_COLUMNS, False),
    Operation.DELETE_ROWS: _Rule(ActionProtection.DELETE_ROWS, True),
    Operation.DELETE_COLUMNS: _Rule(ActionProtection.DELETE_COLUMNS, True),
    Operation.LINK: _Rule(ActionProtection.INSERT_HYPERLINKS, True),
    Operation.SORT: _Rule(ActionProtection.SORT, True),
    Operation.FILTER: _Rule(ActionProtection.AUTOFILTER, False),
    Operation.NOTE: _Rule(ActionProtection.OBJECTS, False),
    Operation.DRAWING: _Rule(ActionProtection.OBJECTS, False),
    Operation.INSERT_CELLS: _never(cells=True),
    Operation.MERGE: _never(),
    Operation.FILTER_BUTTONS: _never(),
    Operation.TABLE: _never(),
    Operation.CONDITIONAL: _never(),
    Operation.VALIDATION: _never(),
    Operation.CELL_PROTECTION: _never(),
    Operation.SCENARIO: _Rule(ActionProtection.SCENARIOS, False),
    Operation.PIVOT: _Rule(ActionProtection.PIVOT_TABLES, False),
}


def structure_blocked(wb, operation: SheetOperation) -> str | None:
    """Why the sheet operation is blocked, else None."""
    return STRUCTURE_MESSAGE if structure_locked(wb) else None


def blocked(sheet, operation: Operation, rng=None) -> str | None:
    """Why the sheet's protection blocks operation on rng, else None. Check
    incl. pivot output: editing.guards.blocked."""
    if sheet.protection is None:
        return None
    protection = sheet.protection
    rule = OPERATIONS[operation]
    cells = rule.cells
    if operation is Operation.CELL_PROTECTION:
        # only Exqui's passwordless protection permits (un)locking cells
        if not cells_only(sheet) or protection.password is not None:
            return SHEET_MESSAGE
        return None
    if rule.never:
        if not cells_only(sheet):
            return SHEET_MESSAGE
        cells = True
    elif rule.action is not None and not protection.allows(rule.action):
        return SHEET_MESSAGE
    if cells and rng is not None and locked_cells_in(sheet, rng):
        return LOCKED_MESSAGE
    return None
