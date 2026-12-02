# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import datetime as dt
import os

import pytest
from exqui.core.base import dates
from exqui.core.base.address import Range
from exqui.core.base.values import REF
from exqui.core.editing.autofill import fill
from exqui.core.editing.clipboard import copy_block, parse_tsv
from exqui.core.editing.commands import DeleteLines, InsertLines, SetCells, SetSizes
from exqui.core.fileio import csv_io, native
from exqui.core.formula.refshift import shift_raw
from exqui.core.model.sheet import DEFAULT_STYLE, LineSizes
from exqui.core.text.formatting import format_value, parse_input
from helpers import make, open_csv, open_native, put, raw, snapshot, val


def test_axis():
    ax = LineSizes(10, 1000)
    ax.set_size(2, 30)
    ax.set_size(5, 0)
    assert ax.position(0) == 0
    assert ax.position(3) == 50
    assert ax.position(6) == 70
    assert ax.index_at(49) == 2 and ax.index_at(50) == 3
    assert ax.index_at(65) == 4
    assert ax.index_at(70) == 6  # index 5 has zero size
    ax.insert(0, 1)
    assert ax.size(3) == 30
    removed = ax.delete(3, 1)
    assert removed == {3: 30} and ax.size(2) == 10


@pytest.mark.parametrize("text,value,fmt", [
    ("42", 42.0, None), ("-1.5", -1.5, None), ("1,234.5", 1234.5, "#,##0.0"),
    ("12%", 0.12, "0%"), ("1e3", 1000.0, "0.00E+00"), ("TRUE", True, None),
    ("'007", "007", None), ("hello", "hello", None), ("1.2.3", "1.2.3", None),
    ("2026-11-26", dates.to_serial(dt.date(2026, 11, 26)), "yyyy-mm-dd"),
    ("26.11.2026", "26.11.2026", None),   # canonical parsing knows only ISO dates
    ("12:30", 0.5208333333333334, "hh:mm"), ("-", "-", None), (".", ".", None),
])  # fmt: skip
def test_parse_input(text, value, fmt):
    p = parse_input(text)
    assert p.value == pytest.approx(value) if isinstance(value, float) else p.value == value
    assert p.number_format == fmt


@pytest.mark.parametrize("value,fmt,expected", [
    (1234.5678, "0.00", "1234.57"), (1234.5678, "#,##0.00", "1,234.57"),
    (0.256, "0%", "26%"), (12345.678, "0.00E+00", "1.23E+04"), (-3.0, "0.0", "-3.0"),
    (46352.0, "yyyy-mm-dd", "2026-11-26"), (46352.0, "dd.mm.yyyy", "26.11.2026"),
    (0.75, "hh:mm", "18:00"), (46352.5, "yyyy-mm-dd hh:mm", "2026-11-26 12:00"),
    (5.0, '0.0" kg"', "5.0 kg"), (0.1 + 0.2, "General", "0.3"), (1e20, "General", "1E+20"),
    (2.5, "#.##", "2.5"), (True, "0.00", "TRUE"), (None, "0", ""),
])  # fmt: skip
def test_format_value(value, fmt, expected):
    assert format_value(value, fmt) == expected


def test_undo_redo_cells():
    wb, sheet = make({"A1": "1", "A2": "=A1*2"})
    assert val(sheet, "A2") == 2
    make({"A1": "5"}, wb)
    assert val(sheet, "A2") == 10
    assert wb.undo()
    assert val(sheet, "A2") == 2
    assert wb.redo()
    assert val(sheet, "A2") == 10
    wb.undo()
    wb.undo()
    assert sheet.cells == {}
    assert not wb.undo()


