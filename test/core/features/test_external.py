# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""References to other workbooks: syntax, cached values, updating."""

import ntpath
import os
import types

from exqui.core.base.address import Axis, Range
from exqui.core.base.values import REF
from exqui.core.editing.commands import InsertLines, RenameSheet, SetExternal
from exqui.core.features import external
from exqui.core.formula import parse_formula, refshift, to_formula
from exqui.core.model.external_book import ExternalBook, value_sheet
from helpers import make, raw, reload_native, val

R = Range.parse


def linked(name="Prices.xlsx", path="Prices.xlsx", values=None):
    values = values if values is not None else {(0, 0): 5.0, (1, 0): 7.0}
    return {name.casefold(): ExternalBook(name, path, {"Sheet1": value_sheet("Sheet1", values)})}


def test_syntax():
    for text in (
        "=[Prices.xlsx]Sheet1!A1",
        "=SUM('[My Prices.xlsx]Jan 1'!$A$1:B3)",
        "='[it''s.xlsx]Sheet1'!A1",
        "=[a.xlsx]S!A:A+[@Price]",
    ):
        assert to_formula(parse_formula(text)) == text
    assert parse_formula("=[Prices.xlsx]Sheet1!A1").book == "Prices.xlsx"


def test_cached_values_and_errors():
    wb, sheet = make({
        "A1": "=[Prices.xlsx]Sheet1!A1*2", "A2": "=SUM([Prices.xlsx]Sheet1!A1:A2)",
        "A3": "=[Other.xlsx]Sheet1!A1", "A4": "=[Prices.xlsx]Nope!A1",
    })  # fmt: skip
    assert val(sheet, "A1") == REF  # nothing read yet
    assert set(external.links(wb.workbook)) == {"prices.xlsx", "other.xlsx"}
    wb.execute(SetExternal(linked()))
    assert val(sheet, "A1") == 10 and val(sheet, "A2") == 12
    assert val(sheet, "A3") == REF and val(sheet, "A4") == REF
    wb.undo()
    assert val(sheet, "A1") == REF


def test_structure_changes_do_not_touch_other_workbooks():
    tree = parse_formula("=[Prices.xlsx]Sheet1!A2+Sheet1!A2")
    shifted = refshift.insert_lines(tree, "Sheet1", "Sheet1", Axis.ROW, 0, 1)
    assert to_formula(shifted) == "=[Prices.xlsx]Sheet1!A2+Sheet1!A3"
    assert (
        to_formula(refshift.rename_sheet(tree, "Sheet1", "Data"))
        == "=[Prices.xlsx]Sheet1!A2+Data!A2"
    )
    copied = refshift.shift_for_copy(tree, 1, 0)  # copying shifts like any reference
    assert to_formula(copied) == "=[Prices.xlsx]Sheet1!A3+Sheet1!A3"
    wb, sheet = make({"B1": "=[Prices.xlsx]Sheet1!A1"})
    wb.execute(SetExternal(linked()))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    wb.execute(RenameSheet(sheet, "Data"))
    assert raw(sheet, "B2") == "=[Prices.xlsx]Sheet1!A1" and val(sheet, "B2") == 5


def test_native_roundtrip(tmp_path):
    wb, _sheet = make({"A1": "=[Prices.xlsx]Sheet1!A2"})
    wb.execute(SetExternal(linked(path="../data/Prices.xlsx", values={(1, 0): "x"})))
    back = reload_native(wb.workbook, tmp_path)
    assert val(back.workbook.sheets[0], "A1") == "x"
    book = back.workbook.external["prices.xlsx"]
    assert book.path == "../data/Prices.xlsx" and book.sheet("sheet1").value(1, 0) == "x"


def test_refresh_from_loaded_workbook():
    source, _src_sheet = make({"A1": "1", "A2": "=A1+1", "A5": "far", "C1": "unused"})
    wb, sheet = make({"A1": "=SUM([Prices.xlsx]Sheet1!A1:A2)", "A2": "=[Prices.xlsx]Sheet1!A:A"})
    needed = external.referenced(wb.workbook)["prices.xlsx"][1]
    book = external.refreshed(
        ExternalBook("Prices.xlsx", "Prices.xlsx"), source.workbook, needed, "p"
    )
    assert set(book.sheets["Sheet1"].cells) == {(0, 0), (1, 0), (4, 0)}  # referenced cells only
    wb.execute(SetExternal({"prices.xlsx": book}))
    assert val(sheet, "A1") == 3 and val(sheet, "A6") == "far"  # whole column spills


