# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Scenarios: model, showing, summary report, files."""

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import book_ops
from exqui.core.editing.commands import DeleteLines, InsertLines, SetScenarios
from exqui.core.features import scenarios
from exqui.core.fileio import xlsx_io
from exqui.core.model.scenario import Scenario
from exqui.core.text.localization import NumberLocale
from helpers import make, raw, reload_native, reload_xlsx, val

DE = NumberLocale(",", ".", "dmy", ".")


def model():
    """Price B1, amount B2, total B3 = B1*B2; two scenarios for B1:B2."""
    wb, sheet = make({"A1": "Price", "B1": "10", "B2": "3", "B3": "=B1*B2"})
    best = Scenario("Best", (((0, 1), "12"), ((1, 1), "5")), comment="optimistic")
    worst = Scenario("Worst", (((0, 1), "8"), ((1, 1), "1")))
    wb.execute(SetScenarios(sheet, [best, worst]))
    return wb, sheet


def test_parse_cells_and_values():
    assert scenarios.parse_cells("B2:B3, $D$7; B2") == [(1, 1), (2, 1), (6, 3)]
    with pytest.raises(ValueError):
        scenarios.parse_cells("A1:A40")  # more than 32 cells
    with pytest.raises(ValueError):
        scenarios.parse_cells(" ")
    assert scenarios.parse_value("2,5", DE) == "2.5"
    with pytest.raises(ValueError):
        scenarios.parse_value("=A1*2")  # constants only
    assert scenarios.cells_text([(1, 1), (6, 3)]) == "B2, D7"


def test_name_problems():
    _wb, sheet = model()
    best = sheet.scenarios[0]
    assert "empty" in scenarios.name_problem(sheet.scenarios, " ")
    assert "already" in scenarios.name_problem(sheet.scenarios, "best")
    assert scenarios.name_problem(sheet.scenarios, "Best", editing=best) is None


def test_show_is_undoable():
    wb, sheet = model()
    wb.execute(book_ops.show_scenario(sheet, sheet.scenarios[0]))
    assert val(sheet, "B3") == 60
    wb.undo()
    assert val(sheet, "B3") == 30 and raw(sheet, "B1") == "10"


def test_input_cells_follow_rows_and_columns():
    wb, sheet = model()
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    assert sheet.scenarios[0].positions == [(2, 1), (3, 1)]
    wb.execute(DeleteLines(sheet, Axis.ROW, 2, 1))  # the price row
    assert sheet.scenarios[0].positions == [(2, 1)]
    wb.execute(DeleteLines(sheet, Axis.COL, 1, 1))  # all input cells gone
    assert sheet.scenarios == []
    wb.undo()
    wb.undo()
    wb.undo()
    assert sheet.scenarios[0].positions == [(0, 1), (1, 1)]


def test_summary_report():
    wb, sheet = model()
    command, report = book_ops.scenario_summary(wb, sheet, sheet.scenarios, [(sheet, 2, 2 - 1)])
    wb.execute(command)
    assert wb.workbook.sheets[1] is report
    rows = {r: [report.value(r, c) for c in range(5)] for r in range(7)}
    assert rows[1][2:5] == ["Current Values", "Best", "Worst"]
    assert rows[3] == [None, "B1", 10, 12, 8]
    assert rows[4] == [None, "B2", 3, 5, 1]
    assert rows[6] == [None, "B3", 30, 60, 8]  # results under each scenario
    assert val(sheet, "B3") == 30 and not wb.history.can_redo  # sheet untouched
    wb.undo()
    assert len(wb.workbook.sheets) == 1


def test_native_and_xlsx_round_trip(tmp_path):
    wb, sheet = model()
    sheet.scenarios = [*sheet.scenarios, Scenario("Text", (((0, 0), "abc"),), hidden=True)]
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].scenarios == sheet.scenarios
    loaded = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0].scenarios
    assert loaded == sheet.scenarios


def test_xlsx_scenarios_before_later_elements(tmp_path):
    """<scenarios> must precede <autoFilter>, <mergeCells> etc."""
    import zipfile

    wb, sheet = model()
    sheet.merges = [Range.parse("D1:E1")]
    xpath = tmp_path / "m.xlsx"
    xlsx_io.save(wb.workbook, str(xpath))
    xml = zipfile.ZipFile(xpath).read("xl/worksheets/sheet1.xml").decode()
    assert xml.index("<scenarios>") < xml.index("<mergeCells")
