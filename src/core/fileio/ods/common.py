# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Shared by the ODS reader and writer: namespaces, XML text, lengths, ODF addresses."""

import re
from xml.sax.saxutils import escape

from ...base.address import MAX_COLS, MAX_ROWS, col_index, col_name
from ...formula.nodes import Area, Ref

MIMETYPE = "application/vnd.oasis.opendocument.spreadsheet"
CHART_MIMETYPE = "application/vnd.oasis.opendocument.chart"

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "dc": "http://purl.org/dc/elements/1.1/",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "number": "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
    "chart": "urn:oasis:names:tc:opendocument:xmlns:chart:1.0",
    "config": "urn:oasis:names:tc:opendocument:xmlns:config:1.0",
    "of": "urn:oasis:names:tc:opendocument:xmlns:of:1.2",
    "calcext": "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0",
    "loext": "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0",
    "manifest": "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0",
    # LibreOffice resolves config:name="ooo:view-settings" as a QName: without
    # this declaration it ignores all view settings (frozen panes).
    "ooo": "http://openoffice.org/2004/office",
    # Prefix of formulas Exqui cannot parse
    "msoxl": "http://schemas.microsoft.com/office/excel/formula",
}

XMLNS = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in NS.items())


def q(name: str) -> str:
    """'table:table-cell' -> '{urn:…}table-cell'."""
    prefix, local = name.split(":", 1)
    return "{" + NS[prefix] + "}" + local


def attr(element, name: str, default=None):
    return element.get(q(name), default)


def local_name(tag: str) -> str:
    return tag.rpartition("}")[2]


# ------------------------------------------------------------------ XML out


def text(value: str) -> str:
    return escape(value)


def paragraphs(value: str) -> str:
    """text:p per line; spaces and tabs as text:s/text:tab."""
    return "".join(f"<text:p>{inline(line)}</text:p>" for line in value.split("\n"))


def _spaces(n: int) -> str:
    return f'<text:s text:c="{n}"/>' if n > 1 else "<text:s/>"


def inline(line: str) -> str:
    """Paragraph content of one line; tabs and repeated spaces as elements."""

    def run(m: re.Match) -> str:
        found = m.group()
        if found.startswith("\t"):
            return "<text:tab/>" * len(found)
        if m.start() == 0 or m.end() == len(line):
            return _spaces(len(found))
        return " " + _spaces(len(found) - 1)

    out, last = [], 0
    for m in re.finditer(r"\t+| {2,}|^ | $", line):
        out.append(escape(line[last : m.start()]))
        out.append(run(m))
        last = m.end()
    out.append(escape(line[last:]))
    return "".join(out)


# --------------------------------------------------------------- XML in


def element_text(element) -> str:
    """Text of text:p/text:h: text:s, text:tab, text:line-break expanded, spans flattened."""
    out = [element.text or ""]
    for child in element:
        name = local_name(child.tag)
        if name == "s":
            out.append(" " * int(child.get(q("text:c"), "1") or 1))
        elif name == "tab":
            out.append("\t")
        elif name == "line-break":
            out.append("\n")
        elif name in ("annotation", "annotation-end"):
            pass  # notes are read separately
        else:
            out.append(element_text(child))
        out.append(child.tail or "")
    return "".join(out)


def paragraphs_text(element) -> str:
    """Text of the text:p/text:h children, one per line."""
    return "\n".join(element_text(p) for p in element if p.tag in (q("text:p"), q("text:h")))


# ------------------------------------------------------------------ lengths

_PX_PER = {"in": 96.0, "cm": 96 / 2.54, "mm": 96 / 25.4, "pt": 96 / 72, "pc": 16.0, "px": 1.0}
_LENGTH = re.compile(r"\s*(-?\d*\.?\d+(?:[eE][+-]?\d+)?)\s*(in|cm|mm|pt|pc|px)?\s*$")


def length_px(value: str | None) -> float | None:
    """ODF length ("2.54cm", "10pt") in px at 96 dpi; None if unreadable."""
    if not value:
        return None
    m = _LENGTH.match(value)
    if m is None:
        return None
    return float(m.group(1)) * _PX_PER[m.group(2) or "px"]


def length_pt(value: str | None) -> float | None:
    px = length_px(value)
    return None if px is None else round(px * 72 / 96, 2)


def px_length(px: float) -> str:
    return f"{px / 96 * 2.54:.3f}cm"


def pt_length(pt: float) -> str:
    return f"{pt:g}pt"


# ---------------------------------------------------------------- addresses

_PART = re.compile(
    r"(?P<sheet_abs>\$)?(?P<sheet>'(?:[^']|'')*'|[^.'\s:\[\]$#][^.'\s:\[\]]*)?"
    r"\.(?:(?P<cell>(?P<ca>\$)?(?P<c>[A-Za-z]{1,3})(?P<ra>\$)?(?P<r>\d+))"
    r"|(?P<col>(?P<cola>\$)?(?P<cl>[A-Za-z]{1,3}))"
    r"|(?P<row>(?P<rowa>\$)?(?P<rw>\d+))"
    r"|(?P<err>#REF!))"
)


class AddressError(ValueError):
    """Address Exqui cannot represent (syntax, other file, outside the grid)."""


def _unquote(sheet: str | None) -> str | None:
    if sheet is None:
        return None
    if sheet.startswith("'"):
        return sheet[1:-1].replace("''", "'")
    return sheet


def _parse_part(text: str, pos: int) -> tuple[re.Match, int]:
    m = _PART.match(text, pos)
    if m is None:
        raise AddressError(text)
    return m, m.end()


