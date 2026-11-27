# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cached values of another workbook ([Prices.xlsx]Sheet1!A1)."""

from dataclasses import dataclass, field

from .sheet import Cell, Sheet


@dataclass(slots=True)
class ExternalBook:
    name: str  # file name as written in formulas
    path: str  # last found location: relative to the workbook's folder, or absolute
    # cached values of referenced cells, one value-only sheet per sheet name
    sheets: dict[str, Sheet] = field(default_factory=dict)

    def sheet(self, name: str) -> Sheet | None:
        folded = name.casefold()
        for sheet_name, sheet in self.sheets.items():
            if sheet_name.casefold() == folded:
                return sheet
        return None


def value_sheet(name: str, values: dict[tuple[int, int], object]) -> Sheet:
    """Sheet holding only values (no formulas, default styles)."""
    sheet = Sheet(name)
    for (r, c), v in values.items():
        sheet.cells[(r, c)] = Cell("", value=v)
    return sheet
