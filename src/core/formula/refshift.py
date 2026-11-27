# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Rewrite references when cells are copied or rows/columns are inserted/deleted."""

from dataclasses import replace

from ..base.address import MAX_COLS, MAX_ROWS, Axis, Range, deleting, inserting, respan
from ..base.values import REF
from .nodes import Area, ErrorLit, Name, Ref, StructRef, transform
from .parser import ParseError, parse_formula, to_formula

_REF_ERR = ErrorLit(REF)


def _same_name(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def _refers_to_sheet(node, formula_sheet: str, sheet: str) -> bool:
    if node.sheet_end is not None or node.book is not None:
        return False  # 3D references and other workbooks are not adjusted
    return _same_name(node.sheet or formula_sheet, sheet)


# ------------------------------------------------------------------ copying


def shift_for_copy(tree, drow: int, dcol: int, table_columns: dict | None = None):
    """Shift relative references by (drow, dcol); out-of-sheet refs become #REF!.

    table_columns ({casefolded table: column names}): structured column refs shift too
    (Table1[Price] -> Table1[Qty]); Table1[[Price]:[Price]] is absolute."""

    def fn(node):
        if isinstance(node, StructRef):
            return _shift_columns(node, dcol, table_columns)
        if isinstance(node, Ref):
            row = node.row if node.row_abs else node.row + drow
            col = node.col if node.col_abs else node.col + dcol
            if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
                return _REF_ERR
            return replace(node, row=row, col=col)
        if isinstance(node, Area):
            top, bottom, left, right = node.top, node.bottom, node.left, node.right
            if node.kind != "cols":
                top = top if node.top_abs else top + drow
                bottom = bottom if node.bottom_abs else bottom + drow
            if node.kind != "rows":
                left = left if node.left_abs else left + dcol
                right = right if node.right_abs else right + dcol
            if not (0 <= top <= bottom < MAX_ROWS and 0 <= left <= right < MAX_COLS):
                return _REF_ERR
            return replace(node, top=top, bottom=bottom, left=left, right=right)
        return None

    return transform(tree, fn)


def shift_raw(raw: str, drow: int, dcol: int, table_columns: dict | None = None) -> str:
    """shift_for_copy on formula text; non-formulas unchanged."""
    if not raw.startswith("=") or (drow == 0 and dcol == 0):
        return raw
    try:
        tree = parse_formula(raw)
    except ParseError:
        return raw
    return to_formula(shift_for_copy(tree, drow, dcol, table_columns))


def _shift_columns(node: StructRef, dcol: int, table_columns: dict | None):
    if not dcol or not table_columns or node.first is None or node.table is None:
        return None
    if node.last is not None and _same_name(node.last, node.first):
        return None  # [[Price]:[Price]] is absolute
    names = table_columns.get(node.table.casefold())
    if names is None:
        return None
    folded = [n.casefold() for n in names]

    def moved(name):
        try:
            i = folded.index(name.casefold()) + dcol
        except ValueError:
            return None
        return names[i] if 0 <= i < len(names) else None

    first = moved(node.first)
    last = moved(node.last) if node.last is not None else None
    if first is None or (node.last is not None and last is None):
        return _REF_ERR
    return replace(node, first=first, last=last)


# ------------------------------------------------------- insert / delete


def insert_lines(tree, formula_sheet: str, sheet: str, axis: Axis, index: int, count: int):
    last = axis.limit - 1
    # cells pushed past the end are gone; ranges are cut at the end
    return _respan_refs(
        tree,
        formula_sheet,
        sheet,
        axis,
        inserting(index, count, last, "drop"),
        inserting(index, count, last, "clip"),
    )


def delete_lines(tree, formula_sheet: str, sheet: str, axis: Axis, index: int, count: int):
    span = deleting(index, count)
    return _respan_refs(tree, formula_sheet, sheet, axis, span, span)


def _respan_refs(tree, formula_sheet: str, sheet: str, axis: Axis, cell_span, area_span):
    """References to `sheet` respanned along axis (None: #REF!); whole-axis areas kept."""

    def fn(node):
        if isinstance(node, Ref) and _refers_to_sheet(node, formula_sheet, sheet):
            x = axis.pick(node.row, node.col)
            span = cell_span(x, x)
            return _REF_ERR if span is None else axis.with_coord(node, span[0])
        if (
            isinstance(node, Area)
            and _refers_to_sheet(node, formula_sheet, sheet)
            and node.kind != axis.full_kind
        ):
            new = respan(node, axis, area_span)
            return _REF_ERR if new is None else new
        return None

    return transform(tree, fn)


def rename_sheet(tree, old: str, new: str):
    def fn(node):
        if isinstance(node, Name) and node.sheet is not None and _same_name(node.sheet, old):
            return replace(node, sheet=new)
        if not isinstance(node, (Ref, Area)) or node.book is not None:
            return None
        changed = {}
        if node.sheet is not None and _same_name(node.sheet, old):
            changed["sheet"] = new
        if node.sheet_end is not None and _same_name(node.sheet_end, old):
            changed["sheet_end"] = new
        return replace(node, **changed) if changed else None

    return transform(tree, fn)


# --------------------------------------------------------------- moving


def move_refs(
    tree,
    formula_sheet: str,
    home_sheet: str,
    src_sheet: str,
    src: Range,
    dst_sheet: str,
    drow: int,
    dcol: int,
):
    """Rewrite references for moving block `src` on `src_sheet` by (drow, dcol) onto
    `dst_sheet`.

    formula_sheet/home_sheet: the formula's sheet before/after the move ('' for names).
    References into the block follow it; ones to overwritten cells become #REF!; a formula
    changing sheets keeps its other sheet-less references on the old sheet.
    """
    dst = src.shifted(drow, dcol)

    def moved_sheet(node) -> str | None:
        if node.sheet is None and home_sheet and _same_name(home_sheet, dst_sheet):
            return None
        return dst_sheet

    def fn(node):
        if not isinstance(node, (Ref, Area)) or node.sheet_end is not None or node.book:
            return None
        target = node.sheet or formula_sheet
        if isinstance(node, Ref):
            inside_src = _same_name(target, src_sheet) and src.contains(node.row, node.col)
            inside_dst = _same_name(target, dst_sheet) and dst.contains(node.row, node.col)
            if inside_src:
                return replace(
                    node, sheet=moved_sheet(node), row=node.row + drow, col=node.col + dcol
                )
        else:
            rng = node.range
            inside_src = (
                node.kind == "cells" and _same_name(target, src_sheet) and src.intersect(rng) == rng
            )
            inside_dst = (
                node.kind == "cells" and _same_name(target, dst_sheet) and dst.intersect(rng) == rng
            )
            if inside_src:
                return replace(
                    node,
                    sheet=moved_sheet(node),
                    top=node.top + drow,
                    bottom=node.bottom + drow,
                    left=node.left + dcol,
                    right=node.right + dcol,
                )
        if inside_dst:
            return _REF_ERR
        if node.sheet is None and formula_sheet and not _same_name(formula_sheet, home_sheet):
            return replace(node, sheet=formula_sheet)
        return None

    return transform(tree, fn)


def rename_name(
    tree,
    old: str,
    new: str,
    scope: str | None = None,
    formula_sheet: str = "",
    hidden_on: set[str] = frozenset(),
):
    """Rename uses of a workbook (scope None) or sheet-scoped name, seen from formula_sheet
    ('' for names). hidden_on: as in rescope_name."""

    folded = old.casefold()

    def fn(node):
        if not isinstance(node, Name) or node.name.casefold() != folded:
            return None
        seen_from = (node.sheet or formula_sheet).casefold()
        if scope is None:
            if seen_from in hidden_on:
                return None
        elif seen_from != scope.casefold():
            return None
        return replace(node, name=new)

    return transform(tree, fn)


def rescope_name(
    tree,
    name: str,
    old_scope: str | None,
    new_scope: str | None,
    formula_sheet: str = "",
    hidden_on: set[str] = frozenset(),
):
    """Rewrite uses of a name moved from old_scope to new_scope (sheet; None: workbook),
    seen from formula_sheet: Name on the new sheet or for the workbook, Sheet!Name
    elsewhere. hidden_on: casefolded sheets whose own same-spelled name hides the
    workbook name."""

    folded = name.casefold()

    def fn(node):
        if not isinstance(node, Name) or node.name.casefold() != folded:
            return None
        seen_from = (node.sheet or formula_sheet).casefold()
        if old_scope is None:
            if node.sheet is not None or seen_from in hidden_on:
                return None
        elif seen_from != old_scope.casefold():
            return None
        if new_scope is None or formula_sheet.casefold() == new_scope.casefold():
            return replace(node, sheet=None)
        return replace(node, sheet=new_scope)

    return transform(tree, fn)


def drop_sheet(tree, removed: str, order: list[str]):
    """Adjust 3D refs for deleting sheet `removed` (`order`: sheets before): a removed end
    sheet becomes its inner neighbor; a one-sheet span becomes a plain reference."""
    folded = [name.casefold() for name in order]

    def fn(node):
        if not isinstance(node, (Ref, Area)) or node.sheet_end is None or node.book:
            return None
        try:
            ia, ib = folded.index(node.sheet.casefold()), folded.index(node.sheet_end.casefold())
        except ValueError:
            return None
        lo, hi = sorted((ia, ib))
        span = order[lo : hi + 1]
        if removed.casefold() not in (s.casefold() for s in span):
            return None
        remaining = [s for s in span if s.casefold() != removed.casefold()]
        if not remaining:
            return _REF_ERR
        if removed.casefold() not in (node.sheet.casefold(), node.sheet_end.casefold()):
            return None  # a middle sheet: the span shrinks by itself
        first, last = (remaining[0], remaining[-1]) if ia <= ib else (remaining[-1], remaining[0])
        if first == last:
            return replace(node, sheet=first, sheet_end=None)
        return replace(node, sheet=first, sheet_end=last)

    return transform(tree, fn)
