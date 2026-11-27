# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Conditional formatting.

Rules are ordered (first = highest priority). A rule applies a partial style
(FORMAT_KEYS) where its condition holds, or colors by value (color scale). As
in Excel, conditions are written for the top-left cell of the first range and
shifted for other cells. Only the displayed style changes.

Formula texts are canonical (English syntax, '.' decimals) without '='.
"""

from dataclasses import dataclass, field, replace
from functools import lru_cache

from ..base.address import Range
from ..base.values import CellError, is_number, number_from_text
from ..evaluation.evaluator import Context, evaluate
from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Binary, Call, Number, Ref, String
from ..formula.refshift import shift_for_copy
from ..model import rule_ranges
from ..model.format_rule import THRESHOLD_KINDS, FormatRule, make_format
from ..model.sheet import DEFAULT_STYLE, Cell
from ..text.formatting import GENERAL
from ..text.userinput import localize_formula, to_raw
from ..util.colors import contrast_text, mix

# ---------------------------------------------------------------- conditions


def _value_tree(text: str):
    return parse_formula("=" + text)


@lru_cache(maxsize=512)
def condition(rule: FormatRule):
    """AST true where the rule applies, relative to its anchor; None for color
    scales. Raises ParseError."""
    top, left = rule.anchor
    ref = Ref(None, top, left)
    if rule.kind == "formula":
        return _value_tree(rule.values[0])
    if rule.kind == "text":
        text = String(rule.values[0] if rule.values else "")
        search = Call("SEARCH", (text, ref))
        n = Number(float(len(text.value)))
        return {
            "contains": Call("ISNUMBER", (search,)),
            "notContains": Call("ISERROR", (search,)),
            "beginsWith": Binary("=", Call("LEFT", (ref, n)), text),
            "endsWith": Binary("=", Call("RIGHT", (ref, n)), text),
        }[rule.operator]
    if rule.kind == "cell":
        a = _value_tree(rule.values[0])
        if rule.operator in ("between", "notBetween"):
            b = _value_tree(rule.values[1])
            lo, hi = Call("MIN", (a, b)), Call("MAX", (a, b))
            if rule.operator == "between":
                return Call("AND", (Binary(">=", ref, lo), Binary("<=", ref, hi)))
            return Call("OR", (Binary("<", ref, lo), Binary(">", ref, hi)))
        return Binary(rule.operator, ref, a)
    return None


def is_valid(rule: FormatRule) -> bool:
    try:
        if rule.kind == "scale":
            stops = rule.scale_thresholds()
            return (
                len(rule.colors) in (2, 3)
                and len(stops) == len(rule.colors)
                and all(
                    kind in THRESHOLD_KINDS
                    and (kind in ("min", "max") or _number(value) is not None)
                    for kind, value in stops
                )
            )
        condition(rule)
        return True
    except ParseError, IndexError, KeyError:
        return False


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, CellError) or value is None:
        return False
    if is_number(value):
        return value != 0
    return False


# cap on cached (rule, cell) results between workbook changes; scrolling a big
# sheet would otherwise collect one entry per visited cell and rule
MAX_CACHED_MATCHES = 200_000


@dataclass
class Evaluator:
    """Cached rule evaluation; clear() after every workbook change."""

    workbook: object
    _cache: dict = field(default_factory=dict)
    _scales: dict = field(default_factory=dict)

    def clear(self) -> None:
        self._cache.clear()
        self._scales.clear()

    def styles(self, sheet, region: Range) -> dict[tuple[int, int], dict]:
        """{(row, col): style changes} for matching cells of region; higher
        priority wins per field."""
        out: dict[tuple[int, int], dict] = {}
        stopped: set[tuple[int, int]] = set()
        for rule in sheet.conditional:
            for rng in rule.ranges:
                part = rng.intersect(region)
                if part is None:
                    continue
                for pos in part.cells():
                    if pos in stopped:
                        continue
                    changes = self._match(sheet, rule, *pos)
                    if not changes:
                        continue
                    target = out.setdefault(pos, {})
                    for k, v in changes.items():
                        target.setdefault(k, v)
                    if rule.stop:
                        stopped.add(pos)
        return out

    def _match(self, sheet, rule: FormatRule, r: int, c: int) -> dict | None:
        key = (id(sheet), rule, r, c)
        if key in self._cache:
            return self._cache[key]
        if rule.kind == "scale":
            result = self._scale(sheet, rule, r, c)
        else:
            try:
                tree = condition(rule)
            except ParseError, IndexError, KeyError:
                tree = None
            result = None
            if tree is not None:
                top, left = rule.anchor
                shifted = shift_for_copy(tree, r - top, c - left)
                value = evaluate(shifted, Context(self.workbook, sheet, r, c))
                result = rule.changes() if _truthy(value) else None
        if len(self._cache) >= MAX_CACHED_MATCHES:
            self._cache.clear()  # cheap to rebuild for visible cells
        self._cache[key] = result
        return result

    def _scale(self, sheet, rule: FormatRule, r: int, c: int) -> dict | None:
        value = sheet.value(r, c)
        if not is_number(value) or isinstance(value, bool):
            return None
        key = (id(sheet), rule)
        if key not in self._scales:
            numbers = sorted(
                v
                for rng in rule.ranges
                for _r, _c, cell in sheet.iter_range(rng)
                if is_number(v := cell.value)
            )
            self._scales[key] = numbers
        numbers = self._scales[key]
        if not numbers:
            return None
        stops = [threshold(kind, text, numbers) for kind, text in rule.scale_thresholds()]
        colors = rule.colors
        if value <= stops[0]:
            bg = colors[0]
        elif value >= stops[-1]:
            bg = colors[-1]
        else:
            i = next(k for k in range(1, len(stops)) if value <= stops[k])
            lo, hi = stops[i - 1], stops[i]
            t = 0.0 if hi <= lo else (value - lo) / (hi - lo)
            bg = mix(colors[i - 1], colors[i], t)
        changes = {"bg": bg}
        if sheet.style(r, c).fg is None:
            # automatic fg follows the theme (light in dark mode): force contrast
            changes["fg"] = contrast_text(bg)
        return changes


def _number(text: str) -> float | None:
    try:
        return float(text)
    except TypeError, ValueError:
        return None


def threshold(kind: str, text: str, numbers: list[float]) -> float:
    """Threshold value over the rule's sorted numbers."""
    lo, hi = numbers[0], numbers[-1]
    if kind == "min":
        return lo
    if kind == "max":
        return hi
    x = _number(text) or 0.0
    if kind == "num":
        return x
    if kind == "percent":
        return lo + (hi - lo) * x / 100
    # percentile like PERCENTILE.INC
    k = (len(numbers) - 1) * min(max(x, 0.0), 100.0) / 100
    below = int(k)
    above = min(below + 1, len(numbers) - 1)
    return numbers[below] + (numbers[above] - numbers[below]) * (k - below)


