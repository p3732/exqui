"""Formulas of files written before dynamic arrays (GTK-free).

Excel files mark dynamic-array formulas; all other formulas reduce a range to
one value where a single value is expected (implicit intersection). Exqui
evaluates every formula like Excel 365, so such formulas get '@' there, as
Excel 365 shows them. Files store A1# and @ as ANCHORARRAY(A1) and SINGLE(x).
"""

from dataclasses import replace

from .nodes import (
    Area,
    Binary,
    Call,
    Name,
    Paren,
    Ref,
    Single,
    SpillRef,
    StructRef,
    Unary,
    Union,
    transform,
    walk,
)

# functions whose result can be a range or array
_REFERENCE_RESULTS = frozenset({"INDEX", "OFFSET", "INDIRECT"})
_PASS_THROUGH = frozenset(
    {"IF", "IFS", "IFERROR", "IFNA", "CHOOSE", "SWITCH", "LET", "XLOOKUP", "TRANSPOSE"}
)


def from_file(tree, dynamic: bool):
    """ANCHORARRAY/SINGLE as A1#/@; legacy (non-dynamic) formulas get '@'
    where Excel reduces a range to one value."""
    tree = _file_functions(tree)
    return tree if dynamic else _intersect(tree)


def to_legacy(tree):
    """Drop '@' (implied in legacy formulas)."""
    return transform(tree, lambda n: n.expr if isinstance(n, Single) else None)


def _file_functions(tree):
    def fn(node):
        if isinstance(node, Call) and len(node.args) == 1:
            if node.name == "ANCHORARRAY" and isinstance(node.args[0], (Ref, Name)):
                return SpillRef(node.args[0])
            if node.name == "SINGLE":
                return Single(node.args[0])
        return None

    return transform(tree, fn)


def _multi(node) -> bool:
    """Whether node may stand for several cells."""
    if isinstance(node, (Area, Union, SpillRef)):
        return True
    if isinstance(node, StructRef):
        return not (node.items == ("#This Row",) and node.last is None)
    return isinstance(node, Binary) and node.op == " "


def _intersect(node):
    """Add '@' where legacy Excel expects one value: the formula itself and
    operator operands outside function arguments."""
    if isinstance(node, Single):
        return node
    if _multi(node):
        return Single(node)
    if isinstance(node, Call):
        if node.name in _REFERENCE_RESULTS or (
            node.name in _PASS_THROUGH and any(_multi(n) for n in walk(node))
        ):
            return Single(node)
        return node
    if isinstance(node, Binary):
        return replace(node, left=_intersect(node.left), right=_intersect(node.right))
    if isinstance(node, Unary):
        return replace(node, operand=_intersect(node.operand))
    if isinstance(node, Paren):
        return replace(node, expr=_intersect(node.expr))
    return node
