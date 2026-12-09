# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formula AST node types and generic traversal helpers."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

from ..base.address import Range
from ..base.values import CellError


@dataclass(frozen=True, slots=True)
class Number:
    value: float


@dataclass(frozen=True, slots=True)
class String:
    value: str


@dataclass(frozen=True, slots=True)
class Boolean:
    value: bool


@dataclass(frozen=True, slots=True)
class ErrorLit:
    error: CellError


@dataclass(frozen=True, slots=True)
class Missing:
    """Omitted function argument, e.g. the middle one in IF(A1,,2)."""


@dataclass(frozen=True, slots=True)
class Ref:
    sheet: str | None
    row: int
    col: int
    row_abs: bool = False
    col_abs: bool = False
    sheet_end: str | None = None  # last sheet of a 3D reference (Sheet1:Sheet3!A1)
    book: str | None = None  # other workbook ([Prices.xlsx]Sheet1!A1)


@dataclass(frozen=True, slots=True)
class Area:
    """Rectangular reference. kind: 'cells' (A1:B2), 'cols' (A:B), 'rows' (1:2).

    trim_leading/trim_trailing: A1.:B9 / A1:.B9 / A1.:.B9, dropping blank outer rows/columns."""

    sheet: str | None
    top: int
    left: int
    bottom: int
    right: int
    top_abs: bool = False
    left_abs: bool = False
    bottom_abs: bool = False
    right_abs: bool = False
    kind: str = "cells"
    sheet_end: str | None = None  # last sheet of a 3D reference
    book: str | None = None  # other workbook
    trim_leading: bool = False
    trim_trailing: bool = False

    @property
    def range(self) -> Range:
        return Range(self.top, self.left, self.bottom, self.right)

    @property
    def trim(self) -> int:
        """TRIMRANGE mode: 0 none, 1 leading, 2 trailing, 3 both."""
        return (1 if self.trim_leading else 0) | (2 if self.trim_trailing else 0)


@dataclass(frozen=True, slots=True)
class ArrayLit:
    """Array constant {1,2;3,4}: rows of literal nodes."""

    rows: tuple


@dataclass(frozen=True, slots=True)
class Union:
    """Reference union (A1,C3:D4)."""

    items: tuple


@dataclass(frozen=True, slots=True)
class Unary:
    op: str  # '-', '+', '%'
    operand: object


@dataclass(frozen=True, slots=True)
class Binary:
    op: str
    left: object
    right: object


@dataclass(frozen=True, slots=True)
class Paren:
    expr: object


@dataclass(frozen=True, slots=True)
class Call:
    name: str  # upper case
    args: tuple


@dataclass(frozen=True, slots=True)
class Invoke:
    """Calling the function an expression yields: LAMBDA(x,x+1)(5)."""

    callee: object
    args: tuple


@dataclass(frozen=True, slots=True)
class Name:
    name: str
    sheet: str | None = None  # Sheet1!Name: the name's sheet-scoped definition


@dataclass(frozen=True, slots=True)
class Optional:
    """[x] LAMBDA parameter: may be omitted when calling (ISOMITTED)."""

    name: str


@dataclass(frozen=True, slots=True)
class Single:
    """Implicit intersection @expr: one value even where an array would spill."""

    expr: object


@dataclass(frozen=True, slots=True)
class SpillRef:
    """A1#: the spill range of A1's formula (Name#: of the name's cell)."""

    ref: object  # Ref, or Name


# special items of structured references, in Excel's (canonical) spelling
STRUCT_SPECIALS = ("#All", "#Data", "#Headers", "#Totals", "#This Row")


@dataclass(frozen=True, slots=True)
class StructRef:
    """Table1[Price], Table1[[#Headers],[A]:[B]], [@Price].

    table: None until an implicit ref is bound to its cell's table. items: STRUCT_SPECIALS.
    first/last: column names (last only for ranges). implicit: no table name written."""

    table: str | None
    items: tuple[str, ...] = ()
    first: str | None = None
    last: str | None = None
    implicit: bool = False


def walk(node) -> Iterator[object]:
    yield node
    if isinstance(node, Unary):
        yield from walk(node.operand)
    elif isinstance(node, Binary):
        yield from walk(node.left)
        yield from walk(node.right)
    elif isinstance(node, (Paren, Single)):
        yield from walk(node.expr)
    elif isinstance(node, SpillRef):
        yield from walk(node.ref)
    elif isinstance(node, Call):
        for a in node.args:
            yield from walk(a)
    elif isinstance(node, Invoke):
        yield from walk(node.callee)
        for a in node.args:
            yield from walk(a)
    elif isinstance(node, Union):
        for a in node.items:
            yield from walk(a)


def transform(node, fn: Callable[[object], object | None]):
    """Rebuild the tree bottom-up; fn(node) may return a replacement or None."""
    if isinstance(node, Unary):
        node = replace(node, operand=transform(node.operand, fn))
    elif isinstance(node, Binary):
        node = replace(node, left=transform(node.left, fn), right=transform(node.right, fn))
    elif isinstance(node, (Paren, Single)):
        node = replace(node, expr=transform(node.expr, fn))
    elif isinstance(node, SpillRef):
        ref = transform(node.ref, fn)
        if not isinstance(ref, (Ref, Name)):  # e.g. #REF! after deleting the anchor
            return ref
        node = replace(node, ref=ref)
    elif isinstance(node, Call):
        node = replace(node, args=tuple(transform(a, fn) for a in node.args))
    elif isinstance(node, Invoke):
        node = replace(
            node,
            callee=transform(node.callee, fn),
            args=tuple(transform(a, fn) for a in node.args),
        )
    elif isinstance(node, Union):
        node = replace(node, items=tuple(transform(a, fn) for a in node.items))
    out = fn(node)
    return node if out is None else out


def references(node) -> Iterator[Ref | Area]:
    for n in walk(node):
        if isinstance(n, (Ref, Area)):
            yield n


def function_names(node) -> Iterator[str]:
    for n in walk(node):
        if isinstance(n, Call):
            yield n.name
