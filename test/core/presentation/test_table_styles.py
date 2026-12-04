# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Built-in table style looks."""

import pytest
from exqui.core.base.address import Range
from exqui.core.editing.commands import SetCells, SetTables
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.model.tables import Column, Table
from exqui.core.presentation.table_styles import (
    PLAIN,
    PRESETS,
    TableLook,
    display_changes,
    fills,
    look,
    parse,
    row_lines,
)
from helpers import make

R = Range.parse
WHITE, BLACK = "#ffffff", "#000000"
BLUE, ORANGE, GREEN = "#4472c4", "#ed7d31", "#70ad47"


def table(rng="B2:C6", **options):
    """Two-column table; by default header B2, data B3:C6."""
    return Table("T", R(rng), (Column("a"), Column("b")), **options)


# parse


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("TableStyleLight1", ("light", 1)),
        ("TableStyleLight21", ("light", 21)),
        ("TableStyleMedium28", ("medium", 28)),
        ("TableStyleDark11", ("dark", 11)),
        ("tablestyledark3", ("dark", 3)),  # case-insensitive
        ("TableStyleLight0", None),
        ("TableStyleMedium29", None),
        ("TableStyleDark12", None),
        ("TableStyleLight", None),
        ("TableStyleMedium2 ", None),  # whole name only
        ("MyTableStyleMedium2", None),
        ("PivotStyleLight16", None),
        ("", None),
        (None, None),
    ],
)  # fmt: skip
def test_parse(name, expected):
    assert parse(name) == expected


# look


@pytest.mark.parametrize("name", [None, "", "Custom", "TableStyleLight22", "TableStyleDark0"])
def test_unknown_styles_look_plain(name):
    assert look(name) is PLAIN


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        # Light 1–7: outline in the color, light banding
        ("TableStyleLight1", TableLook(band_bg="#dedede", outline="#595959")),
        ("TableStyleLight2", TableLook(band_bg="#dae3f3", outline=BLUE)),
        # Light 8–14: filled header
        ("TableStyleLight9", TableLook(header_bg=BLUE, header_fg=WHITE, outline=BLUE)),
        ("TableStyleLight10", TableLook(header_bg=ORANGE, header_fg=WHITE, outline=ORANGE)),
        # Light 15–21: banding and lines
        ("TableStyleLight21", TableLook(band_bg="#e2efda", line="#a9ce91", outline=GREEN)),
        # Medium 1–7: filled header, banding, lines
        ("TableStyleMedium2", TableLook(header_bg=BLUE, header_fg=WHITE, band_bg="#dae3f3", line="#8faadc")),
        # Medium 8–14: filled header, tinted body, white lines
        ("TableStyleMedium9", TableLook(header_bg=BLUE, header_fg=WHITE, body_bg="#dae3f3", band_bg="#b4c7e7", line=WHITE)),
        # Medium 15–21: black header
        ("TableStyleMedium17", TableLook(header_bg=BLACK, header_fg=WHITE, band_bg="#fbe5d6", line="#f4b183")),
        # Medium 22–28: tinted body, no header fill
        ("TableStyleMedium28", TableLook(body_bg="#e2efda", band_bg="#c6deb5", line="#a9ce91", outline=GREEN)),
        # Dark 1–7: dark body, white text
        ("TableStyleDark1", TableLook(header_bg=BLACK, header_fg=WHITE, body_bg="#434343", band_bg="#595959", body_fg=WHITE)),
        ("TableStyleDark2", TableLook(header_bg=BLACK, header_fg=WHITE, body_bg="#335693", band_bg=BLUE, body_fg=WHITE)),
        # Dark 8–11: black header, tinted body
        ("TableStyleDark9", TableLook(header_bg=BLACK, header_fg=WHITE, body_bg="#dae3f3", band_bg="#b4c7e7")),
        ("TableStyleDark11", TableLook(header_bg=BLACK, header_fg=WHITE, body_bg="#ededed", band_bg="#dbdbdb")),  # gray accent
    ],
)  # fmt: skip
def test_look(name, expected):
    assert look(name) == expected


@pytest.mark.parametrize(("family", "count"), [("Light", 21), ("Medium", 28), ("Dark", 11)])
def test_styles_seven_apart_share_the_pattern(family, count):
    """Same fields set within a group; colors differ by position."""
    for number in range(1, count + 1):
        first = look(f"TableStyle{family}{(number - 1) // 7 * 7 + 1}")
        styled = look(f"TableStyle{family}{number}")
        assert [v is None for v in _fields(styled)] == [v is None for v in _fields(first)]
        assert (styled == first) == ((number - 1) % 7 == 0)


def _fields(look_: TableLook) -> list:
    return [getattr(look_, f) for f in TableLook.__slots__]


def test_presets_are_known_styles():
    assert PRESETS[0] == ""
    assert all(parse(name) is not None for name in PRESETS[1:])
    assert len(set(PRESETS)) == len(PRESETS)


# fills


def test_fills_band_every_other_data_row_and_the_header():
    assert fills(table(style="TableStyleMedium2")) == [
        (R("B2:C2"), BLUE),
        (R("B3:C3"), "#dae3f3"),
        (R("B5:C5"), "#dae3f3"),
    ]


