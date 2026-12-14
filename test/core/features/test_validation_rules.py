# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Data validation: checks, list sources, invalid cells, user text."""

import pytest
from exqui.core.base.address import Range
from exqui.core.base.values import CellError, FormulaError
from exqui.core.editing.commands import SetValidation
from exqui.core.features import validation
from exqui.core.model.validation_rule import ValidationKind, ValidationRule
from exqui.core.text.localization import NumberLocale
from helpers import make

R = Range.parse
NA = CellError("#N/A")
A1 = (R("A1"),)


def rule(kind, op="between", values=(), ranges=A1, **kw):
    return ValidationRule(ranges, kind, op, values, **kw)


def with_rules(cells, *rules):
    doc, sheet = make(cells)
    doc.execute(SetValidation(sheet, list(rules)))
    return doc.workbook, sheet


def check(r, value, cells=None, at="A1"):
    wb, sheet = with_rules(cells or {})
    pos = R(at)
    return validation.check(wb, sheet, r, pos.top, pos.left, value)


def items(src, cells=None):
    wb, sheet = with_rules(cells or {})
    return [
        (i.value, i.raw)
        for i in validation.list_items(wb, sheet, rule("list", values=(src,)), 0, 0)
    ]


# is_valid, bound_count


@pytest.mark.parametrize(
    ("r", "valid"),
    [
        (rule("any"), True),
        (rule("whole", ">", ("1",)), True),
        (rule("whole", "between", ("1", "5")), True),
        (rule("list", values=('"a,b"',)), True),
        (rule("custom", values=("A1>0",)), True),
        (rule("whole", ">", ("1",), ranges=()), False),  # no ranges
        (rule("color", values=("1",)), False),  # unknown kind
        (rule("whole", ">", ("1",), severity="fatal"), False),  # unknown severity
        (rule("whole", "~", ("1",)), False),  # unknown operator
        (rule("list", "~", ('"a"',)), True),  # operator only matters for bounds
        (rule("whole", "between", ("1",)), False),  # second bound missing
        (rule("custom"), False),  # formula missing
        (rule("whole", ">", ("1+",)), False),  # unparsable
        (rule("whole", ">", ("1", "1+")), True),  # extra value ignored
    ],
)  # fmt: skip
def test_is_valid(r, valid):
    assert validation.is_valid(r) is valid


@pytest.mark.parametrize(
    ("r", "count"),
    [
        (rule("any"), 0),
        (rule("list"), 1),
        (rule("custom"), 1),
        (rule("length", ">"), 1),
        (rule("date", "between"), 2),
        (rule("time", "notBetween"), 2),
    ],
)  # fmt: skip
def test_bound_count(r, count):
    assert validation.bound_count(r) == count


# rule_at, rules_in


def test_rule_at_and_rules_in():
    first = rule("whole", ">", ("0",), ranges=(R("A1:B2"), R("D1")))
    second = rule("custom", values=("TRUE",), ranges=(R("B2:C3"),))
    wb, sheet = with_rules({}, first, second)
    assert validation.rule_at(sheet, 0, 3) == first  # second range
    assert validation.rule_at(sheet, 1, 1) == first  # first rule wins on overlap
    assert validation.rule_at(sheet, 2, 2) == second
    assert validation.rule_at(sheet, 5, 5) is None
    assert validation.rules_in(sheet, R("C1:D1")) == [first]
    assert validation.rules_in(sheet, R("A1:E5")) == [first, second]
    assert validation.rules_in(sheet, R("E1:F9")) == []


# check


def test_any_accepts_everything():
    assert check(rule("any"), NA) and check(rule("any"), None)


@pytest.mark.parametrize("ignore", [True, False])
@pytest.mark.parametrize("value", [None, ""])
def test_blank_follows_ignore_blank(ignore, value):
    assert check(rule("whole", ">", ("0",), ignore_blank=ignore), value) is ignore


def test_error_values_are_invalid():
    assert not check(rule("custom", values=("TRUE",)), NA)


