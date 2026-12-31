# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin: open, save, export (CSV, Excel, PDF), print, unsaved-changes check on close."""

import functools
import os
import tempfile
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from gi.repository import Adw, Gio, GLib, Gtk

from ...core.editing.document import Document
from ...core.fileio import csv_io, gfile, native, xlsx_io
from ...core.fileio.formats import kind_of
from ...core.fileio.ods import reader as ods_reader
from ...core.fileio.ods import writer as ods_writer
from ...core.util.mainloop import SourceId
from ..dialog.dialogs import (
    CsvSaveDialog,
    FileChangedDialog,
    ImportReportDialog,
    SaveChangesDialog,
)
from ..dialog.text_import_dialog import TextImportDialog
from ..grid.view import GridView
from ..paint.printing import SheetPrinter
from ..util.feedback import present_alert

LOADING_TOAST_DELAY_MS = 200  # fast loads finish without a toast

if TYPE_CHECKING:
    from ...core.model.sheet import Sheet
    from ...core.model.workbook import Workbook
    from ...core.text.localization import NumberLocale


class FilesHost(Protocol):
    """Host attributes FilesMixin uses beyond Adw.ApplicationWindow."""

    document: Document
    workbook: Workbook
    locale: NumberLocale
    file: Gio.File | None
    _etag: str | None  # of `file` as last read or written
    title_hint: str | None
    csv_format: csv_io.CsvFormat | None
    csv_sheet: Sheet | None
    _csv_accepted: tuple
    _loading: int  # files being opened in the background
    _exporting: int  # PDFs being copied to other computers
    _closed: bool  # window was closed
    toast_overlay: Adw.ToastOverlay
    export_dialog: Gtk.FileDialog
    open_dialog: Gtk.FileDialog
    pdf_dialog: Gtk.FileDialog
    save_dialog: Gtk.FileDialog
    xlsx_dialog: Gtk.FileDialog
    _base_font: Callable[[], Any]  # FormatMixin
    _rebase_links: Callable[[str | None], Callable[[], None]]  # LinksMixin
    current_sheet: Callable[[], Any]
    grid: Callable[[], GridView | None]
    is_pristine: Callable[[], bool]
    set_document: Callable[..., None]
    _update_title: Callable[[], None]
    _watch_file: Callable[[], None]  # FileWatchMixin
    _watch_links: Callable[[], None]  # LinksMixin
    _release: Callable[[], None]
    toast: Callable[..., None]
    show_toast: Callable[[Adw.Toast], None]


