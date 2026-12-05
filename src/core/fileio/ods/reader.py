# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""OpenDocument spreadsheets (.ods) -> Workbook.

As for xlsx, what Exqui cannot hold is counted in an ImportReport; formulas
Exqui cannot calculate show the file's cached result.
"""

import datetime as dt
import io
import itertools
import re
import zipfile
from dataclasses import dataclass, replace

from ...base import dates
from ...base.address import MAX_COLS, MAX_ROWS, Range
from ...base.values import ERROR_CODES
from ...evaluation.functions import FUNCTIONS
from ...features import conditional_formatting, validation
from ...features.anchoring import anchored
from ...formula import to_formula
from ...formula.nodes import Ref, function_names
from ...formula.refshift import shift_for_copy
from ...model import merges
from ...model.drawing import Anchor, Drawing, Image, Marker
from ...model.format_rule import FORMAT_KEYS, THRESHOLD_KINDS, FormatRule, make_format
from ...model.hyperlink import Hyperlink
from ...model.names import is_valid_name, parse_definition
from ...model.notes import Note
from ...model.sheet import DEFAULT_STYLE, Sheet, Style
from ...model.validation_rule import ValidationRule
from ...model.workbook import Workbook
from ...text.formatting import GENERAL, canonical_number
from ...text.userinput import literal_raw
from ...util.image_type import image_type
from .. import gfile
from ..xlsx_io import ImportReport
from . import charts, numbers
from . import formula as odf_formula
from .common import (
    MIMETYPE,
    AddressError,
    attr,
    element_text,
    length_pt,
    length_px,
    local_name,
    paragraphs_text,
    parse_range,
    q,
    split_addresses,
)


class OdsError(Exception):
    pass


def _parse_xml(data: bytes):
    try:
        from defusedxml.ElementTree import fromstring
    except ImportError:  # defusedxml is optional outside the Flatpak
        from xml.etree.ElementTree import fromstring
    return fromstring(data)


# longer runs of empty styled cells (or up to the sheet end): whole-line formatting
_MAX_STYLED_RUN = 100_000


# ------------------------------------------------------------------ styles


_FONT_WEIGHTS_BOLD = {"bold", "600", "700", "800", "900"}
_H_ALIGN = {"start": "left", "left": "left", "center": "center", "end": "right", "right": "right",
            "justify": "justify"}  # fmt: skip
_V_ALIGN = {"top": "top", "middle": "center", "bottom": "bottom"}


_LINES = frozenset(
    ("solid", "dashed", "dotted", "double", "dash-dot", "dash-dot-dot", "fine-dashed", "groove",
     "ridge", "inset", "outset", "wave", "double-thin")
)  # fmt: skip


def _border(spec: str | None) -> str | None:
    """'0.74pt solid #000000' -> Exqui border spec; None for none/hidden."""
    if not spec or spec.strip() in ("none", "hidden"):
        return None
    width, line, color = 0.75, "solid", None
    for part in spec.split():
        if part.startswith("#"):
            color = part.lower()
        elif part in _LINES:
            line = part
        else:
            pt = length_pt(part)
            if pt is not None:
                width = pt
    if line in ("dashed", "dash-dot", "dash-dot-dot", "fine-dashed"):
        kind = "dashed"
    elif line == "dotted":
        kind = "dotted"
    elif line in ("double", "double-thin"):
        kind = "double"
    elif width < 1.25:
        kind = "thin"
    elif width < 2.25:
        kind = "medium"
    else:
        kind = "thick"
    if color in (None, "#000000"):
        return kind
    return f"{kind} {color}"


class _Styles:
    """Styles of styles.xml and content.xml."""

    def __init__(self, roots, report: ImportReport):
        self.report = report
        self.cell: dict = {}  # name -> element (named and automatic)
        self.other: dict = {}  # column/row/table/graphic styles
        self.data: dict = {}
        self.fonts: dict[str, str] = {}
        self.default_cell = None  # style:default-style family table-cell
        for root in roots:
            for el in root.iter():
                tag = el.tag
                if tag == q("style:style"):
                    name = attr(el, "style:name")
                    if attr(el, "style:family") == "table-cell":
                        self.cell[name] = el
                        # conditional formats use display names
                        self.cell.setdefault(attr(el, "style:display-name") or name, el)
                    else:
                        self.other[name] = el
                elif tag == q("style:default-style") and attr(el, "style:family") == "table-cell":
                    self.default_cell = el
                elif tag == q("style:font-face"):
                    family = attr(el, "svg:font-family") or attr(el, "style:name") or ""
                    self.fonts[attr(el, "style:name")] = family.strip("'\"")
                elif numbers.is_data_style(el):
                    self.data[attr(el, "style:name")] = el
        self._props: dict = {}
        self._styles: dict = {}
        base = self.props("Default")
        default = self._own_props(self.default_cell) if self.default_cell is not None else {}
        self.default_font = base.get("font", default.get("font"))
        self.default_size = base.get("font_size", default.get("font_size"))

    def _own_props(self, el) -> dict:
        out: dict = {}
        data_style = attr(el, "style:data-style-name")
        if data_style:
            out["number_format"] = numbers.to_code(data_style, self.data)
        cell = el.find(q("style:table-cell-properties"))
        if cell is not None:
            bg = attr(cell, "fo:background-color")
            if bg is not None:
                out["bg"] = None if bg == "transparent" else bg.lower()
            border = attr(cell, "fo:border")
            for side in ("top", "bottom", "left", "right"):
                spec = attr(cell, f"fo:border-{side}", border)
                if spec is not None:
                    out[f"border_{side}"] = _border(spec)
            for key, flag in (("style:diagonal-tl-br", "diagonal_down"),
                              ("style:diagonal-bl-tr", "diagonal_up")):  # fmt: skip
                spec = attr(cell, key)
                if spec is not None:
                    line = _border(spec)
                    out[flag] = line is not None
                    if line is not None:
                        out["border_diagonal"] = line
            valign = attr(cell, "style:vertical-align")
            if valign is not None:
                out["valign"] = _V_ALIGN.get(valign, "center")
            wrap = attr(cell, "fo:wrap-option")
            if wrap is not None:
                out["wrap"] = wrap == "wrap"
            protect = attr(cell, "style:cell-protect")
            if protect is not None:
                out["locked"] = protect != "none"
            source = attr(cell, "style:text-align-source")
            if source == "value-type":
                out["align"] = "general"
            if attr(cell, "style:rotation-angle") not in (None, "0"):
                self.report.add(_("rotated text"))
        para = el.find(q("style:paragraph-properties"))
        if para is not None:
            align = attr(para, "fo:text-align")
            by_value = cell is not None and attr(cell, "style:text-align-source") == "value-type"
            if align is not None and not by_value:
                out["align"] = _H_ALIGN.get(align, "general")
        text = el.find(q("style:text-properties"))
        if text is not None:
            weight = attr(text, "fo:font-weight")
            if weight is not None:
                out["bold"] = weight in _FONT_WEIGHTS_BOLD
            italic = attr(text, "fo:font-style")
            if italic is not None:
                out["italic"] = italic in ("italic", "oblique")
            underline = attr(text, "style:text-underline-style")
            if underline is not None:
                out["underline"] = underline != "none"
            strike = attr(text, "style:text-line-through-style")
            if strike is not None:
                out["strikethrough"] = strike != "none"
            if attr(text, "style:use-window-font-color") == "true":
                out["fg"] = None
            color = attr(text, "fo:color")
            if color is not None and attr(text, "style:use-window-font-color") != "true":
                out["fg"] = color.lower()
            font = attr(text, "style:font-name")
            family = self.fonts.get(font, font) if font else attr(text, "fo:font-family")
            if family:
                out["font"] = family.strip("'\"")
            size = length_pt(attr(text, "fo:font-size"))
            if size:
                out["font_size"] = size
        return out

    def props(self, name: str | None, depth: int = 0) -> dict:
        """Cell style properties, inherited ones included."""
        if name is None or depth > 20:
            return {}
        if name in self._props:
            return self._props[name]
        el = self.cell.get(name)
        if el is None:
            return {}
        out = dict(self.props(attr(el, "style:parent-style-name"), depth + 1))
        own = self._own_props(el)
        if name == "Default":
            # Excel's bottom alignment, kept by LibreOffice
            own.pop("valign", None)
        out.update(own)
        self._props[name] = out
        return out

    def style(self, name: str | None) -> Style:
        if name in self._styles:
            return self._styles[name]
        p = self.props(name)
        fg = p.get("fg")
        if fg == "#000000":
            fg = None  # automatic: readable in dark mode
        font = p.get("font")
        size = p.get("font_size")
        style = Style(
            bold=p.get("bold", False),
            italic=p.get("italic", False),
            underline=p.get("underline", False),
            strikethrough=p.get("strikethrough", False),
            align=p.get("align", "general"),
            valign=p.get("valign", "center"),
            wrap=p.get("wrap", False),
            font=None if not font or font == self.default_font else font,
            font_size=None if not size or size == self.default_size else size,
            number_format=p.get("number_format", GENERAL),
            fg=fg,
            bg=p.get("bg"),
            border_top=p.get("border_top"),
            border_bottom=p.get("border_bottom"),
            border_left=p.get("border_left"),
            border_right=p.get("border_right"),
            border_diagonal=p.get("border_diagonal"),
            diagonal_down=p.get("diagonal_down", False) and bool(p.get("border_diagonal")),
            diagonal_up=p.get("diagonal_up", False) and bool(p.get("border_diagonal")),
            locked=False if p.get("locked") is False else None,
        )
        if not style.diagonal_down and not style.diagonal_up and style.border_diagonal:
            style = style.with_(border_diagonal=None)
        self._styles[name] = style
        return style

    def format_changes(self, name: str) -> dict:
        """Conditional format from a named style's own properties."""
        el = self.cell.get(name)
        if el is None:
            return {}
        own = self._own_props(el)
        return {k: own[k] for k in FORMAT_KEYS if own.get(k)}

    def other_prop(self, name: str | None, kind: str, key: str):
        el = self.other.get(name or "")
        if el is None:
            return None
        props = el.find(q(f"style:{kind}-properties"))
        return None if props is None else attr(props, key)


