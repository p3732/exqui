# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin: banner and reload for files changed by other programs."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from gi.repository import Adw, Gio, GLib

from ...core.editing.document import Document
from ...core.fileio import csv_io, gfile, native, xlsx_io
from ...core.fileio.formats import kind_of
from ...core.fileio.ods import reader as ods_reader
from ...core.util.mainloop import SourceId
from ..dialog.dialogs import ReloadDialog
from ..util.feedback import present_alert
from ..util.lifetime import connect_weak

# one external save emits a burst of events
CHECK_DELAY_MS = 300

if TYPE_CHECKING:
    from ...core.text.localization import NumberLocale
    from ..grid.view import GridView


class FileWatchHost(Protocol):
    """Host attributes FileWatchMixin uses beyond Adw.ApplicationWindow."""

    document: Document
    locale: NumberLocale
    file: Gio.File | None
    _etag: str | None  # of `file` as last read or written
    csv_format: csv_io.CsvFormat | None
    file_changed_banner: Adw.Banner
    _watched_file: Gio.File | None
    _file_monitor: Gio.FileMonitor | None
    _pending_check: SourceId
    current_sheet: Callable[[], object]
    grid: Callable[[], GridView | None]
    set_document: Callable[..., None]
    select_sheet: Callable[..., None]
    _show_import_report: Callable[..., None]
    toast: Callable[..., None]


class FileWatchMixin:
    def _watch_file(self) -> None:
        """Call after `file` or `_etag` changed."""
        file = self.file
        if file is not None and self._watched_file is not None and file.equal(self._watched_file):
            self._update_file_banner()  # saved over the change
            return
        self._unwatch_file()
        self.file_changed_banner.set_revealed(False)
        if file is None:
            return
        try:
            monitor = file.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        except GLib.Error:  # unsupported location
            return
        connect_weak(monitor, "changed", self._on_file_event)
        self._watched_file, self._file_monitor = file, monitor

    def _unwatch_file(self) -> None:
        self._pending_check.remove()
        if self._file_monitor is not None:
            self._file_monitor.cancel()
        self._watched_file = self._file_monitor = None

    def _on_file_event(self, _monitor, _file, _other, _event) -> None:
        self._pending_check.add_timeout(CHECK_DELAY_MS, self._update_file_banner)

    def _update_file_banner(self) -> None:
        self._pending_check.remove()
        file = self.file
        if file is None or self._etag is None:  # no etag: own saves look external
            self.file_changed_banner.set_revealed(False)
            return
        name = gfile.basename(file)
        try:
            etag = gfile.etag(file)
        except FileNotFoundError:
            self.file_changed_banner.set_title(
                GLib.markup_escape_text(
                    _("“{name}” was deleted or moved by another program").format(name=name)
                )
            )
            self.file_changed_banner.set_button_label(None)  # Save recreates it
            self.file_changed_banner.set_revealed(True)
            return
        except OSError:
            return
        if etag == self._etag:
            self.file_changed_banner.set_revealed(False)
            return
        self.file_changed_banner.set_title(
            GLib.markup_escape_text(_("“{name}” was changed by another program").format(name=name))
        )
        self.file_changed_banner.set_button_label(_("_Reload"))
        self.file_changed_banner.set_revealed(True)

    def reload(self) -> None:
        """Read `file` again; asks before discarding changes."""
        if self.file is None:
            return
        if self.document.history.modified:
            present_alert(ReloadDialog(gfile.basename(self.file)), self, {"reload": self._reload})
        else:
            self._reload()

    def _reload(self) -> None:
        """Unlike opening, keeps xlsx/ods as the window's file."""
        file = self.file
        if file is None:
            return
        grid = self.grid()
        if grid is not None and grid.editing:
            grid.cancel_edit()
        sheet = self.current_sheet()
        sheet_name = sheet.name if sheet is not None else None
        name = gfile.basename(file)
        csv_format, report = None, None
        try:
            data, etag = gfile.read(file)
            if self.csv_format is not None:
                fmt = self.csv_format
                encoding = csv_io.detect(data) or fmt.encoding
                wb, csv_format = csv_io.parse(data, name, self.locale, encoding, fmt.delimiter)
            elif kind_of(file) == "xlsx":
                wb, report = xlsx_io.load_data(data)
            elif kind_of(file) == "ods":
                wb, report = ods_reader.load_data(data)
            else:
                wb = native.loads(data)
        except (
            OSError,
            UnicodeDecodeError,
            native.FileFormatError,
            xlsx_io.XlsxError,
            ods_reader.OdsError,
        ) as e:
            error = (e.strerror if isinstance(e, OSError) else None) or str(e)
            self.toast(_("Could not reload “{name}”: {error}").format(name=name, error=error))
            return
        self.set_document(Document(wb), file, csv_format=csv_format, etag=etag)
        reloaded = self.document.workbook.sheet_by_name(sheet_name) if sheet_name else None
        if reloaded is not None and not reloaded.hidden:
            self.select_sheet(reloaded)
        if report:
            self._show_import_report(name, report)