def test_undo_depth_is_capped(monkeypatch):
    from exqui.core.editing import commands

    monkeypatch.setattr(commands, "MAX_UNDO", 3)
    wb, sheet = make({"A1": "0"})
    wb.history.mark_saved()
    for i in range(1, 5):
        make({"A1": str(i)}, wb)
    assert len(wb.history._undo) == 3
    while wb.undo():
        pass
    assert raw(sheet, "A1") == "1"  # the oldest steps were dropped
    # the saved state ("0") cannot be reached any more: still modified
    assert wb.history.modified


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_saves_keep_permissions(tmp_path):
    wb, _sheet = make({"A1": "1"})
    path = tmp_path / "a.exqui"
    native.save(wb.workbook, str(path))
    mask = os.umask(0)
    os.umask(mask)
    assert os.stat(path).st_mode & 0o777 == 0o666 & ~mask  # not mkstemp's 0600
    os.chmod(path, 0o640)
    native.save(wb.workbook, str(path))
    assert os.stat(path).st_mode & 0o777 == 0o640  # replaced files keep theirs
    csv_path = tmp_path / "a.csv"
    csv_io.save(wb.workbook.sheets[0], str(csv_path))
    assert os.stat(csv_path).st_mode & 0o777 == 0o666 & ~mask


def test_insert_delete_rows_rewrites_and_undo():
    wb, sheet = make({
        "A1": "1", "A2": "2", "A3": "3", "A4": "=SUM(A1:A3)", "B1": "=A3", "B2": "=$A$2*10",
        "C1": "=A2*10",
    })  # fmt: skip
    wb.execute(SetSizes(sheet, "row", {2: 50}))
    before = snapshot(wb.workbook)
    wb.execute(InsertLines(sheet, "row", 1, 2))
    assert raw(sheet, "A6") == "=SUM(A1:A5)"
    assert raw(sheet, "B1") == "=A5"
    assert raw(sheet, "B4") == "=$A$4*10"
    assert val(sheet, "A6") == 6
    assert sheet.rows.size(4) == 50
    wb.undo()
    assert snapshot(wb.workbook) == before

    wb.execute(DeleteLines(sheet, "row", 1, 1))  # delete row 2
    assert raw(sheet, "A3") == "=SUM(A1:A2)"
    assert val(sheet, "A3") == 4
    assert raw(sheet, "C1") == "=#REF!*10"
    assert val(sheet, "C1") is REF
    assert raw(sheet, "B1") == "=A2"
    wb.undo()
    assert snapshot(wb.workbook) == before
    assert val(sheet, "A4") == 6 and val(sheet, "B2") == 20
    wb.redo()
    assert raw(sheet, "A3") == "=SUM(A1:A2)"


def test_delete_columns():
    wb, sheet = make({"A1": "1", "B1": "2", "C1": "3", "D1": "=SUM(A1:C1)", "E1": "=B1+C1"})
    before = snapshot(wb.workbook)
    wb.execute(DeleteLines(sheet, "col", 1, 2))
    assert raw(sheet, "B1") == "=SUM(A1:A1)"
    assert raw(sheet, "C1") == "=#REF!+#REF!"
    wb.undo()
    assert snapshot(wb.workbook) == before


def test_copy_paste_shift():
    assert shift_raw("=A1+$B$1+B$2+$C3", 2, 1) == "=B3+$B$1+C$2+$C5"
    assert shift_raw("=A1", -1, 0) == "=#REF!"
    assert shift_raw("text", 3, 3) == "text"
    wb, sheet = make({"A1": "1", "A2": "2", "B1": "=A1*2", "B2": "=A2*2"})
    block = copy_block(sheet, Range(0, 0, 1, 1))
    assert block.text == "1\t2\n2\t4\n"
    wb.execute(SetCells(sheet, block.contents_at(5, 2)))
    assert raw(sheet, "D6") == "=C6*2" and val(sheet, "D6") == 2
    assert parse_tsv('a\tb\n1\t"x\ny"\n') == [["a", "b"], ["1", "x\ny"]]
    assert parse_tsv("single") == [["single"]]


