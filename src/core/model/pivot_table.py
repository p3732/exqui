# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Pivot table definitions as stored (Sheet.pivots of the sheet showing them)."""

from dataclasses import dataclass

from ..base.address import Range, cell_name, parse_cell
from ..formula import parse_formula, to_formula


@dataclass(frozen=True, slots=True)
class PivotTable:
    name: str
    source: object  # absolute Area tree with sheet (header row first)
    anchor: tuple[int, int]  # top-left output cell on the pivot's sheet
    rows: tuple[str, ...] = ()  # field names (source header labels)
    cols: tuple[str, ...] = ()
    values: tuple[tuple[str, str], ...] = ()  # (field, function in FUNCTIONS)
    # (field, shown items as texts); rows whose field value is not shown are left out
    filters: tuple[tuple[str, tuple[str, ...]], ...] = ()
    row_totals: bool = True  # grand total row at the bottom
    col_totals: bool = True  # grand total columns (with column fields)
    # output area of the last refresh (saved, so a reloaded file can be cleared)
    area: Range | None = None

    @property
    def source_text(self) -> str:
        return to_formula(self.source)[1:]

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "source": self.source_text,
            "anchor": cell_name(*self.anchor),
            "rows": list(self.rows),
            "cols": list(self.cols),
            "values": [list(v) for v in self.values],
        }
        if self.filters:
            out["filters"] = [[f, list(items)] for f, items in self.filters]
        if not self.row_totals:
            out["row_totals"] = False
        if not self.col_totals:
            out["col_totals"] = False
        if self.area is not None:
            out["area"] = self.area.to_a1()
        return out

    @classmethod
    def from_dict(cls, data: dict) -> PivotTable:
        return cls(
            str(data["name"]),
            parse_formula("=" + str(data["source"])),
            parse_cell(str(data["anchor"])),
            tuple(str(f) for f in data.get("rows", [])),
            tuple(str(f) for f in data.get("cols", [])),
            tuple((str(f), str(fn)) for f, fn in data.get("values", [])),
            tuple((str(f), tuple(str(i) for i in items)) for f, items in data.get("filters", [])),
            bool(data.get("row_totals", True)),
            bool(data.get("col_totals", True)),
            Range.parse(data["area"]) if data.get("area") else None,
        )
