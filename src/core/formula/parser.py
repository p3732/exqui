# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Formula tokenizer, Pratt parser and printer.

Function names are English. Separators follow a NumberLocale: canonically '.' is
the decimal separator and ',' separates arguments (';' accepted too); with a
decimal comma, ';' separates arguments.
"""

import functools
import re
from dataclasses import dataclass, replace

from ..base.address import MAX_COLS, MAX_ROWS, col_index, col_name
from ..base.values import ERROR_CODES, format_general
from ..text.localization import CANONICAL, NumberLocale
from .function_names import FunctionName
from .nodes import (
    STRUCT_SPECIALS,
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
)


class ParseError(ValueError):
    def __init__(self, message: str, pos: int = 0):
        super().__init__(message)
        self.pos = pos


@dataclass(slots=True)
class Token:
    # NUM STR BOOL ERR FUNC NAME OP LP RP SEP SPILL EOF; REF (cells, ranges, whole
    # columns/rows, structured refs); LBRACE RBRACE COLSEP ROWSEP in array constants
    kind: str
    text: str
    pos: int
    data: object = None


_IDENT = r"[A-Za-z_À-￿][\w.À-￿]*"
# sheet prefix, optionally a 3D span: Sheet1!, 'My Sheet'!, Jan:Mar!, 'Jan 1:Mar 1'!,
# or a sheet of another workbook: [Prices.xlsx]Sheet1!, '[My Prices.xlsx]Sheet 1'!
_BOOK = r"\[[\w.\-]+\]"
_SHEET = rf"(?:(?P<sheet>'(?:[^']|'')+'|(?:{_BOOK})?{_IDENT}(?::{_IDENT})?)!)?"
_BOOK_PREFIX = re.compile(r"\[(?P<book>[^\]]+)\](?P<sheet>.+)", re.DOTALL)
# ":" or trim: ".:" leading, ":." trailing, ".:." both
_COLON = r"\.?:\.?"
_REF_RE = re.compile(
    _SHEET
    + r"(?:"
    + rf"(?P<cols>(?P<c1a>\$?)(?P<c1>[A-Za-z]{{1,3}})(?P<ctrim>{_COLON})"
    + r"(?P<c2a>\$?)(?P<c2>[A-Za-z]{1,3}))(?![\w(.![])"
    + rf"|(?P<rows>(?P<r1a>\$?)(?P<r1>\d+)(?P<rtrim>{_COLON})(?P<r2a>\$?)(?P<r2>\d+))(?![\w(.![])"
    # trimmed cell ranges only; the parser joins A1:B2
    + r"|(?P<area>(?P<aca>\$?)(?P<ac>[A-Za-z]{1,3})(?P<ara>\$?)(?P<ar>\d+)"
    + r"(?P<atrim>\.:\.?|:\.)"
    + r"(?P<bca>\$?)(?P<bc>[A-Za-z]{1,3})(?P<bra>\$?)(?P<br>\d+))(?![\w(.![])"
    + r"|(?P<cell>(?P<ca>\$?)(?P<c>[A-Za-z]{1,3})(?P<ra>\$?)(?P<r>\d+))(?![\w(.![])"
    + r")"
)
# file form: _xlfn._TRO_TRAILING(A1:B9) = A1:.B9
_TRIM_FUNCTIONS = {"_TRO_LEADING": 1, "_TRO_TRAILING": 2, "_TRO_ALL": 3}
_TRIM_NAMES = {v: k for k, v in _TRIM_FUNCTIONS.items()}
_STR_RE = re.compile(r'"(?:[^"]|"")*"')
_ERR_RE = re.compile("|".join(re.escape(c) for c in sorted(ERROR_CODES, key=len, reverse=True)))
_IDENT_RE = re.compile(_IDENT)  # names, functions and bare sheet names
_QUOTED_NAME_RE = re.compile(rf"(?P<sheet>'(?:[^']|'')+')!(?P<name>{_IDENT})(?![\w(!\[])")
_OPS = ("<>", "<=", ">=", "+", "-", "*", "/", "^", "&", "=", "<", ">", "%", ":", "@")


def _unquote_sheet(s: str | None) -> str | None:
    if s is None:
        return None
    if s.startswith("'"):
        return s[1:-1].replace("''", "'")
    return s


@functools.cache
def _num_re(decimal: str) -> re.Pattern:
    d = re.escape(decimal)
    return re.compile(rf"(?:\d+{d}?\d*|{d}\d+)(?:[eE][+-]?\d+)?")


def array_separators(loc: NumberLocale) -> tuple[str, str]:
    """(column, row) separators inside array constants."""
    return ("." if loc.decimal == "," else ","), ";"


def tokenize(src: str, loc: NumberLocale = CANONICAL, keep_order: bool = False) -> list[Token]:
    num_re = _num_re(loc.decimal)
    separators = ";" if loc.decimal == "," else ",;"
    col_sep, row_sep = array_separators(loc)
    tokens: list[Token] = []
    i, n = 0, len(src)
    depth = 0  # inside {…}
    spaced = False  # whitespace before the current token (intersection operator)

    def add(token: Token) -> None:
        nonlocal spaced
        # "A1:C3 B2:D4": a space between two references is the intersection operator
        if (
            spaced
            and token.kind in ("REF", "NAME")
            and tokens
            and tokens[-1].kind in ("REF", "NAME", "RP")
        ):
            add(Token("OP", " ", token.pos))
        spaced = False
        tokens.append(token)

    while i < n:
        ch = src[i]
        if ch.isspace():
            spaced = True
            i += 1
            continue
        if ch == "{":
            depth += 1
            add(Token("LBRACE", ch, i))
            i += 1
            continue
        if ch == "}":
            depth -= 1
            add(Token("RBRACE", ch, i))
            i += 1
            continue
        if depth > 0 and ch in (col_sep, row_sep):
            add(Token("COLSEP" if ch == col_sep else "ROWSEP", ch, i))
            i += 1
            continue
        if ch == '"':
            m = _STR_RE.match(src, i)
            if not m:
                raise ParseError(_("unterminated string"), i)
            add(Token("STR", m.group(), i, m.group()[1:-1].replace('""', '"')))
            i = m.end()
            continue
        if ch == "#" and not spaced and tokens and tokens[-1].kind in ("REF", "NAME"):
            add(Token("SPILL", ch, i))  # A1#, Name#: spill range of A1 / the name's cell
            i += 1
            continue
        if ch == "#":
            m = _ERR_RE.match(src, i)
            if not m:
                raise ParseError(_("unknown error literal"), i)
            add(Token("ERR", m.group(), i, ERROR_CODES[m.group()]))
            i = m.end()
            continue
        m = _REF_RE.match(src, i) if ch == "[" else None
        if m and m.group("sheet") and _is_ref_match(m):
            add(_ref_token(m, i, keep_order))  # [Prices.xlsx]Sheet1!A1
            i = m.end()
            continue
        if ch == "[":  # structured reference without table name: [@Price]
            end, node = _struct_ref(src, i, None)
            add(Token("REF", src[i:end], i, node))
            i = end
            continue
        m = _REF_RE.match(src, i)
        if m and _is_ref_match(m):
            add(_ref_token(m, i, keep_order))
            i = m.end()
            continue
        if m is None and src.startswith("'", i):
            q = _QUOTED_NAME_RE.match(src, i)
            if q is None:
                raise ParseError(_("invalid sheet reference"), i)
            # 'My Sheet'!Name: sheet-scoped name
            sheet = _unquote_sheet(q.group("sheet"))
            add(Token("NAME", q.group(), i, (q.group("name"), sheet)))
            i = q.end()
            continue
        m = num_re.match(src, i)
        if m:
            add(Token("NUM", m.group(), i, float(m.group().replace(loc.decimal, "."))))
            i = m.end()
            continue
        m = _IDENT_RE.match(src, i)
        if m:
            word = m.group()
            j = m.end()
            if j < n and src[j] == "[":  # structured reference: Table1[Price]
                end, node = _struct_ref(src, j, word)
                add(Token("REF", src[i:end], i, node))
                i = end
                continue
            while j < n and src[j].isspace():
                j += 1
            if j < n and src[j] == "(":
                add(Token("FUNC", word, i, _function_name(word)))
            elif word.upper() in ("TRUE", "FALSE"):
                add(Token("BOOL", word, i, word.upper() == "TRUE"))
            elif m.end() < n and src[m.end()] == "!":
                q = _IDENT_RE.match(src, m.end() + 1)
                if q is None or (q.end() < n and src[q.end()] in "([!"):
                    raise ParseError(
                        _("invalid reference after sheet {sheet!r}").format(sheet=word), i
                    )
                # Sheet1!Name: sheet-scoped name
                add(Token("NAME", src[i : q.end()], i, (q.group(), word)))
                i = q.end()
                continue
            else:
                add(Token("NAME", word, i, (word, None)))
            i = m.end()
            continue
        if ch == "(":
            add(Token("LP", ch, i))
            i += 1
            continue
        if ch == ")":
            add(Token("RP", ch, i))
            i += 1
            continue
        if ch in separators:
            add(Token("SEP", ch, i))
            i += 1
            continue
        for op in _OPS:
            if src.startswith(op, i):
                add(Token("OP", op, i))
                i += len(op)
                break
        else:
            raise ParseError(_("unexpected character {character!r}").format(character=ch), i)
    tokens.append(Token("EOF", "", n))
    return tokens


def _function_name(word: str) -> str:
    """Built-ins upper-cased; LAMBDA names as written."""
    upper = word.upper()
    return upper if upper in FunctionName else word


def _is_ref_match(m: re.Match) -> bool:
    return any(m.group(kind) for kind in ("cols", "rows", "area", "cell"))


def _trim_flags(colon: str) -> dict:
    return {"trim_leading": colon.startswith("."), "trim_trailing": colon.endswith(".")}


def _ref_token(m: re.Match, pos: int, keep_order: bool = False) -> Token:
    sheet = _unquote_sheet(m.group("sheet"))
    sheet_end = book = None
    external = _BOOK_PREFIX.fullmatch(sheet) if sheet is not None else None
    if external is not None:
        book, sheet = external.group("book"), external.group("sheet")
        if ":" in sheet:
            raise ParseError(_("3D references to other workbooks are not supported"), pos)
    elif sheet is not None and ":" in sheet:  # 3D reference
        sheet, sheet_end = sheet.split(":", 1)
    if m.group("area"):
        corners = []
        for p in ("a", "b"):
            row, col = int(m.group(p + "r")) - 1, col_index(m.group(p + "c"))
            if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
                raise ParseError(_("reference out of bounds"), pos)
            corners.append(
                Ref(
                    sheet,
                    row,
                    col,
                    bool(m.group(p + "ra")),
                    bool(m.group(p + "ca")),
                    sheet_end,
                    book,
                )
            )
        node = replace(_make_area(*corners, keep_order), **_trim_flags(m.group("atrim")))
        return Token("REF", m.group(), pos, node)
    if m.group("cell"):
        row, col = int(m.group("r")) - 1, col_index(m.group("c"))
        if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
            raise ParseError(_("reference out of bounds"), pos)
        node = Ref(sheet, row, col, bool(m.group("ra")), bool(m.group("ca")), sheet_end, book)
        return Token("REF", m.group(), pos, node)
    if m.group("cols"):
        c1, c2 = col_index(m.group("c1")), col_index(m.group("c2"))
        if not (c1 < MAX_COLS and c2 < MAX_COLS):
            raise ParseError(_("reference out of bounds"), pos)
        a1, a2 = bool(m.group("c1a")), bool(m.group("c2a"))
        if _swap_corners(c1, c2, a1, a2, keep_order):
            c1, c2, a1, a2 = c2, c1, a2, a1
        node = Area(sheet, 0, c1, MAX_ROWS - 1, c2, True, a1, True, a2, "cols", sheet_end, book)
        node = replace(node, **_trim_flags(m.group("ctrim")))
        return Token("REF", m.group(), pos, node)
    r1, r2 = int(m.group("r1")) - 1, int(m.group("r2")) - 1
    if not (0 <= r1 < MAX_ROWS and 0 <= r2 < MAX_ROWS):
        raise ParseError(_("reference out of bounds"), pos)
    a1, a2 = bool(m.group("r1a")), bool(m.group("r2a"))
    if _swap_corners(r1, r2, a1, a2, keep_order):
        r1, r2, a1, a2 = r2, r1, a2, a1
    node = Area(sheet, r1, 0, r2, MAX_COLS - 1, a1, True, a2, True, "rows", sheet_end, book)
    node = replace(node, **_trim_flags(m.group("rtrim")))
    return Token("REF", m.group(), pos, node)


# ------------------------------------------------- structured references

# characters a column name can only carry inside a double bracket
_STRUCT_PLAIN = re.compile(r"[^\t\n\r,:.\[\]#'\"{}$^&*+=\-<>/@;]+")
_SPECIALS = {s.casefold(): s for s in STRUCT_SPECIALS}


def _bracket(src: str, i: int) -> tuple[str, int]:
    """(inner text, index after ']') of the bracket group at src[i] == '['; nested groups
    and "'" escapes kept."""
    depth, j, n = 0, i, len(src)
    while j < n:
        ch = src[j]
        if ch == "'":
            j += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return src[i + 1 : j], j + 1
        j += 1
    raise ParseError(_("unterminated structured reference"), i)


def _unescape(name: str) -> str:
    out, i = [], 0
    while i < len(name):
        if name[i] == "'" and i + 1 < len(name):
            i += 1
        out.append(name[i])
        i += 1
    return "".join(out)


def _special(text: str, pos: int) -> str:
    text = text.strip()
    special = _SPECIALS.get(text.casefold())
    if special is None:
        raise ParseError(_("unknown table item {item!r}").format(item=text), pos)
    return special


def _column_spec(text: str, pos: int) -> tuple[str, str | None]:
    """'[A]:[B]' or '[A]' (or a bare name) -> (first, last)."""
    text = text.strip()
    if not text.startswith("["):
        return _unescape(text), None
    first, end = _bracket(text, 0)
    rest = text[end:].strip()
    if not rest:
        return _unescape(first), None
    if not rest.startswith(":"):
        raise ParseError(_("expected ':' between table columns"), pos)
    rest = rest[1:].strip()
    last, end2 = _bracket(rest, 0)
    if rest[end2:].strip():
        raise ParseError(_("unexpected text in structured reference"), pos)
    return _unescape(first), _unescape(last)


def _split_items(text: str, pos: int) -> list[str]:
    """Top-level comma/semicolon separated parts of [[..],[..]:[..]]."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "'":
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch in ",;" and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts]