def test_autofill():
    wb, sheet = make({"A1": "1", "A2": "3", "B1": "Item 1", "C1": "=A1*2", "D1": "x"})
    out = fill(sheet, Range(0, 0, 1, 0), Range(0, 0, 4, 0))
    assert [out[(r, 0)][0] for r in (2, 3, 4)] == ["5", "7", "9"]
    out = fill(sheet, Range(0, 1, 0, 1), Range(0, 1, 2, 1))
    assert out[(2, 1)][0] == "Item 3"
    out = fill(sheet, Range(0, 2, 0, 2), Range(0, 2, 3, 2))
    assert out[(3, 2)][0] == "=A4*2"
    out = fill(sheet, Range(0, 3, 0, 3), Range(0, 3, 0, 5))
    assert out[(0, 5)][0] == "x"
    # a single number counts up (down when filling upwards/leftwards)
    out = fill(sheet, Range(1, 0, 1, 0), Range(1, 0, 4, 0))
    assert [out[(r, 0)][0] for r in (2, 3, 4)] == ["4", "5", "6"]
    out = fill(sheet, Range(1, 0, 1, 0), Range(1, 0, 1, 2))
    assert [out[(1, c)][0] for c in (1, 2)] == ["4", "5"]
    out = fill(sheet, Range(1, 0, 1, 0), Range(1, 0, 3, 0), series=False)  # copies
    assert [out[(r, 0)][0] for r in (2, 3)] == ["3", "3"]
    make({"G5": "10"}, wb)
    out = fill(sheet, Range(4, 6, 4, 6), Range(2, 6, 4, 6))
    assert [out[(r, 6)][0] for r in (2, 3)] == ["8", "9"]
    out = fill(sheet, Range(0, 0, 1, 0), Range(0, 0, 1, 0).__class__(0, 0, 1, 0))
    assert out == {}


def test_native_roundtrip(tmp_path):
    wb, sheet = make({"A1": "1", "B1": "=A1+1", "C3": "hello"})
    wb.execute(SetCells(sheet, {(0, 0): ("1", DEFAULT_STYLE.with_(bold=True))}))
    wb.execute(SetSizes(sheet, "col", {0: 150}))
    path = tmp_path / "book.exqui"
    native.save(wb.workbook, str(path))
    wb2 = open_native(str(path))
    assert snapshot(wb2.workbook) == snapshot(wb.workbook)
    assert wb2.workbook.sheets[0].value(0, 1) == 2
    with pytest.raises(native.FileFormatError):
        path.write_text("{}")
        open_native(str(path))


