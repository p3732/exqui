# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""One order of changes for all copies of a document.

Every change gets a key (Lamport clock, author); each copy applies all changes
by key. A change arriving with a key below already applied ones is applied
after undoing those, which are then applied again ("rebase"). A change that no
longer applies (its sheet was removed, …) is skipped on every copy alike.

Each author's changes must arrive in order. Once every peer's changes up to
Lamport time T arrived, none sorting before T can come: log entries up to T are
final and dropped.

Message: {"author": str, "lamport": int, "command": codec data}; without
"command": the author's next changes sort after "lamport" (`announce_clock`);
with "peer_added": str instead, so do that peer's (`add_peer`).
"""

import bisect
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..editing.commands import Command, Transaction
from ..editing.document import Document
from ..model.sheet import Sheet
from . import codec


@dataclass(slots=True)
class _Change:
    key: tuple[int, str]
    data: dict
    inverse: Command | None = None  # None: not applied here
    undo_id: int | None = None  # own changes: undo history entry


class Session:
    """Sends the document's changes via `send` and applies received ones.

    `peers`: authors to hear from before dropping log entries; None keeps the
    whole log."""

    def __init__(
        self,
        doc: Document,
        author: str,
        send: Callable[[dict], None],
        peers: Iterable[str] | None = None,
    ):
        self.doc, self.author, self._send = doc, author, send
        self.peers = None if peers is None else set(peers) - {author}
        self.clock = 0
        self.latest_per_author: dict[str, int] = {}  # Lamport times
        self.final_until = 0  # Lamport time
        self._log: list[_Change] = []  # by key, after `final_until`
        self._keys: set[tuple[int, str]] = set()  # in the log
        self._sheets: weakref.WeakValueDictionary[str, Sheet] = weakref.WeakValueDictionary()
        self._handler = doc.connect("applied", self._applied)

    def close(self) -> None:
        self.doc.disconnect(self._handler)

    def _applied(self, doc: Document, command: Command) -> None:
        self.clock += 1
        undo_id, inverse = doc.history.latest()
        change = _Change((self.clock, self.author), codec.encode(command), inverse, undo_id)
        # as on other copies: an undo touching a sheet removed by others is skipped
        self._undo(change)
        self._apply(change)
        doc.flush()
        self._log.append(change)
        self._keys.add(change.key)
        self.latest_per_author[self.author] = self.clock
        self._send({"author": self.author, "lamport": self.clock, "command": change.data})
        self._drop_final()

    def announce_clock(self) -> None:
        """Lets peers drop log entries while the author is silent; sent only if
        others' changes advanced the clock. Must not overtake own changes."""
        if self.clock > self.latest_per_author.get(self.author, 0):
            self.latest_per_author[self.author] = self.clock
            self._send({"author": self.author, "lamport": self.clock})

    def add_peer(self, peer: str) -> None:
        """Every copy waits for `peer`'s changes after the clock before
        finalizing; `peer` must start from a state including this message."""
        self._add_peer(peer, self.clock)
        self.latest_per_author[self.author] = self.clock
        self._send({"author": self.author, "lamport": self.clock, "peer_added": peer})
        self._drop_final()

    def receive(self, message: dict) -> None:
        """Apply a change from any copy; repeated ones are ignored."""
        try:
            msg_clock, msg_author = int(message["lamport"]), str(message["author"])
            data = message.get("command")
            added = message.get("peer_added")
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            raise codec.WireError(f"damaged message: {e}") from e
        key = (msg_clock, msg_author)
        latest = self.latest_per_author.get(msg_author, 0)
        if data is None:
            if added is not None:
                self._add_peer(str(added), msg_clock)
            if msg_clock > latest:
                self.latest_per_author[msg_author] = msg_clock
                self.clock = max(self.clock, msg_clock)
            self._drop_final()
            return
        if msg_clock <= latest:
            if key in self._keys or msg_clock <= self.final_until:
                return  # repeated
            raise codec.WireError(f"change {key} arrived after a later one of its author")
        if msg_clock <= self.final_until:
            raise codec.WireError(f"change {key} is older than the final ones")
        self._keys.add(key)
        self.latest_per_author[msg_author] = msg_clock
        self.clock = max(self.clock, msg_clock)
        index = bisect.bisect(self._log, key, key=lambda c: c.key)
        later = self._log[index:]
        for change in reversed(later):
            self._undo(change)
        change = _Change(key, data)
        self._log.insert(index, change)
        for c in (change, *later):
            self._apply(c)
        self.doc.flush()
        self._drop_final()

    def _add_peer(self, peer: str, lamport: int) -> None:
        if self.peers is None or peer == self.author:
            return
        lamport = max(lamport, self.latest_per_author.get(peer, 0))
        if peer not in self.peers and lamport < self.final_until:
            raise codec.WireError(f"peer {peer!r} added at {lamport}, before the final changes")
        self.peers.add(peer)
        self.latest_per_author[peer] = lamport

    def _drop_final(self) -> None:
        if self.peers is None:
            return
        # own next change sorts after the clock, peers' after their latest
        latest = self.latest_per_author
        final_until = min((latest.get(p, 0) for p in self.peers), default=self.clock)
        assert final_until >= self.final_until, "final changes became open again"
        self.final_until = final_until
        index = bisect.bisect(self._log, self.final_until, key=lambda c: c.key[0])
        for change in self._log[:index]:
            self._keys.discard(change.key)
        del self._log[:index]

    def _undo(self, change: _Change) -> None:
        if change.inverse is not None:
            self._remember_sheets()
            change.inverse.apply(self.doc)

    def _apply(self, change: _Change) -> None:
        self._remember_sheets()
        try:
            command = codec.decode(change.data, self.doc.workbook, self._sheets)
            change.inverse = command.apply(self.doc)
        except ValueError, LookupError:
            change.inverse = None
        if change.undo_id is not None:
            self.doc.history.replace(change.undo_id, change.inverse or Transaction([]))

    def _remember_sheets(self) -> None:
        for sheet in self.doc.workbook.sheets:
            self._sheets[sheet.id] = sheet
