# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Range bookkeeping for rule lists.

Rules are frozen dataclasses with a `ranges` tuple; rules left without
ranges are dropped.
"""

from dataclasses import replace

from ..base.address import Axis, deleting, inserting, respan
from ..formula import ParseError, parse_formula, to_formula


def insert_lines(rules: list, axis: Axis, index: int, count: int) -> list:
    """Ranges move or grow like references."""
    return _respan(rules, axis, inserting(index, count, axis.limit - 1, "clip"))


def delete_lines(rules: list, axis: Axis, index: int, count: int) -> list:
    """Ranges shrink; fully deleted ranges are dropped."""
    return _respan(rules, axis, deleting(index, count))


def _respan(rules: list, axis: Axis, new_span) -> list:
    """Each range's axis span replaced by new_span(start, end); None drops it."""
    out = []
    for rule in rules:
        ranges = [r for r in (respan(rng, axis, new_span) for rng in rule.ranges) if r is not None]
        if ranges:
            out.append(replace(rule, ranges=tuple(ranges)))
    return out


def rewrite_values(rule, fn):
    """rule with fn(tree) applied to its value formulas (no "="); unparsable kept."""
    out = []
    for text in rule.values:
        try:
            out.append(to_formula(fn(parse_formula("=" + text)))[1:])
        except ParseError:
            out.append(text)
    return replace(rule, values=tuple(out))
