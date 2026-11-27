"""Sheet and workbook protection (GTK-free).

A protected sheet blocks changes to *locked* cells, hides formulas of
*hidden* cells (Style.hidden) and allows only SheetProtection.allowed.
A cell's lock flag is its Style.locked, else its row's, else its column's
(LineSizes.locked), else locked, as in .xlsx. Exqui's own protection
(cells_only) unlocks all columns, so only explicitly locked cells are
locked. Workbook structure protection blocks sheet
add/delete/rename/move/hide/show.

Optional passwords are stored as .xlsx-style hashes only: legacy 16-bit
(written for new passwords, readable by all Excel versions) or salted
iterated (SHA-512 etc.; verified and kept, never created). Not real
security: the legacy hash has many collisions and files aren't encrypted.
"""

import base64
import hashlib
from dataclasses import dataclass

# allowable actions on a protected sheet (XlsxWriter protect() names)
ACTIONS = (
    "select_locked_cells",
    "select_unlocked_cells",
    "format_cells",
    "format_columns",
    "format_rows",
    "insert_columns",
    "insert_rows",
    "insert_hyperlinks",
    "delete_columns",
    "delete_rows",
    "sort",
    "autofilter",
    "objects",  # notes, drawings
    "scenarios",
    "pivot_tables",
)
DEFAULT_ALLOWED = frozenset({"select_locked_cells", "select_unlocked_cells"})

# .xlsx sheetProtection attributes; there "1" means *protected*
XLSX_NAMES = {
    "select_locked_cells": "selectLockedCells",
    "select_unlocked_cells": "selectUnlockedCells",
    "format_cells": "formatCells",
    "format_columns": "formatColumns",
    "format_rows": "formatRows",
    "insert_columns": "insertColumns",
    "insert_rows": "insertRows",
    "insert_hyperlinks": "insertHyperlinks",
    "delete_columns": "deleteColumns",
    "delete_rows": "deleteRows",
    "sort": "sort",
    "autofilter": "autoFilter",
    "objects": "objects",
    "scenarios": "scenarios",
    "pivot_tables": "pivotTables",
}

_HASHES = {
    "SHA-512": "sha512",
    "SHA-384": "sha384",
    "SHA-256": "sha256",
    "SHA-1": "sha1",
    "MD5": "md5",
}


def legacy_hash(password: str) -> str:
    """Excel's legacy 16-bit password hash, upper-case hex (ECMA-376 Part 4)."""
    digest = 0
    for char in reversed(password):
        digest = ((digest >> 14) & 0x01) | ((digest << 1) & 0x7FFF)
        digest ^= ord(char)
    digest = ((digest >> 14) & 0x01) | ((digest << 1) & 0x7FFF)
    digest ^= len(password)
    digest ^= 0xCE4B
    return f"{digest:X}"


def iterated_hash(password: str, algorithm: str, salt: str, spin: int) -> str | None:
    """Base64 salted iterated hash (newer .xlsx): H0 = H(salt + UTF-16LE
    password), Hn = H(Hn-1 + n as 32-bit LE), as in Apache POI. None for
    unknown algorithms."""
    name = _HASHES.get(algorithm.upper())
    if name is None:
        return None
    try:
        data = base64.b64decode(salt) if salt else b""
    except ValueError:
        return None
    digest = hashlib.new(name, data + password.encode("utf-16-le")).digest()
    for i in range(max(0, spin)):
        digest = hashlib.new(name, digest + i.to_bytes(4, "little")).digest()
    return base64.b64encode(digest).decode("ascii")


@dataclass(frozen=True, slots=True)
class Password:
    """Stored password hash (never the password)."""

    hash: str
    algorithm: str = ""  # "" = legacy 16-bit hash, else e.g. "SHA-512"
    salt: str = ""  # base64
    spin: int = 0

    @classmethod
    def make(cls, password: str) -> Password | None:
        """Hash for a new password; None for an empty one."""
        return cls(legacy_hash(password)) if password else None

    def matches(self, password: str) -> bool:
        if not self.algorithm:
            try:
                return int(legacy_hash(password), 16) == int(self.hash, 16)
            except ValueError:
                return False
        return iterated_hash(password, self.algorithm, self.salt, self.spin) == self.hash

    def to_dict(self) -> dict:
        out: dict = {"hash": self.hash}
        if self.algorithm:
            out.update(algorithm=self.algorithm, salt=self.salt, spin=self.spin)
        return out

    @classmethod
    def from_dict(cls, data: dict | None) -> Password | None:
        if not data or not data.get("hash"):
            return None
        return cls(
            str(data["hash"]),
            str(data.get("algorithm", "")),
            str(data.get("salt", "")),
            int(data.get("spin", 0)),
        )


