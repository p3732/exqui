# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing.commands import (
    DeleteLines,
    InsertLines,
    MoveCells,
    SetCells,
    SetConditional,
)
from exqui.core.features import conditional_formatting
from exqui.core.features.conditional_formatting import Evaluator
from exqui.core.model.format_rule import CELL_OPERATORS, FormatRule, make_format
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import make, open_xlsx, reload_native, reload_xlsx
from openpyxl.formatting.rule import (
    CellIsRule,
    ColorScaleRule,
    DataBarRule,
    FormulaRule,
)
from openpyxl.styles import Font, PatternFill

R = Range.parse
RED = make_format(bg="#ffc7ce", fg="#9c0006")


def styles(wb, sheet, rng="A1:D10"):
    return Evaluator(wb).styles(sheet, R(rng))


def test_cell_rules_and_priority():
    wb, sheet = make({"A1": "5", "A2": "15", "A3": "25", "A4": "abc", "B1": "20"})
    rules = [
        FormatRule((R("A1:A4"),), "cell", ">", ("$B$1",), make_format(bold=True)),
        FormatRule((R("A1:A4"),), "cell", "between", ("10", "30"), RED),
    ]
    wb.execute(SetConditional(sheet, rules))
    st = styles(wb.workbook, sheet)
    assert (0, 0) not in st
    assert st[(1, 0)] == {"bg": "#ffc7ce", "fg": "#9c0006"}
    assert st[(2, 0)] == {"bold": True, "bg": "#ffc7ce", "fg": "#9c0006"}
    # text compares greater than numbers, like in Excel
    assert st[(3, 0)] == {"bold": True}
    wb.undo()
    assert sheet.conditional == [] and styles(wb.workbook, sheet) == {}


def test_stop_if_true_and_text_and_formula_rules():
    wb, sheet = make({"A1": "Apple pie", "A2": "banana", "B1": "1", "B2": "2"})
    rules = [
        FormatRule(
            (R("A1:A2"),), "text", "contains", ("PIE",), make_format(italic=True), stop=True
        ),
        FormatRule((R("A1:A2"),), "text", "beginsWith", ("app",), make_format(bold=True)),
        # relative to the top-left cell A1: B1 for row 1, B2 for row 2
        FormatRule((R("A1:A2"),), "formula", "", ("B1>1",), make_format(underline=True)),
    ]
    wb.execute(SetConditional(sheet, rules))
    st = styles(wb.workbook, sheet)
    assert st[(0, 0)] == {"italic": True}
    assert st[(1, 0)] == {"underline": True}


def test_color_scale():
    wb, sheet = make({"A1": "0", "A2": "50", "A3": "100", "A4": "x"})
    wb.execute(
        SetConditional(sheet, [FormatRule((R("A1:A4"),), "scale", colors=("#000000", "#ffffff"))])
    )
    st = styles(wb.workbook, sheet)
    # text gets black or white for readability (also in dark mode)
    assert st[(0, 0)] == {"bg": "#000000", "fg": "#ffffff"}
    assert st[(2, 0)] == {"bg": "#ffffff", "fg": "#000000"}
    assert st[(1, 0)] == {"bg": "#808080", "fg": "#000000"} and (3, 0) not in st
    three = FormatRule((R("A1:A3"),), "scale", colors=("#ff0000", "#ffff00", "#00ff00"))
    wb.execute(SetConditional(sheet, [three]))
    assert styles(wb.workbook, sheet)[(1, 0)] == {"bg": "#ffff00", "fg": "#000000"}
    # an explicit text color of the cell is kept
    wb.execute(SetCells(sheet, {(1, 0): ("50", DEFAULT_STYLE.with_(fg="#1c71d8"))}))
    assert styles(wb.workbook, sheet)[(1, 0)] == {"bg": "#ffff00"}


