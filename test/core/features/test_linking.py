# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import openpyxl
import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import sheet_ops
from exqui.core.editing.commands import DeleteLines, InsertLines, MoveCells, SetName
from exqui.core.features import linking
from exqui.core.features.linking import LINK_FG
from exqui.core.fileio import native
from exqui.core.model.hyperlink import Hyperlink
from exqui.core.model.names import target_for_range
from exqui.core.model.sheet import Sheet
from helpers import make, open_xlsx, reload_native, reload_xlsx
from openpyxl.worksheet.hyperlink import Hyperlink as XHyperlink

R = Range.parse


@pytest.mark.parametrize(
    "typed,target",
    [
        ("https://gnome.org", "https://gnome.org"),
        ("www.gnome.org", "https://www.gnome.org"),
        ("gnome.org/news", "https://gnome.org/news"),
        ("info@example.com", "mailto:info@example.com"),
        ("Sheet2!B3", "#Sheet2!B3"),
        ("'My Sheet'!A1:C4", "#'My Sheet'!A1:C4"),
        ("B3", "#B3"),
        ("#Totals", "#Totals"),  # a name needs the '#'
        ("Totals", "Totals"),  # a plain word stays a word
        ("smb://server/share", "smb://server/share"),
        ("  ", ""),
    ],
)
def test_normalized(typed, target):
    assert linking.normalized(typed) == target


def test_opens_externally():
    assert linking.opens_externally("https://x.org") and linking.opens_externally("MAILTO:a@b.c")
    assert not linking.opens_externally("file:///etc/passwd")
    assert not linking.opens_externally("smb://server/share")
    assert not linking.opens_externally("#A1")


def test_resolve_internal():
    wb, sheet = make({})
    other = Sheet("My Sheet")
    wb.workbook.sheets.append(other)
    wb.execute(SetName("Totals", target_for_range("My Sheet", R("C3:D4"))))
    assert linking.resolve(wb.workbook, sheet, "#B3") == (sheet, R("B3"))
    assert linking.resolve(wb.workbook, sheet, "#'My Sheet'!A1:C4") == (other, R("A1:C4"))
    assert linking.resolve(wb.workbook, sheet, "#totals") == (other, R("C3:D4"))
    for bad in ("#Nowhere!A1", "#Unknown", "#1+2", "https://x.org"):
        with pytest.raises(ValueError):
            linking.resolve(wb.workbook, sheet, bad)


def test_add_edit_remove_with_style_and_undo():
    wb, sheet = make({"A1": "Docs", "B1": "42"})
    wb.execute(sheet_ops.set_link(sheet, 0, 0, "https://gnome.org"))
    assert sheet.links[(0, 0)] == Hyperlink("https://gnome.org")
    assert sheet.raw(0, 0) == "Docs"  # existing text stays
    assert sheet.style(0, 0).underline and sheet.style(0, 0).fg == LINK_FG
    command = sheet_ops.set_link(sheet, 0, 0, "https://gnome.org", "GNOME", "Home page")
    assert command.label == "Edit Link"
    wb.execute(command)
    assert sheet.raw(0, 0) == "GNOME" and sheet.links[(0, 0)].tooltip == "Home page"
    assert sheet_ops.set_link(sheet, 0, 0, "https://gnome.org", "GNOME", "Home page") is None
    wb.execute(sheet_ops.remove_links(sheet, R("A1")))
    assert sheet.links == {} and not sheet.style(0, 0).underline and sheet.style(0, 0).fg is None
    assert sheet.raw(0, 0) == "GNOME"
    wb.undo()
    wb.undo()
    wb.undo()
    assert sheet.links == {} and sheet.raw(0, 0) == "Docs" and not sheet.style(0, 0).underline
    # empty cells show the target; text that would parse as something else stays text
    wb.execute(sheet_ops.set_link(sheet, 2, 0, "#B1"))
    assert sheet.raw(2, 0) == "B1"
    wb.execute(sheet_ops.set_link(sheet, 3, 0, "https://x.org", "=1+1"))
    assert sheet.raw(3, 0) == "'=1+1" and sheet.value(3, 0) == "=1+1"
    assert sheet_ops.remove_links(sheet, R("J10")) is None


def test_remove_links_of_ranges():
    wb, sheet = make({"A1": "a", "A2": "b", "C5": "c", "D9": "d"})
    for name in ("A1", "A2", "C5", "D9"):
        rng = R(name)
        wb.execute(sheet_ops.set_link(sheet, rng.top, rng.left, "https://gnome.org"))
    assert sheet_ops.remove_links(sheet, R("A1:B1")).label == "Remove Link"
    command = sheet_ops.remove_links(sheet, [R("A1:B3"), R("C5")])
    assert command.label == "Remove Links"
    wb.execute(command)
    assert list(sheet.links) == [(8, 3)]
    assert [sheet.style(r, c).underline for r, c in ((0, 0), (1, 0), (4, 2), (8, 3))] == [
        False, False, False, True,
    ]  # fmt: skip
    assert [sheet.raw(r, 0) for r in (0, 1)] == ["a", "b"]
    wb.undo()
    assert len(sheet.links) == 4 and sheet.style(0, 0).underline


