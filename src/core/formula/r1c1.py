# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""R1C1 reference text (INDIRECT with a1=FALSE, ADDRESS) ↔ A1 text."""

import re

from ..base.address import MAX_COLS, MAX_ROWS, col_name

# R5 = row 5, R[-1] = one row up, R = this row; same for C
_PART = r"(?:(?P<{0}>\d+)|\[(?P<{0}_off>[+-]?\d+)\])?"
_RE = re.compile(f"(?:R{_PART.format('row')})?(?:C{_PART.format('col')})?", re.IGNORECASE)


class OutsideSheet(ValueError):
    """R1C1 syntax, but the reference leaves the sheet."""


def _coord(m: re.Match, key: str, base: int, limit: int) -> tuple[int, bool]:
    """0-based coordinate and whether it is absolute."""
    if m.group(key) is not None:
        index, absolute = int(m.group(key)) - 1, True
    else:
        index, absolute = base + int(m.group(key + "_off") or 0), False
    if not 0 <= index < limit:
        raise OutsideSheet("R1C1 reference outside the sheet")
    return index, absolute


def _part(text: str, row: int, col: int) -> tuple[str, str]:
    """('cell' | 'row' | 'col', A1 text) of one R1C1 reference without range colon."""
    m = _RE.fullmatch(text)
    upper = text.upper()
    has_row, has_col = upper.startswith("R"), "C" in upper
    if not m or not (has_row or has_col):
        raise ValueError(f"not an R1C1 reference: {text!r}")
    r = _coord(m, "row", row, MAX_ROWS) if has_row else None
    c = _coord(m, "col", col, MAX_COLS) if has_col else None
    rtext = f"{'$' if r[1] else ''}{r[0] + 1}" if r else ""
    ctext = f"{'$' if c[1] else ''}{col_name(c[0])}" if c else ""
    if r and c:
        return "cell", ctext + rtext
    return ("row", rtext) if r else ("col", ctext)


def to_a1(text: str, row: int, col: int) -> str:
    """A1 text of an R1C1 reference (optional sheet prefix, `:` range) seen
    from cell (row, col); ValueError if it is none or leaves the sheet."""
    prefix, bang, ref = text.rpartition("!")
    parts = [_part(p, row, col) for p in ref.split(":")]
    kinds = {kind for kind, _ in parts}
    if len(parts) > 2 or len(kinds) > 1:
        raise ValueError(f"not an R1C1 reference: {text!r}")
    if len(parts) == 1 and kinds != {"cell"}:
        parts *= 2  # R2 = 2:2, C3 = C:C
    return prefix + bang + ":".join(a1 for _, a1 in parts)


def address(row: int, col: int, row_abs: bool, col_abs: bool) -> str:
    """ADDRESS-style R1C1 text: relative numbers are given as offsets."""
    r = f"R{row}" if row_abs else f"R[{row}]"
    c = f"C{col}" if col_abs else f"C[{col}]"
    return r + c