# ------------------------------------------------------------------ values

_DURATION = re.compile(
    r"(?P<sign>-)?P(?:(?P<d>\d+(?:\.\d+)?)D)?(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<m>\d+(?:\.\d+)?)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)


def _date_serial(text: str) -> float | None:
    try:
        value = dt.datetime.fromisoformat(text.strip().rstrip("Z"))
    except ValueError:
        try:
            value = dt.datetime.combine(dt.date.fromisoformat(text.strip()[:10]), dt.time())
        except ValueError:
            return None
    return dates.to_serial(value.replace(tzinfo=None))


def _time_fraction(text: str) -> float | None:
    m = _DURATION.match(text.strip())
    if m is None:
        return None
    seconds = sum(
        float(m.group(key) or 0) * factor
        for key, factor in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1))
    )
    days = seconds / 86400
    return -days if m.group("sign") else days


@dataclass(slots=True)
class _Value:
    """Value as stored (cached result for formulas)."""

    kind: str  # "number", "bool", "string", "error", "empty"
    value: object = None
    fallback_format: str | None = None  # date/time/percent cells without such a style


def _cell_value(cell, text: str) -> _Value:
    calc_type = attr(cell, "calcext:value-type")
    kind = attr(cell, "office:value-type")
    if calc_type == "error":
        return _Value("error", ERROR_CODES.get(text.strip()) or ERROR_CODES["#VALUE!"])
    if kind in ("float", "currency"):
        try:
            return _Value("number", float(attr(cell, "office:value")))
        except TypeError, ValueError:
            return _Value("string", text)
    if kind == "percentage":
        try:
            return _Value("number", float(attr(cell, "office:value")), "0%")
        except TypeError, ValueError:
            return _Value("string", text)
    if kind == "date":
        serial = _date_serial(attr(cell, "office:date-value") or "")
        if serial is not None:
            whole = serial == int(serial)
            return _Value("number", serial, "yyyy-mm-dd" if whole else "yyyy-mm-dd hh:mm:ss")
    if kind == "time":
        fraction = _time_fraction(attr(cell, "office:time-value") or "")
        if fraction is not None:
            return _Value("number", fraction, "[hh]:mm:ss" if abs(fraction) >= 1 else "hh:mm:ss")
    if kind == "boolean":
        return _Value("bool", (attr(cell, "office:boolean-value") or "").lower() == "true")
    if kind == "string":
        return _Value("string", attr(cell, "office:string-value", text))
    if kind is None and text:
        return _Value("string", text)
    return _Value("empty")