# table items that may be combined in one structured reference
_ITEM_PAIRS = {("#Headers", "#Data"), ("#Data", "#Totals")}


def _struct_ref(src: str, i: int, table: str | None) -> tuple[int, StructRef]:
    """Bracket part of a structured reference at src[i] == '['."""
    inner, end = _bracket(src, i)
    text = inner.strip()
    items: tuple[str, ...] = ()
    first = last = None
    if text.startswith("@"):  # this row: [@Price], [@[Unit Price]], [@]
        items = ("#This Row",)
        rest = text[1:].strip()
        if rest:
            first, last = _column_spec(rest, i)
    elif text.startswith("["):
        for part in _split_items(text, i):
            if part.startswith("[") and part[1:].lstrip().startswith("#") and ":" not in part:
                items += (_special(_bracket(part, 0)[0], i),)
            elif first is None:
                first, last = _column_spec(part, i)
            else:
                raise ParseError(_("only one column range per structured reference"), i)
    elif text.startswith("#"):
        items = (_special(text, i),)
    elif text:
        first = _unescape(text)
    if len(set(items)) != len(items) or (len(items) > 1 and items not in _ITEM_PAIRS):
        raise ParseError(_("invalid combination of table items"), i)
    if table is None and not items and first is None:
        raise ParseError(_("empty structured reference"), i)
    return end, StructRef(table, items, first, last, implicit=table is None)


