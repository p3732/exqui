# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""CSV write-back: format and unchanged fields kept, lost features listed."""

from exqui.core.base.address import Axis, Range
from exqui.core.editing.commands import InsertLines, SetCells, SetMerges, SetNotes
from exqui.core.fileio import csv_io
from exqui.core.model.notes import Note
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.text.localization import NumberLocale
from helpers import open_csv

SAMPLE = (
    "Name,Date,Amount,Code,Big,Calc,Note\r\n"
    'Apple,2026-01-02,1.50,007,12345678901234567890,=1+2,"a, b"\r\n'
    "Pear,,1e3,0042,1,=2*3,x\r\n"
)


_DEFAULT_LOCALE = NumberLocale()


def roundtrip(tmp_path, data: bytes, loc=_DEFAULT_LOCALE):
    src = tmp_path / "in.csv"
    src.write_bytes(data)
    wb, fmt = open_csv(str(src), loc)
    return wb, fmt, src


def test_unchanged_file_is_written_back_identically(tmp_path):
    wb, fmt, src = roundtrip(tmp_path, SAMPLE.encode())
    assert wb.workbook.sheets[0].value(1, 5) == 3  # the formula is calculated
    csv_io.save(wb.workbook.sheets[0], str(src), fmt=fmt)
    assert src.read_bytes() == SAMPLE.encode()


def test_format_is_kept(tmp_path):
    german = NumberLocale(decimal=",", group=".", date_order="dmy", date_sep=".")
    for data in (
        b"\xef\xbb\xbfa,b\nc,d",  # BOM, \n, no final newline, comma despite the locale
        b"a;b;c\r\nd;;\r\n",  # trailing empty fields of a rectangular file
        b"x\ty\n1\n",  # tabs, rows of different length
        b"'d,e',f\n'g,h',i\n",  # quoted with '
    ):
        wb, fmt, src = roundtrip(tmp_path, data, german)
        csv_io.save(wb.workbook.sheets[0], str(src), german, fmt=fmt)
        assert src.read_bytes() == data, data


def test_changed_cells_are_written_as_displayed(tmp_path):
    wb, fmt, src = roundtrip(tmp_path, SAMPLE.encode())
    sheet = wb.workbook.sheets[0]
    wb.execute(InsertLines(sheet, Axis.ROW, 1, 1))  # the kept texts follow the cells
    wb.execute(SetCells(sheet, {(2, 3): ("8", DEFAULT_STYLE), (3, 5): ("=A1", DEFAULT_STYLE)}))
    csv_io.save(sheet, str(src), fmt=fmt)
    lines = src.read_text().splitlines()
    assert lines[1] == ",,,,,,"
    assert lines[2] == 'Apple,2026-01-02,1.50,8,12345678901234567890,=1+2,"a, b"'
    assert lines[3] == "Pear,,1e3,0042,1,Name,x"  # a new formula: its result
    wb.undo()  # the old content comes back with its text
    csv_io.save(sheet, str(src), fmt=fmt)
    assert src.read_text().splitlines()[2].split(",")[3] == "007"


def test_lost_features(tmp_path):
    wb, _fmt, _src = roundtrip(tmp_path, SAMPLE.encode())
    sheet = wb.workbook.sheets[0]
    assert csv_io.lost_features(wb.workbook, sheet) == []  # formulas read from the file stay
    wb.execute(SetCells(sheet, {(5, 0): ("=1", DEFAULT_STYLE.with_(bold=True))}))
    wb.execute(SetMerges(sheet, [Range.parse("A8:B8")]))
    wb.execute(SetNotes(sheet, {(0, 0): Note("n")}))
    assert csv_io.lost_features(wb.workbook, sheet) == [
        "1 formula (saved as its result)",
        "cell formatting (fonts, colors, borders, alignment)",
        "merged cells",
        "notes",
    ]


def test_delimiters():
    from exqui.core.text.localization import CANONICAL

    clear = {
        "x;y\n1;2\n": ";",
        "Key\tValue\tExtra\nalpha\t1\nbeta\t2\tnote, comma\n": "\t",  # ragged rows
        "Artikel;Preis\nMüsli;4,99\nKäse;12,50\n": ";",  # decimal commas
        "a\nb\n": ",",  # one column: no delimiter at all
    }
    for text, expected in clear.items():
        ranked, is_clear = csv_io.delimiters(text, CANONICAL)
        assert ranked[0] == expected and is_clear, text
        assert sorted(ranked) == sorted(csv_io.DELIMITERS)
    # both split every record evenly / none splits nearly all records
    assert csv_io.delimiters("a,b;c\nd,e;f\n") == ([",", ";", "\t", "|"], False)
    assert csv_io.delimiters("Name;Wert\nx\n")[0][0] == ";"
    assert not csv_io.delimiters("Name;Wert\nx\n")[1]


def test_apostrophes_in_text_are_no_quotes(tmp_path):
    # sniffer guesses ' as quote
    data = (
        "Key,Component,Description\n"
        "A-1,'Legacy',\"Two lines,\nsecond\"\n"
        "A-2,'Export','Save as' is greyed out\n"
        'A-3,\'Import\',"Says ""hi"", ok"\n'
    ).encode()
    wb, fmt, src = roundtrip(tmp_path, data)
    sheet = wb.workbook.sheets[0]
    assert (fmt.quotechar, fmt.doublequote) == ('"', True)
    assert sheet.extent() == (4, 3)
    assert sheet.value(1, 2) == "Two lines,\nsecond"
    assert sheet.value(3, 2) == 'Says "hi", ok'
    text = data.decode()
    assert csv_io.preview_rows(text, ",", 4)[1] == ["A-1", "'Legacy'", "Two lines,\nsecond"]
    csv_io.save(sheet, str(src), fmt=fmt)
    assert src.read_bytes() == data


def test_read_with_a_chosen_delimiter(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("a,b;c\nd,e;f\n")
    wb, fmt = open_csv(str(path), delimiter=";")
    assert fmt.delimiter == ";" and wb.workbook.sheets[0].value(0, 0) == "a,b"
    csv_io.save(wb.workbook.sheets[0], str(path), fmt=fmt)
    assert path.read_text() == "a,b;c\nd,e;f\n"
    assert csv_io.preview_rows("a;b\nc;d\ne\n", ";", 2) == [["a", "b"], ["c", "d"]]
