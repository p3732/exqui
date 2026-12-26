# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Generate the example workbooks and CSV files in this directory.

    python3 test/examples/generate.py            # all
    python3 test/examples/generate.py --missing  # only missing ones

Test runs call generate(missing_only=True) first, so a fresh checkout needs no manual step.

The files exercise the xlsx importer (test/core/fileio/test_examples.py). Written with
openpyxl, except formulas.xlsx (only XlsxWriter stores calculated results, which Exqui shows
for formulas it cannot calculate) and pictures.xlsx (openpyxl needs Pillow for images). CSV
files are written byte for byte (encodings, delimiters, line endings as other programs write
them). All content is made up; pictures are drawn here.
"""

import contextlib
import datetime as dt
import io
import math
import pathlib
import struct
import sys
import zlib

import openpyxl
import xlsxwriter
from openpyxl.comments import Comment
from openpyxl.formatting.rule import (
    CellIsRule,
    ColorScaleRule,
    DataBarRule,
    FormulaRule,
    IconSetRule,
    Rule,
)
from openpyxl.packaging.relationship import Relationship
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.workbook.external_link.external import (
    ExternalBook,
    ExternalCell,
    ExternalLink,
    ExternalRow,
    ExternalSheetData,
    ExternalSheetDataSet,
    ExternalSheetNames,
)
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.hyperlink import Hyperlink

HERE = pathlib.Path(__file__).resolve().parent
CREATED = dt.datetime(2026, 1, 1)  # fixed document property

BOLD = Font(bold=True)
HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
THIN = Side(style="thin")
RED_FILL = PatternFill("solid", bgColor="FFC7CE")
RED_TEXT = Font(color="9C0006")


def new_book():
    book = openpyxl.Workbook()
    book.properties.creator = "Exqui examples"
    book.properties.created = book.properties.modified = CREATED
    return book


def header(ws, row, *titles):
    for col, title in enumerate(titles, 1):
        cell = ws.cell(row, col, title)
        cell.font, cell.fill = BOLD, HEADER_FILL
        cell.border = Border(bottom=THIN)


# ------------------------------------------------------------------ basics


def basics():
    book = new_book()
    ws = book.active
    ws.title = "Values"
    header(ws, 1, "Kind", "Value", "Format")
    rows = [
        ("Integer", 42, "General"),
        ("Decimal", 3.14159, "0.00"),
        ("Thousands", 1234567.891, "#,##0.00"),
        ("Percent", 0.075, "0.0%"),
        ("Scientific", 0.000123, "0.00E+00"),
        ("Currency", -1234.5, "#,##0.00 [$€-407];[Red]-#,##0.00 [$€-407]"),
        ("Date", dt.date(2026, 3, 14), "yyyy-mm-dd"),
        ("Date & time", dt.datetime(2026, 3, 14, 15, 9, 26), "dd.mm.yyyy hh:mm"),
        ("Time", dt.time(8, 30), "h:mm"),
        ("Elapsed", 1.75, "[h]:mm"),
        ("Text", "Hello, Exqui", "@"),
        ("Boolean", True, "General"),
        ("Error", "#N/A", "General"),
        ("Fill", 12.5, "* #,##0.00"),
    ]
    for r, (kind, value, fmt) in enumerate(rows, 2):
        ws.cell(r, 1, kind)
        cell = ws.cell(r, 2, value)
        cell.number_format = fmt
        ws.cell(r, 3, fmt)
    ws["B14"] = "=NA()"  # error value from a formula
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 40
    ws.freeze_panes = "B2"

    st = book.create_sheet("Styles")
    st["A1"] = "Bold"
    st["A1"].font = Font(bold=True)
    st["A2"] = "Italic, underlined, struck"
    st["A2"].font = Font(italic=True, underline="single", strike=True)
    st["A3"] = "Serif 14 pt, blue"
    st["A3"].font = Font(name="DejaVu Serif", size=14, color="1C71D8")
    st["A4"] = "Yellow fill"
    st["A4"].fill = PatternFill("solid", fgColor="F6D32D")
    st["A5"] = "Theme color"
    st["A5"].fill = PatternFill("solid", fgColor=openpyxl.styles.colors.Color(theme=4, tint=0.6))
    st["B1"] = "right"
    st["B1"].alignment = Alignment(horizontal="right")
    st["B2"] = "centered"
    st["B2"].alignment = Alignment(horizontal="center", vertical="center")
    st["B3"] = "Long text that wraps inside its cell"
    st["B3"].alignment = Alignment(wrap_text=True, vertical="top")
    st.row_dimensions[3].height = 45
    st.column_dimensions["A"].width = 26
    st.column_dimensions["B"].width = 18
    # borders: thin box, thick bottom, dashed and double lines
    for row in st["D2:F4"]:
        for cell in row:
            cell.border = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    st["D6"].border = Border(bottom=Side(style="thick"))
    st["E6"].border = Border(bottom=Side(style="dashed", color="C01C28"))
    st["F6"].border = Border(bottom=Side(style="double"))
    # merged cells
    st["D8"] = "Merged D8:F9"
    st["D8"].alignment = Alignment(horizontal="center", vertical="center")
    st.merge_cells("D8:F9")

    spills(book.create_sheet("Spills"))

    hidden = book.create_sheet("Hidden lines")
    for r in range(1, 6):
        for c in range(1, 6):
            hidden.cell(r, c, r * 10 + c)
    hidden.row_dimensions[3].hidden = True
    hidden.column_dimensions["C"].hidden = True
    secret = book.create_sheet("Secret")
    secret["A1"] = "This sheet is hidden"
    secret.sheet_state = "hidden"

    book.defined_names["Answer"] = DefinedName("Answer", attr_text="Values!$B$2")
    book.defined_names["Numbers"] = DefinedName("Numbers", attr_text="'Hidden lines'!$A$1:$E$5")
    ws["E1"] = "=Answer*2"
    ws["E2"] = "=SUM(Numbers)"
    # links: a web address with a tooltip and a place in the workbook
    link_font = Font(color="0563C1", underline="single")
    ws["E4"] = "GNOME"
    ws["E4"].hyperlink = Hyperlink(ref="E4", target="https://www.gnome.org", tooltip="Home page")
    ws["E5"] = "Go to the styles"
    ws["E5"].hyperlink = Hyperlink(ref="E5", location="Styles!D8")
    ws["E4"].font = ws["E5"].font = link_font
    book.save(HERE / "basics.xlsx")


def spills(ws):
    """Dynamic arrays. openpyxl stores them as array formulas over the result area, which Exqui
    reads as dynamic arrays; A1# is ANCHORARRAY(A1) in files."""
    header(ws, 1, "SEQUENCE", "Squares", "", "Fruit", "UNIQUE", "SORT", "", "TRANSPOSE")
    for r, fruit in enumerate(["Pear", "Apple", "Plum", "Apple", "Cherry", "Pear"], 2):
        ws.cell(r, 4, fruit)

    def spill(ref, formula):
        ws[ref.split(":", 1)[0]] = ArrayFormula(ref, formula)

    spill("A2:A6", "=_xlfn.SEQUENCE(5)")
    spill("B2:B6", "=_xlfn.ANCHORARRAY(A2)^2")  # A2#^2
    spill("E2:E5", "=_xlfn.UNIQUE(D2:D7)")
    spill("F2:F7", "=_xlfn._xlws.SORT(D2:D7)")
    spill("H2:J2", "=TRANSPOSE(D2:D4)")
    ws["H4"] = "Grid"
    ws["H4"].font = BOLD
    spill("H5:J7", "=_xlfn.SEQUENCE(3,3)")
    ws["H9"] = "Sum of the grid"
    ws["J9"] = "=SUM(_xlfn.ANCHORARRAY(H5))"  # =SUM(H5#)
    ws.column_dimensions["D"].width = ws.column_dimensions["E"].width = 12
    ws.column_dimensions["F"].width = ws.column_dimensions["H"].width = 12


