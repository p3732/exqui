# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Find and replace over cells.

Searches contents (edit text in user locale) or displayed values; replacing
always works on contents.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..base.address import Range
from ..formula import ParseError
from ..model.sheet import Content
from ..text.formatting import format_value
from ..text.localization import CANONICAL, NumberLocale
from ..text.userinput import edit_text, to_raw
from .commands import SetCells, Transaction

if TYPE_CHECKING:
    from ..model.sheet import Cell, Sheet
    from ..model.workbook import Workbook

Match = tuple["Sheet", int, int]


@dataclass(frozen=True, slots=True)
class SearchOptions:
    match_case: bool = False
    whole_word: bool = False
    whole_cell: bool = False
    in_values: bool = False  # search displayed values instead of contents
    all_sheets: bool = True


def _pattern(query: str, opts: SearchOptions) -> re.Pattern:
    body = re.escape(query)
    if opts.whole_word:
        body = rf"(?<!\w){body}(?!\w)"
    if opts.whole_cell:
        body = f"^{body}$"
    return re.compile(body, 0 if opts.match_case else re.IGNORECASE)


def cell_text(cell: Cell, opts: SearchOptions, loc: NumberLocale = CANONICAL) -> str:
    if opts.in_values:
        return format_value(cell.value, cell.style.number_format, loc)
    return edit_text(cell, loc)


def find_all(
    wb: Workbook, query: str, opts: SearchOptions, current: Sheet, loc: NumberLocale = CANONICAL
) -> list[Match]:
    """Matching cells and note cells, ordered by sheet, row, column; hidden
    sheets/rows/columns skipped."""
    if not query:
        return []
    pattern = _pattern(query, opts)
    sheets = wb.visible_sheets() if opts.all_sheets else [current]
    matches: list[Match] = []
    for sheet in sheets:
        cells = dict(sheet.cells)
        if opts.in_values and sheet.spilled:
            area = Range(0, 0, *(n - 1 for n in sheet.extent()))
            cells.update(
                {(r, c): cell for r, c, cell in sheet.iter_range(area) if (r, c) in sheet.spilled}
            )
        found = set()
        for (r, c), cell in cells.items():
            text = cell_text(cell, opts, loc)
            if text and pattern.search(text):
                found.add((r, c))
        found |= {pos for pos, note in sheet.notes.items() if pattern.search(note.text)}
        for r, c in sorted(found):
            if not (sheet.rows.is_hidden(r) or sheet.cols.is_hidden(c)):
                matches.append((sheet, r, c))
    return matches


def next_match(
    wb: Workbook, matches: list[Match], sheet: Sheet, row: int, col: int, backwards: bool = False
) -> int | None:
    """Index of the match after (or before) the cell, wrapping."""
    if not matches:
        return None
    order = {s: i for i, s in enumerate(wb.sheets)}
    here = (order.get(sheet, 0), row, col)

    def key(m: Match):
        return (order.get(m[0], 0), m[1], m[2])

    if backwards:
        for i in range(len(matches) - 1, -1, -1):
            if key(matches[i]) < here:
                return i
        return len(matches) - 1
    for i, m in enumerate(matches):
        if key(m) > here:
            return i
    return 0


def replace_text(text: str, query: str, replacement: str, opts: SearchOptions) -> str:
    pattern = _pattern(query, opts)
    return pattern.sub(lambda _m: replacement, text)


def replace_command(
    wb: Workbook,
    matches: list[Match],
    query: str,
    replacement: str,
    opts: SearchOptions,
    loc: NumberLocale = CANONICAL,
    label: str = "Replace",
) -> tuple[Transaction | None, int, int]:
    """-> (command replacing `query` in contents or None, replaced, skipped);
    skips cells whose result is an invalid formula."""
    content_opts = SearchOptions(
        opts.match_case, opts.whole_word, opts.whole_cell, False, opts.all_sheets
    )
    per_sheet: dict[Sheet, dict] = {}
    replaced = skipped = 0
    for sheet, r, c in matches:
        cell = sheet.cell(r, c)
        if cell is None:
            continue
        old = cell_text(cell, content_opts, loc)
        new = replace_text(old, query, replacement, content_opts)
        if new == old:
            continue
        try:
            raw, suggested = to_raw(new, cell.style.number_format, loc)
        except ParseError:
            skipped += 1
            continue
        style = cell.style
        if suggested and style.number_format == "General":
            style = style.with_(number_format=suggested)
        per_sheet.setdefault(sheet, {})[(r, c)] = (
            Content(raw, style) if (raw or style != style.cleared()) else None
        )
        replaced += 1
    if not per_sheet:
        return None, 0, skipped
    return Transaction([SetCells(s, ch) for s, ch in per_sheet.items()], label), replaced, skipped
