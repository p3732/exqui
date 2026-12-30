# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Filters: which rows of a range or table are shown.

A filter area is a header row over data rows: a table's (Table.criteria) or
the sheet's single AutoFilter on a plain range. Rows failing any column's
criteria go to sheet.rows.filtered (separate from manually hidden rows).
Applied when filters change, not on every edit (as in other spreadsheets).
"""

import math
from collections.abc import Collection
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


def column_values(sheet, area: Area, column: int, skip: Collection[int] = ()) -> list[str]:
    """Distinct shown texts of a column without the rows `skip`, sorted A→Z; "" = blank cells."""
    col = area.data.left + column
    seen: dict[str, object] = {}
    for r in range(area.data.top, area.data.bottom + 1):
        if r in skip:
            continue
        cell = sheet.cell(r, col)
        text = shown_text(cell)
        key = text.casefold()
        if key not in seen:
            seen[key] = (text, None if cell is None else cell.value)
    items = sorted(seen.values(), key=lambda tv: sort_key(tv[1]))
    return [text for text, _value in items]


# Checklists: criteria by value work together, a value counts as checked while any of its rows is
# shown, whichever column has the criterion. Other criteria (conditions) are only changed in
# their own column, the other columns' checklists leave out the rows these hide.


def _column_texts(sheet, area: Area, column: int) -> dict[int, str]:
    """Shown text per data row, casefolded."""
    col = area.data.left + column
    rows = range(area.data.top, area.data.bottom + 1)
    return {r: shown_text(sheet.cell(r, col)).casefold() for r in rows}


def _hidden_by(sheet, area: Area, criteria) -> set[int]:
    return hidden_rows(sheet, replace(area, criteria=tuple(criteria)))


def _unlisted_rows(sheet, area: Area, column: int) -> set[int]:
    """Rows hidden by conditions of other columns."""
    return _hidden_by(
        sheet, area, (c for c in area.criteria if c.column != column and c.kind != "values")
    )


def listed_values(sheet, area: Area, column: int) -> list[str]:
    """column_values() for the column's checklist."""
    return column_values(sheet, area, column, _unlisted_rows(sheet, area, column))


def checked_values(sheet, area: Area, column: int) -> set[str]:
    """Checked values of a column, casefolded. For values not listed whether its own criterion
    allows them."""
    texts = _column_texts(sheet, area, column)
    unlisted, hidden = _unlisted_rows(sheet, area, column), hidden_rows(sheet, area)
    listed = {text for r, text in texts.items() if r not in unlisted}
    own_hidden = _hidden_by(sheet, area, (c for c in area.criteria if c.column == column))
    return {
        text for r, text in texts.items() if r not in (hidden if text in listed else own_hidden)
    }


def filtered_columns(sheet, area: Area) -> set[int]:
    """Columns with a criterion or an unchecked value in their checklist."""
    out = {c.column for c in area.criteria}
    hidden = hidden_rows(sheet, area)
    unchecked = hidden - _hidden_by(sheet, area, (c for c in area.criteria if c.kind != "values"))
    if unchecked:
        for column in set(range(area.data.cols)) - out:
            texts = _column_texts(sheet, area, column)
            shown = {text for r, text in texts.items() if r not in hidden}
            if any(texts[r] not in shown for r in unchecked):
                out.add(column)
    return out


def _values_criterion(sheet, area: Area, column: int, allowed: set[str]) -> Criterion | None:
    """None: all values of the column are allowed."""
    values = column_values(sheet, area, column)
    kept = tuple(v for v in values if v.casefold() in allowed)
    return Criterion(column, "values", kept) if len(kept) < len(values) else None


def _allow_rows(sheet, area: Area, criterion: Criterion, rows: set[int]) -> Criterion | None:
    """The criterion by value extended by the values of `rows`."""
    hidden = _hidden_by(sheet, area, (criterion,))
    if not rows & hidden:
        return criterion
    texts = _column_texts(sheet, area, criterion.column)
    allowed = {text for r, text in texts.items() if r not in hidden or r in rows}
    return _values_criterion(sheet, area, criterion.column, allowed)


def criteria_for_checked(
    sheet, area: Area, column: int, checked: set[str]
) -> tuple[Criterion, ...]:
    """The area's criteria after checking just the values `checked` (casefolded) of a column.

    Other columns' criteria by value only change for listed values they hide completely."""
    own = area.criterion(column)
    if checked == checked_values(sheet, area, column) and (own is None or own.kind == "values"):
        return area.criteria
    others = [c for c in area.criteria if c.column != column]
    hidden, unlisted = _hidden_by(sheet, area, others), _unlisted_rows(sheet, area, column)
    texts = _column_texts(sheet, area, column)
    reachable = {text for r, text in texts.items() if r not in hidden}
    needed = {r for r, text in texts.items() if text in checked and text not in reachable}
    # no row a condition hides, so conditions stay
    criteria = [_allow_rows(sheet, area, c, needed - unlisted) for c in others]
    criteria.append(_values_criterion(sheet, area, column, checked))
    return tuple(c for c in criteria if c is not None)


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