@dataclass(frozen=True, slots=True)
class SheetProtection:
    allowed: frozenset[str] = DEFAULT_ALLOWED
    password: Password | None = None

    def allows(self, action: str) -> bool:
        return action in self.allowed

    def to_dict(self) -> dict:
        out: dict = {"allowed": sorted(self.allowed)}
        if self.password is not None:
            out["password"] = self.password.to_dict()
        return out

    @classmethod
    def from_dict(cls, data: dict) -> SheetProtection:
        allowed = data.get("allowed")
        return cls(
            DEFAULT_ALLOWED if allowed is None else frozenset(a for a in allowed if a in ACTIONS),
            Password.from_dict(data.get("password")),
        )


# Exqui's own protection (with unlocked columns): all actions allowed
LOCK_CELLS = SheetProtection(frozenset(ACTIONS), None)


@dataclass(frozen=True, slots=True)
class WorkbookProtection:
    structure: bool = True
    windows: bool = False  # .xlsx round-trip only (window size and position)
    password: Password | None = None

    def to_dict(self) -> dict:
        out: dict = {"structure": self.structure}
        if self.windows:
            out["windows"] = True
        if self.password is not None:
            out["password"] = self.password.to_dict()
        return out

    @classmethod
    def from_dict(cls, data: dict) -> WorkbookProtection:
        return cls(
            bool(data.get("structure", True)),
            bool(data.get("windows", False)),
            Password.from_dict(data.get("password")),
        )


# ------------------------------------------------------------ checks


LOCKED_MESSAGE = _("Locked cells cannot be changed")
SHEET_MESSAGE = _("Not allowed on a protected sheet")
STRUCTURE_MESSAGE = _("The workbook structure is protected")


def line_locked(sheet, row: int, col: int) -> bool:
    """Lock flag a cell without its own gets: its row's, else its column's."""
    locked = sheet.rows.locked(row)
    if locked is None:
        locked = sheet.cols.locked(col)
    return locked is not False


def cell_locked(sheet, row: int, col: int) -> bool:
    """Effective lock flag (matters only while protected)."""
    locked = sheet.style(row, col).locked
    return line_locked(sheet, row, col) if locked is None else locked


def is_locked(sheet, row: int, col: int) -> bool:
    """Whether the cell is locked on a protected sheet (its flag; see also
    blocks_editing)."""
    return sheet.protection is not None and cell_locked(sheet, row, col)


def blocks_editing(sheet, row: int, col: int) -> bool:
    """Whether protection keeps the cell from being edited: locked and not
    in an open edit range."""
    from ..model.address import Range

    return is_locked(sheet, row, col) and locked_cells_in(sheet, Range.cell(row, col))


@dataclass(frozen=True, slots=True)
class EditRange:
    """Excel's "Allow Edit Ranges": locked cells there stay editable on a
    protected sheet. Exqui sets no passwords; one from an .xlsx file is kept
    and replaced by a confirmation (open_edit_range)."""

    name: str
    ranges: tuple  # of address.Range
    password: Password | None = None

    def to_dict(self) -> dict:
        out: dict = {"name": self.name, "ranges": [r.to_a1() for r in self.ranges]}
        if self.password is not None:
            out["password"] = self.password.to_dict()
        return out

    @classmethod
    def from_dict(cls, data: dict) -> EditRange:
        from ..model.address import Range

        return cls(
            str(data["name"]),
            tuple(Range.parse(t) for t in data["ranges"]),
            Password.from_dict(data.get("password")),
        )


def is_open(sheet, edit: EditRange) -> bool:
    """Whether the edit range's cells are editable: no password, or confirmed."""
    return edit.password is None or edit.name in sheet.opened_edit_ranges


def needs_confirmation(sheet, rng) -> EditRange | None:
    """An edit range with a password whose confirmation would unlock rng's
    locked cells (all such ranges together), else None."""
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
    """Range1, Range2, …: the first one not in use (as Excel names them)."""
    used = {e.name.casefold() for e in sheet.edit_ranges}
    return next(f"Range{n}" for n in range(1, len(used) + 2) if f"range{n}" not in used)


def cells_only(sheet) -> bool:
    """Whether the sheet has Exqui's protection: its columns have a lock
    default (unlocked when protecting, so only locked cells are locked)."""
    return sheet.protection is not None and sheet.cols.lock is not None


def _count_locked(lines, first: int, last: int) -> int:
    """Lines first..last that are locked (unset counts as locked)."""
    overrides = [v for i, v in lines.locks.items() if first <= i <= last]
    unset = last - first + 1 - len(overrides)
    return sum(1 for v in overrides if v) + (unset if lines.lock is not False else 0)


