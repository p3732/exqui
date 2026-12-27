# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
from exqui.core.base.address import Range
from exqui.core.editing import sheet_ops
from exqui.core.editing.commands import SetCells
from exqui.core.fileio import xlsx_io
from exqui.core.model import borders
from exqui.core.model.sheet import DEFAULT_STYLE, Style
from helpers import make, open_xlsx, reload_native
from openpyxl.styles import Border as XBorder
from openpyxl.styles import Side

R = Range.parse


def test_parse_and_spec():
    assert borders.parse_border(None) is None and borders.parse_border("bogus") is None
    b = borders.parse_border("double #c01c28")
    assert (b.line, b.color, b.width, b.spec()) == ("double", "#c01c28", 3, "double #c01c28")
    assert (
        borders.parse_border("dashed").dash == (4, 2) and borders.parse_border("thin").dash is None
    )


def test_presets():
    rng = R("B2:C3")
    outside = sheet_ops.preset_changes(rng, "outside", "thin")
    assert outside[(1, 1)] == {"border_top": "thin", "border_left": "thin"}
    assert outside[(2, 2)] == {"border_bottom": "thin", "border_right": "thin"}
    inside = sheet_ops.preset_changes(rng, "inside", "thick")
    assert inside[(1, 1)] == {"border_bottom": "thick", "border_right": "thick"}
    assert len(sheet_ops.preset_changes(rng, "all", "thin")[(1, 2)]) == 4
    top = sheet_ops.preset_changes(rng, "top", "thin")
    assert set(top) == {(1, 1), (1, 2)}
    none = sheet_ops.preset_changes(rng, "none", None)
    assert none[(2, 1)] == {
        **{f"border_{s}": None for s in borders.SIDES},
        "border_diagonal": None, "diagonal_down": False, "diagonal_up": False,
    }  # fmt: skip
    # lines between the columns / rows only
    vertical = sheet_ops.preset_changes(rng, "inside-vertical", "thin")
    assert vertical[(1, 1)] == {"border_right": "thin"} and vertical[(2, 2)] == {
        "border_left": "thin"
    }
    horizontal = sheet_ops.preset_changes(rng, "inside-horizontal", "thin")
    assert horizontal[(1, 1)] == {"border_bottom": "thin"} and horizontal[(2, 1)] == {
        "border_top": "thin"
    }
    # with the outer edges: the same for every cell
    for preset, sides in (("vertical", ("left", "right")), ("horizontal", ("top", "bottom"))):
        changes = sheet_ops.preset_changes(rng, preset, "thin")
        assert set(changes) == set(rng.cells())
        assert all(attrs == {f"border_{s}": "thin" for s in sides} for attrs in changes.values())


def test_vertical_preset_toggles():
    wb, sheet = make({"A1": "x"})
    rng = R("B2:C3")
    wb.execute(sheet_ops.apply_borders(sheet, rng, "vertical", "thin"))
    style = sheet.style(1, 1)
    assert (style.border_left, style.border_right, style.border_top) == ("thin", "thin", None)
    wb.execute(sheet_ops.apply_borders(sheet, rng, "vertical", "thin"))
    assert sheet.style(1, 1) == sheet.style(2, 2) == DEFAULT_STYLE


def test_native_roundtrip(tmp_path):
    wb, sheet = make({"A1": "x"})
    style = DEFAULT_STYLE.with_(border_top="thick", border_left="dashed #1c71d8")
    wb.execute(SetCells(sheet, {(0, 0): ("x", style)}))
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].style(0, 0) == style


def test_xlsx_export_and_import(tmp_path):
    wb, sheet = make({"A1": "x"})
    style = DEFAULT_STYLE.with_(
        border_top="thick",
        border_bottom="double",
        border_left="dashed #1c71d8",
        border_right="dotted",
    )
    wb.execute(SetCells(sheet, {(0, 0): ("x", style)}))
    path = tmp_path / "b.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    cell = openpyxl.load_workbook(path).active["A1"]
    assert (cell.border.top.style, cell.border.bottom.style, cell.border.left.style,
            cell.border.right.style) == ("thick", "double", "dashed", "dotted")  # fmt: skip
    assert cell.border.left.color.rgb.endswith("1C71D8")
    wb2, report = open_xlsx(str(path))
    assert wb2.workbook.sheets[0].style(0, 0) == style and not report


