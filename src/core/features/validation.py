# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Data validation.

Each cell is covered by at most one rule (the first containing it). A rule
restricts typed input (numbers, dates, times or text lengths against 1–2
bounds, list items, or a custom formula) and carries an input message and
error alert.

Like Excel, only typed input is checked (picked list items are valid), not
pasted, filled or calculated values.

Formula texts (bounds, list sources, custom formulas) are canonical, without
'=', written for the anchor (top-left of the first range) and shifted for
other cells. A list source is a string literal of comma-separated items
(`"Yes,No"`, as in xlsx) or a formula giving a range or array.
"""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache

from ..base.address import Range
from ..base.values import (
    COMPARISONS,
    CellError,
    FormulaError,
    compare,
    compare_numbers,
    is_number,
    to_bool,
    to_text,
)
from ..evaluation.evaluator import (
    ArrayValue,
    Context,
    MultiRange,
    RangeValue,
    evaluate,
    evaluate_node,
)
from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Number, String
from ..formula.refshift import shift_for_copy
from ..model import rule_ranges
from ..model.sheet import Cell
from ..model.validation_rule import BOUNDED, KINDS, OPERATORS, STYLES, ValidationRule
from ..text.formatting import GENERAL, canonical_number, format_value, parse_input

LIST_LIMIT = 10_000  # items offered by a drop-down


def bound_count(rule: ValidationRule) -> int:
    """Number of formulas a rule needs."""
    if rule.kind in BOUNDED:
        return 2 if rule.operator in ("between", "notBetween") else 1
    return 0 if rule.kind == "any" else 1


@lru_cache(maxsize=512)
def _tree(text: str):
    return parse_formula("=" + text)


def is_valid(rule: ValidationRule) -> bool:
    if rule.kind not in KINDS or rule.style not in STYLES or not rule.ranges:
        return False
    if rule.kind in BOUNDED and rule.operator not in OPERATORS:
        return False
    if len(rule.values) < bound_count(rule):
        return False
    try:
        for text in rule.values[: bound_count(rule)]:
            _tree(text)
    except ParseError:
        return False
    return True


def rule_at(sheet, row: int, col: int) -> ValidationRule | None:
    for rule in sheet.validation:
        if any(rng.contains(row, col) for rng in rule.ranges):
            return rule
    return None


def rules_in(sheet, area: Range) -> list[ValidationRule]:
    """Rules covering cells of area."""
    return [
        rule
        for rule in sheet.validation
        if any(rng.intersect(area) is not None for rng in rule.ranges)
    ]


# ---------------------------------------------------------------- checking


def _evaluate_at(
    wb, sheet, rule: ValidationRule, index: int, r: int, c: int, scalar_only: bool = True
):
    top, left = rule.anchor
    tree = shift_for_copy(_tree(rule.values[index]), r - top, c - left)
    ctx = Context(wb, sheet, r, c)
    if scalar_only:
        return evaluate(tree, ctx)
    try:
        return evaluate_node(tree, ctx)
    except FormulaError as e:
        return e.error
    except ZeroDivisionError, OverflowError, ValueError, RecursionError:
        return None


def _flatten(result) -> list:
    if isinstance(result, MultiRange):
        return [v for part in result.parts for v in _flatten(part)]
    if isinstance(result, ArrayValue):
        return [v for row in result.matrix for v in row]
    if isinstance(result, RangeValue):
        rows, cols = result.used_shape()
        rows, cols = min(rows, result.rows), min(cols, result.cols)
        return [result.get(i, j) for i in range(rows) for j in range(cols)]
    return [result]


def _literal_items(rule: ValidationRule) -> list[str] | None:
    """Items of a literal list source (None for a range source)."""
    try:
        tree = _tree(rule.values[0])
    except ParseError, IndexError:
        return None
    if not isinstance(tree, String):
        return None
    return [s for item in tree.value.split(",") if (s := item.strip())]


def _typed_value(text: str):
    parsed = parse_input(text, GENERAL)
    return parsed.value if parsed.kind == "value" else text


@dataclass(frozen=True, slots=True)
class Item:
    """List drop-down entry."""

    value: object  # what the cell shows (number, text, bool)
    raw: str  # what is written into the cell
    number_format: str | None = None  # format of the source cell, if any


def _raw_for_value(value) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if is_number(value):
        return canonical_number(value)
    text = str(value)
    parsed = parse_input(text, GENERAL)
    if parsed.kind == "value" and parsed.value == text and not text.startswith("'"):
        return text
    return "'" + text


def list_items(wb, sheet, rule: ValidationRule, r: int, c: int) -> list[Item]:
    """Skips empty cells and errors; keeps duplicates (like Excel)."""
    if rule.kind != "list" or not rule.values:
        return []
    literal = _literal_items(rule)
    if literal is not None:
        return [
            Item(_typed_value(t), ("'" + t) if t.startswith("=") else t)
            for t in literal[:LIST_LIMIT]
        ]
    try:
        result = _evaluate_at(wb, sheet, rule, 0, r, c, scalar_only=False)
    except ParseError, IndexError:
        return []
    items = []
    if isinstance(result, RangeValue):
        # keep source cell number formats (dates stay dates)
        rng = result.range
        rows, cols = result.used_shape()
        for i in range(min(rows, rng.rows)):
            for j in range(min(cols, rng.cols)):
                cell = result.sheet.cell(rng.top + i, rng.left + j)
                if cell is None or cell.value is None or isinstance(cell.value, CellError):
                    continue
                if isinstance(cell.value, str) and cell.value == "":
                    continue
                fmt = cell.style.number_format
                items.append(Item(cell.value, _raw_for_value(cell.value), fmt))
                if len(items) >= LIST_LIMIT:
                    return items
        return items
    for v in _flatten(result):
        if v is None or isinstance(v, CellError) or v == "":
            continue
        items.append(Item(v, _raw_for_value(v)))
        if len(items) >= LIST_LIMIT:
            break
    return items


def list_match(wb, sheet, rule: ValidationRule, r: int, c: int, value) -> Item | None:
    if isinstance(value, str):
        value = value.strip(" ")
    return next(
        (item for item in list_items(wb, sheet, rule, r, c) if same_value(value, item.value)),
        None,
    )


def list_spelling(wb, sheet, r: int, c: int, raw: str, number_format: str = GENERAL) -> str:
    """For list rules, use the spelling defined by the rule."""
    rule = rule_at(sheet, r, c)
    if rule is None or rule.kind != "list":
        return raw
    parsed = parse_input(raw, number_format)
    if parsed.kind == "formula":
        return raw
    item = list_match(wb, sheet, rule, r, c, parsed.value)
    return raw if item is None else item.raw


def same_value(a, b) -> bool:
    if isinstance(a, str) and not isinstance(b, str):
        a = _typed_value(a)
    if isinstance(b, str) and not isinstance(a, str):
        b = _typed_value(b)
    try:
        return compare(a, b) == 0
    except FormulaError:
        return False


def _blank_bound(wb, sheet, rule: ValidationRule, index: int, r: int, c: int) -> bool:
    v = _evaluate_at(wb, sheet, rule, index, r, c, scalar_only=False)
    if isinstance(v, RangeValue) and v.rows == v.cols == 1:
        v = v.get(0, 0)
    return v is None


def _meets_bounds(operator: str, x: float, bounds: list[float]) -> bool:
    if operator in ("between", "notBetween"):
        lo, hi = min(bounds), max(bounds)
        inside = lo <= x <= hi
        return inside if operator == "between" else not inside
    return COMPARISONS[operator](compare_numbers(x, bounds[0]))


@contextmanager
def _with_candidate(sheet, r: int, c: int, value):
    """Temporarily put `value` into (r, c) so formulas see it."""
    cell = sheet.cells.get((r, c))
    if cell is None:
        sheet.cells[(r, c)] = Cell(value=value)
        try:
            yield
        finally:
            del sheet.cells[(r, c)]
            sheet.invalidate_extent()
    else:
        old = cell.value
        cell.value = value
        try:
            yield
        finally:
            cell.value = old


def check(wb, sheet, rule: ValidationRule, r: int, c: int, value) -> bool:
    """Whether `value` may be entered into (r, c) under `rule`."""
    if rule.kind == "any":
        return True
    if value is None or value == "":
        return rule.ignore_blank
    if isinstance(value, CellError):
        return False
    try:
        if rule.kind == "custom":
            with _with_candidate(sheet, r, c, value):
                result = _evaluate_at(wb, sheet, rule, 0, r, c)
            return not isinstance(result, CellError) and to_bool(result)
        if rule.kind == "list":
            return list_match(wb, sheet, rule, r, c, value) is not None
        if rule.kind == "length":
            x = float(len(to_text(value)))
        elif is_number(value):
            x = float(value)
            if rule.kind == "whole" and x != int(x):
                return False
            if rule.kind == "time" and not 0 <= x < 1:
                return False
        else:
            return False
        bounds = []
        for i in range(bound_count(rule)):
            if _blank_bound(wb, sheet, rule, i, r, c):
                return True
            b = _evaluate_at(wb, sheet, rule, i, r, c)
            if isinstance(b, bool) or not is_number(b):
                return False
            bounds.append(float(b))
        return _meets_bounds(rule.operator, x, bounds)
    except ParseError, IndexError, FormulaError:
        return False


def violation(
    wb, sheet, r: int, c: int, raw: str, number_format: str = GENERAL
) -> ValidationRule | None:
    """Rule violated by typed input (canonical raw), if any; formulas by result."""
    rule = rule_at(sheet, r, c)
    if rule is None or rule.kind == "any":
        return None
    parsed = parse_input(raw, number_format)
    if parsed.kind == "formula":
        try:
            value = evaluate(parse_formula(raw), Context(wb, sheet, r, c))
        except ParseError:
            return None
    else:
        value = parsed.value
    return None if check(wb, sheet, rule, r, c, value) else rule


INVALID_LIMIT = 10_000  # cells checked per call of invalid_cells


def invalid_cells(wb, sheet, area: Range | None = None) -> list[tuple[int, int]]:
    """Non-empty cells (in area, else anywhere) breaking their rule, e.g.
    pasted values, values predating the rule, changed formula results."""
    rows, cols = sheet.extent()
    if not rows or not cols:
        return []
    used = Range(0, 0, rows - 1, cols - 1)
    area = used if area is None else area.intersect(used)
    out, checked = [], 0
    for rule in sheet.validation:
        if rule.kind == "any":
            continue
        for rng in rule.ranges:
            part = rng.intersect(area) if area is not None else None
            if part is None:
                continue
            for r, c, cell in sheet.iter_range(part):
                value = cell.value
                if value is None or value == "" or rule_at(sheet, r, c) is not rule:
                    continue
                checked += 1
                if checked > INVALID_LIMIT:
                    return sorted(set(out))
                if not check(wb, sheet, rule, r, c, value):
                    out.append((r, c))
    return sorted(set(out))


def error_texts(rule: ValidationRule) -> tuple[str, str]:
    """(title, message) of the error alert, with Excel-like defaults."""
    title = rule.error_title or _("Invalid Value")
    message = rule.error or _("The value doesn’t match the data validation rules for this cell.")
    return title, message


# ------------------------------------------------------------ restructuring


def reanchored(rule: ValidationRule, ranges: tuple[Range, ...]) -> ValidationRule:
    """Formulas follow a changed anchor."""
    old_top, old_left = rule.anchor
    new = replace(rule, ranges=ranges)
    drow, dcol = new.ranges[0].top - old_top, new.ranges[0].left - old_left
    if (drow or dcol) and rule.values:
        new = rule_ranges.rewrite_values(new, lambda t: shift_for_copy(t, drow, dcol))
    return new


def rewrite_formulas(rules: list[ValidationRule], fn) -> list[ValidationRule]:
    """Apply fn(tree) to the formulas of all rules."""
    return [rule_ranges.rewrite_values(rule, fn) for rule in rules]


insert_lines = rule_ranges.insert_lines
delete_lines = rule_ranges.delete_lines


def remove_area(rules: list[ValidationRule], area: Range) -> list[ValidationRule]:
    """Rules without the cells of area."""
    out = []
    for rule in rules:
        ranges = tuple(p for rng in rule.ranges for p in rng.subtract(area))
        if ranges == rule.ranges:
            out.append(rule)
        elif ranges:
            out.append(reanchored(rule, ranges))
    return out


def apply(
    rules: list[ValidationRule], area: Range, rule: ValidationRule | None
) -> list[ValidationRule]:
    """Set area's validation to `rule` (ranges replaced by area); None removes."""
    out = remove_area(rules, area)
    if rule is not None:
        out.append(replace(rule, ranges=(area,)))
    return out


