# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.base.values import REF, VALUE
from exqui.core.editing import navigation, sheet_ops, table_ops
from exqui.core.editing.commands import DeleteLines, InsertLines, MoveCells, SetCells
from exqui.core.fileio import xlsx_io
from exqui.core.model import tables
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.presentation import table_styles
from helpers import make, open_xlsx, raw, reload_native, val
from openpyxl.worksheet.table import Table as XlTable
from openpyxl.worksheet.table import TableStyleInfo

R = Range.parse


def sales():
    """Item/Price/Qty table in A1:C4 named Table1."""
    wb, sheet = make(
        {
            "A1": "Item", "B1": "Price", "C1": "Qty",
            "A2": "Apple", "B2": "1.5", "C2": "4",
            "A3": "Pear", "B3": "2", "C3": "3",
            "A4": "Plum", "B4": "0.5", "C4": "10",
        }
    )  # fmt: skip
    command, _rng = table_ops.create_table(wb.workbook, sheet, R("A1:C4"))
    wb.execute(command)
    return wb, sheet


def type_in(wb, sheet, cell, text):
    r, c = R(cell).top, R(cell).left
    wb.execute(sheet_ops.cell_input(sheet, r, c, text))


def test_create_table():
    wb, sheet = sales()
    (table,) = sheet.tables
    assert table.name == "Table1" and table.range == R("A1:C4")
    assert [c.name for c in table.columns] == ["Item", "Price", "Qty"]
    assert table.data == R("A2:C4")
    with pytest.raises(sheet_ops.OperationError):
        table_ops.create_table(wb.workbook, sheet, R("C3:D5"))
    wb.undo()
    assert sheet.tables == []


def test_create_without_header_and_duplicate_names():
    wb, sheet = make({"A1": "1", "B1": "2", "A3": "x", "B3": "x", "C3": "3"})
    command, rng = table_ops.create_table(wb.workbook, sheet, R("A1:B1"), has_header=False)
    wb.execute(command)
    assert rng == R("A1:B2") and raw(sheet, "A1") == "Column1" and val(sheet, "A2") == 1
    command, rng = table_ops.create_table(wb.workbook, sheet, R("A4:C5"))
    wb.execute(command)
    assert [c.name for c in sheet.tables[1].columns] == ["x", "x2", "3"]
    assert raw(sheet, "C4") == "'3" and sheet.tables[1].name == "Table2"


def test_create_with_a_name():
    wb, sheet = sales()
    data = {"E1": "a", "E2": "1"}
    wb.execute(
        SetCells(sheet, {(R(k).top, R(k).left): (v, DEFAULT_STYLE) for k, v in data.items()})
    )
    command, _rng = table_ops.create_table(wb.workbook, sheet, R("E1:E2"), name="Costs")
    wb.execute(command)
    assert sheet.tables[1].name == "Costs"
    for bad in ("table1", "Two Words", "1st"):  # taken (case-insensitive), invalid
        with pytest.raises(sheet_ops.OperationError):
            table_ops.create_table(wb.workbook, sheet, R("G1:G2"), name=bad)


@pytest.mark.parametrize(
    "formula,result",
    [
        ("=SUM(Table1[Price])", 4),
        ("=SUM(Table1)", 4 + 17),  # the name alone: the data (numbers of all columns)
        ("=ROWS(Table1[#All])", 4),
        ("=COUNTA(Table1[#Headers])", 3),
        ("=COUNTA(Table1[[#Headers],[Item]:[Price]])", 2),
        ("=SUMPRODUCT(Table1[Price],Table1[Qty])", 6 + 6 + 5),
        ("=INDEX(Table1[Item],2)", "Pear"),
        ("=Table1[@Price]", VALUE),  # not in a data row of the table
        ("=SUM(Table1[Nope])", REF),
        ("=SUM(Other[Price])", REF),
        ("=Table1[#Totals]", REF),  # no totals row
    ],
)
def test_references(formula, result):
    wb, sheet = sales()
    type_in(wb, sheet, "F1", formula)
    assert val(sheet, "F1") == result


