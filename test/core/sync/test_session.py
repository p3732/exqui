# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Copies applying each other's changes in any delivery order end up equal."""

import json
import random

import pytest
from exqui.core.base.address import Axis, Range
from exqui.core.editing import book_ops, sheet_ops
from exqui.core.editing.commands import AddSheet, RenameSheet, SetCells
from exqui.core.editing.document import Document
from exqui.core.model.sheet import Sheet
from exqui.core.sync import codec
from exqui.core.sync.message import Message, MessageCommand
from exqui.core.sync.session import Peer as SessionPeer
from exqui.core.sync.session import Session
from helpers import make, raw

R = Range.parse


class Peer:
    def __init__(self, doc: Document, author: str, authors: list[str] | None):
        self.doc = doc
        self.outbox: list[Message] = []
        send = lambda m: self.outbox.append(Message.from_dict(json.loads(json.dumps(m.to_dict()))))
        self.session = Session(doc, author, send, authors)

    def receive(self, messages) -> None:
        for message in messages:
            self.session.receive(message)

    def sheet(self, i: int = 0) -> Sheet:
        return self.doc.workbook.sheets[i]


def peers(n: int, cells: dict | None = None, trim: bool = True) -> list[Peer]:
    doc, _sheet = make(cells or {"A1": "1", "A2": "2", "B1": "=A1+A2"})
    data = json.loads(json.dumps(codec.encode_workbook(doc.workbook)))
    authors = [chr(ord("a") + i) for i in range(n)]
    return [
        Peer(Document(codec.decode_workbook(data)), a, authors if trim else None) for a in authors
    ]


def state(peer: Peer):
    values = {
        (s.id, pos): str(c.value) for s in peer.doc.workbook.sheets for pos, c in s.cells.items()
    }
    return codec.encode_workbook(peer.doc.workbook), values


def exchange(*all_peers: Peer) -> None:
    sent = [m for p in all_peers for m in p.outbox]
    for p in all_peers:
        p.outbox.clear()
    for p in all_peers:
        p.receive(sent)


def test_concurrent_edits_of_one_cell_end_in_key_order():
    a, b = peers(2)
    a.doc.execute(SetCells(a.sheet(), {(0, 0): ("from a",)}))
    b.doc.execute(SetCells(b.sheet(), {(0, 0): ("from b",)}))
    exchange(a, b)
    assert raw(a.sheet(), "A1") == raw(b.sheet(), "A1") == "from b"  # (1, "b") last
    assert state(a) == state(b)


def test_own_and_repeated_messages_are_ignored():
    a, b = peers(2)
    a.doc.execute(SetCells(a.sheet(), {(0, 0): ("x",)}))
    sent = list(a.outbox)
    a.receive(sent)
    b.receive(sent + sent)
    b.doc.execute(SetCells(b.sheet(), {(0, 0): ("y",)}))
    b.receive(sent)  # late repeat: no rebase over "y"
    assert raw(b.sheet(), "A1") == "y"


def test_undo_after_rebase_undoes_only_own_change():
    a, b = peers(2)
    a.doc.execute(SetCells(a.sheet(), {(4, 0): ("a",)}))
    b.doc.execute(sheet_ops.insert_lines(b.sheet(), Axis.ROW, R("A1"), False))
    b.doc.execute(SetCells(b.sheet(), {(0, 2): ("b",)}))
    exchange(a, b)  # b's changes are undone and redone around a's
    assert state(a) == state(b)
    b.doc.undo()
    b.doc.undo()
    exchange(a, b)
    assert raw(b.sheet(), "A5") == "a" and raw(b.sheet(), "C1") == ""
    assert state(a) == state(b)
    b.doc.redo()
    exchange(a, b)
    assert raw(b.sheet(), "A6") == "a"
    assert state(a) == state(b)


def test_change_on_concurrently_removed_sheet_is_skipped_everywhere():
    a, b = peers(2)
    a.doc.execute(AddSheet(Sheet("Two"), 1))
    exchange(a, b)
    b.doc.execute(SetCells(b.sheet(1), {(0, 0): ("lost",)}))
    a.doc.execute(book_ops.delete_sheet(a.doc.workbook, a.sheet(1)))
    exchange(a, b)  # (2, "a") removes before (2, "b") edits
    assert len(b.doc.workbook.sheets) == 1
    assert state(a) == state(b)
    assert b.doc.undo()  # the skipped edit's entry: nothing to undo
    assert state(a) == state(b)


def test_sheet_added_again_by_rebase_is_the_same_object():
    a, b = peers(2)
    added = Sheet("B's")
    b.doc.execute(AddSheet(added, 1))
    b.doc.execute(SetCells(added, {(0, 0): ("b",)}))
    a.doc.execute(SetCells(a.sheet(), {(0, 0): ("a",)}))
    a.doc.execute(SetCells(a.sheet(), {(1, 0): ("a",)}))
    exchange(a, b)
    assert b.sheet(1) is added
    assert state(a) == state(b)


