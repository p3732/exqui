"""Conditional formatting (GTK-free).

Rules are ordered (first = highest priority). A rule applies a partial style
(FORMAT_KEYS) where its condition holds, or colours by value (colour scale).
As in Excel, conditions are written for the top-left cell of the first range
and shifted for other cells. Only the displayed style changes.

Formula texts are canonical (English syntax, '.' decimals) without '='.
"""

from dataclasses import dataclass, field, replace
from functools import lru_cache

from ..formula import ParseError, parse_formula, to_formula
from ..formula.evaluator import Context, evaluate
from ..formula.nodes import Binary, Call, Number, Ref, String
from ..formula.refshift import shift_for_copy
from ..model.address import Range
from ..model.sheet import DEFAULT_STYLE, Cell
from ..model.values import CellError, is_number, number_from_text
from ..positioning import rule_ranges
from ..presentation.colors import EQUAL_CONTRAST, channels, luminance
from ..presentation.formatting import GENERAL
from ..presentation.userinput import localize_formula, to_raw

CELL_OPERATORS = (">", ">=", "<", "<=", "=", "<>", "between", "notBetween")
TEXT_OPERATORS = ("contains", "notContains", "beginsWith", "endsWith")
FORMAT_KEYS = ("bold", "italic", "underline", "strikethrough", "fg", "bg")
# colour scale thresholds (as in Excel): lowest/highest value, number,
# percent of the min..max span, percentile
THRESHOLD_KINDS = ("min", "max", "num", "percent", "percentile")


@dataclass(frozen=True, slots=True)
class Rule:
    ranges: tuple[Range, ...]
    kind: str  # "cell", "text", "formula", "scale"
    operator: str = ""  # cell: CELL_OPERATORS; text: TEXT_OPERATORS
    values: tuple[str, ...] = ()  # cell: formulas; text: the text; formula: the formula
    format: tuple[tuple[str, object], ...] = ()  # (style field, value), FORMAT_KEYS
    colors: tuple[str, ...] = ()  # scale: lowest, [middle,] highest value
    stop: bool = False  # no rules of lower priority for matching cells
    # scale: (THRESHOLD_KINDS entry, number text) per colour; () = the defaults
    thresholds: tuple[tuple[str, str], ...] = ()

    def scale_thresholds(self) -> tuple[tuple[str, str], ...]:
        """Colour scale thresholds, defaults filled in."""
        if self.thresholds:
            return self.thresholds
        if len(self.colors) == 3:
            return (("min", ""), ("percentile", "50"), ("max", ""))
        return (("min", ""), ("max", ""))

    @property
    def anchor(self) -> tuple[int, int]:
        return self.ranges[0].top, self.ranges[0].left

    def changes(self) -> dict:
        return dict(self.format)

    # ------------------------------------------------------- (de)serialising

    def to_dict(self) -> dict:
        out: dict = {"ranges": [r.to_a1() for r in self.ranges], "kind": self.kind}
        if self.operator:
            out["operator"] = self.operator
        if self.values:
            out["values"] = list(self.values)
        if self.format:
            out["format"] = dict(self.format)
        if self.colors:
            out["colors"] = list(self.colors)
        if self.stop:
            out["stop"] = True
        if self.thresholds:
            out["thresholds"] = [list(t) for t in self.thresholds]
        return out

    @classmethod
    def from_dict(cls, data: dict) -> Rule:
        fmt = {k: v for k, v in data.get("format", {}).items() if k in FORMAT_KEYS}
        return cls(
            ranges=tuple(Range.parse(t) for t in data["ranges"]),
            kind=data["kind"],
            operator=data.get("operator", ""),
            values=tuple(data.get("values", ())),
            format=tuple(sorted(fmt.items())),
            colors=tuple(data.get("colors", ())),
            stop=bool(data.get("stop", False)),
            thresholds=tuple((str(k), str(v)) for k, v in data.get("thresholds", ())),
        )


def make_format(**changes) -> tuple[tuple[str, object], ...]:
    return tuple(sorted((k, v) for k, v in changes.items() if k in FORMAT_KEYS and v))