def test_this_row_and_calculated_column():
    wb, sheet = sales()
    type_in(wb, sheet, "D1", "Total")  # grows the table by a column
    assert sheet.tables[0].range == R("A1:D4") and sheet.tables[0].columns[3].name == "Total"
    type_in(wb, sheet, "D3", "=[@Price]*[@Qty]")  # empty column: fills it
    assert [val(sheet, f"D{r}") for r in (2, 3, 4)] == [6, 6, 5]
    assert raw(sheet, "D2") == "=[@Price]*[@Qty]"
    assert sheet.tables[0].columns[3].formula == "[@Price]*[@Qty]"
    type_in(wb, sheet, "B2", "3")  # dependents of structured references update
    assert val(sheet, "D2") == 12
    # a row typed below grows the table and gets the calculated column
    type_in(wb, sheet, "A5", "Kiwi")
    assert sheet.tables[0].range == R("A1:D5") and raw(sheet, "D5") == "=[@Price]*[@Qty]"
    type_in(wb, sheet, "B5", "2")
    type_in(wb, sheet, "C5", "2")
    assert val(sheet, "D5") == 4
    wb.undo()
    wb.undo()
    wb.undo()
    assert sheet.tables[0].range == R("A1:D4") and raw(sheet, "D5") == ""


def test_calculated_column_with_relative_reference_and_exceptions():
    wb, sheet = sales()
    type_in(wb, sheet, "D1", "Double")
    type_in(wb, sheet, "D2", "=B2*2")
    assert [raw(sheet, f"D{r}") for r in (2, 3, 4)] == ["=B2*2", "=B3*2", "=B4*2"]
    type_in(wb, sheet, "D3", "=7")  # a different formula in a filled column: only that cell
    assert raw(sheet, "D3") == "=7" and raw(sheet, "D4") == "=B4*2"


def test_header_rename_rewrites_formulas_and_undo():
    wb, sheet = sales()
    type_in(wb, sheet, "F1", "=SUM(Table1[Price])")
    type_in(wb, sheet, "D1", "Total")
    type_in(wb, sheet, "D2", "=[@Price]*2")
    original = raw(sheet, "F1")
    type_in(wb, sheet, "B1", "Unit Price")
    table = sheet.tables[0]
    assert table.columns[1].name == "Unit Price"
    assert raw(sheet, "F1") == "=SUM(Table1[Unit Price])" and val(sheet, "F1") == 4
    assert raw(sheet, "D3") == "=[@[Unit Price]]*2"
    type_in(wb, sheet, "C1", "item")  # duplicate (case-insensitive): numbered
    assert sheet.tables[0].columns[2].name == "item2" and raw(sheet, "C1") == "item2"
    wb.undo()
    wb.undo()
    assert raw(sheet, "F1") == original and sheet.tables[0].columns[1].name == "Price"
    wb.redo()
    assert raw(sheet, "F1") == "=SUM(Table1[Unit Price])"


def test_options_totals_rename_and_convert():
    wb, sheet = sales()
    type_in(wb, sheet, "F1", "=SUM(Table1[Qty])")
    table = sheet.tables[0]
    wb.execute(table_ops.set_table_options(sheet, table, "Fruit", True, False))
    table = sheet.tables[0]
    assert table.name == "Fruit" and table.totals and not table.banded
    assert table.range == R("A1:C5") and raw(sheet, "A5") == "Total"
    assert raw(sheet, "C5") == "=SUBTOTAL(109,Fruit[Qty])" and val(sheet, "C5") == 17
    assert raw(sheet, "F1") == "=SUM(Fruit[Qty])"
    type_in(wb, sheet, "F2", "=Fruit[[#Totals],[Qty]]")
    assert val(sheet, "F2") == 17
    # removing the totals row
    wb.execute(table_ops.set_table_options(sheet, table, "Fruit", False, False))
    assert sheet.tables[0].range == R("A1:C4") and raw(sheet, "C5") == ""
    wb.undo()
    # convert to range: plain references
    type_in(wb, sheet, "D2", "=[@Qty]*2")
    wb.execute(table_ops.convert_to_range(wb.workbook, sheet, sheet.tables[0]))
    assert sheet.tables == []
    assert raw(sheet, "F1") == "=SUM($C$2:$C$4)" and raw(sheet, "D2") == "=$C2*2"
    assert val(sheet, "F1") == 17 and val(sheet, "D2") == 8


def test_totals_row_inserts_a_row_when_occupied():
    wb, sheet = sales()
    wb.execute(SetCells(sheet, {(4, 1): ("keep me", DEFAULT_STYLE)}))  # not typed: no auto-grow
    wb.execute(table_ops.set_table_options(sheet, sheet.tables[0], "Table1", True, True))
    assert raw(sheet, "B6") == "keep me" and sheet.tables[0].range == R("A1:C5")