def _value_raw(v: _Value) -> tuple[str, object]:
    """(raw, value) of a constant."""
    if v.kind == "number":
        return canonical_number(v.value), v.value
    if v.kind == "bool":
        return ("TRUE" if v.value else "FALSE"), v.value
    if v.kind == "error":
        return "=" + v.value.code, Workbook._PARSE
    text = str(v.value or "")
    return literal_raw(text), text


def _fallback(v: _Value):
    if v.kind in ("number", "bool", "error"):
        return v.value
    if v.kind == "string":
        return v.value
    return None


# ------------------------------------------------------------- workbook


@dataclass(slots=True)
class _Frame:
    element: object
    row: int
    col: int
    in_cell: bool  # anchored to (row, col); else absolute on the sheet


class _Reader:
    def __init__(self, archive: zipfile.ZipFile, report: ImportReport, progress, cancellable):
        self.archive = archive
        self.report = report
        self.progress = progress
        self.cancellable = cancellable
        self.names = set(archive.namelist())
        self.content = _parse_xml(archive.read("content.xml"))
        self.styles_root = self._part("styles.xml")
        self.settings = self._part("settings.xml")
        self.styles = _Styles(
            [r for r in (self.styles_root, self.content) if r is not None], report
        )
        self.wb = Workbook()
        self.validations: dict[str, list] = {}  # name -> [(sheet, row, col, count, rows)]
        self.done_rows = 0
        self.total_rows = 1
        self.defined_names = {
            (attr(el, "table:name") or "").casefold()
            for el in self.content.iter()
            if el.tag in (q("table:named-range"), q("table:named-expression"))
        }

    def _part(self, name: str):
        return _parse_xml(self.archive.read(name)) if name in self.names else None

    # -------------------------------------------------------------- driver

    def read(self) -> Workbook:
        body = self.content.find(f"{q('office:body')}/{q('office:spreadsheet')}")
        if body is None:
            raise OdsError(_("the file is not a spreadsheet"))
        tables = body.findall(q("table:table"))
        if not tables:
            raise OdsError(_("the workbook contains no sheets"))
        self.total_rows = max(1, sum(1 for t in tables for _row in t.iter(q("table:table-row"))))
        self._report_spreadsheet(body)
        pending_names = []
        for table in tables:
            sheet = self._read_table(table)
            if sheet is None:
                continue
            local = table.find(q("table:named-expressions"))
            if local is not None:
                pending_names.append((sheet, local))
        self._read_validations(body)
        self._read_names(body.find(q("table:named-expressions")), None)
        for sheet, local in pending_names:
            self._read_names(local, sheet)
        self._read_settings()
        self.wb.ensure_visible_sheet()
        if self.progress is not None:
            self.progress(1.0)
        return self.wb

    def _report_spreadsheet(self, body) -> None:
        if any(
            r.find(q("table:filter")) is not None
            or attr(r, "table:display-filter-buttons") == "true"
            for r in body.iter(q("table:database-range"))
        ):
            self.report.add(_("filters"))
        pilots = body.find(q("table:data-pilot-tables"))
        if pilots is not None:
            self.report.add(_("pivot tables (kept as values)"), len(pilots))
        if attr(body, "table:structure-protected") == "true":
            self.report.add(_("workbook protection"))

    def _row_done(self) -> None:
        self.done_rows += 1
        if self.done_rows % 500 == 0:
            gfile.raise_if_canceled(self.cancellable)
            if self.progress is not None:
                self.progress(min(0.99, self.done_rows / self.total_rows))

    # -------------------------------------------------------------- sheets

    def _read_table(self, table) -> Sheet | None:
        name = attr(table, "table:name") or self.wb.unique_sheet_name()
        if self.wb.sheet_by_name(name) is not None:
            name = self.wb.unique_sheet_name(name)
        sheet = Sheet(name)
        self.wb.insert_sheet(sheet, len(self.wb.sheets))
        style = attr(table, "table:style-name")
        if self.styles.other_prop(style, "table", "table:display") == "false":
            sheet.hidden = True
        if attr(table, "table:protected") == "true":
            self.report.add(_("sheet protection"))
        if table.find(q("table:scenario")) is not None:
            self.report.add(_("scenarios"))
        col_defaults = self._read_columns(table, sheet)
        frames: list[_Frame] = []
        shapes = table.find(q("table:shapes"))
        if shapes is not None:
            frames.extend(_Frame(el, 0, 0, False) for el in shapes)
        self._read_rows(table, sheet, col_defaults, frames)
        self._read_conditional(table, sheet)
        self._read_frames(sheet, frames)
        return sheet

    def _lines(self, table, tag: str, groups: tuple[str, ...]):
        """Column or row elements in order, also inside header/group elements."""
        for child in table:
            if child.tag == q(tag):
                yield child
            elif local_name(child.tag) in groups:
                yield from self._lines(child, tag, groups)

    def _read_columns(self, table, sheet: Sheet) -> list[tuple[int, int, str]]:
        """Sizes, hidden columns; returns (first, count, default cell style) runs."""
        sizes, hidden, defaults = [], set(), []
        col = 0
        groups = ("table-column-group", "table-header-columns", "table-columns")
        for el in self._lines(table, "table:table-column", groups):
            count = min(_repeat(el, "table:number-columns-repeated"), MAX_COLS - col)
            if count <= 0:
                break
            style = attr(el, "table:style-name")
            width = length_px(self.styles.other_prop(style, "table-column", "style:column-width"))
            if width is not None:
                sizes.append((col, count, round(width)))
            if attr(el, "table:visibility") in ("collapse", "filter"):
                hidden.update(range(col, col + count))
            default = attr(el, "table:default-cell-style-name")
            if default and default != "Default":
                defaults.append((col, count, default))
            col += count
        _apply_sizes(sheet.cols, sizes)
        sheet.cols.set_hidden(hidden)
        return defaults

    def _read_rows(self, table, sheet: Sheet, col_defaults, frames: list) -> None:
        row = 0
        sizes = []
        hidden = set()
        merged: list[Range] = []
        matrices: list[tuple[tuple[int, int], Range]] = []
        groups = ("table-row-group", "table-header-rows", "table-rows")
        whole_lines = 0
        for el in self._lines(table, "table:table-row", groups):
            self._row_done()
            count = min(_repeat(el, "table:number-rows-repeated"), MAX_ROWS - row)
            if count <= 0:
                break
            style = attr(el, "table:style-name")
            height = length_px(self.styles.other_prop(style, "table-row", "style:row-height"))
            if height is not None:
                sizes.append((row, count, round(height)))
            if attr(el, "table:visibility") in ("collapse", "filter") and count < MAX_ROWS // 2:
                hidden.update(range(row, row + count))
            row_default = attr(el, "table:default-cell-style-name")
            lines = _Lines(row, count, row_default, col_defaults)
            whole_lines += self._read_cells(el, sheet, lines, frames, merged, matrices)
            row += count
        _apply_sizes(sheet.rows, sizes)
        sheet.rows.set_hidden(hidden)
        sheet.merges = merges.cleaned(merged)
        if whole_lines:
            self.report.add(_("formatting of whole rows or columns"))

    def _read_cells(self, row_el, sheet, lines: _Lines, frames, merged, matrices) -> int:
        """Cells of a (repeated) row; returns the count of skipped whole-line formats."""
        col = 0
        skipped = 0
        row, row_count = lines.row, lines.count
        for cell in row_el:
            covered = cell.tag == q("table:covered-table-cell")
            if cell.tag != q("table:table-cell") and not covered:
                continue
            count = min(_repeat(cell, "table:number-columns-repeated"), MAX_COLS - col)
            if count <= 0:
                break
            if covered:
                col += count
                continue
            style_name = (
                attr(cell, "table:style-name")
                or lines.default
                or _column_default(lines.col_defaults, col)
            )
            style = self.styles.style(style_name) if style_name else DEFAULT_STYLE
            formula_text = attr(cell, "table:formula")
            paragraphs = [p for p in cell if p.tag in (q("text:p"), q("text:h"))]
            value = _cell_value(cell, "\n".join(element_text(p) for p in paragraphs))
            if value.fallback_format and style.number_format == GENERAL:
                style = style.with_(number_format=value.fallback_format)
            annotation = cell.find(q("office:annotation"))
            shapes = [el for el in cell if el.tag in _SHAPES]
            validation_name = attr(cell, "table:content-validation-name")
            span = (
                _repeat(cell, "table:number-rows-spanned"),
                _repeat(cell, "table:number-columns-spanned"),
            )
            matrix = (
                _repeat(cell, "table:number-matrix-rows-spanned", 0),
                _repeat(cell, "table:number-matrix-columns-spanned", 0),
            )
            link = _link(paragraphs)
            plain = annotation is None and not shapes and not validation_name and link is None
            if formula_text is None and value.kind == "empty" and plain and span == (1, 1):
                if style != DEFAULT_STYLE:
                    whole = (
                        count * row_count > _MAX_STYLED_RUN
                        or col + count >= MAX_COLS
                        or row + row_count >= MAX_ROWS
                    )
                    if whole:
                        skipped += 1
                    else:
                        self._styled_blanks(sheet, row, row_count, col, count, style, matrices)
                col += count
                continue
            for r in range(row, row + row_count):
                for c in range(col, col + count):
                    self._put_cell(sheet, r, c, formula_text, value, style, matrices, matrix)
                    if annotation is not None:
                        sheet.notes[(r, c)] = _note(annotation)
                    if link is not None:
                        sheet.links[(r, c)] = link
                    if span != (1, 1):
                        bottom = min(MAX_ROWS - 1, r + span[0] - 1)
                        merged.append(Range(r, c, bottom, min(MAX_COLS - 1, c + span[1] - 1)))
                    if validation_name:
                        self.validations.setdefault(validation_name, []).append((sheet, r, c))
            frames.extend(_Frame(el, row, col, True) for el in shapes)
            col += count
        return skipped

    def _styled_blanks(self, sheet, row, row_count, col, count, style, matrices) -> None:
        for r in range(row, row + row_count):
            for c in range(col, col + count):
                if not _in_matrix(matrices, r, c):
                    self.wb.load_cell(sheet, r, c, "", style, None)

    def _put_cell(self, sheet, r, c, formula_text, value: _Value, style, matrices, matrix) -> None:
        """matrix: (rows, columns) of a matrix formula's result, (0, 0) for others."""
        wb = self.wb
        if formula_text is not None:
            dynamic = matrix != (0, 0)
            raw, tree, problem = odf_formula.read(formula_text, dynamic=dynamic)
            if tree is not None and problem is None and self._calls_unknown_functions(tree):
                problem = "functions"
            if dynamic and problem is None:
                bottom = min(MAX_ROWS - 1, r + max(1, matrix[0]) - 1)
                right = min(MAX_COLS - 1, c + max(1, matrix[1]) - 1)
                matrices.append(((r, c), Range(r, c, bottom, right)))
            if problem is None:
                wb.load_cell(sheet, r, c, raw, style, None, tree)
                return
            fallback = _fallback(value)
            if fallback is not None:
                self.report.add(_("formulas showing the file's last result (not recalculated)"))
            elif problem == "syntax":
                self.report.add(_("formulas with unsupported syntax"))
            elif problem == "links":
                self.report.add(_("formulas referring to other workbooks without their data"))
            else:
                self.report.add(_("formulas with unsupported functions"))
            if tree is not None:
                wb.load_cell(sheet, r, c, raw, style, None, tree, fallback)
            else:
                wb.load_cell(sheet, r, c, raw, style, fallback=fallback)
            return
        if _in_matrix(matrices, r, c):
            if style != DEFAULT_STYLE:
                wb.load_cell(sheet, r, c, "", style, None)
            return  # matrix result: Exqui spills it again
        if value.kind == "empty":
            if style != DEFAULT_STYLE:
                wb.load_cell(sheet, r, c, "", style, None)
            return
        raw, v = _value_raw(value)
        wb.load_cell(sheet, r, c, raw, style, v)

    def _calls_unknown_functions(self, tree) -> bool:
        """Defined names may hold LAMBDAs."""
        return any(
            name not in FUNCTIONS and name.casefold() not in self.defined_names
            for name in function_names(tree)
        )

    # ------------------------------------------------------------ drawings

    def _read_frames(self, sheet: Sheet, frames: list[_Frame]) -> None:
        drawings = []
        for frame in sorted(frames, key=lambda f: _int(attr(f.element, "draw:z-index"))):
            el = frame.element
            if el.tag != q("draw:frame"):
                self.report.add(_("shapes and drawings"))
                continue
            drawing = self._drawing(sheet, frame)
            if drawing is not None:
                drawings.append(drawing)
        sheet.drawings = drawings

    def _drawing(self, sheet: Sheet, frame: _Frame) -> Drawing | None:
        el = frame.element
        anchor = self._anchor(sheet, frame)
        if anchor is None:
            return None
        name = attr(el, "draw:name") or ""
        desc = el.find(q("svg:desc"))
        alt = (desc.text or "") if desc is not None else ""
        if attr(el, "draw:transform"):
            self.report.add(_("rotated pictures and charts (shown upright)"))
        obj = el.find(q("draw:object"))
        if obj is not None:
            href = (attr(obj, "xlink:href") or "").removeprefix("./").rstrip("/")
            content = f"{href}/content.xml"
            if content not in self.names:
                self.report.add(_("embedded objects other than charts"))
                return None
            styles = f"{href}/styles.xml"
            chart = charts.read(
                _parse_xml(self.archive.read(content)),
                _parse_xml(self.archive.read(styles)) if styles in self.names else None,
                self.report,
            )
            if chart is None:
                return None
            return Drawing(anchor, None, name, alt, chart)
        image = el.find(q("draw:image"))
        if image is None:
            self.report.add(_("embedded objects other than charts"))
            return None
        href = (attr(image, "xlink:href") or "").removeprefix("./")
        if href not in self.names:
            self.report.add(_("linked pictures (not embedded in the file)"))
            return None
        data = self.archive.read(href)
        ext = image_type(data)
        if ext is None:
            self.report.add(_("pictures in unsupported formats"))
            return None
        return Drawing(anchor, Image(data, ext), name, alt)

    def _anchor(self, sheet: Sheet, frame: _Frame) -> Anchor | None:
        el = frame.element
        x = length_px(attr(el, "svg:x")) or 0.0
        y = length_px(attr(el, "svg:y")) or 0.0
        w = length_px(attr(el, "svg:width")) or 0.0
        h = length_px(attr(el, "svg:height")) or 0.0
        if not frame.in_cell:
            return anchored(sheet, x, y, w, h, "fixed")
        dx = _offset(x, sheet.cols.position(frame.col), sheet.cols.stored_size(frame.col))
        dy = _offset(y, sheet.rows.position(frame.row), sheet.rows.stored_size(frame.row))
        start = Marker(frame.row, frame.col, dx, dy)
        end_address = attr(el, "table:end-cell-address")
        if end_address:
            try:
                end = parse_range(end_address)
            except AddressError:
                end = None
            if isinstance(end, Ref):
                ex = length_px(attr(el, "table:end-x")) or 0.0
                ey = length_px(attr(el, "table:end-y")) or 0.0
                return Anchor(start, Marker(end.row, end.col, ex, ey), None, "move_and_size")
        return Anchor(start, None, (w, h), "move")

    # --------------------------------------------------- conditional formats

    def _read_conditional(self, table, sheet: Sheet) -> None:
        container = table.find(q("calcext:conditional-formats"))
        if container is None:
            return
        rules = []
        for cf in container.findall(q("calcext:conditional-format")):
            ranges = _ranges(attr(cf, "calcext:target-range-address") or "")
            if not ranges:
                continue
            entries = list(cf)
            for entry in entries:
                rule = self._conditional_rule(entry, tuple(ranges))
                if rule is None:
                    continue
                if len(entries) > 1 and rule.kind != "scale":
                    rule = replace(rule, stop=True)  # LibreOffice applies the first match only
                rules.append(rule)
        sheet.conditional = rules

    def _conditional_rule(self, entry, ranges: tuple) -> FormatRule | None:
        name = local_name(entry.tag)
        if name == "color-scale":
            return self._color_scale(entry, ranges)
        if name != "condition":
            kinds = {
                "data-bar": _("data bars"),
                "icon-set": _("icon sets"),
                "date-is": _("date conditions"),
            }
            self.report.add(_("conditional formats: {kind}").format(kind=kinds.get(name, name)))
            return None
        fmt = make_format(
            **self.styles.format_changes(attr(entry, "calcext:apply-style-name") or "")
        )
        value = (attr(entry, "calcext:value") or "").strip()
        shift = _base_shift(attr(entry, "calcext:base-cell-address"), ranges[0])
        rule = None
        try:
            rule = _condition_rule(value, ranges, fmt, shift)
        except ValueError:
            rule = None
        if rule is None or not conditional_formatting.is_valid(rule):
            self.report.add(
                _("conditional formats: {kind}").format(kind=value.partition("(")[0] or "?")
            )
            return None
        return rule

    def _color_scale(self, entry, ranges: tuple) -> FormatRule | None:
        colors, stops = [], []
        for e in entry.findall(q("calcext:color-scale-entry")):
            colors.append((attr(e, "calcext:color") or "#ffffff").lower())
            kind = _SCALE_KINDS.get(attr(e, "calcext:type") or "")
            value = attr(e, "calcext:value") or ""
            if kind in ("min", "max"):
                stops.append((kind, ""))
            elif kind in THRESHOLD_KINDS:
                try:
                    stops.append((kind, canonical_number(float(value))))
                except ValueError:
                    kind = None
            if kind is None:
                self.report.add(_("color scales with formula thresholds (approximated)"))
                stops.append(("min", "") if not stops else ("max", ""))
        if len(colors) not in (2, 3):
            self.report.add(_("conditional formats: {kind}").format(kind=_("color scales")))
            return None
        rule = FormatRule(ranges, "scale", colors=tuple(colors))
        if tuple(stops) != rule.scale_thresholds():
            rule = replace(rule, thresholds=tuple(stops))
        return rule if conditional_formatting.is_valid(rule) else None

    # ------------------------------------------------------------ validation

    def _read_validations(self, body) -> None:
        container = body.find(q("table:content-validations"))
        if container is None:
            return
        by_name = {
            attr(v, "table:name"): v for v in container.findall(q("table:content-validation"))
        }
        per_sheet: dict = {}
        for name, cells in self.validations.items():
            element = by_name.get(name)
            if element is None:
                continue
            groups: dict = {}
            for sheet, r, c in cells:
                groups.setdefault(sheet, []).append((r, c))
            for sheet, positions in groups.items():
                rule = self._validation_rule(element, _cell_ranges(positions))
                if rule is not None:
                    per_sheet.setdefault(sheet, []).append(rule)
        for sheet, rules in per_sheet.items():
            sheet.validation = rules

    def _validation_rule(self, element, ranges: tuple) -> ValidationRule | None:
        condition = attr(element, "table:condition")
        shift = _base_shift(attr(element, "table:base-cell-address"), ranges[0])
        try:
            kind, operator, values = ("any", "between", ())
            if condition:
                kind, operator, values = _validation_condition(condition, shift)
        except ValueError:
            self.report.add(_("data validation (unsupported formulas)"))
            return None
        if kind is None:
            self.report.add(_("data validation (unsupported kind)"))
            return None
        help_el = element.find(q("table:help-message"))
        error_el = element.find(q("table:error-message"))
        message_type = attr(error_el, "table:message-type") if error_el is not None else None
        rule = ValidationRule(
            ranges,
            kind,
            operator,
            values,
            ignore_blank=attr(element, "table:allow-empty-cell", "true") == "true",
            dropdown=attr(element, "table:display-list", "unsorted") != "none",
            show_prompt=help_el is not None and attr(help_el, "table:display", "true") == "true",
            prompt_title=(attr(help_el, "table:title") or "") if help_el is not None else "",
            prompt=paragraphs_text(help_el) if help_el is not None else "",
            show_error=error_el is not None and attr(error_el, "table:display", "true") == "true",
            style=message_type if message_type in ("stop", "warning", "information") else "stop",
            error_title=(attr(error_el, "table:title") or "") if error_el is not None else "",
            error=paragraphs_text(error_el) if error_el is not None else "",
        )
        if not validation.is_valid(rule):
            self.report.add(_("data validation (unsupported formulas)"))
            return None
        return rule

    # ----------------------------------------------------------------- names

    def _read_names(self, container, scope: Sheet | None) -> None:
        if container is None:
            return
        for el in container:
            name = attr(el, "table:name") or ""
            base = _base_cell(attr(el, "table:base-cell-address"), self.wb)
            if el.tag == q("table:named-range"):
                text = attr(el, "table:cell-range-address") or ""
                try:
                    excel = to_formula(parse_range(split_addresses(text)[0]))[1:]
                except AddressError, IndexError:
                    excel = ""
            elif el.tag == q("table:named-expression"):
                try:
                    excel = odf_formula.to_excel(attr(el, "table:expression") or "")[1:]
                except odf_formula.FormulaSyntaxError:
                    excel = ""
            else:
                continue
            home = (
                base[0] if base is not None else (scope.name if scope else self.wb.sheets[0].name)
            )
            row, col = (base[1], base[2]) if base is not None else (0, 0)
            try:
                target = parse_definition(excel, home, row, col)
            except ValueError:
                target = None
            if target is None or not is_valid_name(name):
                self.report.add(_("names with unsupported definitions"))
                continue
            self.wb.define_name(name, target, scope, False, "")

    # -------------------------------------------------------------- settings

    def _read_settings(self) -> None:
        if self.settings is None:
            return
        tables = None
        for el in self.settings.iter(q("config:config-item-map-named")):
            if attr(el, "config:name") == "Tables":
                tables = el
                break
        if tables is None:
            return
        for entry in tables.findall(q("config:config-item-map-entry")):
            sheet = self.wb.sheet_by_name(attr(entry, "config:name") or "")
            if sheet is None or sheet.chart is not None:
                continue
            items = {
                attr(i, "config:name"): (i.text or "").strip()
                for i in entry.findall(q("config:config-item"))
            }
            if items.get("HorizontalSplitMode") == "2":
                sheet.freeze_cols = _int(items.get("HorizontalSplitPosition"))
            if items.get("VerticalSplitMode") == "2":
                sheet.freeze_rows = _int(items.get("VerticalSplitPosition"))


