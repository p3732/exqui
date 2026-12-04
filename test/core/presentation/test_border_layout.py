# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Grid line and cell border placement."""

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing.commands import SetCells, SetMerges
from exqui.core.model.borders import Border
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.presentation.border_layout import (
    BorderLine,
    DiagonalLine,
    cell_border_lines,
    cell_diagonal_lines,
    grid_line_segments,
    inside_merge,
    segments,
)
from helpers import make

R = Range.parse
SIZE = 10.0


def grid_rect(hidden_cols=(), hidden_rows=()):
    """rect() for SIZE-square cells; hidden lines have size 0."""

    def pos(index, hidden):
        return sum(0.0 if i in hidden else SIZE for i in range(index))

    def rect(rng):
        x, y = pos(rng.left, hidden_cols), pos(rng.top, hidden_rows)
        return (
            x,
            y,
            pos(rng.right + 1, hidden_cols) - x,
            pos(rng.bottom + 1, hidden_rows) - y,
        )

    return rect


def sheet_with_styles(styles: dict[str, dict], merges=()):
    doc, sheet = make({})
    doc.execute(
        SetCells(
            sheet,
            {
                (R(name).top, R(name).left): ("", DEFAULT_STYLE.with_(**fields))
                for name, fields in styles.items()
            },
        )
    )
    if merges:
        doc.execute(SetMerges(sheet, [R(m) for m in merges]))
    return sheet


def lines(sheet, region, rect=None, offset=0.0):
    return set(cell_border_lines(sheet, R(region), rect or grid_rect(), offset))


THIN = Border("thin")


# segments


@pytest.mark.parametrize(
    ("gaps", "expected"),
    [
        ([], [(0, 100)]),
        ([(40, 60)], [(0, 40), (60, 100)]),
        ([(70, 80), (20, 30)], [(0, 20), (30, 70), (80, 100)]),  # unsorted
        ([(20, 50), (40, 60)], [(0, 20), (60, 100)]),  # overlapping
        ([(20, 40), (40, 60)], [(0, 20), (60, 100)]),  # touching
        ([(30, 40), (32, 35)], [(0, 30), (40, 100)]),  # nested
        ([(-10, 20)], [(20, 100)]),  # covers the start
        ([(0, 20)], [(20, 100)]),
        ([(80, 120)], [(0, 80)]),  # covers the end
        ([(80, 100)], [(0, 80)]),
        ([(-10, 110)], []),  # covers everything
        ([(0, 100)], []),
        ([(120, 130)], [(0, 100)]),  # after the line
        ([(-30, -20)], [(0, 100)]),  # before the line
        ([(50, 50)], [(0, 50), (50, 100)]),  # empty gap
    ],
)  # fmt: skip
def test_segments(gaps, expected):
    assert segments(0, 100, gaps) == expected


def test_segments_accepts_any_iterable():
    assert segments(0, 10, iter([(2, 3)])) == [(0, 2), (3, 10)]


# inside_merge


@pytest.mark.parametrize(
    ("cell", "inside"),
    [
        ("B2", {"bottom", "right"}),  # top-left corner
        ("C2", {"bottom", "left", "right"}),
        ("B3", {"top", "bottom", "right"}),
        ("C3", {"top", "bottom", "left", "right"}),  # center
        ("C4", {"top", "left", "right"}),
        ("D4", {"top", "left"}),  # bottom-right corner
    ],
)  # fmt: skip
def test_inside_merge(cell, inside):
    r, c = R(cell).top, R(cell).left
    sides = ("top", "bottom", "left", "right")
    assert {s for s in sides if inside_merge(R("B2:D4"), r, c, s)} == inside


def test_inside_merge_single_row():
    m = R("A1:C1")
    assert not inside_merge(m, 0, 1, "top") and not inside_merge(m, 0, 1, "bottom")
    assert inside_merge(m, 0, 1, "left") and inside_merge(m, 0, 1, "right")


# grid_line_segments


def test_grid_line_without_merges_is_whole():
    assert grid_line_segments(0, 100, [], Axis.ROW, 3, grid_rect()) == [(0, 100)]


def test_horizontal_grid_line_breaks_inside_a_merge():
    merges = [R("B2:C4")]  # rows 1–3, columns 1–2: x 10–30
    rect = grid_rect()
    for row in (2, 3):  # lines between merged rows
        assert grid_line_segments(0, 100, merges, Axis.ROW, row, rect) == [(0, 10), (30, 100)]
    for row in (1, 4):  # merge edges stay
        assert grid_line_segments(0, 100, merges, Axis.ROW, row, rect) == [(0, 100)]


