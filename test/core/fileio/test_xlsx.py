# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import datetime as dt

import openpyxl
import pytest
from exqui.core.base.address import Range
from exqui.core.base.values import NAME, REF
from exqui.core.editing.commands import (
    SetCells,
    SetFreeze,
    SetMerges,
    SetName,
    SetSizes,
)
from exqui.core.fileio import xlsx_io
from exqui.core.model.chart import AxisScale
from exqui.core.model.drawing import NO_CROP
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import (
    EXAMPLES,
    make,
    open_xlsx,
    raw,
    ref_target,
    reload_native,
    reload_xlsx,
    val,
)
from openpyxl.styles import Alignment, Font, PatternFill


def excel_file(path):
    """Workbook as Excel would write it, via openpyxl."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Sales Data"
    ws["A1"] = "Item"
    ws["A1"].font = Font(bold=True, color="FF1C71D8", size=14)
    ws["B1"] = "Price"
    ws["B1"].fill = PatternFill("solid", fgColor="FFF6D32D")
    ws["A2"] = "Apple"
    ws["B2"] = 1.5
    ws["B2"].number_format = "0.00"
    ws["A3"] = "0042"  # text that looks like a number
    ws["B3"] = 2
    ws["C2"] = "=B2*2"
    ws["C3"] = '=_xlfn.CONCAT(A2,"!")'
    ws["C4"] = "=SUM([1]Sheet1!A1:A2)"  # other workbook, but the file has no link data
    ws["C5"] = "=_xlfn.FORECAST.LINEAR(1,B:B,A:A)"  # unknown function
    ws["D1"] = dt.datetime(2026, 11, 26)
    ws["D2"] = True
    ws["D3"] = "=1/0"
    ws["E1"] = "wrapped"
    ws["E1"].alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
    ws["E2"].font = Font(italic=True)  # styled but empty
    ws.column_dimensions["A"].width = 20
    ws.row_dimensions[2].height = 30
    ws.freeze_panes = "B2"
    ws.merge_cells("F1:G2")
    other = book.create_sheet("Other")
    other["A1"] = "=SUM('Sales Data'!B2:B3)"
    book.defined_names["Prices"] = openpyxl.workbook.defined_name.DefinedName(
        "Prices", attr_text="'Sales Data'!$B$2:$B$3"
    )
    book.defined_names["Rate"] = openpyxl.workbook.defined_name.DefinedName(
        "Rate", attr_text="0.19"
    )
    other["A2"] = "=SUM(Prices)"
    book.save(path)


def test_import(tmp_path):
    path = tmp_path / "excel.xlsx"
    excel_file(path)
    wb, report = open_xlsx(str(path))
    sheet, other = wb.workbook.sheets
    assert sheet.name == "Sales Data" and other.name == "Other"
    assert val(sheet, "A2") == "Apple" and val(sheet, "B2") == 1.5
    assert val(sheet, "A3") == "0042" and raw(sheet, "A3") == "'0042"
    assert val(sheet, "C2") == 3
    assert raw(sheet, "C3") == '=CONCAT(A2,"!")' and val(sheet, "C3") == "Apple!"
    # files written by openpyxl carry no cached results -> error values remain
    assert val(sheet, "C4") is REF and val(sheet, "C5") is NAME
    assert val(sheet, "D1") == 46352 and sheet.style(0, 3).number_format.startswith("yyyy")
    assert val(sheet, "D2") is True
    assert str(val(sheet, "D3")) == "#DIV/0!"
    a1 = sheet.style(0, 0)
    assert a1.bold and a1.fg == "#1c71d8" and a1.font_size == 14 and a1.font is None
    assert sheet.style(0, 1).bg == "#f6d32d"
    assert sheet.style(1, 1).number_format == "0.00"
    e1 = sheet.style(0, 4)
    assert (e1.align, e1.valign, e1.wrap) == ("center", "top", True)
    assert sheet.style(1, 4).italic and raw(sheet, "E2") == ""
    assert sheet.cols.default == 64 and sheet.cols.size(0) == 140
    assert sheet.rows.default == 20 and sheet.rows.size(1) == 40
    assert (sheet.freeze_rows, sheet.freeze_cols) == (1, 1)
    assert other.value(0, 0) == 3.5 and other.value(1, 0) == 3.5
    assert wb.workbook.names["prices"].ref_text() == "'Sales Data'!$B$2:$B$3"
    skipped = dict(report.skipped)
    assert "merged cells" not in skipped
    assert sheet.merges == [Range.parse("F1:G2")]
    assert skipped["formulas referring to other workbooks without their data"] == 1
    assert skipped["formulas with unsupported functions"] == 1
    assert wb.workbook.names["rate"].ref_text() == "0.19"  # named constants are supported
    assert "names with unsupported definitions" not in skipped
    assert not wb.history.can_undo


def test_import_rejects_garbage(tmp_path):
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"not a zip file")
    with pytest.raises(xlsx_io.XlsxError):
        open_xlsx(str(path))


def test_import_rejects_workbook_without_worksheets(tmp_path, monkeypatch):
    """Also with a workbook-level defined name (no indexing the empty sheet list)."""
    from openpyxl.workbook.defined_name import DefinedName

    book = openpyxl.Workbook()
    book.remove(book.worksheets[0])
    book.defined_names["rate"] = DefinedName("rate", attr_text="0.19")
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *a, **k: book)
    path = tmp_path / "empty.xlsx"
    path.write_bytes(b"PK")
    with pytest.raises(xlsx_io.XlsxError, match="no worksheets"):
        open_xlsx(str(path))


def test_export_and_reimport(tmp_path):
    wb, sheet = make({
        "A1": "Name", "B1": "1.5", "C1": "=B1*2", "D1": "=CONCAT(A1,\"x\")", "E1": "TRUE",
        "F1": "=1/0", "G1": "'007", "H1": "=SUM(Total)",
    })  # fmt: skip
    wb.execute(
        SetCells(
            sheet,
            {
                (0, 0): (
                    "Name",
                    DEFAULT_STYLE.with_(
                        bold=True,
                        italic=True,
                        underline=True,
                        strikethrough=True,
                        fg="#c01c28",
                        bg="#f6d32d",
                        align="center",
                        valign="top",
                        wrap=True,
                        font="Monospace",
                        font_size=16,
                    ),
                )
            },
        )
    )
    wb.execute(
        SetCells(
            sheet,
            {
                (1, 1): ("46352", DEFAULT_STYLE.with_(number_format="yyyy-mm-dd")),
                (2, 1): ("5", DEFAULT_STYLE.with_(number_format="#,##0.00 [$kr]")),
            },
        )
    )
    wb.execute(SetSizes(sheet, "col", {0: 150}))
    wb.execute(SetSizes(sheet, "row", {2: 40}))
    wb.execute(SetFreeze(sheet, 1, 2))
    wb.execute(SetName("Total", ref_target("C1", sheet.name)))
    wb.execute(SetMerges(sheet, [Range.parse("C1:C2"), Range.parse("A4:B5")]))
    path = tmp_path / "export.xlsx"
    xlsx_io.save(wb.workbook, str(path))

    # what other programs see (openpyxl, formulas and cached values)
    book = openpyxl.load_workbook(path)
    ws = book.active
    assert ws["C1"].value == "=B1*2"
    assert ws["D1"].value == '=_xlfn.CONCAT(A1,"x")'  # future function prefix added
    assert ws["G1"].value == "007" and ws["E1"].value is True
    assert ws["A1"].font.b and ws["A1"].font.strike and ws["A1"].fill.fgColor.rgb.endswith("F6D32D")
    assert ws["B3"].number_format == "#,##0.00 [$kr]"
    assert ws.freeze_panes == "C2"
    assert sorted(str(m) for m in ws.merged_cells.ranges) == ["A4:B5", "C1:C2"]
    cached = openpyxl.load_workbook(path, data_only=True).active
    assert cached["C1"].value == 3 and cached["F1"].value == "#DIV/0!"

    # and back into Exqui
    wb2, report = open_xlsx(str(path))
    s2 = wb2.workbook.sheets[0]
    for name in ("A1", "B1", "C1", "D1", "E1", "G1", "H1"):
        assert val(s2, name) == val(sheet, name), name
    assert str(val(s2, "F1")) == "#DIV/0!"
    st = s2.style(0, 0)
    assert (st.bold, st.italic, st.underline, st.strikethrough, st.fg, st.bg, st.align, st.valign,
            st.wrap, st.font, st.font_size) == (True, True, True, True, "#c01c28", "#f6d32d", "center",
                                                "top", True, "Monospace", 16)  # fmt: skip
    assert s2.style(1, 1).number_format == "yyyy-mm-dd" and val(s2, "B2") == 46352
    assert s2.style(2, 1).number_format == "#,##0.00 [$kr]"
    assert s2.cols.size(0) == 150 and s2.rows.size(2) == 40
    # XlsxWriter cannot set a default column width: used columns (at least A-Z) get it explicitly
    assert s2.cols.size(5) == sheet.cols.default and s2.rows.default == sheet.rows.default
    assert (s2.freeze_rows, s2.freeze_cols) == (1, 2)
    # merged ranges; the anchor keeps its formula
    assert sorted(map(str, s2.merges)) == ["A4:B5", "C1:C2"] and raw(s2, "C1") == "=B1*2"
    assert wb2.workbook.names["total"].ref_text() == "Sheet1!$C$1"
    assert not report


def test_export_never_overwrites(tmp_path):
    wb, _ = make({"A1": "x"})
    path = tmp_path / "exists.xlsx"
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        xlsx_io.save(wb.workbook, str(path))
    assert path.read_bytes() == b"original"


def test_default_sizes_saved_natively(tmp_path):
    wb, sheet = make({"A1": "x"})
    sheet.cols.set_default(64)
    sheet.rows.set_default(20)
    s2 = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert (s2.cols.default, s2.rows.default) == (64, 20)


def test_cached_results_for_uncalculable_formulas(tmp_path):
    """Cached results from the file are shown and written back by XlsxWriter."""
    import xlsxwriter

    path = tmp_path / "cached.xlsx"
    book = xlsxwriter.Workbook(str(path))
    ws = book.add_worksheet("S")
    ws.write_number(0, 0, 2)
    ws.write_formula(0, 1, "=_xlfn.FORECAST.LINEAR(1,A1:A2,A1:A2)", None, 42)
    ws.write_formula(0, 2, "=SUM([1]Sheet1!A1:A2)", None, 7)  # unsupported syntax for us
    ws.write_formula(0, 3, "=B1*2", None, 84)
    ws.write_formula(0, 4, "=_xlfn.FORECAST.LINEAR(1,A1:A2,A1:A2)", None, "#N/A")
    book.close()
    wb, report = open_xlsx(str(path))
    sheet = wb.workbook.sheets[0]
    assert raw(sheet, "B1") == "=FORECAST.LINEAR(1,A1:A2,A1:A2)" and val(sheet, "B1") == 42
    assert val(sheet, "C1") == 7 and raw(sheet, "C1") == "=SUM([1]Sheet1!A1:A2)"
    assert val(sheet, "D1") == 84  # dependents use the imported result
    assert str(val(sheet, "E1")) == "#N/A"
    assert report.skipped["formulas showing the file's last result (not recalculated)"] == 3
    # survives the native format, undo and moving; editing drops it
    s2 = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert s2.value(0, 1) == 42 and s2.cell(0, 1).fallback == 42
    wb.execute(SetCells(sheet, {(0, 1): ("=1+1", DEFAULT_STYLE)}))
    assert val(sheet, "B1") == 2 and val(sheet, "D1") == 4
    wb.undo()
    assert val(sheet, "B1") == 42 and val(sheet, "D1") == 84
    from exqui.core.editing.commands import InsertLines, MoveCells

    wb.execute(InsertLines(sheet, "col", 0, 1))
    assert val(sheet, "C1") == 42
    wb.execute(MoveCells(sheet, Range.parse("C1"), sheet, 5, 5))
    assert sheet.value(5, 5) == 42
    wb.undo()
    wb.undo()
    # exported again with the cached result
    exported = tmp_path / "again.xlsx"
    xlsx_io.save(wb.workbook, str(exported))
    cached = openpyxl.load_workbook(exported, data_only=True).active
    assert cached["B1"].value == 42 and cached["C1"].value == 7
    assert openpyxl.load_workbook(exported).active["C1"].value == "=SUM([1]Sheet1!A1:A2)"


def _patch_zip(path, member, transform):
    import zipfile

    with zipfile.ZipFile(path) as z:
        items = [(info, z.read(info.filename)) for info in z.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in items:
            if info.filename == member:
                data = transform(data)
            z.writestr(info, data)


def test_shared_formulas_are_expanded(tmp_path):
    path = tmp_path / "shared.xlsx"
    book = openpyxl.Workbook()
    ws = book.active
    for r in range(1, 4):
        ws.cell(r, 1, r)
        ws.cell(r, 2, f"=A{r}*2")
    book.save(path)

    def make_shared(xml: bytes) -> bytes:
        text = xml.decode()
        text = text.replace("<f>A1*2</f>", '<f t="shared" ref="B1:B3" si="0">A1*2</f>')
        text = text.replace("<f>A2*2</f>", '<f t="shared" si="0"/>')
        text = text.replace("<f>A3*2</f>", '<f t="shared" si="0"/>')
        assert text.count('t="shared"') == 3
        return text.encode()

    _patch_zip(path, "xl/worksheets/sheet1.xml", make_shared)
    wb, _ = open_xlsx(str(path))
    sheet = wb.workbook.sheets[0]
    assert [raw(sheet, f"B{r}") for r in (1, 2, 3)] == ["=A1*2", "=A2*2", "=A3*2"]
    assert val(sheet, "B3") == 6


def test_macros_reported_and_encrypted_rejected(tmp_path):
    path = tmp_path / "macro.xlsm"
    book = openpyxl.Workbook()
    book.active["A1"] = 1
    book.save(path)
    import zipfile

    with zipfile.ZipFile(path, "a") as z:
        z.writestr("xl/vbaProject.bin", b"fake")
    wb, report = open_xlsx(str(path))
    assert (
        report.skipped["macros (not run, not kept)"] == 1 and val(wb.workbook.sheets[0], "A1") == 1
    )
    enc = tmp_path / "secret.xlsx"
    enc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    with pytest.raises(xlsx_io.XlsxError, match="password"):
        open_xlsx(str(enc))


def test_theme_colors(tmp_path):
    from openpyxl.styles.colors import Color

    path = tmp_path / "theme.xlsx"
    book = openpyxl.Workbook()
    ws = book.active
    ws["A1"] = "accent"
    ws["A1"].fill = PatternFill("solid", fgColor=Color(theme=4))
    ws["A2"] = "lighter"
    ws["A2"].fill = PatternFill("solid", fgColor=Color(theme=4, tint=0.5))
    ws["A3"] = "darker text"
    ws["A3"].font = Font(color=Color(theme=4, tint=-0.5))
    ws["A4"] = "automatic"
    ws["A4"].font = Font(color=Color(theme=1))
    book.save(path)
    wb, report = open_xlsx(str(path))
    sheet = wb.workbook.sheets[0]
    accent = xlsx_io._theme_colors(openpyxl.load_workbook(path))[4]
    assert sheet.style(0, 0).bg == accent
    lighter, darker = sheet.style(1, 0).bg, sheet.style(2, 0).fg
    lum = lambda h: sum(int(h[i : i + 2], 16) for i in (1, 3, 5))
    assert lum(lighter) > lum(accent) > lum(darker)
    assert sheet.style(3, 0).fg is None
    assert "theme colors" not in report.skipped
    assert xlsx_io._apply_tint("#808080", 0) == "#808080"
    assert xlsx_io._apply_tint("#000000", 0.5) == "#808080"


def test_progress_and_let_roundtrip(tmp_path):
    wb, _sheet = make({"A1": "4", "B1": "=LET(x,A1*2,y,1,x+y)"})
    path = tmp_path / "let.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    stored = openpyxl.load_workbook(path).active["B1"].value
    assert "_xlpm.x" in stored and "_xlfn.LET" in stored, stored
    seen = []
    wb2, _ = open_xlsx(str(path), progress=seen.append)
    assert (
        raw(wb2.workbook.sheets[0], "B1") == "=LET(x,A1*2,y,1,x+y)"
        and val(wb2.workbook.sheets[0], "B1") == 9
    )
    assert seen == sorted(seen) and seen[-1] == 1.0 and len(seen) >= 3


def test_export_gets_normal_file_permissions(tmp_path):
    import os
    import stat

    wb, _sheet = make({"A1": "1"})
    path = tmp_path / "perm.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    mask = os.umask(0)
    os.umask(mask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~mask
    assert [p.name for p in tmp_path.iterdir()] == ["perm.xlsx"]


def test_dynamic_arrays_roundtrip(tmp_path):
    import zipfile

    from openpyxl import Workbook as XlBook
    from openpyxl.worksheet.formula import ArrayFormula

    wb, _sheet = make({
        "A1": "3", "A2": "1", "A3": "2",
        "C1": "=SORT(A1:A3)", "D1": "=SUM(C1#)", "E2": "=@A1:A3*2", "F1": "=A1:A2", "F2": "x",
    })  # fmt: skip
    path = tmp_path / "spill.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    xml = zipfile.ZipFile(path).read("xl/worksheets/sheet1.xml").decode()
    assert 't="array"' in xml and 'ref="C1:C3"' in xml and "_xlfn._xlws.SORT" in xml
    assert "_xlfn.ANCHORARRAY(C1)" in xml
    assert "<f>A1:A3*2</f>" in xml  # legacy formula: '@' is implied
    back, _report = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert [val(s, f"C{i}") for i in (1, 2, 3)] == [1, 2, 3] and val(s, "D1") == 6
    assert raw(s, "D1") == "=SUM(C1#)" and raw(s, "E2") == "=@A1:A3*2" and val(s, "E2") == 2
    assert str(val(s, "F1")) == "#SPILL!"  # blocked: still a dynamic array formula
    # a file from Excel: cached spilled values are dropped, the array is computed again
    xl = XlBook()
    ws = xl.active
    ws["A1"], ws["A2"] = 5, 6
    ws["B1"] = ArrayFormula("B1:B2", "=A1:A2*2")
    ws["B2"] = 12
    ws["C1"] = "=A1:A2+1"  # legacy formula: implicit intersection
    xl.save(tmp_path / "excel.xlsx")
    back, _report = open_xlsx(str(tmp_path / "excel.xlsx"))
    s = back.workbook.sheets[0]
    assert val(s, "B1") == 10 and val(s, "B2") == 12 and s.cell(1, 1) is None
    assert raw(s, "C1") == "=@A1:A2+1" and val(s, "C1") == 6


def test_lambda_roundtrip(tmp_path):
    import zipfile

    from exqui.core.model.names import parse_definition

    wb, sheet = make({
        "A1": "3", "B1": "=Square(A1)", "B2": "=LET(f,LAMBDA(x,x+1),f(A1))",
        "B3": "=MAP(A1:A2,LAMBDA(v,v*2))",
    })  # fmt: skip
    wb.execute(SetName("Square", parse_definition("=LAMBDA(n,n*n)", "Sheet1")))
    assert val(sheet, "B1") == 9 and val(sheet, "B2") == 4
    path = tmp_path / "lambda.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    book = zipfile.ZipFile(path)
    workbook_xml = book.read("xl/workbook.xml").decode()
    sheet_xml = book.read("xl/worksheets/sheet1.xml").decode()
    assert "_xlfn.LAMBDA(_xlpm.n,_xlpm.n*_xlpm.n)" in workbook_xml
    assert "_xlfn.LET(_xlpm.f,_xlfn.LAMBDA(_xlpm.x,_xlpm.x+1),_xlpm.f(A1))" in sheet_xml
    assert "_xlfn.MAP(" in sheet_xml and "_xlfn.LAMBDA(_xlpm.v" in sheet_xml
    back, report = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert val(s, "B1") == 9 and val(s, "B2") == 4 and val(s, "B4") == 0
    assert raw(s, "B1") == "=Square(A1)" and s.cell(0, 1).fallback is None
    assert "formulas showing the file's last result" not in report.summary()


def test_external_links_from_excel_files(tmp_path):
    from openpyxl import Workbook as XlBook
    from openpyxl.packaging.relationship import Relationship
    from openpyxl.workbook.external_link.external import (
        ExternalBook,
        ExternalCell,
        ExternalLink,
        ExternalRow,
        ExternalSheetData,
        ExternalSheetDataSet,
        ExternalSheetNames,
    )

    xl = XlBook()
    cells = [ExternalCell(r="A1", v="5"), ExternalCell(r="B1", t="str", v="kg")]
    data = ExternalSheetDataSet(
        sheetData=[ExternalSheetData(sheetId=0, row=[ExternalRow(r=1, cell=cells)])]
    )
    link = ExternalLink(
        externalBook=ExternalBook(
            sheetNames=ExternalSheetNames(sheetName=["Price List"]), sheetDataSet=data
        )
    )
    link.file_link = Relationship(
        type="externalLinkPath", Target="../shared/My%20Prices.xlsx", TargetMode="External"
    )
    xl._external_links.append(link)
    ws = xl.active
    ws["A1"] = "='[1]Price List'!A1*2"
    ws["A2"] = "=[1]Price List!B1"  # as some writers store it, unquoted
    ws["A3"] = "=\"[1]x\"&'[1]Price List'!B1"  # inside strings nothing changes
    xl.save(tmp_path / "linked.xlsx")
    wb, _report = open_xlsx(str(tmp_path / "linked.xlsx"))
    s = wb.workbook.sheets[0]
    assert raw(s, "A1") == "='[My Prices.xlsx]Price List'!A1*2"
    book = next(iter(wb.workbook.external.values()))
    assert book.name == "My Prices.xlsx" and book.path == "../shared/My Prices.xlsx"
    assert val(s, "A1") == 10 and val(s, "A2") == "kg" and val(s, "A3") == "[1]xkg"
    path = tmp_path / "out.xlsx"
    assert xlsx_io.save(wb.workbook, str(path)).as_values == 3  # written as values
    back, _ = open_xlsx(str(path))
    assert raw(back.workbook.sheets[0], "A1") == "10" and raw(back.workbook.sheets[0], "A2") == "kg"


def test_external_link_targets():
    for target, path in (
        ("../shared/My%20Prices.xlsx", "../shared/My Prices.xlsx"),
        ("file:///home/u/a.xlsx", "/home/u/a.xlsx"),
        ("file:///C:/My%20Files/a.xlsx", "C:/My Files/a.xlsx"),
        (r"file:///C:\dir\a.xlsx", r"C:\dir\a.xlsx"),
        (r"file:///\\server\share\a.xlsx", r"\\server\share\a.xlsx"),
        ("file://server/share/My%20Prices.xlsx", "//server/share/My Prices.xlsx"),
        ("file:////server/share/a.xlsx", "//server/share/a.xlsx"),
        ("file://localhost/home/u/a.xlsx", "/home/u/a.xlsx"),
        ("file://C:/dir/a.xlsx", "C:/dir/a.xlsx"),
        (r"file://\\server\share\a.xlsx", r"\\server\share\a.xlsx"),
    ):
        assert xlsx_io._link_path(target) == path, target


def _png(width: int, height: int) -> bytes:
    """Minimal one-color PNG."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = b"".join(b"\x00" + b"\x20\x60\xc0" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def test_pictures_roundtrip(tmp_path):
    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring
    from exqui.core.model.drawing import Anchor, Drawing, Image, Marker

    wb, sheet = make({"A1": "x"})
    png = Image(_png(60, 30), "png")
    pictures = [
        Drawing(anchoring.anchored(sheet, 110, 30, 120, 60), png, "Logo", "Company logo"),
        Drawing(Anchor(Marker(5, 0, 3, 4), None, (60.0, 30.0), "move"), png, "Small"),
        Drawing(anchoring.anchored(sheet, 0, 300, 60, 30, "fixed"), png, "Pinned"),
        Drawing(Anchor(Marker(9, 9), None, (10.0, 10.0)), Image(b"<svg xmlns='x'/>", "svg")),
    ]
    wb.execute(SetDrawings(sheet, pictures))
    path = tmp_path / "pictures.xlsx"
    result = xlsx_io.save(wb.workbook, str(path))
    assert result.pictures_skipped == 1  # SVG
    back, report = open_xlsx(str(path))
    got = back.workbook.sheets[0].drawings
    assert [d.name for d in got] and len(got) == 3
    by_alt = {d.alt_text: d for d in got}
    logo = by_alt["Company logo"]
    assert logo.image.data == png.data and logo.anchor.behavior == "move_and_size"
    x, y, w, h = anchoring.rect(back.workbook.sheets[0], logo.anchor)
    assert (round(x), round(y), round(w), round(h)) == (110, 30, 120, 60)
    behaviors = sorted(d.anchor.behavior for d in got)
    assert behaviors == ["fixed", "move", "move_and_size"]
    small = next(d for d in got if d.anchor.behavior == "move")
    assert (small.anchor.start.row, small.anchor.start.col) == (5, 0)
    assert [round(v) for v in anchoring.rect(back.workbook.sheets[0], small.anchor)[2:]] == [60, 30]
    assert "pictures that could not be read" not in report.skipped
    assert next(d for d in got if d.anchor.behavior == "fixed").alt_text == ""  # no file name


