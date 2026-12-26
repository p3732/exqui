# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Defined names: named ranges, constants and formulas.

Scope: workbook (Workbook.names) or sheet (Sheet.names; shadows a workbook
name on that sheet, reachable elsewhere as Sheet1!Name). Keys are casefolded.

The target is a formula AST whose references always carry their sheet.
Relative references are stored relative to A1 (as in .xlsx) and resolved per
using cell (`at_cell`, wrapping at sheet edges): "Left" = A1 defined from B1
means "the cell left of me". Deleting a referenced cell gives ErrorLit(#REF!).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from ..base.address import MAX_COLS, MAX_ROWS, Range, col_index
from ..base.values import REF
from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Area, ErrorLit, Ref, transform, walk
from ..text.localization import CANONICAL, NumberLocale

_NAME_RE = re.compile(r"[A-Za-z_À-￿][\w.À-￿]*")
_CELL_LIKE = re.compile(r"([A-Za-z]{1,3})(\d+)")
_R1C1_LIKE = re.compile(r"[Rr]\d*([Cc]\d*)?|[Cc]\d*")


@dataclass(frozen=True, slots=True)
class DefinedName:
    name: str  # as typed (lookups are case-insensitive)
    target: object  # formula AST, relative refs relative to A1
    hidden: bool = False  # Excel's hidden names
    comment: str = ""

    def ref_text(self, loc: NumberLocale = CANONICAL) -> str:
        """Target as stored (relative to A1), without "="."""
        return to_formula(self.target, loc)[1:]

    @property
    def is_range(self) -> bool:
        return isinstance(self.target, (Ref, Area))


def lookup(wb, sheet, name: str, qualifier: str | None = None) -> DefinedName | None:
    """Name as seen from sheet (or the qualifier's sheet): local first, then workbook."""
    key = name.casefold()
    if qualifier is not None:
        sheet = wb.sheet_by_name(qualifier)
        if sheet is None:
            return None
    if sheet is not None:
        defined = sheet.names.get(key)
        if defined is not None:
            return defined
    return wb.names.get(key)


def all_names(wb) -> list[tuple[object, DefinedName]]:
    """(scope sheet or None, name) for every name."""
    out: list[tuple[object, DefinedName]] = [(None, d) for d in wb.names.values()]
    for sheet in wb.sheets:
        out.extend((sheet, d) for d in sheet.names.values())
    return out


def has_relative(tree) -> bool:
    for node in walk(tree):
        if isinstance(node, Ref) and not (node.row_abs and node.col_abs):
            return True
        if isinstance(node, Area):
            rows = node.kind == "cols" or (node.top_abs and node.bottom_abs)
            cols = node.kind == "rows" or (node.left_abs and node.right_abs)
            if not (rows and cols):
                return True
    return False


def shift_relative_name(target, shift):
    """Name target after a row/column change or move (shift(tree) -> tree).

    Only absolute parts follow, as in Excel. Relative parts become far-apart
    probe positions while shifting, so deleting at the stored offset can't give #REF!."""

    def fn(node):
        if isinstance(node, Ref):
            return _shift_ref(node, shift)
        if isinstance(node, Area):
            return _shift_area(node, shift)
        return None

    return transform(target, fn)


def _shift_ref(ref: Ref, shift):
    if ref.row_abs and ref.col_abs:
        return shift(ref)
    if not ref.row_abs and not ref.col_abs:
        return ref
    results = []
    for row, col in ((0, 0), (MAX_ROWS - 1, MAX_COLS - 1)):
        probe = replace(
            ref, row=ref.row if ref.row_abs else row, col=ref.col if ref.col_abs else col
        )
        results.append(shift(probe))
    found = [r for r in results if isinstance(r, Ref)]
    if not found:
        return results[0]  # the absolute part itself was deleted: #REF!

    def absolute(r: Ref):
        return (r.row if ref.row_abs else None, r.col if ref.col_abs else None, r.sheet)

    if len(found) == 2 and absolute(found[0]) != absolute(found[1]):
        return ref  # only a move can tell the probes apart: the name stays
    new = found[0]
    return replace(
        ref,
        sheet=new.sheet,
        row=new.row if ref.row_abs else ref.row,
        col=new.col if ref.col_abs else ref.col,
    )


def _shift_area(area: Area, shift):
    flags = (area.top_abs, area.left_abs, area.bottom_abs, area.right_abs)
    if all(flags):
        return shift(area)
    if not any(flags):
        return area
    probe = replace(
        area,
        top=area.top if area.top_abs else 0,
        left=area.left if area.left_abs else 0,
        bottom=area.bottom if area.bottom_abs else MAX_ROWS - 1,
        right=area.right if area.right_abs else MAX_COLS - 1,
    )
    new = shift(probe)
    if not isinstance(new, Area):
        return new
    return replace(
        area,
        sheet=new.sheet,
        top=new.top if area.top_abs else area.top,
        left=new.left if area.left_abs else area.left,
        bottom=new.bottom if area.bottom_abs else area.bottom,
        right=new.right if area.right_abs else area.right,
    )


def _moved(tree, row: int, col: int):
    """Relative refs moved, wrapping at edges; corners unordered."""

    def fn(node):
        if isinstance(node, Ref):
            return replace(
                node,
                row=node.row if node.row_abs else (node.row + row) % MAX_ROWS,
                col=node.col if node.col_abs else (node.col + col) % MAX_COLS,
            )
        if isinstance(node, Area):
            top, bottom, left, right = node.top, node.bottom, node.left, node.right
            if node.kind != "cols":
                top = top if node.top_abs else (top + row) % MAX_ROWS
                bottom = bottom if node.bottom_abs else (bottom + row) % MAX_ROWS
            if node.kind != "rows":
                left = left if node.left_abs else (left + col) % MAX_COLS
                right = right if node.right_abs else (right + col) % MAX_COLS
            return replace(node, top=top, bottom=bottom, left=left, right=right)
        return None

    return transform(tree, fn)


def _ordered(area: Area):
    """A relative corner past an absolute one swaps; relative corners wrapped apart: #REF!."""
    top, top_abs, bottom, bottom_abs = area.top, area.top_abs, area.bottom, area.bottom_abs
    left, left_abs, right, right_abs = area.left, area.left_abs, area.right, area.right_abs
    if top > bottom:
        if not (top_abs or bottom_abs):
            return ErrorLit(REF)
        top, top_abs, bottom, bottom_abs = bottom, bottom_abs, top, top_abs
    if left > right:
        if not (left_abs or right_abs):
            return ErrorLit(REF)
        left, left_abs, right, right_abs = right, right_abs, left, left_abs
    return replace(
        area,
        top=top,
        top_abs=top_abs,
        bottom=bottom,
        bottom_abs=bottom_abs,
        left=left,
        left_abs=left_abs,
        right=right,
        right_abs=right_abs,
    )


def at_cell(tree, row: int, col: int):
    """Target as used in (row, col): relative refs moved, wrapping at edges."""
    if not has_relative(tree):
        return tree
    return transform(_moved(tree, row, col), lambda n: _ordered(n) if isinstance(n, Area) else None)


def qualified(tree, sheet_name: str):
    """References without a sheet get sheet_name."""

    def fn(node):
        if isinstance(node, (Ref, Area)) and node.sheet is None:
            return replace(node, sheet=sheet_name)
        return None

    return transform(tree, fn)


def parse_definition(
    text: str,
    sheet_name: str,
    row: int = 0,
    col: int = 0,
    loc: NumberLocale = CANONICAL,
    stored: bool = False,
):
    """Text typed at (row, col) of sheet_name (stored: from a file, relative to A1) ->
    target AST, sheet-qualified, relative to A1. Raises ValueError."""
    text = text.strip()
    if not text or text == "=":
        raise ValueError("the definition is empty")
    try:
        tree = parse_formula(text if text.startswith("=") else "=" + text, loc, stored)
    except ParseError as e:
        raise ValueError(str(e)) from e
    return _moved(qualified(tree, sheet_name), -row, -col)


def definition_text(defined: DefinedName, row: int = 0, col: int = 0, loc=CANONICAL) -> str:
    """Definition as seen from cell (row, col), with "="."""
    return to_formula(at_cell(defined.target, row, col), loc)


def name_range(wb, defined: DefinedName, row: int = 0, col: int = 0):
    """(sheet, Range) a named range refers to from (row, col), else None."""
    target = at_cell(defined.target, row, col)
    if not isinstance(target, (Ref, Area)) or target.sheet_end is not None:
        return None
    sheet = wb.sheet_by_name(target.sheet) if target.sheet else None
    if sheet is None:
        return None
    if isinstance(target, Ref):
        return sheet, Range.cell(target.row, target.col)
    return sheet, target.range


def is_valid_name(name: str) -> bool:
    if not name or len(name) > 255 or not _NAME_RE.fullmatch(name):
        return False
    if name.upper() in ("TRUE", "FALSE"):
        return False
    m = _CELL_LIKE.fullmatch(name)
    if m:
        if col_index(m.group(1)) < MAX_COLS and 0 < int(m.group(2)) <= MAX_ROWS:
            return False
    return not _R1C1_LIKE.fullmatch(name)


def target_for_range(sheet_name: str, rng) -> object:
    """Absolute reference AST for a Range."""
    if rng.is_cell:
        return Ref(sheet_name, rng.top, rng.left, True, True)
    kind = "cols" if rng.is_full_cols else "rows" if rng.is_full_rows else "cells"
    return Area(sheet_name, rng.top, rng.left, rng.bottom, rng.right, True, True, True, True, kind)


def parse_qualified(wb, text: str):
    """(worksheet, name) for "Sheet1!Name" / "'My Sheet'!Name" if the
    worksheet exists and the name is valid, else None."""
    sheet_text, bang, name = text.rpartition("!")
    if not bang or not sheet_text:
        return None
    if sheet_text.startswith("'") and sheet_text.endswith("'") and len(sheet_text) > 1:
        sheet_text = sheet_text[1:-1].replace("''", "'")
    sheet = wb.sheet_by_name(sheet_text)
    if sheet is None or sheet.chart is not None or not is_valid_name(name):
        return None
    return sheet, name


def name_for_range(wb, sheet, rng: Range, row: int, col: int) -> str | None:
    """Name visible from `sheet` (local hides workbook) that is exactly rng from
    (row, col); names with relative references are skipped."""
    visible = {**wb.names, **sheet.names}
    for defined in visible.values():
        found = name_range(wb, defined, row, col)
        if found is not None and found[0] is sheet and found[1] == rng:
            if not has_relative(defined.target):
                return defined.name
    return None


def parse_ranges(wb, sheet, text: str) -> tuple[Range, ...]:
    """Parse e.g. "B2:C4, D7; Prices"; raises ValueError."""
    parts = [part.strip() for part in text.replace(";", ",").split(",")]
    ranges = tuple(_parse_range(wb, sheet, part) for part in parts if part)
    if not ranges:
        raise ValueError("no ranges")
    return ranges


def _parse_range(wb, sheet, text: str) -> Range:
    try:
        return Range.parse(text.replace("$", ""))
    except ValueError:
        defined = lookup(wb, sheet, text)
        if defined is None or has_relative(defined.target):
            raise
        found = name_range(wb, defined)
        if found is None or found[0] is not sheet:
            raise
        return found[1]


def ranges_text(ranges: Iterable[Range]) -> str:
    return ", ".join(rng.to_a1() for rng in ranges)
