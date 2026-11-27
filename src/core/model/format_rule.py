# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Conditional formatting rules as stored.

Ordered (first = highest priority). A rule applies a partial style
(FORMAT_KEYS) where its condition holds, or colors by value (color scale).
As in Excel, conditions are written for the top-left cell of the first range
and shifted for other cells. Formula texts are canonical (English syntax, '.'
decimals) without '='.
"""

from dataclasses import dataclass

from ..base.address import Range

CELL_OPERATORS = (">", ">=", "<", "<=", "=", "<>", "between", "notBetween")
TEXT_OPERATORS = ("contains", "notContains", "beginsWith", "endsWith")
FORMAT_KEYS = ("bold", "italic", "underline", "strikethrough", "fg", "bg")
# color scale thresholds (as in Excel): lowest/highest value, number,
# percent of the min..max span, percentile
THRESHOLD_KINDS = ("min", "max", "num", "percent", "percentile")


@dataclass(frozen=True, slots=True)
class FormatRule:
    ranges: tuple[Range, ...]
    kind: str  # "cell", "text", "formula", "scale"
    operator: str = ""  # cell: CELL_OPERATORS; text: TEXT_OPERATORS
    values: tuple[str, ...] = ()  # cell: formulas; text: the text; formula: the formula
    format: tuple[tuple[str, object], ...] = ()  # (style field, value), FORMAT_KEYS
    colors: tuple[str, ...] = ()  # scale: lowest, [middle,] highest value
    stop: bool = False  # no rules of lower priority for matching cells
    # scale: (THRESHOLD_KINDS entry, number text) per color; () = the defaults
    thresholds: tuple[tuple[str, str], ...] = ()

    def scale_thresholds(self) -> tuple[tuple[str, str], ...]:
        """Color scale thresholds, defaults filled in."""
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

    # ------------------------------------------------------- (de)serializing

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
    def from_dict(cls, data: dict) -> FormatRule:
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