def extract(
    rules: list[ValidationRule], area: Range
) -> tuple[list[ValidationRule], list[ValidationRule]]:
    """(rules without area, parts inside area); parts keep their position
    and get their own anchor."""
    parts = []
    for rule in rules:
        inside = tuple(p for rng in rule.ranges if (p := rng.intersect(area)) is not None)
        if inside:
            parts.append(reanchored(rule, inside))
    return remove_area(rules, area), parts


def shifted(rules: list[ValidationRule], drow: int, dcol: int) -> list[ValidationRule]:
    """Rules moved by (drow, dcol); formulas stay unchanged."""
    return [
        replace(
            rule,
            ranges=tuple(r.shifted(drow, dcol) for r in rule.ranges),
        )
        for rule in rules
    ]


def take(
    rules: list[ValidationRule], area: Range, fn
) -> tuple[list[ValidationRule], list[ValidationRule]]:
    """Cut + paste, step 1: (rules without area, parts inside it with fn(tree)
    applied to their formulas)."""
    rest, parts = extract(rules, area)
    return rest, rewrite_formulas(parts, fn)


def put(
    rules: list[ValidationRule], area: Range, carried: list[ValidationRule], drow: int, dcol: int
) -> list[ValidationRule]:
    """Cut + paste, step 2: carried parts moved by (drow, dcol) replace the
    rules on destination area."""
    return remove_area(rules, area) + shifted(carried, drow, dcol)