def test_csv_roundtrip(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("name;amount;date\nfoo;1.5;2026-01-02\nbar;2;=B2*2\n", encoding="utf-8")
    wb = open_csv(str(path))[0]
    sheet = wb.workbook.sheets[0]
    assert sheet.name == "data"
    assert val(sheet, "B2") == 1.5 and val(sheet, "C3") == 3
    out = tmp_path / "out.csv"
    csv_io.save(sheet, str(out))
    assert out.read_text().splitlines() == ["name,amount,date", "foo,1.5,2026-01-02", "bar,2,3"]


@pytest.mark.parametrize("value,fmt,expected", [
    (5.0, "0.00;(0.00)", "5.00"), (-5.0, "0.00;(0.00)", "(5.00)"),
    (-5.0, "0.00;[Red]-0.00", "-5.00"), (0.0, '0.0;-0.0;"zero"', "zero"),
    (1234.5, '_-* #,##0.00 [$€-407]_-;-* #,##0.00 [$€-407]_-;_-* "-"?? [$€-407]_-;_-@_-', "  1,234.50 € "),
    (-1234.5, '_-* #,##0.00 [$€-407]_-;-* #,##0.00 [$€-407]_-;_-* "-"?? [$€-407]_-;_-@_-', "- 1,234.50 € "),
    (0.0, '_-* #,##0.00 [$€-407]_-;-* #,##0.00 [$€-407]_-;_-* "-"?? [$€-407]_-;_-@_-', "  -   € "),   # '??' reserves two digit positions
    ("abc", '0;-0;0;"Text: "@', "Text: abc"), ("abc", "0.00", "abc"),
    (150.0, '[>100]"big";[<0]"neg";0', "big"), (50.0, '[>100]"big";[<0]"neg";0', "50"),
    (-3.0, '[>100]"big";[<0]"neg";0', "neg"), (46352.0, "[$-407]dd.mm.yyyy", "26.11.2026"),
    (1.5, "[h]:mm", "36:00"), (0.0625, "[mm]:ss", "90:00"), (3.0, "General;-General", "3"),
    (-3.0, "General;(General)", "(3)"), (7.0, '0" pcs"', "7 pcs"),
])  # fmt: skip
def test_format_sections(value, fmt, expected):
    assert format_value(value, fmt) == expected


@pytest.mark.parametrize("value,fmt,expected", [
    (123.0, "[Red]GENERAL", "123"), (123.0, "GENERAL", "123"), (-2.0, "general;(GENERAL)", "(2)"),
    (5.0, '"general: "General', "general: 5"),
    ("x", '"mail@"@', "mail@x"), ("x", '0;0;0;"a@b "@" c@"', "a@b x c@"),
    ("x", '@" & "@', "x & x"), ('a"b', '"<"@">"', '<a"b>'),
])  # fmt: skip
def test_format_keywords_outside_literals(value, fmt, expected):
    """'General' is case-insensitive; '@'/'General' in quoted literals are text."""
    assert format_value(value, fmt) == expected


def test_format_colors():
    from exqui.core.text.formatting import format_color

    assert format_color(-1.0, "0;[Red]-0") == "#e01b24"
    assert format_color(1.0, "0;[Red]-0") is None
    assert format_color(1.0, "[Blue]0") == "#1c71d8"
    assert format_color(150.0, "[Green][>100]0;0") == "#26a269"
    assert format_color("x", "0;0;0;[Color3]@") == "#e01b24"
    assert format_color(1.0, "General") is None


@pytest.mark.parametrize("value,fmt,expected", [
    (1.5, "0.0?", "1.5 "), (1.25, "0.0?", "1.25"), (2.0, "0.??", "2.  "), (5.0, "???0", "   5"),
    (12345.0, "???0", "12345"), (0.5, "#.##", ".5"), (2.5, "#.##", "2.5"),
])  # fmt: skip
def test_question_mark_padding(value, fmt, expected):
    assert format_value(value, fmt) == expected


def test_fill_marker():
    from exqui.core.text.formatting import FILL

    fmt = "_-* #,##0.00 €_-"
    assert format_value(5.0, fmt) == "  5.00 € "
    marked = format_value(5.0, fmt, fill=True)
    assert marked.count(FILL) == 1 and marked.replace(FILL, "") == "  5.00 € "
    assert format_value(5.0, "0*-", fill=True) == "5" + FILL + "-"


def test_sheet_name_problem():
    from exqui.core.model.sheet import Sheet

    wb, _sheet = make({})
    other = Sheet("Other")
    wb.workbook.insert_sheet(other, 1)
    assert wb.workbook.sheet_name_problem("Fine name") is None
    assert (
        wb.workbook.sheet_name_problem("a/b") is not None
        and wb.workbook.sheet_name_problem("x" * 32) is not None
    )
    assert wb.workbook.sheet_name_problem("") is not None
    assert "already exists" in wb.workbook.sheet_name_problem("other")  # case-insensitive
    assert wb.workbook.sheet_name_problem("other", other) is None  # renaming itself


def test_change_signal_and_history_properties():
    from exqui.core.editing.document import Document

    wb = Document()
    sheet = wb.workbook.sheets[0]
    changes, notified, history_changes = [], [], []
    wb.connect("changed", lambda _wb, cs: changes.append(cs))
    history = wb.history
    for name in ("can-undo", "can-redo", "modified"):
        history.connect(f"notify::{name}", lambda h, spec: notified.append(spec.name))
    history.connect("changed", lambda h: history_changes.append(h.state))
    history.mark_saved()
    notified.clear()
    put(wb, sheet, {"A1": "1"})
    assert changes[-1].cells == {(sheet, 0, 0)}
    assert history.props.can_undo and history.props.modified and not history.props.can_redo
    assert sorted(notified) == ["can-undo", "modified"]
    notified.clear()
    put(wb, sheet, {"A1": "2"})
    assert notified == []  # values unchanged: no notification, but "changed"
    assert len(history_changes) == 3
    wb.undo()
    wb.undo()
    assert sorted(notified) == ["can-redo", "can-undo", "modified"]
    assert not history.modified


def test_history_binds_to_properties():
    from exqui.core.editing.document import Document
    from gi.repository import Gio, GObject

    wb = Document()
    sheet = wb.workbook.sheets[0]
    action = Gio.SimpleAction.new("undo", None)
    wb.history.bind_property("can-undo", action, "enabled", GObject.BindingFlags.SYNC_CREATE)
    assert not action.get_enabled()
    put(wb, sheet, {"A1": "1"})
    assert action.get_enabled()
