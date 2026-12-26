# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""References to other workbooks ([Prices.xlsx]Sheet1!A1).

Workbook.external maps casefolded file names to ExternalBook: last known path
plus cached values of referenced cells (saved with the workbook, so they show
when the file is missing).
"""

import ntpath
import os

from ..base.address import Range
from ..formula.nodes import Area, Ref, walk
from ..model.external_book import ExternalBook, value_sheet


def _formulas(wb) -> list:
    trees = [cell.formula for s in wb.sheets for cell in s.cells.values() if cell.formula]
    trees += [d.target for d in wb.names.values()]
    trees += [d.target for s in wb.sheets for d in s.names.values()]
    return trees


def referenced(wb) -> dict[str, tuple[str, dict[str, list[Range]]]]:
    """{casefolded book: (book as written, {sheet: [ranges]})} over formulas
    and defined names."""
    out: dict[str, tuple[str, dict[str, list[Range]]]] = {}
    for tree in _formulas(wb):
        for node in walk(tree):
            if isinstance(node, (Ref, Area)) and node.book is not None:
                rng = Range.cell(node.row, node.col) if isinstance(node, Ref) else node.range
                book, sheets = out.setdefault(node.book.casefold(), (node.book, {}))
                sheets.setdefault(node.sheet, []).append(rng)
    return out


def links(wb) -> dict[str, ExternalBook]:
    """Linked books plus not yet read ones (path = file name, no values)."""
    out = dict(wb.external)
    for key, (name, _sheets) in referenced(wb).items():
        if key not in out:
            out[key] = ExternalBook(name, name)
    return out


def has_external_refs(wb) -> bool:
    return bool(referenced(wb))


def unread(wb) -> list[str]:
    """Casefolded referenced books never read."""
    return [key for key in referenced(wb) if key not in wb.external]


def is_absolute(path: str) -> bool:
    return os.path.isabs(path) or ntpath.isabs(path)


def resolve(path: str, base_dir: str | None) -> str:
    """Link path resolved against base_dir."""
    if is_absolute(path) or base_dir is None:
        return path
    return os.path.normpath(os.path.join(base_dir, path))


def network_server(path: str) -> str | None:
    """Server a Windows network path (\\\\server\\share\\…) leads to, None for others. Only
    looks at the path: any file access would already contact the server."""
    return windows_server(path) if os.name == "nt" else None


def windows_server(path: str) -> str | None:
    """network_server by Windows' rules; unknown device paths count as servers."""
    path = path.replace("/", "\\")
    if path.startswith("\\??\\"):
        path = "\\\\?" + path[3:]
    if not path.startswith("\\\\"):
        return None
    parts = [part for part in path.split("\\") if part]
    if parts and parts[0] in ("?", "."):  # \\?\C:\…, \\?\UNC\server\share\…
        parts = parts[1:]
        drive = parts and len(parts[0]) == 2 and parts[0][0].isalpha() and parts[0][1] == ":"
        if drive and ".." not in parts:  # \\.\C:\..\UNC\server\… leaves the drive
            return None
        if parts and parts[0].casefold() == "unc":
            parts = parts[1:]
    return parts[0].casefold() if parts else ""


def relative(path: str, base_dir: str | None) -> str:
    """Relative to base_dir; absolute if more than two levels up or on another drive."""
    if base_dir is None:
        return path
    try:
        rel = os.path.relpath(path, base_dir)
    except ValueError:
        return path
    return path if rel.split(os.sep).count("..") > 2 else rel


def refreshed(
    book: ExternalBook, source, ranges: dict[str, list[Range]], path: str
) -> ExternalBook:
    """book with `ranges` values re-read from workbook `source`; sheets
    missing there dropped (refs give #REF!)."""
    sheets = {}
    for sheet_name, rngs in ranges.items():
        src = source.sheet_by_name(sheet_name)
        if src is None:
            continue
        rows, cols = src.extent()
        values = {}
        for rng in rngs:
            part = rng.intersect(Range(0, 0, max(rows, 1) - 1, max(cols, 1) - 1))
            if part is None:
                continue
            for r, c, cell in src.iter_range(part):
                if cell.value is not None:
                    values[(r, c)] = cell.value
        sheets[src.name] = value_sheet(src.name, values)
    return ExternalBook(book.name, path, sheets)