@pytest.mark.parametrize(
    ("r", "value", "ok"),
    [
        (rule("whole", "=", ("3",)), 3, True),
        (rule("whole", "=", ("3",)), 3.5, False),  # not whole
        (rule("decimal", "=", ("3",)), True, False),  # booleans aren't numbers
        (rule("decimal", ">", ("0",)), "5", False),  # text isn't a number
        (rule("time", ">=", ("0",)), 0.5, True),
        (rule("time", ">=", ("0",)), 1.0, False),  # a whole day is no time
        (rule("time", ">=", ("0",)), -0.25, False),
        (rule("length", "=", ("4",)), 1234, True),  # length of the shown text
        (rule("length", "=", ("4",)), True, True),  # "TRUE"
        (rule("decimal", "between", ("5", "1")), 3, True),  # bounds in any order
        (rule("decimal", "notBetween", ("5", "1")), 3, False),
        (rule("decimal", "notBetween", ("1", "5")), 6, True),
        (rule("decimal", "<>", ("1",)), 2, True),
        (rule("decimal", "<", ("1",)), 1, False),
        (rule("decimal", ">=", ("1",)), 1, True),
        (rule("decimal", "<=", ("1",)), 1.5, False),
    ],
)  # fmt: skip
def test_bounded_kinds(r, value, ok):
    assert check(r, value) is ok


@pytest.mark.parametrize(
    "bound",
    [
        '"x"',  # text
        "TRUE",  # boolean
        "1/0",  # error result
        "#N/A",
        "1+",  # unparsable
    ],
)
def test_bounds_that_are_no_numbers_reject_everything(bound):
    assert not check(rule("decimal", ">", (bound,)), 5)


def test_empty_bound_cell_accepts_anything():  # as in Excel
    assert check(rule("decimal", ">", ("B1",)), -1)
    assert check(rule("whole", "between", ("B1", "10")), -1)
    assert check(rule("whole", "between", ("B1", "10")), 11)
    assert not check(rule("whole", "between", ("B1", "10")), 1.5)  # still whole numbers


def test_missing_bound_rejects():
    assert not check(rule("decimal", "between", ("1",)), 5)


def test_custom_formula_errors_reject():
    assert not check(rule("custom", values=("1/0",)), 5)
    assert not check(rule("custom", values=("1+",)), 5)


def test_custom_sees_the_candidate_over_an_existing_value():
    wb, sheet = with_rules({"A1": "1"})
    r = rule("custom", values=("A1>5",))
    assert validation.check(wb, sheet, r, 0, 0, 7)
    assert not validation.check(wb, sheet, r, 0, 0, 3)
    assert sheet.value(0, 0) == 1  # restored


def test_custom_candidate_is_removed_after_an_error():
    wb, sheet = with_rules({})
    assert not validation.check(wb, sheet, rule("custom", values=("1+",)), 0, 0, 7)
    assert sheet.cell(0, 0) is None


def test_list_check_compares_typed_and_stored_values():
    r = rule("list", values=('"1,yes,TRUE"',))
    assert check(r, 1.0) and check(r, "YES") and check(r, True)
    assert not check(r, 2.0) and not check(r, "no")


# same_value


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("3", 3.0, True),  # text typed as a number
        (3.0, "3", True),
        ("3", "3.0", False),  # both text
        ("TRUE", True, True),
        ("abc", 0.0, False),
        (NA, 1.0, False),  # errors never match
        (1.0, NA, False),
        (NA, NA, False),
    ],
)  # fmt: skip
def test_same_value(a, b, same):
    assert validation.same_value(a, b) is same


# list_items


def test_list_from_an_array():
    assert items('{1,2;"",3}') == [(1.0, "1"), (2.0, "2"), (3.0, "3")]


def test_list_from_an_array_skips_errors():
    assert items("{1,#N/A,TRUE}") == [(1.0, "1"), (True, "TRUE")]


