# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Hyperlinks of cells and drawings."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Hyperlink:
    target: str
    tooltip: str = ""

    @property
    def internal(self) -> bool:
        return self.target.startswith("#")

    def to_data(self):
        """.exqui JSON: the target, or {"target", "tooltip"} if there is a tooltip."""
        return {"target": self.target, "tooltip": self.tooltip} if self.tooltip else self.target

    @classmethod
    def from_data(cls, data) -> Hyperlink:
        if isinstance(data, str):
            return cls(data)
        return cls(str(data.get("target", "")), str(data.get("tooltip", "")))
