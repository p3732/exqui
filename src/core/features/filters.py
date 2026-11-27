"""Filters (GTK-free): which rows of a range or table are shown.

A filter area is a header row over data rows: a table's (Table.criteria) or
the sheet's single AutoFilter on a plain range. Rows failing any column's
criteria go to sheet.rows.filtered (separate from manually hidden rows).
Filters are applied when they change, not on every edit (as elsewhere).
"""

import math
from dataclasses import dataclass, replace

from ..formula.functions.conditional import make_criterion
from ..model.address import Axis, Range, delete_span, insert_span
from ..model.values import CellError, is_number
from ..presentation.formatting import format_value

# condition operators: COUNTIF-style prefixes or text tests
CONDITIONS = (
    "=",
    "<>",
    ">",
    ">=",
    "<",
    "<=",
    "between",
    "contains",
    "notContains",
    "beginsWith",
    "endsWith",
)
TEXT_CONDITIONS = ("contains", "notContains", "beginsWith", "endsWith")


@dataclass(frozen=True, slots=True)
class Criterion:
    """Filter of one column (offset from the area's left column)."""

    column: int
    kind: str  # "values", "condition" or "top"
    values: tuple[str, ...] = ()  # values: shown texts that stay ("" = blank cells)
    operator: str = ""  # condition: CONDITIONS; top: "top" or "bottom"
    operands: tuple[str, ...] = ()  # condition: 1 (2 for between); top: the count
    percent: bool = False  # top: count is a percentage

    def to_dict(self) -> dict:
        out: dict = {"column": self.column, "kind": self.kind}
        for key in ("values", "operator", "operands", "percent"):
            value = getattr(self, key)
            if value:
                out[key] = list(value) if isinstance(value, tuple) else value
        return out

    @classmethod
    def from_dict(cls, data: dict) -> Criterion:
        return cls(
            int(data["column"]),
            str(data["kind"]),
            tuple(str(v) for v in data.get("values", ())),
            str(data.get("operator", "")),
            tuple(str(v) for v in data.get("operands", ())),
            bool(data.get("percent", False)),
        )


def state_to_dict(criteria: tuple[Criterion, ...], sort) -> dict:
    """Native-format dict of criteria and last sort; empty parts omitted."""
    out: dict = {}
    if criteria:
        out["criteria"] = [c.to_dict() for c in criteria]
    if sort is not None:
        out["sort"] = list(sort)
    return out


def state_from_dict(data: dict) -> tuple[tuple[Criterion, ...], tuple[int, bool] | None]:
    """(criteria, sort) as written by state_to_dict."""
    sort = data.get("sort")
    return (
        tuple(Criterion.from_dict(c) for c in data.get("criteria", ())),
        (int(sort[0]), bool(sort[1])) if sort else None,
    )


@dataclass(frozen=True, slots=True)
class AutoFilter:
    """Filter over a plain range (header row plus data rows)."""

    range: Range
    criteria: tuple[Criterion, ...] = ()
    sort: tuple[int, bool] | None = None  # (column offset, descending) of the last sort

    @property
    def data(self) -> Range:
        """Rows below the header (at least one, even for a header only)."""
        rng = self.range
        return Range(rng.top + 1, rng.left, max(rng.top + 1, rng.bottom), rng.right)

    def to_dict(self) -> dict:
        return {"range": self.range.to_a1(), **state_to_dict(self.criteria, self.sort)}

    @classmethod
    def from_dict(cls, data: dict) -> AutoFilter:
        return cls(Range.parse(data["range"]), *state_from_dict(data))


@dataclass(frozen=True, slots=True)
class Area:
    """Filterable region: header row, data rows and owner."""

    header: int | None  # row of the buttons (None: no header row)
    data: Range
    criteria: tuple[Criterion, ...]
    sort: tuple[int, bool] | None
    table: object = None  # core.tables.Table, or None for the sheet's AutoFilter
    buttons: bool = True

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
        top = area.header if area.header is not None else area.data.top
        if top <= row <= area.data.bottom and area.data.left <= col <= area.data.right:
            return area
    return None


# ------------------------------------------------------------ matching


def shown_text(cell) -> str:
    """Text a filter compares ("" for blank cells)."""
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
    numeric = _is_number_text(operands[0])
    if op in ("=", "<>") and not numeric:
        return lambda value, text: test(text)  # compare as shown (wildcards allowed)
    return lambda value, text: test(value)


def _is_number_text(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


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
    from ..editing.sorting import sort_key  # import cycle: sorting -> tables -> filters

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


def shift_column(offset: int, left: int, index: int, count: int, delete: bool) -> int | None:
    """Column offset from `left` after inserting/deleting `count` columns at
    `index`, relative to the new left; None if the column is deleted."""
    col = left + offset
    if delete:
        stop = index + count
        if index <= col < stop:
            return None
        new_col = col - count if col >= stop else col
        new_left = left if left < index else (index if left < stop else left - count)
    else:
        new_col = col + count if col >= index else col
        new_left = left + count if left >= index else left
    return new_col - new_left


def shift_criteria(criteria, axis: Axis, left: int, index: int, count: int, delete: bool):
    """Criteria after a column change (deleted columns lose theirs)."""
    if axis != Axis.COL:
        return criteria
    out = []
    for c in criteria:
        column = shift_column(c.column, left, index, count, delete)
        if column is not None:
            out.append(c if column == c.column else replace(c, column=column))
    return tuple(out)


def shift_sort(sort, axis: Axis, left: int, index: int, count: int, delete: bool):
    """(column offset, descending) sort after a column change; None if the
    sorted column is deleted."""
    if sort is None or axis != Axis.COL:
        return sort
    column = shift_column(sort[0], left, index, count, delete)
    return None if column is None else (column, sort[1])


def insert_lines(af: AutoFilter | None, axis: Axis, index: int, count: int):
    """AutoFilter after inserting lines; None when pushed past the sheet end."""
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
