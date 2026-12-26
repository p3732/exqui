# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin for links to other workbooks: banner, updating, watching, picking files
the sandbox can't read by path."""

import os
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from gi.repository import Adw, Gio, GLib, Gtk

from ...core.editing.commands import SetExternal
from ...core.features import external
from ...core.fileio import gfile
from ...core.fileio.formats import read_workbook
from ...core.fileio.host import host_dir, host_path
from ...core.util.mainloop import SourceId
from ..dialog.external_links_dialog import ExternalLinksDialog, NetworkLinksDialog
from ..util.feedback import present_alert
from ..util.lifetime import connect_weak

DEBOUNCE_MS = 300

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
    _link_servers: set[str]  # network servers the user agreed to contact
    _link_monitors: dict[str, tuple[str, Gio.FileMonitor]]  # casefolded book -> watched path
    _link_etags: dict[str, str | None]  # path -> etag as read (None: missing)
    _changed_links: set[str]  # casefolded books changed since read
    _pending_link_check: SourceId
    _closed: bool  # window was closed
    toast: Callable[..., None]


def _etag(path: str) -> str | None:
    """None if missing."""
    try:
        return gfile.etag(path) or ""
    except FileNotFoundError:
        return None


class LinksMixin:
    def _start_links(self, origin: str | None) -> None:
        """Reset link state; relative links start from origin's folder (None: new)."""
        self._link_base = host_dir(origin)
        self._link_access = {}
        self._link_servers = set()
        self._unwatch_links()
        self._link_etags = {}
        self._changed_links = set()
        self._set_links_title()
        self._update_links_banner()
        self._watch_links()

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
            if not external.is_absolute(book.path):
                book.path = external.relative(external.resolve(book.path, old_base), new_base)
        self._link_base = new_base

        def undo() -> None:
            for book, old in zip(books, old_paths, strict=True):
                book.path = old
            self._link_base = old_base

        return undo

    def _link_path(self, key: str, book) -> str:
        return self._link_access.get(key) or external.resolve(book.path, self._link_base)

    def _needs_consent(self, path: str) -> bool:
        """Whether path is on a server not yet agreed to. The workbook's own server is ok."""
        server = external.network_server(path)
        return (
            server is not None
            and server not in self._link_servers
            and server != external.network_server(self._link_base or "")
        )

    def _set_links_title(self) -> None:
        links = external.links(self.workbook)
        names = [links[key].name for key in sorted(self._changed_links) if key in links]
        if len(names) == 1:
            title = _("“{name}” was changed – its values are shown as last read").format(
                name=names[0]
            )
        elif names:
            title = ngettext(
                "{count} linked workbook was changed – its values are shown as last read",
                "{count} linked workbooks were changed – their values are shown as last read",
                len(names),
            ).format(count=len(names))
        else:
            title = _("Values from other workbooks are shown as last read")
        self.links_changed_banner.set_title(GLib.markup_escape_text(title))

    def _watch_links(self) -> None:
        """Sync monitors with the links. A new one takes the current etag as read. Files
        needing consent aren't watched: a crafted workbook could contact any server."""
        wanted = {}
        if not self._closed:
            own = self.local_path
            own = {os.path.normpath(own), os.path.normpath(host_path(own))} if own else set()
            for key, book in external.links(self.workbook).items():
                path = self._link_path(key, book)
                # own saves are not external
                if os.path.normpath(path) not in own and not self._needs_consent(path):
                    wanted[key] = path
        dropped_changed = False
        for key, (path, monitor) in list(self._link_monitors.items()):
            if wanted.get(key) != path:
                monitor.cancel()
                del self._link_monitors[key]
                if key in self._changed_links:
                    self._changed_links.discard(key)
                    dropped_changed = True
        watched = set(wanted.values())
        for path in list(self._link_etags):
            if path not in watched:
                del self._link_etags[path]
        for key, path in wanted.items():
            if key in self._link_monitors:
                continue
            file = Gio.File.new_for_path(path)
            try:
                monitor = file.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
                if path not in self._link_etags:
                    self._link_etags[path] = _etag(path)
            except GLib.Error, OSError:  # unsupported location, unreadable
                continue
            connect_weak(monitor, "changed", self._on_link_event)
            self._link_monitors[key] = (path, monitor)
        if dropped_changed:
            self._set_links_title()

    def _unwatch_links(self) -> None:
        self._pending_link_check.remove()
        for _path, monitor in self._link_monitors.values():
            monitor.cancel()
        self._link_monitors = {}

    def _on_link_event(self, _monitor, _file, _other, _event) -> None:
        self._pending_link_check.add_timeout(DEBOUNCE_MS, self._check_links)

    def _check_links(self) -> None:
        """Banner naming linked files changed since read."""
        self._pending_link_check.remove()
        changed = set()
        for key, (path, _monitor) in self._link_monitors.items():
            try:
                if _etag(path) != self._link_etags.get(path):
                    changed.add(key)
            except OSError:
                if key in self._changed_links:
                    changed.add(key)
        if changed == self._changed_links:
            return
        self._changed_links = changed
        self._set_links_title()
        if changed:
            self.links_changed_banner.set_revealed(True)

    def update_links(self) -> None:
        """Re-read linked workbooks; ask before contacting servers and to locate unreadable
        ones."""
        links = external.links(self.workbook)
        tries = {key: self._link_path(key, book) for key, book in links.items()}
        remote = {key: path for key, path in tries.items() if self._needs_consent(path)}
        if not remote:
            self._read_links(tries, {}, ask=True)
            return
        workbook = self.workbook  # the answer belongs to it, not to one shown later

        def connect():
            if workbook is self.workbook:
                self._link_servers.update(external.network_server(p) for p in remote.values())
                self._read_links(tries, {}, ask=True)

        def skip():
            local = {key: path for key, path in tries.items() if key not in remote}
            if local and workbook is self.workbook:
                self._read_links(local, {}, ask=True)

        dialog = NetworkLinksDialog([(links[key].name, path) for key, path in remote.items()])
        present_alert(dialog, self, {"connect": connect, "skip": skip})

    def _read_links(self, tries: dict[str, str], chosen: dict[str, str], ask: bool) -> None:
        """Read tries {key: path} in a thread, then apply; chosen: user-picked paths,
        stored as new link paths."""
        workbook = self.workbook  # results belong to it, not to one shown later

        def work():
            results, etags = {}, {}
            for key, path in tries.items():
                try:
                    etags[key] = _etag(path)  # catches catches changes during reading
                    results[key] = read_workbook(path)
                except Exception as e:  # missing, no permission, damaged: report, keep old values
                    results[key] = e
            GLib.idle_add(self._apply_read_links, workbook, tries, chosen, results, etags, ask)

        threading.Thread(target=work, name="exqui-links", daemon=True).start()

    def _apply_read_links(self, workbook, tries, chosen, results, etags, ask: bool):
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
                server = external.network_server(chosen[key])
                if server is not None:
                    self._link_servers.add(server)
            updated[key] = external.refreshed(book, result, ranges.get(key, {}), path)
            self._link_etags[tries[key]] = etags[key]
            self._changed_links.discard(key)
            read += 1
        if read:
            self.document.execute(SetExternal(updated))
            self._watch_links()  # picked paths
            self._set_links_title()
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
            skipped = any(self._needs_consent(self._link_path(k, b)) for k, b in links.items())
            self.links_changed_banner.set_revealed(skipped)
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