# ---------------------------------------------------------------- formulas


def formulas():
    """XlsxWriter: stored results (Excel would recalculate)."""
    path = HERE / "formulas.xlsx"
    book = xlsxwriter.Workbook(str(path), {"use_future_functions": True})
    book.set_properties({"author": "Exqui examples", "created": CREATED})
    bold = book.add_format({"bold": True})
    book.add_worksheet("Jan")
    for name in ("Feb", "Mar"):
        book.add_worksheet(name)
    for i, sheet in enumerate(book.worksheets()):
        sheet.write_row(0, 0, ["Item", "Amount"], bold)
        for r, (item, amount) in enumerate([("Rent", 900), ("Food", 250 + 10 * i)], 1):
            sheet.write_row(r, 0, [item, amount])
    ws = book.add_worksheet("Formulas")
    ws.set_column(0, 0, 34)
    ws.set_column(1, 1, 22)
    ws.write_row(0, 0, ["What", "Formula", "Result"], bold)
    # optional 4th param: dynamic array formula
    rows = [
        ("Sum across sheets (3D)", "=SUM(Jan:Mar!B2:B3)", 3480),
        ("Array constant", "=SUM({1,2;3,4})", 10),
        ("Array arithmetic", '=SUMPRODUCT((Jan!A2:A3="Food")*Jan!B2:B3)', 250),
        ("IF inside SUM", "=SUM(IF(Jan!B2:B3>300,Jan!B2:B3))", 900, True),
        ("XLOOKUP (_xlfn.)", '=XLOOKUP("Food",Jan!A2:A3,Jan!B2:B3)', 250),
        ("IFS", '=IFS(Jan!B2>1000,"high",Jan!B2>500,"mid",TRUE,"low")', "mid"),
        ("TEXTJOIN", '=TEXTJOIN(", ",TRUE,Jan!A2:A3)', "Rent, Food"),
        ("LET (_xlpm. names)", "=LET(x,Jan!B2,y,Jan!B3,x+y)", 1150),
        ("Union", "=SUM((Jan!B2,Jan!B3))", 1150),
        ("Intersection", "=Jan!A2:B3 Jan!B2:B3", "#VALUE!"),
        ("EOMONTH", "=EOMONTH(DATE(2026,2,10),0)", 46081),
        # not calculable by Exqui: stored result shown
        ("Unsupported: FILTER (spills)", "=FILTER(Jan!B2:B3,Jan!B2:B3>300)", 900),
        ("STDEV.P", "=STDEV.P(Jan!B2:B3)", 325),
        # y = 900, 250 at x = 1, 2: the line gives -400 at x = 3
        ("Unsupported: FORECAST.LINEAR", "=FORECAST.LINEAR(3,Jan!B2:B3,{1;2})", -400),
    ]
    for r, (what, formula, result, *dynamic) in enumerate(rows, 1):
        ws.write_string(r, 0, what)
        ws.write_string(r, 1, formula)
        if dynamic:
            ws.write_dynamic_array_formula(r, 2, r, 2, formula, None, result)
        else:
            ws.write_formula(r, 2, formula, None, result)
    # Excel table: calculated column, totals row, structured references
    ts = book.add_worksheet("Table")
    ts.add_table(
        "A1:D5",
        {
            "name": "Sales",
            "total_row": True,
            "data": [["Apple", 1.5, 4], ["Pear", 2, 3], ["Plum", 0.5, 10]],
            "columns": [
                {"header": "Item", "total_string": "Total"},
                {"header": "Price"},
                {"header": "Qty", "total_function": "sum"},
                {"header": "Amount", "formula": "=[@Price]*[@Qty]", "total_function": "sum"},
            ],
        },
    )
    ts.write_formula("F1", "=SUM(Sales[Amount])", None, 17)
    ts.write_formula("F2", "=Sales[[#Totals],[Qty]]", None, 17)
    # same relative formula in a block (Excel would share it)
    ws.write_string(15, 0, "Relative copies", bold)
    for r in range(16, 20):
        ws.write_number(r, 0, r - 15)
        ws.write_formula(r, 1, f"=A{r + 1}*10", None, (r - 15) * 10)
    book.close()