class FilesMixin:
    def _printer(self) -> SheetPrinter | None:
        """Printer for the shown sheet (a chart sheet prints its chart)."""
        grid = self.grid()
        sheet = grid.sheet if grid is not None else self.current_sheet()
        if sheet is None or (grid is None and sheet.chart is None):
            return None
        font = (
            self._base_font(grid)
            if grid is not None
            else self.get_pango_context().get_font_description()
        )
        return SheetPrinter(
            sheet,
            self.locale,
            font,
            f"{self.title_hint or self._file_name('Workbook')} – {sheet.name}",
            self._print_settings,
            self._page_setup,
            conditional=grid.conditional if grid is not None else None,
            workbook=self.workbook,
        )

    def _file_name(self, untitled: str) -> str:
        return gfile.basename(self.file) if self.file is not None else untitled

    def print_sheet(self):
        if not self._finish_edit():
            return
        printer = self._printer()
        if printer is None:
            return
        try:
            result = printer.run(self)
        except GLib.Error as e:
            self.toast(_("Could not print: {error}").format(error=e.message))
            return
        if result == Gtk.PrintOperationResult.APPLY:
            self._print_settings = printer.op.get_print_settings()
            self._page_setup = printer.op.get_default_page_setup()

    def export_pdf(self, path: str) -> bool:
        printer = self._printer()
        if printer is None:
            return False
        try:
            result = printer.run(self, pdf_path=path)
        except GLib.Error as e:
            self.toast(_("Could not export: {error}").format(error=e.message))
            return False
        return result != Gtk.PrintOperationResult.ERROR

    def export_pdf_file(self, file: Gio.File, done: Callable[[], None]) -> None:
        """Export to `file`, then done(). Printing writes PDFs by local path only: other
        locations get a temporary file copied there in the background (errors as toasts)."""
        path = file.get_path()
        if path is not None:
            if self.export_pdf(path):
                done()
            return
        fd, tmp = tempfile.mkstemp(prefix="exqui-", suffix=".pdf")
        os.close(fd)
        try:
            exported = self.export_pdf(tmp)
            with open(tmp, "rb") as f:
                data = f.read()
        except OSError as e:
            exported = False
            self.toast(_("Could not export: {error}").format(error=_error_text(e)))
        finally:
            os.unlink(tmp)
        if not exported:
            return
        self._exporting += 1

        def copied(_file, result):
            self._exporting -= 1
            try:
                file.replace_contents_finish(result)
            except GLib.Error as e:
                if not self._closed:
                    error = _error_text(gfile.os_error(e))
                    self.toast(_("Could not export: {error}").format(error=error))
                return
            if not self._closed:
                done()

        # overwriting was confirmed in the file dialog
        file.replace_contents_bytes_async(
            GLib.Bytes.new(data), None, False, Gio.FileCreateFlags.NONE, None, copied
        )

    def _export_pdf_dialog(self):
        sheet = self.current_sheet()
        if sheet is None or not self._finish_edit():
            return

        def chosen(file):
            self.export_pdf_file(
                file, lambda: self.toast(_("Exported “{name}” as PDF").format(name=sheet.name))
            )

        self._ask_save_file(self.pdf_dialog, f"{sheet.name}.pdf", ".pdf", chosen)

    def _ask_save_file(self, dialog: Gtk.FileDialog, initial_name: str, extension, on_file):
        """Run a save dialog; on_file(Gio.File) with `extension` appended if left out
        (None: as chosen). Canceling does nothing."""
        dialog.set_initial_name(initial_name)

        def done(dlg, result):
            try:
                file = dlg.save_finish(result)
            except GLib.Error:  # canceled
                return
            file = self._with_extension(file, extension) if extension else file
            if file is not None:
                on_file(file)

        dialog.save(self, None, done)

    def _with_extension(self, file: Gio.File, extension: str) -> Gio.File | None:
        """extension appended if missing; None (toast) if that file exists: the dialog
        confirmed only the chosen name."""
        parent = file.get_parent()
        if file.get_basename().lower().endswith(extension) or parent is None:
            return file
        file = parent.get_child(file.get_basename() + extension)
        if gfile.exists(file):
            name = file.get_basename()
            self.toast(_("“{name}” already exists – choose a new file name").format(name=name))
            return None
        return file

    def _finish_edit(self) -> bool:
        grid = self.grid()
        if grid is not None and not grid.commit_edit():
            return False
        self.document.preview.confirm()
        return True

    @staticmethod
    def _filters(*filters: Gtk.FileFilter) -> Gio.ListStore:
        store = Gio.ListStore.new(Gtk.FileFilter)
        for f in filters:
            store.append(f)
        return store

    def _open_dialog(self):
        self._ask_open_file(
            self.open_dialog, lambda file: self.get_application().open_file(file, self)
        )

    def _ask_open_file(self, dialog: Gtk.FileDialog, on_file) -> None:
        """Run an open dialog; on_file(Gio.File) unless canceled."""

        def done(dlg, result):
            try:
                file = dlg.open_finish(result)
            except GLib.Error:  # canceled
                return
            on_file(file)

        dialog.open(self, None, done)

    def load_file_async(self, target: gfile.Target, on_failed=None) -> None:
        """Open without blocking: non-local files are retrieved, xlsx/ods load in
        a thread; a cancelable toast shows after LOADING_TOAST_DELAY_MS."""
        file = gfile.as_file(target)
        importer = _importer(kind_of(file))
        excel = importer is not None
        remote = not file.is_native()
        if not remote and not excel:
            if not self.load_file(file, on_failed) and on_failed is not None:
                on_failed()
            return
        name = gfile.basename(file)
        cancellable = Gio.Cancellable()
        toast = Adw.Toast(
            title=GLib.markup_escape_text(
                (_("Retrieving “{name}”…") if remote else _("Opening “{name}”…")).format(name=name)
            ),
            button_label=_("_Cancel"),
            timeout=0,
        )
        toast.connect("button-clicked", lambda _t: cancellable.cancel())
        delay = SourceId()
        delay.add_timeout(
            LOADING_TOAST_DELAY_MS, lambda: self._closed or self.toast_overlay.add_toast(toast)
        )
        self._loading += 1
        app = self.get_application()  # gone from a window closed meanwhile

        def done() -> None:
            self._loading -= 1
            delay.remove()
            toast.dismiss()

        def target_window():
            """This window unless closed or holding work started while loading."""
            win = self if not self._closed and self.is_pristine() else app.new_window()
            win.present()
            return win

        def failed(error: Exception) -> None:
            done()
            if self._closed:
                return
            if not isinstance(error, gfile.Canceled):
                self.toast(
                    _("Could not open “{name}”: {error}").format(
                        name=name, error=_error_text(error)
                    )
                )
            if on_failed is not None:
                on_failed()

        def show_progress(fraction):
            def update():
                toast.set_title(
                    GLib.markup_escape_text(
                        _("Opening “{name}”… {percent} %").format(
                            name=name, percent=round(fraction * 100)
                        )
                    )
                )
                return GLib.SOURCE_REMOVE

            GLib.idle_add(update)

        def show_calculating():
            # no percentage: a single formula can take most of the time
            toast.set_title(GLib.markup_escape_text(_("Calculating “{name}”…").format(name=name)))
            return GLib.SOURCE_REMOVE

        def converted(result):
            if cancellable.is_cancelled():  # after the last check
                result = gfile.Canceled()
            if isinstance(result, Exception):
                failed(result)
                return GLib.SOURCE_REMOVE
            done()
            doc, report, etag = result
            target_window()._show_imported(doc, report, name, file, etag)
            return GLib.SOURCE_REMOVE

        def convert(data: bytes | None, etag: str | None = None) -> None:
            """Load in a thread (data None: read there)."""
            load_data, error = importer

            def work():
                try:
                    contents, tag = gfile.read(file, cancellable) if data is None else (data, etag)
                    wb, report = load_data(contents, show_progress, cancellable)
                    GLib.idle_add(show_calculating)
                    # calculated here, not in the UI thread
                    check = functools.partial(gfile.raise_if_canceled, cancellable)
                    result = Document(wb, check), report, tag
                except (OSError, error, gfile.Canceled) as e:
                    result = e
                except Exception as e:  # unexpected: still report instead of hanging
                    result = error(str(e) or type(e).__name__)
                GLib.idle_add(converted, result)

            threading.Thread(target=work, name="exqui-load", daemon=True).start()

        def retrieved(_file, result):
            try:
                _ok, data, etag = file.load_contents_finish(result)
            except GLib.Error as e:
                failed(gfile.os_error(e))
                return
            if excel:
                toast.set_title(GLib.markup_escape_text(_("Opening “{name}”…").format(name=name)))
                convert(bytes(data), etag or None)
                return
            done()
            win = target_window()
            give_up = on_failed if win is self else win.close  # drop a window opened for it
            if not win._load_data(file, bytes(data), etag or None, give_up) and give_up:
                give_up()

        if remote:
            file.load_contents_async(cancellable, retrieved)
        else:
            convert(None)

    def is_loading(self) -> bool:
        return bool(self._loading)

    def load_file(self, target: gfile.Target, on_cancel=None) -> bool:
        """Open a file; ambiguous text files after a format dialog (on_cancel: canceled)."""
        file = gfile.as_file(target)
        try:
            data, etag = gfile.read(file)
        except OSError as e:
            self._open_failed(file, e)
            return False
        return self._load_data(file, data, etag, on_cancel)

    def _load_data(self, file: Gio.File, data: bytes, etag: str | None, on_cancel=None) -> bool:
        kind = kind_of(file)
        try:
            if kind == "xlsx":
                if not xlsx_io.can_import():
                    self.toast(_("Opening Excel workbooks requires the openpyxl Python module"))
                    return False
                wb, report = xlsx_io.load_data(data)
                self._show_imported(Document(wb), report, gfile.basename(file), file, etag)
            elif kind == "ods":
                wb, report = ods_reader.load_data(data)
                self._show_imported(Document(wb), report, gfile.basename(file), file, etag)
            elif kind == "csv":
                encoding = csv_io.detect(data)
                text = csv_io.decode(data, encoding or csv_io.guesses(data)[0])
                ranked, clear = csv_io.delimiters(text, self.locale)
                if encoding is None or not clear:
                    self._choose_text_format(file, data, etag, encoding, ranked, on_cancel)
                    return True
                self._open_csv(file, data, etag, encoding, ranked[0])
            else:  # .exqui, or tried as one
                self.set_document(Document(native.loads(data)), file, etag=etag)
        except (
            UnicodeDecodeError,
            native.FileFormatError,
            xlsx_io.XlsxError,
            ods_reader.OdsError,
        ) as e:
            self._open_failed(file, e)
            return False
        return True

    def _open_failed(self, file: Gio.File, error: Exception) -> None:
        self.toast(
            _("Could not open “{name}”: {error}").format(
                name=gfile.basename(file), error=_error_text(error)
            )
        )

    def _show_imported(
        self, doc, report, name: str, origin: Gio.File, etag: str | None = None
    ) -> None:
        """Edit the file itself if nothing was skipped and it can be written back,
        else show an untitled copy, list what was not imported."""
        if not report and _writes_back(origin):
            self.set_document(doc, origin, etag=etag)
            return
        self.set_document(doc, None, name, origin=origin, etag=etag)
        if report:
            self._show_import_report(name, report)

    def _open_csv(
        self, file: Gio.File, data: bytes, etag: str | None, encoding: str, delimiter: str
    ) -> None:
        # saved back to the CSV (asking first if lossy)
        wb, csv_format = csv_io.parse(data, gfile.basename(file), self.locale, encoding, delimiter)
        self.set_document(Document(wb), file, csv_format=csv_format, etag=etag)

    def _choose_text_format(
        self,
        file: Gio.File,
        data: bytes,
        etag: str | None,
        encoding: str | None,
        delimiters: list,
        on_cancel=None,
    ) -> None:
        """Ask for the encoding (None: not clear) and the delimiter."""
        dialog = TextImportDialog(gfile.basename(file), data, encoding, delimiters)
        opened = []

        def chosen(_dialog, encoding, delimiter):
            opened.append(encoding)
            self._open_csv(file, data, etag, encoding, delimiter)

        def closed(_dialog):
            if not opened and on_cancel is not None:
                on_cancel()

        dialog.connect("chosen", chosen)
        dialog.connect("closed", closed)
        dialog.present(self)

    def save(self, then=None):
        if not self._finish_edit():
            return
        if self.file is None:
            self.save_as(then)
        elif self.csv_format is not None:
            self._save_csv(self.file, self.csv_format, self._csv_target(), then)
        elif kind_of(self.file) == "xlsx":
            self._save_xlsx(self.file, then)
        elif kind_of(self.file) == "ods":
            self._save_ods(self.file, then)
        else:
            self._save_native(self.file, then)

    def _save_native(self, file: Gio.File, then=None, new: bool = False) -> None:
        """new: switch to file once written."""

        def write(etag):
            # relative links follow to the new folder
            undo_rebase = self._rebase_links(file.get_path())
            try:
                return native.save(self.workbook, file, etag)
            except Exception:
                undo_rebase()
                raise

        def adopt():
            self.file, self.csv_format, self.csv_sheet = file, None, None

        self._write(file, write, then, check=not new, adopt=adopt if new else None)

    def _write(
        self,
        file: Gio.File,
        writer: Callable[[str | None], str | None],
        then=None,
        check=True,
        adopt: Callable[[], None] | None = None,
    ) -> None:
        """writer(etag) -> new etag; adopt() on success. check: ask before overwriting
        external changes."""
        try:
            etag = writer(self._etag if check else None)
        except gfile.FileChangedError:
            present_alert(
                FileChangedDialog(gfile.basename(file)),
                self,
                {
                    "overwrite": lambda: self._write(file, writer, then, False, adopt),
                    "save-as": lambda: self.save_as(then),
                },
            )
            return
        except OSError as e:
            self.toast(_("Could not save: {error}").format(error=_error_text(e)))
            return
        if adopt is not None:
            adopt()
        self._etag = etag
        self._watch_file()
        self._watch_links()  # new link base
        self.document.history.mark_saved()
        self._update_title()
        if then is not None:
            then()

    def save_as(self, then=None):
        if not self._finish_edit():
            return
        # new, imported and CSV workbooks default to Excel; Exqui workbooks keep their name
        extension = ".xlsx" if xlsx_io.can_export() else native.EXTENSION
        base = os.path.splitext(self.title_hint or "Untitled")[0] + extension
        if self.file is not None and self.csv_format is not None:  # data.csv -> data.xlsx
            base = os.path.splitext(gfile.basename(self.file))[0] + extension
        elif self.file is not None:
            base = gfile.basename(self.file)

        def chosen(file):
            # overwrite confirmed by the dialog
            name = gfile.basename(file).lower()
            kind = kind_of(file)
            if name.endswith(".xlsx") and xlsx_io.can_export():
                self._save_xlsx(file, then, new=True)
            elif kind == "ods":
                self._save_ods(file, then, new=True)
            elif kind == "csv":
                tsv = name.endswith(".tsv")
                delimiter = "\t" if tsv else csv_io.default_delimiter(self.locale)
                sheet = self.current_sheet()
                if sheet is None or sheet.chart is not None:
                    sheet = self.workbook.visible_sheets()[0]
                fmt = csv_io.CsvFormat(delimiter=delimiter)
                self._save_csv(file, fmt, sheet, then, new=True)
            else:  # .xlsm and unknown: .exqui
                file = self._with_extension(file, native.EXTENSION)
                if file is not None:
                    self._save_native(file, then, new=True)

        self._ask_save_file(self.save_dialog, base, None, chosen)

    def _csv_target(self):
        """Sheet saved to the CSV: the one read, else the first visible."""
        if self.csv_sheet in self.workbook.sheets:
            return self.csv_sheet
        return self.workbook.visible_sheets()[0]

    def _save_csv(self, file: Gio.File, fmt, sheet, then=None, new: bool = False) -> None:
        """Asks first if content is lost; new: switch to file once written."""
        accepted = () if new else self._csv_accepted
        lost = tuple(csv_io.lost_features(self.workbook, sheet, fmt))

        def write(confirmed: bool):
            def adopt():
                if new:
                    self.file, self.csv_format, self.csv_sheet = file, fmt, sheet
                    self._csv_accepted = ()
                if confirmed:
                    self._csv_accepted = lost  # not asked again for the same losses

            self._write(
                file,
                lambda etag: csv_io.save(sheet, file, self.locale, fmt=fmt, etag=etag),
                then,
                check=not new,
                adopt=adopt,
            )

        if not lost or set(lost) <= set(accepted):
            write(False)
            return
        dialog = CsvSaveDialog(gfile.basename(file), list(lost))
        present_alert(
            dialog, self, {"csv": lambda: write(True), "save-as": lambda: self.save_as(then)}
        )

    def _export_csv_dialog(self):
        grid = self.grid()
        if grid is None or not self._finish_edit():
            return

        def chosen(file):
            try:
                csv_io.save(grid.sheet, file, self.locale)
            except OSError as e:
                self.toast(_("Could not export: {error}").format(error=_error_text(e)))
                return
            self.toast(_("Exported “{name}”").format(name=grid.sheet.name))

        self._ask_save_file(self.export_dialog, f"{grid.sheet.name}.csv", None, chosen)

    def _show_import_report(self, name: str, report):
        toast = Adw.Toast(
            title=GLib.markup_escape_text(
                _("Some content of “{name}” was not imported").format(name=name)
            ),
            button_label="_Details",
            timeout=8,
        )
        toast.connect("button-clicked", lambda _t: ImportReportDialog(name, report).present(self))
        self.show_toast(toast)

    def _export_xlsx_dialog(self):
        if not self._finish_edit():
            return
        base = os.path.splitext(self.title_hint or self._file_name("Untitled"))[0]

        self._ask_save_file(
            self.xlsx_dialog,
            base + ".xlsx",
            ".xlsx",
            lambda file: self.export_xlsx(file, overwrite=True),
        )

    def _export_ods_dialog(self):
        if not self._finish_edit():
            return
        base = os.path.splitext(self.title_hint or self._file_name("Untitled"))[0]

        self._ask_save_file(
            self.ods_dialog,
            base + ".ods",
            ".ods",
            lambda file: self.export_ods(file, overwrite=True),
        )

    def _save_xlsx(self, file: Gio.File, then=None, new: bool = False) -> None:
        """Replaces file; new: switch to file once written."""
        self._save_workbook(file, xlsx_io.save, then, new)

    def _save_ods(self, file: Gio.File, then=None, new: bool = False) -> None:
        """new: switch to file once written."""
        self._save_workbook(file, ods_writer.save, then, new)

    def _save_workbook(self, file: Gio.File, save, then=None, new: bool = False) -> None:
        """Write via save (xlsx/ods), toasting losses; new: switch to file once written."""

        def write(etag):
            result = save(self.workbook, file, overwrite=True, etag=etag)
            notes = _export_losses(result)
            if notes:
                self.toast(" – ".join(notes))
            return result.etag

        def adopt():
            self.file, self.csv_format, self.csv_sheet = file, None, None

        self._write(file, write, then, check=not new, adopt=adopt if new else None)

    def export_xlsx(self, target: gfile.Target, overwrite: bool = False) -> bool:
        """overwrite: replace an existing file."""
        return self._export(target, xlsx_io.save, overwrite)

    def export_ods(self, target: gfile.Target, overwrite: bool = False) -> bool:
        """overwrite: replace an existing file."""
        return self._export(target, ods_writer.save, overwrite)

    def _export(self, target: gfile.Target, save, overwrite: bool) -> bool:
        try:
            result = save(self.workbook, target, overwrite)
        except FileExistsError:
            name = gfile.basename(target)
            self.toast(_("“{name}” already exists – choose a new file name").format(name=name))
            return False
        except OSError as e:
            self.toast(_("Could not export: {error}").format(error=_error_text(e)))
            return False
        name = gfile.basename(target)
        notes = _export_losses(result)
        message = _("Exported “{name}”").format(name=name)
        self.toast(" – ".join([message, *notes]))
        return True

    def _on_close_request(self, _window):
        if self._close_confirmed or not self.document.history.modified:
            self._release()
            return False
        dialog = SaveChangesDialog()

        def close_now():
            self._close_confirmed = True
            self.close()

        present_alert(
            dialog, self, {"discard": close_now, "save": lambda: self.save(then=close_now)}
        )
        return True


