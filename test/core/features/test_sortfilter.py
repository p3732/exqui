# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import sheet_ops, table_ops
from exqui.core.editing.commands import DeleteLines, InsertLines, SetCells, SetFiltered
from exqui.core.editing.sorting import SortKey
from exqui.core.features import filters
from exqui.core.model.filter_state import AutoFilter, Criterion
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import make, raw, reload_native, reload_xlsx, val

R = Range.parse


def people():
    """Name/Age/City in A1:C6 (header + 5 rows), D = Age*2 formulas."""
    wb, sheet = make(
        {
            "A1": "Name", "B1": "Age", "C1": "City",
            "A2": "dora", "B2": "31", "C2": "Bonn",
            "A3": "Ben", "B3": "", "C3": "Köln",
            "A4": "anna", "B4": "25", "C4": "Bonn",
            "A5": "Carl", "B5": "abc", "C5": "Berlin",
            "A6": "Emil", "B6": "TRUE", "C6": "",
            "D2": "=B2*2",
        }
    )  # fmt: skip
    return wb, sheet


def names(sheet, rows=range(1, 6)):
    return [sheet.value(r, 0) for r in rows]


def test_sort_order_and_blanks_last():
    wb, sheet = people()
    target = sheet_ops.sort_target(sheet, Range.cell(1, 1), (1, 1))
    assert target.header == 0 and target.data == R("A2:D6")  # header guessed (Age has numbers)
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(1)]))
    # numbers, text, booleans, blanks
    assert names(sheet) == ["anna", "dora", "Carl", "Emil", "Ben"]
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(1, descending=True)]))
    assert names(sheet) == ["Emil", "Carl", "dora", "anna", "Ben"]  # blanks still last
    wb.undo()
    wb.undo()
    assert names(sheet) == ["dora", "Ben", "anna", "Carl", "Emil"]


def test_sort_moves_formulas_like_copies_and_case():
    wb, sheet = people()
    target = sheet_ops.sort_target(sheet, Range.cell(1, 0), (1, 0))
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(0)]))
    assert names(sheet) == ["anna", "Ben", "Carl", "dora", "Emil"]  # case-insensitive
    assert raw(sheet, "D5") == "=B5*2" and val(sheet, "D5") == 62  # dora's row moved to 5
    wb.undo()
    wb.execute(SetCells(sheet, {(5, 0): ("Anna", DEFAULT_STYLE)}))  # Emil -> Anna
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(0)], case_sensitive=True))
    assert names(sheet)[:3] == ["anna", "Anna", "Ben"]  # alphabetical, lowercase first on ties


def test_multi_key_sort_and_notes_follow():
    wb, sheet = people()
    wb.execute(sheet_ops.set_note(sheet, 1, 0, "Dora's note"))
    target = sheet_ops.sort_target(sheet, Range.cell(1, 2), (1, 2))
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(2), SortKey(0, descending=True)]))
    assert [sheet.value(r, 2) for r in range(1, 6)] == ["Berlin", "Bonn", "Bonn", "Köln", None]
    assert names(sheet) == ["Carl", "dora", "anna", "Ben", "Emil"]
    assert sheet.notes == {(2, 0): sheet.notes[(2, 0)]}  # with dora in row 3
    sheet.merges = [R("A3:B3")]
    with pytest.raises(sheet_ops.OperationError):
        sheet_ops.sort(sheet, target, [SortKey(0)])


def test_autofilter_values_and_conditions():
    wb, sheet = people()
    command, on = sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))
    wb.execute(command)
    assert on and sheet.autofilter.range == R("A1:D6")
    area = filters.area_at(sheet, 0, 2)
    assert filters.column_values(sheet, area, 2) == ["Berlin", "Bonn", "Köln", ""]
    wb.execute(sheet_ops.set_criterion(sheet, area, 2, Criterion(0, "values", ("Bonn", ""))))
    assert sheet.rows.filtered == {2, 4} and sheet.rows.size(2) == 0  # Köln, Berlin hidden
    assert not sheet.rows.hidden  # filtered rows are not "hidden rows"
    area = filters.area_at(sheet, 0, 0)
    wb.execute(
        sheet_ops.set_criterion(sheet, area, 0, Criterion(0, "condition", (), "beginsWith", ("d",)))
    )
    assert sheet.rows.filtered == {2, 3, 4, 5}  # and: Bonn and begins with d -> dora
    wb.undo()
    assert sheet.rows.filtered == {2, 4}
    wb.execute(sheet_ops.clear_filters(sheet))
    assert sheet.rows.filtered == set() and sheet.autofilter.criteria == ()
    command, on = sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))
    wb.execute(command)
    assert not on and sheet.autofilter is None


