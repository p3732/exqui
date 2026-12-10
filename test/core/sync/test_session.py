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
from exqui.core.sync.session import Session
from helpers import make, raw

R = Range.parse


class Peer:
    def __init__(self, doc: Document, author: str):
        self.doc = doc
        self.outbox: list[dict] = []
        self.session = Session(doc, author, lambda m: self.outbox.append(json.loads(json.dumps(m))))

    def receive(self, messages) -> None:
        for message in messages:
            self.session.receive(message)

    def sheet(self, i: int = 0) -> Sheet:
        return self.doc.workbook.sheets[i]


def peers(n: int, cells: dict | None = None) -> list[Peer]:
    doc, _sheet = make(cells or {"A1": "1", "A2": "2", "B1": "=A1+A2"})
    data = json.loads(json.dumps(codec.encode_workbook(doc.workbook)))
    return [Peer(Document(codec.decode_workbook(data)), chr(ord("a") + i)) for i in range(n)]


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


def test_damaged_message():
    (a,) = peers(1)
    with pytest.raises(codec.WireError):
        a.receive([{"author": "x"}])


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
    pending: list[tuple[Peer, dict]] = []  # (receiver, message) in transit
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
        for message in peer.outbox:
            pending += [(p, message) for p in group if p is not peer]
            if rng.random() < 0.2:
                pending.append((rng.choice(group), message))  # repeated
        peer.outbox.clear()
        rng.shuffle(pending)
        for _ in range(rng.randrange(len(pending) + 1)):
            receiver, message = pending.pop()
            receiver.session.receive(message)
    for receiver, message in pending:
        receiver.session.receive(message)
    first = state(group[0])
    for peer in group[1:]:
        assert state(peer) == first
