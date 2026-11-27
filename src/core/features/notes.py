"""Cell notes (GTK-free).

Sheet.notes is {(row, col): Note}, tied to the position (core.positions), not
the content: survives clearing contents. Excel's classic notes, not threaded
comments.
"""

from dataclasses import dataclass

Notes = dict[tuple[int, int], "Note"]


@dataclass(frozen=True, slots=True)
class Note:
    text: str
    author: str = ""
    visible: bool = False  # always shown, not only on hover

    def to_data(self):
        """.exqui JSON: plain text, or {"text", "author"[, "visible"]} if
        author or visible is set."""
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
