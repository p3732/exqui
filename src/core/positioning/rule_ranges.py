"""Range bookkeeping for rule lists (GTK-free).

Rules are frozen dataclasses with a `ranges` tuple; rules left without
ranges are dropped.
"""

from dataclasses import replace

from ..formula import ParseError, parse_formula, to_formula
from ..model.address import Axis, Range, deleting, inserting, respan


def insert_lines(rules: list, axis: Axis, index: int, count: int) -> list:
    """Ranges move or grow like references."""
    return _respan(rules, axis, inserting(index, count, axis.limit - 1, "clip"))


def delete_lines(rules: list, axis: Axis, index: int, count: int) -> list:
    """Ranges shrink; fully deleted ranges are dropped."""
    return _respan(rules, axis, deleting(index, count))


def _respan(rules: list, axis: Axis, new_span) -> list:
    """Replace each range's span along axis by new_span(start, end); None
    drops the range."""
    out = []
    for rule in rules:
        ranges = [r for r in (respan(rng, axis, new_span) for rng in rule.ranges) if r is not None]
        if ranges:
            out.append(replace(rule, ranges=tuple(ranges)))
    return out


def rewrite_values(rule, fn):
    """rule with fn(tree) applied to its value formulas (no "="); unparsable
    values kept."""
    out = []
    for text in rule.values:
        try:
            out.append(to_formula(fn(parse_formula("=" + text)))[1:])
        except ParseError:
            out.append(text)
    return replace(rule, values=tuple(out))


def subtract(rng: Range, cut: Range) -> list[Range]:
    """Parts of rng outside cut (up to four rectangles)."""
    inner = rng.intersect(cut)
    if inner is None:
        return [rng]
    out = []
    if rng.top < inner.top:
        out.append(Range(rng.top, rng.left, inner.top - 1, rng.right))
    if inner.bottom < rng.bottom:
        out.append(Range(inner.bottom + 1, rng.left, rng.bottom, rng.right))
    if rng.left < inner.left:
        out.append(Range(inner.top, rng.left, inner.bottom, inner.left - 1))
    if inner.right < rng.right:
        out.append(Range(inner.top, inner.right + 1, inner.bottom, rng.right))
    return out
