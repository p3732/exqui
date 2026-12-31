# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: save & reload, PDF, Excel, OpenDocument and CSV import/export."""

import contextlib
import os
import threading

from exqui.core.base.address import Range
from gi.repository import Adw, Gio, GObject, Gtk

from .util import (
    check,
    check_eq,
    find_buttons_in,
    frames,
    iter_children,
    put,
    shot,
    type_text,
    until,
)


def xlsx_value(path: str, sheet: str, cell: str):
    from exqui.core.fileio import xlsx_io

    at = Range.parse(cell)
    return xlsx_io.load(path)[0].sheet_by_name(sheet).value(at.top, at.left)


def _has_handlers(obj, signal: str) -> bool:
    signal_id = GObject.signal_lookup(signal, obj.__gtype__)
    return GObject.signal_has_handler_pending(obj, signal_id, 0, True)


def save_reload(ctx):
    """In a second window; closing it drops its connections."""
    app, win, outdir = ctx.app, ctx.win, ctx.outdir
    path = os.path.join(outdir, "smoke.exqui")
    if os.path.exists(path):
        os.remove(path)
    header = win.window_title.get_ancestor(Adw.HeaderBar)
    height = header.get_height()
    check_eq(win.window_title.get_subtitle(), "", "no subtitle before saving")
    win.file = Gio.File.new_for_path(path)
    win.save()
    check(not win.document.history.modified, "saved state")
    subtitle = win.window_title.get_subtitle()
    check_eq(os.path.expanduser(subtitle), os.path.dirname(path), "subtitle is the folder")
    check(not subtitle.startswith(os.path.expanduser("~")), f"home folder as ~ ({subtitle!r})")
    yield from shot(win, "40-title")
    yield from frames(2)
    check(
        win.window_title.get_title() == win.get_title() and header.get_height() == height,
        f"name and folder in a header bar of the same height ({height}, {header.get_height()})",
    )
    check_eq(win.get_title(), "smoke.exqui", "title is the file name")
    win2 = app.new_window()
    win2.present()
    check(win2.load_file(path), "reload saved file")
    check_eq(win2.workbook.sheets[0].value(4, 3), 30, "reloaded values")
    # process-wide connections (StyleManager, workbook)
    grid2, doc2 = win2.grid(), win2.document
    check(
        grid2._style_signals.dup_target() is not None, "grid follows the accent color while shown"
    )
    win2.close()
    yield
    check(
        grid2._style_signals.dup_target() is None,
        "closed window: StyleManager handler disconnected",
    )
    check(
        not _has_handlers(doc2, "changed")
        and not _has_handlers(doc2.history, "changed")
        and not _has_handlers(doc2.history, "notify"),
        "closed window: document and history handlers disconnected",
    )
    del grid2, doc2, win2


def file_changed(ctx):
    """Saving over external changes asks first."""
    win, outdir = ctx.win, ctx.outdir
    path = os.path.join(outdir, "changed.exqui")
    if os.path.exists(path):
        os.remove(path)
    win.file = Gio.File.new_for_path(path)
    win.save()
    check(win.lookup_action("undo").get_enabled() is False, "undo disabled without steps (bound)")
    with open(path, "w") as f:
        f.write('{"written": "by another program, with a different size"}')
    grid = win.grid()
    grid.select_range(Range.parse("F1"))
    type_text(grid, "7")
    check(win.lookup_action("undo").get_enabled(), "undo enabled after an edit (bound)")
    win.save()
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and type(dialog).__name__ == "FileChangedDialog",
        "changed file: asks before overwriting",
    )
    with open(path) as f:
        check("another program" in f.read(), "nothing written before answering")
    if dialog is not None:
        yield from shot(dialog, "41b-file-changed")
        dialog.emit("response", "overwrite")
        dialog.close()
    yield
    with open(path) as f:
        check("another program" not in f.read(), "overwritten after confirming")
    check(not win.document.history.modified, "saved after overwriting")
    type_text(grid, "8")
    win.save()
    yield
    check(win.get_visible_dialog() is None, "own save: no question next time (etag kept)")
    win.document.history.mark_saved()


