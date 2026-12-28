# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""OpenFormula (ODFF) <-> Exqui formula trees, converted via Excel syntax.

LibreOffice's prefixes for Excel functions and LET parameters (COM.MICROSOFT.,
_xlfn., _xlpm.) are dropped on reading and added on writing.
"""

import re

from ...base.values import ERROR_CODES, REF, format_general
from ...formula import ParseError, legacy, parse_formula, to_formula
from ...formula.nodes import (
    Area,
    ArrayLit,
    Binary,
    Boolean,
    Call,
    ErrorLit,
    Invoke,
    Missing,
    Name,
    Number,
    Optional,
    Paren,
    Ref,
    Single,
    SpillRef,
    String,
    StructRef,
    Unary,
    Union,
    transform,
)
from ...formula.parser import _BINARY, _POSTFIX_BP, _PREFIX_BP, _binding_power
from .common import AddressError, address, parse_range

# Excel functions missing in ODFF, as LibreOffice prefixes them
MS_PREFIX = "COM.MICROSOFT."
_MS_FUNCTIONS = frozenset(
    {
        "BYCOL", "BYROW", "CEILING", "CEILING.MATH", "CONCAT", "FILTER", "FLOOR", "FLOOR.MATH",
        "HSTACK", "IFS", "ISOMITTED", "LAMBDA", "LET", "MAKEARRAY", "MAP", "MAXIFS", "MINIFS",
        "RANK.EQ", "REDUCE", "SCAN", "SEQUENCE", "SORT", "SORTBY", "STDEV.P", "STDEV.S", "SWITCH",
        "TEXTAFTER", "TEXTBEFORE", "TEXTJOIN", "TEXTSPLIT", "UNIQUE", "VAR.P", "VAR.S", "VSTACK",
        "XLOOKUP",
    }
)  # fmt: skip
# ODFF -> Excel names differing beyond a prefix
_FROM_ODFF = {
    "LEGACY.NORMSDIST": "NORMSDIST",
    "LEGACY.NORMSINV": "NORMSINV",
    "LEGACY.CHIDIST": "CHIDIST",
    "LEGACY.CHIINV": "CHIINV",
    "LEGACY.FDIST": "FDIST",
    "LEGACY.FINV": "FINV",
    "LEGACY.TDIST": "TDIST",
}
_FILE_FUNCTIONS = frozenset({"ANCHORARRAY", "SINGLE"})
_PREFIXES = re.compile(r"(?:COM\.MICROSOFT\.|_xlfn\.|_xlws\.|_xlpm\.)+", re.IGNORECASE)
_IDENT = re.compile(r"[A-Za-z_\\À-￿][\w.À-￿]*")
_ERROR = re.compile("|".join(re.escape(c) for c in sorted(ERROR_CODES, key=len, reverse=True)))
_NAMESPACE = re.compile(r"^(of|oooc|msoxl):", re.IGNORECASE)


class FormulaSyntaxError(ValueError):
    """Unreadable formula; `links`: refers to another document."""

    def __init__(self, message: str, links: bool = False):
        super().__init__(message)
        self.links = links


# ------------------------------------------------------------------- reading


def strip_namespace(text: str) -> tuple[str, str]:
    """(namespace, formula without it and a leading '=')."""
    m = _NAMESPACE.match(text)
    space = m.group(1).lower() if m else "of"
    body = text[m.end() :] if m else text
    return space, body.removeprefix("=")


def to_excel(text: str) -> str:
    """ODFF formula (namespace, '=' optional) -> Excel syntax; raises FormulaSyntaxError."""
    space, body = strip_namespace(text)
    if space == "msoxl":
        return "=" + _PREFIXES.sub("", body)
    return "=" + _Converter(body).run()


class _Frame:
    """Arguments of a group or call being converted."""

    def __init__(self, call: bool):
        self.call = call
        self.args: list[list[str]] = [[]]
        self.unions: list[bool] = [False]

    def text(self) -> str:
        parts = []
        for pieces, union in zip(self.args, self.unions, strict=True):
            arg = "".join(pieces)
            # A~B as one call argument: (A,B) in Excel
            parts.append(f"({arg})" if union and (self.call or len(self.args) > 1) else arg)
        return ",".join(parts)


class _Converter:
    def __init__(self, src: str):
        self.src = src
        self.frames = [_Frame(call=True)]  # top-level unions get parentheses
        self.array = False

    def emit(self, piece: str) -> None:
        self.frames[-1].args[-1].append(piece)

    def run(self) -> str:
        src, i, n = self.src, 0, len(self.src)
        while i < n:
            ch = src[i]
            if ch == '"':
                end = i + 1
                while True:
                    end = src.find('"', end)
                    if end < 0:
                        raise FormulaSyntaxError("unterminated string")
                    if src.startswith('"', end + 1):
                        end += 2
                        continue
                    break
                self.emit(src[i : end + 1])
                i = end + 1
            elif ch == "[":
                end = _closing_bracket(src, i)
                self.emit(_reference(src[i + 1 : end]))
                i = end + 1
            elif ch == "#":
                m = _ERROR.match(src, i)
                if m is None:
                    raise FormulaSyntaxError("unknown error literal")
                self.emit(m.group())
                i = m.end()
            elif ch == "{":
                self.array = True
                self.emit(ch)
                i += 1
            elif ch == "}":
                self.array = False
                self.emit(ch)
                i += 1
            elif self.array and ch in ";|":
                self.emit("," if ch == ";" else ";")
                i += 1
            elif ch == "(":
                previous = "".join(self.frames[-1].args[-1]).rstrip()
                call = bool(previous) and (previous[-1].isalnum() or previous[-1] in "._)")
                self.frames.append(_Frame(call))
                i += 1
            elif ch == ")":
                if len(self.frames) == 1:
                    raise FormulaSyntaxError("unbalanced parentheses")
                frame = self.frames.pop()
                self.emit("(" + frame.text() + ")")
                i += 1
            elif ch in ";,":
                frame = self.frames[-1]
                frame.args.append([])
                frame.unions.append(False)
                i += 1
            elif ch == "~":
                self.frames[-1].unions[-1] = True
                self.emit(",")
                i += 1
            elif ch == "!":
                self.emit(" ")  # intersection
                i += 1
            else:
                m = _IDENT.match(src, i)
                if m is None:
                    self.emit(ch)
                    i += 1
                    continue
                word = m.group()
                j = m.end()
                while j < n and src[j] in " \t\n":
                    j += 1
                if j < n and src[j] == "(":
                    self.emit(function_from_odff(word))
                else:
                    self.emit(_PREFIXES.sub("", word))
                i = m.end()
        if len(self.frames) != 1:
            raise FormulaSyntaxError("unbalanced parentheses")
        return self.frames[0].text()


def function_from_odff(name: str) -> str:
    upper = name.upper()
    if upper in _FROM_ODFF:
        return _FROM_ODFF[upper]
    stripped = _PREFIXES.sub("", name)
    # LibreOffice writes e.g. _xlfn.anchorarray lower-case
    return stripped.upper() if stripped.upper() in _FILE_FUNCTIONS else stripped


def _closing_bracket(src: str, i: int) -> int:
    quoted = False
    for j in range(i + 1, len(src)):
        ch = src[j]
        if ch == "'":
            quoted = not quoted
        elif ch == "]" and not quoted:
            return j
    raise FormulaSyntaxError("unterminated reference")


def _reference(inner: str) -> str:
    """Excel text of a [...] reference."""
    try:
        node = parse_range(inner)
    except AddressError as e:
        if "#" in inner.replace("#REF!", ""):  # ['file:///…'#$Sheet1.A1]
            raise FormulaSyntaxError("reference to another document", links=True) from e
        if "#REF!" in inner:
            return REF.code
        raise FormulaSyntaxError("invalid reference") from e
    return to_formula(node)[1:]


def _boolean_literals(tree):

    def fn(node):
        if isinstance(node, Call) and not node.args and node.name in ("TRUE", "FALSE"):
            return Boolean(node.name == "TRUE")
        return None

    return transform(tree, fn)


def read(text: str, dynamic: bool = False):
    """(raw, tree or None, problem: None, "syntax" or "links") of a table:formula.
    Non-matrix formulas get '@' where LibreOffice intersects implicitly."""
    try:
        excel = to_excel(text)
    except FormulaSyntaxError as e:
        return "=" + strip_namespace(text)[1], None, "links" if e.links else "syntax"
    try:
        tree = legacy.from_file(_boolean_literals(parse_formula(excel)), dynamic)
    except ParseError:
        return excel, None, "syntax"
    return to_formula(tree), tree, None


def read_expression(text: str):
    """Tree of an ODFF expression (names, conditions); ValueError if unreadable."""
    try:
        return _boolean_literals(parse_formula(to_excel(text)))
    except (FormulaSyntaxError, ParseError) as e:
        raise ValueError(str(e)) from e


def canonical(text: str) -> str:
    """Exqui text (no '=') of an ODFF expression; ValueError if unreadable."""
    return to_formula(read_expression(text))[1:]


# ------------------------------------------------------------------- writing


def function_to_odff(name: str) -> str:
    return MS_PREFIX + name if name in _MS_FUNCTIONS else name


def write(tree, legacy_form: bool = True) -> str:
    """ODFF text without namespace and '='. legacy_form: drop '@' (implied in ODF).
    Unresolved structured references become #REF!."""
    if legacy_form:
        tree = legacy.to_legacy(tree)
    return _print(tree)


