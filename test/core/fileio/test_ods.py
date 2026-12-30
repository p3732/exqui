# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""ODS: reading LibreOffice-style files, writing, round trips."""

import io
import zipfile
from xml.etree.ElementTree import fromstring
from xml.sax.saxutils import quoteattr

import pytest
from exqui.core.base.address import Range, parse_cell
from exqui.core.base.values import CellError
from exqui.core.editing.commands import SetCells, SetFreeze, SetMerges, SetName, SetSizes
from exqui.core.editing.document import Document
from exqui.core.fileio import xlsx_io
from exqui.core.fileio.ods import formula, numbers, reader, writer
from exqui.core.fileio.ods.common import MIMETYPE, NS, XMLNS, q
from exqui.core.model.hyperlink import Hyperlink
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import EXAMPLES, XLSX_EXAMPLES, make, raw, ref_target, val

# ------------------------------------------------------------------ LibreOffice-style files


def ods_file(content: str, settings: str | None = None, mimetype: str = MIMETYPE) -> bytes:
    """Zipped .ods around office:spreadsheet content."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("mimetype", mimetype, compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "content.xml",
            f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {XMLNS}'
            ' office:version="1.3"><office:automatic-styles>'
            '<style:style style:name="ta2" style:family="table">'
            '<style:table-properties table:display="false"/></style:style>'
            '<style:style style:name="ce1" style:family="table-cell">'
            '<style:text-properties fo:font-weight="bold" fo:color="#c01c28"/></style:style>'
            '<number:percentage-style style:name="N1"><number:number number:decimal-places="1"'
            ' number:min-integer-digits="1"/><number:text>%</number:text>'
            "</number:percentage-style>"
            '<style:style style:name="ce2" style:family="table-cell" style:data-style-name="N1"/>'
            "</office:automatic-styles><office:body><office:spreadsheet>"
            f"{content}</office:spreadsheet></office:body></office:document-content>",
        )
        if settings is not None:
            z.writestr(
                "settings.xml",
                f"<office:document-settings {XMLNS}><office:settings>{settings}"
                "</office:settings></office:document-settings>",
            )
    return buffer.getvalue()


def load(data: bytes):
    wb, report = reader.load_data(data)
    return Document(wb), report


def cell(value: str = "", **attrs) -> str:
    text = " ".join(
        f"{k.replace('__', ':').replace('_', '-')}={quoteattr(v)}" for k, v in attrs.items()
    )
    body = f"<text:p>{value}</text:p>" if value else ""
    return f"<table:table-cell {text}>{body}</table:table-cell>"


BOOK = (
    '<table:table table:name="Data 1">'
    '<table:table-column table:number-columns-repeated="4"/>'
    "<table:table-row>"
    + cell("2", office__value_type="float", office__value="2", table__style_name="ce1")
    + cell("Pear", office__value_type="string", table__number_columns_spanned="2")
    + "<table:covered-table-cell/>"
    + cell("50.0%", office__value_type="percentage", office__value="0.5", table__style_name="ce2")
    + "</table:table-row><table:table-row>"
    + cell("3", office__value_type="float", office__value="3", table__number_columns_repeated="2")
    + cell("TRUE", office__value_type="boolean", office__boolean_value="true")
    + cell("2026-03-14", office__value_type="date", office__date_value="2026-03-14")
    + "</table:table-row><table:table-row>"
    + cell("5", table__formula="of:=SUM([.A1:.A2])", office__value_type="float", office__value="5")
    + cell("4", table__formula="of:=[$'Data 1'.$A$1]*2", office__value_type="float")
    + cell("ab", table__formula='of:=COM.MICROSOFT.CONCAT("a";"b")', office__value_type="string")
    + cell("1", table__formula="of:=IF(TRUE();1;0)", office__value_type="float")
    + "</table:table-row><table:table-row>"
    + '<table:table-cell office:value-type="string"><office:annotation><dc:creator>A</dc:creator>'
    "<text:p>Check this</text:p></office:annotation><text:p>"
    '<text:a xlink:href="https://www.gnome.org">Home</text:a></text:p></table:table-cell>'
    + '<table:table-cell table:content-validation-name="val1"/>'
    + "</table:table-row></table:table>"
    '<table:table table:name="Secret" table:style-name="ta2"><table:table-row>'
    + cell("x", office__value_type="string")
    + "</table:table-row></table:table>"
    "<table:named-expressions>"
    '<table:named-range table:name="numbers" table:base-cell-address="$\'Data 1\'.$A$1"'
    " table:cell-range-address=\"$'Data 1'.$A$1:.$A$2\"/>"
    '<table:named-expression table:name="rate" table:base-cell-address="$\'Data 1\'.$A$1"'
    ' table:expression="0.19"/>'
    "</table:named-expressions>"
)

VALIDATION = (
    "<table:content-validations>"
    '<table:content-validation table:name="val1" table:allow-empty-cell="true"'
    ' table:condition=\'of:cell-content-is-in-list("S";"M")\''
    " table:base-cell-address=\"'Data 1'.B4\"/>"
    "</table:content-validations>"
)

SETTINGS = (
    '<config:config-item-set config:name="ooo:view-settings">'
    '<config:config-item-map-indexed config:name="Views"><config:config-item-map-entry>'
    '<config:config-item-map-named config:name="Tables">'
    '<config:config-item-map-entry config:name="Data 1">'
    '<config:config-item config:name="HorizontalSplitMode" config:type="short">2</config:config-item>'
    '<config:config-item config:name="VerticalSplitMode" config:type="short">2</config:config-item>'
    '<config:config-item config:name="HorizontalSplitPosition" config:type="int">1'
    "</config:config-item>"
    '<config:config-item config:name="VerticalSplitPosition" config:type="int">2'
    "</config:config-item>"
    "</config:config-item-map-entry></config:config-item-map-named>"
    "</config:config-item-map-entry></config:config-item-map-indexed></config:config-item-set>"
)


def test_reads_a_file_as_libreoffice_writes_it():
    doc, report = load(ods_file(VALIDATION + BOOK, SETTINGS))
    sheet, secret = doc.workbook.sheets
    assert sheet.name == "Data 1" and secret.hidden and not sheet.hidden
    assert val(sheet, "A1") == 2 and sheet.style(0, 0).bold and sheet.style(0, 0).fg == "#c01c28"
    assert val(sheet, "B1") == "Pear" and sheet.merges == [Range.parse("B1:C1")]
    assert val(sheet, "D1") == 0.5 and sheet.style(0, 3).number_format == "0.0%"
    assert val(sheet, "A2") == 3 and val(sheet, "B2") == 3  # repeated cell
    assert val(sheet, "C2") is True
    assert val(sheet, "D2") == 46095  # 2026-03-14
    assert raw(sheet, "A3") == "=SUM(A1:A2)" and val(sheet, "A3") == 5
    assert raw(sheet, "B3") == "='Data 1'!$A$1*2" and val(sheet, "B3") == 4
    assert raw(sheet, "C3") == '=CONCAT("a","b")' and val(sheet, "C3") == "ab"
    assert raw(sheet, "D3") == "=IF(TRUE,1,0)"
    assert sheet.links[parse_cell("A4")] == Hyperlink("https://www.gnome.org")
    assert sheet.notes[parse_cell("A4")].text == "Check this"
    assert len(sheet.validation) == 1 and sheet.validation[0].ranges == (Range.parse("B4"),)
    assert doc.workbook.names["numbers"].ref_text() == "'Data 1'!$A$1:$A$2"
    assert doc.workbook.names["rate"].ref_text() == "0.19"
    assert (sheet.freeze_rows, sheet.freeze_cols) == (2, 1)
    assert not report


@pytest.mark.parametrize(
    ("data", "match"),
    [
        (b"not a zip file", "OpenDocument"),
        (ods_file(BOOK, mimetype="application/vnd.oasis.opendocument.text"), "spreadsheet"),
    ],
    ids=["not a zip file", "text document"],
)
def test_rejects_other_files(data, match):
    with pytest.raises(reader.OdsError):
        reader.load_data(data)


def test_rejects_a_file_without_content():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("mimetype", MIMETYPE)
    with pytest.raises(reader.OdsError):
        reader.load_data(buffer.getvalue())


# ------------------------------------------------------------------ writing


def test_export_and_reimport(tmp_path):
    doc, sheet = make({
        "A1": "Name", "B1": "1.5", "C1": "=B1*2", "D1": "=CONCAT(A1,\"x\")", "E1": "TRUE",
        "F1": "=1/0", "G1": "'007", "H1": "=SUM(Total)", "A2": "=TEXTJOIN(\",\",TRUE,A1:B1)",
    })  # fmt: skip
    style = DEFAULT_STYLE.with_(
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
        border_bottom="thick",
    )
    doc.execute(SetCells(sheet, {(0, 0): ("Name", style)}))
    date_style = DEFAULT_STYLE.with_(number_format="yyyy-mm-dd")
    doc.execute(SetCells(sheet, {(1, 1): ("46352", date_style)}))
    doc.execute(SetSizes(sheet, "col", {0: 150}))
    doc.execute(SetSizes(sheet, "row", {2: 40}))
    doc.execute(SetFreeze(sheet, 1, 2))
    doc.execute(SetName("Total", ref_target("C1", sheet.name)))
    doc.execute(SetMerges(sheet, [Range.parse("C1:C2"), Range.parse("A4:B5")]))
    path = tmp_path / "export.ods"
    result = writer.save(doc.workbook, str(path))
    assert result == writer.ExportResult()

    with zipfile.ZipFile(path) as z:
        first = z.infolist()[0]
        assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
        assert z.read("mimetype").decode() == MIMETYPE
        content = z.read("content.xml").decode()
        assert 'table:formula="of:=[.B1]*2"' in content
        assert "COM.MICROSOFT.TEXTJOIN" in content
        # LibreOffice reads the set name as a QName: undeclared, it drops the frozen panes
        settings = z.read("settings.xml").decode()
        assert 'config:name="ooo:view-settings"' in settings
        assert f'xmlns:ooo="{NS["ooo"]}"' in settings

    back, report = load(path.read_bytes())
    s2 = back.workbook.sheets[0]
    for name in ("A1", "B1", "C1", "D1", "E1", "G1", "H1", "A2"):
        assert (raw(s2, name), val(s2, name)) == (raw(sheet, name), val(sheet, name)), name
    assert val(s2, "F1") == CellError("#DIV/0!")
    assert s2.style(0, 0) == style
    assert s2.style(1, 1).number_format == "yyyy-mm-dd" and val(s2, "B2") == 46352
    assert s2.cols.size(0) == 150 and s2.rows.size(2) == 40
    assert s2.cols.default == sheet.cols.default and s2.rows.default == sheet.rows.default
    assert (s2.freeze_rows, s2.freeze_cols) == (1, 2)
    assert sorted(map(str, s2.merges)) == ["A4:B5", "C1:C2"]
    assert back.workbook.names["total"].ref_text() == "Sheet1!$C$1"
    assert not report


def test_export_never_overwrites_unless_asked(tmp_path):
    doc, _sheet = make({"A1": "x"})
    path = tmp_path / "exists.ods"
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        writer.save(doc.workbook, str(path))
    assert path.read_bytes() == b"original"
    writer.save(doc.workbook, str(path), overwrite=True)
    assert load(path.read_bytes())[0].workbook.sheets[0].value(0, 0) == "x"


def test_export_tells_what_is_lost():
    from exqui.core.model.protection import SheetProtection

    doc, sheet = make({"A1": "x"})
    sheet.protection = SheetProtection()
    result, _data = writer.to_bytes(doc.workbook)
    assert result.lost == ("sheet protection",)


def summary(wb):
    """What an ods round trip keeps: all but table references."""
    sheets = []
    for s in wb.sheets:
        cells = {
            k: (
                "formula" if s.name == "Table" and c.formula is not None else c.raw,
                round(c.value, 9) if isinstance(c.value, float) else c.value,
                c.style.with_(number_format=_merged_literals(c.style.number_format)),
            )
            for k, c in s.cells.items()
        }
        drawings = [
            (d.name, d.alt_text, d.chart, d.image.data if d.image else None, d.anchor.behavior)
            for d in s.drawings
        ]
        sheets.append((
            s.name, s.hidden, s.freeze_rows, s.freeze_cols, cells, sorted(s.merges),
            dict(s.notes), dict(s.links), s.conditional, s.validation, drawings,
            s.cols.default, dict(s.cols.sizes), s.rows.default, dict(s.rows.sizes),
            sorted(s.rows.hidden), sorted(s.cols.hidden),
        ))  # fmt: skip
    return sheets, sorted((n.name, n.ref_text()) for n in wb.names.values())


def _merged_literals(code: str) -> str:
    """Spaces before a quoted text come back inside it: 0 "€" -> 0" €" (same display)."""
    return code.replace('0 "€"', '0" €"')


@pytest.mark.parametrize(
    "name",
    # external links are written as values
    [name for name in XLSX_EXAMPLES if name != "network-link.xlsx"],
)
def test_examples_roundtrip(name):
    wb, xlsx_report = xlsx_io.load(str(EXAMPLES / name))
    Document(wb)
    _result, data = writer.to_bytes(wb)
    back, report = load(data)
    assert summary(back.workbook) == summary(wb)
    # cached results of unsupported functions stay
    assert set(dict(report.skipped)) <= set(dict(xlsx_report.skipped)) | {
        "formulas showing the file's last result (not recalculated)"
    }


# ------------------------------------------------------------------ formulas


@pytest.mark.parametrize(
    ("odf", "excel"),
    [
        ("of:=SUM([.A1:.B2];1)", "=SUM(A1:B2,1)"),
        ("of:=[$'Sheet 1'.$A$1]", "='Sheet 1'!$A$1"),
        ("of:=SUM([$Jan.B2:$Mar.B3])", "=SUM(Jan:Mar!B2:B3)"),
        ("of:=SUM([.A1:.A2]~[.C1])", "=SUM((A1:A2,C1))"),
        ("of:=SUM([.A1:.C3]![.B2:.D4])", "=SUM(A1:C3 B2:D4)"),
        ("of:={1;2|3;4}", "={1,2;3,4}"),
        ("of:=COM.MICROSOFT.TEXTJOIN(\",\";TRUE();[.A1:.A3])", '=TEXTJOIN(",",TRUE,A1:A3)'),
        ('of:=IF([.A1]<>"";1;0)', '=IF(A1<>"",1,0)'),
        ("of:=-[.A1]^2%", "=-A1^2%"),
    ],
)  # fmt: skip
def test_formulas_from_odf(odf, excel):
    assert formula.read(odf, dynamic=True)[0] == excel


def test_formulas_write_and_read_back():
    for text in ["=SUM(A1:B2,1)", "='Sheet 1'!$A$1+Rate", "=XLOOKUP(1,A:A,B:B)", "=(1+2)*3",
                 '=IF(A1="x",TRUE,FALSE)', "={1,2;3,4}", "=-A1^2%"]:  # fmt: skip
        raw_text, tree, problem = formula.read(text.replace("=", "msoxl:=", 1), dynamic=True)
        assert problem is None and raw_text == text
        assert formula.read(formula.write(tree), dynamic=True)[0] == text, text


def test_unknown_formula_namespace_is_a_problem():
    assert formula.read("ooow:=[.A1]", dynamic=True)[2] == "syntax"


# ------------------------------------------------------------------ number formats


@pytest.mark.parametrize(
    "code",
    [
        "0", "0.00", "#,##0.00;[Red]-#,##0.00", '"€ "#,##0.00', "0.0%", "0.00E+00",
        "yyyy-mm-dd", "mmmm d, yyyy", "dd.mm.yyyy hh:mm", "hh:mm:ss.00", "[h]:mm:ss", "h:mm AM/PM", "@", '#,##0;(#,##0);"zero"',
        '0.00" kg"', "* #,##0.00", "#,##0.00 [$€-407]", "[$CHF-807] #,##0.00", "#,##0.00 [$kr]",
        "#,##0.00 [$€-40C];[Red]-#,##0.00 [$€-40C]",
    ],
)  # fmt: skip
def test_number_formats_roundtrip(code):
    xml = "".join(numbers.to_styles(code, "N1"))
    root = fromstring(f'<r xmlns:number="{NS["number"]}" xmlns:style="{NS["style"]}"'
                      f' xmlns:fo="{NS["fo"]}">{xml}</r>')  # fmt: skip
    styles = {el.get(q("style:name")): el for el in root}
    assert numbers.to_code("N1", styles) == code


def test_currency_symbols_keep_their_language():
    xml = "".join(numbers.to_styles("#,##0.00 [$€-407]", "N1"))
    assert xml.startswith('<number:currency-style style:name="N1">')
    assert '<number:currency-symbol number:language="de" number:country="DE">€<' in xml
    # as LibreOffice writes it: language on the style and on the symbol
    lo = (
        '<number:currency-style style:name="N1" number:language="en" number:country="US">'
        '<number:currency-symbol number:language="de" number:country="CH">CHF</number:currency-symbol>'
        '<number:text> </number:text><number:number number:decimal-places="2"'
        ' number:min-decimal-places="2" number:min-integer-digits="1" number:grouping="true"/>'
        "</number:currency-style>"
    )
    root = fromstring(f'<r xmlns:number="{NS["number"]}" xmlns:style="{NS["style"]}">{lo}</r>')
    assert numbers.to_code("N1", {"N1": root[0]}) == "[$CHF-807] #,##0.00"
    # no language: still a currency; no symbol ([$-407]): nothing
    plain = lo.replace(' number:language="de" number:country="CH"', "")
    root = fromstring(f'<r xmlns:number="{NS["number"]}" xmlns:style="{NS["style"]}">{plain}</r>')
    assert numbers.to_code("N1", {"N1": root[0]}) == "[$CHF] #,##0.00"
    assert "currency-symbol" not in "".join(numbers.to_styles("[$-407]#,##0", "N1"))


def test_trim_references_are_written_trimmed():
    doc, _sheet = make({
        "A2": "1", "A3": "2", "B1": "=SUM(A:.A)", "B2": "=SUM(A1.:.A9)", "B3": "=SUM(C1:.C9)",
    })  # fmt: skip
    _result, data = writer.to_bytes(doc.workbook)
    content = zipfile.ZipFile(io.BytesIO(data)).read("content.xml").decode()
    # written as currently trimmed
    assert 'table:formula="of:=SUM([.A$1:.A$3])"' in content  # rows of A:A are absolute
    assert 'table:formula="of:=SUM([.A2:.A3])"' in content
    assert 'table:formula="of:=SUM(#REF!)"' in content  # nothing left