def test_paths():
    base = os.path.abspath(os.path.join(os.sep, "home", "u", "docs"))  # with drive on Windows
    absolute = os.path.abspath(os.path.join(os.sep, "abs", "x.xlsx"))
    far = os.path.abspath(os.path.join(os.sep, "far", "away", "x.xlsx"))
    assert external.resolve("Prices.xlsx", base) == os.path.join(base, "Prices.xlsx")
    assert external.resolve(absolute, base) == absolute
    assert external.relative(os.path.join(base, "sub", "x.xlsx"), base) == os.path.join(
        "sub", "x.xlsx"
    )
    assert external.relative(far, base) == far


def test_windows_paths(monkeypatch):
    """No relative path between drives."""
    # MSYS2 Python's ntpath.sep is "/"
    monkeypatch.setattr(external, "os", types.SimpleNamespace(path=ntpath, sep=ntpath.sep))
    n = ntpath.normpath
    base = r"C:\Users\u\Documents"
    assert n(external.relative(r"C:\Users\u\Documents\sub\x.xlsx", base)) == n(r"sub\x.xlsx")
    assert n(external.relative(r"D:\Data\x.xlsx", base)) == n(r"D:\Data\x.xlsx")
    assert n(external.relative(r"C:\x.xlsx", base)) == n(r"C:\x.xlsx")  # 3 levels up
    assert n(external.resolve(r"..\x.xlsx", base)) == n(r"C:\Users\u\x.xlsx")
    assert n(external.resolve(r"D:\Data\x.xlsx", base)) == n(r"D:\Data\x.xlsx")


def test_unread_books():
    wb, _sheet = make({"A1": "=[Prices.xlsx]Sheet1!A1", "A2": "=[New.xlsx]S!A1"})
    wb.execute(SetExternal(linked()))
    assert external.has_external_refs(wb.workbook) and external.unread(wb.workbook) == ["new.xlsx"]


def test_windows_paths_stay_absolute():
    base = os.path.abspath("docs")
    for path in (r"\\server\share\a.xlsx", r"C:\dir\a.xlsx", "C:/dir/a.xlsx"):
        assert external.is_absolute(path) and external.resolve(path, base) == path
    assert not external.is_absolute("a.xlsx") and not external.is_absolute("../a.xlsx")


def test_windows_servers():
    for path, server in (
        (r"\\Server\share\a.xlsx", "server"),
        ("//server/share/a.xlsx", "server"),
        (r"\/server\share\a.xlsx", "server"),
        (r"\\server@SSL\DavWWWRoot\a.xlsx", "server@ssl"),
        (r"\\?\UNC\server\share\a.xlsx", "server"),
        (r"\\.\unc\server\share\a.xlsx", "server"),
        (r"\??\UNC\server\share\a.xlsx", "server"),
        (r"\\?\GLOBALROOT\Device\Mup\server\share\a.xlsx", "globalroot"),
        (r"\\.\C:\..\UNC\server\share\a.xlsx", "c:"),
        ("//./C:/../UNC/server/share/a.xlsx", "c:"),
        (r"C:\dir\a.xlsx", None),
        (r"C:\dir\..\a.xlsx", None),
        (r"\\?\C:\dir\a.xlsx", None),
        (r"\dir\a.xlsx", None),
        (r"..\a.xlsx", None),
        ("a.xlsx", None),
        ("", None),
    ):
        assert external.windows_server(path) == server, path


def test_network_server_only_on_windows(monkeypatch):
    path = r"\\server\share\a.xlsx"
    monkeypatch.setattr(external.os, "name", "posix")
    assert external.network_server(path) is None  # a plain file name there
    monkeypatch.setattr(external.os, "name", "nt")
    assert external.network_server(path) == "server"