# binding powers
_BINARY = {
    "=": 10,
    "<>": 10,
    "<": 10,
    ">": 10,
    "<=": 10,
    ">=": 10,
    "&": 20,
    "+": 30,
    "-": 30,
    "*": 40,
    "/": 40,
    "^": 50,
    " ": 80,  # intersection
}
_PREFIX_BP = 60
_POSTFIX_BP = 70


class _Parser:
    def __init__(self, src: str, loc: NumberLocale, keep_order: bool = False):
        self.tokens = tokenize(src, loc, keep_order)
        self.keep_order = keep_order
        self.i = 0

    def peek(self) -> Token:
        return self.tokens[self.i]

    def next(self) -> Token:
        t = self.tokens[self.i]
        self.i += 1
        return t

    def expect(self, kind: str) -> Token:
        t = self.next()
        if t.kind != kind:
            raise ParseError(
                _("expected {kind}, got {found!r}").format(
                    kind=kind, found=t.text or _("end of formula")
                ),
                t.pos,
            )
        return t

    def parse(self):
        node = self.expr(0)
        t = self.peek()
        if t.kind != "EOF":
            raise ParseError(_("unexpected {found!r}").format(found=t.text), t.pos)
        return node

    def expr(self, min_bp: int):
        t = self.next()
        if t.kind == "OP" and t.text in ("-", "+"):
            lhs = Unary(t.text, self.expr(_PREFIX_BP))
        elif t.kind == "OP" and t.text == "@":
            lhs = Single(self.expr(_PREFIX_BP))
        else:
            lhs = self.primary(t)
        while True:
            t = self.peek()
            if t.kind != "OP":
                break
            if t.text == "%":
                if _POSTFIX_BP < min_bp:
                    break
                self.next()
                lhs = Unary("%", lhs)
                continue
            bp = _BINARY.get(t.text)
            if bp is None or bp < min_bp:
                break
            self.next()
            lhs = Binary(t.text, lhs, self.expr(bp + 1))
        return lhs

    def primary(self, t: Token):
        k = t.kind
        if k == "NUM":
            return Number(t.data)
        if k == "STR":
            return String(t.data)
        if k == "BOOL":
            return Boolean(t.data)
        if k == "ERR":
            return ErrorLit(t.data)
        if k == "REF":
            node = t.data
            if isinstance(node, Ref) and self.peek().kind == "OP" and self.peek().text == ":":
                self.next()
                t2 = self.next()
                end = t2.data
                if t2.kind != "REF" or not isinstance(end, Ref):
                    raise ParseError(_("expected cell reference after ':'"), t2.pos)
                if end.sheet is not None and (
                    (node.sheet or "").casefold() != end.sheet.casefold() or node.book != end.book
                ):
                    raise ParseError(_("range spans several sheets"), t2.pos)
                return _make_area(node, end, self.keep_order)
            if self.peek().kind == "SPILL":
                spill = self.next()
                if not isinstance(node, Ref) or node.sheet_end is not None or node.book:
                    raise ParseError(_("'#' needs a single cell reference"), spill.pos)
                return SpillRef(node)
            return node
        if k == "FUNC":
            self.expect("LP")
            args = self.arguments()
            if t.data == "LAMBDA":
                args = _lambda_parameters(args)
            trim = _TRIM_FUNCTIONS.get(t.data.upper())
            if trim and len(args) == 1 and isinstance(args[0], Area) and not args[0].trim:
                return replace(args[0], trim_leading=bool(trim & 1), trim_trailing=bool(trim & 2))
            return self.invocations(Call(t.data, args))
        if k == "NAME":
            if self.peek().kind == "SPILL":  # Name#: the name's cell spills
                self.next()
                return SpillRef(Name(*t.data))
            return Name(*t.data)
        if k == "LP":
            inner = self.expr(0)
            if self.peek().kind == "SEP":
                # reference union (A1,C3:D4)
                items = [inner]
                while self.peek().kind == "SEP":
                    self.next()
                    items.append(self.expr(0))
                self.expect("RP")
                if not all(_is_reference(item) for item in items):
                    raise ParseError(_("a union needs references"), t.pos)
                return Union(tuple(items))
            self.expect("RP")
            return self.invocations(Paren(inner))
        if k == "LBRACE":
            return self.array(t)
        raise ParseError(
            _("unexpected {found!r}").format(found=t.text or _("end of formula")), t.pos
        )

    def arguments(self) -> tuple:
        """Arguments after '(' through ')'."""
        args = []
        if self.peek().kind == "RP":
            self.next()
            return ()
        while True:
            if self.peek().kind in ("SEP", "RP"):
                args.append(Missing())
            else:
                args.append(self.expr(0))
            sep = self.next()
            if sep.kind == "RP":
                return tuple(args)
            if sep.kind != "SEP":
                raise ParseError(
                    _("expected argument separator or ')', got {found!r}").format(
                        found=sep.text or _("end of formula")
                    ),
                    sep.pos,
                )

    def invocations(self, node):
        """Calls of the function node yields: LAMBDA(x,x+1)(5)."""
        while self.peek().kind == "LP":
            prev = self.tokens[self.i - 1]
            if self.peek().pos != prev.pos + len(prev.text):  # "(…) (…)" is no call
                break
            self.next()
            node = Invoke(node, self.arguments())
        return node

    def array(self, start: Token) -> ArrayLit:
        rows: list[list] = [[]]
        while True:
            rows[-1].append(self.array_element())
            t = self.next()
            if t.kind == "COLSEP":
                continue
            if t.kind == "ROWSEP":
                rows.append([])
                continue
            if t.kind == "RBRACE":
                break
            raise ParseError(
                _("unexpected {found!r} in array").format(found=t.text or _("end of formula")),
                t.pos,
            )
        if len({len(row) for row in rows}) != 1:
            raise ParseError(_("array rows differ in length"), start.pos)
        return ArrayLit(tuple(tuple(row) for row in rows))

    def array_element(self):
        t = self.next()
        sign = 1.0
        if t.kind == "OP" and t.text in ("-", "+"):
            sign = -1.0 if t.text == "-" else 1.0
            t = self.next()
            if t.kind != "NUM":
                raise ParseError(_("expected a number in array"), t.pos)
        if t.kind == "NUM":
            return Number(sign * t.data)
        if t.kind == "STR":
            return String(t.data)
        if t.kind == "BOOL":
            return Boolean(t.data)
        if t.kind == "ERR":
            return ErrorLit(t.data)
        raise ParseError(_("arrays may only contain constants"), t.pos)