def test_vertical_grid_line_breaks_inside_a_merge():
    merges = [R("B2:D3")]  # columns 1–3, rows 1–2: y 10–30
    rect = grid_rect()
    for col in (2, 3):
        assert grid_line_segments(0, 100, merges, Axis.COL, col, rect) == [(0, 10), (30, 100)]
    for col in (1, 4):
        assert grid_line_segments(0, 100, merges, Axis.COL, col, rect) == [(0, 100)]


def test_grid_line_skips_merges_it_does_not_cross():
    merges = [R("A1:B2"), R("E5:F9"), R("H2:I3")]
    # crosses only H2:I3 (rows 1–2)
    assert grid_line_segments(0, 100, merges, Axis.ROW, 2, grid_rect()) == [(0, 70), (90, 100)]


def test_grid_line_with_several_merges():
    merges = [R("B1:C3"), R("F2:G5")]
    assert grid_line_segments(0, 100, merges, Axis.ROW, 2, grid_rect()) == [
        (0, 10),
        (30, 50),
        (70, 100),
    ]


def test_grid_line_merge_partly_outside_the_drawn_part():
    merges = [R("A2:C3")]  # x 0–30
    assert grid_line_segments(15, 100, merges, Axis.ROW, 2, grid_rect()) == [(30, 100)]


# cell_border_lines


def test_four_sides_of_a_cell():
    sheet = sheet_with_styles(
        {
            "B2": {
                "border_top": "thin",
                "border_bottom": "thick #ff0000",
                "border_left": "dashed",
                "border_right": "double #00ff00",
            }
        }
    )
    assert lines(sheet, "B2") == {
        BorderLine(Border("thin"), True, 10, 10, 20),
        BorderLine(Border("thick", "#ff0000"), True, 20, 10, 20),
        BorderLine(Border("dashed"), False, 10, 10, 20),
        BorderLine(Border("double", "#00ff00"), False, 20, 10, 20),
    }


def test_offset_shifts_position_start_and_end():
    sheet = sheet_with_styles({"B2": {"border_top": "thin", "border_left": "thin"}})
    assert lines(sheet, "B2", offset=0.5) == {
        BorderLine(THIN, True, 10.5, 10.5, 20.5),
        BorderLine(THIN, False, 10.5, 10.5, 20.5),
    }


def test_cells_without_borders_or_with_unknown_lines_give_nothing():
    sheet = sheet_with_styles({"B2": {"bold": True}, "C2": {"border_top": "wavy"}})
    assert lines(sheet, "A1:E5") == set()


def test_neighbors_borders_on_the_region_edge_count():
    """Else they'd be cut off at the region edge."""
    sheet = sheet_with_styles(
        {
            "A2": {"border_right": "thin"},  # left neighbor
            "C2": {"border_left": "thin"},  # right neighbor
            "B1": {"border_bottom": "thin"},  # above
            "B3": {"border_top": "thin"},  # below
            "D2": {"border_left": "thick"},  # two away: not drawn
            "B4": {"border_top": "thick"},
        }
    )
    assert lines(sheet, "B2") == {
        BorderLine(THIN, False, 10, 10, 20),
        BorderLine(THIN, False, 20, 10, 20),
        BorderLine(THIN, True, 10, 10, 20),
        BorderLine(THIN, True, 20, 10, 20),
    }


def test_region_at_the_sheet_corner():
    sheet = sheet_with_styles({"A1": {"border_top": "thin", "border_left": "thin"}})
    assert lines(sheet, "A1") == {
        BorderLine(THIN, True, 0, 0, 10),
        BorderLine(THIN, False, 0, 0, 10),
    }


def test_sides_inside_a_merge_are_skipped():
    every = {f"border_{s}": "thin" for s in ("top", "bottom", "left", "right")}
    sheet = sheet_with_styles({name: every for name in ("B2", "C2", "B3", "C3")}, merges=["B2:C3"])
    rect = grid_rect()
    got = lines(sheet, "B2:C3", rect)
    # merge outline, two pieces per side
    assert got == {
        BorderLine(THIN, True, 10, 10, 20),
        BorderLine(THIN, True, 10, 20, 30),
        BorderLine(THIN, True, 30, 10, 20),
        BorderLine(THIN, True, 30, 20, 30),
        BorderLine(THIN, False, 10, 10, 20),
        BorderLine(THIN, False, 10, 20, 30),
        BorderLine(THIN, False, 30, 10, 20),
        BorderLine(THIN, False, 30, 20, 30),
    }