# ---------------------------------------------------------------- conditions


def _value_tree(text: str):
    return parse_formula("=" + text)


@lru_cache(maxsize=512)
def condition(rule: Rule):
    """AST true where the rule applies, relative to its anchor; None for
    colour scales. Raises ParseError."""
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


def is_valid(rule: Rule) -> bool:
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


def contrast_text(background: str) -> str:
    """Black or white ('#rrggbb'), whichever contrasts more with background."""
    return "#000000" if luminance(*channels(background)) > EQUAL_CONTRAST else "#ffffff"


def _mix(a: str, b: str, t: float) -> str:
    ca = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*(round(x + (y - x) * t) for x, y in zip(ca, cb)))


# cached (rule, cell) results kept between workbook changes; scrolling through a
# big sheet would otherwise collect one entry per visited cell and rule
MAX_CACHED_MATCHES = 200_000


@dataclass
class Evaluator:
    """Evaluates rules with cached results; clear() after every workbook change."""

    workbook: object
    _cache: dict = field(default_factory=dict)
    _scales: dict = field(default_factory=dict)

    def clear(self) -> None:
        self._cache.clear()
        self._scales.clear()

    def styles(self, sheet, region: Range) -> dict[tuple[int, int], dict]:
        """{(row, col): style changes} for matching cells of region; higher
        priority wins per style field."""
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

    def _match(self, sheet, rule: Rule, r: int, c: int) -> dict | None:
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
            self._cache.clear()  # cheap to rebuild for the visible cells
        self._cache[key] = result
        return result

    def _scale(self, sheet, rule: Rule, r: int, c: int) -> dict | None:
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
            bg = _mix(colors[i - 1], colors[i], t)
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
    """Copy of cell with style changes applied; None becomes a style-only cell."""
    if not changes:
        return cell
    if cell is None:
        return Cell(style=DEFAULT_STYLE.with_(**changes))
    return replace(cell, style=cell.style.with_(**changes))


# ------------------------------------------------------------ restructuring


def _rewrite_values(rule: Rule, fn) -> Rule:
    if rule.kind not in ("cell", "formula"):
        return rule
    return rule_ranges.rewrite_values(rule, fn)


def rewrite_formulas(rules: list[Rule], fn) -> list[Rule]:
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


def describe(rule: Rule) -> str:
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


# ------------------------------------------------ rule editing (dialog input)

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
# threshold kinds offered for the lowest, middle and highest colour
MIN_KINDS = ["min", "num", "percent", "percentile"]
MID_KINDS = ["num", "percent", "percentile"]
MAX_KINDS = ["max", "num", "percent", "percentile"]
# preset colour scales
SCALES = [
    ("#63be7b", "#ffeb84", "#f8696b"),
    ("#f8696b", "#ffeb84", "#63be7b"),
    ("#ffffff", "#63be7b"),
    ("#ffffff", "#f8696b"),
]


def value_text(kind: str, value: str, loc) -> str:
    """Stored rule value as the user would type it: formulas localized,
    texts unquoted."""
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
    """Colour scale thresholds from (kind, typed value) per colour: () when
    they are the defaults, None if a value is not a number."""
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
    defaults = Rule((), "scale", colors=("#000000",) * len(stops)).scale_thresholds()
    return () if tuple(out) == defaults else tuple(out)


def rule_from_input(ranges, kind: str, operator: str, texts: list[str], fmt: dict, loc):
    """Cell, text or formula rule from typed values (in loc); None if they
    are incomplete or invalid."""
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
            rule = Rule(ranges, kind, operator, tuple(values), fmt)
        elif kind == "text":
            rule = Rule(ranges, kind, operator, (first,), fmt)
        else:
            text = first if first.startswith("=") else "=" + first
            rule = Rule(ranges, kind, "", (to_formula(parse_formula(text, loc))[1:],), fmt)
    except ParseError, ValueError:
        return None
    return rule if is_valid(rule) else None
