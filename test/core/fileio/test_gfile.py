"""File access through Gio: etag conflicts, create-only writes, error
mapping, Gio.File targets and cancelled loading."""

import os

import pytest
from exqui.core.fileio import csv_io, gfile, native, xlsx_io
from gi.repository import Gio
from helpers import make


def later(path):
    """GLib's etag is the modification time only; file systems with coarse
    timestamps (NTFS: system clock tick, ~16 ms) can give a quick rewrite the
    old time. Move it a second ahead, as a later write would."""
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def test_replace_refuses_a_file_changed_since_reading(tmp_path):
    path = tmp_path / "a.exqui"
    wb, _sheet = make({"A1": "1"})
    etag = native.save(wb, str(path))
    assert etag
    data, read_etag = gfile.read(str(path))
    assert read_etag == etag and native.loads(data).sheets[0].raw(0, 0) == "1"
    # another program writes the file
    path.write_bytes(b'{"other": "program", "changes": true}')
    later(path)
    with pytest.raises(gfile.FileChangedError):
        native.save(wb, str(path), etag)
    assert path.read_bytes() == b'{"other": "program", "changes": true}'  # untouched
    new_etag = native.save(wb, str(path))  # without etag: overwritten
    assert new_etag and native.load(str(path)).sheets[0].raw(0, 0) == "1"
    assert native.save(wb, str(path), new_etag)  # unchanged since: saved


def test_csv_save_checks_the_etag(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes(b"x,y\n")
    data, etag = gfile.read(str(path))
    wb, fmt = csv_io.parse(data, "a.csv")
    assert wb.sheets[0].name == "a"
    path.write_bytes(b"changed elsewhere\n")
    later(path)
    with pytest.raises(gfile.FileChangedError):
        csv_io.save(wb.sheets[0], str(path), fmt=fmt, etag=etag)
    assert path.read_bytes() == b"changed elsewhere\n"


def test_create_never_overwrites(tmp_path):
    path = tmp_path / "new.bin"
    gfile.create(str(path), b"one")
    with pytest.raises(FileExistsError):
        gfile.create(str(path), b"two")
    assert path.read_bytes() == b"one"


def test_errors_become_os_errors(tmp_path):
    with pytest.raises(FileNotFoundError) as info:
        gfile.read(str(tmp_path / "missing.exqui"))
    assert info.value.strerror  # GLib's message, shown to the user
    with pytest.raises(FileNotFoundError):
        native.save(make({})[0], str(tmp_path / "no" / "folder.exqui"))


def test_gio_file_targets_and_names(tmp_path):
    file = Gio.File.new_for_path(str(tmp_path / "Book.exqui"))
    wb, _sheet = make({"A1": "=1+2"})
    native.save(wb, file)
    assert native.load(file).sheets[0].value(0, 0) == 3
    assert gfile.basename(file) == "Book.exqui"
    # GLib's parse name uses native separators, Python's path may not (MSYS2)
    assert Gio.File.new_for_path(gfile.folder(file)).equal(Gio.File.new_for_path(str(tmp_path)))
    assert gfile.basename("/x/y/data.csv") == "data.csv"


def test_xlsx_export_writes_only_new_files(tmp_path):
    path = tmp_path / "out.xlsx"
    wb, _sheet = make({"A1": "5"})
    xlsx_io.save(wb, Gio.File.new_for_path(str(path)))
    size = path.stat().st_size
    with pytest.raises(FileExistsError):
        xlsx_io.save(wb, str(path))
    assert path.stat().st_size == size
    assert xlsx_io.load(str(path))[0].sheets[0].value(0, 0) == 5


def test_xlsx_loading_can_be_cancelled(tmp_path):
    path = tmp_path / "in.xlsx"
    xlsx_io.save(make({"A1": "1"})[0], str(path))
    cancellable = Gio.Cancellable()
    cancellable.cancel()
    with pytest.raises(gfile.Cancelled):
        xlsx_io.load(str(path), lambda _f: None, cancellable)
    seen = []

    def progress(fraction):  # cancelled while openpyxl reads the zip
        seen.append(fraction)
        cancellable.cancel()

    cancellable = Gio.Cancellable()
    with pytest.raises(gfile.Cancelled):
        xlsx_io.load(str(path), progress, cancellable)
    assert seen and seen[-1] < 1.0