# ------------------------------------------------------------------ helpers


def _int(text: str | None) -> int:
    try:
        return max(0, int(text or 0))
    except ValueError:
        return 0


def _repeat(el, name: str, default: int = 1) -> int:
    value = attr(el, name)
    if value is None:
        return default
    try:
        return max(0, int(value))
    except ValueError:
        return default


@dataclass(slots=True)
class _Lines:
    """Row element being read."""

    row: int
    count: int
    default: str | None  # the row's default cell style
    col_defaults: list  # (first, count, style) of the columns


_SHAPES = frozenset(
    q("draw:" + name)
    for name in ("frame", "g", "custom-shape", "rect", "line", "ellipse", "connector", "polygon",
                 "polyline", "path", "circle", "caption", "control", "measure")
)  # fmt: skip


def _in_matrix(matrices, r: int, c: int) -> bool:
    """Inside a matrix result, not its formula cell."""
    return any(a != (r, c) and area.contains(r, c) for a, area in matrices)


def _offset(pos: float, start: float, size: float) -> float:
    """Offset in the anchor cell; other programs may write sheet positions."""
    if pos > size + 1 and 0 <= pos - start <= size + 1:
        return pos - start
    return max(0.0, pos)


def _column_default(col_defaults, col: int) -> str | None:
    for first, count, name in col_defaults:
        if first <= col < first + count:
            return name
    return None