def test_merges_elsewhere_do_not_hide_sides():
    sheet = sheet_with_styles({"B2": {"border_right": "thin"}}, merges=["E5:F6"])
    assert lines(sheet, "B2") == {BorderLine(THIN, False, 20, 10, 20)}


@pytest.mark.parametrize(("cols", "rows"), [({1}, ()), ((), {1})])
def test_hidden_cells_give_no_lines(cols, rows):
    sheet = sheet_with_styles({"B2": {"border_top": "thin", "border_left": "thin"}})
    assert lines(sheet, "A1:C3", grid_rect(cols, rows)) == set()


def test_hidden_neighbor_column_moves_the_lines():
    sheet = sheet_with_styles({"C1": {"border_left": "thin"}})
    assert lines(sheet, "C1", grid_rect(hidden_cols={1})) == {BorderLine(THIN, False, 10, 0, 10)}


# cell_diagonal_lines


def diagonals(sheet, region, rect=None, offset=0.0):
    return list(cell_diagonal_lines(sheet, R(region), rect or grid_rect(), offset))


def test_diagonal_down_only():
    sheet = sheet_with_styles({"B2": {"border_diagonal": "thin", "diagonal_down": True}})
    got = diagonals(sheet, "A1:C3")
    assert got == [DiagonalLine(THIN, True, (10, 10, 10, 10))]
    assert got[0].ends == (10, 10, 20, 20)


def test_diagonal_up_ends():
    d = DiagonalLine(THIN, False, (10, 20, 30, 40))
    assert d.ends == (10, 60, 40, 20)


def test_diagonal_needs_line_and_flag():
    sheet = sheet_with_styles(
        {
            "A1": {"border_diagonal": "thin"},  # no flag
            "B1": {"diagonal_down": True, "diagonal_up": True},  # no line
            "C1": {"border_diagonal": "wavy", "diagonal_up": True},  # unknown line
        }
    )
    assert diagonals(sheet, "A1:D2") == []


def test_diagonal_offset_moves_the_box_not_its_size():
    sheet = sheet_with_styles({"B2": {"border_diagonal": "thin", "diagonal_up": True}})
    assert diagonals(sheet, "B2", offset=0.5) == [DiagonalLine(THIN, False, (10.5, 10.5, 10, 10))]


def test_diagonals_only_inside_the_region():
    sheet = sheet_with_styles({"D4": {"border_diagonal": "thin", "diagonal_down": True}})
    assert diagonals(sheet, "A1:C3") == []


def test_diagonals_of_covered_merge_cells_are_ignored():
    style = {"border_diagonal": "thin", "diagonal_down": True}
    sheet = sheet_with_styles({"C3": style}, merges=["B2:C3"])  # anchor B2 has none
    assert diagonals(sheet, "A1:D4") == []


def test_merge_diagonal_drawn_once_when_the_anchor_is_inside():
    style = {"border_diagonal": "thin", "diagonal_down": True}
    sheet = sheet_with_styles({"B2": style}, merges=["B2:D3"])
    assert diagonals(sheet, "A1:E5") == [DiagonalLine(THIN, True, (10, 10, 30, 20))]


def test_merge_outside_the_region_adds_no_diagonal():
    style = {"border_diagonal": "thin", "diagonal_down": True}
    sheet = sheet_with_styles({"B2": style}, merges=["B2:C3"])
    assert diagonals(sheet, "E5:F6") == []


@pytest.mark.parametrize(("cols", "rows"), [({1}, ()), ((), {1})])
def test_hidden_cells_give_no_diagonals(cols, rows):
    sheet = sheet_with_styles({"B2": {"border_diagonal": "thin", "diagonal_down": True}})
    assert diagonals(sheet, "A1:C3", grid_rect(cols, rows)) == []


def test_partly_hidden_merge_keeps_its_diagonal():
    style = {"border_diagonal": "thin", "diagonal_up": True}
    sheet = sheet_with_styles({"B2": style}, merges=["B2:D2"])
    assert diagonals(sheet, "B2:D2", grid_rect(hidden_cols={2})) == [
        DiagonalLine(THIN, False, (10, 10, 20, 10))
    ]
