# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.base.values import BoundaryOperator
from exqui.core.editing import sheet_ops
from exqui.core.editing.commands import (
    DeleteLines,
    InsertLines,
    MoveCells,
    RenameSheet,
    SetValidation,
)
from exqui.core.features import validation
from exqui.core.fileio import native
from exqui.core.model.sheet import Sheet
from exqui.core.model.validation_rule import ValidationKind, ValidationRule
from exqui.core.text.localization import NumberLocale
from helpers import make, open_xlsx, reload_native, reload_xlsx
from openpyxl.worksheet.datavalidation import DataValidation

R = Range.parse
DE = NumberLocale(decimal=",", group=".")


def violates(wb, sheet, cell: str, text: str, loc=None) -> ValidationRule | None:
    r, c = R(cell).top, R(cell).left
    command = sheet_ops.cell_input(sheet, r, c, text, *(loc,) if loc else ())
    return None if command is None else sheet_ops.input_violation(wb, sheet, r, c, command)


def put(wb, sheet, area: str, rule: ValidationRule):
    wb.execute(sheet_ops.set_validation(sheet, R(area), rule))


@pytest.mark.parametrize(
    "kind,op,values,ok,bad",
    [
        ("whole", "between", ("1", "10"), ["1", "10", "5"], ["0", "11", "2.5", "abc", "TRUE"]),
        ("whole", "notBetween", ("1", "10"), ["0", "11"], ["5"]),
        ("decimal", ">", ("0",), ["0.5"], ["0", "-1"]),
        ("decimal", "<>", ("3",), ["2"], ["3"]),
        ("decimal", "<=", ("$B$1",), ["100", "99"], ["101"]),
        ("date", ">=", ("DATE(2024,1,1)",), ["2024-01-01", "2025-06-30"], ["2023-12-31", "x"]),
        ("time", "<", ("TIME(12,0,0)",), ["11:59"], ["12:00", "2"]),
        ("length", "<=", ("3",), ["abc", "12"], ["abcd", "1234"]),
        ("list", "between", ('"Yes,No, Maybe"',), ["yes", "No", "Maybe"], ["perhaps"]),
        ("list", "between", ('"1,2,3"',), ["2"], ["4"]),
        ("list", "between", ("$C$1:$C$3",), ["red", "7"], ["blue"]),
        ("custom", "between", ("A1>B1",), ["101", "abc"], ["99"]),  # text > numbers
    ],
)
def test_kinds(kind, op, values, ok, bad):
    wb, sheet = make({"B1": "100", "C1": "red", "C2": "green", "C3": "7"})
    put(wb, sheet, "A1:A5", ValidationRule((), kind, op, values))
    for text in ok:
        assert violates(wb.workbook, sheet, "A1", text) is None, text
    for text in bad:
        assert violates(wb.workbook, sheet, "A1", text) is not None, text
    assert violates(wb.workbook, sheet, "B2", "anything") is None  # outside the rule


def test_custom_sees_candidate_and_relative_refs():
    wb, sheet = make({"B1": "1", "B2": "5"})
    # each cell of A1:A2 must be greater than its neighbor in B
    put(wb, sheet, "A1:A2", ValidationRule((), "custom", values=("A1>B1",)))
    assert violates(wb.workbook, sheet, "A1", "2") is None
    assert violates(wb.workbook, sheet, "A2", "2") is not None
    assert violates(wb.workbook, sheet, "A2", "6") is None
    assert sheet.cell(1, 0) is None  # the candidate value was only temporary


def test_formula_input_checked_by_result_and_blank():
    wb, sheet = make({"B1": "4"})
    put(wb, sheet, "A1", ValidationRule((), "whole", ">", ("3",)))
    assert violates(wb.workbook, sheet, "A1", "=B1") is None
    assert violates(wb.workbook, sheet, "A1", "=B1-2") is not None
    wb.execute(sheet_ops.cell_input(sheet, 0, 0, "7"))
    assert violates(wb.workbook, sheet, "A1", "") is None  # ignore blank
    put(wb, sheet, "A1", ValidationRule((), "whole", ">", ("3",), ignore_blank=False))
    assert violates(wb.workbook, sheet, "A1", "") is not None


