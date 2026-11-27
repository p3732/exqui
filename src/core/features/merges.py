"""Merged cells (GTK-free).

Merges are non-overlapping ranges of >= 2 cells; the top-left (anchor) cell
holds content and style for the whole range.
"""

from ..model.address import Axis, Range, deleting, inserting, respan
from ..positioning.positions import move_list


def expand(rng: Range, merges: list[Range]) -> Range:
    """Grow rng until no merge is only partly inside it."""
    changed = True
    while changed:
        changed = False
        for m in merges:
            if rng.intersect(m) is not None and not inside(m, rng):
                rng = rng.union(m)
                changed = True
    return rng


def cleaned(merges) -> list[Range]:
    """Drop single cells and ranges overlapping an earlier one."""
    out: list[Range] = []
    for m in merges:
        if not m.is_cell and all(m.intersect(o) is None for o in out):
            out.append(m)
    return out


def _valid(m: Range) -> bool:
    return not m.is_cell


def insert_lines(merges: list[Range], axis: Axis, index: int, count: int) -> list[Range]:
    """Merges after inserting lines before `index`: move or grow."""
    return _respan(merges, axis, inserting(index, count, axis.limit - 1, "clip"))


def delete_lines(merges: list[Range], axis: Axis, index: int, count: int) -> list[Range]:
    """Merges after deleting lines: move, shrink or disappear."""
    return _respan(merges, axis, deleting(index, count))


def _respan(merges: list[Range], axis: Axis, new_span) -> list[Range]:
    return [m for m in (respan(m, axis, new_span) for m in merges) if m is not None and _valid(m)]


def inside(m: Range, rng: Range) -> bool:
    return rng.contains(m.top, m.left) and rng.contains(m.bottom, m.right)


def move(
    src_merges: list[Range],
    src: Range,
    dst_merges: list[Range],
    drow: int,
    dcol: int,
    same_sheet: bool,
) -> tuple[list[Range], list[Range]]:
    """Move merges inside src by (drow, dcol); merges partly in src or
    overlapping the destination are dropped. Returns new (source,
    destination) lists (identical when same_sheet)."""
    return move_list(
        src_merges,
        src,
        dst_merges,
        drow,
        dcol,
        same_sheet,
        moves=lambda m: inside(m, src),
        shift=lambda m: m.shifted(drow, dcol),
        keep=lambda m: m.intersect(src) is None,
        blocked=lambda m, dst: m.intersect(dst) is not None,
    )
