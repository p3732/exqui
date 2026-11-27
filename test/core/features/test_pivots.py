# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Pivot tables: computing, refreshing, following the sheet, output protection, file round trip."""

from exqui.core.base.address import Axis, Range
from exqui.core.editing import book_ops, guards
from exqui.core.editing.commands import AddSheet, InsertLines, SetCells, SetPivots
from exqui.core.features import pivots, protection_checks
from exqui.core.model.operations import Operation
from exqui.core.model.pivot_table import PivotTable
from exqui.core.model.sheet import DEFAULT_STYLE, Sheet
from helpers import make, open_xlsx, reload_native

DATA = {
    "A1": "Region", "B1": "Product", "C1": "Sales",
    "A2": "North", "B2": "Tea", "C2": "10",
    "A3": "South", "B3": "Tea", "C3": "20",
    "A4": "North", "B4": "Coffee", "C4": "5",
    "A5": "North", "B5": "Tea", "C5": "1",
}  # fmt: skip


def setup(**kw):
    """Data in A1:C5, a pivot at E1 of the same sheet."""
    wb, sheet = make(DATA)
    pivot = PivotTable(
        "P",
        pivots.make_source("Sheet1", Range.parse("A1:C5")),
        (0, 4),
        **{"rows": ("Region",), "values": (("Sales", "sum"),), **kw},
    )
    wb.execute(SetPivots(sheet, [pivot]))
    assert book_ops.refresh_pivots(wb) == []
    return wb, sheet


def grid(sheet, rng):
    r = Range.parse(rng)
    return [
        [sheet.value(row, col) for col in range(r.left, r.right + 1)]
        for row in range(r.top, r.bottom + 1)
    ]


def test_rows_and_sum():
    _wb, sheet = setup()
    assert grid(sheet, "E1:F4") == [
        ["Region", "Sum of Sales"], ["North", 16], ["South", 20], ["Grand Total", 36]]  # fmt: skip
    assert sheet.pivots[0].area == Range.parse("E1:F4")


def test_column_fields_and_totals():
    _wb, sheet = setup(cols=("Product",))
    assert grid(sheet, "E1:H4") == [
        ["Region", "Coffee", "Tea", "Grand Total"],
        ["North", 5, 11, 16],
        ["South", 0, 20, 20],
        ["Grand Total", 5, 31, 36],
    ]


def test_functions_and_filters():
    _wb, sheet = setup(
        values=(("Sales", "count"), ("Sales", "average")),
        filters=(("Product", ("Tea",)),),
    )
    assert grid(sheet, "E1:G4") == [
        ["Region", "Count of Sales", "Average of Sales"],
        ["North", 2, 5.5], ["South", 1, 20], ["Grand Total", 3, 31 / 3]]  # fmt: skip


def test_refresh_is_no_undo_step_and_follows_data():
    wb, sheet = setup()
    assert wb.history.can_undo  # SetPivots only
    wb.execute(SetCells(sheet, {(1, 2): ("100", DEFAULT_STYLE)}))
    book_ops.refresh_pivots(wb)
    assert sheet.value(1, 5) == 106
    wb.undo()  # the data change; the output follows on the next refresh
    book_ops.refresh_pivots(wb)
    assert sheet.value(1, 5) == 16


def test_shrinking_output_is_cleared_and_growing_is_blocked():
    wb, sheet = setup()
    wb.execute(SetCells(sheet, {(2, 0): ("North", DEFAULT_STYLE)}))  # South gone
    book_ops.refresh_pivots(wb)
    assert grid(sheet, "E1:F4") == [["Region", "Sum of Sales"], ["North", 36],
                                     ["Grand Total", 36], [None, None]]  # fmt: skip
    wb.execute(SetCells(sheet, {(4, 4): ("mine", DEFAULT_STYLE)}))  # E5, below the output
    wb.execute(SetCells(sheet, {(1, 0): ("East", DEFAULT_STYLE), (3, 0): ("West", DEFAULT_STYLE)}))
    assert book_ops.refresh_pivots(wb) == ["P"]  # would cover E5: old output stays
    assert sheet.value(4, 4) == "mine" and sheet.value(1, 4) == "North"