def shown(cell: Cell | None, changes: dict | None) -> Cell | None:
    """cell with style changes applied; None becomes a style-only cell."""
    if not changes:
        return cell
    if cell is None:
        return Cell(style=DEFAULT_STYLE.with_(**changes))
    return replace(cell, style=cell.style.with_(**changes))


# ------------------------------------------------------------ restructuring


def _rewrite_values(rule: FormatRule, fn) -> FormatRule:
    if rule.kind not in ("cell", "formula"):
        return rule
    return rule_ranges.rewrite_values(rule, fn)


def rewrite_formulas(rules: list[FormatRule], fn) -> list[FormatRule]:
    return [_rewrite_values(rule, fn) for rule in rules]


insert_lines = rule_ranges.insert_lines
delete_lines = rule_ranges.delete_lines


def value_formula(text: str, loc) -> str:
    """User-typed value (in loc) -> canonical formula text without "=";
    non-numbers/booleans become string literals."""
    text = text.strip()
    if text.startswith("="):
        return to_formula(parse_formula(text, loc))[1:]
    raw, _fmt = to_raw(text, GENERAL, loc)
    if number_from_text(raw) is not None:
        return raw
    if raw.upper() in ("TRUE", "FALSE"):
        return raw.upper()
    return '"' + text.replace('"', '""') + '"'