def parse_range(text: str):
    """ODF address -> Ref or Area (sheet None if absent); AddressError also for #REF!."""
    text = text.strip()
    if "#" in text.replace("#REF!", ""):
        raise AddressError(text)  # 'file:///…'#Sheet.A1: another document
    first, pos = _parse_part(text, 0)
    if pos == len(text):
        if first.group("err") or not first.group("cell"):
            raise AddressError(text)
        return _ref(first)
    if text[pos] != ":":
        raise AddressError(text)
    second, end = _parse_part(text, pos + 1)
    if end != len(text) or first.group("err") or second.group("err"):
        raise AddressError(text)
    return _area(first, second)


def _ref(m: re.Match) -> Ref:
    row, col = int(m.group("r")) - 1, col_index(m.group("c"))
    if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
        raise AddressError(m.group())
    return Ref(_unquote(m.group("sheet")), row, col, bool(m.group("ra")), bool(m.group("ca")))


def _area(a: re.Match, b: re.Match) -> Area:
    sheet = _unquote(a.group("sheet"))
    end_sheet = _unquote(b.group("sheet"))
    sheet_end = end_sheet if end_sheet is not None and end_sheet != sheet else None
    if sheet is None and sheet_end is not None:
        raise AddressError(a.group() + ":" + b.group())
    if a.group("cell") and b.group("cell"):
        first, last = _ref(a), _ref(b)
        top, bottom = sorted((first.row, last.row))
        left, right = sorted((first.col, last.col))
        top_abs, bottom_abs = (
            (first.row_abs, last.row_abs)
            if first.row <= last.row
            else (last.row_abs, first.row_abs)
        )
        left_abs, right_abs = (
            (first.col_abs, last.col_abs)
            if first.col <= last.col
            else (last.col_abs, first.col_abs)
        )
        return Area(
            sheet, top, left, bottom, right, top_abs, left_abs, bottom_abs, right_abs, "cells",
            sheet_end,
        )  # fmt: skip
    if a.group("col") and b.group("col"):
        c1, c2 = col_index(a.group("cl")), col_index(b.group("cl"))
        if max(c1, c2) >= MAX_COLS:
            raise AddressError(a.group())
        (c1, a1), (c2, a2) = sorted(((c1, bool(a.group("cola"))), (c2, bool(b.group("cola")))))
        return Area(sheet, 0, c1, MAX_ROWS - 1, c2, True, a1, True, a2, "cols", sheet_end)
    if a.group("row") and b.group("row"):
        r1, r2 = int(a.group("rw")) - 1, int(b.group("rw")) - 1
        if not (0 <= min(r1, r2) and max(r1, r2) < MAX_ROWS):
            raise AddressError(a.group())
        (r1, a1), (r2, a2) = sorted(((r1, bool(a.group("rowa"))), (r2, bool(b.group("rowa")))))
        return Area(sheet, r1, 0, r2, MAX_COLS - 1, a1, True, a2, True, "rows", sheet_end)
    raise AddressError(a.group() + ":" + b.group())


def split_addresses(text: str) -> list[str]:
    """Quoted sheet names may contain spaces."""
    out, current, quoted = [], [], False
    for ch in text:
        if ch == "'":
            quoted = not quoted
        if ch.isspace() and not quoted:
            if current:
                out.append("".join(current))
                current = []
            continue
        current.append(ch)
    if current:
        out.append("".join(current))
    return out


_PLAIN_SHEET = re.compile(r"[A-Za-z_À-￿][\w]*")


def quote_sheet(name: str) -> str:
    if _PLAIN_SHEET.fullmatch(name):
        return name
    return "'" + name.replace("'", "''") + "'"


def cell_text(row: int, col: int, row_abs: bool = False, col_abs: bool = False) -> str:
    return f"{'$' if col_abs else ''}{col_name(col)}{'$' if row_abs else ''}{row + 1}"


def address(node, sheet: str | None = None, sheet_abs: bool = True) -> str:
    """ODF address of a Ref or Area; `sheet` for nodes without one (None: '.A1')."""
    name = node.sheet if node.sheet is not None else sheet
    prefix = ("$" if sheet_abs else "") + quote_sheet(name) if name is not None else ""
    if isinstance(node, Ref):
        return f"{prefix}.{cell_text(node.row, node.col, node.row_abs, node.col_abs)}"
    end_prefix = quote_sheet(node.sheet_end) if node.sheet_end is not None else ""
    if node.kind == "cols":
        a = ("$" if node.left_abs else "") + col_name(node.left)
        b = ("$" if node.right_abs else "") + col_name(node.right)
        return f"{prefix}.{a}:{end_prefix}.{b}"
    if node.kind == "rows":
        a = ("$" if node.top_abs else "") + str(node.top + 1)
        b = ("$" if node.bottom_abs else "") + str(node.bottom + 1)
        return f"{prefix}.{a}:{end_prefix}.{b}"
    first = cell_text(node.top, node.left, node.top_abs, node.left_abs)
    last = cell_text(node.bottom, node.right, node.bottom_abs, node.right_abs)
    return f"{prefix}.{first}:{end_prefix}.{last}"


def range_address(sheet: str, rng, absolute: bool = False) -> str:
    """'S'.A1:'S'.B2 as LibreOffice writes ranges ('S'.A1 for one cell)."""
    s = quote_sheet(sheet)
    d = "$" if absolute else ""
    first = f"{d}{s}.{d}{col_name(rng.left)}{d}{rng.top + 1}"
    if rng.is_cell:
        return first
    return f"{first}:{d}{s}.{d}{col_name(rng.right)}{d}{rng.bottom + 1}"