# ---------------------------------------------------------------- user text


def shift_values(values: tuple[str, ...], drow: int, dcol: int) -> tuple[str, ...]:
    """Rewrite formulas for the cell (drow, dcol) away."""
    if not (drow or dcol):
        return values
    shift = lambda t: shift_for_copy(t, drow, dcol)
    return rule_ranges.rewrite_values(ValidationRule((), values=values), shift).values


def value_text(kind: str, text: str, loc) -> str:
    """Canonical rule formula -> editable text in `loc`: bounds as numbers,
    dates or times where possible, list items with the locale's separator,
    formulas with '='."""
    try:
        tree = _tree(text)
    except ParseError:
        return "=" + text
    if kind == "list" and isinstance(tree, String):
        return f"{loc.arg_sep} ".join(s for item in tree.value.split(",") if (s := item.strip()))
    if kind in BOUNDED and isinstance(tree, Number):
        x = tree.value
        if kind == "date" and x == int(x):
            return format_value(x, loc.date_format, loc)
        if kind == "time" and 0 <= x < 1:
            seconds = round(x * 86400) % 60
            return format_value(x, "hh:mm:ss" if seconds else "hh:mm", loc)
        return loc.localize_number(canonical_number(x))
    return to_formula(tree, loc)


def parse_value(kind: str, text: str, loc) -> str:
    """User text in `loc` -> canonical rule formula (no '='); raises ValueError."""
    text = text.strip()
    if not text:
        raise ValueError("empty")
    if text.startswith("="):
        if len(text) == 1:
            raise ValueError("empty formula")
        try:
            return to_formula(parse_formula(text, loc))[1:]
        except ParseError as e:
            raise ValueError(str(e)) from e
    if kind == "custom":
        return parse_value(kind, "=" + text, loc)
    if kind == "list":
        items = [item.strip() for item in text.split(loc.arg_sep)]
        items = [item for item in items if item]
        # xlsx keeps list items in one comma-separated string
        if not items or any("," in item for item in items):
            raise ValueError("list items cannot contain commas")
        return '"' + ",".join(items).replace('"', '""') + '"'
    parsed = parse_input(text, GENERAL, loc)
    if parsed.kind != "value" or isinstance(parsed.value, bool) or not is_number(parsed.value):
        raise ValueError("not a number")
    return canonical_number(float(parsed.value))
