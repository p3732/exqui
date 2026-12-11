# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Dynamic arrays: spilling formula results, A1# and @."""

from exqui.core.base.address import Range
from exqui.core.base.values import NA, REF, SPILL
from exqui.core.editing.commands import SetMerges
from exqui.core.formula import parse_formula, to_formula
from helpers import make, put, val

R = Range.parse


def test_parse_and_print():
    for text in ("=A1#", "=SUM(Sheet2!B3#)", "=@A1:A3", "=@(A1:A3*2)", "=-@A1:A3"):
        assert to_formula(parse_formula(text)) == text
    assert to_formula(parse_formula("=A1#"), file_form=True) == "=ANCHORARRAY(A1)"
    assert to_formula(parse_formula("=@A1:A3"), file_form=True) == "=SINGLE(A1:A3)"


def test_legacy_formulas_from_files():
    from exqui.core.formula.legacy import from_file, to_legacy

    def legacy(text, dynamic=False):
        return to_formula(from_file(parse_formula(text), dynamic))

    assert legacy("=A1:A3*2") == "=@A1:A3*2"
    assert legacy("=SUM(A1:A3)+B1") == "=SUM(A1:A3)+B1"  # ranges -> unchanged
    # single value intersect -> marked
    assert legacy("=SUM(IF(A1:A3>2,1,0))") == "=SUM(IF(@A1:A3>2,1,0))"
    assert legacy("=VLOOKUP(A1:A2,B1:C9,2,FALSE)") == "=VLOOKUP(@A1:A2,B1:C9,2,FALSE)"
    assert legacy("=SUMPRODUCT((A1:A3>2)*1)") == "=SUMPRODUCT((A1:A3>2)*1)"
    assert legacy("=INDEX(A1:B3,2,0)") == "=@INDEX(A1:B3,2,0)"
    assert (
        legacy("=IF(A1,1,2)") == "=IF(A1,1,2)" and legacy("=IF(A1,B1:B3,0)") == "=@IF(A1,B1:B3,0)"
    )
    assert legacy("=Sales[Price]") == "=@Sales[Price]" and legacy("=[@Price]*2") == "=[@Price]*2"
    assert legacy("=ANCHORARRAY(A1)", dynamic=True) == "=A1#"
    assert (
        legacy("=SINGLE(A1:A3)+FILTER(B1:B3,C1:C3)", dynamic=True) == "=@A1:A3+FILTER(B1:B3,C1:C3)"
    )
    assert to_formula(to_legacy(parse_formula("=@A1:A3*2"))) == "=A1:A3*2"


def test_range_spills():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "3", "C1": "=A1:A3*10"})
    assert [val(sheet, f"C{i}") for i in (1, 2, 3)] == [10, 20, 30]
    assert sheet.cell(1, 2) is None  # spilled values are no cells
    assert sheet.spills[(0, 2)].area == R("C1:C3")
    assert sheet.extent() == (3, 3)
    put(wb, sheet, {"A2": "5"})
    assert val(sheet, "C2") == 50


def test_readers_follow_the_spill():
    wb, sheet = make({"A1": "1", "A2": "2", "C1": "=A1:A2", "E1": "=C2*2", "F1": "=SUM(C1#)"})
    assert val(sheet, "E1") == 4 and val(sheet, "F1") == 3
    put(wb, sheet, {"A3": "3", "C1": "=A1:A3"})  # grows: C3 newly covered
    put(wb, sheet, {"E2": "=C3"})
    assert val(sheet, "E2") == 3 and val(sheet, "F1") == 6
    put(wb, sheet, {"A3": "4"})
    assert val(sheet, "E2") == 4 and val(sheet, "F1") == 7
    put(wb, sheet, {"C1": "=A1"})  # no longer an array
    assert val(sheet, "E2") == 0 and val(sheet, "F1") == REF  # C1# without spill


def test_blocked_spill():
    wb, sheet = make({"A1": "1", "A2": "2", "C1": "=A1:A2", "C2": "x"})
    assert val(sheet, "C1") == SPILL and (0, 2) in sheet.blocked_spills
    put(wb, sheet, {"C2": ""})  # freed: the formula spills again
    assert val(sheet, "C1") == 1 and val(sheet, "C2") == 2
    put(wb, sheet, {"C2": "y"})
    assert val(sheet, "C1") == SPILL and val(sheet, "C2") == "y"
    wb.undo()
    assert val(sheet, "C2") == 2