def _is_reference(node) -> bool:
    if isinstance(node, Paren):
        return _is_reference(node.expr)
    if isinstance(node, Binary):
        return node.op == " "
    return isinstance(node, (Ref, Area, Name, Union, StructRef, SpillRef))


def _swap_corners(first: int, last: int, first_abs: bool, last_abs: bool, keep_order: bool) -> bool:
    """keep_order keeps those with a relative corner."""
    return first > last and not (keep_order and not (first_abs and last_abs))


def _make_area(a: Ref, b: Ref, keep_order: bool = False) -> Area:
    top, ta, bottom, ba = a.row, a.row_abs, b.row, b.row_abs
    if _swap_corners(top, bottom, ta, ba, keep_order):
        top, ta, bottom, ba = bottom, ba, top, ta
    left, la, right, ra = a.col, a.col_abs, b.col, b.col_abs
    if _swap_corners(left, right, la, ra, keep_order):
        left, la, right, ra = right, ra, left, la
    return Area(a.sheet, top, left, bottom, right, ta, la, ba, ra, "cells", a.sheet_end, a.book)


def parse_formula(text: str, loc: NumberLocale = CANONICAL, keep_order: bool = False):
    """Parse a formula written in the conventions of `loc`; '=' is optional. keep_order:
    keep relative corners as written (stored name targets)."""
    text = text.removeprefix("=")
    if not text.strip():
        raise ParseError(_("empty formula"), 0)
    return _Parser(text, loc, keep_order).parse()


