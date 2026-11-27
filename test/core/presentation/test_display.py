# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cells as displayed: stored style + table look + conditional formatting."""

from exqui.core.base.address import Range
from exqui.core.editing import table_ops
from exqui.core.editing.commands import SetConditional, SetMerges
from exqui.core.features.conditional_formatting import Evaluator
from exqui.core.model.format_rule import FormatRule, make_format
from exqui.core.presentation import display
from helpers import make

R = Range.parse


def table_sheet():
    wb, sheet = make({"A1": "Item", "B1": "Qty", "A2": "x", "B2": "5", "A3": "y", "B3": "7"})
    wb.execute(table_ops.create_table(wb.workbook, sheet, R("A1:B3"))[0])
    return wb, sheet


def test_table_header_bold_and_conditional_wins():
    wb, sheet = table_sheet()
    wb.execute(
        SetConditional(
            sheet,
            [
                FormatRule(
                    (R("A1:B3"),), "cell", ">", ("6",), make_format(bold=False, bg="#ff0000")
                ),
                FormatRule((R("D1:D2"),), "formula", "", ("TRUE",), make_format(bg="#00ff00")),
            ],
        )
    )
    cf = Evaluator(wb.workbook)
    shown = {(r, c): cell for r, c, cell in display.region(sheet, R("A1:D3"), cf).cells}
    assert shown[(0, 0)].style.bold and not shown[(1, 0)].style.bold
    assert shown[(2, 1)].style.bg == "#ff0000"
    assert shown[(0, 3)].style.bg == "#00ff00" and shown[(0, 3)].value is None  # empty, bg only
    assert (0, 2) not in shown
    # without an evaluator the table look stays
    assert display.cell(sheet, 0, 1, None).style.bold
    assert display.cell(sheet, 2, 1, None).style.bg != "#ff0000"


def test_merge_anchor_outside_region_is_styled():
    """Gets the table look and conditional formats."""
    wb, sheet = table_sheet()
    wb.execute(SetMerges(sheet, [R("A1:B1")]))
    wb.execute(
        SetConditional(
            sheet,
            [
                FormatRule((R("A1"),), "formula", "", ("TRUE",), make_format(italic=True)),
            ],
        )
    )
    shown = display.region(sheet, R("B1:B3"), Evaluator(wb.workbook))
    assert shown.merges == [R("A1:B1")] and shown.merged == {(0, 1)}
    anchor = shown.anchors[R("A1:B1")]
    assert anchor.value == "Item" and anchor.style.bold and anchor.style.italic
    inside = display.region(sheet, R("A1:B3"), Evaluator(wb.workbook)).anchors[R("A1:B1")]
    assert inside == anchor