def test_spills_do_not_overlap():
    wb, sheet = make({"A1": "1", "A2": "2", "C1": "=A1:A2", "D1": "x"})
    put(wb, sheet, {"D1": "", "C2": ""})
    put(wb, sheet, {"B2": "={1,2}"})  # would cover C2, spilled by C1
    assert val(sheet, "B2") == SPILL
    put(wb, sheet, {"C1": ""})  # C2 is free now
    assert val(sheet, "B2") == 1 and val(sheet, "C2") == 2


def test_merges_and_sheet_edge_block():
    wb, sheet = make({"A1": "=SEQUENCE(3)"})
    wb.execute(SetMerges(sheet, [R("A2:B2")]))
    assert val(sheet, "A1") == SPILL
    wb.undo()
    assert val(sheet, "A3") == 3
    put(wb, sheet, {"A1048575": "={1;2;3}"})
    assert val(sheet, "A1048575") == SPILL


def test_single_and_whole_columns():
    wb, sheet = make({"A1": "1", "A2": "2", "A3": "3", "B2": "=@A1:A3", "C1": "=SUM(A:A)"})
    assert val(sheet, "B2") == 2 and (1, 1) not in sheet.spills
    assert val(sheet, "C1") == 6
    put(wb, sheet, {"D1": "=A:A"})  # only the used part spills
    assert sheet.spills[(0, 3)].area == R("D1:D3")


def test_structure_changes_recompute():
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import InsertLines

    wb, sheet = make({"A1": "1", "A2": "2", "C1": "=A1:A2"})
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert val(sheet, "C2") == 1 and val(sheet, "C3") == 2 and val(sheet, "C1") is None


def test_array_functions():
    _wb, sheet = make({
        "A1": "b", "A2": "a", "A3": "c", "A4": "a", "B1": "2", "B2": "1", "B3": "3", "B4": "1",
        "D1": "=SEQUENCE(2,3,10,5)",
        "D4": "=FILTER(A1:B4,B1:B4>1)",
        "D7": '=FILTER(A1:A4,B1:B4>9,"none")',
        "D8": "=FILTER(A1:A4,B1:B4>9)",
        "F4": "=SORT(A1:B4,2,-1)",
        "H4": "=SORTBY(A1:A4,B1:B4,1)",
        "J1": "=UNIQUE(A1:A4)",
        "K1": "=UNIQUE(A1:A4,,TRUE)",
        "L1": '=TEXTSPLIT("a,b;c",",",";")',
        "L4": "=TRANSPOSE(A1:A3)",
        "L6": "=VSTACK(A1:A2,{1,2})",
        "P1": "=HSTACK(B1:B2,B3)",
        "R1": "=SUM(SEQUENCE(4))",
    })  # fmt: skip
    assert [val(sheet, c) for c in ("D1", "E1", "F1", "D2", "F2")] == [10, 15, 20, 25, 35]
    assert [val(sheet, c) for c in ("D4", "E4", "D5", "E5")] == ["b", 2, "c", 3]
    assert val(sheet, "D7") == "none" and str(val(sheet, "D8")) == "#CALC!"
    assert [val(sheet, f"F{r}") for r in (4, 5, 6, 7)] == ["c", "b", "a", "a"]  # stable
    assert [val(sheet, f"H{r}") for r in (4, 5, 6, 7)] == ["a", "a", "b", "c"]
    assert [val(sheet, f"J{r}") for r in (1, 2, 3)] == ["b", "a", "c"] and val(sheet, "J4") is None
    assert [val(sheet, f"K{r}") for r in (1, 2)] == ["b", "c"]
    assert [val(sheet, c) for c in ("L1", "M1", "L2", "M2")] == ["a", "b", "c", NA]
    assert [val(sheet, c) for c in ("L4", "M4", "N4")] == ["b", "a", "c"]
    assert [val(sheet, c) for c in ("L6", "M6", "L7", "L8", "M8")] == ["b", NA, "a", 1, 2]
    assert [val(sheet, c) for c in ("P1", "Q1", "P2", "Q2")] == [2, 3, 1, NA]
    assert val(sheet, "R1") == 10


def test_blanks_spill_as_zero():
    _wb, sheet = make({"A1": "1", "A3": "3", "C1": "=A1:A3"})
    assert val(sheet, "C2") == 0