def test_locale_input():
    wb, sheet = make({})
    put(wb, sheet, "A1", ValidationRule((), "decimal", "between", ("1.5", "2.5")))
    assert violates(wb.workbook, sheet, "A1", "2,0", DE) is None
    assert violates(wb.workbook, sheet, "A1", "3,0", DE) is not None


def test_list_items_and_pick():
    wb, sheet = make({"C2": "", "C3": "007", "C4": "'=x", "C5": "=1/0"})
    wb.execute(sheet_ops.cell_input(sheet, 0, 2, "2024-03-01"))  # typed: gets a date format
    rule = ValidationRule((), "list", values=("$C$1:$C$9",))
    put(wb, sheet, "A1", rule)
    items = validation.list_items(wb.workbook, sheet, validation.rule_at(sheet, 0, 0), 0, 0)
    assert [i.raw for i in items] == ["45352", "7", "'=x"]  # values, not typed text
    assert items[0].number_format != "General"  # dates stay dates
    wb.execute(sheet_ops.pick_item(sheet, 0, 0, items[0]))
    assert sheet.value(0, 0) == sheet.value(0, 2)
    assert sheet.style(0, 0).number_format == items[0].number_format
    assert sheet_ops.pick_item(sheet, 0, 0, items[0]) is None
    literal = ValidationRule((R("A1"),), "list", values=('"a, =b,3"',))
    assert [(i.value, i.raw) for i in validation.list_items(wb.workbook, sheet, literal, 0, 0)] == [
        ("a", "a"),
        ("=b", "'=b"),
        (3.0, "3"),
    ]


def test_apply_splits_and_reanchors():
    wb, sheet = make({})
    put(wb, sheet, "A1:A10", ValidationRule((), "custom", values=("A1>0",)))
    put(wb, sheet, "A1:A3", ValidationRule((), "whole", ">", ("0",)))
    first, second = sheet.validation
    assert first.ranges == (R("A4:A10"),)
    assert first.values == ("A4>0",)  # anchor moved from A1 to A4
    assert second.kind == "whole" and second.ranges == (R("A1:A3"),)
    wb.execute(sheet_ops.set_validation(sheet, R("A1:A10"), None))
    assert sheet.validation == []
    wb.undo()
    wb.undo()
    assert [r.ranges for r in sheet.validation] == [(R("A1:A10"),)]
    assert sheet_ops.set_validation(sheet, R("Z1"), None) is None


def test_structure_changes_and_undo():
    wb, sheet = make({"C1": "a", "C2": "b"})
    wb.execute(SetValidation(sheet, [ValidationRule((R("A2:A5"),), "list", values=("$C$1:$C$2",))]))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    rule = sheet.validation[0]
    assert rule.ranges == (R("A3:A6"),) and rule.values == ("$C$2:$C$3",)
    wb.undo()
    assert sheet.validation[0].ranges == (R("A2:A5"),)
    wb.execute(DeleteLines(sheet, Axis.ROW, 1, 4))
    assert sheet.validation == []
    wb.undo()
    assert sheet.validation[0].ranges == (R("A2:A5"),)
    wb.execute(RenameSheet(sheet, "Data"))
    assert sheet.validation[0].values == ("$C$1:$C$2",)
    other = Sheet("Other")
    wb.workbook.sheets.append(other)
    wb.execute(
        SetValidation(other, [ValidationRule((R("A1"),), "list", values=("Data!$C$1:$C$2",))])
    )
    wb.execute(RenameSheet(sheet, "Input"))
    assert other.validation[0].values == ("Input!$C$1:$C$2",)


