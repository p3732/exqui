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
from exqui.core.sync import session as session_module
from exqui.core.sync.message import Checkpoint, Message, MessageCommand, NetworkSplit
from exqui.core.sync.session import Peer as SessionPeer
from exqui.core.sync.session import Session
from helpers import make, raw

R = Range.parse


class Clock:
    now = 100.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(session_module, "_now", lambda: fake.now)
    return fake


class Peer:
    def __init__(self, doc: Document, author: str, joined: dict[str, int] | None):
        self.doc = doc
        self.outbox: list[Message] = []
        send = lambda m: self.outbox.append(Message.from_dict(json.loads(json.dumps(m.to_dict()))))
        others = None if joined is None else [SessionPeer(a, j) for a, j in joined.items()]
        own = 0 if joined is None else joined[author]
        self.session = Session(doc, author, send, others, own)

    def receive(self, messages) -> None:
        for message in messages:
            self.session.receive(message)

    def sheet(self, i: int = 0) -> Sheet:
        return self.doc.workbook.sheets[i]


def peers(n: int, cells: dict | None = None, trim: bool = True) -> list[Peer]:
    doc, _sheet = make(cells or {"A1": "1", "A2": "2", "B1": "=A1+A2"})
    data = json.loads(json.dumps(codec.encode_workbook(doc.workbook)))
    # a: the session author; the others joined after each other
    joined = {chr(ord("a") + i): i for i in range(n)}
    return [
        Peer(Document(codec.decode_workbook(data)), a, joined if trim else None) for a in joined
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
        {"author": "x", "lamport": 1, "command": "clock", "value": {"final_until": 0, "digest": 1}},
        {"author": "x", "lamport": 1, "command": "peer_added", "value": 1},
        {"author": "x", "lamport": 1, "command": "peer_removed", "value": None},
        {"author": "x", "lamport": 1, "command": "network_split", "value": None},
        {"author": "x", "lamport": 1, "command": "network_split", "value": {"dropped": "y"}},
        {
            "author": "x",
            "lamport": 1,
            "command": "network_split",
            "value": {"dropped": "y", "latest": -1},
        },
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
    assert added == [Message("b", 2, MessageCommand.PEER_ADDED, "c")]  # own join time
    a.receive(added)
    a.receive(added)  # repeated
    assert a.session.peers == {"b": SessionPeer("b", 1), "c": SessionPeer("c", 2)}
    assert a.session.final_until == 2
    c.receive(added)  # c starts from a state including its add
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
        a.receive([Message("c", 1, MessageCommand.CLOCK, Checkpoint(0, ""))])


def splits(peer: Peer) -> list[NetworkSplit]:
    sent = list(peer.outbox)
    peer.outbox.clear()
    return [m.value for m in sent if m.command == MessageCommand.NETWORK_SPLIT]


def sent_splits(peer: Peer) -> list[Message]:
    sent = [m for m in peer.outbox if m.command == MessageCommand.NETWORK_SPLIT]
    peer.outbox.clear()
    return sent


def test_silent_peer_split_and_confirmed_at_the_highest_latest(clock):
    a, b, c = peers(3)
    late = edit(c, "c")  # only b has it
    b.receive(late)
    clock.advance(31)
    b.session.heard_from("a")
    b.session.tick()  # c silent: b splits
    b_split = sent_splits(b)
    assert [m.value for m in b_split] == [NetworkSplit("c", 1)]
    a.session.heard_from("b")
    a.session.tick()  # a heard nothing from c either
    a_split = sent_splits(a)
    assert [m.value for m in a_split] == [NetworkSplit("c", 0)]
    a.receive(b_split)  # waits for the change of c it reports
    b.receive(a_split)
    assert "c" not in b.session.peers
    assert "c" in a.session.peers
    a.receive(late)  # forwarded by log sync: cut 1
    assert "c" not in a.session.peers
    assert raw(a.sheet(), "A1") == raw(b.sheet(), "A1") == "c"
    a.receive(edit(c, "c after the cut", 1))
    assert raw(a.sheet(), "A2") == "2"
    with pytest.raises(ValueError):
        a.session.add_peer("c")


def test_messages_after_the_own_split_wait_for_the_cut():
    a, b, c = peers(3)
    first = edit(c, "c")
    a.session.split("c")  # a's latest of c: 0
    a.receive(first)  # held
    assert raw(a.sheet(), "A1") == "1"
    b.receive(first)
    b.receive(sent_splits(a))  # session author's split: b confirms with 1
    a.receive(sent_splits(b))
    assert raw(a.sheet(), "A1") == "c" and "c" not in a.session.peers


def test_split_by_the_session_author_is_confirmed():
    a, b, _c = peers(3)
    a.session.split("c")
    b.receive(sent_splits(a))  # b still hears c, but a is the session author
    assert splits(b) == [NetworkSplit("c", 0)]


def test_removed_peer_answers_with_a_split():
    _a, b, c = peers(3)
    b.session.split("c")
    c.receive(sent_splits(b))
    assert splits(c) == [NetworkSplit("b", 0)]


@pytest.mark.parametrize("splitter, other", [("b", "c"), ("c", "b")])
def test_session_author_removes_the_shorter_participant(splitter, other):
    a, b, c = peers(3)
    copies = {"b": b, "c": c}
    copies[splitter].session.split(other)
    a.receive(sent_splits(copies[splitter]))  # a still hears both
    assert splits(a) == [NetworkSplit("c", 0)]  # c joined later


def test_others_hold_back_for_three_seconds(clock):
    _a, b, _c, d = peers(4)
    b.session.split("c")
    d.receive(sent_splits(b))  # d still hears c, is not the session author
    assert splits(d) == []
    clock.advance(2)
    d.session.tick()
    assert splits(d) == []
    clock.advance(1)
    d.session.tick()
    assert splits(d) == [NetworkSplit("c", 0)]


def test_held_back_split_follows_the_session_author():
    a, b, _c, d = peers(4)
    b.session.split("c")
    split = sent_splits(b)
    d.receive(split)  # held back
    a.receive(split)  # a still hears c: drops the later joined c
    d.receive(sent_splits(a))  # the session author's decision: confirmed at once
    assert splits(d) == [NetworkSplit("c", 0)]


def test_cut_waits_for_announcements_of_peers_split_here(clock):
    a, b, c, d = peers(4)
    late = edit(d, "d")  # only c has it
    c.receive(late)
    clock.advance(31)
    for one, other in ((a, "b"), (a, "c"), (b, "a"), (c, "a"), (c, "b")):
        one.session.heard_from(other)
    b.session.tick()  # b hears neither c nor d
    b_splits = sent_splits(b)
    split_d = [m for m in b_splits if m.value.dropped == "d"]
    split_c = [m for m in b_splits if m.value.dropped == "c"]
    a.receive(split_d)
    c.receive(split_d)
    a_split, c_split = sent_splits(a), sent_splits(c)
    assert [m.value for m in c_split] == [NetworkSplit("d", 1)]
    b.receive(a_split + c_split)  # c's held: its announcement may still count
    assert "d" in b.session.peers
    a.receive(c_split + late + split_c)  # a drops c, the later joiner
    b.receive(sent_splits(a) + late)
    assert a.session.peers.keys() == {"b"} and b.session.peers.keys() == {"a"}
    assert raw(a.sheet(), "A1") == raw(b.sheet(), "A1") == "d"


def test_split_reporting_messages_only_a_gone_peer_had_is_not_counted(clock):
    a, b, c, d = peers(4)
    late = edit(d, "d")  # only c has it
    c.receive(late)
    clock.advance(31)
    a.session.heard_from("b")
    a.session.heard_from("c")
    b.session.heard_from("a")
    a.session.tick()  # a still hears c: splits d only
    b.session.tick()  # b splits c and d
    c.session.heard_from("a")
    from_a = sent_splits(a)
    c.receive(from_a)  # the session author's split: c confirms with 1, then vanishes
    b.receive(from_a)
    from_c = sent_splits(c)
    assert [m.value for m in from_c] == [NetworkSplit("d", 1)]
    a.receive(from_c)  # waits for d's change, which never comes
    b.receive(from_c)
    clock.advance(31)
    a.session.heard_from("b")
    a.session.tick()  # a splits c: its waiting split is not counted
    while a.outbox or b.outbox:
        exchange(a, b)
    assert a.session.peers.keys() == {"b"} and b.session.peers.keys() == {"a"}
    assert raw(a.sheet(), "A1") == raw(b.sheet(), "A1") == "1"
    assert not a.session._log and not b.session._log


def test_peer_whose_split_cannot_be_verified_is_split(clock):
    a, _b, _c = peers(3)
    a.receive([Message("c", 1, MessageCommand.NETWORK_SPLIT, NetworkSplit("b", 5))])
    for seconds, expected in ((20, []), (11, [NetworkSplit("c", 0)])):
        clock.advance(seconds)
        a.session.heard_from("b")
        a.session.heard_from("c")  # c is alive, but b's message 5 never comes
        a.session.tick()
        assert splits(a) == expected


def test_peers_vanishing_together_are_split_together(clock):
    a, b, _c, _d = peers(4)
    clock.advance(31)
    for one, other in ((a, b), (b, a)):
        one.session.heard_from(other.session.author)
        one.session.tick()
    exchange(a, b)
    assert a.session.peers.keys() == {"b"} and b.session.peers.keys() == {"a"}


def test_partitioned_halves_continue_separately(clock):
    a, b, c, d = peers(4)
    clock.advance(31)
    for one, other in ((a, c), (c, a), (b, d), (d, b)):
        one.session.heard_from(other.session.author)
        one.session.tick()
    exchange(a, c)
    exchange(b, d)
    assert a.session.peers.keys() == {"c"} and c.session.peers.keys() == {"a"}
    assert b.session.peers.keys() == {"d"} and d.session.peers.keys() == {"b"}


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
    assert [(m.lamport, m.command, m.value.final_until) for m in a.outbox] == [
        (2, MessageCommand.CLOCK, 2)
    ]


def test_copies_with_equal_final_entries_agree():
    group = a, b, c = peers(3)
    a.outbox += edit(a, "a") + edit(a, "a", 1)
    b.outbox += edit(b, "b")
    c.outbox += edit(c, "c", 2)
    exchange(*group)
    for p in group:
        p.session.announce_clock()
    exchange(*group)
    assert {p.session.final_until for p in group} == {2}
    assert len({p.session._digests[-1] for p in group}) == 1
    assert not any(p.session._checkpoints or p.session.diverged for p in group)


def test_differing_final_entries_are_reported():
    a, b = peers(2)
    a.receive(edit(b, "b"))
    b.session._digests[-1] = (1, b"other")  # as if b had skipped a change
    b.receive(edit(a, "a", 1))
    b.session.announce_clock()
    a.receive(b.outbox)
    assert a.session.diverged == {"b"}


def test_checkpoint_compared_once_final_here():
    a, b, c = peers(3)
    change = edit(a, "a")
    b.receive(change)
    b.receive(edit(c, "c", 1))
    b.session.announce_clock()
    assert b.outbox[-1].value.final_until == 1
    c.receive(b.outbox)  # c has not finalized 1 yet: a not heard
    assert c.session._checkpoints.keys() == {"b"}
    c.receive(change)
    assert not c.session._checkpoints and not c.session.diverged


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


@pytest.mark.parametrize("vanish", [False, True])
@pytest.mark.parametrize("seed", range(12))
def test_random_edits_and_delivery_orders_converge(seed, vanish):
    rng = random.Random(seed)
    group = peers(3)
    gone = None  # vanished copy: acts and receives no more, its sent messages still spread
    vanish_at = rng.randrange(5, 30) if vanish else None
    # in transit per (receiver, author), keeping each author's order
    pending: dict[tuple[int, str], list[Message]] = {}
    for n in range(40):
        if n == vanish_at:
            gone = group[2]
            pending = {k: q for k, q in pending.items() if k[0] != 2}
        live = [i for i, p in enumerate(group) if p is not gone]
        peer = group[rng.choice(live)]
        if gone and gone.session.author in peer.session.peers and rng.random() < 0.2:
            peer.session.split(gone.session.author)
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
            receivers = [i for i in live if group[i] is not peer]
            if rng.random() < 0.2:
                receivers.append(rng.choice(live))  # repeated
            for i in receivers:
                pending.setdefault((i, message.author), []).append(message)
        peer.outbox.clear()
        for _ in range(rng.randrange(sum(map(len, pending.values())) + 1)):
            queue = rng.choice([k for k, q in pending.items() if q])
            group[queue[0]].session.receive(pending[queue].pop(0))
    for (i, _author), queue in pending.items():
        for message in queue:
            group[i].session.receive(message)
    survivors = [p for p in group if p is not gone]
    if gone and gone.session.author in survivors[0].session.peers:
        survivors[0].session.split(gone.session.author)
    while any(p.outbox for p in survivors):
        exchange(*survivors)
    for peer in survivors:
        peer.session.announce_clock()
    exchange(*survivors)
    assert not any(p.session._log for p in survivors)
    assert not any(p.session.diverged for p in group)
    assert not any(gone and gone.session.author in p.session.peers for p in survivors)
    first = state(survivors[0])
    for peer in survivors[1:]:
        assert state(peer) == first