def test_picture_anchors_as_excel_writes_them(tmp_path):
    """oneCellAnchor, absoluteAnchor (XlsxWriter writes only twoCellAnchor); crop, shapes."""
    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring
    from exqui.core.model.drawing import Drawing, Image

    wb, sheet = make({"A1": "x"})
    wb.execute(
        SetDrawings(
            sheet, [Drawing(anchoring.anchored(sheet, 0, 0, 10, 10), Image(_png(4, 4), "png"))]
        )
    )
    path = tmp_path / "anchors.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    emu = 9525
    pic = (
        '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{id}" name="{name}" descr="{alt}"/><xdr:cNvPicPr/>'
        '</xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId1"/>{crop}</xdr:blipFill><xdr:spPr/></xdr:pic>'
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<xdr:oneCellAnchor><xdr:from><xdr:col>2</xdr:col><xdr:colOff>{5 * emu}</xdr:colOff>"
        f'<xdr:row>3</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:ext cx="{40 * emu}" cy="{20 * emu}"/>'
        + pic.format(id=2, name="One", alt="one cell", crop='<a:srcRect l="1000"/>')
        + "<xdr:clientData/></xdr:oneCellAnchor>"
        f'<xdr:absoluteAnchor><xdr:pos x="{150 * emu}" y="{52 * emu}"/><xdr:ext cx="{30 * emu}" cy="{30 * emu}"/>'
        + pic.format(id=3, name="Abs", alt="absolute", crop="")
        + "<xdr:clientData/></xdr:absoluteAnchor>"
        "<xdr:twoCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>0</xdr:row>"
        "<xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>1</xdr:col><xdr:colOff>0</xdr:colOff>"
        "<xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to><xdr:sp/><xdr:clientData/></xdr:twoCellAnchor>"
        "</xdr:wsDr>"
    )
    _patch_zip(str(path), "xl/drawings/drawing1.xml", lambda _old: xml)
    back, report = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    one, absolute = s.drawings
    assert (one.name, one.alt_text, one.anchor.behavior) == ("One", "one cell", "move")
    assert one.anchor.end is None and one.anchor.size == (40.0, 20.0)
    assert anchoring.rect(s, one.anchor)[:2] == (s.cols.position(2) + 5, s.rows.position(3))
    assert absolute.anchor.behavior == "fixed"
    assert [round(v) for v in anchoring.rect(s, absolute.anchor)] == [150, 52, 30, 30]
    assert report.skipped["shapes and text boxes"] == 1
    assert one.crop == (0.01, 0.0, 0.0, 0.0) and absolute.crop == (0.0, 0.0, 0.0, 0.0)