def test_xlsx_import_maps_excel_lines(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    ws["A1"] = "x"
    ws["A1"].border = XBorder(
        top=Side(style="hair"),
        bottom=Side(style="mediumDashDot", color="FF0000"),
        left=Side(style="thin", color="FF000000"),
    )
    ws["B1"].border = XBorder(diagonal=Side(style="thin"), diagonalUp=True)
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    st = wb.workbook.sheets[0].style(0, 0)
    assert (st.border_top, st.border_bottom, st.border_left, st.border_right) == (
        "dotted",
        "dashed #ff0000",
        "thin",
        None,
    )
    b1 = wb.workbook.sheets[0].style(0, 1)
    assert (b1.border_diagonal, b1.diagonal_up, b1.diagonal_down) == ("thin", True, False)
    assert not report.summary()
    assert isinstance(st, Style)


def test_diagonal_presets():
    preset_changes = sheet_ops.preset_changes
    rng = R("A1:B2")
    cross = preset_changes(rng, "diagonal-cross", "thin")
    both = {"border_diagonal": "thin", "diagonal_down": True, "diagonal_up": True}
    assert all(v == both for v in cross.values())
    up = {"border_diagonal": "thick", "diagonal_up": True}  # down stays as it is
    assert preset_changes(rng, "diagonal-up", "thick")[(1, 1)] == up
    assert preset_changes(rng, "none", None)[(0, 0)]["diagonal_down"] is False
    assert "border_diagonal" not in preset_changes(rng, "all", "thin")[(0, 0)]


def test_diagonal_lines_span_merges():
    from exqui.core.editing.commands import SetMerges
    from exqui.core.presentation.border_layout import cell_diagonal_lines

    wb, sheet = make({"D4": "y"})
    style = DEFAULT_STYLE.with_(
        border_diagonal="thick #ff0000", diagonal_down=True, diagonal_up=True
    )
    wb.execute(SetCells(sheet, {(0, 0): ("x", style), (1, 1): ("", style)}))  # B2: covered
    wb.execute(SetMerges(sheet, [R("A1:B2")]))

    def rect(rng):
        return (rng.left * 10.0, rng.top * 10.0, rng.cols * 10.0, rng.rows * 10.0)

    lines = list(cell_diagonal_lines(sheet, R("B2:C3"), rect))  # anchor A1 outside
    assert [(d.down, d.box, d.border.spec()) for d in lines] == [
        (True, (0.0, 0.0, 20.0, 20.0), "thick #ff0000"),
        (False, (0.0, 0.0, 20.0, 20.0), "thick #ff0000"),
    ]
    assert lines[1].ends == (0.0, 20.0, 20.0, 0.0)


def test_xlsx_diagonal_round_trip(tmp_path):
    wb, sheet = make({"A1": "1", "B1": "2", "C1": "3"})
    wb.execute(
        SetCells(
            sheet,
            {
                (0, 0): ("1", DEFAULT_STYLE.with_(border_diagonal="medium", diagonal_down=True)),
                (0, 1): (
                    "2",
                    DEFAULT_STYLE.with_(border_diagonal="dashed #ff0000", diagonal_up=True),
                ),
                (0, 2): (
                    "3",
                    DEFAULT_STYLE.with_(
                        border_diagonal="thin", diagonal_down=True, diagonal_up=True
                    ),
                ),
            },
        )
    )
    path = tmp_path / "d.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    b = openpyxl.load_workbook(path).active["C1"].border
    assert b.diagonalUp and b.diagonalDown and b.diagonal.style == "thin"
    s = open_xlsx(str(path))[0].workbook.sheets[0]
    a1, b1, c1 = (s.style(0, c) for c in range(3))
    assert (a1.border_diagonal, a1.diagonal_down, a1.diagonal_up) == ("medium", True, False)
    assert (b1.border_diagonal, b1.diagonal_down, b1.diagonal_up) == ("dashed #ff0000", False, True)
    assert (c1.border_diagonal, c1.diagonal_down, c1.diagonal_up) == ("thin", True, True)


def test_border_buttons_toggle():

    wb, sheet = make({"A1": "1"})
    rng = R("A1:B2")

    def apply(preset, spec="thin"):
        wb.execute(sheet_ops.apply_borders(sheet, rng, preset, spec))

    apply("outside")
    assert sheet.style(0, 0).border_top == "thin" and sheet.style(1, 1).border_right == "thin"
    apply("outside", "thick")  # another line: replaced, not removed
    assert sheet.style(0, 0).border_top == "thick"
    apply("outside", "thick")  # the same again: removed
    assert sheet.style(0, 0).border_top is None and sheet.style(1, 1).border_right is None
    apply("diagonal-cross")
    apply("diagonal-down")  # already there: only the down diagonals go, the shared line stays
    st = sheet.style(0, 0)
    assert (st.diagonal_down, st.diagonal_up, st.border_diagonal) == (False, True, "thin")
    apply("diagonal-down", "thick")  # back, with a new line for both
    st = sheet.style(0, 0)
    assert (st.diagonal_down, st.diagonal_up, st.border_diagonal) == (True, True, "thick")
    apply("diagonal-cross", "thick")  # the last diagonals go: no line left
    st = sheet.style(0, 0)
    assert (st.diagonal_down, st.diagonal_up, st.border_diagonal) == (False, False, None)
    wb.undo()
    assert sheet.style(0, 0).diagonal_down  # undo brings them back
