# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Document-portal host paths."""

import os

import pytest
from exqui.core.fileio import gfile, host
from gi.repository import Gio

PORTAL = "/run/user/1000/doc/abc123/book.xlsx"


def fake_xattr(monkeypatch, value=None, error=None):
    """Fake os.getxattr: `value` or raise `error`; returns its calls."""
    calls = []

    def getxattr(path, name):
        calls.append((path, name))
        if error is not None:
            raise error
        return value

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    return calls


def test_host_path_from_the_portal_xattr(monkeypatch):
    calls = fake_xattr(monkeypatch, b"/home/user/Documents/book.xlsx")
    assert host.host_path(PORTAL) == "/home/user/Documents/book.xlsx"
    assert calls == [(PORTAL, "user.document-portal.host-path")]


def test_host_path_strips_a_trailing_nul(monkeypatch):
    fake_xattr(monkeypatch, b"/home/user/book.xlsx\0")
    assert host.host_path(PORTAL) == "/home/user/book.xlsx"


def test_host_path_keeps_non_utf8_readable(monkeypatch):
    fake_xattr(monkeypatch, b"/home/user/b\xffk.xlsx")
    assert host.host_path(PORTAL) == "/home/user/b�k.xlsx"


@pytest.mark.parametrize("value", [b"", b"\0"])
def test_host_path_empty_xattr_keeps_the_path(monkeypatch, value):
    fake_xattr(monkeypatch, value)
    assert host.host_path(PORTAL) == PORTAL


@pytest.mark.parametrize(
    "error",
    [
        OSError(61, "No data available"),  # ENODATA: ordinary file
        FileNotFoundError(2, "No such file or directory"),
        PermissionError(13, "Permission denied"),
    ],
)
def test_host_path_without_xattr_keeps_the_path(monkeypatch, error):
    fake_xattr(monkeypatch, error=error)
    assert host.host_path(PORTAL) == PORTAL


def test_host_path_without_xattr_support(monkeypatch):
    monkeypatch.delattr(os, "getxattr", raising=False)
    assert host.host_path(PORTAL) == PORTAL


def test_host_path_of_a_real_file_is_itself(tmp_path):
    path = tmp_path / "plain.exqui"
    path.write_bytes(b"")
    assert host.host_path(str(path)) == str(path)


def test_host_dir(monkeypatch):
    fake_xattr(monkeypatch, b"/home/user/Documents/book.xlsx")
    assert host.host_dir(PORTAL) == "/home/user/Documents"


def test_host_dir_without_portal(monkeypatch):
    fake_xattr(monkeypatch, error=OSError(61, "No data available"))
    assert host.host_dir("/home/user/book.xlsx") == "/home/user"


@pytest.mark.parametrize("path", [None, ""])
def test_host_dir_without_path(monkeypatch, path):
    calls = fake_xattr(monkeypatch, b"/unused")
    assert host.host_dir(path) is None
    assert calls == []


def test_folder_for_display_is_the_host_folder(monkeypatch):
    fake_xattr(monkeypatch, b"/home/user/Documents/book.xlsx")
    assert gfile.folder(PORTAL) == "/home/user/Documents"
    assert gfile.folder(Gio.File.new_for_path(PORTAL)) == "/home/user/Documents"


def test_folder_of_a_remote_file_reads_no_xattr(monkeypatch):
    calls = fake_xattr(monkeypatch, b"/home/user/book.xlsx")
    assert gfile.folder(Gio.File.new_for_uri("resource:///a/b.csv")) == "resource:///a"
    assert not calls
