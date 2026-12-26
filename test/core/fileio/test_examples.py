# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Example workbooks and CSV files in test/examples (from generate.py)."""

import pytest
from exqui.core.base.address import Range, parse_cell
from exqui.core.base.values import CellError
from exqui.core.features import external
from exqui.core.fileio import csv_io, native, xlsx_io
from exqui.core.model.hyperlink import Hyperlink
from exqui.core.text.localization import NumberLocale
from helpers import EXAMPLES, open_csv, open_native, open_xlsx

FILES = sorted(p.name for p in EXAMPLES.glob("*.xlsx"))
# xlsx and ods get external links as values
EXPORTABLE = [name for name in FILES if name != "network-link.xlsx"]


def load(name):
    return open_xlsx(str(EXAMPLES / name))


def value(wb, sheet, cell):
    return wb.sheet_by_name(sheet).value(*parse_cell(cell))


def test_all_examples_present():
    assert FILES == [
        "basics.xlsx",
        "budget.xlsx",
        "conditional.xlsx",
        "formulas.xlsx",
        "network-link.xlsx",
        "notes.xlsx",
        "pictures.xlsx",
        "pivots.xlsx",
        "validation.xlsx",
    ]


def test_basics():
    wb, report = load("basics.xlsx")
    assert not report
    values, styles = wb.workbook.sheet_by_name("Values"), wb.workbook.sheet_by_name("Styles")
    assert (values.freeze_rows, values.freeze_cols) == (1, 1)
    assert value(wb.workbook, "Values", "B8") == 46095  # 2026-03-14
    assert values.style(*parse_cell("B8")).number_format == "yyyy-mm-dd"
    assert value(wb.workbook, "Values", "E1") == 84 and value(wb.workbook, "Values", "E2") == 825
    assert value(wb.workbook, "Values", "B14") == CellError("#N/A")
    assert styles.merges == [Range.parse("D8:F9")]
    assert styles.style(0, 0).bold and styles.style(1, 0).strikethrough
    assert styles.style(5, 3).border_bottom == "thick"  # D6
    assert styles.style(5, 4).border_bottom == "dashed #c01c28"  # E6
    hidden = wb.workbook.sheet_by_name("Hidden lines")
    assert hidden.rows.hidden == {2} and hidden.cols.hidden == {2}
    assert wb.workbook.sheet_by_name("Secret").hidden
    assert set(wb.workbook.names) == {"answer", "numbers"}
    assert values.links[parse_cell("E4")] == Hyperlink("https://www.gnome.org", "Home page")
    assert values.links[parse_cell("E5")] == Hyperlink("#Styles!D8")


def test_basics_spills():
    wb, _report = load("basics.xlsx")
    sheet = wb.workbook.sheet_by_name("Spills")

    def column(top, n):
        r, c = parse_cell(top)
        return [sheet.value(r + i, c) for i in range(n)]

    assert column("A2", 5) == [1, 2, 3, 4, 5]
    assert column("B2", 5) == [1, 4, 9, 16, 25]
    assert column("E2", 5) == ["Pear", "Apple", "Plum", "Cherry", None]
    assert column("F2", 6) == ["Apple", "Apple", "Cherry", "Pear", "Pear", "Plum"]
    assert [sheet.value(1, c) for c in range(7, 10)] == ["Pear", "Apple", "Plum"]  # H2:J2
    assert sheet.spills[parse_cell("H5")].area == Range.parse("H5:J7")
    assert value(wb.workbook, "Spills", "J9") == 45
    assert sheet.raw(*parse_cell("B2")) == "=A2#^2"