def test_rules_follow_structure_changes():
    wb, sheet = make({"A1": "1", "B1": "2"})
    rule = FormatRule((R("A1:A5"),), "formula", "", ("A1>$B$1",), RED)
    wb.execute(SetConditional(sheet, [rule]))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    moved = sheet.conditional[0]
    assert moved.ranges == (R("A3:A7"),) and moved.values == ("A3>$B$3",)
    wb.execute(DeleteLines(sheet, Axis.COL, 1, 1))
    assert sheet.conditional[0].values == ("A3>#REF!",)
    wb.undo()
    wb.undo()
    assert sheet.conditional == [rule]
    wb.execute(MoveCells(sheet, R("B1"), sheet, 0, 3))
    assert sheet.conditional[0].values == ("A1>$D$1",)
    wb.undo()
    assert sheet.conditional == [rule]
    assert conditional_formatting.delete_lines([rule], Axis.ROW, 0, 5) == []


def test_native_roundtrip(tmp_path):
    wb, sheet = make({"A1": "1"})
    rules = [
        FormatRule((R("A1:A5"), R("C1:C5")), "cell", "<>", ('"x"',), RED, stop=True),
        FormatRule((R("B1:B9"),), "scale", colors=("#63be7b", "#ffeb84", "#f8696b")),
    ]
    wb.execute(SetConditional(sheet, rules))
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].conditional == rules


def test_xlsx_export_and_import(tmp_path):
    wb, sheet = make({"A1": "1"})
    rules = [
        FormatRule((R("A1:A5"),), "cell", "between", ("1", "$B$1"), RED, stop=True),
        FormatRule((R("B1:B5"),), "cell", ">", ("10",), make_format(bold=True, italic=True)),
        FormatRule((R("C1:C5"),), "text", "contains", ("ok",), make_format(fg="#26a269")),
        FormatRule(
            (R("D1:D5"), R("F1:F5")), "formula", "", ("MOD(ROW(),2)=0",), make_format(bg="#f6f5f4")
        ),
        FormatRule((R("E1:E5"),), "scale", colors=("#ffffff", "#63be7b")),
    ]
    wb.execute(SetConditional(sheet, rules))
    wb2, report = reload_xlsx(wb.workbook, tmp_path)
    assert wb2.workbook.sheets[0].conditional == rules and not report


def test_xlsx_round_trip_of_every_cell_operator(tmp_path):
    wb, sheet = make({"A1": "1"})
    rules = [
        FormatRule((Range(0, i, 4, i),), "cell", op, ("1", "2")[: 2 if "etween" in op else 1], RED)
        for i, op in enumerate(CELL_OPERATORS)
    ]
    wb.execute(SetConditional(sheet, rules))
    back, report = reload_xlsx(wb.workbook, tmp_path)
    assert back.workbook.sheets[0].conditional == rules and not report