def test_move_cells_moves_validation():
    wb, sheet = make({"A1": "1", "B1": "5"})
    wb.execute(SetValidation(sheet, [ValidationRule((R("A1:A4"),), "custom", values=("A1<B1",))]))
    wb.execute(
        SetValidation(
            sheet, sheet.validation + [ValidationRule((R("D1:D9"),), "whole", ">", ("0",))]
        )
    )
    wb.execute(MoveCells(sheet, R("A1:B2"), sheet, 0, 3))  # onto D1:E2
    kept, other, moved = sheet.validation
    assert kept.ranges == (R("A3:A4"),) and kept.values == ("A3<B3",)
    assert other.ranges == (R("D3:D9"),)  # overwritten part of D1:D9 lost
    assert moved.ranges == (R("D1:D2"),)
    assert moved.values == ("D1<E1",)  # follows the moved neighbor
    wb.undo()
    assert [r.ranges for r in sheet.validation] == [(R("A1:A4"),), (R("D1:D9"),)]


def test_native_round_trip(tmp_path):
    wb, sheet = make({})
    rules = [
        ValidationRule(
            (R("A1:A3"), R("C1")),
            "decimal",
            ">=",
            ("1.5",),
            ignore_blank=False,
            prompt_title="Amount",
            prompt="Enter an amount",
            severity="warning",
            error="Too small",
        ),
        ValidationRule((R("B1"),), "list", values=('"a,b"',), dropdown=False),
    ]
    wb.execute(SetValidation(sheet, rules))
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].validation == rules
    data = native.to_dict(wb.workbook)["sheets"][0]["validation"]
    assert data[1] == {"ranges": ["B1"], "kind": "list", "values": ['"a,b"'], "dropdown": False}


def test_xlsx_import(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    dv = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    dv.add("A1:A5")
    dv.promptTitle, dv.prompt, dv.showInputMessage = "Pick", "Yes or no", True
    ws.add_data_validation(dv)
    dv = DataValidation(
        type="whole", operator="between", formula1="1", formula2="$B$1", errorStyle="warning"
    )
    dv.add("C1:C2")
    dv.add("E1")
    ws.add_data_validation(dv)
    dv = DataValidation(type="textLength", operator="lessThan", formula1="5", showDropDown=True)
    dv.add("F1")
    ws.add_data_validation(dv)
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    lst, whole, length = wb.workbook.sheets[0].validation
    assert lst.kind == "list" and lst.values == ('"Yes,No"',) and lst.ranges == (R("A1:A5"),)
    assert lst.dropdown and lst.ignore_blank and lst.has_prompt and lst.prompt == "Yes or no"
    assert whole.kind == "whole" and whole.values == ("1", "$B$1") and whole.severity == "warning"
    assert whole.ranges == (R("C1:C2"), R("E1"))
    assert length.kind == "length" and length.operator == "<"
    assert "data validation" not in report.summary()


def test_xlsx_export_round_trip(tmp_path):
    wb, sheet = make({"Z1": "x"})
    rules = [
        ValidationRule((R("A1:A5"), R("C1")), "list", values=("$Z$1:$Z$3",), error_title="T" * 40),
        ValidationRule(
            (R("B1"),), "date", "notBetween", ("45292", "TODAY()"), severity="information"
        ),
        ValidationRule((R("D1"),), "custom", values=("ISNUMBER(D1)",), show_error=False),
        ValidationRule((R("E1"),), "any", prompt="Just a note"),
        ValidationRule((R("F1"),), "list", values=('"a,b"',), dropdown=False),
    ]
    wb.execute(SetValidation(sheet, rules))
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0].validation
    assert back[0].ranges == rules[0].ranges and back[0].values == rules[0].values
    shifted = ValidationRule((R("C1"), R("A1:A2")), "custom", values=("C1>0",))
    assert validation.reanchored(shifted, (R("A1:A2"), R("C1"))).values == ("A1>0",)
    assert back[0].error_title == "T" * 32  # Excel's limit
    assert back[1].operator == "notBetween" and back[1].values == rules[1].values
    assert back[1].severity == "information"
    assert back[2].kind == "custom" and not back[2].show_error
    assert back[3].kind == "any" and back[3].prompt == "Just a note"
    assert back[4].dropdown is False


