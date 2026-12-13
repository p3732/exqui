# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin for links to other workbooks: banner, updating, picking linked files
the sandbox can't read by path."""

import os
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from gi.repository import Adw, Gio, GLib, Gtk

from ...core.editing.commands import SetExternal
from ...core.features import external
from ...core.fileio.formats import read_workbook
from ...core.fileio.host import host_dir, host_path
from ..dialog.external_links_dialog import ExternalLinksDialog
from ..util.feedback import present_alert

if TYPE_CHECKING:
    from ...core.editing.document import Document
    from ...core.model.workbook import Workbook


class LinksHost(Protocol):
    """Host attributes LinksMixin uses beyond Adw.ApplicationWindow."""

    document: Document
    workbook: Workbook
    local_path: str | None  # of the shown workbook's file
    links_changed_banner: Adw.Banner
    _link_base: str | None  # folder relative link paths start from
    _link_access: dict  # casefolded book -> readable path picked this session
    _closed: bool  # window was closed
    toast: Callable[..., None]


class LinksMixin:
    def _start_links(self, origin: str | None) -> None:
        """Reset link state; relative links start from origin's folder (None: new)."""
        self._link_base = host_dir(origin)
        self._link_access = {}
        self._update_links_banner()

    def _update_links_banner(self, new_only: bool = False) -> None:
        """Reveal the banner if links need updating (new_only: only for never-read books,
        never hides)."""
        wb = self.workbook
        if new_only:
            if external.unread(wb):
                self.links_changed_banner.set_revealed(True)
        else:
            self.links_changed_banner.set_revealed(external.has_external_refs(wb))

    def _rebase_links(self, path: str | None) -> Callable[[], None]:
        """Rebase relative links onto path's folder; returns an undo."""
        old_base, new_base = self._link_base, host_dir(path)
        if new_base == old_base:
            return lambda: None
        books = list(self.workbook.external.values())
        old_paths = [book.path for book in books]
        for book in books:
            if not os.path.isabs(book.path):
                book.path = external.relative(external.resolve(book.path, old_base), new_base)
        self._link_base = new_base

        def undo() -> None:
            for book, old in zip(books, old_paths, strict=True):
                book.path = old
            self._link_base = old_base

        return undo

    def update_links(self) -> None:
        """Re-read linked workbooks; ask to locate unreadable ones."""
        links = external.links(self.workbook)
        tries = {
            key: self._link_access.get(key) or external.resolve(book.path, self._link_base)
            for key, book in links.items()
        }
        self._read_links(tries, {}, ask=True)

    def _read_links(self, tries: dict[str, str], chosen: dict[str, str], ask: bool) -> None:
        """Read tries {key: path} in a thread, then apply; chosen: user-picked paths,
        stored as new link paths."""
        workbook = self.workbook  # results belong to it, not to one shown later

        def work():
            results = {}
            for key, path in tries.items():
                try:
                    results[key] = read_workbook(path)
                except Exception as e:  # missing, no permission, damaged: report, keep old values
                    results[key] = e
            GLib.idle_add(self._apply_read_links, workbook, tries, chosen, results, ask)

        threading.Thread(target=work, name="exqui-links", daemon=True).start()

    def _apply_read_links(self, workbook, tries, chosen, results, ask: bool):
        if self._closed or workbook is not self.workbook:
            return GLib.SOURCE_REMOVE
        links = external.links(self.workbook)
        ranges = {
            key: sheets for key, (_name, sheets) in external.referenced(self.workbook).items()
        }
        updated = dict(self.workbook.external)
        read = 0
        for key, result in results.items():
            if isinstance(result, Exception) or key not in links:
                continue
            book = links[key]
            path = book.path
            if key in chosen:  # user-picked: store its new path
                path = external.relative(host_path(chosen[key]), self._link_base)
                self._link_access[key] = chosen[key]
            updated[key] = external.refreshed(book, result, ranges.get(key, {}), path)
            read += 1
        if read:
            self.document.execute(SetExternal(updated))
        failed = [key for key, result in results.items() if isinstance(result, Exception)]
        if failed and ask:
            self._ask_to_open(failed, {k: tries[k] for k in failed})
        elif failed:
            self.toast(
                ngettext(
                    "{count} linked workbook could not be read – its values stay as last read",
                    "{count} linked workbooks could not be read – their values stay as last read",
                    len(failed),
                ).format(count=len(failed))
            )
        elif read:
            self.links_changed_banner.set_revealed(False)
            self.toast(
                ngettext(
                    "Updated {count} linked workbook", "Updated {count} linked workbooks", read
                ).format(count=read)
            )
        return GLib.SOURCE_REMOVE

    def _ask_to_open(self, keys: list[str], paths: dict[str, str]) -> None:
        links = external.links(self.workbook)
        dialog = ExternalLinksDialog([(links[k].name, paths[k]) for k in keys])

        present_alert(dialog, self, {"open": lambda: self._choose_links(keys, paths, {})})

    def _choose_links(self, keys: list[str], paths: dict[str, str], chosen: dict[str, str]) -> None:
        """Ask for each file in turn, starting at its expected path."""
        if not keys:
            if chosen:
                self._read_links(dict(chosen), chosen, ask=False)
            return
        key, rest = keys[0], keys[1:]
        name = external.links(self.workbook)[key].name
        dialog = Gtk.FileDialog(
            title=_("Open “{name}”").format(name=name),
            initial_file=Gio.File.new_for_path(paths[key]),
            modal=True,
        )

        def done(dlg, result):
            try:
                file = dlg.open_finish(result)
            except GLib.Error:
                file = None  # canceled: skip this one
            if file is not None and file.get_path():
                chosen[key] = file.get_path()
            self._choose_links(rest, paths, chosen)

        dialog.open(self, None, done)
