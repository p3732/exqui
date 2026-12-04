# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Defined names: definition parsing, relative areas, shifting, range lookup."""

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing.commands import InsertLines, SetName
from exqui.core.fileio import xlsx_io
from exqui.core.formula import refshift, to_formula
from exqui.core.model.names import (
    DefinedName,
    definition_text,
    name_range,
    parse_definition,
    parse_qualified,
    shift_relative_name,
)
from helpers import make, open_xlsx, put, reload_native, val

R = Range.parse


def defined(text, row=0, col=0):
    return DefinedName("N", parse_definition(text, "Sheet1", row, col))


@pytest.mark.parametrize(
    ("text", "is_range"),
    [("A1", True), ("A1:B2", True), ("1", False), ("A1+1", False)],
)  # fmt: skip
def test_is_range(text, is_range):
    assert defined(text).is_range == is_range


# parse_definition


@pytest.mark.parametrize("text", ["", "  ", "=", " = "])
def test_empty_definition(text):
    with pytest.raises(ValueError, match="empty"):
        parse_definition(text, "Sheet1")


@pytest.mark.parametrize("text", ["1+", "=SUM(", "A1:"])
def test_unparsable_definition(text):
    with pytest.raises(ValueError):
        parse_definition(text, "Sheet1")


# relative areas seen from other cells


@pytest.mark.parametrize(
    ("text", "typed_at", "seen_at", "expected"),
    [
        ("B1:C2", (0, 0), (1, 1), "=Sheet1!C2:D3"),
        ("B2:C3", (1, 1), (0, 0), "=Sheet1!A1:B2"),  # stored relative to A1
        ("$B1:C$2", (0, 0), (0, 3), "=Sheet1!$B1:F$2"),
        ("B:C", (0, 0), (5, 1), "=Sheet1!C:D"),  # rows don't move
        ("2:3", (0, 0), (1, 5), "=Sheet1!3:4"),  # columns don't move
        ("SUM(A1:B2)+A1", (0, 0), (1, 0), "=SUM(Sheet1!A2:B3)+Sheet1!A2"),
        ("A1:B2", (1, 1), (1, 1), "=Sheet1!A1:B2"),  # stored with corners reversed
        ("A1:B2", (1, 1), (3, 2), "=Sheet1!B3:C4"),
        ("A1:B2", (1, 1), (0, 0), "=#REF!"),  # wraps apart
        ("A1:B2", (1, 1), (1, 0), "=#REF!"),  # columns wrap apart
        ("B$1:$C2", (0, 0), (0, 3), "=Sheet1!$C$1:E2"),  # columns swapped
        ("$B1:C$2", (0, 0), (2, 0), "=Sheet1!$B$2:C3"),  # rows swapped
        ("$B1:C$2", (2, 0), (2, 0), "=Sheet1!$B1:C$2"),
        ("$B1:C$2", (2, 0), (0, 0), "=Sheet1!$B$2:C1048575"),
    ],
)  # fmt: skip
def test_relative_area_seen_from_a_cell(text, typed_at, seen_at, expected):
    assert definition_text(defined(text, *typed_at), *seen_at) == expected


def test_reversed_corners_are_stored_as_typed():
    assert defined("A1:B2", 1, 1).ref_text() == "Sheet1!XFD1048576:A1"
    assert defined("B2:A1").ref_text() == "Sheet1!A1:B2"  # typed reversed: ordered


def reversed_name_doc():
    """N = A1:B2 typed at C2, C2 = SUM(N)."""
    doc, sheet = make({"A1": "1", "B1": "2", "A2": "3", "B2": "4"})
    doc.execute(SetName("N", parse_definition("A1:B2", "Sheet1", 1, 2)))
    put(doc, sheet, {"C2": "=SUM(N)"})
    return doc, sheet


def test_reversed_name_evaluates():
    _doc, sheet = reversed_name_doc()
    assert val(sheet, "C2") == 10