def test_formulas():
    wb, report = load("formulas.xlsx")
    expected = {
        "C2": 3480,  # 3D reference
        "C3": 10,  # array constant
        "C4": 250,  # array arithmetic
        "C5": 900,  # IF inside SUM
        "C6": 250,  # XLOOKUP
        "C7": "mid",
        "C8": "Rent, Food",
        "C9": 1150,  # LET
        "C10": 1150,  # union
        "C12": 46081,  # EOMONTH
        "B20": 40,
    }
    for cell, result in expected.items():
        assert value(wb.workbook, "Formulas", cell) == result, cell
    sheet = wb.workbook.sheet_by_name("Formulas")
    # Exqui cannot calculate these: the stored results are shown
    assert value(wb.workbook, "Formulas", "C14") == 325  # STDEV.P
    assert sheet.cell(*parse_cell("C15")).fallback == -400
    # FILTER is calculated, no stored result needed
    assert (
        value(wb.workbook, "Formulas", "C13") == 900
        and sheet.cell(*parse_cell("C13")).fallback is None
    )
    assert "formulas showing the file's last result" in report.summary()
    table_sheet = wb.workbook.sheet_by_name("Table")
    (table,) = table_sheet.tables
    assert table.name == "Sales" and table.totals and table.columns[3].formula
    assert (
        value(wb.workbook, "Table", "D3") == 6 and value(wb.workbook, "Table", "D5") == 17
    )  # row, totals
    assert value(wb.workbook, "Table", "F1") == 17 and value(wb.workbook, "Table", "F2") == 17


def test_conditional():
    wb, report = load("conditional.xlsx")
    rules = wb.workbook.sheets[0].conditional
    assert [r.kind for r in rules] == ["cell", "cell", "scale", "text", "formula"]
    assert "data bars" in report.summary() and "icon sets" in report.summary()


def test_validation():
    wb, report = load("validation.xlsx")
    assert not report
    rules = wb.workbook.sheet_by_name("Order").validation
    kinds = [r.kind for r in rules]
    assert kinds == ["whole", "decimal", "list", "list", "date", "time", "length", "custom", "any"]
    assert [r.severity for r in rules[:5]] == ["stop", "warning", "stop", "stop", "information"]
    assert rules[2].prompt == "Choose a size" and rules[3].values == ("Colors",)


def test_notes():
    wb, report = load("notes.xlsx")
    notes = wb.workbook.sheets[0].notes
    assert notes[parse_cell("A2")].author == "Reviewer"
    assert notes[parse_cell("E5")].author == ""  # empty in the file
    assert notes[parse_cell("B4")].author == ""  # threaded comment id dropped
    assert "threaded comments" in report.summary()


def test_budget():
    wb, report = load("budget.xlsx")
    assert not report
    sheet = wb.workbook.sheets[0]
    assert value(wb.workbook, "Budget 2026", "F10") == 4170
    assert value(wb.workbook, "Budget 2026", "F13") == "Rent"
    assert value(wb.workbook, "Budget 2026", "F14") == -1980
    assert sheet.merges == [Range.parse("A1:F1")]
    assert sheet.validation and sheet.conditional and sheet.notes


def test_pivots():
    from exqui.core.editing import book_ops

    wb, report = load("pivots.xlsx")
    assert "pivot table layouts" in report.summary()
    by_region, by_quarter = wb.workbook.sheet_by_name("Report").pivots
    assert (by_region.name, by_region.rows, by_region.cols) == (
        "Sales by Region",
        ("Region",),
        ("Product",),
    )
    assert by_region.source_text == "Sales!$A$1:$E$49"
    assert by_quarter.values == (("Units", "sum"), ("Units", "average"), ("Sales", "max"))
    assert by_quarter.filters == (("Quarter", ("Q1", "Q2", "Q3")),)  # Q4 hidden in the file
    assert book_ops.refresh_pivots(wb) == []
    assert (
        value(wb.workbook, "Report", "B3") == "Cocoa"
        and value(wb.workbook, "Report", "A4") == "East"
    )
    assert value(wb.workbook, "Report", "E8") == 12949.2  # grand total of all sales
    assert (
        value(wb.workbook, "Report", "B15") == 846 and value(wb.workbook, "Report", "C16") == 69.5
    )


