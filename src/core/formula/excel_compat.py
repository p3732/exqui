# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formulas that parse but Excel refuses as input. Only typed input is checked,
formulas from files keep their error value."""

from .nodes import (
    Area,
    ArrayLit,
    Boolean,
    Call,
    ErrorLit,
    Number,
    Paren,
    Ref,
    String,
    Unary,
    walk,
)
from .parser import ParseError

# argument indices that must not be constants; trailing None: every second one from the
# index before it on
_REFERENCE_ARGS: dict[str, tuple[int, ...] | tuple[int, None]] = {
    "COUNTBLANK": (0,),
    "COUNTIF": (0,),
    "SUMIF": (0, 2),
    "AVERAGEIF": (0, 2),
    "COUNTIFS": (0, None),
    "SUMIFS": (0, 1, None),
    "AVERAGEIFS": (0, 1, None),
    "MAXIFS": (0, 1, None),
    "MINIFS": (0, 1, None),
}  # fmt: skip

_PREFIXES = ("_XLFN._XLWS.", "_XLFN.", "_XLWS.")


def _plain(name: str) -> str:
    for prefix in _PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


def _constant(node) -> bool:
    while isinstance(node, (Paren, Unary)):
        node = node.expr if isinstance(node, Paren) else node.operand
    return isinstance(node, (Number, String, Boolean, ErrorLit, ArrayLit))


def _reference_positions(name: str, count: int) -> list[int]:
    spec = _REFERENCE_ARGS.get(name, ())
    if spec and spec[-1] is None:
        *fixed, start, _none = spec
        return [*fixed, *range(start, count, 2)]
    return [i for i in spec if i < count]


def check(node, chart_sheets: frozenset[str] = frozenset()) -> None:
    """ParseError if Excel refuses node as input; chart_sheets: case-folded names."""
    for n in walk(node):
        if isinstance(n, (Ref, Area)) and n.book is None:
            for sheet in (n.sheet, n.sheet_end):
                # a 3D span may include a chart sheet, not end at one
                if sheet is not None and sheet.casefold() in chart_sheets:
                    raise ParseError(
                        _("“{sheet}” is a chart sheet and has no cells").format(sheet=sheet)
                    )
        if not isinstance(n, Call):
            continue
        name = _plain(n.name.upper())
        if name == "IFS" and len(n.args) % 2:
            raise ParseError(_("IFS needs a value for every condition"))
        for i in _reference_positions(name, len(n.args)):
            if _constant(n.args[i]):
                raise ParseError(
                    _("argument {number} of {function} must be a range").format(
                        number=i + 1, function=name
                    )
                )