def _importer(kind: str | None):
    """(load_data, error) for formats loaded in a thread, else None."""
    if kind == "xlsx" and xlsx_io.can_import():
        return xlsx_io.load_data, xlsx_io.XlsxError
    if kind == "ods":
        return ods_reader.load_data, ods_reader.OdsError
    return None


def _writes_back(file: Gio.File) -> bool:
    """Whether save() can rewrite an imported file in its own format."""
    if kind_of(file) == "ods":
        return True
    return gfile.basename(file).lower().endswith(".xlsx") and xlsx_io.can_export()


def _export_losses(result: xlsx_io.ExportResult | ods_writer.ExportResult) -> list[str]:
    notes = []
    if result.as_values:
        notes.append(
            ngettext(
                "{count} formula with links to other workbooks was saved as its value",
                "{count} formulas with links to other workbooks were saved as their values",
                result.as_values,
            ).format(count=result.as_values)
        )
    if result.pictures_skipped:
        notes.append(
            ngettext(
                "{count} picture in a format Excel files cannot hold was left out",
                "{count} pictures in formats Excel files cannot hold were left out",
                result.pictures_skipped,
            ).format(count=result.pictures_skipped)
        )
    if result.pivots_as_values:
        notes.append(
            ngettext(
                "{count} pivot table was saved as its values",
                "{count} pivot tables were saved as their values",
                result.pivots_as_values,
            ).format(count=result.pivots_as_values)
        )
    lost = getattr(result, "lost", ())
    if lost:
        notes.append(_("Not saved: {features}").format(features=", ".join(lost)))
    return notes


def _error_text(e: Exception) -> str:
    """User-facing error message (OSError: without errno prefix)."""
    return (e.strerror if isinstance(e, OSError) else None) or str(e)