@pytest.mark.parametrize(
    "data",
    [
        {"author": "x"},
        {"author": "x", "lamport": 1, "command": "unknown"},
        {"author": 1, "lamport": 1, "command": "clock"},
        {"author": "x", "lamport": "1", "command": "clock"},
        {"author": "x", "lamport": -1, "command": "clock"},
        {"author": "x", "lamport": 1, "command": "change"},
        {"author": "x", "lamport": 1, "command": "clock", "value": {}},
        {"author": "x", "lamport": 1, "command": "peer_added", "value": 1},
        ["x", 1],
    ],
)
def test_damaged_message(data):
    with pytest.raises(codec.WireError):
        Message.from_dict(data)


def edit(peer: Peer, text: str, row: int = 0) -> list[Message]:
    peer.doc.execute(SetCells(peer.sheet(), {(row, 0): (text,)}))
    sent = list(peer.outbox)
    peer.outbox.clear()
    return sent


def test_log_keeps_changes_until_every_peer_was_heard():
    a, b, c = peers(3)
    a.receive(edit(b, "b", 0) + edit(c, "c", 1))
    edit(a, "a", 2)
    assert a.session.final_until == 1 and len(a.session._log) == 1  # (2, "a") still open
    late = edit(b, "b late", 3)
    a.receive(late)
    assert a.session.final_until == 1  # c silent since 1
    a.receive(edit(c, "c", 4))  # heard everyone up to 2
    assert a.session.final_until == 2 and not a.session._log
    a.receive(late)  # repeated final change
    assert raw(a.sheet(), "A4") == "b late"


def test_without_peers_the_log_is_kept():
    a, b = peers(2, trim=False)
    a.receive(edit(b, "b"))
    edit(a, "a")
    assert len(a.session._log) == 2


def test_alone_every_change_is_final():
    (a,) = peers(1)
    edit(a, "a")
    assert a.session.final_until == 1 and not a.session._log


def test_change_arriving_out_of_its_author_order():
    a, b = peers(2, trim=False)
    first, second = edit(b, "1"), edit(b, "2")
    a.receive(second)
    with pytest.raises(codec.WireError):
        a.receive(first)


def test_change_older_than_final_ones():
    (a,) = peers(1)
    edit(a, "a")
    edit(a, "a")
    with pytest.raises(codec.WireError):  # unknown author, before final ones
        a.receive([Message("x", 1, MessageCommand.CHANGE, {})])


def test_announced_clock_lets_peers_drop_changes():
    a, b, c = peers(3)
    change = edit(b, "b")
    a.receive(change)
    c.receive(change)
    assert a.session.final_until == 0 and len(a.session._log) == 1  # c silent
    c.session.announce_clock()
    a.receive(c.outbox)
    assert a.session.final_until == 1 and not a.session._log
    a.receive(c.outbox)  # repeated
    a.receive(edit(c, "c", 1))
    assert raw(a.sheet(), "A2") == "c"


def test_final_until_never_decreases():
    a, b, _c = peers(3)
    a.receive(edit(b, "b"))
    assert a.session.final_until == 0  # c silent
    del a.session.peers["c"]
    a.receive(edit(b, "b", 1))
    assert a.session.final_until == 2
    a.session.peers["c"] = SessionPeer("c", 0)  # without a time: would reopen final changes
    with pytest.raises(AssertionError):
        a.receive(edit(b, "b", 2))


def test_added_peer_holds_back_final_changes():
    a, b, c = peers(3)
    del a.session.peers["c"]
    del b.session.peers["c"]
    change = edit(a, "a")
    b.receive(change)
    c.receive(change)  # catching up, in place of a snapshot
    b.session.add_peer("c")
    added = list(b.outbox)
    assert added == [Message("b", 1, MessageCommand.PEER_ADDED, "c")]
    a.receive(added)
    a.receive(added)  # repeated
    assert a.session.peers == {"b": SessionPeer("b", 0), "c": SessionPeer("c", 1)}
    assert a.session.final_until == 1
    a.receive(edit(c, "c", 1))
    edit(a, "a", 2)
    assert len(a.session._log) == 2  # c's and own: b silent since 1
    assert raw(a.sheet(), "A2") == "c"


def test_peer_added_twice():
    a, b, c = peers(3)
    with pytest.raises(ValueError):
        b.session.add_peer("c")
    with pytest.raises(ValueError):
        b.session.add_peer("b")
    a.receive(edit(b, "b") + edit(b, "b", 1))
    a.receive([Message("b", 2, MessageCommand.PEER_ADDED, "c")])
    assert a.session.latest_per_author.get("c", 0) == 0  # still waiting for c's changes
    a.receive(edit(c, "c", 2))
    assert raw(a.sheet(), "A3") == "c"


