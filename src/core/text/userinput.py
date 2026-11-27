# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Conversion between locale-specific user text and canonical cell content.

to_raw()      what the user typed      -> canonical raw text to store
edit_text()   canonical cell content   -> text shown in the editor
"""

from typing import TYPE_CHECKING

from ..base.values import CellError, is_number
from ..formula import ParseError, parse_formula, to_formula
from .formatting import (
    GENERAL,
    canonical_number,
    parse_input,
    value_edit_text,
    value_to_raw,
)
from .localization import CANONICAL, NumberLocale

if TYPE_CHECKING:
    from ..model.sheet import Cell


def is_formula_text(text: str) -> bool:
    return text.startswith("=") and len(text) > 1


def literal_raw(text: str) -> str:
    """`text` as literal raw (' prefix if it would parse as number, date,
    boolean or formula)."""
    parsed = parse_input(text)
    if text and not text.startswith("'") and (parsed.kind != "value" or parsed.value != text):
        return "'" + text
    return text


def value_raw(v) -> str:
    """Raw content holding value v."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if is_number(v):
        return canonical_number(v)
    if isinstance(v, CellError):
        return "=" + v.code
    return literal_raw(str(v))


def to_raw(
    text: str, number_format: str = GENERAL, loc: NumberLocale = CANONICAL
) -> tuple[str, str | None]:
    """User text -> (canonical raw, suggested number format); raises ParseError."""
    if is_formula_text(text):
        return to_formula(parse_formula(text, loc)), None
    return value_to_raw(text, number_format, loc)


def edit_text(cell: Cell | None, loc: NumberLocale = CANONICAL) -> str:
    if cell is None:
        return ""
    if cell.formula is not None:
        return to_formula(cell.formula, loc)
    if is_formula_text(cell.raw):  # unparsable formula
        return cell.raw
    return value_edit_text(cell.raw, cell.value, cell.style.number_format, loc)


def localize_formula(raw: str, loc: NumberLocale) -> str:
    """Canonical formula text -> formula text in `loc` (unchanged if invalid)."""
    try:
        return to_formula(parse_formula(raw), loc)
    except ParseError:
        return raw