# ---------------------------------------------------------------- printing

_LOOKS_LIKE_REF = re.compile(r"[A-Za-z]{1,3}\d+|R\d*C\d*", re.IGNORECASE)


def quote_sheet(name: str) -> str:
    if (
        _IDENT_RE.fullmatch(name)
        and not _LOOKS_LIKE_REF.fullmatch(name)
        and name.upper() not in ("TRUE", "FALSE")
    ):
        return name
    return "'" + name.replace("'", "''") + "'"


def _prefix(sheet: str | None, sheet_end: str | None = None, book: str | None = None) -> str:
    if sheet is None:
        return ""
    if book is not None:
        if re.fullmatch(_BOOK, f"[{book}]") and quote_sheet(sheet) == sheet:
            return f"[{book}]{sheet}!"
        return "'" + f"[{book}]{sheet}".replace("'", "''") + "'!"
    if sheet_end is None:
        return quote_sheet(sheet) + "!"
    if quote_sheet(sheet) == sheet and quote_sheet(sheet_end) == sheet_end:
        return f"{sheet}:{sheet_end}!"
    return "'" + f"{sheet}:{sheet_end}".replace("'", "''") + "'!"


def _cell(row: int, col: int, row_abs: bool, col_abs: bool) -> str:
    return f"{'$' if col_abs else ''}{col_name(col)}{'$' if row_abs else ''}{row + 1}"