def test_structure_changes():
    wb, sheet = sales()
    type_in(wb, sheet, "D1", "Total")
    type_in(wb, sheet, "D2", "=[@Price]*[@Qty]")
    type_in(wb, sheet, "F1", "=SUM(Table1[Total])")
    wb.execute(InsertLines(sheet, Axis.ROW, 2, 1))  # inside: grows, calculated column filled
    assert sheet.tables[0].range == R("A1:D5") and raw(sheet, "D3") == "=[@Price]*[@Qty]"
    wb.execute(InsertLines(sheet, Axis.COL, 1, 1))  # new column inside
    table = sheet.tables[0]
    assert [c.name for c in table.columns] == ["Item", "Column1", "Price", "Qty", "Total"]
    assert raw(sheet, "B1") == "Column1"
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))  # above: moves
    assert sheet.tables[0].range == R("A3:E7") and val(sheet, "G3") == 17
    wb.execute(DeleteLines(sheet, Axis.COL, 4, 1))  # the Total column
    assert [c.name for c in sheet.tables[0].columns] == ["Item", "Column1", "Price", "Qty"]
    assert val(sheet, "F3") == REF  # SUM(Table1[Total]) has lost its column
    for _ in range(4):
        wb.undo()
    assert sheet.tables[0].range == R("A1:D4") and val(sheet, "F1") == 17


def test_delete_whole_table_and_move():
    wb, sheet = sales()
    type_in(wb, sheet, "F1", "=SUM(Table1[Qty])")
    wb.execute(MoveCells(sheet, R("A1:C4"), sheet, 10, 0))  # the whole table moves
    assert sheet.tables[0].range == R("A11:C14") and val(sheet, "F1") == 17
    wb.execute(DeleteLines(sheet, Axis.ROW, 10, 4))
    assert sheet.tables == [] and val(sheet, "F1") == REF
    wb.undo()
    assert val(sheet, "F1") == 17


def test_rename_problems_and_unique_names():
    wb, _sheet = sales()
    assert tables.name_problem(wb.workbook, "Table1") is not None
    assert tables.name_problem(wb.workbook, "Table1", current="Table1") is None
    assert tables.name_problem(wb.workbook, "my table") is not None
    assert tables.name_problem(wb.workbook, "Sales_2026") is None
    assert tables.unique_name(wb.workbook) == "Table2"


def test_subtotal():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "=SUBTOTAL(9,A1:A2)", "A4": "4"})
    for text, result in (
        ("=SUBTOTAL(9,A1:A4)", 7),  # the subtotal in A3 is not counted twice
        ("=SUBTOTAL(1,A1:A4)", 7 / 3),
        ("=SUBTOTAL(2,A1:A4)", 3),
        ("=SUBTOTAL(4,A1:A4)", 4),
        ("=SUBTOTAL(10,A1:A2)", 0.5),
        ("=SUBTOTAL(12,A1:A4)", VALUE),
    ):
        wb.execute(SetCells(sheet, {(5, 0): (text, DEFAULT_STYLE)}))
        assert (
            val(sheet, "A6") == pytest.approx(result)
            if isinstance(result, float)
            else val(sheet, "A6") == result
        )
    sheet.rows.set_hidden({1})
    wb.execute(SetCells(sheet, {(5, 0): ("=SUBTOTAL(109,A1:A4)", DEFAULT_STYLE)}))
    assert val(sheet, "A6") == 5  # A2 is hidden


def test_native_round_trip(tmp_path):
    wb, sheet = sales()
    type_in(wb, sheet, "D1", "Total")
    type_in(wb, sheet, "D2", "=[@Price]*[@Qty]")
    wb.execute(table_ops.set_table_options(sheet, sheet.tables[0], "Fruit", True, False))
    back = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert back.tables == sheet.tables
    assert back.value(1, 3) == 6 and back.value(4, 3) == 17  # D5: SUBTOTAL of Total


