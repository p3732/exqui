# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formulas Excel refuses as input although they parse."""

import pytest
from exqui.core.editing import sheet_ops
from exqui.core.formula import ParseError, parse_formula
from exqui.core.formula.excel_compat import check
from exqui.core.model.chart import Chart
from exqui.core.model.sheet import Sheet
from helpers import make, raw

REFUSED = (
    "=COUNTIF(1,1)",
    "=COUNTBLANK(1)",
    '=SUMIF({1,2,3},">1")',
    '=SUMIF(A1:A3,">1",5)',
    '=AVERAGEIF("x",1)',
    '=COUNTIFS(A1:A3,">0",-(2),1)',
    '=SUMIFS(1,A1:A3,">0")',
    '=MAXIFS(A1:A3,A1:A3,">0",TRUE,1)',
    "=_xlfn.IFS(TRUE,1,FALSE)",
    "=IFS(TRUE)",
    "=SUM(IFS(TRUE,1,FALSE),1)",
)

ACCEPTED = (
    "=COUNTIF(A1:A3,1)",
    "=COUNTIF(Data,1)",  # a name may be a range
    "=COUNTIF(OFFSET(A1,0,0,3),1)",
    '=SUMIF(A1:A3,">1",B1:B3)',
    '=COUNTIFS(A1:A3,">0",B1:B3,1)',
    '=SUMIFS(C1:C3,A1:A3,">0",B1:B3,1)',
    "=IFS(TRUE,1,FALSE,2)",
    "=SUM(1,2)",
    "=First!A1+SUM(First:Last!A1)",  # spans Chart1
)


@pytest.mark.parametrize("formula", REFUSED)
def test_refused(formula):
    with pytest.raises(ParseError):
        check(parse_formula(formula))


@pytest.mark.parametrize("formula", ACCEPTED)
def test_accepted(formula):
    check(parse_formula(formula), frozenset({"chart1"}))


@pytest.mark.parametrize(
    "formula", ("=Chart1!A1", "=SUM(chart1!A1:A3)", "=SUM(First:Chart1!A1)", "=ISREF(Chart1!A1)")
)
def test_chart_sheet_reference_refused(formula):
    with pytest.raises(ParseError, match="Chart1|chart1"):
        check(parse_formula(formula), frozenset({"chart1"}))


def test_typed_input_refused_but_file_content_kept():
    doc, sheet = make({"A1": "=COUNTIF(1,1)"})  # as from a file
    assert raw(sheet, "A1") == "=COUNTIF(1,1)"
    with pytest.raises(ParseError):
        sheet_ops.cell_input(sheet, 0, 1, "=COUNTIF(1,1)")
    chart = Sheet("Chart1")
    chart.chart = Chart()
    doc.workbook.sheets.append(chart)
    with pytest.raises(ParseError):
        sheet_ops.cell_input(sheet, 0, 1, "=Chart1!A1", wb=doc.workbook)
    assert sheet_ops.cell_input(sheet, 0, 1, "=Chart1!A1") is not None  # no wb