def locked_cells_in(sheet, rng, all_open: bool = False) -> bool:
    """Whether any cell of rng is locked on a protected sheet, outside open
    edit ranges (all_open: as if every edit range were open)."""
    if sheet.protection is None:
        return False
    from ..positioning.rule_ranges import subtract

    pieces = [rng]
    for edit in sheet.edit_ranges:
        if all_open or is_open(sheet, edit):
            for area in edit.ranges:
                pieces = [part for piece in pieces for part in subtract(piece, area)]
    return any(_flagged_cells_in(sheet, piece) for piece in pieces)


def _flagged_cells_in(sheet, rng) -> bool:
    """Whether any cell of rng has a set or inherited lock flag."""
    own = [
        (r, c)
        for (r, c), cell in sheet.cells.items()
        if cell.style.locked is not None and rng.contains(r, c)
    ]
    if any(sheet.cells[rc].style.locked for rc in own):
        return True
    # the rest follow their lines: compare locked positions with unlocked cells there
    rows = sheet.rows
    if rows.lock is None:  # unset rows follow the columns
        row_flags = [v for r, v in rows.locks.items() if rng.top <= r <= rng.bottom]
        locked_rows, unset_rows = sum(row_flags), rng.rows - len(row_flags)
    else:
        locked_rows, unset_rows = _count_locked(rows, rng.top, rng.bottom), 0
    locked_cols = _count_locked(sheet.cols, rng.left, rng.right)
    positions = locked_rows * rng.cols + unset_rows * locked_cols
    covered = sum(1 for r, c in own if line_locked(sheet, r, c))
    return covered < positions


def locked_ranges(sheet) -> list:
    """Explicitly locked cells (locked=True) as rectangles, top to bottom
    (row runs merged with identical runs below), then locked rows and
    columns of a cells_only sheet."""
    from ..model.address import MAX_COLS, MAX_ROWS, Range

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
        return protection.allows("select_locked_cells") and protection.allows(
            "select_unlocked_cells"
        )
    return protection.allows("select_unlocked_cells")


def structure_locked(wb) -> bool:
    return wb.protection is not None and wb.protection.structure


# operation -> (required allowed action, affected cells must be unlocked).
# Action None: always allowed; "never": impossible under Excel's protection,
# under Exqui's only without locked cells.
OPERATIONS: dict[str, tuple[str | None, bool]] = {
    "edit": (None, True),  # cell contents
    "format": ("format_cells", True),
    "format_rows": ("format_rows", False),  # height, hide/show
    "format_columns": ("format_columns", False),
    "insert_rows": ("insert_rows", False),
    "insert_columns": ("insert_columns", False),
    "delete_rows": ("delete_rows", True),
    "delete_columns": ("delete_columns", True),
    "link": ("insert_hyperlinks", True),  # may change cell text and look
    "sort": ("sort", True),
    "filter": ("autofilter", False),  # use existing filters
    "note": ("objects", False),
    "drawing": ("objects", False),
    "insert_cells": ("never", True),
    "merge": ("never", False),
    "filter_buttons": ("never", False),  # add/remove filters
    "table": ("never", False),
    "conditional": ("never", False),
    "validation": ("never", False),
    "cell_protection": ("never", False),  # locked flags of cells
    "scenario": ("scenarios", False),  # add, edit, delete scenarios
    "pivot": ("pivot_tables", False),  # create, change, delete pivot tables
}

SHEET_OPERATIONS = ("add_sheet", "delete_sheet", "rename_sheet", "move_sheet", "hide_sheet")


def structure_blocked(wb, operation: str) -> str | None:
    """Message why a SHEET_OPERATIONS operation is blocked, else None."""
    if operation not in SHEET_OPERATIONS:
        raise ValueError(f"not a sheet operation: {operation}")
    return STRUCTURE_MESSAGE if structure_locked(wb) else None


def blocked(sheet, operation: str, rng=None) -> str | None:
    """Message why operation on rng is blocked, else None. Sheet operations:
    use structure_blocked."""
    if operation in SHEET_OPERATIONS:
        raise ValueError(f"{operation} is checked by structure_blocked(workbook, ...)")
    from .pivots import blocked as pivot_blocked  # pivot output: not edited by hand

    message = pivot_blocked(sheet, operation, rng)
    if message is not None or sheet.protection is None:
        return message
    protection = sheet.protection
    action, cells = OPERATIONS[operation]
    if operation == "cell_protection":
        # only Exqui's passwordless protection permits (un)locking cells
        if not cells_only(sheet) or protection.password is not None:
            return SHEET_MESSAGE
        return None
    if action == "never":
        if not cells_only(sheet):
            return SHEET_MESSAGE
        cells = True
    elif action is not None and not protection.allows(action):
        return SHEET_MESSAGE
    if cells and rng is not None and locked_cells_in(sheet, rng):
        return LOCKED_MESSAGE
    return None