def test_hyperlink_formula_is_a_link():
    wb, sheet = make({"B1": "https://gnome.org", "A1": '=HYPERLINK(B1,"GNOME")', "A2": "=1+1"})
    assert linking.link_at(wb.workbook, sheet, 0, 0) == Hyperlink("https://gnome.org")
    assert sheet.value(0, 0) == "GNOME"
    assert linking.link_at(wb.workbook, sheet, 1, 0) is None


def test_follow_structure_and_moves():
    wb, sheet = make({"B2": "x"})
    wb.execute(sheet_ops.set_link(sheet, 1, 1, "https://a.org"))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    assert set(sheet.links) == {(3, 1)}
    wb.execute(MoveCells(sheet, R("B4"), sheet, 0, 0))
    assert set(sheet.links) == {(0, 0)}
    wb.execute(DeleteLines(sheet, Axis.COL, 0, 1))
    assert sheet.links == {}
    for _ in range(3):
        wb.undo()
    assert set(sheet.links) == {(1, 1)}


def test_native_round_trip(tmp_path):
    wb, sheet = make({})
    wb.execute(sheet_ops.set_link(sheet, 0, 0, "https://gnome.org", "GNOME", "Home"))
    wb.execute(sheet_ops.set_link(sheet, 1, 0, "#A1"))
    data = native.to_dict(wb.workbook)["sheets"][0]["links"]
    assert data == {"A1": {"target": "https://gnome.org", "tooltip": "Home"}, "A2": "#A1"}
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].links == sheet.links


def test_xlsx_import_and_export(tmp_path):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Data"
    book.create_sheet("Other")
    ws["A1"], ws["A2"], ws["A3"] = "GNOME", "Go", 42
    ws["A1"].hyperlink = XHyperlink(ref="A1", target="https://gnome.org", tooltip="Home")
    ws["A2"].hyperlink = XHyperlink(ref="A2", location="Other!B2")
    ws["A3"].hyperlink = "https://example.com"
    path = tmp_path / "in.xlsx"
    book.save(path)
    wb, report = open_xlsx(str(path))
    got = wb.workbook.sheets[0].links
    assert got == {
        (0, 0): Hyperlink("https://gnome.org", "Home"),
        (1, 0): Hyperlink("#Other!B2"),
        (2, 0): Hyperlink("https://example.com"),
    }
    assert "hyperlinks" not in report.summary()
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0]
    assert back.links == got
    assert back.value(2, 0) == 42  # the link does not turn the number into text


def test_internal_targets_follow_the_workbook():
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import (
        AddSheet,
        InsertLines,
        MoveCells,
        RenameName,
        RenameSheet,
        SetLinks,
        SetName,
    )
    from exqui.core.model.names import target_for_range
    from exqui.core.model.sheet import Sheet

    wb, sheet = make({"A1": "x", "B5": "target"})
    other = Sheet("Data")
    wb.execute(AddSheet(other, 1))
    wb.execute(SetName("Spot", target_for_range("Sheet1", Range.parse("B5"))))
    wb.execute(
        SetLinks(
            sheet,
            {
                (0, 0): Hyperlink("#B5"),
                (0, 1): Hyperlink("#Spot"),
                (0, 2): Hyperlink("https://x.org"),
            },
        )
    )
    wb.execute(SetLinks(other, {(0, 0): Hyperlink("#Sheet1!B5", "tip")}))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))  # links move down too: now at row 2
    assert sheet.links[(2, 0)].target == "#B7" and other.links[(0, 0)] == Hyperlink(
        "#Sheet1!B7", "tip"
    )
    wb.execute(RenameSheet(sheet, "Main"))
    assert other.links[(0, 0)].target == "#Main!B7"
    wb.execute(RenameName("Spot", "Place"))
    assert sheet.links[(2, 1)].target == "#Place" and sheet.links[(2, 2)].target == "https://x.org"
    wb.execute(MoveCells(sheet, Range.parse("B7"), sheet, 6, 3))  # cut + paste to D7
    assert other.links[(0, 0)].target == "#Main!D7"
    for _ in range(4):
        wb.undo()
    assert other.links[(0, 0)].target == "#Sheet1!B5" and sheet.links[(0, 1)].target == "#Spot"
