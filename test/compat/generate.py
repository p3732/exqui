# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Write compat.xlsx, compat-invalid.xlsx and compat.ods, to open by hand in Excel or
LibreOffice (see README.md):

    python3 test/compat/generate.py [--split]

Each check row shows Exqui's result (from loading the file or running Exqui's commands
on it); a match cell is green when the other program calculates the same. Each file is
written twice, the second time with Exqui's results of the first.
"""

import base64
import gettext
import hashlib
import importlib.util
import io
import pathlib
import re
import struct
import sys
import zipfile
import zlib

import xlsxwriter

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE.parent.parent / "src"

if "exqui" not in sys.modules:  # as in test/conftest.py
    gettext.install("exqui", names=["ngettext"])
    _spec = importlib.util.spec_from_file_location(
        "exqui", SRC / "__init__.py", submodule_search_locations=[str(SRC)]
    )
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["exqui"] = _module
    _spec.loader.exec_module(_module)

from exqui.core.base.address import Axis, Range, cell_name, parse_cell
from exqui.core.base.values import CellError
from exqui.core.editing import clipboard, sheet_ops
from exqui.core.editing.document import Document
from exqui.core.features import validation
from exqui.core.fileio import xlsx_io
from exqui.core.fileio.ods import writer as ods_writer
from exqui.core.util.password_hash import iterated_hash

PASSWORD = "exqui"  # of every protected sheet and the workbook
SALT = base64.b64encode(hashlib.sha256(b"exqui compat salt").digest()[:16]).decode()
SPIN = 100_000

WIDTHS = {"A": 46, "B": 30, "C": 26, "D": 24}
COLUMNS = ("Check", "Exqui", "Excel / LibreOffice: same? (or fill in)", "Formula or object")
GREEN, RED = "#8FF0A4", "#F66151"  # match cells: same value / different


# ------------------------------------------------------------------ Exqui's view


def load(path: pathlib.Path) -> Document:
    wb, _report = xlsx_io.load(str(path))
    return Document(wb)


def show(value) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.10g}"
    if value is None:
        return "(empty)"
    if isinstance(value, CellError):
        return str(value)
    return str(value)


def result(sheet, r: int, c: int, limit: int = 8) -> str:
    """Value of a cell; for a spill its size and first values."""
    spill = sheet.spills.get((r, c))
    if spill is None:
        blocked = sheet.blocked_spills.get((r, c))
        return "#SPILL! (" + blocked.to_a1() + ")" if blocked else show(sheet.value(r, c))
    area = spill.area
    values = [
        show(sheet.value(rr, cc))
        for rr in range(area.top, area.bottom + 1)
        for cc in range(area.left, area.right + 1)
        if (rr - area.top) * area.cols + (cc - area.left) < limit
    ]
    more = ", …" if area.rows * area.cols > limit else ""
    return f"{area.rows}×{area.cols}: " + ", ".join(values) + more


def formula_results(path: pathlib.Path) -> dict:
    """{(sheet, cell): result text, (sheet, cell, "raw"): formula as Exqui shows it,
    (sheet, cell, "match"): match formula, (sheet, "width"): columns used incl. spills}."""
    doc = load(path)
    out = {}
    for sheet in doc.workbook.sheets:
        right = [c for _r, c in sheet.cells] + [s.area.right for s in sheet.spills.values()]
        out[(sheet.name, "width")] = max(right, default=-1) + 1
        for (r, c), cell in list(sheet.cells.items()):
            if cell.raw.startswith("="):
                out[(sheet.name, cell_name(r, c))] = result(sheet, r, c)
                out[(sheet.name, cell_name(r, c), "raw")] = cell.raw
                out[(sheet.name, cell_name(r, c), "match")] = match_formula(sheet, r, c)
    return out


# ERROR.TYPE() numbers in Excel and LibreOffice
ERROR_TYPES = {
    "#NULL!": 1, "#DIV/0!": 2, "#VALUE!": 3, "#REF!": 4, "#NAME?": 5, "#NUM!": 6, "#N/A": 7,
    "#SPILL!": 9, "#CALC!": 14,
}  # fmt: skip
TOLERANCE = 1e-9  # relative, for numbers


def number_literal(x: float) -> str:
    if float(x).is_integer() and abs(x) < 1e15:
        return str(int(x))
    return repr(float(x)).upper()


def same_value(ref: str, value) -> str:
    """Condition: the cell ref holds value (same type; numbers within TOLERANCE)."""
    if isinstance(value, bool):
        # not ISLOGICAL(): LibreOffice has no boolean type; Excel's '=' stays strict
        # (1=TRUE is FALSE)
        return f"{ref}={'TRUE' if value else 'FALSE'}"
    if isinstance(value, CellError):
        # Exqui's own #CIRC!, #ERROR!: never the same
        return f"ERROR.TYPE({ref})={ERROR_TYPES.get(str(value), 0)}"
    if isinstance(value, str):
        text = value.replace('"', '""')
        return f'AND(ISTEXT({ref}),EXACT({ref},"{text}"))'
    number = 0.0 if value is None else float(value)  # an empty result shows as 0
    tolerance = number_literal(TOLERANCE * max(1.0, abs(number)))
    return f"AND(ISNUMBER({ref}),ABS({ref}-({number_literal(number)}))<={tolerance})"


def match_formula(sheet, r: int, c: int, limit: int = 64) -> str:
    """Formula TRUE when the other program's result in (r, c) equals Exqui's; a spill cell
    by cell, plus empty cells right of and below it."""
    spill = sheet.spills.get((r, c))
    area = spill.area if spill else Range(r, c, r, c)
    conditions = [
        same_value(cell_name(rr, cc), sheet.value(rr, cc))
        for rr in range(area.top, area.bottom + 1)
        for cc in range(area.left, area.right + 1)
    ][:limit]
    if spill:
        for rr, cc in ((area.top, area.right + 1), (area.bottom + 1, area.left)):
            if (rr, cc) not in sheet.cells and sheet.value(rr, cc) is None:
                conditions.append(f"ISBLANK({cell_name(rr, cc)})")
    body = conditions[0] if len(conditions) == 1 else "AND(" + ",".join(conditions) + ")"
    return f"=IFERROR({body},FALSE)"


# ------------------------------------------------------------------ layout


def typed_form(formula: str) -> str:
    """A formula as one types it: without the file prefixes _xlfn., _xlws., _xlpm.,
    ANCHORARRAY(C1) as C1#, SINGLE(x) as @x."""
    text = re.sub(r"_xlfn\.|_xlws\.|_xlpm\.", "", formula)
    text = re.sub(r"ANCHORARRAY\(([^()]*)\)", r"\1#", text)
    return re.sub(r"\bSINGLE\(", "@(", text)


class Book:
    """XlsxWriter workbook with check sheets: A check, B Exqui, C match (formula checks;
    green: same value) or to fill in, D formula."""

    def __init__(self, path: pathlib.Path, exqui: dict):
        self.path, self.exqui = path, exqui
        # use_future_functions: adds missing _xlfn. prefixes
        self.wb = xlsxwriter.Workbook(
            str(path), {"strings_to_formulas": False, "use_future_functions": True}
        )
        self.wb.set_properties({"author": "Exqui compat checks"})
        self.wb.set_calc_mode("auto")
        self.bold = self.wb.add_format({"bold": True, "bg_color": "#DDEBF7", "bottom": 1})
        self.title = self.wb.add_format({"bold": True, "font_size": 14})
        self.wrap = self.wb.add_format({"text_wrap": True, "valign": "top"})
        self.exq = self.wb.add_format({"text_wrap": True, "valign": "top", "font_color": "#1C71D8"})
        self.fill = self.wb.add_format({"bg_color": "#FFF5CC", "valign": "top", "border": 1})
        self.unlocked = self.wb.add_format(
            {"bg_color": "#FFF5CC", "valign": "top", "border": 1, "locked": False}
        )
        self.same = self.wb.add_format({"bg_color": GREEN, "font_color": "#000000"})
        self.different = self.wb.add_format({"bg_color": RED, "font_color": "#000000"})
        self.matches: dict[str, tuple] = {}  # sheet name: (worksheet, [match cells])
        # sheet name: (worksheet, header row, [(cell, formula, result)]) for write_typed()
        self.typed: dict[str, tuple] = {}

    def sheet(self, name: str, title: str, steps: str, header_row: int = 3):
        ws = self.wb.add_worksheet(name)
        for col, width in WIDTHS.items():
            ws.set_column(f"{col}:{col}", width)
        ws.write("A1", title, self.title)
        ws.merge_range("A2:F2", steps, self.wrap)
        ws.set_row(1, 15 * (steps.count("\n") + 2))
        for c, text in enumerate(COLUMNS):
            ws.write(header_row - 1, c, text, self.bold)
        self.typed[name] = (ws, header_row, [])
        return ws

    def type_in(self, ws, cell: str, formula: str, result: str | None = None):
        """List formula for write_typed(); result: Exqui's, if not that of cell."""
        self.typed.setdefault(ws.name, (ws, 1, []))[2].append((cell, formula, result))

    def ex(self, ws, cell: str, raw: bool = False) -> str:
        key = (ws.name, cell, "raw") if raw else (ws.name, cell)
        return self.exqui.get(key, "(run generate.py)")

    def match(self, ws, at: str, cell: str, expected=None):
        """In at: TRUE (green) when the other program's value in cell equals Exqui's (or
        expected), else FALSE (red)."""
        if expected is not None:
            formula = f"=IFERROR({same_value(cell, expected)},FALSE)"
        else:
            formula = self.exqui.get((ws.name, cell, "match"))
        if formula is None:  # first pass
            ws.write_blank(at, None, self.fill)
            return
        ws.write_formula(at, formula)
        self.matches.setdefault(ws.name, (ws, []))[1].append(at)

    def check(self, ws, row: int, label: str, formula: str, *, dynamic=True, exqui=None):
        """One formula check in row (1-based); D holds the formula, spilling right/down,
        C whether the other program calculates the same."""
        cell = f"D{row}"
        ws.write(f"A{row}", label, self.wrap)
        ws.write(f"B{row}", exqui if exqui is not None else self.ex(ws, cell), self.exq)
        self.match(ws, f"C{row}", cell)
        if dynamic:
            ws.write_dynamic_array_formula(cell, formula)
        else:
            ws.write_formula(cell, formula)
        self.type_in(ws, cell, formula)

    def note_row(self, ws, row: int, label: str, exqui: str, what: str = ""):
        """A check without a formula: Exqui's behaviour as text."""
        ws.write(f"A{row}", label, self.wrap)
        ws.write(f"B{row}", exqui, self.exq)
        ws.write_blank(f"C{row}", None, self.fill)
        if what:
            ws.write(f"D{row}", what, self.wrap)

    def write_typed(self):
        """Columns Type into | Formula to type | Enter with (only with array formulas) |
        Exqui result, right of what the sheet uses in Exqui (known after the first pass)."""
        for name, (ws, header_row, entries) in self.typed.items():
            width = self.exqui.get((name, "width"))
            if width is None or not entries:
                continue
            col = width + 1
            arrays = any(formula.startswith("{") for _c, formula, _r in entries)
            headers = [("Type into", 12), ("Formula to type", 60)]
            if arrays:
                headers.append(("Enter with", 18))
            headers.append(("Exqui result", 30))
            for k, (text, size) in enumerate(headers):
                ws.set_column(col + k, col + k, size)
                ws.write(header_row - 1, col + k, text, self.bold)
            result_col = col + len(headers) - 1
            used = set()
            for cell, formula, result in sorted(entries, key=lambda e: rc(e[0].split(":")[0])):
                top_left = cell.split(":")[0]
                r = max(rc(top_left)[0], header_row)
                while r in used:
                    r += 1
                used.add(r)
                ws.write_string(r, col, cell)
                if formula.startswith("{"):  # array formula
                    formula = formula[1:-1]
                    ws.write_string(r, col + 2, "Ctrl+Shift+Enter")
                ws.write_string(r, col + 1, typed_form(formula))
                ws.write_string(r, result_col, result or self.ex(ws, top_left), self.exq)

    def close(self):
        self.write_typed()
        for ws, cells in self.matches.values():
            ranges = " ".join(cell_ranges(cells))
            for value, fmt in (("TRUE", self.same), ("FALSE", self.different)):
                ws.conditional_format(
                    cells[0],
                    {"type": "cell", "criteria": "==", "value": value, "format": fmt,
                     "multi_range": ranges},
                )  # fmt: skip
        self.wb.close()


