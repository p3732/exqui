# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell notes (Excel's classic notes, not threaded comments).

Sheet.notes is {(row, col): Note}, tied to the position, not the content:
survives clearing contents.
"""

from dataclasses import dataclass

Notes = dict[tuple[int, int], "Note"]


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    author: str = ""
    visible: bool = False  # always shown, not only on hover

    def to_data(self):
        """.exqui JSON: text, or {"text", "author"[, "visible"]} if author/visible set."""
        if not self.author and not self.visible:
            return self.text
        out = {"text": self.text, "author": self.author}
        if self.visible:
            out["visible"] = True
        return out

    @classmethod
    def from_data(cls, data) -> Note:
        if isinstance(data, str):
            return cls(data)
        return cls(
            str(data.get("text", "")), str(data.get("author", "")), bool(data.get("visible", False))
        )