@pytest.mark.parametrize("name", EXPORTABLE)
def test_xlsx_and_native_round_trips(name, tmp_path):
    wb, _report = load(name)
    out = tmp_path / name
    xlsx_io.save(wb.workbook, str(out))
    exqui = tmp_path / (name + ".exqui")
    native.save(wb.workbook, str(exqui))
    for again in (open_xlsx(str(out))[0].workbook, open_native(str(exqui)).workbook):
        assert [s.name for s in again.sheets] == [s.name for s in wb.workbook.sheets]
        for a, b in zip(wb.workbook.sheets, again.sheets):
            assert {p: c.raw for p, c in a.cells.items() if c.raw} == {
                p: c.raw for p, c in b.cells.items() if c.raw
            }, a.name
            assert a.merges == b.merges and a.notes == b.notes and a.hidden == b.hidden
            assert a.links == b.links
            assert [(t.name, t.range) for t in a.tables] == [(t.name, t.range) for t in b.tables]
            assert [r.kind for r in a.validation] == [r.kind for r in b.validation]
            assert [r.kind for r in a.conditional] == [r.kind for r in b.conditional]
            assert [(d.image, d.alt_text, d.anchor.behavior) for d in a.drawings] == [
                (d.image, d.alt_text, d.anchor.behavior) for d in b.drawings
            ]


def test_network_link(tmp_path):
    wb, report = load("network-link.xlsx")
    assert not report
    assert value(wb.workbook, "Order", "B2") == 4.5  # as last read
    native.save(wb.workbook, str(tmp_path / "link.exqui"))
    for workbook in (wb.workbook, open_native(str(tmp_path / "link.exqui")).workbook):
        assert workbook.sheets[0].raw(1, 1) == "=[Prices.xlsx]Prices!B2"
        (book,) = external.links(workbook).values()
        assert book.path == r"\\fileserver.example\share\Prices.xlsx"
        assert external.windows_server(book.path) == "fileserver.example"


def test_pictures():
    from exqui.core.features import anchoring

    wb, report = load("pictures.xlsx")
    assert not report
    sheet = wb.workbook.sheet_by_name("Pictures")
    moving, keeping, fixed = sheet.drawings
    assert [d.anchor.behavior for d in sheet.drawings] == ["move_and_size", "move", "fixed"]
    assert moving.alt_text == "Blue tile with a sun over a green hill" and fixed.alt_text == ""
    assert moving.image.extension == "png" and moving.image == fixed.image
    assert (moving.anchor.start.row, moving.anchor.start.col) == (2, 1)
    assert [round(v) for v in anchoring.rect(sheet, moving.anchor)[2:]] == [160, 100]
    assert [round(v) for v in anchoring.rect(sheet, keeping.anchor)[2:]] == [120, 80]
    (logo,) = wb.workbook.sheet_by_name("Products").drawings
    products = wb.workbook.sheet_by_name("Products")
    assert logo.alt_text == "Shop logo"
    assert [round(v) for v in anchoring.rect(products, logo.anchor)[2:]] == [80, 50]


GERMAN = NumberLocale(decimal=",", group=".", date_order="dmy", date_sep=".")
CSV_FILES = sorted(p.name for p in EXAMPLES.glob("*.[ct]sv")) + ["utf16.txt"]


def test_all_csv_examples_present():
    assert CSV_FILES == [
        "tabs.tsv",
        "utf8-bom-semicolon.csv",
        "utf8.csv",
        "windows-1252.csv",
        "utf16.txt",
    ]


def test_csv_utf8():
    wb, fmt = open_csv(str(EXAMPLES / "utf8.csv"))
    sheet = wb.workbook.sheets[0]
    assert (fmt.delimiter, fmt.lineterminator, fmt.bom) == (",", "\r\n", False)
    assert sheet.value(1, 0) == "Zoë Ångström" and sheet.value(1, 4) == 'Likes "fika", tea'
    assert sheet.value(3, 4) == "Two\r\nlines" and sheet.value(4, 1) == "北京"
    assert sheet.value(1, 2) == 46037  # 2026-01-15
    assert sheet.value(5, 3) == 1250.5 + 980 - 42.75 + 7


