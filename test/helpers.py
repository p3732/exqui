# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Shared helpers and paths for the pytest suites."""

import ast
import functools
import pathlib

from exqui.core.base.address import Range, parse_cell
from exqui.core.editing.commands import SetCells
from exqui.core.editing.document import Document
from exqui.core.fileio import csv_io, native, xlsx_io
from exqui.core.model.names import target_for_range
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.model.workbook import Workbook
from exqui_examples import outputs

TESTS = pathlib.Path(__file__).resolve().parent
SRC = TESTS.parent / "src"
EXAMPLES = TESTS / "examples"  # written by examples/generate.py
XLSX_EXAMPLES = sorted(
    name for names in outputs().values() for name in names if name.endswith(".xlsx")
)


@functools.cache
def syntax_tree(path: pathlib.Path) -> ast.Module:
    """Parsed source file, shared by the tests checking the code (do not change it)."""
    return ast.parse(path.read_text(encoding="utf-8"))


def put(doc: Document, sheet, cells: dict[str, str]):
    """Set cells via one undoable command, e.g. {'A1': '=1+2'}."""
    changes = {parse_cell(k): (v, DEFAULT_STYLE) for k, v in cells.items()}
    doc.execute(SetCells(sheet, changes))


def make(cells: dict[str, str], doc: Document | None = None):
    """Cells set on the first sheet (see put); returns (doc, sheet)."""
    doc = doc or Document()
    sheet = doc.workbook.sheets[0]
    put(doc, sheet, cells)
    return doc, sheet


def val(sheet, name: str):
    return sheet.value(*parse_cell(name))


def raw(sheet, name: str):
    return sheet.raw(*parse_cell(name))


def ref_target(text: str, sheet_name: str):
    """Absolute name target of a cell or range ("A1:B5") on sheet_name."""
    return target_for_range(sheet_name, Range.parse(text))


def snapshot(wb: Workbook):
    """State a round trip (undo/redo, save/load) must keep: sheets and names."""
    sheets = [
        (
            s.name,
            {k: (c.raw, c.style) for k, c in s.cells.items()},
            (s.freeze_rows, s.freeze_cols),
            dict(s.rows.sizes),
            dict(s.cols.sizes),
        )
        for s in wb.sheets
    ]
    return sheets, {k: (d.name, d.ref_text()) for k, d in wb.names.items()}


def open_native(target) -> Document:
    """Calculated document."""
    return Document(native.load(target))


def open_xlsx(target, *args, **kwargs) -> tuple[Document, xlsx_io.ImportReport]:
    """Calculated (document, report)."""
    wb, report = xlsx_io.load(target, *args, **kwargs)
    return Document(wb), report


def open_csv(target, *args, **kwargs) -> tuple[Document, csv_io.CsvFormat]:
    """Calculated (document, format)."""
    wb, fmt = csv_io.read(target, *args, **kwargs)
    return Document(wb), fmt


def reload_native(wb: Workbook, tmp_path: pathlib.Path, name: str = "book.exqui") -> Document:
    """Save as .exqui under tmp_path and load again."""
    path = tmp_path / name
    native.save(wb, str(path))
    return open_native(str(path))


def reload_xlsx(wb: Workbook, tmp_path: pathlib.Path, name: str = "book.xlsx"):
    """Export as .xlsx under tmp_path and import again: (document, report)."""
    path = tmp_path / name
    xlsx_io.save(wb, str(path))
    return open_xlsx(str(path))
