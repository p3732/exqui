# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Data validation rules as stored.

Each cell is covered by at most one rule (the first containing it). Formula
texts (bounds, list sources, custom formulas) are canonical, without '=',
written for the anchor (top-left of the first range).
"""

from dataclasses import dataclass
from enum import StrEnum

from ..base.address import Range
from ..base.values import BoundaryOperator


class ValidationKind(StrEnum):
    ANY = "any"  # input message only
    WHOLE = "whole"
    DECIMAL = "decimal"
    LIST = "list"
    DATE = "date"
    TIME = "time"
    LENGTH = "length"
    CUSTOM = "custom"

    @property
    def bounded(self) -> bool:
        return self not in (ValidationKind.ANY, ValidationKind.LIST, ValidationKind.CUSTOM)


class Severity(StrEnum):
    STOP = "stop"
    WARNING = "warning"
    INFORMATION = "information"


@dataclass(frozen=True, slots=True)
class ValidationRule:
    ranges: tuple[Range, ...]
    kind: ValidationKind = ValidationKind.ANY
    operator: BoundaryOperator = BoundaryOperator.BETWEEN  # bounded kinds only
    values: tuple[str, ...] = ()  # bounds (1 or 2), list source or custom formula
    ignore_blank: bool = True
    dropdown: bool = True  # list: offer the items in the cell
    show_prompt: bool = True
    prompt_title: str = ""
    prompt: str = ""
    show_error: bool = True
    severity: Severity = Severity.STOP
    error_title: str = ""
    error: str = ""

    def __post_init__(self):
        # Convert kinds, operators and severities to enums; unknown ones stay str for is_valid()
        if self.kind in ValidationKind:
            object.__setattr__(self, "kind", ValidationKind(self.kind))
        if self.severity in Severity:
            object.__setattr__(self, "severity", Severity(self.severity))
        if self.operator in BoundaryOperator:
            object.__setattr__(self, "operator", BoundaryOperator(self.operator))

    @property
    def anchor(self) -> tuple[int, int]:
        return self.ranges[0].top, self.ranges[0].left

    @property
    def has_prompt(self) -> bool:
        return self.show_prompt and bool(self.prompt or self.prompt_title)

    # ------------------------------------------------------- (de)serializing

    _DEFAULTS = None  # filled below

    def to_dict(self) -> dict:
        out: dict = {"ranges": [r.to_a1() for r in self.ranges], "kind": self.kind}
        for key, default in ValidationRule._DEFAULTS.items():
            value = getattr(self, key)
            if value != default:
                out[key] = list(value) if isinstance(value, tuple) else value
        return out

    @classmethod
    def from_dict(cls, data: dict) -> ValidationRule:
        fields = {k: data[k] for k in cls._DEFAULTS if k in data}
        if "values" in fields:
            fields["values"] = tuple(str(v) for v in fields["values"])
        return cls(
            ranges=tuple(Range.parse(t) for t in data["ranges"]),
            kind=data.get("kind", "any"),
            **fields,
        )


ValidationRule._DEFAULTS = {
    k: getattr(ValidationRule((Range(0, 0, 0, 0),)), k)
    for k in ValidationRule.__slots__
    if k not in ("ranges", "kind")
}
