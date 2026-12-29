# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""{(row, col): value} dicts (notes, links, …) following row/column
insert/delete and cut + paste like cells, and PositionBinding: the hooks
keeping position-bound sheet attributes in sync.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..base.address import Axis, Range


def inside(items: dict, ranges: list[Range]) -> set[tuple[int, int]]:
    """Positions of items within any of ranges."""
    return {pos for pos in items if any(rng.contains(*pos) for rng in ranges)}


def insert_lines(items: dict, axis: Axis, index: int, count: int) -> dict:
    """Entries at or after `index` move by `count` (dropped past the sheet end)."""
    out: dict = {}
    for (r, c), value in items.items():
        x = axis.pick(r, c)
        if x >= index:
            x += count
        if x < axis.limit:
            out[axis.place(r, c, x)] = value
    return out


def delete_lines(items: dict, axis: Axis, index: int, count: int) -> dict:
    """Entries in deleted lines are dropped, later ones move back."""
    out: dict = {}
    for (r, c), value in items.items():
        x = axis.pick(r, c)
        if index <= x < index + count:
            continue
        out[axis.place(r, c, x - count if x >= index + count else x)] = value
    return out


def move(
    src_items: dict, src: Range, dst_items: dict, drow: int, dcol: int, same_sheet: bool
) -> tuple[dict, dict]:
    """Move items in src by (drow, dcol), replacing those at the destination.
    Returns new (source, destination) dicts (identical when same_sheet)."""
    dst = src.shifted(drow, dcol)
    moved = {(r + drow, c + dcol): v for (r, c), v in src_items.items() if src.contains(r, c)}
    src_keep = {pos: v for pos, v in src_items.items() if not src.contains(*pos)}
    if same_sheet:
        result = {pos: v for pos, v in src_keep.items() if not dst.contains(*pos)}
        result.update(moved)
        return result, result
    dst_keep = {pos: v for pos, v in dst_items.items() if not dst.contains(*pos)}
    dst_keep.update(moved)
    return src_keep, dst_keep


def move_list(
    src_items: list,
    src: Range,
    dst_items: list,
    drow: int,
    dcol: int,
    same_sheet: bool,
    *,
    moves: Callable[[Any], bool],
    shift: Callable[[Any], Any],
    keep: Callable[[Any], bool] = lambda _item: True,
    blocked: Callable[[Any, Range], bool] = lambda _item, _dst: False,
) -> tuple[list, list]:
    """`move` for lists of range-like items: those that `moves` are shifted;
    of the others in the source only those that `keep` stay; items `blocked`
    by the destination range are dropped there. Returns new (source,
    destination) lists (identical when same_sheet)."""
    dst = src.shifted(drow, dcol)
    moved = [shift(x) for x in src_items if moves(x)]
    src_keep = [x for x in src_items if not moves(x) and keep(x)]
    if same_sheet:
        result = [x for x in src_keep if not blocked(x, dst)] + moved
        return result, result
    return src_keep, [x for x in dst_items if not blocked(x, dst)] + moved


@dataclass(frozen=True, slots=True)
class PositionBinding:
    attr: str  # Sheet attribute
    # (value, axis, index, count) -> new value; None: done by Workbook
    insert: Callable | None
    delete: Callable
    # (src value, src range, dst value, drow, dcol, same sheet) -> (src, dst);
    # None: not moved (or carried, see take/put)
    move: Callable | None
    # may refer to other sheets: undo snapshots cover every sheet
    all_sheets: bool = False
    # (value, fn) -> value with fn(tree) applied to its formulas, so they
    # follow renames, row/column changes and moves
    rewrite: Callable | None = None
    # cut + paste of items whose formulas move with the cells, in two steps
    # around the rewrite of the formulas staying in place:
    # take (src value, src range, fn) -> (src value, carried items, fn(tree) applied);
    # put (dst value, dst range, carried items, drow, dcol) -> dst value
    take: Callable | None = None
    put: Callable | None = None
