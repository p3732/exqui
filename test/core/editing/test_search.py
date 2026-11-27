# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from exqui.core.editing.commands import AddSheet, SetCells
from exqui.core.editing.search import (
    SearchOptions,
    find_all,
    next_match,
    replace_command,
    replace_text,
)
from exqui.core.model.sheet import DEFAULT_STYLE, Sheet
from exqui.core.text.localization import NumberLocale
from helpers import make, raw, val

DE = NumberLocale(",", ".", "dmy", ".")


def names(matches):
    from exqui.core.base.address import cell_name

    return [f"{s.name}!{cell_name(r, c)}" for s, r, c in matches]


def setup():
    wb, sheet = make({"A1": "Apple", "A2": "pineapple", "B1": "=SUM(A3:A4)", "A3": "1.5",
                      "A4": "2", "C3": "apple pie"})  # fmt: skip
    other = Sheet("Other")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetCells(other, {(0, 0): ("Apple", DEFAULT_STYLE)}))
    return wb, sheet, other


def test_find_options():
    wb, sheet, _other = setup()
    assert names(find_all(wb.workbook, "apple", SearchOptions(), sheet)) == [
        "Sheet1!A1", "Sheet1!A2", "Sheet1!C3", "Other!A1"]  # fmt: skip
    assert names(find_all(wb.workbook, "Apple", SearchOptions(match_case=True), sheet)) == [
        "Sheet1!A1",
        "Other!A1",
    ]
    assert names(find_all(wb.workbook, "apple", SearchOptions(whole_cell=True), sheet)) == [
        "Sheet1!A1",
        "Other!A1",
    ]
    # whole word: "apple" in "apple pie" but not in "pineapple"
    assert names(find_all(wb.workbook, "apple", SearchOptions(whole_word=True), sheet)) == [
        "Sheet1!A1", "Sheet1!C3", "Other!A1"]  # fmt: skip
    assert (
        replace_text("pineapple apple", "apple", "pear", SearchOptions(whole_word=True))
        == "pineapple pear"
    )
    assert names(find_all(wb.workbook, "apple", SearchOptions(all_sheets=False), sheet)) == [
        "Sheet1!A1", "Sheet1!A2", "Sheet1!C3"]  # fmt: skip
    # contents vs. displayed values
    assert names(find_all(wb.workbook, "SUM", SearchOptions(), sheet)) == ["Sheet1!B1"]
    assert names(find_all(wb.workbook, "3.5", SearchOptions(in_values=True), sheet)) == [
        "Sheet1!B1"
    ]
    assert find_all(wb.workbook, "", SearchOptions(), sheet) == []


def test_find_localized():
    wb, sheet, _ = setup()
    assert names(find_all(wb.workbook, "1,5", SearchOptions(all_sheets=False), sheet, DE)) == [
        "Sheet1!A3"
    ]
    assert names(find_all(wb.workbook, "SUM(A3:A4)", SearchOptions(), sheet, DE)) == ["Sheet1!B1"]


def test_next_match_wraps():
    wb, sheet, other = setup()
    matches = find_all(wb.workbook, "apple", SearchOptions(), sheet)
    assert next_match(wb.workbook, matches, sheet, 0, 0) == 1  # after A1 -> A2
    assert next_match(wb.workbook, matches, sheet, 2, 2) == 3  # after C3 -> Other!A1
    assert next_match(wb.workbook, matches, other, 0, 0) == 0  # wraps to the start
    assert next_match(wb.workbook, matches, sheet, 0, 0, backwards=True) == 3
    assert next_match(wb.workbook, matches, sheet, 5, 5, backwards=True) == 2
    assert next_match(wb.workbook, [], sheet, 0, 0) is None


def test_replace_text():
    assert replace_text("Apple apple", "apple", "pear", SearchOptions()) == "pear pear"
    assert (
        replace_text("Apple apple", "apple", "pear", SearchOptions(match_case=True)) == "Apple pear"
    )
    assert replace_text("a.b", ".", "\\1", SearchOptions()) == "a\\1b"  # no regex surprises


def test_replace_command_and_undo():
    wb, sheet, other = setup()
    matches = find_all(wb.workbook, "apple", SearchOptions(), sheet)
    cmd, replaced, skipped = replace_command(wb.workbook, matches, "apple", "pear", SearchOptions())
    wb.execute(cmd)
    assert (replaced, skipped) == (4, 0)
    assert (
        raw(sheet, "A1") == "pear" and raw(sheet, "A2") == "pinepear" and other.raw(0, 0) == "pear"
    )
    wb.undo()
    assert raw(sheet, "A1") == "Apple" and other.raw(0, 0) == "Apple"


def test_replace_in_formulas_and_numbers():
    wb, sheet, _ = setup()
    cmd, _n, _ = replace_command(
        wb.workbook,
        find_all(wb.workbook, "A4", SearchOptions(), sheet),
        "A4",
        "A5",
        SearchOptions(),
    )
    wb.execute(cmd)
    assert raw(sheet, "B1") == "=SUM(A3:A5)"
    make({"A5": "10"}, wb)
    assert val(sheet, "B1") == 13.5
    # numbers are replaced in the locale's notation and stay numbers
    cmd, _n, _ = replace_command(
        wb.workbook,
        find_all(wb.workbook, "1,5", SearchOptions(), sheet, DE),
        "1,5",
        "2,5",
        SearchOptions(),
        DE,
    )
    wb.execute(cmd)
    assert val(sheet, "A3") == 2.5


def test_replace_skips_invalid_formulas():
    wb, sheet, _ = setup()
    cmd, n, skipped = replace_command(
        wb.workbook, find_all(wb.workbook, ")", SearchOptions(), sheet), ")", "", SearchOptions()
    )
    assert cmd is None and (n, skipped) == (0, 1)