def _emit_file_change(win, seconds=1.0):
    """As the monitor would (polling ones take seconds); waits for the check."""
    import time

    win._file_monitor.emit(
        "changed", win._watched_file, None, Gio.FileMonitorEvent.CHANGES_DONE_HINT
    )
    deadline = time.monotonic() + seconds
    while win._pending_check.added and time.monotonic() < deadline:
        yield


def external_change(ctx):
    """External change: reload if unmodified, else banner and Reload."""
    from exqui.core.editing.document import Document
    from exqui.core.fileio import native as native_io

    win, outdir = ctx.win, ctx.outdir
    path = os.path.join(outdir, "watched.exqui")
    if os.path.exists(path):
        os.remove(path)
    win.file = Gio.File.new_for_path(path)
    win.save()
    banner = win.file_changed_banner
    check(win._file_monitor is not None, "saved file is watched")
    yield from _emit_file_change(win)
    check(not banner.get_revealed(), "own save: no changed-file banner")

    def change_elsewhere(text):
        with open(path, "rb") as f:
            other = Document(native_io.loads(f.read()))
        put(other, other.workbook.sheets[0], {"A1": text})
        with open(path, "wb") as f:
            f.write(native_io.dumps(other.workbook))
        st = os.stat(path)  # coarse mtimes may keep the etag
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

    change_elsewhere("reloaded unasked")
    yield from _emit_file_change(win)
    check(
        win.workbook.sheets[0].raw(0, 0) == "reloaded unasked" and not banner.get_revealed(),
        "external change without unsaved changes: reloaded, no banner",
    )

    # modified: banner, ask for reload
    grid = win.grid()
    grid.select_range(Range.parse("B1"))
    type_text(grid, "mine")
    change_elsewhere("from elsewhere")
    yield from _emit_file_change(win)
    check(banner.get_revealed(), "external change with unsaved changes: banner shown")
    check("watched.exqui" in banner.get_title(), f"banner names the file ({banner.get_title()!r})")
    check_eq(win.workbook.sheets[0].raw(0, 1), "mine", "unsaved changes kept")
    yield from shot(win, "41d-file-changed-banner")
    win.activate_action("win.reload", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        dialog is not None and type(dialog).__name__ == "ReloadDialog",
        "reload with unsaved changes: asks first",
    )
    if dialog is not None:
        dialog.emit("response", "reload")
        dialog.force_close()
    yield
    check_eq(
        win.workbook.sheets[0].raw(0, 0), "from elsewhere", "reloaded the other program's text"
    )
    check(not win.document.history.modified, "reloaded: unmodified")
    check(win.file is not None and win.file.get_path() == path, "reloaded: same file")
    check(not banner.get_revealed(), "reloaded: banner hidden")

    os.remove(path)
    yield from _emit_file_change(win)
    check(banner.get_revealed() and not banner.get_button_label(), "deleted: banner without Reload")
    win.save()
    yield
    check(os.path.exists(path) and not banner.get_revealed(), "saving writes it again")


def pdf_export(ctx):
    win, outdir = ctx.win, ctx.outdir
    pdf = os.path.join(outdir, "sheet.pdf")
    if os.path.exists(pdf):
        os.unlink(pdf)
    check(win.export_pdf(pdf), "PDF export reports success")
    check(os.path.exists(pdf) and os.path.getsize(pdf) > 1000, "PDF file written")
    yield
    # no local path: printed to a temp file, then copied (here to a read-only resource: fails)
    import glob
    import tempfile

    def temps():
        return set(glob.glob(os.path.join(tempfile.gettempdir(), "exqui-*.pdf")))

    before, done = temps(), []
    target = Gio.File.new_for_uri("resource:///io/github/p3732/exqui/sheet.pdf")
    win.export_pdf_file(target, lambda: done.append(True))
    check(win._exporting == 1, "remote PDF: printed, copying in the background")
    check(temps() == before, "temporary PDF removed")
    yield from until(lambda: not win._exporting, 200)
    check(not done, "failed copy is not reported as exported")