@pytest.mark.parametrize(
    ("axis", "cell"), [("row", "C3"), ("col", "D2")]
)  # fmt: skip
def test_reversed_name_after_inserting(axis, cell):
    doc, sheet = reversed_name_doc()
    doc.execute(InsertLines(sheet, axis, 0, 1))
    assert val(sheet, cell) == 10
    assert doc.workbook.names["n"].ref_text() == "Sheet1!XFC1048576:XFD1"


def test_reversed_name_native_round_trip(tmp_path):
    doc, _sheet = reversed_name_doc()
    back = reload_native(doc.workbook, tmp_path)
    assert back.workbook.names["n"].ref_text() == "Sheet1!XFC1048576:XFD1"
    assert val(back.workbook.sheets[0], "C2") == 10


def test_reversed_name_xlsx_round_trip(tmp_path):
    doc, _sheet = reversed_name_doc()
    path = str(tmp_path / "book.xlsx")
    xlsx_io.save(doc.workbook, path)
    back, _report = open_xlsx(path)
    defined_name = back.workbook.names["n"]
    assert defined_name.ref_text() == "Sheet1!XFC1048576:XFD1"
    assert definition_text(defined_name, 1, 2) == "=Sheet1!A1:B2"


def test_stored_absolute_corners_are_ordered():
    tree = parse_definition("Sheet1!$B$2:$A$1", "Sheet1", stored=True)
    assert to_formula(tree) == "=Sheet1!$A$1:$B$2"


# shift_relative_name: only absolute parts follow


def insert_col_a(tree):
    return refshift.insert_lines(tree, "", "Sheet1", Axis.COL, 0, 1)


def delete_col_a(tree):
    return refshift.delete_lines(tree, "", "Sheet1", Axis.COL, 0, 1)


def move_a1_a10_right(tree):
    return refshift.move_refs(tree, "", "", "Sheet1", R("A1:A10"), "Sheet1", 0, 2)


@pytest.mark.parametrize(
    ("text", "shift", "expected"),
    [
        ("$A$1+A1", insert_col_a, "=Sheet1!$B$1+Sheet1!A1"),
        ("$A$1:$B$2+A1", insert_col_a, "=Sheet1!$B$1:$C$2+Sheet1!A1"),
        ("A1:B2+$A$1", insert_col_a, "=Sheet1!A1:B2+Sheet1!$B$1"),
        ("$A1:$B5", insert_col_a, "=Sheet1!$B1:$C5"),
        ("$A1:$A5", delete_col_a, "=#REF!"),
        ("$A1", move_a1_a10_right, "=Sheet1!$A1"),  # moved only for some rows: stays
    ],
)  # fmt: skip
def test_shift_relative_name(text, shift, expected):
    target = parse_definition(text, "Sheet1")
    assert to_formula(shift_relative_name(target, shift)) == expected


# name_range


def test_name_range_of_cells_and_areas():
    doc, sheet = make({})
    wb = doc.workbook
    assert name_range(wb, defined("$B$2")) == (sheet, R("B2"))
    assert name_range(wb, defined("B2:C3"), 1, 1) == (sheet, R("C3:D4"))


@pytest.mark.parametrize("text", ["1", "A1+1", "Sheet1:Sheet2!A1", "Gone!A1", "Gone!A1:B2"])
def test_name_range_without_a_sheet_range(text):
    doc, _sheet = make({})
    assert name_range(doc.workbook, defined(text)) is None


# parse_qualified


@pytest.mark.parametrize("text", ["Total", "!Total", ""])
def test_parse_qualified_needs_a_sheet(text):
    doc, _sheet = make({})
    assert parse_qualified(doc.workbook, text) is None


def test_parse_qualified_unquotes():
    doc, sheet = make({})
    assert parse_qualified(doc.workbook, "'Sheet1'!Total") == (sheet, "Total")