def test_peer_left():
    a, b, c = peers(3)
    a.receive(edit(b, "b"))
    assert a.session.final_until == 0  # c silent
    c.session.leave()
    left = list(c.outbox)
    c.outbox.clear()
    assert left == [Message("c", 0, MessageCommand.PEER_LEFT)]
    a.receive(left)
    a.receive(left)  # repeated
    assert a.session.peers.keys() == {"b"} and a.session.final_until == 1
    assert not a.session._log
    a.receive([Message("b", 1, MessageCommand.PEER_ADDED, "c")])  # overtaken by the leave
    assert a.session.peers.keys() == {"b"}
    with pytest.raises(ValueError):
        a.session.add_peer("c")
    assert edit(c, "c") == []  # left: sends nothing
    with pytest.raises(codec.WireError):
        a.receive([Message("c", 1, MessageCommand.CLOCK)])


def test_peer_added_before_final_changes():
    (a,) = peers(1)
    edit(a, "a")
    edit(a, "a")
    with pytest.raises(codec.WireError):
        a.receive([Message("x", 1, MessageCommand.PEER_ADDED, "z")])
    assert a.session.peers == {}


def test_announce_only_news():
    a, b = peers(2)
    a.session.announce_clock()
    edit(a, "a")
    a.session.announce_clock()
    assert not a.outbox
    a.receive(edit(b, "b", 1) + edit(b, "b", 2))
    a.session.announce_clock()
    a.session.announce_clock()
    assert a.outbox == [Message("a", 2, MessageCommand.CLOCK)]


def _random_step(rng: random.Random, peer: Peer, n: int):
    """A command for the peer's current state, or "undo"/"redo"."""
    wb = peer.doc.workbook
    sheet = rng.choice(wb.sheets)
    author = peer.session.author
    kind = rng.choice(
        ["cell", "cell", "cell", "formula", "insert", "delete", "note", "add", "rename",
         "remove", "undo", "redo"]
    )  # fmt: skip
    r, c = rng.randrange(6), rng.randrange(4)
    if kind == "cell":
        return SetCells(sheet, {(r, c): (f"{author}{n}",)})
    if kind == "formula":
        return SetCells(sheet, {(r, c): (f"=A1+{n}",)})
    if kind == "insert":
        return sheet_ops.insert_lines(sheet, rng.choice([Axis.ROW, Axis.COL]), R("B2"), False)
    if kind == "delete":
        return sheet_ops.delete_lines(sheet, Axis.ROW, R("A3"))
    if kind == "note":
        return sheet_ops.set_note(sheet, r, c, f"{author}{n}")
    if kind == "add":
        return AddSheet(Sheet(f"{author}{n}"), rng.randrange(len(wb.sheets) + 1))
    if kind == "rename":
        return RenameSheet(sheet, f"{author}{n}r")
    if kind == "remove" and len(wb.sheets) > 1:
        return book_ops.delete_sheet(wb, sheet)
    return kind if kind in ("undo", "redo") else None


@pytest.mark.parametrize("seed", range(12))
def test_random_edits_and_delivery_orders_converge(seed):
    rng = random.Random(seed)
    group = peers(3)
    # in transit per (receiver, author), keeping each author's order
    pending: dict[tuple[int, str], list[Message]] = {}
    for n in range(40):
        peer = rng.choice(group)
        step = _random_step(rng, peer, n)
        if step in ("undo", "redo"):
            try:
                getattr(peer.doc, step)()
            except ValueError, LookupError:
                pass  # no longer fits after others' changes: dropped
        elif step is not None:
            peer.doc.execute(step)
        if rng.random() < 0.3:
            peer.session.announce_clock()
        for message in peer.outbox:
            receivers = [i for i, p in enumerate(group) if p is not peer]
            if rng.random() < 0.2:
                receivers.append(rng.randrange(len(group)))  # repeated
            for i in receivers:
                pending.setdefault((i, message.author), []).append(message)
        peer.outbox.clear()
        for _ in range(rng.randrange(sum(map(len, pending.values())) + 1)):
            queue = rng.choice([k for k, q in pending.items() if q])
            group[queue[0]].session.receive(pending[queue].pop(0))
    for (i, _author), queue in pending.items():
        for message in queue:
            group[i].session.receive(message)
    for peer in group:
        peer.session.announce_clock()
    exchange(*group)
    assert not any(p.session._log for p in group)
    first = state(group[0])
    for peer in group[1:]:
        assert state(peer) == first
