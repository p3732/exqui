# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Write compat.xlsx, compat-invalid.xlsx and compat.ods to open in Excel or LibreOffice
(see README.md):

    python3 test/compat/generate.py

Each check row shows Exqui's result; its match cell is green when the other program
calculates the same. Each file is written twice, the second time with Exqui's results.
"""

import gettext
import importlib.util
import pathlib
import re
import sys
import zipfile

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

from exqui.core.base.address import Range, cell_name, parse_cell
from exqui.core.base.values import CellError
from exqui.core.editing.document import Document
from exqui.core.fileio import xlsx_io
from exqui.core.fileio.ods import writer as ods_writer

WIDTHS = {"A": 46, "B": 30, "C": 26, "D": 24}
COLUMNS = ("Check", "Exqui", "same?", "Formula or object")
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
    """Results by (sheet, cell), match formulas by (sheet, cell, "match"), used columns
    by (sheet, "width")."""
    doc = load(path)
    out = {}
    for sheet in doc.workbook.sheets:
        right = [c for _r, c in sheet.cells] + [s.area.right for s in sheet.spills.values()]
        out[(sheet.name, "width")] = max(right, default=-1) + 1
        for (r, c), cell in list(sheet.cells.items()):
            if cell.raw.startswith("="):
                out[(sheet.name, cell_name(r, c))] = result(sheet, r, c)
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
        # no ISLOGICAL(): LibreOffice has no boolean type; Excel's '=' is strict anyway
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
    """TRUE when the other program's result in (r, c) equals Exqui's; spills cell by cell,
    plus the empty cells right of and below them."""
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
        self.same = self.wb.add_format({"bg_color": GREEN, "font_color": "#000000"})
        self.different = self.wb.add_format({"bg_color": RED, "font_color": "#000000"})
        self.matches: dict[str, tuple] = {}  # sheet name: (worksheet, [match cells])
        # sheet name: (worksheet, header row, [(cell, formula, result)])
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

    def ex(self, ws, cell: str) -> str:
        return self.exqui.get((ws.name, cell), "(run generate.py)")

    def match(self, ws, at: str, cell: str, expected=None):
        """In at: whether the other program's value in cell equals Exqui's (or expected)."""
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
        """Formula check in row (1-based): formula in D, match in C."""
        cell = f"D{row}"
        ws.write(f"A{row}", label, self.wrap)
        ws.write(f"B{row}", exqui if exqui is not None else self.ex(ws, cell), self.exq)
        self.match(ws, f"C{row}", cell)
        if dynamic:
            ws.write_dynamic_array_formula(cell, formula)
        else:
            ws.write_formula(cell, formula)
        self.type_in(ws, cell, formula)

    def write_typed(self):
        """Columns of formulas to type, right of the used area (known after the first pass)."""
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
            for cell, formula, result in sorted(entries, key=lambda e: rc(e[0].split(":", 1)[0])):
                top_left = cell.split(":", 1)[0]
                r = max(rc(top_left)[0], header_row)
                while r in used:
                    r += 1
                used.add(r)
                ws.write_string(r, col, cell)
                if formula.startswith("{"):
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


def name_header(book, ws, row: int):
    for c, text in enumerate(("Cell", "Exqui", "Excel: same?", "Formula", "Expected")):
        ws.write(row - 1, c, text, book.bold)


def name_row(book, ws, row: int, cell: str, formula: str, meaning: str):
    ws.write(f"A{row}", cell)
    ws.write(f"B{row}", book.ex(ws, cell), book.exq)
    book.match(ws, f"C{row}", cell)
    ws.write_string(f"D{row}", formula)
    ws.write(f"E{row}", meaning, book.wrap)


def names_file(book, exqui):
    ws = book.sheet(
        "Names",
        "Relative defined names",
        "Compare the values.",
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
    for name, (target, meaning) in NAMES.items():
        row += 1
        ws.write(f"A{row}", f"{name} = {target}: {meaning}")


# ------------------------------------------------------------------ arrays


def arrays_file(book, exqui):
    ws = book.wb.add_worksheet("Whole columns")
    ws.write("I1", "Whole column/row results", book.title)
    ws.write(
        "I2",
        "Data: A1:A6. Exqui spills only the used part, Excel the whole column (sizes: "
        "Intentional differences).",
    )
    for i, v in enumerate((3, 1, 3, 2, 5, 1)):
        ws.write_number(i, 0, v)
    for cell, formula in (("C1", "=A:A"), ("E1", "=_xlfn.UNIQUE(A:A)")):
        ws.write_dynamic_array_formula(cell, formula)
        book.type_in(ws, cell, formula)
    ws.set_column("I:I", 40)
    ws.set_column("J:K", 28)
    checks = (
        ("ROWS(E1#)", "=ROWS(_xlfn.ANCHORARRAY(E1))"),
        ("COUNTIF(E1#,0)", "=COUNTIF(_xlfn.ANCHORARRAY(E1),0)"),
        ("INDEX(E1#, ROWS(E1#))", "=INDEX(_xlfn.ANCHORARRAY(E1),ROWS(_xlfn.ANCHORARRAY(E1)))"),
        ("SUM(C1#)", "=SUM(_xlfn.ANCHORARRAY(C1))"),
    )
    for c, text in zip("IJKL", ("Check", "Exqui", "Excel: same?", "Formula"), strict=True):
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

    ws = book.sheet(
        "Lifting",
        "Which functions are lifted over arrays (one result per element)?",
        "D spills to the right. Data: H20:H24 = 1..5, I20:I24 = a..e.",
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

    ws = book.sheet(
        "Legacy",
        "Formulas from older Excel: where Excel 365 shows '@'",
        "Written as pre-365 formulas. Data: H4:H8 = 1..5.",
    )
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
        book.check(ws, 4 + i, f"legacy formula {i + 1}", formula, dynamic=False)


# ------------------------------------------------------------------ functions


def functions_file(book, exqui):
    ws = book.sheet(
        "Edge cases",
        "Function edge cases",
        "Data: H4:H6 = 1,2,3; H7 empty; H8 = #N/A.",
    )
    for i in range(3):
        ws.write_number(3 + i, 7, i + 1)
    ws.write_formula("H8", "=NA()")
    cases = (
        ("SWITCH skips an error case", '=_xlfn.SWITCH(2,NA(),"a",2,"b")'),
        ("SWITCH with error value to match", '=_xlfn.SWITCH(NA(),1,"a","none")'),
        ("SWITCH error case before match", '=_xlfn.SWITCH(2,1/0,"a",2,"b","none")'),
        ("SWITCH error case from a cell (H8)", '=_xlfn.SWITCH(2,$H$8,"a",2,"b")'),
        ("SWITCH 0 against an empty case (H7)", '=_xlfn.SWITCH(0,$H$7,"a","none")'),
        ("SWITCH \"\" against an empty case (H7)", '=_xlfn.SWITCH("",$H$7,"a","none")'),
        ("SWITCH FALSE against an empty case (H7)", '=_xlfn.SWITCH(FALSE,$H$7,"a","none")'),
        ("SWITCH empty value (H7) against 0", '=_xlfn.SWITCH($H$7,0,"a","none")'),
        ("SWITCH empty value (H7) against \"\"", '=_xlfn.SWITCH($H$7,"","a","none")'),
        ("SWITCH empty value (H7) against an empty case (H7)", '=_xlfn.SWITCH($H$7,$H$7,"a","none")'),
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
        ("FLOOR with significance 0", "=FLOOR(7,0)"),
        ("FLOOR of 0 with significance 0", "=FLOOR(0,0)"),
        ("FLOOR of a negative number with significance 0", "=FLOOR(-7,0)"),
        ("CEILING with significance 0", "=CEILING(7,0)"),
        ("CEILING of 0 with significance 0", "=CEILING(0,0)"),
        ("CEILING of a negative number with significance 0", "=CEILING(-7,0)"),
        ("FLOOR.MATH with significance 0", "=FLOOR.MATH(7,0)"),
        ("CEILING.MATH with significance 0", "=CEILING.MATH(7,0)"),
        ("MAP with arrays of different shape (spills down)", "=_xlfn.MAP($H$4:$H$6,{10,20},_xlfn.LAMBDA(_xlpm.a,_xlpm.b,_xlpm.a+_xlpm.b))"),
    )  # fmt: skip
    for i, (label, formula) in enumerate(cases):
        book.check(ws, 4 + i, label, formula)


def functions_invalid_file(book, exqui):
    """Excel may refuse these formulas or repair the file."""
    ws = book.sheet(
        "Invalid shapes",
        "Argument shapes Excel may refuse",
        "B: Exqui's result from the file. Note what Excel's repair removes, what D shows "
        "and whether Excel refuses retyping the formula. Data: H4:H6 = 1,2,3, I4:I5 = 1,2.",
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
        ("SUMIF on an expression, not a range", '=SUMIF($H$4:$H$6*1,">1")'),
        ("COUNTBLANK on an expression", '=COUNTBLANK($H$4:$H$6&"")'),
        ("COLUMN of an array constant", "=COLUMN({1,2})"),
        ("ROWS of an expression", "=ROWS($H$4:$H$6+0)"),
        ("ABS with too many arguments", "=ABS(1,2)"),
        ("ROUND with too many arguments", "=ROUND(1,2,3)"),
        ("LEFT without arguments", "=LEFT()"),
        ("DATE with too few arguments", "=DATE(2024,1)"),
    )
    for i, (label, formula) in enumerate(cases):
        book.check(ws, 4 + i, label, formula, dynamic=False)


# ------------------------------------------------------------------ trim references


TRIMS = (
    # (label, formula in file form, as typed)
    ("trailing blanks dropped", "=ROWS(_xlfn._TRO_TRAILING(A20:A30))", "=ROWS(A20:.A30)"),
    ("sum of the trimmed range", "=SUM(_xlfn._TRO_TRAILING(A20:A30))", "=SUM(A20:.A30)"),
    ("leading blanks dropped", "=ROWS(_xlfn._TRO_LEADING(C20:C30))", "=ROWS(C20.:C30)"),
    ("both ends dropped", "=ROWS(_xlfn._TRO_ALL(C20:C30))", "=ROWS(C20.:.C30)"),
    ("an empty range", "=ROWS(_xlfn._TRO_ALL(B20:B30))", "=ROWS(B20.:.B30)"),
    ("sum of an empty range", "=SUM(_xlfn._TRO_ALL(B20:B30))", "=SUM(B20.:.B30)"),
    ("TRIMRANGE of an empty range", "=ROWS(_xlfn.TRIMRANGE(B20:B30))", "=ROWS(TRIMRANGE(B20:B30))"),
    ("sum of TRIMRANGE of an empty range", "=SUM(_xlfn.TRIMRANGE(B20:B30))", "=SUM(TRIMRANGE(B20:B30))"),
    ("3D, some sheets empty", "=SUM(_xlfn._TRO_TRAILING(Trim1:Trim4!A1:A9))", "=SUM(Trim1:Trim4!A1:.A9)"),
    ("3D, some sheets empty", "=COUNT(_xlfn._TRO_TRAILING(Trim1:Trim4!A1:A9))", "=COUNT(Trim1:Trim4!A1:.A9)"),
    ("3D, all sheets empty", "=SUM(_xlfn._TRO_TRAILING(Trim2:Trim3!A1:A9))", "=SUM(Trim2:Trim3!A1:.A9)"),
    ("3D, all sheets empty, untrimmed", "=SUM(Trim2:Trim3!A1:A9)", "=SUM(Trim2:Trim3!A1:A9)"),
)  # fmt: skip


def trims_file(book, exqui):
    ws = book.sheet(
        "Trim refs",
        "Trim references (A1:.A9)",
        'Data: A20:A23 = 1..4, A24 = "" (a formula), B20:B30 empty, C25:C27 = 1..3; '
        "Trim1!A1:A2 = 1, 2, Trim4!A3 = 5, Trim2 and Trim3 empty.",
    )
    for i in range(4):
        ws.write_number(19 + i, 0, i + 1)
    ws.write_formula("A24", '=""')
    for i in range(3):
        ws.write_number(24 + i, 2, i + 1)
    for i, (label, formula, typed) in enumerate(TRIMS):
        book.check(ws, 4 + i, f"{label}: {typed}", formula, dynamic=False)
    sheets = [book.wb.add_worksheet(f"Trim{i}") for i in range(1, 5)]
    sheets[0].write_column("A1", [1, 2])
    sheets[3].write_number("A3", 5)


# ------------------------------------------------------------------ all functions


# Every function at least once, results one value or one row. Parameters need _xlpm.;
# XlsxWriter adds the other prefixes.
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


INTENTIONAL_SHEET = "Intentional differences"  # skipped by compare.py and check_matches
INTENTIONAL = (
    ("whole column spill: ROWS", "=ROWS(_xlfn.ANCHORARRAY('Whole columns'!C1))"),
    ("whole column spill: AVERAGE", "=AVERAGE(_xlfn.ANCHORARRAY('Whole columns'!C1))"),
    ("whole column spill: COUNT", "=COUNT(_xlfn.ANCHORARRAY('Whole columns'!C1))"),
    ("POWER(0,0): 1 in Exqui, #NUM! in Excel", "=POWER(0,0)"),
)


def intentional_file(book, exqui):
    ws = book.sheet(
        INTENTIONAL_SHEET,
        "Exqui differs from Excel on purpose",
        "Red is expected here; compare.py skips this sheet.",
    )
    for i, (label, formula) in enumerate(INTENTIONAL):
        book.check(ws, 4 + i, label, formula, dynamic=False)


def all_functions_file(book, exqui):
    ws = book.sheet(
        "All functions",
        "Every function Exqui knows",
        "TEXT rows with separators or date codes assume an English locale. Data: P4:P8 "
        "numbers, Q4:Q8 text, R4:R8 numbers, S4:S8 mixed (S7 empty).",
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
    from exqui.core.evaluation.functions import FUNCTIONS

    tested = {name.split(" ", 1)[0] for name, _f in ALL_FUNCTIONS}
    missing = sorted(str(name) for name in FUNCTIONS if str(name) not in tested)
    assert not missing, f"functions without a check in ALL_FUNCTIONS: {', '.join(missing)}"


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
        "Sheet order: First, Chart1 (chart sheet), Last. First!A1 = 1, Last!A1 = 100.",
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
    first.write_number("A1", 1)  # replaces the header "Month" on purpose


def chart_sheet_ref_file(book, exqui):
    """Excel may repair a file whose formulas name a chart sheet."""
    ws = book.sheet(
        "Chart refs",
        "References to cells of a chart sheet",
        "Chart1 is a chart sheet. B: Exqui's result from the file. Note what Excel's "
        "repair removes and what D4:D7 show.",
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
        "Save as compat-excel.xlsx in Excel, open that in Exqui, compare the charts here "
        "and on Area chart and the import report.",
    )

    combo = wb.add_chart({"type": "column"})
    combo.add_series(series("Charts", 1))
    combo.add_series(series("Charts", 3))
    line = wb.add_chart({"type": "line"})
    line.add_series(series("Charts", 2, y2_axis=True, marker={"type": "circle"}))
    line.set_y2_axis({"min": 0, "max": 0.3, "num_format": "0%", "name": "Margin"})
    combo.combine(line)
    combo.set_title({"name": "Combined, secondary axis"})
    ws.insert_chart("F3", combo)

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
        "Note how LibreOffice's formula bar shows the functions.",
    )
    for i, formula in enumerate(ODS_FUNCTIONS):
        book.check(ws, 4 + i, formula, formula, dynamic=False)

    ws = book.sheet(
        "Unparsable",
        "Formulas Exqui cannot parse, written as msoxl:=…",
        "Does LibreOffice calculate D (msoxl: formulas)? Hand-written ones for comparison: "
        "sheet msoxl. Data: A20:B23 = 1..8.",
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
        "Compare how LibreOffice shows D4:D7.",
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
    ws.freeze_panes(2, 1)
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
    names_file,
    arrays_file,
    functions_file,
    trims_file,
    all_functions_file,
    intentional_file,
    chart_sheet_file,
    charts_file,
)

# apart, so Excel opens compat.xlsx without repair
INVALID_SECTIONS = (functions_invalid_file, chart_sheet_ref_file)


def xlsx_file(path, exqui):
    book = Book(path, exqui)
    for section in XLSX_SECTIONS:
        section(book, exqui)
    book.close()


def invalid_file(path, exqui):
    book = Book(path, exqui)
    for section in INVALID_SECTIONS:
        section(book, exqui)
    book.close()


def check_matches(path: pathlib.Path) -> list[str]:
    """Match cells not TRUE in Exqui itself, except error rows (no ERROR.TYPE in Exqui)
    and intentional differences."""
    if path.suffix == ".ods":
        from exqui.core.fileio.ods import reader as ods_reader

        wb = ods_reader.load_data(path.read_bytes())[0]
    else:
        wb = xlsx_io.load(str(path))[0]
    Document(wb)
    bad = []
    for sheet in wb.sheets:
        if sheet.name == INTENTIONAL_SHEET:
            continue
        for (r, c), cell in sorted(sheet.cells.items()):
            if cell.raw.startswith("=IFERROR(") and "ERROR.TYPE" not in cell.raw:
                if sheet.value(r, c) is not True and cell.raw.endswith(",FALSE)"):
                    bad.append(f"{path.name} {sheet.name}!{cell_name(r, c)}")
    return bad


def generate() -> list[pathlib.Path]:
    check_function_coverage()
    xlsx, invalid, ods = HERE / "compat.xlsx", HERE / "compat-invalid.xlsx", HERE / "compat.ods"
    two_pass(xlsx_file, xlsx)
    two_pass(invalid_file, invalid)
    ods_file(ods)
    for problem in check_matches(xlsx) + check_matches(invalid) + check_matches(ods):
        print("Exqui does not match itself:", problem, file=sys.stderr)
    return [xlsx, invalid, ods]


if __name__ == "__main__":
    for written in generate():
        print("wrote", written.relative_to(HERE.parent.parent))
