# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""File access through Gio (needs no display).

Targets: Gio.File (any gvfs location, also without local path) or local path
str. Writers replace atomically and, given the etag read with the file, refuse
to overwrite external changes. GLib errors become OSError subclasses
(strerror = GLib message), so callers handle one exception family.
"""

import errno
import os

from gi.repository import Gio, GLib

from .host import host_path

Target = Gio.File | str


class FileChangedError(OSError):
    """The file changed on disk since it was read (its etag differs)."""


class Canceled(Exception):
    """The operation was canceled through its Gio.Cancellable."""


def as_file(target: Target) -> Gio.File:
    return target if isinstance(target, Gio.File) else Gio.File.new_for_path(target)


def basename(target: Target) -> str:
    """File name for display (also for locations without a local path)."""
    if isinstance(target, str):
        return os.path.basename(target)
    return os.path.basename(target.get_parse_name().rstrip("/")) or target.get_parse_name()


def folder(target: Target) -> str:
    """Containing folder for display ("" when there is none), outside of a sandbox."""
    file = as_file(target)
    path = file.get_path() if file.is_native() else None
    if path is not None and (real := host_path(path)) != path:
        return os.path.dirname(real)
    parent = file.get_parent()
    return parent.get_parse_name() if parent is not None else ""


_IO_ERRORS = {
    Gio.IOErrorEnum.NOT_FOUND: (FileNotFoundError, errno.ENOENT),
    Gio.IOErrorEnum.EXISTS: (FileExistsError, errno.EEXIST),
    Gio.IOErrorEnum.IS_DIRECTORY: (IsADirectoryError, errno.EISDIR),
    Gio.IOErrorEnum.NOT_DIRECTORY: (NotADirectoryError, errno.ENOTDIR),
    Gio.IOErrorEnum.PERMISSION_DENIED: (PermissionError, errno.EACCES),
    Gio.IOErrorEnum.NO_SPACE: (OSError, errno.ENOSPC),
    Gio.IOErrorEnum.WRONG_ETAG: (FileChangedError, errno.ESTALE),
}


def os_error(e: GLib.Error) -> Exception:
    """OSError (or Canceled) for a GLib error."""
    if e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
        return Canceled(e.message)
    cls, code = OSError, errno.EIO
    if e.matches(Gio.io_error_quark(), e.code):
        cls, code = _IO_ERRORS.get(Gio.IOErrorEnum(e.code), (cls, code))
    return cls(code, e.message)


def raise_if_canceled(cancellable: Gio.Cancellable | None) -> None:
    if cancellable is not None and cancellable.is_cancelled():
        raise Canceled("canceled")


def read(target: Target, cancellable: Gio.Cancellable | None = None) -> tuple[bytes, str | None]:
    """(contents, etag)."""
    try:
        _ok, data, etag = as_file(target).load_contents(cancellable)
    except GLib.Error as e:
        raise os_error(e) from e
    return bytes(data), etag or None


def etag(target: Target) -> str | None:
    """Current etag (None: none given); FileNotFoundError if missing."""
    try:
        info = as_file(target).query_info(
            Gio.FILE_ATTRIBUTE_ETAG_VALUE, Gio.FileQueryInfoFlags.NONE, None
        )
    except GLib.Error as e:
        raise os_error(e) from e
    return info.get_etag() or None


def exists(target: Target) -> bool:
    return as_file(target).query_exists(None)


def replace(
    target: Target,
    data: bytes,
    etag: str | None = None,
    cancellable: Gio.Cancellable | None = None,
) -> str | None:
    """Write `data` atomically (temp file + rename, keeps permissions); returns
    the new etag. With `etag`: FileChangedError, file untouched, if it changed
    since."""
    try:
        _ok, new_etag = as_file(target).replace_contents(
            data, etag, False, Gio.FileCreateFlags.NONE, cancellable
        )
    except GLib.Error as e:
        raise os_error(e) from e
    return new_etag or None


def create(target: Target, data: bytes, cancellable: Gio.Cancellable | None = None) -> None:
    """Write a new file; FileExistsError if it exists (race-free). A failed
    write removes the incomplete file."""
    file = as_file(target)
    try:
        stream = file.create(Gio.FileCreateFlags.NONE, cancellable)
    except GLib.Error as e:
        raise os_error(e) from e
    try:
        stream.write_all(data, cancellable)
        stream.close(cancellable)
    except GLib.Error as e:
        try:
            stream.close(None)
            file.delete(None)
        except GLib.Error:
            pass
        raise os_error(e) from e