# ------------------------------------------------------ conditional formats


def conditional():
    book = new_book()
    ws = book.active
    ws.title = "Scores"
    header(ws, 1, "Name", "Score", "Change", "Status")
    rows = [
        ("Ada", 91, 0.12, "done"),
        ("Brian", 47, -0.08, "open"),
        ("Chen", 73, 0.03, "done"),
        ("Dana", 58, -0.21, "late"),
        ("Emil", 99, 0.30, "open"),
        ("Fatma", 64, 0.0, "late"),
    ]
    for r, row in enumerate(rows, 2):
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
        ws.cell(r, 3).number_format = "0%"
    cf = ws.conditional_formatting
    cf.add("B2:B7", CellIsRule(operator="lessThan", formula=["50"], fill=RED_FILL, font=RED_TEXT))
    cf.add("B2:B7", CellIsRule(operator="between", formula=["90", "100"], font=Font(bold=True)))
    cf.add(
        "C2:C7",
        ColorScaleRule("min", None, "F8696B", "percentile", 50, "FFEB84", "max", None, "63BE7B"),
    )
    late = Rule(
        type="containsText",
        operator="containsText",
        text="late",
        dxf=DifferentialStyle(fill=PatternFill(bgColor="FFEB9C")),
    )
    late.formula = ['NOT(ISERROR(SEARCH("late",D2)))']
    cf.add("D2:D7", late)
    cf.add("A2:A7", FormulaRule(formula=["$B2>=$B$9"], font=Font(italic=True, color="1C71D8")))
    ws["A9"], ws["B9"] = "Highlight from", 70
    # unsupported by Exqui: reported on import
    cf.add("F2:F7", DataBarRule(start_type="min", end_type="max", color="638EC6"))
    cf.add("G2:G7", IconSetRule("3Arrows", "percent", [0, 33, 67]))
    for r in range(2, 8):
        ws.cell(r, 6, ws.cell(r, 2).value)
        ws.cell(r, 7, ws.cell(r, 2).value)
    ws["F1"], ws["G1"] = "Data bar", "Icon set"
    book.save(HERE / "conditional.xlsx")