def _apply_sizes(lines, runs: list[tuple[int, int, int]]) -> None:
    """Most common size as default, others per line."""
    if not runs:
        return
    totals: dict[int, int] = {}
    for _first, count, size in runs:
        totals[size] = totals.get(size, 0) + count
    default = max(totals, key=lambda s: totals[s])
    lines.set_default(max(1, default))
    for first, count, size in runs:
        if size == default:
            continue
        for i in range(first, min(first + count, lines.count)):
            lines.set_size(i, max(1, size))


def _note(annotation) -> Note:
    creator = annotation.find(q("dc:creator"))
    author = (creator.text or "").strip() if creator is not None else ""
    return Note(paragraphs_text(annotation), author, attr(annotation, "office:display") == "true")


def _link(paragraphs) -> Hyperlink | None:
    for p in paragraphs:
        for a in p.iter(q("text:a")):
            href = attr(a, "xlink:href") or ""
            if not href:
                continue
            return Hyperlink(_link_target(href), attr(a, "office:title") or "")
    return None


def _link_target(href: str) -> str:
    """'#Sheet 2.A1' (ODF) -> "#'Sheet 2'!A1" (Excel's HYPERLINK form)."""
    if not href.startswith("#"):
        return href
    try:
        node = parse_range(href[1:])
    except AddressError:
        return href
    return "#" + to_formula(node)[1:]


