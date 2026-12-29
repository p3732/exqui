# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Filters: which rows of a range or table are shown.

A filter area is a header row over data rows: a table's (Table.criteria) or
the sheet's single AutoFilter on a plain range. Rows failing any column's
criteria go to sheet.rows.filtered (separate from manually hidden rows).
Applied when filters change, not on every edit (as in other spreadsheets).
"""

import math
from dataclasses import dataclass, replace

from ..base.address import Axis, Range, delete_span, insert_span
from ..base.values import CellError, is_number, number_from_text, sort_key
from ..formula.criteria import make_criterion
from ..model.filter_state import (
    TEXT_CONDITIONS,
    AutoFilter,
    Criterion,
    shift_criteria,
    shift_sort,
)
from ..text.formatting import format_value


@dataclass(frozen=True, slots=True)
class Area:
    """Filterable region: header row, data rows and owner."""

    header: int | None  # row of the buttons (None: no header row)
    data: Range
    criteria: tuple[Criterion, ...]
    sort: tuple[int, bool] | None
    table: object = None  # model.tables.Table; None: the sheet's AutoFilter
    buttons: bool = True

    @property
    def range(self) -> Range:
        """Data rows with the header."""
        top = self.header if self.header is not None else self.data.top
        return Range(top, self.data.left, self.data.bottom, self.data.right)

    def criterion(self, column: int) -> Criterion | None:
        for c in self.criteria:
            if c.column == column:
                return c
        return None


def areas(sheet) -> list[Area]:
    """Filter areas of a sheet, tables first."""
    out = []
    for table in sheet.tables:
        if table.filter_buttons or table.criteria:
            out.append(
                Area(
                    table.header_row,
                    table.data,
                    table.criteria,
                    table.sort,
                    table,
                    table.filter_buttons and table.header,
                )
            )
    af = sheet.autofilter
    if af is not None:
        out.append(Area(af.range.top, af.data, af.criteria, af.sort, None, True))
    return out


def area_at(sheet, row: int, col: int) -> Area | None:
    for area in areas(sheet):
        if area.range.contains(row, col):
            return area
    return None


def is_filtered(sheet, rng: Range) -> bool:
    """Whether rng touches an area with criteria."""
    return any(area.criteria and area.range.intersect(rng) is not None for area in areas(sheet))


def is_orphaned(sheet) -> bool:
    """Whether rows are still filtered without any criteria, e.g. after deleting the column that
    had them or converting the table."""
    return bool(sheet.rows.filtered) and not any(area.criteria for area in areas(sheet))


# ------------------------------------------------------------ matching


def shown_text(cell) -> str:
    """Text a filter compares ("" for blank)."""
    if cell is None or cell.value is None:
        return ""
    return format_value(cell.value, cell.style.number_format)


def _condition_test(criterion: Criterion):
    """(value, shown text) -> bool for a condition criterion."""
    op, operands = criterion.operator, criterion.operands
    if not operands:
        return lambda value, text: True
    if op == "between":
        lo, hi = make_criterion(">=" + operands[0]), make_criterion("<=" + operands[-1])
        return lambda value, text: lo(value) and hi(value)
    if op in TEXT_CONDITIONS:
        pattern = {
            "contains": "*{}*",
            "notContains": "*{}*",
            "beginsWith": "{}*",
            "endsWith": "*{}",
        }[op].format(operands[0])
        test = make_criterion("=" + pattern)
        if op == "notContains":
            return lambda value, text: not test(text)
        return lambda value, text: test(text)
    test = make_criterion(op + operands[0])
    numeric = number_from_text(operands[0]) is not None
    if op in ("=", "<>") and not numeric:
        return lambda value, text: test(text)  # compare as shown (wildcards allowed)
    return lambda value, text: test(value)


def _top_test(sheet, area: Area, criterion: Criterion):
    col = area.data.left + criterion.column
    numbers = sorted(
        v
        for r in range(area.data.top, area.data.bottom + 1)
        if is_number(v := sheet.value(r, col)) and not isinstance(v, bool)
    )
    if not numbers:
        return lambda value, text: False
    try:
        count = float(criterion.operands[0]) if criterion.operands else 10.0
    except ValueError:
        count = 10.0
    if criterion.percent:
        count = len(numbers) * count / 100
    n = max(1, min(len(numbers), math.ceil(count)))
    if criterion.operator == "bottom":
        limit = numbers[n - 1]
        return lambda value, text: is_number(value) and value <= limit
    limit = numbers[-n]
    return lambda value, text: is_number(value) and value >= limit


def hidden_rows(sheet, area: Area) -> set[int]:
    """Data rows hidden by the area's criteria."""
    tests = []
    for criterion in area.criteria:
        col = area.data.left + criterion.column
        if criterion.kind == "values":
            allowed = {v.casefold() for v in criterion.values}
            test = lambda value, text, allowed=allowed: text.casefold() in allowed
        elif criterion.kind == "top":
            test = _top_test(sheet, area, criterion)
        else:
            test = _condition_test(criterion)
        tests.append((col, test))
    out = set()
    if not tests:
        return out
    for r in range(area.data.top, area.data.bottom + 1):
        for col, test in tests:
            cell = sheet.cell(r, col)
            value = None if cell is None else cell.value
            if isinstance(value, CellError):
                text = value.code
            else:
                text = shown_text(cell)
            if not test(value, text):
                out.add(r)
                break
    return out