@pytest.mark.parametrize(
    "criterion,visible",
    [
        (Criterion(1, "condition", (), ">", ("26",)), ["dora"]),
        (Criterion(1, "condition", (), "between", ("20", "30")), ["anna"]),
        (Criterion(1, "condition", (), "<>", ("31",)), ["Ben", "anna", "Carl", "Emil"]),
        (Criterion(0, "condition", (), "contains", ("N",)), ["Ben", "anna"]),
        (Criterion(0, "condition", (), "=", ("?mil",)), ["Emil"]),
        (Criterion(0, "condition", (), "notContains", ("a",)), ["Ben", "Emil"]),
        (Criterion(0, "condition", (), "endsWith", ("a",)), ["dora", "anna"]),
        (Criterion(1, "top", (), "top", ("1",)), ["dora"]),
        (Criterion(1, "top", (), "bottom", ("50",), True), ["anna"]),
        (Criterion(1, "values", ("",)), ["Ben"]),
    ],
)
def test_criteria(criterion, visible):
    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))[0])
    area = filters.area_at(sheet, 0, 0)
    wb.execute(sheet_ops.set_criterion(sheet, area, criterion.column, criterion))
    shown = [sheet.value(r, 0) for r in range(1, 6) if not sheet.rows.is_hidden(r)]
    assert shown == visible


def test_table_filter_sort_and_subtotal():
    wb, sheet = people()
    command, _ = table_ops.create_table(wb.workbook, sheet, R("A1:C6"))
    wb.execute(command)
    table = sheet.tables[0]
    assert table.filter_buttons
    area = filters.area_at(sheet, 2, 1)
    assert area.table is table and area.header == 0
    wb.execute(sheet_ops.set_criterion(sheet, area, 2, Criterion(2, "values", ("Bonn",))))
    assert sheet.rows.filtered == {2, 4, 5}
    wb.execute(
        SetCells(
            sheet,
            {
                (7, 0): ("=SUBTOTAL(103,Table1[Name])", DEFAULT_STYLE),
                (8, 0): ("=SUBTOTAL(3,Table1[Name])", DEFAULT_STYLE),
            },
        )
    )
    assert val(sheet, "A8") == 2 and val(sheet, "A9") == 2  # filtered rows skipped by both
    sheet.rows.set_hidden({1})
    wb.execute(SetCells(sheet, {(9, 0): ("=SUBTOTAL(3,Table1[Name])", DEFAULT_STYLE)}))
    assert val(sheet, "A10") == 2  # manually hidden rows only by 1xx
    sheet.rows.set_hidden(set())
    # sorting a filtered table: filters are applied again to the new order
    target = sheet_ops.sort_target(sheet, Range.cell(1, 0), (1, 0))
    wb.execute(sheet_ops.sort(sheet, target, [SortKey(0)]))
    assert sheet.tables[0].sort == (0, False)
    shown = [sheet.value(r, 0) for r in range(1, 6) if not sheet.rows.is_hidden(r)]
    assert shown == ["anna", "dora"]
    # switching the buttons off removes the filter
    command, on = sheet_ops.toggle_filter(sheet, Range.cell(1, 0), (1, 0))
    wb.execute(command)
    assert not on and sheet.rows.filtered == set() and not sheet.tables[0].criteria
    assert val(sheet, "A8") == 5 and val(sheet, "A9") == 5