def _ranges(text: str) -> list[Range]:
    out = []
    for part in split_addresses(text):
        try:
            node = parse_range(part)
        except AddressError:
            continue
        if isinstance(node, Ref):
            out.append(Range.cell(node.row, node.col))
        else:
            out.append(node.range)
    return out


def _cell_ranges(positions: list[tuple[int, int]]) -> tuple[Range, ...]:
    """Ranges covering the cells: column runs per row, extended down while equal."""
    by_row: dict[int, set[int]] = {}
    for r, c in positions:
        by_row.setdefault(r, set()).add(c)
    out: list[Range] = []
    open_: dict[tuple[int, int], Range] = {}  # column run -> range reaching the last row
    for r in sorted(by_row):
        cols = sorted(by_row[r])
        runs, start = [], cols[0]
        for prev, cur in itertools.pairwise(cols):
            if cur != prev + 1:
                runs.append((start, prev))
                start = cur
        runs.append((start, cols[-1]))
        current = {}
        for run in runs:
            prev = open_.pop(run, None)
            if prev is not None and prev.bottom == r - 1:
                current[run] = Range(prev.top, prev.left, r, prev.right)
            else:
                if prev is not None:
                    out.append(prev)
                current[run] = Range(r, run[0], r, run[1])
        out.extend(open_.values())  # runs that stopped
        open_ = current
    out.extend(open_.values())
    return tuple(sorted(out, key=lambda g: (g.top, g.left)))