def remote(ctx):
    """Non-local files (here a GResource, remote to Gio) load without blocking, then open."""
    import shutil
    import subprocess

    import openpyxl
    from exqui.core.fileio import native as native_io

    app, win, wb, outdir = ctx.app, ctx.win, ctx.wb, ctx.outdir
    compiler = shutil.which("glib-compile-resources")
    if compiler is None:
        print("skip remote: glib-compile-resources missing")
        return
    folder = os.path.join(outdir, "remote")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "remote.csv"), "w") as f:
        f.write("Fruit,Count\nKiwi,4\n")
    native_io.save(wb, os.path.join(folder, "remote.exqui"))
    book = openpyxl.Workbook()
    book.active["A1"] = 42
    book.save(os.path.join(folder, "remote.xlsx"))
    names = ("remote.csv", "remote.exqui", "remote.xlsx")
    with open(os.path.join(folder, "remote.gresource.xml"), "w") as f:
        f.write(
            '<gresources><gresource prefix="/smoke/remote">'
            + "".join(f"<file>{n}</file>" for n in names)
            + "</gresource></gresources>"
        )
    bundle = os.path.join(folder, "remote.gresource")
    subprocess.run(
        [compiler, f"--sourcedir={folder}", f"--target={bundle}", "remote.gresource.xml"],
        cwd=folder,
        check=True,
    )
    Gio.Resource.load(bundle)._register()

    def uri(name):
        return Gio.File.new_for_uri(f"resource:///smoke/remote/{name}")

    win.document.history.mark_saved()

    def empty_window():  # file opens in a pristine one
        w = app.new_window()
        w.present()
        return w

    csv_file = uri("remote.csv")
    check(not csv_file.is_native(), "resource files count as not local")
    cwin = empty_window()
    cwin.load_file_async(csv_file)
    check(cwin.is_loading(), "remote CSV: retrieved in the background")
    yield from shot(cwin, "41c-retrieving")
    yield from until(lambda: not cwin.is_loading(), 200)
    check(
        cwin.file is not None
        and cwin.file.equal(csv_file)
        and cwin.csv_format is not None
        and cwin.workbook.sheets[0].value(1, 1) == 4,
        "remote CSV opened after retrieving",
    )
    check("remote.csv" in cwin.get_title(), f"title names the remote file ({cwin.get_title()!r})")
    check_eq(
        cwin.window_title.get_subtitle(), "resource:///smoke/remote", "subtitle of a remote file"
    )
    nwin = empty_window()
    nwin.load_file_async(uri("remote.exqui"))
    yield from until(lambda: not nwin.is_loading(), 200)
    check_eq(nwin.workbook.sheets[0].value(4, 3), 30, "remote .exqui opened")
    xlwin = empty_window()
    xlwin.load_file_async(uri("remote.xlsx"))
    check(xlwin.is_loading(), "remote Excel workbook: retrieved in the background")
    yield from until(lambda: not xlwin.is_loading(), 300)
    check(
        xlwin.file is not None and xlwin.workbook.sheets[0].value(0, 0) == 42,
        "remote Excel workbook opened as the window's file",
    )
    xwin = empty_window()
    xwin.load_file_async(uri("missing.exqui"))
    yield from until(lambda: not xwin.is_loading(), 200)
    check(xwin.file is None and xwin.is_pristine(), "missing remote file: nothing opened")
    for w in (cwin, nwin, xlwin, xwin):
        w.document.history.mark_saved()
        w.destroy()
    yield


@contextlib.contextmanager
def _held_calculation():
    """(calculated formulas, event they wait for)."""
    from exqui.core.evaluation import engine

    evaluate, started, go_on = engine.evaluate_cell, [], threading.Event()

    def held(tree, context):
        started.append(tree)
        go_on.wait(20)
        return evaluate(tree, context)

    engine.evaluate_cell = held
    try:
        yield started, go_on
    finally:
        go_on.set()
        engine.evaluate_cell = evaluate


def _workbook_with_formulas(path: str, count: int = 3) -> None:
    import openpyxl

    book = openpyxl.Workbook()
    for row, text in enumerate(("=1+1", "=A1*2", "=A2*2")[:count], 1):
        book.active[f"A{row}"] = text
    book.save(path)


def _toast_labels(win) -> list[str]:
    labels = (w for w in iter_children(win.toast_overlay) if isinstance(w, Gtk.Label))
    return [w.get_label() for w in labels]