# --------------------------------------------------------- data validation


def validation():
    book = new_book()
    ws = book.active
    ws.title = "Order"
    lists = book.create_sheet("Lists")
    for r, color in enumerate(["Red", "Green", "Blue", "Black"], 1):
        lists.cell(r, 1, color)
    book.defined_names["Colors"] = DefinedName("Colors", attr_text="Lists!$A$1:$A$4")
    header(ws, 1, "Field", "Input", "Rule")
    fields = [
        ("Quantity", "whole between 1 and 99, stop", 5),
        ("Discount", "decimal between 0 and 0.3, warning", 0.1),
        ("Size", 'list "S,M,L,XL" with drop-down', "M"),
        ("Color", "list from the name Colors", "Green"),
        ("Delivery", "date on or after 2026-01-01, information", dt.date(2026, 5, 1)),
        ("Pickup time", "time between 08:00 and 18:00", dt.time(9, 30)),
        ("Code", "text length exactly 5", "AB123"),
        ("Even number", "custom =ISEVEN(B9)", 4),
        ("Comment", "any value with an input message", ""),
    ]
    for r, (field, rule, value) in enumerate(fields, 2):
        ws.cell(r, 1, field)
        ws.cell(r, 2, value)
        ws.cell(r, 3, rule)
    ws["B6"].number_format = "yyyy-mm-dd"
    ws["B7"].number_format = "h:mm"
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 44

    def add(cells, **kwargs):
        dv = DataValidation(allow_blank=True, showErrorMessage=True, **kwargs)
        dv.add(cells)
        ws.add_data_validation(dv)
        return dv

    add(
        "B2",
        type="whole",
        operator="between",
        formula1="1",
        formula2="99",
        errorTitle="Quantity",
        error="Enter a whole number from 1 to 99.",
    )
    add(
        "B3",
        type="decimal",
        operator="between",
        formula1="0",
        formula2="0.3",
        errorStyle="warning",
        error="Discounts above 30 % need approval.",
    )
    dv = add("B4", type="list", formula1='"S,M,L,XL"')
    dv.promptTitle, dv.prompt, dv.showInputMessage = "Size", "Choose a size", True
    add("B5", type="list", formula1="Colors")
    add(
        "B6", type="date", operator="greaterThanOrEqual", formula1="46023", errorStyle="information"
    )
    add("B7", type="time", operator="between", formula1="0.333333333333333", formula2="0.75")
    add("B8", type="textLength", operator="equal", formula1="5")
    add("B9", type="custom", formula1="ISEVEN(B9)")
    dv = add("B10", type=None)
    dv.promptTitle, dv.prompt, dv.showInputMessage = "Comment", "Anything you like", True
    book.save(HERE / "validation.xlsx")