def test_xlsx_import_from_openpyxl(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    ws.conditional_formatting.add(
        "A1:A10",
        CellIsRule(
            operator="greaterThan",
            formula=["5"],
            font=Font(color="FF9C0006"),
            fill=PatternFill(bgColor="FFFFC7CE"),
        ),
    )
    ws.conditional_formatting.add(
        "B1:B10", FormulaRule(formula=["_xlfn.ISFORMULA(B1)"], font=Font(b=True))
    )
    ws.conditional_formatting.add(
        "C1:C10",
        ColorScaleRule(
            start_type="min", start_color="FFFFFFFF", end_type="max", end_color="FF63BE7B"
        ),
    )
    ws.conditional_formatting.add(
        "D1:D10", DataBarRule(start_type="min", end_type="max", color="FF638EC6")
    )
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    rules = wb.workbook.sheets[0].conditional
    assert rules[0] == FormatRule((R("A1:A10"),), "cell", ">", ("5",), RED)
    assert rules[1].values == ("ISFORMULA(B1)",) and rules[1].changes() == {"bold": True}
    assert rules[2].colors == ("#ffffff", "#63be7b")
    assert dict(report.skipped)["conditional formats: data bars"] == 1


@pytest.mark.parametrize("text,formula", [
    ("5", "5"), (" 2.5 ", "2.5"), ("true", "TRUE"), ("abc", '"abc"'), ('say "hi"', '"say ""hi"""'),
    ("=A1*2", "A1*2"), ("1_0", '"1_0"'), ("inf", '"inf"'),
])  # fmt: skip
def test_value_formula(text, formula):
    from exqui.core.features.conditional_formatting import value_formula
    from exqui.core.text.localization import CANONICAL

    assert value_formula(text, CANONICAL) == formula


def test_value_formula_locale():
    from exqui.core.features.conditional_formatting import value_formula
    from exqui.core.text.localization import NumberLocale

    assert value_formula("2,5", NumberLocale(decimal=",", group=".")) == "2.5"


def test_color_scale_thresholds(tmp_path):
    from dataclasses import replace as dc_replace

    from exqui.core.editing.commands import SetConditional
    from exqui.core.features import conditional_formatting
    from helpers import make as make_book

    wb, sheet = make_book({f"A{i}": str(i * 10) for i in range(1, 11)})  # 10 … 100
    rule = FormatRule(
        (Range.parse("A1:A10"),),
        "scale",
        colors=("#000000", "#ffffff"),
        thresholds=(("num", "30"), ("percent", "50")),
    )
    assert conditional_formatting.is_valid(rule)
    assert not conditional_formatting.is_valid(
        dc_replace(rule, thresholds=(("num", "x"), ("max", "")))
    )
    assert conditional_formatting.threshold("percentile", "50", [1.0, 2.0, 3.0, 4.0]) == 2.5
    assert conditional_formatting.threshold("percent", "50", [10.0, 100.0]) == 55
    wb.execute(SetConditional(sheet, [rule]))
    evaluator = conditional_formatting.Evaluator(wb.workbook)
    styles = evaluator.styles(sheet, Range.parse("A1:A10"))
    assert styles[(0, 0)]["bg"] == "#000000"  # 10 below the first stop (30)
    assert styles[(9, 0)]["bg"] == "#ffffff"  # 100 above the second (55)
    assert styles[(3, 0)]["bg"] not in ("#000000", "#ffffff")  # 40 between
    back, report = reload_xlsx(wb.workbook, tmp_path)
    assert back.workbook.sheets[0].conditional[0].thresholds == rule.thresholds and not report


def test_rule_editing_round_trip():
    from exqui.core.text.localization import NumberLocale

    de = NumberLocale(",", ".", "dmy", ".")
    rng = (Range.parse("A1:A5"),)
    fmt = conditional_formatting.FORMATS[0]
    rule = conditional_formatting.rule_from_input(rng, "cell", "between", ["1,5", "Bonn"], fmt, de)
    assert rule.values == ("1.5", '"Bonn"')
    assert [conditional_formatting.value_text("cell", v, de) for v in rule.values] == [
        "1,5",
        "Bonn",
    ]
    assert (
        conditional_formatting.rule_from_input(rng, "cell", "between", ["1", " "], fmt, de) is None
    )
    assert (
        conditional_formatting.rule_from_input(rng, "cell", ">", ["1"], (), de) is None
    )  # no format
    formula = conditional_formatting.rule_from_input(rng, "formula", "", ["MOD(A1;2)=0"], fmt, de)
    assert formula.values == ("MOD(A1,2)=0",)
    assert conditional_formatting.value_text("formula", formula.values[0], de) == "=MOD(A1;2)=0"


def test_scale_thresholds_from_input():
    from exqui.core.text.localization import NumberLocale

    de = NumberLocale(",", ".", "dmy", ".")
    assert (
        conditional_formatting.parse_thresholds([("min", "x"), ("max", "")], de) == ()
    )  # defaults
    assert conditional_formatting.parse_thresholds([("num", "2,5"), ("max", "")], de) == (
        ("num", "2.5"),
        ("max", ""),
    )
    assert conditional_formatting.parse_thresholds([("num", "abc"), ("max", "")], de) is None


def test_evaluator_cache_is_bounded(monkeypatch):
    from exqui.core.text.localization import CANONICAL

    monkeypatch.setattr(conditional_formatting, "MAX_CACHED_MATCHES", 10)
    wb, sheet = make({"A1": "1"})
    rule = conditional_formatting.rule_from_input(
        (Range.parse("A1:A100"),), "cell", ">", ["0"], conditional_formatting.FORMATS[0], CANONICAL
    )
    wb.execute(SetConditional(sheet, [rule]))
    ev = Evaluator(wb.workbook)
    styles = ev.styles(sheet, Range.parse("A1:A100"))
    assert len(ev._cache) <= 10 and (0, 0) in styles  # results stay correct