def cell_ranges(cells: list[str]) -> list[str]:
    """A1 cells joined to column runs: C4, C5, C6, K4 -> C4:C6, K4."""
    runs: list[list] = []
    for r, c in sorted((rc(cell) for cell in cells), key=lambda p: (p[1], p[0])):
        if runs and runs[-1][2] == c and runs[-1][1] == r - 1:
            runs[-1][1] = r
        else:
            runs.append([r, r, c])
    return [
        cell_name(top, c) if top == bottom else f"{cell_name(top, c)}:{cell_name(bottom, c)}"
        for top, bottom, c in runs
    ]


def two_pass(build, path: pathlib.Path, extra=None):
    """build(path, exqui) twice, the second time with Exqui's results of the first;
    extra(path) adds results of commands run on the file."""
    build(path, {})
    exqui = formula_results(path)
    if extra:
        exqui.update(extra(path))
    build(path, exqui)
    return exqui


def patch_zip(path: pathlib.Path, patch) -> None:
    """Rewrite the zip at path; patch(name, data) returns the new data of each member."""
    with zipfile.ZipFile(path) as z:
        members = [(info, patch(info.filename, z.read(info))) for info in z.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in members:
            z.writestr(info, data)


def rc(cell: str) -> tuple[int, int]:
    return parse_cell(cell)


# ------------------------------------------------------------------ 3D references


THREE_D = (
    ("=SUM(Jan:Mar!A1:A3)", "sum of A1:A3 over Jan..Mar"),
    ("=SUM(Jan:Mar!A2)", "single cell over Jan..Mar"),
    ("=COUNT(Jan:Mar!A1:B5)", "count over Jan..Mar"),
    ("=Feb!A1+Feb!A2", "ordinary reference (shifts in Exqui)"),
)

THREE_D_STEPS = (
    ("insert row 1 in Feb", lambda doc, wb: sheet_ops.insert_lines(
        wb.sheet_by_name("Feb"), Axis.ROW, Range.parse("A1"), after=False)),
    ("delete row 2 in Jan", lambda doc, wb: sheet_ops.delete_lines(
        wb.sheet_by_name("Jan"), Axis.ROW, Range.parse("A2"))),
    ("move Mar!A1:A3 to Mar!C1", lambda doc, wb: sheet_ops.move_block(
        wb.sheet_by_name("Mar"), Range.parse("A1:A3"), wb.sheet_by_name("Mar"), 0, 2)[0]),
)  # fmt: skip


def three_d_after(path) -> dict:
    out = {}
    for i, (_label, step) in enumerate(THREE_D_STEPS):
        doc = load(path)
        doc.execute(step(doc, doc.workbook))
        summary = doc.workbook.sheet_by_name("3D refs")
        for j in range(len(THREE_D)):
            r = 5 + j
            out[("3d", i, j)] = summary.raw(r - 1, 3)
            out[("3d", i, j, "value")] = result(summary, r - 1, 3)
    return out


def references_3d(book, exqui):
    ws = book.sheet(
        "3D refs",
        "3D references when lines are inserted/deleted in one sheet of the span, or cells moved",
        "Do each step on a fresh copy of the file (the sheets Jan, Feb, Mar), then note the formulas in D5:D8 "
        "(Excel: formula bar; LibreOffice: Jan:Mar becomes $Jan.A1:$Mar.A3).\n"
        + "\n".join(f"Step {i + 1}: {label}" for i, (label, _s) in enumerate(THREE_D_STEPS))
        + "\nExqui assumes 3D references are NOT shifted (todo.md).",
    )
    for j, (formula, label) in enumerate(THREE_D):
        book.check(ws, 5 + j, label, formula, dynamic=False)
    row = 11
    headers = ("After each step", "Exqui: formula", "Excel / LibreOffice (fill in)", "Exqui: value")
    for c, text in enumerate(headers):
        ws.write(row - 1, c, text, book.bold)
    for i, (label, _step) in enumerate(THREE_D_STEPS):
        for j in range(len(THREE_D)):
            row += 1
            book.note_row(
                ws,
                row,
                f"Step {i + 1} ({label}), cell D{5 + j}",
                exqui.get(("3d", i, j), ""),
                exqui.get(("3d", i, j, "value"), ""),
            )
    for k, name in enumerate(("Jan", "Feb", "Mar")):
        s = book.wb.add_worksheet(name)
        for r in range(5):
            s.write_number(r, 0, (k + 1) * 100 + r + 1)
            s.write_number(r, 1, (k + 1) * 10 + r + 1)


# ------------------------------------------------------------------ data validation


def validation_results(doc) -> dict:
    wb = doc.workbook
    sheet = wb.sheet_by_name("Validation")
    out = {}
    for cell, inputs in VALIDATION_INPUTS.items():
        r, c = rc(cell)
        verdicts = []
        for text in inputs:
            bad = validation.violation(wb, sheet, r, c, text, "General")
            verdicts.append(f"{text!r}: {'rejected' if bad else 'accepted'}")
        out[("valid", cell)] = "; ".join(verdicts)
    rule = validation.rule_at(sheet, *rc("B12"))
    out[("anchor",)] = rule.ranges[0].to_a1() if rule else "(no rule)"
    return out


VALIDATION_INPUTS = {
    "B6": ["Apple", "apple", " Banana ", "BANANA", "Cherry"],
    "B7": ["Red", "red", "  Green", "Blue "],
    "B12": ["5"],
    "B13": ["5"],
    "D15": ["5"],
    "D16": ["5"],
    "B20": ["-1", "0", "5"],
    "B21": ["-1", "0", "1"],
}


def validation_file(book, exqui):
    ws = book.sheet(
        "Validation",
        "Data validation: list matching, anchor of multi-range rules, empty bounds",
        "Type each listed input into the yellow-bordered input cell (column B / D) and note "
        "whether Excel/LibreOffice accepts it (error alert style is Stop).",
    )
    fill = book.fill

    def row(r, label, input_cell, what):
        ws.write(f"A{r}", label, book.wrap)
        ws.write(f"C{r}", exqui.get(("valid", input_cell), ""), book.exq)
        ws.write(f"D{r}", what, book.wrap)
        ws.write_blank(input_cell, None, fill)

    # B is the input cell here; Exqui's verdicts go to C, the other program's to E
    ws.write("B3", "Input cell", book.bold)
    ws.write("C3", "Exqui", book.bold)
    ws.write("E3", "Excel / LibreOffice (fill in)", book.bold)
    ws.set_column("E:E", 30)
    ws.write("A5", "Lists: compared case-insensitively and trimmed?", book.bold)
    row(6, "Literal list Apple,Banana,Cherry", "B6", "list: Apple,Banana,Cherry")
    ws.data_validation("B6", {"validate": "list", "source": ["Apple", "Banana", "Cherry"]})
    for i, color in enumerate(("Red", "Green", "Blue")):
        ws.write(i, 8, color)  # I1:I3
    row(7, "List from range I1:I3 (Red, Green, Blue)", "B7", "list: =$I$1:$I$3")
    ws.data_validation("B7", {"validate": "list", "source": "=$I$1:$I$3"})

    ws.write("A10", "Anchor of a rule with several ranges", book.bold)
    ws.merge_range(
        "A11:F11",
        'One custom rule  =$H2="allow"  on the ranges D15:D16 and B12:B13, written in that '
        'order (sqref="D15:D16 B12:B13"). If B12 (top-left of all) is the anchor, B12/B13 '
        "read H12/H13 (allow) and D15/D16 read H15/H16 (deny). If D15 (first written) is "
        "the anchor, D15/D16 read H12/H13 (allow) and B12/B13 read rows 9/10 (empty). "
        f"Exqui's anchor: {exqui.get(('anchor',), '')}.",
        book.wrap,
    )
    ws.set_row(10, 60)
    for r, word in ((12, "allow"), (13, "allow"), (15, "deny"), (16, "deny")):
        ws.write(f"H{r}", word)
    for cell in ("B12", "B13", "D15", "D16"):
        r = int(cell[1:])
        ws.write(f"A{r}", f"Enter 5 in {cell}", book.wrap)
        ws.write(f"C{r}", exqui.get(("valid", cell), ""), book.exq)
        ws.write_blank(cell, None, fill)
    ws.data_validation(
        "D15:D16",
        {
            "validate": "custom",
            "value": '=$H12="allow"',
            "multi_range": "D15:D16 B12:B13",
        },
    )

    ws.write("A19", "A bound in an empty cell (H30 is empty): counts as 0?", book.bold)
    row(20, "Whole number between =$H$30 and 10", "B20", "between =$H$30 and 10")
    ws.data_validation(
        "B20", {"validate": "integer", "criteria": "between", "minimum": "=$H$30", "maximum": 10}
    )
    row(21, "Whole number greater than =$H$30", "B21", "greater than =$H$30")
    ws.data_validation("B21", {"validate": "integer", "criteria": ">", "value": "=$H$30"})


# ------------------------------------------------------------------ protection


def protection_file(book, _exqui):
    """XlsxWriter writes only the legacy hash: patch_protection() puts in the iterated one."""
    ws = book.wb.add_worksheet("Iterated hash")
    rows = [
        "Protection checks",
        (
            f"This sheet, the sheet 'Insert links' and the workbook structure are protected "
            f"with the password '{PASSWORD}', stored only as a SHA-512 hash with salt and "
            f"{SPIN} iterations, computed by Exqui (core/util/password_hash.py, as in Apache "
            "POI). Workbook structure protection forbids adding, deleting or moving sheets; "
            "steps elsewhere in this file don't need that."
        ),
        "1. Review > Unprotect Sheet, password exqui: accepted? (fill in C3)",
        "2. Review > Protect Workbook, password exqui: accepted? (fill in C4)",
        (
            "3. Reverse direction: in Excel, protect a sheet of a new workbook with password "
            "exqui, save it as protection-excel.xlsx and open it in Exqui: does "
            "'Unprotect Sheet' accept exqui? (fill in C5)"
        ),
    ]
    ws.write("A1", rows[0], book.title)
    for i, text in enumerate(rows[1:], 2):
        ws.write(f"A{i}", text, book.wrap)
    ws.set_row(1, 60)
    ws.set_column("A:A", 90)
    ws.set_column("C:C", 30)
    for cell in ("C3", "C4", "C5"):
        ws.write_blank(cell, None, book.unlocked)
    ws.protect()

    links = book.wb.add_worksheet("Insert links")
    texts = [
        (
            "Sheet protected (password exqui) with only 'Insert hyperlinks' allowed "
            "(plus selecting cells)."
        ),
        "A4:A8 are locked, C4:C8 unlocked. Try Insert > Link in A5 and in C5.",
        "Exqui: links only in unlocked cells (C5 yes, A5 no). Excel: A5? (fill in E4)",
    ]
    for i, text in enumerate(texts):
        links.write(i, 0, text)
    links.set_column("A:A", 24)
    links.set_column("C:C", 24)
    links.set_column("E:E", 40)
    unlocked = book.wb.add_format({"locked": False})
    for r in range(4, 9):
        links.write(f"A{r}", f"locked {r}")
        links.write(f"C{r}", f"unlocked {r}", unlocked)
    links.write_blank("E4", None, book.unlocked)
    links.protect("", {"insert_hyperlinks": True})


def patch_protection(path: pathlib.Path) -> None:
    """Iterated SHA-512 hash on every protected sheet and on the workbook structure."""
    digest = iterated_hash(PASSWORD, "SHA-512", SALT, SPIN)
    sheet = (
        f'<sheetProtection algorithmName="SHA-512" hashValue="{digest}" '
        f'saltValue="{SALT}" spinCount="{SPIN}" '
    ).encode()
    workbook = (
        f'<workbookProtection workbookAlgorithmName="SHA-512" workbookHashValue="{digest}" '
        f'workbookSaltValue="{SALT}" workbookSpinCount="{SPIN}" lockStructure="1"/>'
    ).encode()

    def patch(name: str, data: bytes) -> bytes:
        if name.startswith("xl/worksheets/sheet"):
            return data.replace(b"<sheetProtection ", sheet)
        if name == "xl/workbook.xml":
            data, n = re.subn(rb"(<workbookPr[^>]*/>)", lambda m: m.group(1) + workbook, data)
            assert n == 1, "workbookPr not found"
        return data

    patch_zip(path, patch)


def check_protection(path) -> None:
    """Exqui reads the hash back and accepts the password."""
    wb, _report = xlsx_io.load(str(path))
    for name in ("Iterated hash", "Insert links"):
        password = wb.sheet_by_name(name).protection.password
        assert password and password.matches(PASSWORD), f"Exqui does not accept its hash ({name})"
    assert wb.protection.password.matches(PASSWORD), "workbook hash"


# ------------------------------------------------------------------ names


NAMES = {
    # name: (target as stored, relative to A1; meaning)
    "LeftCell": ("Names!XFD1", "the cell left of the formula cell"),
    "Above": ("Names!A1048576", "the cell above"),
    "Around": ("Names!XFD1048576:B2", "the 3×3 block around (corners as they fall)"),
    "RowBlock": ("Names!$A1:$C1", "A:C of the formula's row (mixed)"),
    "Fixed": ("Names!$F$1", "absolute F1"),
}

NAME_USES = (
    ("D3", "=LeftCell", "C3 (30)"),
    ("D4", "=Above", "D3"),
    ("D8", "=SUM(RowBlock)", "A8:C8"),
    ("D9", "=Fixed*2", "F1*2"),
)

USE_ELSEWHERE = (
    ("E6", "=SUM(Around)", "Names!D5:F7 = 10"),
    ("D3", "=LeftCell", "Names!C3 = 30"),
)

NAME_STEPS = (
    ("insert row 1", lambda wb: sheet_ops.insert_lines(
        wb.sheet_by_name("Names"), Axis.ROW, Range.parse("A1"), after=False)),
    ("insert column A", lambda wb: sheet_ops.insert_lines(
        wb.sheet_by_name("Names"), Axis.COL, Range.parse("A1"), after=False)),
    ("delete row 5", lambda wb: sheet_ops.delete_lines(
        wb.sheet_by_name("Names"), Axis.ROW, Range.parse("A5"))),
    ("move A1:F10 to H1", lambda wb: sheet_ops.move_block(
        wb.sheet_by_name("Names"), Range.parse("A1:F10"), wb.sheet_by_name("Names"), 0, 7)[0]),
)  # fmt: skip


def names_imported(doc) -> dict:
    names = doc.workbook.names.values()
    return {("names",): ", ".join(f"{n.name} = {n.ref_text()}" for n in names if n.name in NAMES)}


def names_after(path) -> dict:
    out = {}
    for i, (_label, step) in enumerate(NAME_STEPS):
        doc = load(path)
        doc.execute(step(doc.workbook))
        out[("name step", i)] = ", ".join(
            f"{n.name} = {n.ref_text()}" for n in doc.workbook.names.values() if n.name in NAMES
        )
    return out


def name_header(book, ws, row: int):
    for c, text in enumerate(("Cell", "Exqui", "Excel: same?", "Formula", "Expected")):
        ws.write(row - 1, c, text, book.bold)


def name_row(book, ws, row: int, cell: str, formula: str, meaning: str):
    """Columns: cell, Exqui's value, match, formula, expected."""
    ws.write(f"A{row}", cell)
    ws.write(f"B{row}", book.ex(ws, cell), book.exq)
    book.match(ws, f"C{row}", cell)
    ws.write_string(f"D{row}", formula)
    ws.write(f"E{row}", meaning, book.wrap)


def names_file(book, exqui):
    ws = book.sheet(
        "Names",
        "Relative defined names",
        "The names below are stored relative to A1 (as Exqui assumes Excel does). "
        "1) Check the values in D3:D9 and the Name Manager (select A1 first: the "
        "names should read as stored). 2) Do each step on a fresh copy and note the names' "
        "'Refers to' with A1 selected. 3) Save in Excel and look at xl/workbook.xml "
        "(<definedName>): are relative ranges written as Names!XFD1048576:B2?",
        header_row=12,
    )
    for r in range(1, 11):
        for c in range(3):
            if (r, c) != (3, 2):
                ws.write_number(r - 1, c, r * 10 + c)
    ws.write_number("C3", 30)
    ws.write_number("D5", 1)
    ws.write_number("F5", 2)
    ws.write_number("D7", 3)
    ws.write_number("F7", 4)
    ws.write_number("F1", 21)
    for name, (target, _m) in NAMES.items():
        book.wb.define_name(name, "=" + target)
    for cell, formula, _m in NAME_USES:
        ws.write_formula(cell, formula)
        book.type_in(ws, cell, formula)
    use = book.wb.add_worksheet("Use")
    use.write("A1", "Relative names used on another sheet; they still point into Names.")
    for cell, formula, meaning in USE_ELSEWHERE:
        use.write_formula(cell, formula)
        book.type_in(use, cell, formula)
        r = int(cell[1:]) + 10
        name_row(book, use, r, cell, formula, meaning)
    name_header(book, use, 12)
    use.set_column("A:A", 12)
    use.set_column("B:E", 24)
    name_header(book, ws, 12)
    row = 13
    for cell, formula, meaning in NAME_USES:
        name_row(book, ws, row, cell, formula, meaning)
        row += 1
    row += 1
    book.note_row(ws, row, "Names as Exqui imports them", exqui.get(("names",), ""))
    for i, (label, _step) in enumerate(NAME_STEPS):
        row += 1
        book.note_row(ws, row, f"After '{label}'", exqui.get(("name step", i), ""))
    for name, (target, meaning) in NAMES.items():
        row += 1
        ws.write(f"A{row}", f"{name} = {target}: {meaning}")


# ------------------------------------------------------------------ LAMBDA depth


def lambda_file(book, exqui):
    ws = book.sheet(
        "Recursion",
        "LAMBDA recursion depth",
        "Countdown is a defined name: LAMBDA(n, IF(n<=0, 0, 1+Countdown(n-1))). "
        "Exqui allows about 20,000 levels, deeper gives #VALUE!. C shows whether Excel's "
        "result is the same (it may be a number, #NUM!, …). Excel may take a while.",
    )
    book.wb.define_name(
        "Countdown",
        "=_xlfn.LAMBDA(_xlpm.n,IF(_xlpm.n<=0,0,1+Countdown(_xlpm.n-1)))",
    )
    for i, n in enumerate((10, 100, 1000, 5000, 10000, 19000, 21000, 50000, 200000)):
        book.check(ws, 4 + i, f"depth {n}", f"=Countdown({n})", dynamic=False)


# ------------------------------------------------------------------ arrays


def arrays_file(book, exqui):
    # --- whole columns
    ws = book.wb.add_worksheet("Whole columns")
    ws.write("I1", "Whole column/row results", book.title)
    ws.write(
        "I2",
        "Column A holds only the data A1:A6; C1 = A:A and E1 = UNIQUE(A:A) spill. Exqui "
        "spills only the used part (like A:.A); Excel spills the whole column, blanks as 0. "
        "Compare the checks below and the spill sizes.",
    )
    for i, v in enumerate((3, 1, 3, 2, 5, 1)):
        ws.write_number(i, 0, v)  # A1:A6
    for cell, formula in (("C1", "=A:A"), ("E1", "=_xlfn.UNIQUE(A:A)")):
        ws.write_dynamic_array_formula(cell, formula)
        book.type_in(ws, cell, formula)
    ws.set_column("I:I", 40)
    ws.set_column("J:K", 28)
    checks = (
        ("ROWS(C1#)", "=ROWS(_xlfn.ANCHORARRAY(C1))"),
        ("AVERAGE(C1#)", "=AVERAGE(_xlfn.ANCHORARRAY(C1))"),
        ("COUNT(C1#)", "=COUNT(_xlfn.ANCHORARRAY(C1))"),
        ("ROWS(E1#)", "=ROWS(_xlfn.ANCHORARRAY(E1))"),
        ("COUNTIF(E1#,0)", "=COUNTIF(_xlfn.ANCHORARRAY(E1),0)"),
        ("INDEX(E1#, ROWS(E1#))", "=INDEX(_xlfn.ANCHORARRAY(E1),ROWS(_xlfn.ANCHORARRAY(E1)))"),
        ("SUM(C1#)", "=SUM(_xlfn.ANCHORARRAY(C1))"),
    )
    for c, text in zip("IJKL", ("Check", "Exqui", "Excel: same?", "Formula")):
        ws.write(f"{c}3", text, book.bold)
    for i, (label, formula) in enumerate(checks):
        r = 4 + i
        ws.write(f"I{r}", label)
        ws.write(f"J{r}", book.ex(ws, f"L{r}"), book.exq)
        book.match(ws, f"K{r}", f"L{r}")
        ws.write_dynamic_array_formula(f"L{r}", formula)
        book.type_in(ws, f"L{r}", formula)
    ws.write(f"I{5 + len(checks)}", "Spill sizes in Exqui:", book.bold)
    for k, cell in enumerate(("C1", "E1")):
        ws.write(f"I{6 + len(checks) + k}", f"spill of {cell}")
        ws.write(f"J{6 + len(checks) + k}", book.ex(ws, cell), book.exq)

    # --- lifting
    ws = book.sheet(
        "Lifting",
        "Which functions are lifted over arrays (one result per element)?",
        "Each formula in D spills to the right. Exqui lifts single-value functions, lookup "
        "values and the criteria of COUNTIF/SUMIF/AVERAGEIF. Data: H20:H24 = 1..5, "
        "I20:I24 = a..e.",
    )
    for i in range(5):
        ws.write_number(19 + i, 7, i + 1)
        ws.write(19 + i, 8, "abcde"[i])
    lifting = (
        ("LEN over an array", '=LEN({"a","bb","ccc"})'),
        ("ABS over an array", "=ABS({-1,2,-3})"),
        ("DATE with an array year", "=DATE({2024,2025},1,1)"),
        ("TEXT with an array", '=TEXT({1,2,3},"00")'),
        ("LEFT with array count", '=LEFT("abcdef",{1,2,3})'),
        ("ROUND with array digits", "=ROUND(3.14159,{0,1,2})"),
        ("VLOOKUP array lookup value", "=VLOOKUP({2,4},$H$20:$I$24,2,FALSE)"),
        ("MATCH array lookup value", '=MATCH({"b","d"},$I$20:$I$24,0)'),
        ("XLOOKUP array lookup value", '=_xlfn.XLOOKUP({"c","e"},$I$20:$I$24,$H$20:$H$24)'),
        ("INDEX with array rows", "=INDEX($H$20:$H$24,{1,3,5})"),
        ("COUNTIF array criteria", '=COUNTIF($H$20:$H$24,{">2","<2"})'),
        ("SUMIF array criteria", '=SUMIF($H$20:$H$24,{">2","<2"})'),
        ("AVERAGEIF array criteria", '=AVERAGEIF($H$20:$H$24,{">2","<3"})'),
        ("COUNTIFS array criteria", '=COUNTIFS($H$20:$H$24,{">2","<2"})'),
        ("SUMIFS array criteria", '=SUMIFS($H$20:$H$24,$H$20:$H$24,{">2","<2"})'),
        ("SUM is not lifted", "=SUM({1,2,3})"),
        ("AND is not lifted", "=AND({TRUE,FALSE})"),
        ("CONCATENATE over an array", '=CONCATENATE({"a","b"},"x")'),
        ("ISNUMBER over an array", '=ISNUMBER({1,"a",2})'),
        ("MOD with an array", "=MOD({5,7,9},4)"),
        ("PMT with an array rate", "=PMT({0.01,0.02},10,1000)"),
    )
    for i, (label, formula) in enumerate(lifting):
        book.check(ws, 4 + i, label, formula)

    # --- legacy
    ws = book.sheet(
        "Legacy",
        "Formulas from older Excel: '@' and CSE arrays",
        "Rows 4–13 are written as ordinary (non dynamic-array) formulas, as Excel 2016 "
        "would. Note how Excel 365 shows each in the formula bar (with '@'?) and its "
        "value. "
        + " and ".join(area for area, _f, _c in CSE)
        + " hold Ctrl+Shift+Enter arrays whose range is smaller than the result: Excel "
        "shows only the range; Exqui spills the whole result. "
        "E: the formula as Exqui's formula bar shows it. Data: H4:H8 = 1..5.",
    )
    ws.write("E3", "Exqui: formula bar", book.bold)
    ws.set_column("E:E", 30)
    for i in range(5):
        ws.write_number(3 + i, 7, i + 1)
    legacy = (
        "=$H$4:$H$8",
        "=$H$4:$H$8*2",
        "=SUM($H$4:$H$8)",
        "=SUM(IF($H$4:$H$8>2,1,0))",
        "=INDEX($H$4:$H$8,0)",
        "=OFFSET($H$4,0,0,3,1)",
        '=INDIRECT("H4:H8")',
        "=IF($H$4:$H$8>2,1,0)",
        "=SUMPRODUCT(($H$4:$H$8>2)*1)",
        "=VLOOKUP($H$4:$H$5,$H$4:$H$8,1,FALSE)",
    )
    for i, formula in enumerate(legacy):
        r = 4 + i
        cell = f"D{r}"
        book.check(ws, r, f"legacy formula {i + 1}", formula, dynamic=False)
        ws.write_string(f"E{r}", book.ex(ws, cell, raw=True), book.exq)
    ws.write("A16", "CSE arrays smaller than their result", book.bold)
    for area, formula, cells in CSE:
        r = int(area.split(":")[0][1:])
        ws.write(f"A{r}", f"CSE array in {area}", book.wrap)
        ws.write(f"B{r}", exqui.get(("cse", area), ""), book.exq)
        ws.write_blank(f"C{r}", None, book.fill)
        ws.write_array_formula(area, formula)
        book.type_in(ws, area, formula, exqui.get(("cse", area), ""))


# ------------------------------------------------------------------ functions


CSE = (
    ("D17:D18", "{=$H$4:$H$8*10}", "D17:D21"),
    ("D24:E24", "{=TRANSPOSE($H$4:$H$8)}", "D24:H24"),
)


def cse_after(doc) -> dict:
    """Cells D17:D21 / D24:H24 as Exqui shows them (does the CSE array spill?)."""
    sheet = doc.workbook.sheet_by_name("Legacy")
    out = {}
    for area, _formula, cells in CSE:
        rng = Range.parse(cells)
        values = [
            show(sheet.value(r, c))
            for r in range(rng.top, rng.bottom + 1)
            for c in range(rng.left, rng.right + 1)
        ]
        out[("cse", area)] = f"{cells}: " + ", ".join(values)
    return out


def functions_file(book, exqui):
    ws = book.sheet(
        "Edge cases",
        "Function edge cases (Exqui's results unchecked against Excel)",
        "C shows whether Excel's value is the same. Data: H4:H6 = 1,2,3; H8 = #N/A (from =NA()).",
    )
    for i in range(3):
        ws.write_number(3 + i, 7, i + 1)
    ws.write_formula("H8", "=NA()")
    cases = (
        ("SWITCH skips an error case", '=_xlfn.SWITCH(2,NA(),"a",2,"b")'),
        ("SWITCH with error value to match", '=_xlfn.SWITCH(NA(),1,"a","none")'),
        ("SWITCH error case before match", '=_xlfn.SWITCH(2,1/0,"a",2,"b","none")'),
        ("SWITCH error case from a cell (H8)", '=_xlfn.SWITCH(2,$H$8,"a",2,"b")'),
        ("MAP repeats a single value", "=_xlfn.MAP({1,2},5,_xlfn.LAMBDA(_xlpm.a,_xlpm.b,_xlpm.a+_xlpm.b))"),
        ("ISOMITTED(1) inside a LAMBDA", "=_xlfn.LAMBDA(_xlpm.x,_xlfn.ISOMITTED(1))(2)"),
        ("ROWS(5)", "=ROWS(5)"),
        ("COLUMNS(5)", "=COLUMNS(5)"),
        ("ROWS of an array constant", "=ROWS({1;2;3})"),
        ("SEQUENCE more rows than the sheet", "=ROWS(_xlfn.SEQUENCE(1048577))"),
        ("SEQUENCE over the cell limit", "=ROWS(_xlfn.SEQUENCE(1000,1001))"),
        ("MAKEARRAY more rows than the sheet", "=ROWS(_xlfn.MAKEARRAY(1048577,1,_xlfn.LAMBDA(_xlpm.r,_xlpm.c,_xlpm.r)))"),
        ("VSTACK more rows than the sheet", "=ROWS(_xlfn.VSTACK(_xlfn.SEQUENCE(1000000),_xlfn.SEQUENCE(48577)))"),
        ("HSTACK more columns than the sheet", "=COLUMNS(_xlfn.HSTACK(_xlfn.SEQUENCE(1,16384),1))"),
        ("HSTACK taller than 16384 columns", "=ROWS(_xlfn.HSTACK(_xlfn.SEQUENCE(20000),1))"),
        ("MAP with arrays of different shape (spills down)", "=_xlfn.MAP($H$4:$H$6,{10,20},_xlfn.LAMBDA(_xlpm.a,_xlpm.b,_xlpm.a+_xlpm.b))"),
    )  # fmt: skip
    for i, (label, formula) in enumerate(cases):
        book.check(ws, 4 + i, label, formula)


def functions_invalid_file(book, exqui):
    """Excel may refuse these formulas or repair the file."""
    ws = book.sheet(
        "Invalid shapes",
        "Invalid argument shapes (Excel probably rejects these when typed)",
        "Exqui gives #VALUE! when it reads them from a file and refuses them when typed. "
        "Note whether Excel shows a repair dialog when opening the file (and what it "
        "removes), what it shows in D, and whether retyping the formula is refused. "
        "Data: H4:H6 = 1,2,3, I4:I5 = 1,2.",
    )
    for i in range(3):
        ws.write_number(3 + i, 7, i + 1)
    for i in range(2):
        ws.write_number(3 + i, 8, i + 1)
    cases = (
        ("COUNTIF on a number, not a range", "=COUNTIF(1,1)"),
        ("COUNTBLANK on a number", "=COUNTBLANK(1)"),
        ("COUNTIFS ranges of different size", '=COUNTIFS($H$4:$H$6,">0",$I$4:$I$5,">0")'),
        ("IFS condition without value", "=_xlfn.IFS(TRUE,1,FALSE)"),
        ("LAMBDA parameter is a reference", "=_xlfn.LAMBDA(A1,1)(2)"),
        ("LAMBDA called without arguments", "=_xlfn.LAMBDA(_xlpm.x,_xlpm.x)()"),
        ("SUMIF on an array constant", '=SUMIF({1,2,3},">1")'),
        # open questions: Exqui accepts these when typed
        ("COUNTIF on an expression, not a range", "=COUNTIF($H$4:$H$6+0,1)"),
        ("COUNTIF on a range in parentheses", "=COUNTIF(($H$4:$H$6),1)"),
        ("ROW of a number", "=ROW(1)"),
        ("OFFSET from a number", "=OFFSET(1,0,0)"),
        ("ROUND with too few arguments", "=ROUND(1)"),
        ("IF without arguments", "=IF()"),
        ("SWITCH with only the value", "=_xlfn.SWITCH(1)"),
    )
    for i, (label, formula) in enumerate(cases):
        book.check(ws, 4 + i, label, formula, dynamic=False)


# ------------------------------------------------------------------ all functions


# (function, formula): every function of Exqui at least once, each one value or one row.
# LAMBDA/LET parameters need _xlpm.; XlsxWriter adds the other prefixes.
ALL_FUNCTIONS = (
    ("ABS", "=ABS(-2.5)"),
    ("ADDRESS", "=ADDRESS(2,3)"),
    ("ADDRESS", '=ADDRESS(2,3,4,FALSE,"Data")'),
    ("AND", '=AND(TRUE,1,"x"="x")'),
    ("AND", "=AND($S$4:$S$8)"),
    ("AVERAGE", "=AVERAGE($P$4:$P$8,10)"),
    ("AVERAGEIF", '=AVERAGEIF($P$4:$P$8,">2")'),
    ("AVERAGEIF", '=AVERAGEIF($Q$4:$Q$8,"*e*",$R$4:$R$8)'),
    ("AVERAGEIFS", '=AVERAGEIFS($R$4:$R$8,$P$4:$P$8,">1",$Q$4:$Q$8,"<>date")'),
    ("BYCOL", "=BYCOL({1,2;3,4},LAMBDA(_xlpm.c,SUM(_xlpm.c)))"),
    ("BYROW", "=TRANSPOSE(BYROW({1,2;3,4},LAMBDA(_xlpm.r,SUM(_xlpm.r))))"),
    ("CEILING", "=CEILING(2.5,1)"),
    ("CEILING", "=CEILING(-2.5,-2)"),
    ("CEILING", "=CEILING(-2.5,2)"),
    ("CEILING.MATH", "=CEILING.MATH(-2.5)"),
    ("CEILING.MATH", "=CEILING.MATH(-2.5,2,1)"),
    ("CHAR", "=CHAR(65)"),
    ("CHOOSE", '=CHOOSE(2,"a","b","c")'),
    ("CHOOSE", '=CHOOSE(4,"a","b","c")'),
    ("CLEAN", '=CLEAN("a"&CHAR(7)&"b")'),
    ("CODE", '=CODE("Apple")'),
    ("COLUMN", "=COLUMN($R$5)"),
    ("COLUMN", "=COLUMN()"),
    ("COLUMNS", "=COLUMNS($P$4:$R$8)"),
    ("CONCAT", '=CONCAT($Q$4:$Q$5,"-",1.5)'),
    ("CONCATENATE", '=CONCATENATE("a",1,TRUE)'),
    ("COUNT", '=COUNT($P$4:$P$8,$S$4:$S$8,"3")'),
    ("COUNTA", "=COUNTA($S$4:$S$8)"),
    ("COUNTBLANK", "=COUNTBLANK($S$4:$S$8)"),
    ("COUNTIF", "=COUNTIF($P$4:$P$8,1)"),
    ("COUNTIF", '=COUNTIF($Q$4:$Q$8,"?a*")'),
    ("COUNTIF", '=COUNTIF($S$4:$S$8,"<>")'),
    ("COUNTIFS", '=COUNTIFS($P$4:$P$8,">1",$R$4:$R$8,"<50")'),
    ("DATE", "=DATE(2024,2,30)"),
    ("DATE", "=DATE(24,1,1)"),
    ("DATEDIF", '=DATEDIF(DATE(2020,1,31),DATE(2024,3,1),"m")'),
    ("DATEDIF", '=DATEDIF(DATE(2020,1,31),DATE(2024,3,1),"y")'),
    ("DATEDIF", '=DATEDIF(DATE(2020,1,31),DATE(2024,3,1),"md")'),
    ("DATEDIF", '=DATEDIF(DATE(2020,1,31),DATE(2024,3,1),"yd")'),
    ("DATEVALUE", '=DATEVALUE("2024-03-15")'),
    ("DAY", "=DAY(DATE(2024,2,29))"),
    ("DAYS", "=DAYS(DATE(2024,3,1),DATE(2024,1,1))"),
    ("EDATE", "=EDATE(DATE(2024,1,31),1)"),
    ("EOMONTH", "=EOMONTH(DATE(2024,1,15),-1)"),
    ("EXACT", '=EXACT("a","A")'),
    ("EXP", "=EXP(1)"),
    ("FALSE", "=FALSE()"),
    ("FILTER", "=TRANSPOSE(FILTER($Q$4:$Q$8,$P$4:$P$8>2))"),
    ("FILTER", '=FILTER($P$4:$P$8,$P$4:$P$8>9,"none")'),
    ("FILTER", "=FILTER($P$4:$P$8,$P$4:$P$8>9)"),
    ("FIND", '=FIND("an","banana",3)'),
    ("FIND", '=FIND("A","banana")'),
    ("FLOOR", "=FLOOR(2.5,1)"),
    ("FLOOR", "=FLOOR(-2.5,-2)"),
    ("FLOOR", "=FLOOR(2.5,-1)"),
    ("FLOOR.MATH", "=FLOOR.MATH(-2.5)"),
    ("FLOOR.MATH", "=FLOOR.MATH(-2.5,2,1)"),
    ("HLOOKUP", '=HLOOKUP(4,{1,2,4;"a","b","c"},2,FALSE)'),
    ("HLOOKUP", '=HLOOKUP(3,{1,2,4;"a","b","c"},2)'),
    ("HOUR", "=HOUR(0.75)"),
    ("HSTACK", '=HSTACK({1,2},"x")'),
    ("HYPERLINK", '=HYPERLINK("https://example.org","link")'),
    ("IF", '=IF(0,"yes","no")'),
    ("IF", "=IF(FALSE,1)"),
    ("IFERROR", '=IFERROR(1/0,"div")'),
    ("IFNA", '=IFNA(NA(),"na")'),
    ("IFS", '=IFS(1>2,"a",2>1,"b")'),
    ("IFS", '=IFS(1>2,"a")'),
    ("INDEX", "=INDEX($P$4:$R$8,3,3)"),
    ("INDEX", "=INDEX({1,2;3,4},2)"),
    ("INDEX", "=INDEX($P$4:$R$8,6,1)"),
    ("INDIRECT", '=INDIRECT("R5")'),
    ("INDIRECT", '=SUM(INDIRECT("P4:P8"))'),
    ("INDIRECT", '=INDIRECT("R5C18",FALSE)'),
    ("INT", "=INT(-2.5)"),
    ("ISBLANK", "=ISBLANK($S$7)"),
    ("ISERROR", "=ISERROR(1/0)"),
    ("ISEVEN", "=ISEVEN(-3.5)"),
    ("ISLOGICAL", "=ISLOGICAL($S$6)"),
    ("ISNA", "=ISNA(NA())"),
    ("ISNUMBER", '=ISNUMBER("1")'),
    ("ISODD", "=ISODD(3.9)"),
    ("ISOMITTED", "=LAMBDA(_xlpm.a,_xlpm.b,ISOMITTED(_xlpm.b))(1,)"),
    ("ISREF", "=ISREF($P$4)"),
    ("ISREF", "=ISREF(1)"),
    ("ISTEXT", "=ISTEXT($Q$4)"),
    ("LAMBDA", "=LAMBDA(_xlpm.x,_xlpm.x*2)(21)"),
    ("LARGE", "=LARGE($P$4:$P$8,2)"),
    ("LARGE", "=LARGE($P$4:$P$8,6)"),
    ("LEFT", '=LEFT("abc")'),
    ("LEFT", '=LEFT("abc",5)'),
    ("LEN", '=LEN("héllo")'),
    ("LET", "=LET(_xlpm.x,2,_xlpm.y,_xlpm.x*3,_xlpm.x+_xlpm.y)"),
    ("LN", "=LN(10)"),
    ("LN", "=LN(0)"),
    ("LOG10", "=LOG10(0.001)"),
    ("LOWER", '=LOWER("ÄBC")'),
    ("MAKEARRAY", "=MAKEARRAY(1,3,LAMBDA(_xlpm.r,_xlpm.c,_xlpm.r*10+_xlpm.c))"),
    ("MAP", "=MAP({1,2,3},LAMBDA(_xlpm.x,_xlpm.x^2))"),
    ("MATCH", "=MATCH(4,$P$4:$P$8,0)"),
    ("MATCH", "=MATCH(3.5,{1,2,3,4},1)"),
    ("MATCH", "=MATCH(2.5,{4,3,2,1},-1)"),
    ("MATCH", '=MATCH("c*",$Q$4:$Q$8,0)'),
    ("MAX", "=MAX($P$4:$P$8,-1)"),
    ("MAX", "=MAX($S$4:$S$8)"),
    ("MAXIFS", '=MAXIFS($R$4:$R$8,$P$4:$P$8,"<4")'),
    ("MEDIAN", "=MEDIAN($P$4:$P$8)"),
    ("MID", '=MID("abcdef",2,3)'),
    ("MID", '=MID("abc",5,2)'),
    ("MIN", "=MIN($S$4:$S$8)"),
    ("MINIFS", '=MINIFS($R$4:$R$8,$Q$4:$Q$8,"<>apple")'),
    ("MINUTE", "=MINUTE(TIME(1,59,59))"),
    ("MOD", "=MOD(-7,3)"),
    ("MOD", "=MOD(7,-3)"),
    ("MOD", "=MOD(5,0)"),
    ("MONTH", "=MONTH(DATE(2024,13,1))"),
    ("MROUND", "=MROUND(7.5,2)"),
    ("MROUND", "=MROUND(-7.5,-2)"),
    ("MROUND", "=MROUND(7.5,-2)"),
    ("N", "=N(TRUE)"),
    ("N", '=N("a")'),
    ("NA", "=NA()"),
    ("NETWORKDAYS", "=NETWORKDAYS(DATE(2024,1,1),DATE(2024,1,31))"),
    ("NETWORKDAYS", "=NETWORKDAYS(DATE(2024,1,31),DATE(2024,1,1),DATE(2024,1,15))"),
    ("NOT", "=NOT(0)"),
    ("NOW", "=AND(NOW()>=TODAY(),NOW()<TODAY()+1)"),
    ("OFFSET", "=SUM(OFFSET($P$4,1,1,2,2))"),
    ("OFFSET", "=OFFSET($P$4,2,2)"),
    ("OR", "=OR(FALSE,0)"),
    ("OR", "=OR($S$4:$S$8)"),
    ("PI", "=PI()"),
    ("PMT", "=PMT(0.05/12,360,200000)"),
    ("PMT", "=PMT(0,10,1000,0,1)"),
    ("PMT", "=PMT(0.05,10,1000,500,1)"),
    ("POWER", "=POWER(2,0.5)"),
    ("POWER", "=POWER(0,0)"),
    ("PRODUCT", "=PRODUCT($P$4:$P$8,2)"),
    ("PROPER", '=PROPER("hello wORLD 2go")'),
    ("QUOTIENT", "=QUOTIENT(-7,2)"),
    ("RAND", "=INT(RAND())"),
    ("RANDBETWEEN", "=RANDBETWEEN(5,5)"),
    ("RANK", "=RANK(4,$P$4:$P$8)"),
    ("RANK", "=RANK(1,$P$4:$P$8,1)"),
    ("RANK.EQ", "=RANK.EQ(1,$P$4:$P$8)"),
    ("REDUCE", "=REDUCE(0,{1,2,3},LAMBDA(_xlpm.a,_xlpm.v,_xlpm.a+_xlpm.v))"),
    ("REPT", '=REPT("ab",3)'),
    ("RIGHT", '=RIGHT("abc",2)'),
    ("ROUND", "=ROUND(2.5,0)"),
    ("ROUND", "=ROUND(-2.5,0)"),
    ("ROUND", "=ROUND(1234.5,-2)"),
    ("ROUND", "=ROUND(1.005,2)"),
    ("ROUNDDOWN", "=ROUNDDOWN(-3.14159,3)"),
    ("ROUNDUP", "=ROUNDUP(3.14159,2)"),
    ("ROUNDUP", "=ROUNDUP(-3.14159,1)"),
    ("ROW", "=ROW($R$7)"),
    ("ROWS", "=ROWS($P$4:$P$8)"),
    ("SCAN", "=SCAN(0,{1,2,3},LAMBDA(_xlpm.a,_xlpm.v,_xlpm.a+_xlpm.v))"),
    ("SEARCH", '=SEARCH("N?N","banana")'),
    ("SEARCH", '=SEARCH("x","banana")'),
    ("SECOND", '=SECOND("12:34:56")'),
    ("SEQUENCE", "=SEQUENCE(1,4,10,-2)"),
    ("SIGN", "=SIGN(-0.5)"),
    ("SMALL", "=SMALL($P$4:$P$8,2)"),
    ("SORT", "=SORT({3,1,2},,,TRUE)"),
    ("SORT", "=TRANSPOSE(SORT($Q$4:$Q$8,,-1))"),
    ("SORTBY", "=TRANSPOSE(SORTBY($Q$4:$Q$8,$P$4:$P$8,-1))"),
    ("SQRT", "=SQRT(16)"),
    ("SQRT", "=SQRT(-1)"),
    ("STDEV", "=STDEV($P$4:$P$8)"),
    ("STDEV.P", "=STDEV.P($P$4:$P$8)"),
    ("STDEV.S", "=STDEV.S($P$4:$P$8)"),
    ("STDEV.S", "=STDEV.S(1)"),
    ("STDEVP", "=STDEVP($P$4:$P$8)"),
    ("SUBSTITUTE", '=SUBSTITUTE("aaa","a","b",2)'),
    ("SUBSTITUTE", '=SUBSTITUTE("aaa","a","b")'),
    ("SUBTOTAL", "=SUBTOTAL(9,$P$4:$P$8)"),
    ("SUBTOTAL", "=SUBTOTAL(1,$P$4:$P$8)"),
    ("SUBTOTAL", "=SUBTOTAL(104,$P$4:$P$8)"),
    ("SUM", '=SUM($P$4:$P$8,"2",TRUE)'),
    ("SUM", "=SUM($S$4:$S$8)"),
    ("SUMIF", '=SUMIF($Q$4:$Q$8,"<c",$R$4:$R$8)'),
    ("SUMIFS", "=SUMIFS($R$4:$R$8,$P$4:$P$8,1)"),
    ("SUMPRODUCT", "=SUMPRODUCT($P$4:$P$8,$R$4:$R$8)"),
    ("SUMPRODUCT", "=SUMPRODUCT(($P$4:$P$8>2)*$R$4:$R$8)"),
    ("SWITCH", '=SWITCH(3,1,"a",2,"b","other")'),
    ("SWITCH", '=SWITCH(3,1,"a",2,"b")'),
    ("T", "=T(1)"),
    ("T", '=T("x")'),
    ("TEXT", '=TEXT(5,"000")'),
    ("TEXT", '=TEXT(0.25,"0%")'),
    ("TEXT (locale: en)", '=TEXT(1234.567,"#,##0.00")'),
    ("TEXT (locale: en)", '=TEXT(DATE(2024,3,5),"yyyy-mm-dd")'),
    ("TEXTAFTER", '=TEXTAFTER("a-b-c","-",-1)'),
    ("TEXTAFTER", '=TEXTAFTER("a-b-c","x",,,,"none")'),
    ("TEXTBEFORE", '=TEXTBEFORE("a-b-c","-",2)'),
    ("TEXTBEFORE", '=TEXTBEFORE("a-B-c","b",1,1)'),
    ("TEXTJOIN", '=TEXTJOIN(",",TRUE,$S$4:$S$8)'),
    ("TEXTJOIN", '=TEXTJOIN(",",FALSE,$S$4:$S$8)'),
    ("TEXTSPLIT", '=TEXTSPLIT("a,b,,c",",",,TRUE)'),
    ("TEXTSPLIT", '=TEXTSPLIT("a,b,,c",",")'),
    ("TIME", "=TIME(25,30,0)"),
    ("TIMEVALUE", '=TIMEVALUE("18:30")'),
    ("TODAY", "=TODAY()=INT(NOW())"),
    ("TRANSPOSE", "=TRANSPOSE({1;2;3})"),
    ("TRIM", '=TRIM("  a   b  ")'),
    ("TRIMRANGE", "=ROWS(_xlfn.TRIMRANGE($P$1:$P$20))"),
    ("TRIMRANGE", "=ROWS(_xlfn.TRIMRANGE($S$4:$S$20))"),
    ("TRUE", "=TRUE()"),
    ("TRUNC", "=TRUNC(-2.7)"),
    ("TRUNC", "=TRUNC(3.14159,2)"),
    ("TRUNC", "=TRUNC(1234.5,-2)"),
    ("UNIQUE", "=UNIQUE({1,2,1,3},TRUE)"),
    ("UNIQUE", "=UNIQUE({1,2,1,3},TRUE,TRUE)"),
    ("UNIQUE", '=TRANSPOSE(UNIQUE({"a";"A";"b"}))'),
    ("UPPER", '=UPPER("straße")'),
    ("VALUE", '=VALUE("50%")'),
    ("VALUE", '=VALUE("1e3")'),
    ("VALUE", '=VALUE("abc")'),
    ("VAR", "=VAR($P$4:$P$8)"),
    ("VAR.P", "=VAR.P($P$4:$P$8)"),
    ("VAR.S", "=VAR.S($P$4:$P$8)"),
    ("VARP", "=VARP($P$4:$P$8)"),
    ("VLOOKUP", "=VLOOKUP(4,$P$4:$R$8,3,FALSE)"),
    ("VLOOKUP", '=VLOOKUP(2.5,{1,"a";2,"b";3,"c"},2)'),
    ("VLOOKUP", '=VLOOKUP("B*",$Q$4:$R$8,2,FALSE)'),
    ("VLOOKUP", "=VLOOKUP(9,$P$4:$R$8,4,FALSE)"),
    ("VSTACK", "=TRANSPOSE(VSTACK({1;2},3))"),
    ("VSTACK", "=COUNTA(VSTACK({1,2},3))"),
    ("WEEKDAY", "=WEEKDAY(DATE(2024,3,10))"),
    ("WEEKDAY", "=WEEKDAY(DATE(2024,3,10),2)"),
    ("WEEKDAY", "=WEEKDAY(DATE(2024,3,10),3)"),
    ("WORKDAY", "=WORKDAY(DATE(2024,1,5),3)"),
    ("WORKDAY", "=WORKDAY(DATE(2024,1,8),-1,DATE(2024,1,5))"),
    ("XLOOKUP", '=XLOOKUP("cherry",$Q$4:$Q$8,$R$4:$R$8)'),
    ("XLOOKUP", '=XLOOKUP(35,$R$4:$R$8,$Q$4:$Q$8,"none",1)'),
    ("XLOOKUP", "=XLOOKUP(1,$P$4:$P$8,$Q$4:$Q$8,,0,-1)"),
    ("XLOOKUP", '=XLOOKUP("x",$Q$4:$Q$8,$R$4:$R$8)'),
    ("XOR", "=XOR(TRUE,TRUE,TRUE)"),
    ("YEAR", "=YEAR(45000)"),
)

FUNCTION_DATA = (
    # P: numbers, Q: text, R: numbers, S: mixed (S7 empty)
    (3, "apple", 10, 2),
    (1, "banana", 20, "x"),
    (4, "cherry", 30, True),
    (1, "date", 40, None),
    (5, "elder", 50, 7),
)


def all_functions_file(book, exqui):
    ws = book.sheet(
        "All functions",
        "Every function Exqui knows",
        "C is green when Excel/LibreOffice calculates the same value as Exqui (B), red "
        "otherwise. Recalculate everything first (Excel: Ctrl+Alt+F9, LibreOffice: Data > "
        "Calculate > Recalculate Hard). TEXT with separators or date codes assumes an "
        "English locale. Data: P4:P8 numbers, Q4:Q8 text, R4:R8 numbers, S4:S8 mixed "
        "(S7 empty).",
    )
    ws.write_row("P3", ["Numbers", "Text", "Numbers", "Mixed"], book.bold)
    for i, row in enumerate(FUNCTION_DATA):
        for c, v in enumerate(row):
            if v is not None:
                ws.write(3 + i, 15 + c, v)
    for i, (name, formula) in enumerate(ALL_FUNCTIONS):
        book.check(ws, 4 + i, name, formula)


def check_function_coverage() -> None:
    """Every registered function has a check."""
    from exqui.core.evaluation.functions._registry import FUNCTIONS

    tested = {name.split(" ")[0] for name, _f in ALL_FUNCTIONS}
    missing = sorted(str(name) for name in FUNCTIONS if str(name) not in tested)
    assert not missing, f"functions without a check in ALL_FUNCTIONS: {', '.join(missing)}"


# ------------------------------------------------------------------ clipboard


def clipboard_parts(sheet, area: Range) -> str:
    notes = [cell_name(*p) for p in sorted(sheet.notes) if area.contains(*p)]
    links = [cell_name(*p) for p in sorted(sheet.links) if area.contains(*p)]
    merges = [m.to_a1() for m in sheet.merges if m.intersect(area) is not None]
    rules = [
        f"{r.kind} " + " ".join(x.to_a1() for x in r.ranges)
        for r in sheet.validation
        if any(x.intersect(area) is not None for x in r.ranges)
    ]
    return (
        f"notes {', '.join(notes) or '–'}; links {', '.join(links) or '–'}; "
        f"merges {', '.join(merges) or '–'}; validation {'; '.join(rules) or '–'}"
    )


def clipboard_before(doc) -> dict:
    return {"before": clipboard_parts(doc.workbook.sheet_by_name("Clipboard"), CLIP_TARGET)}


CLIP_TARGET = Range.parse("E3:G5")


def clipboard_after(path) -> dict:
    """Exqui's copy + paste A3:C5 → E3 and autofill A3:C5 → A3:C11."""
    out = {}
    doc = load(path)
    sheet = doc.workbook.sheet_by_name("Clipboard")
    block = clipboard.copy_block(sheet, Range.parse("A3:C5"), wb=doc.workbook)
    command, _area = sheet_ops.paste_block(sheet, 2, 4, block)
    doc.execute(command)
    out["paste"] = clipboard_parts(sheet, CLIP_TARGET)

    doc = load(path)
    sheet = doc.workbook.sheet_by_name("Clipboard")
    command = sheet_ops.autofill(
        sheet, Range.parse("A3:C5"), Range.parse("A3:C11"), wb=doc.workbook
    )
    doc.execute(command)
    out["fill"] = clipboard_parts(sheet, Range.parse("A6:C11"))
    return out


def clipboard_file(book, exqui):
    ws = book.wb.add_worksheet("Clipboard")
    ws.set_column("A:G", 14)
    ws.set_column("I:I", 60)
    ws.write("A1", "Copy + paste and autofill: notes, links, merges, validation", book.title)
    ws.write("A2", "Source A3:C5", book.bold)
    ws.write("E2", "Target E3:G5", book.bold)
    for r in range(3, 6):
        for c in "ABC":
            ws.write(f"{c}{r}", f"src {c}{r}")
        for c in "EFG":
            ws.write(f"{c}{r}", f"tgt {c}{r}")
    # source: note A3, link B3, merge B5:C5, validation C3
    ws.write_comment("A3", "source note")
    ws.write_url("B3", "https://example.org/source", string="src B3")
    ws.merge_range("B5:C5", "src B5:C5 merged")
    ws.data_validation("C3", {"validate": "integer", "criteria": ">", "value": 0})
    # target: own note F4, link G3, merge E5:F5, validation E4 – where the source has none
    ws.write_comment("F4", "target note")
    ws.write_url("G3", "https://example.org/target", string="tgt G3")
    ws.merge_range("E5:F5", "tgt E5:F5 merged")
    ws.data_validation("E4", {"validate": "list", "source": ["x", "y"]})
    steps = (
        ("Before (E3:G5)", exqui.get("before", "")),
        ("Step 1: copy A3:C5, paste at E3 (normal paste). What is left in E3:G5?",
         exqui.get("paste", "")),
        (("Step 2 (fresh file): select A3:C5, drag the fill handle down to row 11. "
          "What do A6:C11 get?"), exqui.get("fill", "")),
    )  # fmt: skip
    ws.write("I2", "Check / Exqui (blue) / Excel (fill in below each)", book.bold)
    r = 3
    for label, text in steps:
        ws.write(f"I{r}", label, book.wrap)
        ws.write(f"I{r + 1}", text, book.exq)
        ws.write_blank(f"I{r + 2}", None, book.fill)
        r += 4


# ------------------------------------------------------------------ pictures


def png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Plain coloured PNG with a dark frame, without image libraries."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    def pixel(x, y):
        edge = x < 3 or y < 3 or x >= width - 3 or y >= height - 3
        return bytes((40, 40, 40) if edge else rgb)

    rows = b"".join(b"\x00" + b"".join(pixel(x, y) for x in range(width)) for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


PICTURES = (
    # cell, object_position (1 move+size, 2 move only, 3 neither), colour, inside the block
    ("B3", 1, (53, 132, 228), "move and size with cells"),
    ("B10", 2, (46, 194, 126), "move but don't size"),
    ("E3", 3, (230, 97, 0), "don't move or size"),
    ("E14", 1, (145, 65, 172), "top-left inside, extends below the block"),
    ("L3", 1, (120, 120, 120), "outside the block"),
)


def pictures_file(book, _exqui):
    ws = book.wb.add_worksheet("Pictures")
    ws.write("A1", "Cut + paste of a block with pictures", book.title)
    ws.write(
        "A2",
        "Select A3:H16 (yellow), Cut, select R3, Paste. Which pictures move? "
        "Exqui moves every picture whose top-left cell is in the block (rows 20+).",
    )
    yellow = book.wb.add_format({"bg_color": "#FFF5CC"})
    for r in range(2, 16):
        for c in range(8):
            ws.write_blank(r, c, None, yellow)
    for cell, position, colour, label in PICTURES:
        data = io.BytesIO(png(110, 70, colour))
        ws.insert_image(
            cell,
            f"{label}.png",
            {"image_data": data, "object_position": position, "description": label},
        )
    ws.write("A20", "Picture (top-left cell)", book.bold)
    ws.write("B20", "Exqui", book.bold)
    ws.write("C20", "Excel (fill in)", book.bold)
    ws.set_column("A:A", 44)
    ws.set_column("B:C", 18)
    block = Range.parse("A3:H16")
    for i, (cell, _p, _c, label) in enumerate(PICTURES):
        r = 21 + i
        moves = "moves" if block.contains(*rc(cell)) else "stays"
        ws.write(f"A{r}", f"{label} ({cell})")
        ws.write(f"B{r}", moves, book.exq)
        ws.write_blank(f"C{r}", None, book.fill)


# ------------------------------------------------------------------ charts


def chart_data(ws, bold):
    ws.write_row("A1", ["Month", "Sales", "Margin %", "Costs"], bold)
    rows = (("Jan", 120, 0.12, 80), ("Feb", 150, 0.18, 95), ("Mar", 90, 0.08, 70),
            ("Apr", 180, 0.22, 110), ("May", 160, 0.2, 100), ("Jun", 200, 0.25, 120))  # fmt: skip
    for i, row in enumerate(rows, 1):
        ws.write_row(i, 0, row)


def series(sheet, col, **extra):
    return {
        "name": [sheet, 0, col],
        "categories": [sheet, 1, 0, 6, 0],
        "values": [sheet, 1, col, 6, col],
        **extra,
    }


def chart_sheet_file(book, exqui):
    ws = book.sheet(
        "Chart sheets",
        "Chart sheets inside 3D references",
        "Sheet order: Chart sheets, First, Chart1 (chart sheet), Last. First!A1 = 1, "
        "Last!A1 = 100. Exqui skips the chart sheet. References to a chart sheet's cells: "
        "compat-invalid.xlsx, sheet Chart refs.",
    )
    book.check(ws, 4, "SUM over First:Last (spans Chart1)", "=SUM(First:Last!A1)", dynamic=False)
    book.check(ws, 5, "COUNT over First:Last", "=COUNT(First:Last!A1:A3)", dynamic=False)
    first = book.wb.add_worksheet("First")
    chart_data(first, book.bold)
    sheet = book.wb.add_chartsheet("Chart1")
    chart = book.wb.add_chart({"type": "column"})
    chart.add_series(series("First", 1))
    sheet.set_chart(chart)
    last = book.wb.add_worksheet("Last")
    last.write_number("A1", 100)
    first.write_number("A1", 1)  # overwrites the header "Month" on purpose: a number


def chart_sheet_ref_file(book, exqui):
    """Excel may repair a file whose formulas name a chart sheet."""
    ws = book.sheet(
        "Chart refs",
        "References to cells of a chart sheet",
        "Chart1 is the chart sheet after Chart data. Exqui gives #REF! when it reads them "
        "from a file and refuses them when typed. Does Excel repair the file on opening "
        "(and remove these formulas), and what do D4:D7 show?",
    )
    book.check(ws, 4, "='Chart1'!A1", "=Chart1!A1", dynamic=False)
    book.check(ws, 5, "=SUM(Chart1!A1:A3)", "=SUM(Chart1!A1:A3)", dynamic=False)
    book.check(ws, 6, '=IFERROR(Chart1!A1,"error")', '=IFERROR(Chart1!A1,"error")', dynamic=False)
    book.check(ws, 7, "=ISREF(Chart1!A1)", "=ISREF(Chart1!A1)", dynamic=False)
    data = book.wb.add_worksheet("Chart data")
    chart_data(data, book.bold)
    sheet = book.wb.add_chartsheet("Chart1")
    chart = book.wb.add_chart({"type": "column"})
    chart.add_series(series("Chart data", 1))
    sheet.set_chart(chart)


def charts_file(book, _exqui):
    """For a round trip through Excel (saved as compat-excel.xlsx, imported again)."""
    wb = book.wb
    ws = wb.add_worksheet("Charts")
    chart_data(ws, book.bold)
    ws.write(
        "F1",
        "Open in Excel, change nothing, save as compat-excel.xlsx, open that in Exqui: "
        "compare each chart on this sheet and on 'Area chart' and note what the import "
        "report lists.",
    )

    # combined: columns (primary) + line on the secondary axis
    combo = wb.add_chart({"type": "column"})
    combo.add_series(series("Charts", 1))
    combo.add_series(series("Charts", 3))
    line = wb.add_chart({"type": "line"})
    line.add_series(series("Charts", 2, y2_axis=True, marker={"type": "circle"}))
    line.set_y2_axis({"min": 0, "max": 0.3, "num_format": "0%", "name": "Margin"})
    combo.combine(line)
    combo.set_title({"name": "Combined, secondary axis"})
    ws.insert_chart("F3", combo)

    # styles and colours
    styled = wb.add_chart({"type": "column"})
    styled.add_series(series(
        "Charts", 1,
        fill={"color": "#E01B24"},
        border={"color": "#000000", "width": 1.5},
        data_labels={"value": True, "position": "outside_end"},
        trendline={"type": "linear", "display_equation": True},
        y_error_bars={"type": "percentage", "value": 10},
    ))  # fmt: skip
    styled.add_series(series("Charts", 3, gradient={"colors": ["#1C71D8", "#99C1F1"]}))
    styled.set_title({"name": "Colours, labels, trendline, error bars"})
    styled.set_style(26)
    styled.set_chartarea({"fill": {"color": "#F6F5F4"}})
    styled.set_plotarea({"pattern": {"pattern": "percent_5", "fg_color": "#C0BFBC"}})
    styled.set_legend({"position": "bottom"})
    styled.set_table()
    ws.insert_chart("F19", styled)

    pie = wb.add_chart({"type": "doughnut"})
    pie.add_series(series(
        "Charts", 1,
        points=[{"fill": {"color": "#3584E4"}}, {"fill": {"color": "#33D17A"}},
                {"fill": {"color": "#F6D32D"}}],
        data_labels={"percentage": True},
    ))  # fmt: skip
    pie.set_title({"name": "Doughnut, point colours"})
    ws.insert_chart("N3", pie)

    scatter = wb.add_chart({"type": "scatter", "subtype": "smooth_with_markers"})
    scatter.add_series({
        "name": "Sales vs costs",
        "categories": ["Charts", 1, 3, 6, 3],
        "values": ["Charts", 1, 1, 6, 1],
        "marker": {"type": "diamond", "size": 8, "fill": {"color": "#C64600"}},
        "line": {"dash_type": "dash"},
    })  # fmt: skip
    scatter.set_x_axis({"log_base": 10, "name": "Costs"})
    scatter.set_y_axis({"major_gridlines": {"visible": False}, "name": "Sales"})
    scatter.set_title({"name": "Scatter, log axis, dashed"})
    ws.insert_chart("N19", scatter)

    sheet = wb.add_chartsheet("Area chart")
    area = wb.add_chart({"type": "area", "subtype": "stacked"})
    area.add_series(series("Charts", 1))
    area.add_series(series("Charts", 3))
    area.set_title({"name": "Stacked area on a chart sheet"})
    sheet.set_chart(area)


# ------------------------------------------------------------------ OpenDocument


ODS_FUNCTIONS = (
    "=CEILING(2.5,1)", "=CEILING(-2.5,1)", "=CEILING(-2.5,-1)", "=CEILING(2.5,-1)",
    "=CEILING(-2.5,2)", "=FLOOR(2.5,1)", "=FLOOR(-2.5,1)", "=FLOOR(-2.5,-1)",
    "=FLOOR(2.5,-1)", "=FLOOR(-2.5,2)", "=CEILING(0.25,0.1)", "=FLOOR(7,0)",
)  # fmt: skip


def ods_source(path, exqui):
    """xlsx that Exqui imports and writes as compat.ods."""
    book = Book(path, exqui)
    ws = book.sheet(
        "Functions",
        "CEILING / FLOOR written as COM.MICROSOFT.CEILING/FLOOR",
        "Exqui's values follow Excel. C shows whether LibreOffice calculates the same; note "
        "how its formula bar shows the function (CEILING.XCL?).",
    )
    for i, formula in enumerate(ODS_FUNCTIONS):
        book.check(ws, 4 + i, formula, formula, dynamic=False)

    ws = book.sheet(
        "Unparsable",
        "Formulas Exqui cannot parse, written as msoxl:=…",
        "Exqui keeps the formula text and the last value from the file. Does LibreOffice "
        "accept the msoxl: namespace (value in D, formula in the formula bar)? The sheet "
        "msoxl holds hand-written msoxl: formulas in plain Excel syntax for comparison. "
        "Data: A20:B23 = 1..8.",
    )
    for r in range(4):
        ws.write_number(19 + r, 0, r + 1)
        ws.write_number(19 + r, 1, r + 5)
    unparsable = (
        ("trimmed reference A20:.A23", "=SUM(A20:.A23)", 10),
        ("chained range A20:A21:B23", "=SUM(A20:A21:B23)", 36),
    )
    for i, (label, formula, cached) in enumerate(unparsable):
        r = 4 + i
        ws.write(f"A{r}", label, book.wrap)
        ws.write(f"B{r}", f"kept as text, shows {cached}", book.exq)
        book.match(ws, f"C{r}", f"D{r}", expected=cached if exqui else None)
        ws.write_formula(f"D{r}", formula, None, cached)
        book.type_in(ws, f"D{r}", formula)

    ws = book.sheet(
        "Formats",
        "Number formats: language currencies and fill characters",
        "Check how LibreOffice shows D4:D7 (Format > Cells shows the format code).",
    )
    formats = (
        ("Currency [$€-407] (written as plain €)", "#,##0.00 [$€-407]", -1234.5),
        ("Currency [$CHF-807]", "[$CHF-807] #,##0.00", 99.5),
        ("Fill character * (number:fill-character)", "* #,##0.00", 12.5),
        ("Fill with dashes", "#,##0*-", 42),
    )
    for i, (label, code, value) in enumerate(formats):
        r = 4 + i
        ws.write(f"A{r}", label, book.wrap)
        ws.write(f"B{r}", code, book.exq)
        ws.write_blank(f"C{r}", None, book.fill)
        ws.write_number(f"D{r}", value, book.wb.add_format({"num_format": code}))
    ws.set_column("D:D", 24)

    ws = book.wb.add_worksheet("Frozen")
    ws.freeze_panes(2, 1)  # rows 1-2 and column A
    ws.write("A1", "Frozen: rows 1–2 and column A (Exqui writes settings.xml).", book.bold)
    ws.write("A2", "Scroll: do they stay? Then freeze at C4 in LibreOffice, save as "
             "lo-frozen.ods and open that in Exqui.")  # fmt: skip
    for r in range(2, 80):
        ws.write(r, 0, f"Row {r + 1}")
        for c in range(1, 30):
            ws.write_number(r, c, r * 100 + c)
    all_functions_file(book, exqui)
    book.close()


def ods_file(path) -> None:
    source = path.with_suffix(".source.xlsx")
    two_pass(ods_source, source)
    wb, _report = xlsx_io.load(str(source))
    Document(wb)  # calculated values
    _result, data = ods_writer.to_bytes(wb)
    path.write_bytes(data)
    source.unlink()
    add_msoxl_table(path)


MSOXL = (
    # (formula, wrong cached value: shows whether the cell was recalculated)
    ("msoxl:=SUM(A1:A3)", 0),
    ("msoxl:=A1*10", 0),
    ("msoxl:=SUM(A1:.A3)", 0),
    ("of:=SUM([.A1:.A3])", 0),
)


def add_msoxl_table(path) -> None:
    """Append a hand-written table: does LibreOffice accept msoxl: formulas at all?"""

    def cell(value=None, text=None, formula=None):
        attrs = f' table:formula="{formula}"' if formula else ""
        if value is not None:
            attrs += f' office:value-type="float" office:value="{value}"'
            return f"<table:table-cell{attrs}><text:p>{value}</text:p></table:table-cell>"
        return (
            f'<table:table-cell office:value-type="string"><text:p>{text}</text:p>'
            "</table:table-cell>"
        )

    rows = []
    for i, (formula, cached) in enumerate(MSOXL):
        label = formula.replace('"', "&quot;")
        rows.append(
            "<table:table-row>"
            + cell(value=i + 1)
            + cell(value=cached, formula=label)
            + cell(text=f"B: {label} (cached {cached}; A1:A3 = 1,2,3)")
            + "</table:table-row>"
        )
    table = '<table:table table:name="msoxl">' + "".join(rows) + "</table:table>"

    def patch(name: str, data: bytes) -> bytes:
        if name != "content.xml":
            return data
        end = data.rindex(b"</table:table>") + len(b"</table:table>")
        return data[:end] + table.encode() + data[end:]

    patch_zip(path, patch)


# ------------------------------------------------------------------ main


XLSX_SECTIONS = (
    references_3d,
    validation_file,
    protection_file,
    names_file,
    lambda_file,
    arrays_file,
    functions_file,
    all_functions_file,
    clipboard_file,
    pictures_file,
    chart_sheet_file,
    charts_file,
)

# formulas Excel removes when opening (repair): apart, so compat.xlsx opens cleanly
INVALID_SECTIONS = (functions_invalid_file, chart_sheet_ref_file)


def xlsx_file(path, exqui):
    book = Book(path, exqui)
    for section in XLSX_SECTIONS:
        section(book, exqui)
    book.close()
    patch_protection(path)


def invalid_file(path, exqui):
    book = Book(path, exqui)
    for section in INVALID_SECTIONS:
        section(book, exqui)
    book.close()


def xlsx_after(path) -> dict:
    """Results of Exqui's checks and commands; every command runs on a fresh load."""
    doc = load(path)
    out = {}
    for read in (validation_results, names_imported, cse_after, clipboard_before):
        out.update(read(doc))
    for run in (three_d_after, names_after, clipboard_after):
        out.update(run(path))
    return out


def check_matches(path: pathlib.Path) -> list[str]:
    """Match cells Exqui itself does not find TRUE (.ods after a round trip); rows
    expecting an error are skipped (Exqui has no ERROR.TYPE)."""
    if path.suffix == ".ods":
        from exqui.core.fileio.ods import reader as ods_reader

        wb = ods_reader.load_data(path.read_bytes())[0]
    else:
        wb = xlsx_io.load(str(path))[0]
    Document(wb)
    bad = []
    for sheet in wb.sheets:
        for (r, c), cell in sorted(sheet.cells.items()):
            if cell.raw.startswith("=IFERROR(") and "ERROR.TYPE" not in cell.raw:
                if sheet.value(r, c) is not True and cell.raw.endswith(",FALSE)"):
                    bad.append(f"{path.name} {sheet.name}!{cell_name(r, c)}")
    return bad


def split_files(exqui: dict) -> list[pathlib.Path]:
    """Each section of compat.xlsx as its own file in split/, with the whole file's
    results: to find the part a program refuses."""
    folder = HERE / "split"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.xlsx"):
        old.unlink()
    out = []
    for i, section in enumerate(XLSX_SECTIONS, 1):
        path = folder / f"{i:02}-{section.__name__.removesuffix('_file')}.xlsx"
        book = Book(path, exqui)
        section(book, exqui)
        book.close()
        if section is protection_file:
            patch_protection(path)
        out.append(path)
    return out


def generate(split: bool = False) -> list[pathlib.Path]:
    check_function_coverage()
    xlsx, invalid, ods = HERE / "compat.xlsx", HERE / "compat-invalid.xlsx", HERE / "compat.ods"
    exqui = two_pass(xlsx_file, xlsx, xlsx_after)
    check_protection(xlsx)
    two_pass(invalid_file, invalid)
    ods_file(ods)
    for problem in check_matches(xlsx) + check_matches(invalid) + check_matches(ods):
        print("Exqui does not match itself:", problem, file=sys.stderr)
    return [xlsx, invalid, ods, *(split_files(exqui) if split else ())]


if __name__ == "__main__":
    for written in generate(split="--split" in sys.argv[1:]):
        print("wrote", written.relative_to(HERE.parent.parent))