def test_filter_follows_structure():
    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))[0])
    area = filters.area_at(sheet, 0, 2)
    wb.execute(sheet_ops.set_criterion(sheet, area, 2, Criterion(2, "values", ("Bonn",))))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert sheet.autofilter.range == R("A2:D7") and sheet.rows.filtered == {3, 5, 6}
    wb.execute(InsertLines(sheet, Axis.COL, 1, 1))
    assert sheet.autofilter.criteria[0].column == 3
    wb.execute(DeleteLines(sheet, Axis.COL, 3, 1))
    assert sheet.autofilter.criteria == ()
    wb.undo()
    wb.undo()
    wb.undo()
    assert sheet.autofilter.range == R("A1:D6") and sheet.rows.filtered == {2, 4, 5}


def test_guess_header():
    _wb, sheet = make({"A1": "x", "A2": "y"})
    assert not sheet_ops.guess_header(sheet, R("A1:A2"))  # all text, not bold
    _wb, sheet = make({"A1": "Amount", "A2": "5"})
    assert sheet_ops.guess_header(sheet, R("A1:A2"))


def test_native_round_trip(tmp_path):

    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))[0])
    area = filters.area_at(sheet, 0, 2)
    wb.execute(sheet_ops.set_criterion(sheet, area, 2, Criterion(2, "values", ("Bonn",))))
    back = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert back.autofilter == sheet.autofilter and back.rows.filtered == {2, 4, 5}
    assert not back.rows.hidden


@pytest.mark.parametrize(
    "criterion",
    [
        Criterion(2, "values", ("Bonn", "")),
        Criterion(1, "condition", (), ">", ("26",)),
        Criterion(1, "condition", (), "between", ("20", "30")),
        Criterion(0, "condition", (), "contains", ("n",)),
        Criterion(0, "condition", (), "beginsWith", ("d",)),
        Criterion(0, "condition", (), "notContains", ("a",)),
    ],
)
def test_xlsx_round_trip(tmp_path, criterion):

    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, Range.cell(0, 0), (0, 0))[0])
    area = filters.area_at(sheet, 0, 0)
    wb.execute(sheet_ops.set_criterion(sheet, area, criterion.column, criterion))
    back, report = reload_xlsx(wb.workbook, tmp_path)
    s = back.workbook.sheets[0]
    assert s.autofilter.range == R("A1:D6")
    assert s.autofilter.criteria == (criterion,)
    assert s.rows.filtered == sheet.rows.filtered and not s.rows.hidden
    assert "filters" not in report.summary()


def test_xlsx_table_filter_buttons(tmp_path):

    wb, sheet = people()
    wb.execute(table_ops.create_table(wb.workbook, sheet, R("A1:C6"))[0])
    wb.execute(sheet_ops.toggle_filter(sheet, Range.cell(1, 0), (1, 0))[0])  # buttons off
    assert not reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0].tables[0].filter_buttons


@pytest.mark.parametrize(
    "op,expected",
    [
        (("insert", 0, 1), (2, True)),  # before the range: whole filter moves
        (("insert", 1, 1), (3, True)),  # inside, left of the sorted column
        (("insert", 3, 1), (2, True)),  # inside, right of the sorted column
        (("delete", 1, 1), (1, True)),  # a column left of the sorted one
        (("delete", 2, 1), None),  # the sorted column itself
    ],
)
def test_autofilter_sort_follows_columns(op, expected):
    """AutoFilter.sort is a column offset and shifts like the criteria."""
    af = AutoFilter(R("A1:D5"), sort=(2, True))
    kind, index, count = op
    if kind == "insert":
        out = filters.insert_lines(af, Axis.COL, index, count)
    else:
        out = filters.delete_lines(af, Axis.COL, index, count)
    assert out.sort == expected
    assert filters.insert_lines(af, Axis.ROW, 2, 1).sort == (2, True)


def test_autofilter_columns_when_deletion_overlaps_left_edge():
    """Deleting D:G from F1:K5 moves the left edge to D; offsets follow the new edge."""
    af = AutoFilter(
        R("F1:K5"),
        criteria=(Criterion(0, "values", ("x",)), Criterion(2, "values", ("y",))),
        sort=(2, False),
    )
    out = filters.delete_lines(af, Axis.COL, 3, 4)
    assert out.range == R("D1:G5")
    assert [c.column for c in out.criteria] == [0]  # H (old offset 2) is now D
    assert out.sort == (0, False)


