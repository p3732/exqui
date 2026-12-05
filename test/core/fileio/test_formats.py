# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""File kind by extension; reads with calculated values."""

import pytest
from exqui.core.fileio import formats, native, xlsx_io
from exqui.core.fileio.ods import writer as ods_writer
from gi.repository import Gio
from helpers import make


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("a.xlsx", "xlsx"),
        ("a.xlsm", "xlsx"),
        ("A.XLSX", "xlsx"),
        ("a.csv", "csv"),
        ("a.tsv", "csv"),
        ("a.TXT", "csv"),
        ("a.exqui", "native"),
        ("a.Exqui", "native"),
        ("a.ods", "ods"),
        ("a.ODS", "ods"),
        ("a.xls", None),
        ("xlsx", None),
        ("a.xlsx.bak", None),
        ("", None),
    ],
)  # fmt: skip
def test_kind_of_by_extension(name, kind):
    assert formats.kind_of(f"/some/folder/{name}") == kind


def test_kind_of_a_gio_file_without_local_path():
    assert formats.kind_of(Gio.File.new_for_uri("sftp://host/dir/Report.XLSX")) == "xlsx"
    assert formats.kind_of(Gio.File.new_for_uri("sftp://host/dir/data.csv")) == "csv"


def test_kind_of_ignores_the_folder_name():
    assert formats.kind_of("/data.xlsx/notes") is None


@pytest.mark.parametrize(
    ("name", "save"),
    [
        ("book.exqui", lambda wb, path: native.save(wb, path)),
        ("book.xlsx", lambda wb, path: xlsx_io.save(wb, path)),
        ("book.ods", lambda wb, path: ods_writer.save(wb, path)),
    ],
)
def test_read_workbook_returns_calculated_values(tmp_path, name, save):
    doc, _sheet = make({"A1": "2", "A2": "=A1*3", "B1": "=SUM(A1:A2)"})
    path = str(tmp_path / name)
    save(doc.workbook, path)
    sheet = formats.read_workbook(path).sheets[0]
    assert sheet.raw(1, 0) == "=A1*3"
    assert sheet.value(1, 0) == 6
    assert sheet.value(0, 1) == 8


def test_read_workbook_also_reads_a_gio_file(tmp_path):
    doc, _sheet = make({"A1": "=1+2"})
    path = tmp_path / "book.exqui"
    native.save(doc.workbook, str(path))
    assert formats.read_workbook(Gio.File.new_for_path(str(path))).sheets[0].value(0, 0) == 3


@pytest.mark.parametrize("name", ["data.csv", "image.png", "noextension"])
def test_read_workbook_refuses_other_files(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"a,b\n1,2\n")
    with pytest.raises(ValueError):
        formats.read_workbook(str(path))


def test_read_workbook_missing_file_raises_oserror(tmp_path):
    with pytest.raises(OSError):
        formats.read_workbook(str(tmp_path / "missing.exqui"))


def test_read_workbook_broken_xlsx_raises(tmp_path):
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"not a zip archive")
    with pytest.raises(xlsx_io.XlsxError):
        formats.read_workbook(str(path))