def test_xlsx_import_and_export(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Data"
    rows = [("Item", "Price", "Qty", "Total"), ("Apple", 1.5, 4, None), ("Pear", 2, 3, None),
            ("Total", None, None, None)]  # fmt: skip
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
    for r in (2, 3):
        ws.cell(r, 4, "=Sales[[#This Row],[Price]]*Sales[[#This Row],[Qty]]")
    ws["D4"] = "=SUBTOTAL(109,Sales[Total])"
    ws["F1"] = "=SUM(Sales[Qty])"
    table = XlTable(displayName="Sales", ref="A1:D4", totalsRowCount=1)
    table.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=False)
    table._initialise_columns()
    for column, name in zip(
        table.tableColumns, rows[0], strict=True
    ):  # Excel names them by the headers
        column.name = name
    table.tableColumns[3].totalsRowFunction = "sum"
    ws.add_table(table)
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    sheet = wb.workbook.sheets[0]
    (imported,) = sheet.tables
    assert imported.name == "Sales" and imported.totals and not imported.banded
    assert imported.style == "TableStyleLight9" and imported.columns[3].total_function == "sum"
    assert val(sheet, "D2") == 6 and val(sheet, "D4") == 12 and val(sheet, "F1") == 7
    assert "tables" not in report.summary()
    from exqui.core.text.userinput import edit_text

    assert edit_text(sheet.cell(1, 3)) == "=[@Price]*[@Qty]"  # shown like in Excel
    out = tmp_path / "out.xlsx"
    xlsx_io.save(wb.workbook, str(out))
    exported = openpyxl.load_workbook(out)["Data"]
    assert exported["D2"].value == "=Sales[[#This Row],[Price]]*Sales[[#This Row],[Qty]]"
    assert list(exported.tables) == ["Sales"]
    back = open_xlsx(str(out))[0].workbook.sheets[0]
    assert back.tables[0].range == R("A1:D4") and back.value(3, 3) == 12


def test_current_region():
    _wb, sheet = make({"B2": "a", "C2": "b", "B3": "1", "D4": "x", "F6": "far"})
    assert navigation.current_region(sheet, 1, 1) == R("B2:D4")  # D4 touches C3 diagonally
    assert navigation.current_region(sheet, 5, 5) == R("F6")
    assert navigation.current_region(sheet, 9, 9) == R("J10")


def test_validation_still_checks_input_that_grows_a_table():
    from exqui.core.editing.commands import SetValidation
    from exqui.core.model.validation_rule import ValidationRule

    wb, sheet = sales()
    wb.execute(SetValidation(sheet, [ValidationRule((R("D1:D9"),), "whole", ">", ("0",))]))
    command = sheet_ops.cell_input(sheet, 1, 3, "-5")  # D2: right of the table, grows it
    assert sheet_ops.input_violation(wb.workbook, sheet, 1, 3, command) is not None


def test_structured_references_shift_sideways():
    from exqui.core.editing.clipboard import copy_block

    wb, sheet = sales()
    type_in(wb, sheet, "F1", "=SUM(Table1[Item])")
    type_in(wb, sheet, "F2", "=SUM(Table1[[Price]:[Price]])")  # absolute form
    wb.execute(sheet_ops.autofill(sheet, R("F1:F2"), R("F1:H2"), wb=wb.workbook))
    assert raw(sheet, "G1") == "=SUM(Table1[Price])" and raw(sheet, "H1") == "=SUM(Table1[Qty])"
    assert raw(sheet, "G2") == "=SUM(Table1[[Price]:[Price]])"
    assert val(sheet, "G1") == 4 and val(sheet, "H1") == 17
    wb.execute(sheet_ops.autofill(sheet, R("H1"), R("H1:I1"), wb=wb.workbook))
    assert val(sheet, "I1") == REF  # beyond the last column
    # copy + paste, also of [@…] references out of the table
    type_in(wb, sheet, "D1", "Total")
    type_in(wb, sheet, "D2", "=[@Price]*[@Qty]")
    block = copy_block(sheet, R("D2"), wb=wb.workbook)
    assert block.table_columns["table1"] == ("Item", "Price", "Qty", "Total")
    wb.execute(sheet_ops.paste_block(sheet, 1, 4, block)[0])  # D2 -> E2
    assert raw(sheet, "E2") == "=Table1[@Qty]*Table1[@Total]"  # both moved one column right


def test_totals_row_moves_table_below():
    """Also across undo/redo."""
    wb, sheet = make({"A1": "a", "A2": "1", "A3": "b", "A4": "2"})
    wb.execute(table_ops.create_table(wb.workbook, sheet, R("A1:A2"))[0])
    wb.execute(table_ops.create_table(wb.workbook, sheet, R("A3:A4"))[0])
    top = sheet.tables[0]
    wb.execute(table_ops.set_table_options(sheet, top, top.name, True, False))
    assert [t.range for t in sheet.tables] == [R("A1:A3"), R("A4:A5")]
    assert raw(sheet, "A4") == "b"
    wb.undo()
    assert [t.range for t in sheet.tables] == [R("A1:A2"), R("A3:A4")]
    wb.redo()
    assert [t.range for t in sheet.tables] == [R("A1:A3"), R("A4:A5")]