def test_copy_navigation_and_overflow_see_spilled_cells():
    from exqui.core.editing import navigation
    from exqui.core.editing.clipboard import copy_block

    _wb, sheet = make({"A1": "=SEQUENCE(3)", "B1": '={"x";"y"}'})
    block = copy_block(sheet, R("A1:B3"))
    assert block.cells[0][0].raw == "=SEQUENCE(3)"  # the formula itself
    assert block.cells[1][0].raw == "2" and block.cells[1][1].raw == "y"  # values
    assert block.text.splitlines()[1] == "2\ty"
    assert navigation.jump_to_data_edge(sheet, 0, 0, 1, 0) == (2, 0)
    assert navigation.current_region(sheet, 0, 0) == R("A1:B3")
    assert sheet.filled(2, 0) and not sheet.filled(3, 0)


def test_search_sort_and_autofill_see_spilled_values():
    import pytest
    from exqui.core.editing import search, sheet_ops
    from exqui.core.editing.search import SearchOptions
    from exqui.core.editing.sorting import SortKey

    wb, sheet = make({"A1": "=SEQUENCE(3)", "C1": "2"})
    values = SearchOptions(in_values=True, all_sheets=False)
    assert search.find_all(wb.workbook, "2", values, sheet) == [(sheet, 0, 2), (sheet, 1, 0)]
    contents = SearchOptions(all_sheets=False)
    assert search.find_all(wb.workbook, "2", contents, sheet) == [(sheet, 0, 2)]  # no content there
    wb.execute(sheet_ops.autofill(sheet, R("A2:A3"), R("A2:A5")))  # 2, 3 -> 4, 5
    assert [val(sheet, f"A{r}") for r in (4, 5)] == [4, 5]
    target = sheet_ops.SortTarget(R("A1:A3"), None)
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.sort(sheet, target, [SortKey(0, True)])


def test_single_value_functions_lift_over_arrays():
    from exqui.core.base.values import CellError

    _wb, sheet = make({
        "A1": "-1", "A2": "2", "A3": "-3", "B1": "x", "B2": "y",
        "D1": "=ABS(A1:A3)",
        "E1": "=SUM(ABS(A1:A3))",
        "F1": "=UPPER(B1:B2)",
        "G1": "=ROUND(A1:A3/3,{0,1})",  # both arguments lift: 3 × 2 results
        "J1": "=ISERROR(1/(A1:A3+1))",
        "K1": "=@ABS(A1:A3)",  # legacy: implicit intersection keeps one value
        "L1": "=VLOOKUP(B1:B2,M1:N2,2,FALSE)", "M1": "x", "N1": "10", "M2": "y", "N2": "20",
    })  # fmt: skip
    assert [val(sheet, f"D{i}") for i in (1, 2, 3)] == [1, 2, 3]
    assert val(sheet, "E1") == 6
    assert [val(sheet, "F1"), val(sheet, "F2")] == ["X", "Y"]
    assert [val(sheet, c) for c in ("G1", "H1", "G3", "H3")] == [0, -0.3, -1, -1.0]
    assert [val(sheet, f"J{i}") for i in (1, 2, 3)] == [True, False, False]
    assert val(sheet, "K1") == 1 and val(sheet, "K2") in (None, 0)
    assert [val(sheet, "L1"), val(sheet, "L2")] == [10, 20]
    assert not any(isinstance(val(sheet, f"D{i}"), CellError) for i in (1, 2, 3))


def test_name_spill_reference():
    from exqui.core.editing.commands import SetName
    from exqui.core.model.names import parse_definition

    wb, sheet = make({"A1": "=SEQUENCE(3)"})
    wb.execute(SetName("Seq", parse_definition("=Sheet1!$A$1", "Sheet1")))
    wb.execute(SetName("Two", parse_definition("=Sheet1!$A$1:$A$2", "Sheet1")))
    put(wb, sheet, {"C1": "=SUM(Seq#)", "D1": "=Seq#*10", "E1": "=Two#", "F1": "=Nope#"})
    assert val(sheet, "C1") == 6 and [val(sheet, f"D{i}") for i in (1, 2, 3)] == [10, 20, 30]
    assert val(sheet, "E1") == REF
    from exqui.core.base.values import NAME

    assert val(sheet, "F1") == NAME
    assert to_formula(parse_formula("=SUM(Seq#)")) == "=SUM(Seq#)"
    assert to_formula(parse_formula("=Seq#"), file_form=True) == "=ANCHORARRAY(Seq)"
    put(wb, sheet, {"A1": "=SEQUENCE(4)"})  # the reader follows the grown spill
    assert val(sheet, "C1") == 10