def test_list_from_several_ranges():
    cells = {"C1": "a", "C2": "TRUE", "D1": "x"}
    assert items("($C$1:$C$2,$D$1)", cells) == [("a", "a"), (True, "TRUE"), ("x", "x")]


def test_list_from_a_scalar_formula():
    assert items("1+1") == [(2.0, "2")]


def test_list_from_a_range_skips_empty_text_and_errors():
    cells = {"C1": '=""', "C2": "=1/0", "C3": "b", "C5": "'007"}
    assert items("$C$1:$C$9", cells) == [("b", "b"), ("007", "'007")]


def test_list_from_a_whole_column_stops_at_the_used_part():
    assert items("$C:$C", {"C1": "a", "C3": "b"}) == [("a", "a"), ("b", "b")]


def test_list_raw_keeps_text_as_text():
    cells = {"C1": "'TRUE", "C2": "'1", "C3": "'''x", "C4": "TRUE"}
    assert items("$C$1:$C$4", cells) == [
        ("TRUE", "'TRUE"),
        ("1", "'1"),
        ("''x", "'''x"),
        (True, "TRUE"),
    ]


@pytest.mark.parametrize("src", ["1/0", "#REF!", "1+", ""])
def test_list_from_errors_or_bad_formulas_is_empty(src):
    assert items(src) == []


def test_list_needs_a_list_rule_with_a_source():
    wb, sheet = with_rules({})
    assert validation.list_items(wb, sheet, rule("list"), 0, 0) == []
    assert validation.list_items(wb, sheet, rule("custom", values=('"a"',)), 0, 0) == []


def test_literal_list_skips_empty_items():
    assert items('" a ,, b ,"') == [("a", "a"), ("b", "b")]


@pytest.mark.parametrize(
    ("src", "cells"),
    [
        ('"a,b,c"', {}),
        ("$C$1:$C$3", {"C1": "a", "C2": "b", "C3": "c"}),
        ("{1,2,3}", {}),
    ],
)
def test_list_limit(monkeypatch, src, cells):
    monkeypatch.setattr(validation, "LIST_LIMIT", 2)
    assert len(items(src, cells)) == 2


def test_list_evaluation_exceptions(monkeypatch):
    wb, sheet = with_rules({})
    r = rule("list", values=("C1:C2",))

    def raising(error):
        def evaluate_node(tree, ctx):
            raise error

        return evaluate_node

    monkeypatch.setattr(validation, "evaluate_node", raising(FormulaError(NA)))
    assert validation._evaluate_at(wb, sheet, r, 0, 0, 0, scalar_only=False) is NA
    monkeypatch.setattr(validation, "evaluate_node", raising(RecursionError()))
    assert validation._evaluate_at(wb, sheet, r, 0, 0, 0, scalar_only=False) is None
    assert validation.list_items(wb, sheet, r, 0, 0) == []


# violation


def test_violation_without_rule_or_for_any():
    wb, sheet = with_rules({}, rule("any", ranges=(R("B1"),)))
    assert validation.violation(wb, sheet, 0, 0, "x") is None
    assert validation.violation(wb, sheet, 0, 1, "x") is None


def test_violation_of_an_unparsable_formula_is_left_to_the_editor():
    r = rule("whole", ">", ("0",))
    wb, sheet = with_rules({}, r)
    assert validation.violation(wb, sheet, 0, 0, "=1+") is None
    assert validation.violation(wb, sheet, 0, 0, "=-1") == r
    assert validation.violation(wb, sheet, 0, 0, "-1") == r


# invalid_cells


def test_invalid_cells_of_an_empty_sheet():
    wb, sheet = with_rules({}, rule("whole", ">", ("0",), ranges=(R("A1:A9"),)))
    assert validation.invalid_cells(wb, sheet) == []