# ------------------------------------------------------------------ notes


def notes():
    book = new_book()
    ws = book.active
    ws.title = "Notes"
    header(ws, 1, "Task", "Owner", "Due")
    tasks = [
        ("Check invoices", "Team A", dt.date(2026, 2, 1)),
        ("Order paper", "Team B", dt.date(2026, 2, 3)),
        ("Plan outing", "Team A", dt.date(2026, 3, 15)),
    ]
    for r, row in enumerate(tasks, 2):
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
        ws.cell(r, 3).number_format = "yyyy-mm-dd"
    ws["A2"].comment = Comment("Reviewer:\nOnly the January invoices.", "Reviewer")
    ws["C3"].comment = Comment("Moved twice already", "Planner")
    ws["E5"].comment = Comment("A note on an empty cell", "")
    # Excel's threaded-comment fallback for older readers
    ws["B4"].comment = Comment(
        "[Threaded comment]\n\nYour version of Excel allows you to read this threaded "
        "comment; however, any edits to it will get removed if the file is opened in a "
        "newer version of Excel.\n\nComment:\n    Who else is coming?",
        "tc={00000000-0000-0000-0000-000000000001}",
    )
    ws.column_dimensions["A"].width = 18
    book.save(HERE / "notes.xlsx")


# ----------------------------------------------------------------- budget


def budget():
    """Household budget combining the features above."""
    book = new_book()
    ws = book.active
    ws.title = "Budget 2026"
    ws["A1"] = "Household budget 2026"
    ws["A1"].font = Font(bold=True, size=16)
    ws.merge_cells("A1:F1")
    header(ws, 3, "Category", "Type", "Jan", "Feb", "Mar", "Q1")
    items = [
        ("Salary", "Income", 3200, 3200, 3350),
        ("Rent", "Fixed", -1100, -1100, -1100),
        ("Energy", "Fixed", -95, -95, -110),
        ("Groceries", "Variable", -420, -385, -460),
        ("Transport", "Variable", -80, -120, -65),
        ("Leisure", "Variable", -150, -90, -210),
    ]
    for r, (cat, kind, *months) in enumerate(items, 4):
        ws.cell(r, 1, cat)
        ws.cell(r, 2, kind)
        for c, v in enumerate(months, 3):
            ws.cell(r, c, v).number_format = '#,##0 "€";[Red]-#,##0 "€"'
        ws.cell(r, 6, f"=SUM(C{r}:E{r})").number_format = '#,##0 "€";[Red]-#,##0 "€"'
    last = 3 + len(items)
    total = last + 1
    ws.cell(total, 1, "Balance").font = BOLD
    for c in "CDEF":
        cell = ws[f"{c}{total}"]
        cell.value = f"=SUM({c}4:{c}{last})"
        cell.font = BOLD
        cell.number_format = '#,##0 "€";[Red]-#,##0 "€"'
        cell.border = Border(top=THIN, bottom=Side(style="double"))
    ws.cell(total + 2, 1, "Savings rate")
    ws.cell(total + 2, 6, f"=F{total}/F4").number_format = "0.0%"
    ws.cell(total + 3, 1, "Biggest variable cost")
    ws.cell(total + 3, 6, f"=INDEX(A4:A{last},MATCH(MIN(F4:F{last}),F4:F{last},0))")
    ws.cell(total + 4, 1, "Variable costs Q1")
    ws.cell(total + 4, 6, f'=SUMIF(B4:B{last},"Variable",F4:F{last})').number_format = '#,##0 "€"'
    dv = DataValidation(type="list", formula1='"Income,Fixed,Variable"', allow_blank=True)
    dv.add(f"B4:B{last}")
    ws.add_data_validation(dv)
    ws.conditional_formatting.add(
        f"C{total}:F{total}",
        CellIsRule(operator="lessThan", formula=["0"], fill=RED_FILL, font=RED_TEXT),
    )
    ws["A7"].comment = Comment("Includes the new contract from February", "Household")
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 11
    for c in "CDEF":
        ws.column_dimensions[c].width = 11
    ws.freeze_panes = "C4"
    book.defined_names["Income"] = DefinedName("Income", attr_text="'Budget 2026'!$C$4:$E$4")
    book.save(HERE / "budget.xlsx")