def test_charts_roundtrip(tmp_path):
    from dataclasses import replace

    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring, chart_series
    from exqui.core.formula.nodes import String
    from exqui.core.model.drawing import Drawing

    wb, sheet = make({
        "A1": "Month", "B1": "Rent", "C1": "Food",
        "A2": "Jan", "B2": "900", "C2": "250", "A3": "Feb", "B3": "900", "C3": "260",
    })  # fmt: skip
    base = chart_series.from_range(sheet, Range.parse("A1:C3"))
    variants = [
        replace(
            base,
            title="Costs",
            x_title="Month",
            y_title="EUR",
            legend="bottom",
            grouping="stacked",
            data_labels=True,
        ),
        replace(base, kind="bar", x_title="EUR", y_title="Month", grouping="percent"),
        replace(base, kind="scatter", legend="top"),
        replace(base, kind="pie", legend="none", data_labels=True),
        replace(base, kind="line", series=(replace(base.series[0], name=String("Fixed")),)),
    ]
    pictures = [
        Drawing(
            anchoring.anchored(sheet, 400, 20 + i * 300, 360, 240), chart=c, alt_text=f"chart {i}"
        )
        for i, c in enumerate(variants)
    ]
    wb.execute(SetDrawings(sheet, pictures))
    path = tmp_path / "charts.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    back, report = open_xlsx(str(path))
    got = [d.chart for d in back.workbook.sheets[0].drawings]
    assert got == variants, [(g, v) for g, v in zip(got, variants, strict=False) if g != v]
    first = back.workbook.sheets[0].drawings[0]
    assert [round(v) for v in anchoring.rect(back.workbook.sheets[0], first.anchor)] == [
        400,
        20,
        360,
        240,
    ]
    # alt texts come back; unnamed charts get XlsxWriter's names
    assert [(d.name, d.alt_text) for d in back.workbook.sheets[0].drawings] == [
        (f"Chart {i + 1}", f"chart {i}") for i in range(len(variants))
    ]
    assert not report
    # a name given in Excel (patched into the drawing part)
    import zipfile

    renamed = tmp_path / "renamed.xlsx"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(renamed, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "xl/drawings/drawing1.xml":
                data = data.replace(b'name="Chart 2"', b'name="Costs by type"')
            dst.writestr(item, data)
    names = [d.name for d in open_xlsx(str(renamed))[0].workbook.sheets[0].drawings]
    assert names[:3] == ["Chart 1", "Costs by type", "Chart 3"]


def test_drawing_names_survive_export(tmp_path):
    from exqui.core.editing.commands import AddSheet, SetDrawings
    from exqui.core.features import anchoring, chart_series
    from exqui.core.model.drawing import Drawing
    from exqui.core.model.sheet import Sheet

    wb, sheet = make({"A1": "x", "B1": "1", "A2": "y", "B2": "2"})
    png = EXAMPLES / "pictures.xlsx"
    image = open_xlsx(str(png))[0].workbook.sheet_by_name("Pictures").drawings[0].image
    chart = chart_series.from_range(sheet, Range.parse("A1:B2"))
    anchor = lambda y: anchoring.anchored(sheet, 300, y, 200, 100)
    wb.execute(
        SetDrawings(
            sheet,
            [
                Drawing(anchor(0), image, 'Logo "big" & <bold>'),
                Drawing(anchor(120), None, "Sales chart", chart=chart),
                Drawing(anchor(240), image, ""),  # unnamed: XlsxWriter's name
                Drawing(anchor(360), None, "Costs", chart=chart),
            ],
        )
    )
    other = Sheet("Second")
    wb.execute(AddSheet(other, 1))
    wb.execute(
        SetDrawings(other, [Drawing(anchoring.anchored(other, 0, 0, 50, 50), image, "Small")])
    )
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook
    names = sorted(d.name for d in back.sheets[0].drawings)
    assert names == sorted(['Logo "big" & <bold>', "Sales chart", "Picture 2", "Costs"])
    assert [d.name for d in back.sheets[1].drawings] == ["Small"]


@pytest.mark.parametrize("first", ["macro sheet", "missing"])
def test_pictures_stay_on_their_sheet(tmp_path, first):
    """The first of three sheets is no worksheet or its part is missing."""
    import zipfile

    from exqui.core.editing.commands import AddSheet, SetDrawings
    from exqui.core.features import anchoring
    from exqui.core.model.drawing import Drawing, Image
    from exqui.core.model.sheet import Sheet

    wb, sheet = make({"A1": "x"})
    second, third = Sheet("Second"), Sheet("Third")
    wb.execute(AddSheet(second, 1))
    wb.execute(AddSheet(third, 2))
    logo = Drawing(anchoring.anchored(second, 0, 0, 60, 30), Image(_png(60, 30), "png"), "Logo")
    wb.execute(SetDrawings(second, [logo]))
    path = tmp_path / "book.xlsx"
    xlsx_io.save(wb.workbook, str(path))

    changed = tmp_path / "changed.xlsx"
    part, macro_part = "worksheets/sheet1.xml", "macrosheets/sheet1.xml"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(changed, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if first == "macro sheet":  # Excel 4 macros
                name = name.replace(part, macro_part)
                data = data.replace(part.encode(), macro_part.encode())
            elif name == f"xl/{part}":
                continue
            dst.writestr(name, data)

    back, report = open_xlsx(str(changed))
    drawings = {s.name: [d.name for d in s.drawings] for s in back.workbook.sheets}
    expected = {sheet.name: [], "Second": ["Logo"], "Third": []}
    if first == "missing":
        del expected[sheet.name]
    assert drawings == expected
    assert "pictures that could not be read" not in report.skipped


def test_picture_crop_rotation_link_roundtrip(tmp_path):
    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring
    from exqui.core.model.drawing import Drawing
    from exqui.core.model.hyperlink import Hyperlink

    wb, sheet = make({"A1": "x"})
    src = EXAMPLES / "pictures.xlsx"
    image = open_xlsx(str(src))[0].workbook.sheet_by_name("Pictures").drawings[0].image
    anchor = lambda y: anchoring.anchored(sheet, 300, y, 200, 100)
    pictures = [
        Drawing(anchor(0), image, "Cropped", crop=(0.1, 0.2, 0.05, 0.0)),
        Drawing(anchor(120), image, "Turned", rotation=90.0),
        Drawing(anchor(240), image, "Web", link=Hyperlink("https://www.gnome.org", "GNOME")),
        Drawing(anchor(360), image, "Place", link=Hyperlink("#Sheet1!B5")),
        Drawing(anchor(480), image, "Mirror", flip_h=True, flip_v=True, rotation=45.0),
        Drawing(anchor(600), image, "Framed", border=("#c01c28", 3.0)),
    ]
    wb.execute(SetDrawings(sheet, pictures))
    back, report = reload_xlsx(wb.workbook, tmp_path)
    got = back.workbook.sheets[0].drawings
    assert [d.name for d in got] == [d.name for d in pictures]
    assert [tuple(round(v, 4) for v in d.crop) for d in got] == [d.crop for d in pictures]
    assert [d.rotation for d in got] == [0.0, 90.0, 0.0, 0.0, 45.0, 0.0]
    assert [(d.flip_h, d.flip_v, d.border) for d in got][4:] == [
        (True, True, None),
        (False, False, ("#c01c28", 3.0)),
    ]
    assert [d.link for d in got] == [d.link for d in pictures]
    assert not report
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].drawings == pictures


def test_cropping_keeps_the_image_in_place():
    from exqui.core.features import anchoring
    from exqui.core.model.drawing import Drawing, Image

    _wb, sheet = make({})
    d = Drawing(anchoring.anchored(sheet, 100, 50, 200, 100), Image(b"", "png"))
    cut = anchoring.cropped(sheet, d, (0.25, 0.1, 0.25, 0.0))
    assert [round(v) for v in anchoring.rect(sheet, cut.anchor)] == [150, 60, 100, 90]
    whole = anchoring.cropped(sheet, cut, NO_CROP)  # uncropping restores the frame
    assert [round(v) for v in anchoring.rect(sheet, whole.anchor)] == [100, 50, 200, 100]
    assert anchoring.cropped(sheet, d, (0.6, 0, 0.6, 0)).crop[2] == 0.35  # at least 5 % stay


def test_chart_series_colors_roundtrip(tmp_path):
    from dataclasses import replace

    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring, chart_series
    from exqui.core.model.drawing import Drawing

    wb, sheet = make({"A1": "M", "B1": "Rent", "C1": "Food", "A2": "Jan", "B2": "9", "C2": "2",
                      "A3": "Feb", "B3": "8", "C3": "3"})  # fmt: skip
    base = chart_series.from_range(sheet, Range.parse("A1:C3"))
    colored = replace(base, series=(replace(base.series[0], color="#c01c28"), base.series[1]))
    variants = [replace(colored, kind=k) for k in ("column", "line", "area", "scatter")]
    wb.execute(
        SetDrawings(
            sheet,
            [
                Drawing(anchoring.anchored(sheet, 300, 220 * i, 300, 200), chart=c)
                for i, c in enumerate(variants)
            ],
        )
    )
    back = reload_xlsx(wb.workbook, tmp_path)[0].workbook
    assert [[s.color for s in d.chart.series] for d in back.sheets[0].drawings] == [
        ["#c01c28", None]
    ] * 4


def test_chart_axes_combos_trends_points_roundtrip(tmp_path):
    from dataclasses import replace

    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring, chart_series
    from exqui.core.model.drawing import Drawing

    wb, sheet = make({"A1": "M", "B1": "Sales", "C1": "Margin", "A2": "Jan", "B2": "100",
                      "C2": "0.1", "A3": "Feb", "B3": "140", "C3": "0.15",
                      "A4": "Mar", "B4": "120", "C4": "0.12"})  # fmt: skip
    # 3 points: Excel needs a moving average period below the point count
    base = chart_series.from_range(sheet, Range.parse("A1:C4"))
    s0, s1 = base.series
    variants = [
        replace(
            base,
            value_axis=AxisScale(0, 250, "0"),
            secondary_axis=AxisScale(0, 0.25, "0%"),
            series=(
                replace(s0, trendline="polynomial", trend_order=3),
                replace(s1, kind="line", secondary=True),
            ),
        ),
        replace(
            base,
            kind="line",
            series=(
                replace(s0, trendline="moving_average", trend_order=2),
                replace(s1, kind="area"),
            ),
        ),
        replace(base, kind="bar", value_axis=AxisScale(None, 500, "")),
        replace(
            base,
            kind="scatter",
            x_axis=AxisScale(1, 2, "0.0"),
            series=(replace(s0, trendline="exponential"),),
        ),
        replace(base, kind="pie", series=(replace(s0, points=("#c01c28", None)),)),
    ]
    wb.execute(
        SetDrawings(
            sheet,
            [
                Drawing(anchoring.anchored(sheet, 300, 220 * i, 300, 200), chart=c)
                for i, c in enumerate(variants)
            ],
        )
    )
    back, report = reload_xlsx(wb.workbook, tmp_path)
    got = [d.chart for d in back.workbook.sheets[0].drawings]
    for g, v in zip(got, variants, strict=True):
        assert g == v, (g, v)
    assert not report


@pytest.mark.filterwarnings("error")  # XlsxWriter warns about periods Excel rejects
def test_moving_average_period_capped_on_export(tmp_path):
    from dataclasses import replace

    from exqui.core.editing.commands import SetDrawings
    from exqui.core.features import anchoring, chart_series
    from exqui.core.model.drawing import Drawing

    wb, sheet = make({"A1": "M", "B1": "Sales", "A2": "Jan", "B2": "100", "A3": "Feb",
                      "B3": "140", "A4": "Mar", "B4": "120"})  # fmt: skip
    charts = []
    for area in ("A1:B4", "A1:B3"):  # 3 and 2 points
        base = chart_series.from_range(sheet, Range.parse(area))
        s0 = replace(base.series[0], trendline="moving_average", trend_order=5)
        charts.append(replace(base, series=(s0,)))
    wb.execute(
        SetDrawings(
            sheet,
            [
                Drawing(anchoring.anchored(sheet, 300, 220 * i, 300, 200), chart=c)
                for i, c in enumerate(charts)
            ],
        )
    )
    back, _report = reload_xlsx(wb.workbook, tmp_path)
    three, two = (d.chart.series[0] for d in back.workbook.sheets[0].drawings)
    assert (three.trendline, three.trend_order) == ("moving_average", 2)
    assert two.trendline is None  # Excel has no valid period below 2 points


def test_trim_references_roundtrip(tmp_path):
    wb, sheet = make({
        "A1": "1", "A2": "2", "B1": "=SUM(A:.A)", "B2": "=A1.:.A9", "B3": "=ROWS(TRIMRANGE(A1:A9))",
    })  # fmt: skip
    path = tmp_path / "trim.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    ws = openpyxl.load_workbook(path).active
    assert ws["B1"].value == "=SUM(_xlfn._TRO_TRAILING(A:A))"
    assert ws["B3"].value.text == "=ROWS(_xlfn.TRIMRANGE(A1:A9))"  # Excel: a dynamic array
    wb2, _report = open_xlsx(str(path))
    s2 = wb2.workbook.sheets[0]
    for name in ("B1", "B2", "B3"):
        assert (raw(s2, name), val(s2, name)) == (raw(sheet, name), val(sheet, name)), name


def test_implicit_intersection_kept_next_to_array_functions(tmp_path):
    # XlsxWriter stores these as dynamic arrays, where the legacy form's '@' is not implied
    wb, sheet = make({
        "A1": "1", "A2": "2",
        "B1": "=ROWS(TRIMRANGE(A1:A9))+@A1:A2", "C1": "=ROWS(FILTER(A1:A2,A1:A2>0))+@A1:A2",
    })  # fmt: skip
    back, _report = reload_xlsx(wb.workbook, tmp_path)
    s2 = back.workbook.sheets[0]
    for name in ("B1", "C1"):
        assert (raw(s2, name), val(s2, name)) == (raw(sheet, name), val(sheet, name)), name
        assert val(s2, name) == 3