def calculating(ctx):
    """After reading, the message of a loading workbook changes from the progress."""
    path = os.path.join(ctx.outdir, "calculating.xlsx")
    _workbook_with_formulas(path)
    win = ctx.app.new_window()
    win.present()
    yield
    message = _("Calculating “{name}”…").format(name="calculating.xlsx")
    with _held_calculation() as (started, go_on):
        win.load_file_async(path)
        yield from until(lambda: message in _toast_labels(win), 300)
        check(started and message in _toast_labels(win), "message while calculating")
        yield from shot(win, "37-calculating")
        go_on.set()
        yield from until(lambda: not win.is_loading(), 300)
    yield from frames(20)
    check(
        win.local_path == path
        and win.current_sheet().value(2, 0) == 8
        and message not in _toast_labels(win),
        "opened afterwards, without the message",
    )
    win.destroy()
    yield


def cancel_calculation(ctx):
    """Before other formulas and during the last one."""
    path = os.path.join(ctx.outdir, "cancel-calculation.xlsx")
    for count in (3, 1):
        _workbook_with_formulas(path, count)
        win = ctx.app.new_window()
        win.present()
        yield
        book, windows = win.workbook, len(ctx.app.get_windows())
        with _held_calculation() as (started, go_on):
            win.load_file_async(path)
            button = None
            for _frame in range(300):
                yield
                buttons = find_buttons_in(win.toast_overlay)
                button = next((b for b in buttons if b.get_label() == _("_Cancel")), None)
                if started and button is not None:
                    break
            button.emit("clicked")
            go_on.set()
            yield from until(lambda win=win: not win.is_loading(), 300)
        check(
            len(started) == 1
            and not win.is_loading()
            and win.workbook is book
            and len(ctx.app.get_windows()) == windows,
            f"canceled: no other of {count} formulas, nothing is opened ({len(started)})",
        )
        win.destroy()
        yield