def test_csv_utf8_bom_semicolon():
    wb, fmt = open_csv(str(EXAMPLES / "utf8-bom-semicolon.csv"), GERMAN)
    sheet = wb.workbook.sheets[0]
    assert (fmt.delimiter, fmt.bom) == (";", True)
    assert sheet.value(0, 0) == "Artikel"  # no BOM in the first cell
    assert sheet.value(1, 2) == 4.99 and sheet.value(3, 2) == 1299 and sheet.value(1, 3) == 46095


def test_csv_tabs():
    wb, fmt = open_csv(str(EXAMPLES / "tabs.tsv"))
    sheet = wb.workbook.sheets[0]
    assert (fmt.delimiter, fmt.lineterminator, fmt.final_newline, fmt.pad) == (
        "\t",
        "\n",
        False,
        False,
    )
    assert sheet.value(2, 1) == 2.5 and sheet.value(3, 2) == "quoted\ttab"


def test_csv_other_encodings_are_read_and_saved_as_utf8(tmp_path):
    for name, encoding, cell, text in (
        ("windows-1252.csv", "cp1252", (3, 3), "„Anführungszeichen“"),
        ("utf16.txt", "utf-16", (1, 0), "Тетрадь"),
    ):
        original = (EXAMPLES / name).read_bytes()
        out = tmp_path / name
        out.write_bytes(original)
        wb, fmt = open_csv(str(out), GERMAN)
        assert fmt.encoding == encoding and wb.workbook.sheets[0].value(*cell) == text
        assert csv_io.lost_features(wb.workbook, wb.workbook.sheets[0], fmt) == [
            f"the {csv_io.ENCODING_NAMES[encoding]} encoding (saved as UTF-8)"
        ]
        csv_io.save(wb.workbook.sheets[0], str(out), GERMAN, fmt=fmt)
        # the same text, now UTF-8 with BOM
        assert out.read_bytes() == b"\xef\xbb\xbf" + original.decode(
            "utf-16" if encoding == "utf-16" else encoding
        ).lstrip("\ufeff").encode("utf-8")


def test_csv_encoding_detection_and_guesses():
    assert csv_io.detect((EXAMPLES / "utf8.csv").read_bytes()) == "utf-8"
    assert csv_io.detect((EXAMPLES / "utf16.txt").read_bytes()) == "utf-16"
    cp1252 = (EXAMPLES / "windows-1252.csv").read_bytes()
    assert csv_io.detect(cp1252) is None  # ambiguous
    assert csv_io.guesses(cp1252)[0] == "cp1252"
    for text, codec in (
        ("Город;Сумма\r\nМосква;1 234,50\r\nСанкт-Петербург;99,00\r\n", "cp1251"),
        ("製品,価格\r\nノート,300\r\n鉛筆,80\r\n", "shift_jis"),
        ("Grüße aus Köln;Straße\r\n", "cp1252"),
    ):
        assert csv_io.guesses(text.encode(codec))[0] == codec, codec
    # Greek as Cyrillic, Polish as Western look just as plausible; the right one is still offered
    assert "cp1253" in csv_io.guesses("Πόλη;Ποσό\r\n".encode("cp1253"))
    assert csv_io.encoding_label("cp1251") == "Cyrillic (Windows-1251)"


def test_csv_read_with_a_chosen_encoding(tmp_path):
    path = tmp_path / "odd.csv"
    path.write_bytes("Город;Сумма\r\n".encode("koi8_r"))
    wb, fmt = open_csv(str(path), encoding="koi8_r")
    assert fmt.encoding == "koi8_r" and wb.workbook.sheets[0].value(0, 0) == "Город"


@pytest.mark.parametrize(
    "name", [n for n in CSV_FILES if n not in ("windows-1252.csv", "utf16.txt")]
)
def test_csv_written_back_unchanged(name, tmp_path):
    loc = GERMAN if "semicolon" in name else NumberLocale()
    out = tmp_path / name
    out.write_bytes((EXAMPLES / name).read_bytes())
    wb, fmt = open_csv(str(out), loc)
    csv_io.save(wb.workbook.sheets[0], str(out), loc, fmt=fmt)
    assert out.read_bytes() == (EXAMPLES / name).read_bytes()