# ----------------------------------------------------------- network link


def network_link():
    """Link to a workbook on a server: on Windows, updating links asks before connecting."""
    book = new_book()
    ws = book.active
    ws.title = "Order"
    header(ws, 1, "Item", "Price")
    ws.append(["Coffee", "=[1]Prices!B2"])
    row = ExternalRow(r=2, cell=[ExternalCell(r="B2", v="4.5")])
    link = ExternalLink(
        externalBook=ExternalBook(
            sheetNames=ExternalSheetNames(sheetName=["Prices"]),
            sheetDataSet=ExternalSheetDataSet(sheetData=[ExternalSheetData(sheetId=0, row=[row])]),
        )
    )
    link.file_link = Relationship(
        type="externalLinkPath",
        Target=r"file:///\\fileserver.example\share\Prices.xlsx",
        TargetMode="External",
    )
    book._external_links.append(link)
    book.save(HERE / "network-link.xlsx")


# ------------------------------------------------------------ pivot tables

PIVOT_REGIONS = ("North", "South", "East", "West")
PIVOT_PRODUCTS = (("Coffee", 4.5), ("Tea", 3.2), ("Cocoa", 3.9))
PIVOT_QUARTERS = ("Q1", "Q2", "Q3", "Q4")


def pivot_rows() -> list[tuple]:
    """Every quarter, region and product once."""
    rows = []
    for qi, quarter in enumerate(PIVOT_QUARTERS):
        for ri, region in enumerate(PIVOT_REGIONS):
            for pi, (product, price) in enumerate(PIVOT_PRODUCTS):
                units = 40 + (ri * 17 + pi * 23 + qi * 11) % 60
                rows.append((region, product, quarter, units, round(units * price, 2)))
    return rows


def pivots():
    """Sales data and two pivot tables on a report sheet. openpyxl writes only definitions
    (no output cells, Excel refreshes on load); Exqui recomputes them on import."""
    from openpyxl.pivot.cache import (
        CacheDefinition,
        CacheField,
        CacheSource,
        SharedItems,
        WorksheetSource,
    )
    from openpyxl.pivot.fields import Text
    from openpyxl.pivot.table import (
        DataField,
        FieldItem,
        Location,
        PivotField,
        RowColField,
        TableDefinition,
    )

    book = new_book()
    ws = book.active
    ws.title = "Sales"
    fields = ("Region", "Product", "Quarter", "Units", "Sales")
    header(ws, 1, *fields)
    rows = pivot_rows()
    for row in rows:
        ws.append(row)
    for r in range(2, len(rows) + 2):
        ws.cell(r, 5).number_format = "#,##0.00"
    for c in "ABCDE":
        ws.column_dimensions[c].width = 11
    ws.freeze_panes = "A2"
    report = book.create_sheet("Report")
    report["A1"] = "Sales report"
    report["A1"].font = Font(bold=True, size=16)
    report.column_dimensions["A"].width = 14
    labels = {
        "Region": PIVOT_REGIONS,
        "Product": tuple(p for p, _price in PIVOT_PRODUCTS),
        "Quarter": PIVOT_QUARTERS,
    }

    def shared(name):
        items = labels.get(name)
        if items is None:
            return SharedItems(
                containsSemiMixedTypes=False, containsString=False, containsNumber=True
            )
        return SharedItems(_fields=[Text(v=v) for v in items])

    # one cache for both tables, as Excel does for the same source
    cache = CacheDefinition(
        refreshOnLoad=True,
        cacheSource=CacheSource(
            type="worksheet",
            worksheetSource=WorksheetSource(ref=f"A1:E{len(rows) + 1}", sheet="Sales"),
        ),
        cacheFields=[CacheField(name=n, sharedItems=shared(n)) for n in fields],
    )

    def pivot_field(name, axis=None, data=False, hidden=()):
        items = ()
        if axis is not None:
            items = [
                FieldItem(x=i, h=True if v in hidden else None) for i, v in enumerate(labels[name])
            ] + [FieldItem(t="default")]
        return PivotField(axis=axis, dataField=data or None, showAll=False, items=items)

    # Region down, product across, sum of sales
    by_region = TableDefinition(
        name="Sales by Region", cacheId=1, dataCaption="Values",
        location=Location(ref="A3:E9", firstHeaderRow=1, firstDataRow=2, firstDataCol=1),
        pivotFields=[pivot_field("Region", "axisRow"), pivot_field("Product", "axisCol"),
                     pivot_field("Quarter"), pivot_field("Units"),
                     pivot_field("Sales", data=True)],
        rowFields=[RowColField(x=0)], colFields=[RowColField(x=1)],
        dataFields=[DataField(name="Sum of Sales", fld=4, subtotal="sum")],
    )  # fmt: skip
    by_region.cache = cache
    report.add_pivot(by_region)
    # quarters down without Q4, three value fields (Excel's "Values" column field -2)
    by_quarter = TableDefinition(
        name="Units by Quarter", cacheId=1, dataCaption="Values", dataOnRows=False,
        location=Location(ref="A12:D16", firstHeaderRow=1, firstDataRow=1, firstDataCol=1),
        pivotFields=[pivot_field("Region"), pivot_field("Product"),
                     pivot_field("Quarter", "axisRow", hidden={"Q4"}),
                     pivot_field("Units", data=True), pivot_field("Sales", data=True)],
        rowFields=[RowColField(x=2)], colFields=[RowColField(x=-2)],
        dataFields=[
            DataField(name="Sum of Units", fld=3, subtotal="sum"),
            DataField(name="Average of Units", fld=3, subtotal="average"),
            DataField(name="Max of Sales", fld=4, subtotal="max"),
        ],
    )  # fmt: skip
    by_quarter.cache = cache
    report.add_pivot(by_quarter)
    book.save(HERE / "pivots.xlsx")