def write_formula(tree, legacy_form: bool = True) -> str:
    """table:formula attribute value."""
    return "of:=" + write(tree, legacy_form)


def _number(value: float) -> str:
    return format_general(value)


def _print(node) -> str:
    if isinstance(node, Number):
        return _number(node.value)
    if isinstance(node, String):
        return '"' + node.value.replace('"', '""') + '"'
    if isinstance(node, Boolean):
        return "TRUE()" if node.value else "FALSE()"
    if isinstance(node, ErrorLit):
        return "NA()" if node.error.code == "#N/A" else node.error.code
    if isinstance(node, Missing):
        return ""
    if isinstance(node, (Ref, Area)):
        if node.book is not None:
            return REF.code  # other workbooks: written as values by the caller
        return "[" + address(node, sheet_abs=True) + "]"
    if isinstance(node, Name):
        return node.name
    if isinstance(node, StructRef):
        return REF.code
    if isinstance(node, Optional):
        return "_xlpm." + node.name
    if isinstance(node, SpillRef):
        return "_xlfn.ANCHORARRAY(" + _print(node.ref) + ")"
    if isinstance(node, Single):
        return "_xlfn.SINGLE(" + _print(node.expr) + ")"
    if isinstance(node, Paren):
        return "(" + _print(node.expr) + ")"
    if isinstance(node, Union):
        return "(" + "~".join(_print(a) for a in node.items) + ")"
    if isinstance(node, ArrayLit):
        return "{" + "|".join(";".join(_print(e) for e in row) for row in node.rows) + "}"
    if isinstance(node, Call):
        name = function_to_odff(node.name)
        return name + "(" + ";".join(_print(a) for a in node.args) + ")"
    if isinstance(node, Invoke):
        return _print(node.callee) + "(" + ";".join(_print(a) for a in node.args) + ")"
    if isinstance(node, Unary):
        inner = _print(node.operand)
        if node.op == "%":
            if _binding_power(node.operand) < _POSTFIX_BP:
                inner = f"({inner})"
            return inner + "%"
        if _binding_power(node.operand) < _PREFIX_BP:
            inner = f"({inner})"
        return node.op + inner
    if isinstance(node, Binary):
        bp = _BINARY[node.op]
        left, right = _print(node.left), _print(node.right)
        if _binding_power(node.left) < bp:
            left = f"({left})"
        if _binding_power(node.right) <= bp:
            right = f"({right})"
        op = "!" if node.op == " " else node.op
        return f"{left}{op}{right}"
    raise TypeError(f"cannot print {node!r}")
