# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sheet and workbook protection as stored on Sheet/Workbook.

A cell's lock flag is its Style.locked, else its row's, else its column's
(LineSizes.locked), else locked, as in .xlsx.

Optional passwords are stored as .xlsx-style hashes only: legacy 16-bit
(written for new passwords, readable by all Excel versions) or salted
iterated (SHA-512 etc.; verified and kept, never created). Not real
security: the legacy hash has many collisions and files aren't encrypted.
"""

from dataclasses import dataclass
from enum import StrEnum

from ..base.address import Range
from ..util.password_hash import iterated_hash, legacy_hash


class ActionProtection(StrEnum):
    """What a protected sheet may allow (XlsxWriter protect() names)."""

    SELECT_LOCKED_CELLS = "select_locked_cells"
    SELECT_UNLOCKED_CELLS = "select_unlocked_cells"
    FORMAT_CELLS = "format_cells"
    FORMAT_COLUMNS = "format_columns"
    FORMAT_ROWS = "format_rows"
    INSERT_COLUMNS = "insert_columns"
    INSERT_ROWS = "insert_rows"
    INSERT_HYPERLINKS = "insert_hyperlinks"
    DELETE_COLUMNS = "delete_columns"
    DELETE_ROWS = "delete_rows"
    SORT = "sort"
    AUTOFILTER = "autofilter"
    OBJECTS = "objects"  # notes, drawings
    SCENARIOS = "scenarios"
    PIVOT_TABLES = "pivot_tables"


DEFAULT_ALLOWED = frozenset(
    {ActionProtection.SELECT_LOCKED_CELLS, ActionProtection.SELECT_UNLOCKED_CELLS}
)

# .xlsx sheetProtection attributes; there "1" means *protected*
XLSX_NAMES: dict[ActionProtection, str] = {
    ActionProtection.SELECT_LOCKED_CELLS: "selectLockedCells",
    ActionProtection.SELECT_UNLOCKED_CELLS: "selectUnlockedCells",
    ActionProtection.FORMAT_CELLS: "formatCells",
    ActionProtection.FORMAT_COLUMNS: "formatColumns",
    ActionProtection.FORMAT_ROWS: "formatRows",
    ActionProtection.INSERT_COLUMNS: "insertColumns",
    ActionProtection.INSERT_ROWS: "insertRows",
    ActionProtection.INSERT_HYPERLINKS: "insertHyperlinks",
    ActionProtection.DELETE_COLUMNS: "deleteColumns",
    ActionProtection.DELETE_ROWS: "deleteRows",
    ActionProtection.SORT: "sort",
    ActionProtection.AUTOFILTER: "autoFilter",
    ActionProtection.OBJECTS: "objects",
    ActionProtection.SCENARIOS: "scenarios",
    ActionProtection.PIVOT_TABLES: "pivotTables",
}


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
    allowed: frozenset[ActionProtection] = DEFAULT_ALLOWED
    password: Password | None = None

    def allows(self, action: ActionProtection) -> bool:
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
            DEFAULT_ALLOWED
            if allowed is None
            else frozenset(ActionProtection(a) for a in allowed if a in ActionProtection),
            Password.from_dict(data.get("password")),
        )


# Exqui's own protection (with unlocked columns): all actions allowed
LOCK_CELLS = SheetProtection(frozenset(ActionProtection), None)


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


@dataclass(frozen=True, slots=True)
class EditRange:
    """Excel's "Allow Edit Ranges": locked cells there stay editable on a
    protected sheet. Exqui sets no passwords; one from .xlsx is kept and
    replaced by a confirmation."""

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
        return cls(
            str(data["name"]),
            tuple(Range.parse(t) for t in data["ranges"]),
            Password.from_dict(data.get("password")),
        )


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