# ---------------------------------------------------------------- pictures


def png(width: int, height: int, pixel) -> bytes:
    """PNG drawn by pixel(x, y) -> (r, g, b), without image libraries."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width)) for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def logo_pixel(x: int, y: int) -> tuple[int, int, int]:
    """Blue tile, white sun, green hill (160×100)."""
    if (x - 112) ** 2 + (y - 30) ** 2 < 15**2:
        return 255, 255, 255
    if y > 70 + 12 * math.sin(x / 25):
        return 76, 154, 42
    return 53, 132, 228


def chart_pixel(x: int, y: int) -> tuple[int, int, int]:
    """Tiny column chart (120×80)."""
    for i, height in enumerate((30, 55, 42, 70)):
        left = 10 + i * 27
        if left <= x < left + 18 and y >= 78 - height:
            return 230, 97, 0
    return (220, 220, 220) if y in (78, 79) else (255, 255, 255)


def pictures():
    """XlsxWriter: the three anchor behaviors and alt text."""
    path = HERE / "pictures.xlsx"
    book = xlsxwriter.Workbook(str(path))
    book.set_properties({"author": "Exqui examples", "created": CREATED})
    bold = book.add_format({"bold": True})
    ws = book.add_worksheet("Pictures")
    ws.set_column(0, 0, 34)
    ws.write_row(0, 0, ["Picture", "Behavior when rows/columns change"], bold)
    logo = png(160, 100, logo_pixel)
    chart = png(120, 80, chart_pixel)
    entries = [
        # (row, text, image, behavior as XlsxWriter object_position, alt text)
        (2, "Move and size with cells", logo, 1, "Blue tile with a sun over a green hill"),
        (9, "Move, keep the size", chart, 2, "Four orange columns"),
        (15, "Fixed (neither)", logo, 3, ""),
    ]
    for row, text, image, position, alt in entries:
        ws.write_string(row, 0, text)
        # empty description: no alt text (XlsxWriter would use the file name)
        options = {
            "image_data": io.BytesIO(image),
            "object_position": position,
            "x_offset": 4,
            "description": alt,
        }
        ws.insert_image(row, 1, f"picture{row}.png", options)
    # next to data, scaled down
    data = book.add_worksheet("Products")
    data.write_row(0, 0, ["Product", "Price"], bold)
    for r, (item, price) in enumerate([("Sun lamp", 49.9), ("Hill chair", 120)], 1):
        data.write_row(r, 0, [item, price])
    data.insert_image(
        0,
        3,
        "logo.png",
        {
            "image_data": io.BytesIO(logo),
            "x_scale": 0.5,
            "y_scale": 0.5,
            "description": "Shop logo",
        },
    )
    book.close()


# ---------------------------------------------------------------- CSV files

CSV_FILES = {
    # UTF-8 without BOM, comma, CRLF (RFC 4180): non-ASCII text, quoting
    # (delimiter, quotes and a line break inside fields), ISO dates, a formula
    "utf8.csv": (
        "Name,City,Joined,Amount,Comment\r\n"
        'Zoë Ångström,Malmö,2026-01-15,1250.50,"Likes ""fika"", tea"\r\n'
        "José Núñez,São Paulo,2026-02-03,980,Café ☕ owner\r\n"
        'Łukasz Żółć,Kraków,2026-03-21,-42.75,"Two\r\nlines"\r\n'
        "Chen Wei 陈伟,北京,2026-04-30,007,Leading zeros kept as written\r\n"
        "Total,,,=SUM(D2:D5),\r\n"
    ).encode(),
    # UTF-8 with BOM, semicolon, decimal comma, dd.mm.yyyy: German Excel "CSV UTF-8"
    "utf8-bom-semicolon.csv": (
        "\ufeffArtikel;Menge;Preis;Datum\r\n"
        "Müsli;3;4,99;14.03.2026\r\n"
        "Käse (würzig);1;12,50;15.03.2026\r\n"
        "Größe XL;2;1.299,00;16.03.2026\r\n"
    ).encode("utf-8"),
    # Windows-1252, semicolon, CRLF: plain "CSV" of Excel on German Windows; invalid UTF-8
    # (ä, ß, € single bytes). Read with its encoding, saved back as UTF-8 with BOM
    "windows-1252.csv": (
        "Straße;Ort;Betrag;Notiz\r\n"
        "Hauptstraße 1;München;1.234,56 €;Grüße an Jürgen\r\n"
        "Rue de l'Église;Besançon;99,90 €;Café crème\r\n"
        "Åkervägen 3;Göteborg;12,00 €;„Anführungszeichen“\r\n"
    ).encode("cp1252"),
    # UTF-16 LE with BOM, tabs, CRLF: Excel's "Unicode Text" export
    "utf16.txt": (
        "\ufeffProdukt\tPreis\tAnmerkung\r\nТетрадь\t2,50\tкириллица\r\nノート\t3,10\t日本語\r\n"
    ).encode("utf-16-le"),
    # tab-separated, LF line endings, no final newline, ragged rows
    "tabs.tsv": (
        b'Key\tValue\tExtra\nalpha\t1\nbeta\t2.5\tnote with, comma\ngamma\t\t"quoted\ttab"'
    ),
}


def csv_files():
    for name, data in CSV_FILES.items():
        (HERE / name).write_bytes(data)


def outputs() -> dict:
    """{generator: names of files it writes}"""
    return {
        basics: ["basics.xlsx"],
        formulas: ["formulas.xlsx"],
        conditional: ["conditional.xlsx"],
        validation: ["validation.xlsx"],
        notes: ["notes.xlsx"],
        budget: ["budget.xlsx"],
        network_link: ["network-link.xlsx"],
        pivots: ["pivots.xlsx"],
        pictures: ["pictures.xlsx"],
        csv_files: list(CSV_FILES),
    }


@contextlib.contextmanager
def exclusive():
    """Only one process generates at a time."""
    if sys.platform == "win32":
        # No fcntl on Windows, but there only one test process runs
        yield
        return
    import fcntl

    with open(__file__) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released on close
        yield


def generate(missing_only: bool = False) -> list[str]:
    """Write the examples (missing_only: generators with a missing file); returns those run."""
    run = []
    with exclusive():
        for make, names in outputs().items():
            if missing_only and all((HERE / name).exists() for name in names):
                continue
            make()
            run.append(make.__name__)
    return run


if __name__ == "__main__":
    for name in generate(missing_only="--missing" in sys.argv[1:]):
        print("wrote", name)