def _base_cell(text: str | None, wb: Workbook) -> tuple[str, int, int] | None:
    if not text:
        return None
    try:
        node = parse_range(text)
    except AddressError:
        return None
    if not isinstance(node, Ref) or node.sheet is None:
        return None
    sheet = wb.sheet_by_name(node.sheet)
    return (sheet.name if sheet is not None else node.sheet), node.row, node.col


def _base_shift(text: str | None, first: Range) -> tuple[int, int]:
    """(rows, cols) from a rule's base cell to the top-left of its first range."""
    if not text:
        return 0, 0
    try:
        node = parse_range(text)
    except AddressError:
        return 0, 0
    if not isinstance(node, Ref):
        return 0, 0
    return first.top - node.row, first.left - node.col


def _shifted(text: str, shift: tuple[int, int]) -> str:
    """Canonical text of an ODFF expression, relative references moved."""
    tree = odf_formula.read_expression(text)
    if shift != (0, 0):
        tree = shift_for_copy(tree, *shift)
    return to_formula(tree)[1:]


def _split_args(text: str) -> list[str]:
    """Top-level arguments split at ',' or ';'."""
    out, current, depth, quoted = [], [], 0, None
    for ch in text:
        if quoted:
            current.append(ch)
            if ch == quoted:
                quoted = None
            continue
        if ch in "\"'":
            quoted = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch in ",;" and depth == 0:
            out.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    out.append("".join(current).strip())
    return out


