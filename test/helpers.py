"""Shared helpers and paths for the pytest suites (core, codebase)."""

import pathlib

from exqui.core.editing.commands import SetCells
from exqui.core.features.names import target_for_range
from exqui.core.fileio import native, xlsx_io
from exqui.core.model.address import Range, parse_cell
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.model.workbook import Workbook

TESTS = pathlib.Path(__file__).resolve().parent  # test/, holds conftest.py
SRC = TESTS.parent / "src"
EXAMPLES = TESTS / "examples"  # files written by examples/generate.py


def put(wb: Workbook, sheet, cells: dict[str, str]):
    """Set cells of `sheet` via one undoable command, e.g. {'A1': '=1+2'}."""
    changes = {parse_cell(k): (v, DEFAULT_STYLE) for k, v in cells.items()}
    wb.execute(SetCells(sheet, changes))


def make(cells: dict[str, str], wb: Workbook | None = None):
    """Workbook with cells set on its first sheet (see put); returns (wb, sheet)."""
    wb = wb or Workbook.new()
    sheet = wb.sheets[0]
    put(wb, sheet, cells)
    return wb, sheet


def val(sheet, name: str):
    return sheet.value(*parse_cell(name))


def raw(sheet, name: str):
    return sheet.raw(*parse_cell(name))


def ref_target(text: str, sheet_name: str):
    """Absolute name target of a cell or range ("A1:B5") on sheet_name."""
    return target_for_range(sheet_name, Range.parse(text))


def snapshot(wb: Workbook):
    """What a round trip (undo/redo, save/load) must keep: per sheet its name,
    cells (raw text, style), frozen panes and line sizes; the workbook's names."""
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


def reload_native(wb: Workbook, tmp_path: pathlib.Path, name: str = "book.exqui") -> Workbook:
    """`wb` saved as .exqui under tmp_path and loaded again."""
    path = tmp_path / name
    native.save(wb, str(path))
    return native.load(str(path))


def reload_xlsx(wb: Workbook, tmp_path: pathlib.Path, name: str = "book.xlsx"):
    """`wb` exported as .xlsx under tmp_path and imported again: (workbook, report)."""
    path = tmp_path / name
    xlsx_io.save(wb, str(path))
    return xlsx_io.load(str(path))
