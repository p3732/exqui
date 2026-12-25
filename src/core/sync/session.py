# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""One order of changes for all copies of a document.

Every change gets a key (Lamport clock, author); each copy applies all changes
by key. A change arriving with a key below already applied ones is applied
after undoing those, which are then applied again ("rebase"). A change that no
longer applies (its sheet was removed, …) is skipped on every copy alike.

Each author's messages must arrive in order. Once every peer's changes up to
Lamport time T arrived, none sorting before T can come: log entries up to T are
final and dropped.

If a peer cannot be reached, it is removed via a network split. Both sides of
such a split, if existing, continue as separate sessions.

Peers compare a hash of their final entries to notice diverging, e.g. by bugs.
"""

import bisect
import hashlib
import json
import logging
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from gi.repository import GLib

from ..editing.commands import Command, Transaction
from ..editing.document import Document
from ..model.sheet import Sheet
from ..util.mainloop import SourceId
from . import codec
from .message import Checkpoint, Message, MessageCommand, NetworkSplit

HOLD_BACK = 3.0  # seconds a non-author waits for the session author's split
KEPT_DIGESTS = 256  # final Lamport times whose hash peers' checkpoints can be compared to

_log = logging.getLogger(__name__)


def _now() -> float:
    return GLib.get_monotonic_time() / 1e6


@dataclass(slots=True)
class _Change:
    key: tuple[int, str]
    data: dict
    inverse: Command | None = None  # None: not applied here
    undo_id: int | None = None  # own changes: undo history entry


@dataclass(frozen=True, slots=True)
class Peer:
    author: str
    joined: int  # Lamport time; 0 only for the session author


@dataclass(slots=True)
class _Split:
    announced: dict[str, int] = field(default_factory=dict)  # sender → dropped's latest there
    held_from: int | None = None  # own split announced: the dropped's later messages wait
    held: list[Message] = field(default_factory=list)
    cut: int | None = None  # dropped peer's messages up to this count, later ones not


class Session:
    """Sends the document's changes via `send` and applies received ones."""

    def __init__(
        self,
        doc: Document,
        author: str,
        send: Callable[[Message], None],
        peers: Iterable[Peer] | None = None,
        joined: int = 0,
        timeout: float = 30.0,
    ):
        """`peers`: to hear from before dropping log entries; None keeps the whole
        log. `joined`: own join time. `timeout`: seconds without a message from a
        peer before splitting from it."""

        self.doc, self.author, self._send = doc, author, send
        self.joined, self.timeout = joined, timeout
        self.peers: dict[str, Peer] | None = (
            None if peers is None else {p.author: p for p in peers if p.author != author}
        )
        self.clock = 0
        self.latest_per_author: dict[str, int] = {}  # Lamport times
        self.final_until = 0  # Lamport time
        self._left: set[str] = set()
        self._splits: dict[str, _Split] = {}  # pending, by removed peer
        self._removed: dict[str, int] = {}  # peer → cut
        self._undecided: dict[tuple[str, str], float] = {}  # (dropped, sender) → deadline
        self._checking = False
        self._unverified: dict[str, list[Message]] = {}  # by sender, see `_verifiable`
        self._waiting_since: dict[str, float] = {}  # by sender of unverified messages
        self._releasing = False
        self._digests: list[tuple[int, bytes]] = [(0, b"")]  # hash of final entries up to time
        self._checkpoints: dict[str, Checkpoint] = {}  # by peer, until `final_until` reaches it
        self.diverged: set[str] = set()  # peers whose final entries differ
        self._heard = dict.fromkeys(self.peers or (), _now())
        self._timer = SourceId()
        if self.peers is not None:
            self._timer.add_repeated_timeout(1000, self.tick)
        self._log: list[_Change] = []  # by key, after `final_until`
        self._keys: set[tuple[int, str]] = set()  # in the log
        self._sheets: weakref.WeakValueDictionary[str, Sheet] = weakref.WeakValueDictionary()
        self._handler = doc.connect("applied", self._applied)

    def close(self) -> None:
        self._timer.remove()
        self.doc.disconnect(self._handler)

    @property
    def session_author(self) -> str | None:
        if self.joined == 0:
            return self.author
        return next((p.author for p in (self.peers or {}).values() if p.joined == 0), None)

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
        self._send(Message(self.author, self.clock, MessageCommand.CHANGE, change.data))
        self._drop_final()

    def announce_clock(self) -> None:
        """Lets peers drop log entries while the author is silent; sent only if
        others' changes advanced the clock. Must not overtake own changes."""
        if self.clock > self.latest_per_author.get(self.author, 0):
            self.latest_per_author[self.author] = self.clock
            value = Checkpoint(self.final_until, self._digests[-1][1].hex())
            self._send(Message(self.author, self.clock, MessageCommand.CLOCK, value))

    def leave(self) -> None:
        """Lets peers stop waiting for this copy; sends nothing afterwards."""
        self.latest_per_author[self.author] = self.clock
        self._send(Message(self.author, self.clock, MessageCommand.PEER_LEFT))
        self.close()

    def split(self, peer: str) -> None:
        """Remove `peer` from the session this client participates in."""
        if self.peers is None or peer not in self.peers:
            raise ValueError(f"{peer!r} is not a peer")
        self._announce_split(peer)
        self._drop_final()

    def heard_from(self, author: str) -> None:
        """Liveness from outside the messages (e.g. an ephemeral heartbeat)."""
        self._heard[author] = _now()

    def tick(self) -> None:
        """Split from peers silent or with messages unverified for `timeout`;
        resolve held back splits. Runs every second."""
        now = _now()
        for peer in list(self.peers or ()):
            silent = now - self._heard.get(peer, now)
            waiting = now - self._waiting_since.get(peer, now)
            if peer not in self._splits and max(silent, waiting) >= self.timeout:
                self._announce_split(peer)
        for (dropped, sender), deadline in list(self._undecided.items()):
            if now >= deadline:
                del self._undecided[(dropped, sender)]
                self._split_by_participation(dropped, sender)
        self._drop_final()

    def add_peer(self, peer: str) -> None:
        """Every copy waits for `peer`'s changes after the clock before
        finalizing; `peer` must start from a state including this message."""
        if peer in (self.author, *(self.peers or ()), *self._left, *self._removed):
            raise ValueError(f"{peer!r} is or was a peer")
        self.clock += 1
        self._add_peer(peer, self.clock)
        self.latest_per_author[self.author] = self.clock
        self._send(Message(self.author, self.clock, MessageCommand.PEER_ADDED, peer))
        self._drop_final()

    def receive(self, message: Message) -> None:
        """Handle a message from any copy; repeated ones are ignored."""
        self._receive(message)
        self._release_unverified()

    def _receive(self, message: Message) -> None:
        msg_clock, msg_author = message.lamport, message.author
        key = (msg_clock, msg_author)
        latest = self.latest_per_author.get(msg_author, 0)
        if msg_author in self._removed and msg_clock > self._removed[msg_author]:
            return  # after the cut
        self._heard[msg_author] = _now()
        split = self._splits.get(msg_author)
        if (
            split
            and split.held_from is not None
            and msg_clock > max(split.held_from, split.cut or 0)
        ):
            split.held.append(message)
            return
        if msg_clock > latest and (msg_author in self._unverified or not self._verifiable(message)):
            if msg_author not in self._unverified:
                self._waiting_since[msg_author] = _now()
            self._unverified.setdefault(msg_author, []).append(message)
            return
        if msg_author in self._left and msg_clock > latest:
            raise codec.WireError(f"message {key} after its author left")
        if message.command != MessageCommand.CHANGE:
            if message.command == MessageCommand.PEER_ADDED:
                self._add_peer(message.value, msg_clock)
            elif message.command == MessageCommand.PEER_LEFT:
                self._left.add(msg_author)
                if self.peers is not None:
                    self.peers.pop(msg_author, None)
            elif message.command == MessageCommand.NETWORK_SPLIT:
                self._receive_split(msg_author, message.value)
            elif message.command == MessageCommand.CLOCK and msg_clock > latest:
                self._checkpoints[msg_author] = message.value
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
        change = _Change(key, message.value)
        self._log.insert(index, change)
        for c in (change, *later):
            self._apply(c)
        self.doc.flush()
        self._drop_final()

    def _verifiable(self, message: Message) -> bool:
        """A split counts once the dropped peer's messages arrive. The peer that
        has the split also has the messages, so a cut never waits for messages
        only gone peers have."""
        if message.command != MessageCommand.NETWORK_SPLIT or self.peers is None:
            return True
        dropped = message.value.dropped
        if dropped == self.author or dropped in self._removed:
            return True
        split = self._splits.get(dropped)
        received = [
            self.latest_per_author.get(dropped, 0),
            *(m.lamport for m in (split.held if split else ())),
            *(m.lamport for m in self._unverified.get(dropped, ())),
        ]
        return max(received) >= message.value.latest

    def _release_unverified(self) -> None:
        if self._releasing:
            return
        self._releasing = True
        try:
            released = True
            while released:
                released = False
                for author, waiting in list(self._unverified.items()):
                    if self._verifiable(waiting[0]):
                        del self._unverified[author], self._waiting_since[author]
                        for message in waiting:  # unverifiable ones queue up again
                            self._receive(message)
                        released = True
        finally:
            self._releasing = False

    def _receive_split(self, sender: str, value: NetworkSplit) -> None:
        if self.peers is None or value.dropped in self._removed:
            return
        self._splits.setdefault(value.dropped, _Split()).announced[sender] = value.latest
        dropped = value.dropped
        silent = _now() - self._heard.get(dropped, 0.0) >= self.timeout / 2
        if dropped == self.author:
            self._announce_split(sender)
        elif self._splits[dropped].held_from is not None:
            pass  # already announced
        elif sender == self.session_author or silent:
            self._announce_split(dropped)  # confirms
        elif self.author == self.session_author:
            self._split_by_participation(dropped, sender)
        else:
            self._undecided.setdefault((dropped, sender), _now() + HOLD_BACK)
        self._check_splits()

    def _split_by_participation(self, a: str, b: str) -> None:
        split_here = {p for p, s in self._splits.items() if s.held_from is not None}
        if a in split_here or b in split_here or self._removed.keys() & {a, b}:
            return

        def participation(author: str) -> tuple[float, str]:
            # shorter: joined later; equal: higher author id
            peer = (self.peers or {}).get(author)
            return (peer.joined if peer else float("inf"), author)

        self._announce_split(max((a, b), key=participation))

    def _announce_split(self, dropped: str) -> None:
        split = self._splits.setdefault(dropped, _Split())
        if dropped == self.author or split.held_from is not None or dropped in self._removed:
            return
        latest = self.latest_per_author.get(dropped, 0)
        split.held_from = split.announced[self.author] = latest
        self.latest_per_author[self.author] = self.clock
        value = NetworkSplit(dropped, latest)
        self._send(Message(self.author, self.clock, MessageCommand.NETWORK_SPLIT, value))
        self._check_splits()

    def _check_splits(self) -> None:
        if self._checking:
            return  # replaying held messages: the running check continues
        self._checking = True
        try:
            while self._advance_cuts() or self._finalize_splits():
                pass
        finally:
            self._checking = False

    def _own_splits(self) -> dict[str, _Split]:
        return {p: s for p, s in self._splits.items() if s.held_from is not None}

    def _advance_cuts(self) -> bool:
        """Use latest cut of all connected peers and apply held messages up to it."""
        own = self._own_splits()
        reachable = {self.author, *(self.peers or ())} - own.keys() - self._left
        replayed = False
        for split in own.values():
            if not reachable <= split.announced.keys():
                continue
            split.cut = max(split.cut or 0, *split.announced.values())
            ready = [m for m in split.held if m.lamport <= split.cut]
            split.held = [m for m in split.held if m.lamport > split.cut]
            for message in ready:
                self.receive(message)
                replayed = True
        return replayed

    def _finalize_splits(self) -> bool:
        """Once all split messages from connected peers and all messages of the
        dropped peer arrived, finalize the split."""
        own = self._own_splits()
        final = {
            p
            for p, s in own.items()
            if s.cut is not None and (self.latest_per_author.get(p, 0) >= s.cut or p in self._left)
        }
        while waiting := {p for p in final if own.keys() - own[p].announced.keys() - {p} - final}:
            final -= waiting
        for peer in final:
            del self._splits[peer]
            self._removed[peer] = own[peer].cut
            self._undecided = {k: d for k, d in self._undecided.items() if peer not in k}
            self._unverified.pop(peer, None)  # after the cut
            self._waiting_since.pop(peer, None)
            if self.peers is not None:
                self.peers.pop(peer, None)
        return bool(final)

    def _add_peer(self, peer: str, lamport: int) -> None:
        if self.peers is None or peer in (self.author, *self.peers, *self._left, *self._removed):
            return
        self._heard[peer] = _now()
        latest = max(lamport, self.latest_per_author.get(peer, 0))
        if latest < self.final_until:
            raise codec.WireError(f"peer {peer!r} added at {latest}, before the final changes")
        self.peers[peer] = Peer(peer, lamport)
        self.latest_per_author[peer] = latest

    def _drop_final(self) -> None:
        if self.peers is None:
            return
        if self._splits:
            self._check_splits()
        # own next change sorts after the clock, peers' after their latest
        latest = self.latest_per_author
        final_until = min((latest.get(p, 0) for p in self.peers), default=self.clock)
        assert final_until >= self.final_until, "final changes became open again"
        self.final_until = final_until
        index = bisect.bisect(self._log, self.final_until, key=lambda c: c.key[0])
        for change in self._log[:index]:
            self._keys.discard(change.key)
            self._add_digest(change)
        del self._log[:index]
        self._compare_checkpoints()

    def _add_digest(self, change: _Change) -> None:
        lamport, digest = self._digests[-1]
        entry = json.dumps([*change.key, change.inverse is not None]).encode()
        digest = hashlib.blake2b(digest + entry, digest_size=8).digest()
        if lamport == change.key[0]:
            self._digests[-1] = (lamport, digest)
        else:
            self._digests.append((change.key[0], digest))
            del self._digests[:-KEPT_DIGESTS]

    def _digest_at(self, lamport: int) -> bytes | None:
        """Hash of the final entries up to `lamport`; None: no longer kept."""
        index = bisect.bisect(self._digests, lamport, key=lambda d: d[0])
        return self._digests[index - 1][1] if index else None

    def _compare_checkpoints(self) -> None:
        for peer, checkpoint in list(self._checkpoints.items()):
            if checkpoint.final_until > self.final_until:
                continue
            del self._checkpoints[peer]
            digest = self._digest_at(checkpoint.final_until)
            if digest is not None and digest.hex() != checkpoint.digest:
                _log.warning("copy of %r differs up to %d", peer, checkpoint.final_until)
                self.diverged.add(peer)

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