def _lambda_parameters(args: tuple) -> tuple:
    """[x] among LAMBDA parameters is optional, not a table reference."""
    out = list(args)
    for i, a in enumerate(out[:-1]):
        if (
            isinstance(a, StructRef)
            and a.table is None
            and not a.items
            and a.first is not None
            and a.last is None
        ):
            out[i] = Optional(a.first)
    return tuple(out)


def _print_ref(node, file_form: bool = False) -> str:
    """Trim references as A1:.B2, in files as _xlfn._TRO_TRAILING(A1:B2)."""
    prefix = _prefix(node.sheet, node.sheet_end, node.book)
    if isinstance(node, Ref):
        return prefix + _cell(node.row, node.col, node.row_abs, node.col_abs)
    colon = ":" if file_form else ("." if node.trim_leading else "") + ":"
    colon += "." if node.trim_trailing and not file_form else ""
    if node.kind == "cols":
        text = (
            f"{prefix}{'$' if node.left_abs else ''}{col_name(node.left)}{colon}"
            f"{'$' if node.right_abs else ''}{col_name(node.right)}"
        )
    elif node.kind == "rows":
        text = (
            f"{prefix}{'$' if node.top_abs else ''}{node.top + 1}{colon}"
            f"{'$' if node.bottom_abs else ''}{node.bottom + 1}"
        )
    else:
        text = (
            prefix
            + _cell(node.top, node.left, node.top_abs, node.left_abs)
            + colon
            + _cell(node.bottom, node.right, node.bottom_abs, node.right_abs)
        )
    if file_form and node.trim:
        return f"_xlfn.{_TRIM_NAMES[node.trim]}({text})"
    return text