def describe(rule: FormatRule) -> str:
    """Translated short description, e.g. 'Cell value > 10'."""
    v = rule.values
    if rule.kind == "cell":
        if rule.operator == "between":
            return _("Cell value between {low} and {high}").format(low=v[0], high=v[1])
        if rule.operator == "notBetween":
            return _("Cell value not between {low} and {high}").format(low=v[0], high=v[1])
        op = {">=": "≥", "<=": "≤", "<>": "≠"}.get(rule.operator, rule.operator)
        return _("Cell value {operator} {value}").format(operator=op, value=v[0])
    if rule.kind == "text":
        verb = {
            "contains": _("contains"),
            "notContains": _("does not contain"),
            "beginsWith": _("begins with"),
            "endsWith": _("ends with"),
        }[rule.operator]
        return _("Text {verb} “{text}”").format(verb=verb, text=v[0])
    if rule.kind == "formula":
        return _("Formula ={formula}").format(formula=v[0])
    return _("Color scale")


# -------------------------------------------------------------- rule editing

# rule types offered for editing: (kind, operator)
RULE_TYPES = [
    ("cell", ">"),
    ("cell", ">="),
    ("cell", "<"),
    ("cell", "<="),
    ("cell", "="),
    ("cell", "<>"),
    ("cell", "between"),
    ("cell", "notBetween"),
    ("text", "contains"),
    ("text", "notContains"),
    ("text", "beginsWith"),
    ("text", "endsWith"),
    ("formula", ""),
    ("scale", ""),
]
# preset formats, as in other spreadsheets
FORMATS = [
    make_format(bg="#ffc7ce", fg="#9c0006"),
    make_format(bg="#ffeb9c", fg="#9c5700"),
    make_format(bg="#c6efce", fg="#006100"),
    make_format(bg="#ffc7ce"),
    make_format(fg="#9c0006"),
    make_format(bold=True),
]
# threshold kinds offered for the lowest, middle and highest color
MIN_KINDS = ["min", "num", "percent", "percentile"]
MID_KINDS = ["num", "percent", "percentile"]
MAX_KINDS = ["max", "num", "percent", "percentile"]
# preset color scales
SCALES = [
    ("#63be7b", "#ffeb84", "#f8696b"),
    ("#f8696b", "#ffeb84", "#63be7b"),
    ("#ffffff", "#63be7b"),
    ("#ffffff", "#f8696b"),
]


def value_text(kind: str, value: str, loc) -> str:
    """Stored rule value as typed: formulas localized, texts unquoted."""
    if kind == "text":
        return value
    try:
        tree = parse_formula("=" + value)
    except ParseError:
        return value
    if kind == "cell" and isinstance(tree, String):
        return tree.value
    text = localize_formula("=" + value, loc)
    return text if kind == "formula" else text[1:]


def parse_thresholds(stops: list[tuple[str, str]], loc) -> tuple | None:
    """Color scale thresholds from (kind, typed value) per color: () if
    defaults, None if a value is not a number."""
    out = []
    for kind, text in stops:
        if kind in ("min", "max"):
            out.append((kind, ""))
            continue
        try:
            raw, _fmt = to_raw(text.strip(), GENERAL, loc)
            float(raw)
        except ParseError, ValueError:
            return None
        out.append((kind, raw))
    defaults = FormatRule((), "scale", colors=("#000000",) * len(stops)).scale_thresholds()
    return () if tuple(out) == defaults else tuple(out)


def rule_from_input(ranges, kind: str, operator: str, texts: list[str], fmt: dict, loc):
    """Cell, text or formula rule from typed values (in loc); None if
    incomplete or invalid."""
    if not fmt or not texts or not texts[0].strip():
        return None
    first = texts[0]
    try:
        if kind == "cell":
            values = [value_formula(first, loc)]
            if operator in ("between", "notBetween"):
                if len(texts) < 2 or not texts[1].strip():
                    return None
                values.append(value_formula(texts[1], loc))
            rule = FormatRule(ranges, kind, operator, tuple(values), fmt)
        elif kind == "text":
            rule = FormatRule(ranges, kind, operator, (first,), fmt)
        else:
            text = first if first.startswith("=") else "=" + first
            rule = FormatRule(ranges, kind, "", (to_formula(parse_formula(text, loc))[1:],), fmt)
    except ParseError, ValueError:
        return None
    return rule if is_valid(rule) else None