def test_headerless_table_moves_table_below():
    """Via the header row it inserts."""
    wb, sheet = make({"A1": "1", "A3": "b", "A4": "2"})
    wb.execute(table_ops.create_table(wb.workbook, sheet, R("A3:A4"))[0])
    command, rng = table_ops.create_table(wb.workbook, sheet, R("A1:A1"), has_header=False)
    wb.execute(command)
    assert rng == R("A1:A2")
    assert [t.range for t in sheet.tables] == [R("A4:A5"), R("A1:A2")]
    assert raw(sheet, "A4") == "b"
    wb.undo()
    assert [t.range for t in sheet.tables] == [R("A3:A4")]
    wb.redo()
    assert [t.range for t in sheet.tables] == [R("A4:A5"), R("A1:A2")]


def test_inserted_table_columns_get_header_style_and_undo():
    """Unique names styled like the left neighbor, also for the second of two new columns."""
    wb, sheet = sales()
    wb.execute(sheet_ops.restyle(sheet, R("A1:C1"), bold=True))
    wb.execute(InsertLines(sheet, Axis.COL, 1, 2))
    table = sheet.tables[0]
    assert table.range == R("A1:E4")
    assert [raw(sheet, n) for n in ("B1", "C1")] == ["Column1", "Column2"]
    assert sheet.style(0, 1).bold and sheet.style(0, 2).bold
    wb.undo()
    assert sheet.tables[0].range == R("A1:C4") and raw(sheet, "B1") == "Price"
    wb.redo()
    assert raw(sheet, "C1") == "Column2" and sheet.style(0, 2).bold


def test_table_styles_and_header_switch():
    from exqui.core.editing import table_ops

    assert table_styles.parse("TableStyleMedium2") == ("medium", 2)
    assert table_styles.parse("TableStyleLight22") is None and table_styles.parse("Custom") is None
    blue = table_styles.look("TableStyleMedium2")
    assert blue.header_bg == "#4472c4" and blue.header_fg == "#ffffff" and blue.band_bg
    assert table_styles.look("TableStyleDark1").body_fg == "#ffffff"
    assert table_styles.look("") == table_styles.PLAIN

    wb, sheet = make({"A2": "Item", "B2": "Qty", "A3": "Pen", "B3": "4", "A4": "Cup", "B4": "2"})
    wb.execute(table_ops.create_table(wb.workbook, sheet, Range.parse("A2:B4"), True)[0])
    (table,) = sheet.tables
    fills = {rng.top: bg for rng, bg in table_styles.fills(table)}
    assert fills[1] == "#4472c4" and 2 in fills and 3 not in fills  # header, first data row banded
    shown = table_styles.display_changes(sheet, Range.parse("A2:B4"))
    assert shown[(1, 0)] == {"bold": True, "fg": "#ffffff"} and shown[(2, 0)]["fg"] == "#000000"
    # header off: the header cells are cleared, the names stay with the columns
    wb.execute(table_ops.set_table_options(sheet, table, table.name, False, True, header=False))
    (table,) = sheet.tables
    assert not table.header and table.range == Range.parse("A3:B4") and sheet.cell(1, 0) is None
    assert [c.name for c in table.columns] == ["Item", "Qty"]
    # header on again: written above the data (row 2 is free)
    wb.execute(
        table_ops.set_table_options(
            sheet, table, table.name, False, True, header=True, style="TableStyleLight9"
        )
    )
    (table,) = sheet.tables
    assert table.header and table.range == Range.parse("A2:B4") and sheet.value(1, 1) == "Qty"
    assert table.style == "TableStyleLight9"
    # at the top of the sheet a row is inserted for the header
    wb2, sheet2 = make({"A1": "Pen", "B1": "4"})
    wb2.execute(table_ops.create_table(wb2.workbook, sheet2, Range.parse("A1:B1"), True)[0])
    (t2,) = sheet2.tables
    wb2.execute(table_ops.set_table_options(sheet2, t2, t2.name, False, True, header=False))
    (t2,) = sheet2.tables
    wb2.execute(table_ops.set_table_options(sheet2, t2, t2.name, False, True, header=True))
    (t2,) = sheet2.tables
    assert t2.header and t2.range.top == 0