def _binding_power(node) -> int:
    if isinstance(node, Binary):
        return _BINARY[node.op]
    if isinstance(node, Unary):
        return _POSTFIX_BP if node.op == "%" else _PREFIX_BP
    if isinstance(node, Single):
        return _PREFIX_BP
    return 100


def _escape(name: str) -> str:
    return "".join("'" + ch if ch in "[]#'" else ch for ch in name)


def _column(name: str) -> str:
    return "[" + _escape(name) + "]"


def _print_struct(node: StructRef, loc: NumberLocale, file_form: bool) -> str:
    """Short forms ([@Price], Table1[Price]) on screen, explicit (Table1[[#This Row],[Price]])
    in files, like Excel."""
    table = "" if (node.implicit and not file_form) or node.table is None else node.table
    sep = "," if file_form else loc.arg_sep
    cols = []
    if node.first is not None:
        cols = [_column(node.first) + (":" + _column(node.last) if node.last else "")]
    if node.items == ("#This Row",) and not file_form:
        if not cols:
            return table + "[@]"
        # after '@' even a space needs the inner brackets: [@[Unit Price]]
        simple = node.last is None and _STRUCT_PLAIN.fullmatch(node.first) and " " not in node.first
        return table + "[@" + (_escape(node.first) if simple else cols[0]) + "]"
    parts = ["[" + s + "]" for s in node.items] + cols
    if not parts:
        return table + "[]"
    if len(parts) == 1:
        if (
            node.first is not None
            and node.last is None
            and _STRUCT_PLAIN.fullmatch(node.first)
            and node.first.strip() == node.first
        ):
            return table + "[" + node.first + "]"
        if node.items:
            return table + "[" + node.items[0] + "]"
    return table + "[" + sep.join(parts) + "]"


