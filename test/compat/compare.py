# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""List where Excel differs from Exqui in a file Excel saved (see README.md):

    python3 test/compat/compare.py SAVED [--source GENERATED]

Lists checks Excel calculates differently and formulas it removed. GENERATED defaults
to the file in test/compat/ with the same sheets. Exits with 1 if there are any.
"""

import argparse
import pathlib
import re
import sys

import openpyxl
from openpyxl.worksheet.formula import ArrayFormula

HERE = pathlib.Path(__file__).resolve().parent
SKIPPED = "Intentional differences"
CELL = re.compile(r"\b([A-Z]{1,3}[0-9]+)\b")


def formula(cell) -> str | None:
    """None for values, even text starting with '='."""
    if isinstance(cell.value, ArrayFormula):
        return cell.value.text
    return cell.value if cell.data_type == "f" else None


def is_match(text: str | None) -> bool:
    return text is not None and text.startswith("=IFERROR(") and text.endswith(",FALSE)")


def shown(value) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def removed_formulas(source: pathlib.Path, kept) -> list[str]:
    """Generated formulas the saved file holds as values."""
    out = []
    for ws in openpyxl.load_workbook(source).worksheets:
        if ws.title not in kept.sheetnames:
            out.append(f"{ws.title}\tsheet missing")
            continue
        for row in ws.iter_rows():
            for cell in row:
                text = formula(cell)
                if text and formula(kept[ws.title][cell.coordinate]) is None:
                    out.append(f"{ws.title}!{cell.coordinate}\tformula removed\t{shown(text)}")
    return out


def different_values(kept, values) -> list[str]:
    """Match cells not TRUE: label 2 columns left, Exqui's value 1 left, checked cell
    first in the formula."""
    out = []
    for ws in kept.worksheets:
        if ws.title == SKIPPED:
            continue
        got = values[ws.title]
        for row in ws.iter_rows():
            for cell in row:
                text = formula(cell)
                if not is_match(text) or got[cell.coordinate].value is True:
                    continue
                checked = CELL.search(text.removeprefix("=IFERROR("))
                label = ws.cell(cell.row, cell.column - 2).value if cell.column > 2 else ""
                exqui = ws.cell(cell.row, cell.column - 1).value
                excel = got[checked.group(1)].value if checked else None
                checked_formula = formula(ws[checked.group(1)]) if checked else ""
                out.append(
                    f"{ws.title}!{cell.coordinate}\t{shown(label)}\tExqui: {shown(exqui)}"
                    f"\tExcel: {shown(excel)}\t{shown(checked_formula)}"
                )
    return out


def generated_file(sheets: list[str]) -> pathlib.Path | None:
    """The file in test/compat/ with these sheets."""
    for path in sorted(HERE.glob("*.xlsx")):
        if openpyxl.load_workbook(path, read_only=True).sheetnames == sheets:
            return path
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("saved", type=pathlib.Path, help="the file saved by Excel")
    parser.add_argument("--source", type=pathlib.Path, help="the generated file it was opened from")
    args = parser.parse_args()
    kept = openpyxl.load_workbook(args.saved)
    values = openpyxl.load_workbook(args.saved, data_only=True)
    source = args.source or generated_file(kept.sheetnames)
    if source is None:
        print("no generated file with the same sheets: removed formulas not checked")
    found = removed_formulas(source, kept) if source else []
    found += different_values(kept, values)
    print("\n".join(found) if found else "no differences")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