def filtered_rows(sheet) -> set[int]:
    """Rows hidden by all filters of the sheet."""
    out: set[int] = set()
    for area in areas(sheet):
        out |= hidden_rows(sheet, area)
    return out


def row_counts(sheet, area: Area) -> tuple[int, int]:
    """(shown, total) data rows of a filter area."""
    data = area.data
    hidden = sum(1 for r in sheet.rows.filtered if data.top <= r <= data.bottom)
    return data.rows - hidden, data.rows


def column_values(sheet, area: Area, column: int) -> list[str]:
    """Distinct shown texts of a column, sorted A→Z; "" = blank cells."""
    col = area.data.left + column
    seen: dict[str, object] = {}
    for r in range(area.data.top, area.data.bottom + 1):
        cell = sheet.cell(r, col)
        text = shown_text(cell)
        key = text.casefold()
        if key not in seen:
            seen[key] = (text, None if cell is None else cell.value)
    items = sorted(seen.values(), key=lambda tv: sort_key(tv[1]))
    return [text for text, _value in items]


# ------------------------------------------------- structure changes


def insert_lines(af: AutoFilter | None, axis: Axis, index: int, count: int):
    """AutoFilter after inserting lines; None if pushed past the sheet end."""
    if af is None:
        return None
    start, end = axis.span(af.range)
    span = insert_span(start, end, index, count, axis.limit - 1, "drop")
    if span is None or span == (start, end):
        return None if span is None else af
    left = af.range.left
    return replace(
        af,
        range=axis.with_span(af.range, *span),
        criteria=shift_criteria(af.criteria, axis, left, index, count, False),
        sort=shift_sort(af.sort, axis, left, index, count, False),
    )


def delete_lines(af: AutoFilter | None, axis: Axis, index: int, count: int):
    """AutoFilter after deleting lines; None if its header row or all its
    columns are deleted."""
    if af is None:
        return None
    start, end = axis.span(af.range)
    span = delete_span(start, end, index, count)
    if span is None or (axis == Axis.ROW and index <= start < index + count):
        return None
    if span == (start, end):
        return af
    left = af.range.left
    return replace(
        af,
        range=axis.with_span(af.range, *span),
        criteria=shift_criteria(af.criteria, axis, left, index, count, True),
        sort=shift_sort(af.sort, axis, left, index, count, True),
    )