def test_invalid_cells():
    cells = {"A1": "1", "A2": "-1", "A3": "x", "A5": "-2", "B1": "-5", "C1": "-1"}
    wb, sheet = with_rules(
        cells,
        rule("whole", ">", ("0",), ranges=(R("A1:A9"), R("C1"))),
        rule("any", ranges=(R("B1:B9"),)),  # no restriction
    )
    assert validation.invalid_cells(wb, sheet) == [(0, 2), (1, 0), (2, 0), (4, 0)]
    assert validation.invalid_cells(wb, sheet, R("A1:A3")) == [(1, 0), (2, 0)]
    assert validation.invalid_cells(wb, sheet, R("C1:D5")) == [(0, 2)]
    assert validation.invalid_cells(wb, sheet, R("E1:F5")) == []  # inside the sheet's extent
    assert validation.invalid_cells(wb, sheet, R("Z100")) == []  # outside it


def test_invalid_cells_skip_empty_text_and_overlapped_parts():
    first = rule("whole", ">", ("0",), ranges=(R("A1:A2"),))
    second = rule("whole", "<", ("0",), ranges=(R("A1:A4"),))  # A1:A2 belong to first
    wb, sheet = with_rules({"A1": "5", "A2": '=""', "A3": "-1", "A4": "3"}, first, second)
    assert validation.invalid_cells(wb, sheet) == [(3, 0)]


def test_invalid_cells_limit(monkeypatch):
    monkeypatch.setattr(validation, "INVALID_LIMIT", 2)
    cells = {f"A{i}": "-1" for i in range(1, 6)}
    wb, sheet = with_rules(cells, rule("whole", ">", ("0",), ranges=(R("A1:A9"),)))
    assert validation.invalid_cells(wb, sheet) == [(0, 0), (1, 0)]


# error_texts


def test_error_texts():
    assert validation.error_texts(rule("any")) == (
        "Invalid Value",
        "The value doesn’t match the data validation rules for this cell.",
    )
    custom = rule("any", error_title="Oops", error="Only numbers")
    assert validation.error_texts(custom) == ("Oops", "Only numbers")


# user text


EN = NumberLocale()


def test_shift_values_without_shift_is_unchanged():
    values = ("A1>0",)
    assert validation.shift_values(values, 0, 0) is values


@pytest.mark.parametrize(
    ("kind", "text", "shown"),
    [
        ("decimal", "1+", "=1+"),  # unparsable: shown as written
        ("time", "0.5", "12:00"),
        ("time", "0.500011574074074", "12:00:01"),
        ("time", "1.5", "1.5"),  # not a time of day
        ("date", "1.5", "1.5"),  # not a whole day
        ("decimal", "A1*2", "=A1*2"),
        ("list", "$C$1:$C$3", "=$C$1:$C$3"),
        ("custom", '"a"', '="a"'),
    ],
)  # fmt: skip
def test_value_text(kind, text, shown):
    assert validation.value_text(ValidationKind(kind), text, EN) == shown


@pytest.mark.parametrize(
    ("kind", "text", "canonical"),
    [
        ("decimal", "=A1*2", "A1*2"),
        ("custom", "  A1>0 ", "A1>0"),
        ("list", 'a, "b"', '"a,""b"""'),  # quotes doubled
        ("decimal", "-2.5", "-2.5"),
    ],
)  # fmt: skip
def test_parse_value(kind, text, canonical):
    assert validation.parse_value(ValidationKind(kind), text, EN) == canonical


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("decimal", ""),
        ("decimal", "="),  # empty formula
        ("decimal", " = "),
        ("decimal", "=1+"),  # unparsable formula
        ("custom", "1+"),
        ("list", ", ,"),  # no items
        ("decimal", "TRUE"),  # booleans aren't numbers
        ("decimal", "abc"),
    ],
)  # fmt: skip
def test_parse_value_errors(kind, text):
    with pytest.raises(ValueError):
        validation.parse_value(ValidationKind(kind), text, EN)


@pytest.mark.parametrize(
    ("value", "ok"),
    [("Banana", True), (" Banana ", True), ("BANANA", True), ("Ban ana", False), ("x", False)],
)
def test_list_ignores_case_and_outer_spaces(value, ok):  # as in Excel
    assert check(rule("list", values=('"Apple,Banana"',)), value) is ok