def test_xlsx_round_trip_of_every_operator(tmp_path):
    wb, sheet = make({"Z1": "x"})
    rules = [
        ValidationRule((Range(i, 0, i, 0),), "whole", op, ("1", "9")[: 2 if op.two_bounds else 1])
        for i, op in enumerate(BoundaryOperator)
    ]
    wb.execute(SetValidation(sheet, rules))
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0].validation
    assert [(r.operator, r.values) for r in back] == [(r.operator, r.values) for r in rules]


@pytest.mark.parametrize(
    "kind,user,canonical,shown",
    [
        ("whole", "1.000", "1000", "1000"),
        ("decimal", "2,5", "2.5", "2,5"),
        ("date", "31.12.2024", "45657", "31.12.2024"),
        ("time", "12:30", "0.520833333333333", "12:30"),
        ("decimal", "=MAX(A1;2,5)", "MAX(A1,2.5)", "=MAX(A1;2,5)"),
        ("list", "Ja; Nein ;;Vielleicht", '"Ja,Nein,Vielleicht"', "Ja; Nein; Vielleicht"),
        ("list", "=$C$1:$C$3", "$C$1:$C$3", "=$C$1:$C$3"),
        ("list", "1,5; 2", None, None),  # items cannot contain commas
        ("custom", "A1>0", "A1>0", "=A1>0"),
        ("whole", "abc", None, None),
        ("whole", "  ", None, None),
    ],
)
def test_dialog_text(kind, user, canonical, shown):
    de = NumberLocale(decimal=",", group=".", date_order="dmy", date_sep=".")
    if canonical is None:
        with pytest.raises(ValueError):
            validation.parse_value(ValidationKind(kind), user, de)
        return
    value = validation.parse_value(ValidationKind(kind), user, de)
    if kind == "time":
        assert abs(float(value) - 0.5208333333) < 1e-9
        value = canonical
    assert value == canonical
    assert validation.value_text(ValidationKind(kind), value, de) == shown


def test_shift_values():
    assert validation.shift_values(("A1>$B$1", '"x"'), 2, 1) == ("B3>$B$1", '"x"')


def test_undo_move_of_validation_to_sheet_without_rules():
    from exqui.core.editing.commands import AddSheet

    wb, sheet = make({"A1": "1"})
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetValidation(sheet, [ValidationRule((R("A1:A2"),), "whole", ">", ("0",))]))
    wb.execute(MoveCells(sheet, R("A1:A2"), other, 0, 0))
    assert sheet.validation == [] and [r.ranges for r in other.validation] == [(R("A1:A2"),)]
    wb.undo()
    assert [r.ranges for r in sheet.validation] == [(R("A1:A2"),)]
    assert other.validation == []
    wb.redo()
    assert sheet.validation == [] and len(other.validation) == 1


@pytest.mark.parametrize(("typed", "stored"), [("apple", "Apple"), (" Banana ", "Banana")])
def test_list_input_takes_the_item_spelling(typed, stored):
    wb, sheet = make({"C1": "Apple", "C2": "Banana"})
    put(wb, sheet, "A1", ValidationRule((R("A1"),), "list", "between", ("$C$1:$C$2",)))
    wb.execute(sheet_ops.cell_input(sheet, 0, 0, typed, wb=wb.workbook))
    assert sheet.raw(0, 0) == stored
    wb.execute(sheet_ops.cell_input(sheet, 0, 1, typed, wb=wb.workbook))  # B1: no rule
    assert sheet.raw(0, 1) == typed