def xlsx(ctx):
    """Background import, import report, export."""
    app, win, outdir = ctx.app, ctx.win, ctx.outdir
    import openpyxl
    from openpyxl.styles import Font

    xpath = os.path.join(outdir, "excel-in.xlsx")
    book = openpyxl.Workbook()
    xs = book.active
    xs.title = "Budget"
    xs["A1"], xs["B1"] = "Item", "Amount"
    xs["A1"].font = Font(bold=True)
    xs["A2"], xs["B2"] = "Rent", 900
    xs["A3"], xs["B3"] = "Food", 250.5
    xs["B4"] = "=SUM(B2:B3)"
    xs["C2"] = "=SUM(Table1[Amount])"  # unparsable for Exqui yet, no cached value
    xs.merge_cells("D1:E2")
    from openpyxl.worksheet.datavalidation import DataValidation

    validation = DataValidation(type="list", formula1='"a,b"')
    xs.add_data_validation(validation)
    validation.add("F1")
    xs.freeze_panes = "A2"
    book.save(xpath)
    xwin = app.new_window()
    xwin.present()
    xwin.load_file_async(xpath)
    check(xwin.is_loading(), "xlsx loads in the background")
    yield from until(lambda: not xwin.is_loading(), 20)
    check(not xwin.is_loading() and xwin.local_path == xpath, "background load finished")
    # editing during a load keeps the edit; the file opens elsewhere
    ywin = app.new_window()
    ywin.present()
    yield
    ywin.load_file_async(xpath)
    ygrid = ywin.grid()
    ygrid.set_cell_text(0, 0, "my work")
    before = len(app.get_windows())
    yield from until(lambda: not ywin.is_loading(), 20)
    check(
        ywin.grid().sheet.raw(0, 0) == "my work" and len(app.get_windows()) == before + 1,
        "file loaded during editing opens in a new window",
    )
    for w in list(app.get_windows()):
        if w not in (win, xwin):
            w.document.history.mark_saved()
            w.destroy()
    yield
    xsheet = xwin.workbook.sheets[0]
    check(xsheet.name == "Budget" and xsheet.value(3, 1) == 1150.5, "xlsx values and formulas")
    check(xsheet.style(0, 0).bold and xsheet.freeze_rows == 1, "xlsx styles and frozen panes")
    xsheet.cell(1, 2).fallback = 900.0  # as if cached in the file
    xgrid = xwin.grid()
    xgrid.queue_draw()
    yield
    tx, ty, _tw, _th = xgrid.cell_rect(1, 2)
    check_eq(xgrid.hit(tx + 3, ty + 3), ("cell", 1, 2), "hit imported-result cell")
    check(
        xwin.local_path == xpath and "excel-in" in xwin.get_title(),
        "fully imported xlsx opens as the window's file",
    )
    from openpyxl.styles import PatternFill

    lossy = os.path.join(outdir, "excel-lossy.xlsx")
    xs["A5"].fill = PatternFill("darkGrid", fgColor="FFFF0000")  # not imported
    book.save(lossy)
    lwin = app.new_window()
    lwin.present()
    lwin.load_file(lossy)
    yield
    check(
        lwin.file is None and lwin.title_hint == "excel-lossy.xlsx",
        "xlsx with skipped content opens as an untitled copy",
    )
    check(lwin._file_monitor is not None, "untitled copy watches the imported file")
    xs["H1"] = "changed elsewhere"
    book.save(lossy)
    st = os.stat(lossy)  # coarse mtimes may keep the etag
    os.utime(lossy, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    yield from _emit_file_change(lwin)
    check(
        lwin.file is None
        and lwin.workbook.sheets[0].value(0, 7) == "changed elsewhere"
        and not lwin.file_changed_banner.get_revealed(),
        "changed imported file: imported again as an untitled copy",
    )
    lwin.document.history.mark_saved()
    lwin.destroy()
    from exqui.core.fileio.xlsx_io import load as xload
    from exqui.ui.dialog.dialogs import ImportReportDialog

    _wb, rep = xload(xpath)
    report_dialog = ImportReportDialog("excel-in.xlsx", rep)
    report_dialog.present(xwin)
    yield
    check(
        _("data validation") not in report_dialog.details.get_label()
        and [v.values for v in xgrid.sheet.validation] == [('"a,b"',)],
        f"data validation imported ({report_dialog.details.get_label()!r})",
    )
    check(
        _("merged cells") not in report_dialog.details.get_label()
        and xgrid.sheet.merges == [Range.parse("D1:E2")],
        "merged cells imported",
    )
    yield from shot(xwin, "13-import-report")
    report_dialog.close()
    yield
    yield from shot(xwin, "13b-imported-result-marker")
    out_x = os.path.join(outdir, "excel-out.xlsx")
    if os.path.exists(out_x):
        os.unlink(out_x)
    check(xwin.export_xlsx(out_x) and os.path.exists(out_x), "export xlsx")
    size = os.path.getsize(out_x)
    check(
        not xwin.export_xlsx(out_x) and os.path.getsize(out_x) == size,
        "existing xlsx not overwritten unless confirmed",
    )
    check(xwin.export_xlsx(out_x, overwrite=True), "confirmed overwrite of an xlsx")
    check(
        xwin._with_extension(Gio.File.new_for_path(out_x[: -len(".xlsx")]), ".xlsx") is None,
        "an appended extension never overwrites an existing file",
    )
    saved_x = os.path.join(outdir, "excel-saved.xlsx")
    if os.path.exists(saved_x):
        os.unlink(saved_x)
    xwin._save_xlsx(Gio.File.new_for_path(saved_x), new=True)
    check(
        xwin.local_path == saved_x and not xwin.document.history.modified,
        "Save As xlsx makes it the window's file",
    )
    xgrid = xwin.grid()
    xgrid.select_range(Range.parse("Z1"))
    type_text(xgrid, "again")
    xwin.save()
    yield
    check(
        xwin.get_visible_dialog() is None
        and not xwin.document.history.modified
        and xlsx_value(saved_x, xgrid.sheet.name, "Z1") == "again",
        "saving again writes the xlsx without asking",
    )
    check(xwin.lookup_action("export-xlsx").get_enabled(), "export action enabled")
    xwin.document.history.mark_saved()
    xwin.destroy()
    yield


def ods_value(path: str, sheet: str, cell: str):
    from exqui.core.editing.document import Document
    from exqui.core.fileio.ods import reader

    at = Range.parse(cell)
    with open(path, "rb") as f:
        wb = reader.load_data(f.read())[0]
    Document(wb)  # calculate formulas
    return wb.sheet_by_name(sheet).value(at.top, at.left)


def ods(ctx):
    """Export, background open and save in place, Save As .ods, save again."""
    app, outdir = ctx.app, ctx.outdir
    path = os.path.join(outdir, "ods-out.ods")
    saved = os.path.join(outdir, "ods-saved.ods")
    for p in (path, saved):
        if os.path.exists(p):
            os.unlink(p)
    owin = app.new_window()
    owin.present()
    yield
    ogrid = owin.grid()
    ogrid.set_cell_text(0, 0, "21")
    ogrid.set_cell_text(1, 0, "=A1*2")
    yield
    name = ogrid.sheet.name
    check(owin.lookup_action("export-ods").get_enabled(), "ods export action enabled")
    check(owin.export_ods(path) and ods_value(path, name, "A2") == 42, "export ods")
    check(not owin.export_ods(path), "existing ods not overwritten unless confirmed")
    owin.document.history.mark_saved()
    owin.destroy()
    iwin = app.new_window()
    iwin.present()
    iwin.load_file_async(path)
    check(iwin.is_loading(), "ods loads in the background")
    yield from until(lambda: not iwin.is_loading(), 20)
    check(
        iwin.local_path == path
        and iwin.title_hint is None
        and iwin.workbook.sheets[0].raw(1, 0) == "=A1*2"
        and iwin.workbook.sheets[0].value(1, 0) == 42,
        "fully imported ods opens as the window's file with its formulas",
    )
    igrid = iwin.grid()
    igrid.select_range(Range.parse("C1"))
    type_text(igrid, "direct")
    iwin.save()
    yield
    check(
        iwin.get_visible_dialog() is None
        and not iwin.document.history.modified
        and ods_value(path, igrid.sheet.name, "C1") == "direct",
        "saving writes the opened ods without asking",
    )
    iwin._save_ods(Gio.File.new_for_path(saved), new=True)
    check(
        iwin.local_path == saved and not iwin.document.history.modified,
        "Save As ods makes it the window's file",
    )
    igrid = iwin.grid()
    igrid.select_range(Range.parse("B1"))
    type_text(igrid, "again")
    iwin.save()
    yield
    check(
        iwin.get_visible_dialog() is None
        and not iwin.document.history.modified
        and ods_value(saved, igrid.sheet.name, "B1") == "again",
        "saving again writes the ods without asking",
    )
    iwin.document.history.mark_saved()
    iwin.destroy()
    yield


def csv_save(ctx):
    """Saved back to themselves; losing something asks first."""
    app, outdir = ctx.app, ctx.outdir
    cpath = os.path.join(outdir, "smoke.csv")
    original = "Code,Amount\r\n007,1.50\r\n"
    with open(cpath, "w", newline="") as f:
        f.write(original)
    cwin = app.new_window()
    cwin.present()
    check(
        cwin.load_file(cpath) and cwin.local_path == cpath and cwin.csv_format is not None,
        "CSV opened as itself",
    )
    cgrid = cwin.grid()
    cgrid.select_range(Range.parse("C1"))
    type_text(cgrid, "Note")
    cwin.save()
    yield
    with open(cpath, newline="") as f:
        saved = f.read()
    check(
        saved == "Code,Amount,Note\r\n007,1.50,\r\n" and cwin.get_visible_dialog() is None,
        f"plain CSV saved without asking, unchanged cells kept ({saved!r})",
    )
    cgrid.select_range(Range.parse("A1"))
    cwin.activate_action("win.bold", None)
    cwin.save()
    yield
    dialog = cwin.get_visible_dialog()
    check(
        dialog is not None
        and type(dialog).__name__ == "CsvSaveDialog"
        and _("cell formatting (fonts, colors, borders, alignment)") in dialog.get_body(),
        "losing formatting asks before saving",
    )
    if dialog is not None:
        yield from shot(dialog, "41-csv-save")
        dialog.emit("response", "csv")
        dialog.close()  # as a response click does
    yield
    with open(cpath, newline="") as f:
        saved = f.read()
    check(
        not cwin.document.history.modified and saved.startswith("Code,"), "saved after confirming"
    )
    cwin.save()
    yield
    check(cwin.get_visible_dialog() is None, "the same losses are not asked about again")
    # Save As: the window shows a chosen file only once it is written
    missing = Gio.File.new_for_path(os.path.join(outdir, "missing-folder", "x.exqui"))
    cwin._save_native(missing, new=True)
    check(
        cwin.local_path == cpath and cwin.csv_format is not None,
        "failed Save As keeps the window's file",
    )
    copy = os.path.join(outdir, "smoke-copy.tsv")
    if os.path.exists(copy):
        os.remove(copy)
    copy_file = Gio.File.new_for_path(copy)
    tsv = cwin.csv_format.__class__(delimiter="\t")
    cwin._save_csv(copy_file, tsv, cwin.csv_sheet, new=True)
    yield
    dialog = cwin.get_visible_dialog()
    check(dialog is not None, "Save As CSV asks again about losses for the new file")
    if dialog is not None:
        dialog.emit("response", "cancel")
        dialog.close()
    yield
    check(
        cwin.local_path == cpath and not os.path.exists(copy),
        "canceled Save As CSV keeps the window's file",
    )
    cwin._save_csv(copy_file, tsv, cwin.csv_sheet, new=True)
    yield
    dialog = cwin.get_visible_dialog()
    if dialog is not None:
        dialog.emit("response", "csv")
        dialog.close()
    yield
    check(
        cwin.local_path == copy and cwin.csv_format == tsv and os.path.exists(copy),
        "confirmed Save As CSV switches to the new file",
    )
    cwin.document.history.mark_saved()
    cwin.destroy()
    yield


def csv_import(ctx):
    """Encoding or separator chosen with a preview."""
    app, outdir = ctx.app, ctx.outdir
    from exqui.ui.dialog.text_import_dialog import TextImportDialog

    ewin = app.new_window()
    ewin.present()
    examples = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")
    legacy = os.path.join(examples, "windows-1252.csv")
    canceled = []
    check(ewin.load_file(legacy, lambda: canceled.append(True)), "Windows-1252 file accepted")
    yield
    dialog = ewin.get_visible_dialog()
    text = lambda d: d.preview.get_buffer().get_property("text")
    check(
        isinstance(dialog, TextImportDialog)
        and dialog.encoding == "cp1252"
        and "München" in text(dialog),
        "encoding dialog guesses Windows-1252 and previews it",
    )
    if isinstance(dialog, TextImportDialog):
        yield from shot(dialog, "42-encoding")
        dialog.encoding_row.set_selected(dialog.codecs.index("cp1251"))
        check("München" not in text(dialog), "the preview follows the chosen encoding")
        dialog.encoding_row.set_selected(0)
        dialog.on_open()
    yield
    check(
        ewin.csv_format is not None
        and ewin.csv_format.encoding == "cp1252"
        and ewin.workbook.sheets[0].value(1, 1) == "München"
        and not canceled,
        "opened with the chosen encoding",
    )
    ewin.destroy()
    yield
    # UTF-8, but "," and ";" both split evenly: only the separator is asked
    dpath = os.path.join(outdir, "unclear.csv")
    with open(dpath, "w") as f:
        f.write("a,b;c\nd,e;f\n")
    dwin = app.new_window()
    dwin.present()
    check(dwin.load_file(dpath), "unclear separator accepted")
    yield
    dialog = dwin.get_visible_dialog()
    check(
        isinstance(dialog, TextImportDialog)
        and not dialog.encoding_row.get_visible()
        and dialog.delimiters[:2] == [",", ";"]
        and "│" in text(dialog),
        "unclear separator: only the separator is asked, preview as columns",
    )
    if isinstance(dialog, TextImportDialog):
        dialog.delimiter_row.set_selected(1)
        check(
            text(dialog).startswith("a,b │ c"), f"preview follows the separator ({text(dialog)!r})"
        )
        yield from shot(dialog, "43-separator")
        dialog.on_open()
    yield
    check(
        dwin.csv_format is not None
        and dwin.csv_format.delimiter == ";"
        and dwin.workbook.sheets[0].value(0, 0) == "a,b",
        "opened with the chosen separator",
    )
    dwin.destroy()
    yield