def test_anchor_and_source_follow_inserted_rows_on_any_sheet():
    wb, data = make(DATA)
    wb.execute(AddSheet(Sheet("Report"), 1))
    report = wb.workbook.sheets[1]
    pivot = PivotTable(
        "P",
        pivots.make_source("Sheet1", Range.parse("A1:C5")),
        (2, 1),
        rows=("Region",),
        values=(("Sales", "sum"),),
    )
    wb.execute(SetPivots(report, [pivot]))
    book_ops.refresh_pivots(wb)
    wb.execute(InsertLines(data, Axis.ROW, 0, 1))  # source sheet
    wb.execute(InsertLines(report, Axis.COL, 0, 2))  # pivot sheet
    moved = report.pivots[0]
    assert moved.source_text == "Sheet1!$A$2:$C$6" and moved.anchor == (2, 3)
    assert report.value(3, 4) == 16  # output moved with its cells
    wb.undo()
    wb.undo()
    assert report.pivots[0].source_text == "Sheet1!$A$1:$C$5"


def test_output_cannot_be_edited_by_hand():
    _wb, sheet = setup()
    assert guards.blocked(sheet, Operation.EDIT, Range.parse("F2")) is not None
    assert guards.blocked(sheet, Operation.EDIT, Range.parse("A2")) is None
    assert guards.blocked(sheet, Operation.FORMAT, Range.parse("F2")) is None
    # a pivot rule, not protection (the sheet is not protected)
    assert protection_checks.blocked(sheet, Operation.EDIT, Range.parse("F2")) is None


def test_delete_clears_output_as_one_step():
    wb, sheet = setup()
    wb.execute(book_ops.delete_pivot(sheet, sheet.pivots[0]))
    assert sheet.pivots == [] and sheet.value(1, 5) is None
    wb.undo()
    assert sheet.pivots[0].name == "P" and sheet.value(1, 5) == 16


def test_native_round_trip(tmp_path):
    wb, sheet = setup(cols=("Product",), filters=(("Region", ("North",)),), col_totals=False)
    loaded = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert loaded.pivots == sheet.pivots


def test_items_and_source_parsing():
    wb, _sheet = setup()
    source = pivots.read_source(wb.workbook, wb.workbook.sheets[0].pivots[0])
    assert pivots.items(source, "Region") == ["North", "South"]
    assert pivots.parse_source("A1:C5", "Data").sheet == "Data"
    assert pivots.unique_name(wb.workbook) == "PivotTable1"


def test_xlsx_import_recomputes_the_definition(tmp_path):
    import openpyxl
    from openpyxl.pivot.cache import (
        CacheDefinition,
        CacheField,
        CacheSource,
        SharedItems,
        WorksheetSource,
    )
    from openpyxl.pivot.table import (
        DataField,
        Location,
        PivotField,
        RowColField,
        TableDefinition,
    )

    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Data"
    for row in [
        ("Region", "Product", "Sales"),
        ("North", "Tea", 10),
        ("South", "Tea", 20),
        ("North", "Coffee", 5),
        ("North", "Tea", 1),
    ]:
        ws.append(row)
    report = book.create_sheet("Report")
    cache = CacheDefinition(
        cacheSource=CacheSource(
            type="worksheet", worksheetSource=WorksheetSource(ref="A1:C5", sheet="Data")
        ),
        cacheFields=[
            CacheField(name=n, sharedItems=SharedItems()) for n in ("Region", "Product", "Sales")
        ],
    )
    table = TableDefinition(
        name="Sales by Region",
        cacheId=1,
        dataCaption="Values",
        rowGrandTotals=False,
        location=Location(ref="B3:C6", firstHeaderRow=1, firstDataRow=1, firstDataCol=1),
        pivotFields=[
            PivotField(axis="axisRow"),
            PivotField(axis="axisCol"),
            PivotField(dataField=True),
        ],
        rowFields=[RowColField(x=0)],
        colFields=[RowColField(x=1)],
        dataFields=[DataField(name="Sum of Sales", fld=2, subtotal="sum")],
    )
    table.cache = cache
    report.add_pivot(table)
    path = tmp_path / "pivot.xlsx"
    book.save(path)

    wb, import_report = open_xlsx(str(path))
    sheet = wb.workbook.sheet_by_name("Report")
    pivot = sheet.pivots[0]
    assert (pivot.name, pivot.source_text, pivot.anchor) == (
        "Sales by Region",
        "Data!$A$1:$C$5",
        (2, 1),
    )
    assert pivot.rows == ("Region",) and pivot.cols == ("Product",)
    assert pivot.values == (("Sales", "sum"),) and pivot.row_totals and not pivot.col_totals
    assert book_ops.refresh_pivots(wb) == []
    assert grid(sheet, "B3:D6") == [["Region", "Coffee", "Tea"], ["North", 5, 11],
                                    ["South", 0, 20], ["Grand Total", 5, 31]]  # fmt: skip
    assert "pivot" in import_report.summary()