def test_fills_with_body_and_band_colors():
    assert fills(table(style="TableStyleMedium9")) == [
        (R("B2:C2"), BLUE),
        (R("B3:C3"), "#b4c7e7"),
        (R("B4:C4"), "#dae3f3"),
        (R("B5:C5"), "#b4c7e7"),
        (R("B6:C6"), "#dae3f3"),
    ]


def test_fills_without_banding_use_the_body_color():
    assert fills(table(style="TableStyleMedium9", banded=False)) == [
        (R("B2:C2"), BLUE),
        (R("B3:C3"), "#dae3f3"),
        (R("B4:C4"), "#dae3f3"),
        (R("B5:C5"), "#dae3f3"),
        (R("B6:C6"), "#dae3f3"),
    ]
    assert fills(table(style="TableStyleLight2", banded=False)) == []


def test_fills_without_header_band_from_the_first_row():
    assert fills(table(style="TableStyleMedium2", header=False)) == [
        (R("B2:C2"), "#dae3f3"),
        (R("B4:C4"), "#dae3f3"),
        (R("B6:C6"), "#dae3f3"),
    ]


def test_fills_leave_the_totals_row_unfilled():
    assert fills(table(style="TableStyleMedium9", totals=True))[-1] == (R("B5:C5"), "#b4c7e7")


def test_plain_style_fills_nothing():
    assert fills(table(style="Custom")) == []


# row_lines


def test_row_lines_between_data_rows():
    assert row_lines(table(style="TableStyleMedium2")) == [
        (3, "#8faadc"),
        (4, "#8faadc"),
        (5, "#8faadc"),
    ]


def test_row_lines_outline_and_below_the_header():
    assert row_lines(table(style="TableStyleLight9")) == [(1, BLUE), (6, BLUE), (2, BLUE)]


def test_row_lines_outline_without_header():
    assert row_lines(table(style="TableStyleLight9", header=False)) == [(1, BLUE), (6, BLUE)]


def test_row_lines_with_lines_and_outline():
    assert row_lines(table(style="TableStyleLight21")) == [
        (3, "#a9ce91"),
        (4, "#a9ce91"),
        (5, "#a9ce91"),
        (1, GREEN),
        (6, GREEN),
        (2, GREEN),
    ]


@pytest.mark.parametrize(
    ("style", "color"),
    [
        ("TableStyleLight9", BLUE),  # the outline color
        ("TableStyleDark9", BLACK),  # else the header fill
        ("TableStyleMedium2", BLUE),
        ("Custom", BLACK),  # else black
    ],
)  # fmt: skip
def test_row_lines_line_above_the_totals(style, color):
    assert row_lines(table(style=style, totals=True))[-1] == (5, color)


def test_row_lines_plain_style_without_totals():
    assert row_lines(table(style="Custom")) == []


# display_changes


def sheet_with(*tables, cells=None):
    doc, sheet = make({})
    if cells:
        doc.execute(SetCells(sheet, cells))
    doc.execute(SetTables(sheet, list(tables)))
    return sheet


def test_display_changes_header_and_banded_rows():
    sheet = sheet_with(table(style="TableStyleMedium2"))
    shown = display_changes(sheet, R("A1:D7"))
    assert shown == {
        (1, 1): {"bold": True, "fg": WHITE},
        (1, 2): {"bold": True, "fg": WHITE},
        (2, 1): {"fg": BLACK},  # readable on the light band
        (2, 2): {"fg": BLACK},
        (4, 1): {"fg": BLACK},
        (4, 2): {"fg": BLACK},
    }


def test_display_changes_body_text_color():
    sheet = sheet_with(table("B2:B4", style="TableStyleDark2"))
    assert display_changes(sheet, R("B2:B4")) == {
        (1, 1): {"bold": True, "fg": WHITE},
        (2, 1): {"fg": WHITE},
        (3, 1): {"fg": WHITE},
    }


def test_display_changes_plain_style_only_bolds():
    sheet = sheet_with(table("B2:B5", style="Custom", totals=True))
    assert display_changes(sheet, R("A1:C9")) == {
        (1, 1): {"bold": True},
        (4, 1): {"bold": True},
    }


def test_display_changes_header_text_contrasts_without_a_header_color():
    sheet = sheet_with(table("B2:B3", style="TableStyleMedium28"))
    # plain header; first data row banded
    assert display_changes(sheet, R("B2:B3")) == {
        (1, 1): {"bold": True},
        (2, 1): {"fg": BLACK},
    }


def test_display_changes_keep_a_cell_own_text_color():
    red = DEFAULT_STYLE.with_(fg="#ff0000")
    sheet = sheet_with(
        table("B2:B3", style="TableStyleMedium2"), cells={(1, 1): ("", red), (2, 1): ("", red)}
    )
    assert display_changes(sheet, R("B2:B3")) == {(1, 1): {"bold": True}}


def test_display_changes_only_inside_the_region():
    sheet = sheet_with(table(style="TableStyleMedium2"))
    assert display_changes(sheet, R("C4:D5")) == {(4, 2): {"fg": BLACK}}


def test_display_changes_skip_tables_outside_the_region():
    first = table("B2:B3", style="TableStyleMedium2")
    second = Table("U", R("F10:F11"), (Column("x"),), style="TableStyleDark2")
    sheet = sheet_with(first, second)
    assert display_changes(sheet, R("E9:G12")) == {
        (9, 5): {"bold": True, "fg": WHITE},
        (10, 5): {"fg": WHITE},
    }
    assert display_changes(sheet, R("A20:B30")) == {}
