# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Stored filter state of a table or AutoFilter: criteria per column, last
sort, their native-format form, and how they follow column inserts/deletes.
"""

from dataclasses import dataclass, replace

from ..base.address import Axis, Range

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


def shift_column(offset: int, left: int, index: int, count: int, delete: bool) -> int | None:
    """Column offset after inserting/deleting `count` columns at `index`,
    relative to the new left; None if deleted."""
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
    """(column offset, descending) after a column change; None if its column is deleted."""
    if sort is None or axis != Axis.COL:
        return sort
    column = shift_column(sort[0], left, index, count, delete)
    return None if column is None else (column, sort[1])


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