def _print(node, loc: NumberLocale, file_form: bool = False) -> str:
    if isinstance(node, Number):
        return format_general(node.value).replace(".", loc.decimal)
    if isinstance(node, String):
        return '"' + node.value.replace('"', '""') + '"'
    if isinstance(node, Boolean):
        return "TRUE" if node.value else "FALSE"
    if isinstance(node, ErrorLit):
        return node.error.code
    if isinstance(node, Missing):
        return ""
    if isinstance(node, (Ref, Area)):
        return _print_ref(node, file_form)
    if isinstance(node, Name):
        return (quote_sheet(node.sheet) + "!" if node.sheet else "") + node.name
    if isinstance(node, StructRef):
        return _print_struct(node, loc, file_form)
    if isinstance(node, Optional):
        return f"[{node.name}]"
    # files store A1# and @ as functions (XlsxWriter adds the _xlfn. prefix)
    if isinstance(node, SpillRef):
        ref = (
            _print(node.ref, loc, file_form) if isinstance(node.ref, Name) else _print_ref(node.ref)
        )
        if file_form:
            return "ANCHORARRAY(" + ref + ")"
        return ref + "#"
    if isinstance(node, Single):
        inner = _print(node.expr, loc, file_form)
        if file_form:
            return "SINGLE(" + inner + ")"
        return "@" + (f"({inner})" if _binding_power(node.expr) < _PREFIX_BP else inner)
    if isinstance(node, Paren):
        return "(" + _print(node.expr, loc, file_form) + ")"
    if isinstance(node, Union):
        return "(" + loc.arg_sep.join(_print(a, loc, file_form) for a in node.items) + ")"
    if isinstance(node, ArrayLit):
        col_sep, row_sep = array_separators(loc)
        return (
            "{"
            + row_sep.join(
                col_sep.join(_print(e, loc, file_form) for e in row) for row in node.rows
            )
            + "}"
        )
    if isinstance(node, Call):
        name = "_xlfn." + node.name if file_form and node.name in _FILE_PREFIXED else node.name
        return name + "(" + loc.arg_sep.join(_print(a, loc, file_form) for a in node.args) + ")"
    if isinstance(node, Invoke):
        callee = _print(node.callee, loc, file_form)
        return callee + "(" + loc.arg_sep.join(_print(a, loc, file_form) for a in node.args) + ")"
    if isinstance(node, Unary):
        inner = _print(node.operand, loc, file_form)
        if node.op == "%":
            if _binding_power(node.operand) < _POSTFIX_BP:
                inner = f"({inner})"
            return inner + "%"
        if _binding_power(node.operand) < _PREFIX_BP:
            inner = f"({inner})"
        return node.op + inner
    if isinstance(node, Binary):
        bp = _BINARY[node.op]
        left, right = _print(node.left, loc, file_form), _print(node.right, loc, file_form)
        if _binding_power(node.left) < bp:
            left = f"({left})"
        if _binding_power(node.right) <= bp:
            right = f"({right})"
        return f"{left}{node.op}{right}"
    raise TypeError(f"cannot print {node!r}")


_FILE_PREFIXED = frozenset({"TRIMRANGE"})  # _xlfn. functions unknown to XlsxWriter


def to_formula(node, loc: NumberLocale = CANONICAL, file_form: bool = False) -> str:
    """AST -> formula text (with '=') in `loc` conventions; file_form: structured refs as
    Excel stores them."""
    return "=" + _print(node, loc, file_form)
