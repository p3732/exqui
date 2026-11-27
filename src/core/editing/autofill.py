# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Autofill: extend a source range into a larger target range."""

import re
from typing import NamedTuple

from ..base.address import Range
from ..base.values import format_general, is_number
from ..formula.refshift import shift_raw
from ..model.sheet import Cell, Content, Sheet, Style
from ..model.tables import explicit_raw
from ..text.userinput import value_raw

_TRAILING_INT = re.compile(r"^(.*?)(\d+)$", re.DOTALL)


class _Copied(NamedTuple):
    """Source cell copied as is; fill() shifts its formula."""

    raw: str
    style: Style
    row: int
    col: int


def _cell_or_spill(sheet: Sheet, r: int, c: int):
    cell = sheet.cell(r, c)
    if (r, c) in sheet.spilled and (cell is None or not cell.raw):
        value = sheet.value(r, c)
        return Cell(value_raw(value), sheet.style(r, c), None, value)
    return cell


def _series(sheet: Sheet, positions: list[tuple[int, int]], series: bool = True):
    """Function p -> Content | _Copied | None; p in 0..n-1 is the source.
    series=False only copies."""
    contents = [_cell_or_spill(sheet, r, c) for r, c in positions]
    n = len(contents)

    # linear series of plain numbers; a single number counts up by 1
    if series and all(
        cell is not None and cell.formula is None and is_number(cell.value) for cell in contents
    ):
        first, last = contents[0].value, contents[-1].value
        step = (last - first) / (n - 1) if n >= 2 else 1.0

        def numeric(p: int):
            style = contents[p % n].style
            return Content(format_general(first + step * p), style)

        return numeric

    # text with trailing number: "Item 1" -> "Item 2"
    if series and all(
        cell is not None and cell.formula is None and isinstance(cell.value, str)
        for cell in contents
    ):
        matches = [_TRAILING_INT.match(cell.raw) for cell in contents]
        if all(matches) and len({m.group(1) for m in matches}) == 1:
            prefix = matches[0].group(1)
            width = len(matches[0].group(2))
            start = int(matches[0].group(2))
            step = (int(matches[-1].group(2)) - start) // (n - 1) if n > 1 else 1

            def text_series(p: int):
                value = start + step * p
                digits = str(abs(value)).zfill(width)
                return Content(f"{prefix}{'-' if value < 0 else ''}{digits}", contents[p % n].style)

            return text_series

    def copy(p: int):
        i = p % n
        cell = contents[i]
        if cell is None:
            return None
        return _Copied(explicit_raw(cell), cell.style, *positions[i])

    return copy


def fill(
    sheet: Sheet, src: Range, dst: Range, series: bool = True, table_columns: dict | None = None
) -> dict[tuple[int, int], Content | None]:
    """Contents for dst cells outside src; dst extends src along one axis.
    series=False copies instead of continuing. table_columns: see
    refshift.shift_for_copy."""
    out: dict[tuple[int, int], Content | None] = {}
    vertical = dst.rows != src.rows
    if vertical:
        lines = [
            [(r, c) for r in range(src.top, src.bottom + 1)] for c in range(src.left, src.right + 1)
        ]
        before = range(src.top - 1, dst.top - 1, -1)
        after = range(src.bottom + 1, dst.bottom + 1)
    else:
        lines = [
            [(r, c) for c in range(src.left, src.right + 1)] for r in range(src.top, src.bottom + 1)
        ]
        before = range(src.left - 1, dst.left - 1, -1)
        after = range(src.right + 1, dst.right + 1)
    for line in lines:
        gen = _series(sheet, line, series)
        n = len(line)
        fixed = line[0][1] if vertical else line[0][0]
        targets = [(x, n + k) for k, x in enumerate(after)] + [
            (x, -1 - k) for k, x in enumerate(before)
        ]
        for x, p in targets:
            r, c = (x, fixed) if vertical else (fixed, x)
            result = gen(p)
            if isinstance(result, _Copied):
                result = Content(
                    shift_raw(result.raw, r - result.row, c - result.col, table_columns),
                    result.style,
                )
            out[(r, c)] = result
    return out