def _call(text: str, name: str) -> list[str] | None:
    """Arguments of name(...) spanning all of text, else None."""
    text = text.strip()
    if not text.startswith(name + "(") or not text.endswith(")"):
        return None
    return _split_args(text[len(name) + 1 : -1])


_SCALE_KINDS = {
    "minimum": "min",
    "maximum": "max",
    "number": "num",
    "percent": "percent",
    "percentile": "percentile",
}
_COMPARE = re.compile(r"^(<=|>=|!=|<>|<|>|=)(.*)$", re.DOTALL)
_CF_TEXT = {
    "contains-text": "contains",
    "not-contains-text": "notContains",
    "begins-with": "beginsWith",
    "ends-with": "endsWith",
}


def _string_literal(text: str) -> str | None:
    text = text.strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        return text[1:-1].replace('""', '"')
    return None


def _condition_rule(value: str, ranges: tuple, fmt, shift) -> FormatRule | None:
    for name, operator in (("between", "between"), ("not-between", "notBetween")):
        args = _call(value, name)
        if args is not None and len(args) == 2:
            return FormatRule(
                ranges, "cell", operator, tuple(_shifted(a, shift) for a in args), fmt
            )
    args = _call(value, "formula-is")
    if args is not None and len(args) == 1:
        return FormatRule(ranges, "formula", "", (_shifted(args[0], shift),), fmt)
    for name, operator in _CF_TEXT.items():
        args = _call(value, name)
        if args is not None and len(args) == 1:
            literal = _string_literal(args[0])
            if literal is None:
                return None
            return FormatRule(ranges, "text", operator, (literal,), fmt)
    m = _COMPARE.match(value)
    if m is not None and m.group(2).strip():
        op = "<>" if m.group(1) == "!=" else m.group(1)
        return FormatRule(ranges, "cell", op, (_shifted(m.group(2), shift),), fmt)
    return None


_KIND_CHECKS = {
    "cell-content-is-whole-number()": "whole",
    "cell-content-is-decimal-number()": "decimal",
    "cell-content-is-date()": "date",
    "cell-content-is-time()": "time",
}


def _split_and(text: str) -> list[str]:
    """Split at ' and ' outside parentheses and strings."""
    parts, depth, quoted, start, i = [], 0, False, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and depth == 0 and text.startswith(" and ", i):
            parts.append(text[start:i].strip())
            i += 5
            start = i
            continue
        i += 1
    parts.append(text[start:].strip())
    return parts


def _validation_condition(condition: str, shift) -> tuple:
    """(kind or None if unsupported, operator, values); ValueError for bad formulas."""
    _space, body = odf_formula.strip_namespace(condition)
    parts = _split_and(body)
    kind = "decimal"
    if parts and parts[0] in _KIND_CHECKS:
        kind = _KIND_CHECKS[parts.pop(0)]
        if not parts:
            return kind, "between", ()
    if len(parts) != 1:
        return None, "", ()
    part = parts[0]
    args = _call(part, "cell-content-is-in-list")
    if args is not None:
        literals = [_string_literal(a) for a in args]
        if all(lit is not None for lit in literals):
            return "list", "between", ('"' + ",".join(literals) + '"',)
        if len(args) == 1:
            return "list", "between", (_shifted(args[0], shift),)
        return None, "", ()
    args = _call(part, "is-true-formula")
    if args is not None and len(args) == 1:
        return "custom", "between", (_shifted(args[0], shift),)
    subject = "cell-content"
    if part.startswith("cell-content-text-length"):
        kind, subject = "length", "cell-content-text-length"
    for name, operator in (("-is-between", "between"), ("-is-not-between", "notBetween")):
        args = _call(part, subject + name)
        if args is not None and len(args) == 2:
            return kind, operator, tuple(_shifted(a, shift) for a in args)
    if part.startswith(subject + "()"):
        m = _COMPARE.match(part[len(subject) + 2 :].strip())
        if m is not None:
            op = "<>" if m.group(1) == "!=" else m.group(1)
            return kind, op, (_shifted(m.group(2), shift),)
    return None, "", ()


# ------------------------------------------------------------------ entry


def load(target: gfile.Target, progress=None, cancellable=None) -> tuple[Workbook, ImportReport]:
    """Raises OdsError, OSError, gfile.Canceled (once `cancellable` is).
    progress(fraction) is called from the loading thread."""
    return load_data(gfile.read(target, cancellable)[0], progress, cancellable)


def load_data(data: bytes, progress=None, cancellable=None) -> tuple[Workbook, ImportReport]:
    """`load` for file contents already read."""
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise OdsError(_("the file is password-protected or not an OpenDocument spreadsheet"))
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise OdsError(_("the file is not an OpenDocument spreadsheet")) from e
    report = ImportReport()
    try:
        names = set(archive.namelist())
        if "mimetype" in names:
            mimetype = archive.read("mimetype").decode("ascii", "replace").strip()
            if mimetype != MIMETYPE and not mimetype.startswith(MIMETYPE):
                raise OdsError(_("the file is not an OpenDocument spreadsheet"))
        if "content.xml" not in names:
            raise OdsError(_("the file is not an OpenDocument spreadsheet"))
        manifest = "META-INF/manifest.xml"
        if manifest in names and b"encryption-data" in archive.read(manifest):
            raise OdsError(_("the file is password-protected, which is not supported"))
        if progress is not None:
            progress(0.0)
        try:
            wb = _Reader(archive, report, progress, cancellable).read()
        except gfile.Canceled:
            raise
        except OdsError:
            raise
        except (SyntaxError, ValueError, KeyError, zipfile.BadZipFile) as e:
            raise OdsError(str(e) or type(e).__name__) from e
    finally:
        archive.close()
    return wb, report