def test_autofilter_pushed_off_the_sheet_disappears():
    """Removed (like tables) instead of getting an invalid range."""
    from exqui.core.base.address import MAX_COLS, MAX_ROWS

    af = AutoFilter(Range(MAX_ROWS - 3, 0, MAX_ROWS - 1, 1))
    assert filters.insert_lines(af, Axis.ROW, 0, 1) is None  # moved past the end
    assert filters.insert_lines(af, Axis.ROW, MAX_ROWS - 2, 1) is None  # grows past it
    wide = AutoFilter(Range(0, MAX_COLS - 2, 5, MAX_COLS - 1))
    assert filters.insert_lines(wide, Axis.COL, 3, 1) is None
    assert filters.insert_lines(af, Axis.ROW, MAX_ROWS - 1 + 1, 1) == af


def test_row_counts_of_filtered_area():
    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, R("A1"), (0, 0))[0])
    area = filters.area_at(sheet, 0, 0)
    assert filters.row_counts(sheet, area) == (5, 5)
    wb.execute(SetFiltered(sheet, {2, 3}))
    assert filters.row_counts(sheet, area) == (3, 5)


def test_filtered_ranges_and_orphaned_rows():
    wb, sheet = people()
    wb.execute(sheet_ops.toggle_filter(sheet, R("B3"), (2, 1))[0])  # A1:D6
    assert not filters.is_filtered(sheet, R("A1"))  # only buttons
    area = filters.area_at(sheet, 0, 0)
    wb.execute(sheet_ops.set_criterion(sheet, area, 2, Criterion(2, "values", ("Bonn",))))
    inside = ("A1", "D6", "A1:Z9", "D6:F8")  # header, last cell, around, overlapping
    outside = ("E1", "A7", "E1:F9")
    assert [filters.is_filtered(sheet, R(rng)) for rng in inside] == [True] * len(inside)
    assert [filters.is_filtered(sheet, R(rng)) for rng in outside] == [False] * len(outside)
    assert not filters.is_orphaned(sheet)
    wb.execute(DeleteLines(sheet, Axis.COL, 2, 1))  # the filtered column
    assert sheet.rows.filtered and filters.is_orphaned(sheet)
    wb.execute(sheet_ops.clear_filters(sheet))
    assert not sheet.rows.filtered and not filters.is_orphaned(sheet)


def test_clear_filters_of_two_tables():
    wb, sheet = make({"A1": "h", "A2": "1", "A3": "2", "C1": "h", "C2": "1", "C3": "2"})
    for rng in ("A1:A3", "C1:C3"):
        wb.execute(table_ops.create_table(wb.workbook, sheet, R(rng))[0])
    for col in (0, 2):
        area = filters.area_at(sheet, 1, col)
        wb.execute(sheet_ops.set_criterion(sheet, area, 0, Criterion(0, "values", ("1",))))
    assert all(t.criteria for t in sheet.tables)
    wb.execute(sheet_ops.clear_filters(sheet))
    assert not any(t.criteria for t in sheet.tables)  # both, not only the last one
    assert sheet.rows.filtered == set()


@pytest.fixture
def collation():
    """Switch LC_COLLATE for one test (skipped when the locale is missing)."""
    import locale

    old = locale.setlocale(locale.LC_COLLATE)

    def use(name: str) -> None:
        try:
            locale.setlocale(locale.LC_COLLATE, name)
        except locale.Error:
            pytest.skip(f"locale {name} not installed")

    yield use
    locale.setlocale(locale.LC_COLLATE, old)


def test_sort_follows_the_locale_collation(collation):
    from exqui.core.editing.sorting import order

    _doc, sheet = make({"A1": "Zebra", "A2": "Äpfel", "A3": "apfel", "A4": "Bär"})

    def sorted_names(case_sensitive=False):
        rows = order(sheet, R("A1:A4"), [SortKey(0)], case_sensitive)
        return [sheet.value(r, 0) for r in rows]

    collation("C")  # code points: Ä after Z
    assert sorted_names() == ["apfel", "Bär", "Zebra", "Äpfel"]
    collation("de_DE.UTF-8")
    assert sorted_names() == ["apfel", "Äpfel", "Bär", "Zebra"]  # a before ä, both before b
    assert sorted_names(case_sensitive=True)[-1] == "Zebra"
