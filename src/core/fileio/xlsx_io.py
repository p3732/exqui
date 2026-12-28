# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""XLSX import (openpyxl) and export (XlsxWriter).

Import is lossy (skipped features counted in an ImportReport); export never
overwrites existing files.

Units: column widths are in max digit widths of the default font (7 px for
Calibri 11) incl. padding (OOXML formula); row heights in points
(px = pt·96/72). Excel's default column width is 64 px.
"""

import colorsys
import datetime as dt
import errno
import functools
import html
import importlib.util
import io
import ntpath
import os
import posixpath
import re
import zipfile
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import NamedTuple
from xml.sax.saxutils import escape, quoteattr

from ..base import dates
from ..base.address import MAX_COLS, MAX_ROWS, Range, cell_name, parse_cell
from ..base.values import ERROR_CODES, CellError, is_number, number_from_text
from ..evaluation.functions import FUNCTIONS
from ..features import (
    anchoring,
    chart_series,
    conditional_formatting,
    filters,
    pivots,
    scenarios,
    validation,
)
from ..formula import ParseError, legacy, parse_formula, to_formula
from ..formula.nodes import (
    Area,
    Call,
    Name,
    Optional,
    Ref,
    String,
    function_names,
    transform,
    walk,
)
from ..formula.parser import quote_sheet
from ..model import filter_state, merges, protection, tables
from ..model.borders import parse_border
from ..model.chart import AUTO, COMBINABLE, AxisScale, Chart, Series
from ..model.drawing import NO_CROP, Anchor, Drawing, Marker
from ..model.drawing import Image as DrawingImage
from ..model.external_book import ExternalBook, value_sheet
from ..model.filter_state import AutoFilter
from ..model.format_rule import THRESHOLD_KINDS, FormatRule, make_format
from ..model.hyperlink import Hyperlink
from ..model.names import all_names, is_valid_name, name_range, parse_definition
from ..model.notes import Note
from ..model.pivot_table import PivotTable
from ..model.scenario import Scenario
from ..model.sheet import DEFAULT_STYLE, Sheet, Style
from ..model.validation_rule import Severity, ValidationRule
from ..model.workbook import Workbook
from ..text.formatting import GENERAL, canonical_number, parse_input
from ..text.userinput import literal_raw
from ..util import regression
from ..util.image_type import image_type
from . import gfile

XLSX_EXTENSIONS = (".xlsx", ".xlsm")

# picture formats XlsxWriter can write
XLSX_PICTURE_TYPES = ("png", "jpeg", "gif", "bmp")

# Excel prefixes: newer functions (_xlfn., _xlws.), LET/LAMBDA params (_xlpm.)
_FUTURE_PREFIX = re.compile(r"_xl(?:fn|ws|pm)\.", re.IGNORECASE)

_H_ALIGN = {
    "general": "general",
    "left": "left",
    "center": "center",
    "right": "right",
    "justify": "justify",
    "fill": "left",
    "centerContinuous": "center",
    "distributed": "justify",
}
_V_ALIGN = {
    "top": "top",
    "center": "center",
    "bottom": "bottom",
    "justify": "center",
    "distributed": "center",
}


def can_import() -> bool:
    return importlib.util.find_spec("openpyxl") is not None


def can_export() -> bool:
    return importlib.util.find_spec("xlsxwriter") is not None


class XlsxError(Exception):
    pass


@dataclass
class ImportReport:
    """Skipped content: feature -> count."""

    skipped: Counter = field(default_factory=Counter)

    def add(self, what: str, n: int = 1) -> None:
        if n:
            self.skipped[what] += n

    def __bool__(self) -> bool:
        return bool(self.skipped)

    def summary(self) -> str:
        return ", ".join(f"{what} ({n})" for what, n in self.skipped.most_common())


# ------------------------------------------------------------------ units

MAX_DIGIT_WIDTH = 7  # px, Calibri 11 at 96 dpi
EXCEL_DEFAULT_COL_PX = 64


def width_to_px(width: float) -> int:
    """File column width -> px (ECMA-376, 18.3.1.13)."""
    mdw = MAX_DIGIT_WIDTH
    return max(1, int(((256 * width + int(128 / mdw)) / 256) * mdw))


def points_to_px(points: float) -> int:
    return max(1, round(points * 96 / 72))


def px_to_points(px: int) -> float:
    return px * 72 / 96


# ----------------------------------------------------------------- import


def _text_raw(text: str) -> str:
    """Raw for a string cell, kept text even if it looks like a number."""
    first = text[:1]
    if first.isalpha() and text.upper() not in ("TRUE", "FALSE"):
        return text  # fast path: cannot be read as a number, date or formula
    parsed = parse_input(text)
    if parsed.kind == "value" and parsed.value == text:
        return text
    return "'" + text


def _time_fraction(t: dt.time) -> float:
    return (t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6) / 86400


_THEME_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
# scheme order of style theme indices (dark/light swapped)
_THEME_ORDER = [
    "lt1",
    "dk1",
    "lt2",
    "dk2",
    "accent1",
    "accent2",
    "accent3",
    "accent4",
    "accent5",
    "accent6",
    "hlink",
    "folHlink",
]


def _parse_xml(xml):
    try:
        from defusedxml.ElementTree import fromstring
    except ImportError:  # defusedxml is optional outside the Flatpak
        from xml.etree.ElementTree import fromstring
    return fromstring(xml)


def _iterparse(source):
    """End events of an XML stream."""
    try:
        from defusedxml.ElementTree import iterparse
    except ImportError:  # defusedxml is optional outside the Flatpak
        from xml.etree.ElementTree import iterparse
    return iterparse(source, events=("end",))


def _theme_colors(book) -> list[str] | None:
    """Theme color scheme, indexed like style theme colors."""
    xml = getattr(book, "loaded_theme", None)
    if not xml:
        return None
    try:
        root = _parse_xml(xml)
    except Exception:
        return None
    scheme = root.find(f".//{_THEME_NS}clrScheme")
    if scheme is None:
        return None
    colors = {}
    for child in scheme:
        name = child.tag.replace(_THEME_NS, "")
        srgb = child.find(f"{_THEME_NS}srgbClr")
        system = child.find(f"{_THEME_NS}sysClr")
        if srgb is not None and srgb.get("val"):
            colors[name] = srgb.get("val")
        elif system is not None and system.get("lastClr"):
            colors[name] = system.get("lastClr")
    if not all(name in colors for name in _THEME_ORDER):
        return None
    return ["#" + colors[name].lower() for name in _THEME_ORDER]


def _apply_tint(hex_color: str, tint: float) -> str:
    """Excel tint: darken (tint < 0) or lighten (tint > 0) in HLS space."""

    if not tint:
        return hex_color
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = l * (1 + tint) if tint < 0 else l * (1 - tint) + tint
    r, g, b = colorsys.hls_to_rgb(h, min(1.0, max(0.0, l)), s)
    return "#{:02x}{:02x}{:02x}".format(*(round(v * 255) for v in (r, g, b)))


def _color(color, report: ImportReport, theme: list[str] | None = None) -> str | None:
    if color is None:
        return None
    kind = getattr(color, "type", None)
    if kind == "rgb" and isinstance(color.rgb, str) and len(color.rgb) in (6, 8):
        return "#" + color.rgb[-6:].lower()
    if kind == "indexed":
        from openpyxl.styles.colors import COLOR_INDEX

        index = color.indexed
        if isinstance(index, int) and 0 <= index < len(COLOR_INDEX) and index < 64:
            return "#" + COLOR_INDEX[index][-6:].lower()
        return None  # system foreground/background
    if kind == "theme":
        index = color.theme
        if theme is not None and isinstance(index, int) and 0 <= index < len(theme):
            return _apply_tint(theme[index], float(color.tint or 0))
        report.add(_("theme colors"))
    return None


# Excel border styles -> core.borders lines (lossy)
_BORDER_IN = {
    "thin": "thin",
    "medium": "medium",
    "thick": "thick",
    "double": "double",
    "dashed": "dashed",
    "dotted": "dotted",
    "hair": "dotted",
    "mediumDashed": "dashed",
    "dashDot": "dashed",
    "mediumDashDot": "dashed",
    "dashDotDot": "dashed",
    "mediumDashDotDot": "dashed",
    "slantDashDot": "dashed",
}
# XlsxWriter border indexes
_BORDER_OUT = {
    "thin": 1,
    "medium": 2,
    "dashed": 3,
    "dotted": 4,
    "thick": 5,
    "double": 6,
}


class _StyleReader:
    def __init__(self, book, report: ImportReport):
        self.report = report
        self.cache: dict = {}
        self.theme = _theme_colors(book)
        try:
            normal = book._fonts[0]  # font of the "Normal" style
            self.default_font, self.default_size = normal.name, float(normal.sz or 11)
        except AttributeError, IndexError, TypeError:
            self.default_font, self.default_size = "Calibri", 11.0

    def style(self, cell) -> Style:
        try:
            key = tuple(cell._style)
        except AttributeError, TypeError:
            key = None
        if key is not None and key in self.cache:
            return self.cache[key]
        style = self._convert(cell)
        if key is not None:
            self.cache[key] = style
        return style

    def _convert(self, cell) -> Style:
        font, fill, align = cell.font, cell.fill, cell.alignment
        color = font.color if font is not None else None
        fg = None if _automatic_color(color) else _color(color, self.report, self.theme)
        if fg == "#000000":
            fg = None  # automatic text color keeps dark mode readable
        bg = None
        if fill is not None and getattr(fill, "fill_type", None) == "solid":
            bg = _color(fill.fgColor, self.report, self.theme)
        elif fill is not None and getattr(fill, "fill_type", None) not in (
            None,
            "none",
        ):
            self.report.add(_("pattern and gradient fills"))
        name = font.name if font is not None else None
        size = float(font.sz) if font is not None and font.sz else None
        borders = self._borders(cell.border)
        if getattr(cell.protection, "hidden", False):
            self.report.add(_("hidden formulas (shown in Exqui)"))
        return Style(
            **_font_flags(font),
            align=_H_ALIGN.get(align.horizontal, "general") if align else "general",
            valign=_V_ALIGN.get(align.vertical, "center") if align else "center",
            wrap=bool(align and align.wrap_text),
            font=None if not name or name == self.default_font else name,
            font_size=None if not size or abs(size - self.default_size) < 0.01 else size,
            number_format=cell.number_format or GENERAL,
            fg=fg,
            bg=bg,
            # set per cell, against its row/column
            locked=None,
            **borders,
        )

    def _borders(self, border) -> dict:
        out = {}
        if border is None:
            return out
        for side in ("top", "bottom", "left", "right"):
            spec = self._border_spec(getattr(border, side, None))
            if spec is not None:
                out[f"border_{side}"] = spec
        # one line for both diagonals, each drawn if its flag is set
        spec = self._border_spec(getattr(border, "diagonal", None))
        down, up = (
            bool(getattr(border, "diagonalDown", False)),
            bool(getattr(border, "diagonalUp", False)),
        )
        if spec is not None and (down or up):
            out.update(border_diagonal=spec, diagonal_down=down, diagonal_up=up)
        return out

    def _border_spec(self, edge) -> str | None:
        line = _BORDER_IN.get(getattr(edge, "style", None))
        if line is None:
            return None
        color = _color(edge.color, self.report, self.theme)
        if _automatic_color(edge.color):
            color = None  # like the text color
        return line if color in (None, "#000000") else f"{line} {color}"


def _automatic_color(color) -> bool:
    """Theme color "text 1" without tint: Excel's automatic text color."""
    return getattr(color, "type", None) == "theme" and color.theme == 1 and not color.tint


def _font_flags(font) -> dict:
    """Style flags of an openpyxl Font (None: all off)."""
    return {
        "bold": bool(font and font.b),
        "italic": bool(font and font.i),
        "underline": bool(font and font.u not in (None, "none")),
        "strikethrough": bool(font and font.strike),
    }


@dataclass(frozen=True, slots=True)
class _FileNames:
    """Non-cell formula targets: casefolded defined names (calls of their
    LAMBDAs are not unknown functions), linked book names ([1] = books[0])."""

    known: frozenset = frozenset()
    books: tuple = ()


_NO_NAMES = _FileNames()


def _formula_raw(
    text: str, dynamic: bool = True, names: _FileNames = _NO_NAMES
) -> tuple[str, object, str | None]:
    """(raw, tree or None, problem why uncalculable or None). Non-dynamic
    formulas get '@' where Excel implicitly intersects."""
    text = _with_book_names(_FUTURE_PREFIX.sub("", text), names.books)
    try:
        tree = legacy.from_file(parse_formula(text), dynamic)
    except ParseError:
        return text, None, "syntax"
    raw = to_formula(tree)
    if any(isinstance(n, (Ref, Area)) and n.book and n.book.isdigit() for n in walk(tree)):
        return raw, tree, "links"  # [1]Sheet1!A1 without the file's link data
    callable_names = names.known | _local_names(tree)
    if any(
        name not in FUNCTIONS and name.casefold() not in callable_names
        for name in function_names(tree)
    ):
        return raw, tree, "functions"
    return raw, tree, None


@dataclass(slots=True)
class _Content:
    raw: str
    value: object = Workbook._PARSE  # known value (fast path) or parse raw
    formula: object = None
    problem: str | None = None  # formula Exqui cannot calculate
    spill: Range | None = None  # cells of an array formula's result in the file


def _number(x: float) -> _Content:
    return _Content(canonical_number(x), x)


def _ranges(cell_ranges) -> list[Range]:
    """Clipped to the sheet; ranges starting beyond it dropped."""
    return [
        Range(
            r.min_row - 1,
            r.min_col - 1,
            min(r.max_row, MAX_ROWS) - 1,
            min(r.max_col, MAX_COLS) - 1,
        )
        for r in cell_ranges
        if r.min_row <= MAX_ROWS and r.min_col <= MAX_COLS
    ]


def _serial(value) -> float | None:
    """Date/time/duration as serial number, else None."""
    if isinstance(value, (dt.datetime, dt.date)):
        return dates.to_serial(value)
    if isinstance(value, dt.time):
        return _time_fraction(value)
    if isinstance(value, dt.timedelta):
        return value.total_seconds() / 86400
    return None


def _cell_content(cell, report: ImportReport, names: _FileNames = _NO_NAMES) -> _Content | None:
    from openpyxl.worksheet.cell_range import CellRange
    from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

    value = cell.value
    if value is None:
        return None
    spill = None
    if isinstance(value, ArrayFormula):  # dynamic arrays and older array formulas
        found = _ranges([CellRange(value.ref)]) if value.ref else []
        spill = found[0] if found else None
        value = value.text or ""
    elif isinstance(value, DataTableFormula):
        report.add(_("data tables"))
        return None
    if (cell.data_type == "f" or isinstance(cell.value, ArrayFormula)) and isinstance(value, str):
        raw, tree, problem = _formula_raw(value, isinstance(cell.value, ArrayFormula), names)
        return _Content(raw, formula=tree, problem=problem, spill=spill)
    if cell.data_type == "e":
        if value in ERROR_CODES:
            return _Content("=" + value)  # parsed by the loader into an error literal
        return _Content(_text_raw(str(value)), str(value))
    if isinstance(value, bool):
        return _Content("TRUE" if value else "FALSE", value)
    if is_number(value):
        return _number(float(value))
    serial = _serial(value)
    if serial is not None:
        return _number(serial)
    text = str(value)
    return _Content(_text_raw(text), text) if text else None


# file comparison operators -> core
_XL_COMPARISONS = {
    "equal": "=",
    "notEqual": "<>",
    "greaterThan": ">",
    "greaterThanOrEqual": ">=",
    "lessThan": "<",
    "lessThanOrEqual": "<=",
}
_CF_OPERATORS = {**_XL_COMPARISONS, "between": "between", "notBetween": "notBetween"}
_CF_TEXT = {
    "containsText": "contains",
    "notContainsText": "notContains",
    "beginsWith": "beginsWith",
    "endsWith": "endsWith",
}


def _cf_kind_name(kind: str) -> str:
    names = {
        "dataBar": _("data bars"),
        "iconSet": _("icon sets"),
        "top10": _("top/bottom rules"),
        "aboveAverage": _("above/below average"),
        "duplicateValues": _("duplicate values"),
        "uniqueValues": _("unique values"),
        "timePeriod": _("dates occurring"),
        "containsBlanks": _("blank cells"),
        "notContainsBlanks": _("non-blank cells"),
        "containsErrors": _("errors"),
        "notContainsErrors": _("non-errors"),
    }
    return names.get(kind, kind)


def _canonical_formula(text: str) -> str:
    """Canonical text without '=' and _xlfn. prefixes."""
    text = _FUTURE_PREFIX.sub("", text)
    try:
        return to_formula(parse_formula(text))[1:]
    except ParseError:
        return text


def _cf_format(dxf, styles: _StyleReader) -> dict:
    out: dict = {}
    font = getattr(dxf, "font", None)
    if font is not None:
        out.update(_font_flags(font))
        out["fg"] = _color(font.color, styles.report, styles.theme)
    fill = getattr(dxf, "fill", None)
    if fill is not None:
        # differential fills keep the color in bgColor (sometimes fgColor)
        out["bg"] = _color(getattr(fill, "bgColor", None), styles.report, styles.theme) or _color(
            getattr(fill, "fgColor", None), styles.report, styles.theme
        )
    return out


def _conditional_rules(ws, styles: _StyleReader) -> list:
    """Highest priority first; unsupported kinds reported."""
    found = []
    for cf in ws.conditional_formatting:
        ranges = tuple(_ranges(cf.sqref.ranges))
        if not ranges:
            continue
        for rule in cf.rules:
            fmt = make_format(**_cf_format(rule.dxf, styles))
            kind = rule.type
            new = None
            if kind == "cellIs" and rule.operator in _CF_OPERATORS and rule.formula:
                new = FormatRule(
                    ranges,
                    "cell",
                    _CF_OPERATORS[rule.operator],
                    tuple(_canonical_formula(f) for f in rule.formula),
                    fmt,
                )
            elif kind == "expression" and rule.formula:
                new = FormatRule(ranges, "formula", "", (_canonical_formula(rule.formula[0]),), fmt)
            elif kind in _CF_TEXT and rule.text is not None:
                new = FormatRule(ranges, "text", _CF_TEXT[kind], (rule.text,), fmt)
            elif kind == "colorScale" and rule.colorScale is not None:
                colors = tuple(
                    _color(c, styles.report, styles.theme) or "#ffffff"
                    for c in rule.colorScale.color
                )
                if len(colors) in (2, 3):
                    stops = []
                    for v in rule.colorScale.cfvo:
                        if v.type in ("min", "max"):
                            stops.append((v.type, ""))
                        elif v.type in THRESHOLD_KINDS and _is_number(v.val):
                            stops.append((v.type, canonical_number(float(v.val))))
                        else:  # formula thresholds: shown as lowest/highest value
                            styles.report.add(
                                _("color scales with formula thresholds (approximated)")
                            )
                            stops.append(("min", "") if not stops else ("max", ""))
                    new = FormatRule(ranges, "scale", colors=colors)
                    if len(stops) == len(colors) and tuple(stops) != new.scale_thresholds():
                        new = replace(new, thresholds=tuple(stops))
            if new is None or not conditional_formatting.is_valid(new):
                styles.report.add(_("conditional formats: {kind}").format(kind=_cf_kind_name(kind)))
                continue
            if rule.stopIfTrue:
                new = replace(new, stop=True)
            found.append((rule.priority or 0, len(found), new))
    return [rule for _p, _i, rule in sorted(found, key=lambda t: (t[0], t[1]))]


def _note_author(author) -> str:
    """openpyxl reads an empty author as 'None'; threaded comment
    placeholders carry an id ('tc={…}')."""
    author = str(author or "")
    return "" if author == "None" or author.startswith("tc=") else author


_DV_KINDS = {
    None: "any",
    "whole": "whole",
    "decimal": "decimal",
    "list": "list",
    "date": "date",
    "time": "time",
    "textLength": "length",
    "custom": "custom",
}
_DV_OPERATORS = {None: "between", **_CF_OPERATORS}


def _validation_rules(ws, report: ImportReport) -> list:
    out = []
    for dv in ws.data_validations.dataValidation:
        # openpyxl's ranges are a set: top-left anchors relative refs
        # (unverified against Excel)
        ranges = tuple(sorted(_ranges(dv.sqref.ranges), key=lambda r: (r.top, r.left)))
        kind = _DV_KINDS.get(dv.type)
        if not ranges or kind is None or dv.operator not in _DV_OPERATORS:
            report.add(_("data validation (unsupported kind)"))
            continue
        values = tuple(_canonical_formula(f) for f in (dv.formula1, dv.formula2) if f is not None)
        rule = ValidationRule(
            ranges,
            kind,
            _DV_OPERATORS[dv.operator],
            values,
            ignore_blank=bool(dv.allow_blank),
            # the attribute's name is misleading: true hides the drop-down
            dropdown=not dv.showDropDown,
            show_prompt=bool(dv.showInputMessage),
            prompt_title=dv.promptTitle or "",
            prompt=dv.prompt or "",
            show_error=bool(dv.showErrorMessage),
            severity=dv.errorStyle if dv.errorStyle in Severity else Severity.STOP,
            error_title=dv.errorTitle or "",
            error=dv.error or "",
        )
        if not validation.is_valid(rule):
            report.add(_("data validation (unsupported formulas)"))
            continue
        out.append(rule)
    return out


def _tables(ws, report: ImportReport) -> list:
    out = []
    for item in ws.tables.values():
        try:
            rng = Range.parse(item.ref)
        except ValueError:
            report.add(_("tables (invalid range)"))
            continue
        columns = []
        for column in item.tableColumns:
            formula = getattr(column.calculatedColumnFormula, "attr_text", None) or ""
            columns.append(
                tables.Column(
                    str(column.name),
                    (
                        column.totalsRowFunction
                        if column.totalsRowFunction in tables.TOTAL_FUNCTIONS
                        else ""
                    ),
                    column.totalsRowLabel or "",
                    _canonical_formula(formula) if formula else "",
                )
            )
        style = item.tableStyleInfo
        table = tables.Table(
            name=item.displayName or item.name,
            range=rng,
            columns=tuple(columns),
            header=item.headerRowCount != 0,
            totals=bool(item.totalsRowCount),
            banded=bool(style.showRowStripes) if style is not None else True,
            style=(style.name if style is not None and style.name else tables.DEFAULT_STYLE),
            filter_buttons=item.autoFilter is not None,
            criteria=_criteria(item.autoFilter, report),
            sort=_sort(item.autoFilter, rng),
        )
        if not tables.is_valid(table):
            report.add(_("tables (inconsistent, imported as plain cells)"))
            continue
        out.append(table)
    return out


_XL_OPERATORS = {None: "=", **_XL_COMPARISONS}


def _condition(operator: str, value: str):
    """(operator, operands) of an Excel custom filter ("contains x" is = *x*)."""
    if operator in ("=", "<>") and value:
        inner = value.strip("*")
        if inner and "*" not in inner and "?" not in inner:
            if value == f"*{inner}*":
                return ("contains" if operator == "=" else "notContains"), (inner,)
            if operator == "=" and value == inner + "*":
                return "beginsWith", (inner,)
            if operator == "=" and value == "*" + inner:
                return "endsWith", (inner,)
    return operator, (value,)


def _criteria(autofilter, report: ImportReport) -> tuple:
    """core.filters criteria of an openpyxl AutoFilter."""
    out = []
    for column in getattr(autofilter, "filterColumn", None) or ():
        col = int(column.colId)
        if column.filters is not None:
            values = tuple(str(v) for v in (column.filters.filter or ()))
            if column.filters.blank:
                values += ("",)
            out.append(filter_state.Criterion(col, "values", values))
        elif column.top10 is not None:
            top = column.top10
            out.append(
                filter_state.Criterion(
                    col,
                    "top",
                    (),
                    "top" if top.top is not False else "bottom",
                    (canonical_number(float(top.val or 10)),),
                    bool(top.percent),
                )
            )
        elif column.customFilters is not None:
            custom = [
                (_XL_OPERATORS.get(f.operator, "="), str(f.val or ""))
                for f in column.customFilters.customFilter
            ]
            if (
                len(custom) == 2
                and column.customFilters._and
                and {custom[0][0], custom[1][0]} == {">=", "<="}
            ):
                lo = next(v for op, v in custom if op == ">=")
                hi = next(v for op, v in custom if op == "<=")
                out.append(filter_state.Criterion(col, "condition", (), "between", (lo, hi)))
                continue
            if len(custom) > 1:
                report.add(_("filters with two conditions (only the first is kept)"))
            if custom:
                operator, operands = _condition(*custom[0])
                out.append(filter_state.Criterion(col, "condition", (), operator, operands))
        else:
            report.add(_("filters of unsupported kinds (colors, dynamic dates)"))
    return tuple(out)


def _sort(autofilter, rng: Range):
    """(column, descending) of a single-column sort, else None."""
    state = getattr(autofilter, "sortState", None)
    conditions = getattr(state, "sortCondition", None) or []
    if len(conditions) != 1:
        return None
    try:
        col = Range.parse(str(conditions[0].ref)).left - rng.left
    except ValueError:
        return None
    return (col, bool(conditions[0].descending)) if col >= 0 else None


def _read_filters(ws, sheet, report: ImportReport) -> None:
    """Hidden rows in filtered areas become filtered rows (files store them
    as hidden)."""
    af = ws.auto_filter
    if af is not None and af.ref:
        try:
            rng = Range.parse(af.ref)
        except ValueError:
            rng = None
        if rng is not None:
            sheet.autofilter = AutoFilter(rng, _criteria(af, report), _sort(af, rng))
    filtered = set()
    for area in filters.areas(sheet):
        if area.criteria:
            filtered |= {r for r in sheet.rows.hidden if area.data.top <= r <= area.data.bottom}
    if filtered:
        sheet.rows.set_hidden(sheet.rows.hidden - filtered)
        sheet.rows.set_filtered(filtered)


def _password(hash_value, algorithm, salt, spin, legacy) -> protection.Password | None:
    if hash_value and algorithm:
        try:
            spin = int(spin or 0)
        except TypeError, ValueError:
            spin = 0
        return protection.Password(str(hash_value), str(algorithm), str(salt or ""), spin)
    if legacy:
        return protection.Password(str(legacy))
    return None


def _sheet_protection(ws, report: ImportReport) -> protection.SheetProtection | None:
    p = ws.protection
    if p is None or not p.sheet:
        return None
    # true in the file: action *not* allowed
    allowed = frozenset(
        action for action, name in protection.XLSX_NAMES.items() if not getattr(p, name, True)
    )
    password = _password(p.hashValue, p.algorithmName, p.saltValue, p.spinCount, p.password)
    return protection.SheetProtection(allowed, password)


def _workbook_protection(book) -> protection.WorkbookProtection | None:
    p = getattr(book, "security", None)
    if p is None or not (p.lockStructure or p.lockWindows):
        return None
    password = _password(
        p.workbookHashValue,
        p.workbookAlgorithmName,
        p.workbookSaltValue,
        p.workbookSpinCount,
        p.workbookPassword,
    )
    return protection.WorkbookProtection(bool(p.lockStructure), bool(p.lockWindows), password)


def _report_sheet_features(ws, report: ImportReport) -> None:
    pass  # placeholder for unsupported sheet features


# ------------------------------------------------------------------ charts

# openpyxl chart classes -> core.model.chart types (3D variants are drawn flat)
_CHART_TYPES = {
    "BarChart": None,  # column or bar by barDir
    "BarChart3D": None,
    "LineChart": "line",
    "LineChart3D": "line",
    "AreaChart": "area",
    "AreaChart3D": "area",
    "PieChart": "pie",
    "PieChart3D": "pie",
    "DoughnutChart": "doughnut",
    "ScatterChart": "scatter",
}
_GROUPINGS = {"stacked": "stacked", "percentStacked": "percent"}
_LEGEND = {"r": "right", "tr": "right", "b": "bottom", "t": "top", "l": "left"}


def _rich_text(title) -> str:
    """Plain text of an openpyxl chart or axis title."""
    if title is None or title.tx is None or title.tx.rich is None:
        return ""
    lines = []
    for paragraph in title.tx.rich.p or []:
        lines.append("".join(run.t or "" for run in paragraph.r or []))
    return " ".join(line for line in lines if line)


def _chart_ref(ref):
    """A series reference (numRef/strRef) as a formula tree, None without one."""
    for kind in ("numRef", "strRef"):
        inner = getattr(ref, kind, None) if ref is not None else None
        if inner is not None and inner.f:
            try:
                return parse_formula("=" + _FUTURE_PREFIX.sub("", inner.f))
            except ParseError:
                return None
    return None


def _openpyxl_anchor(anchor, sheet: Sheet) -> Anchor:
    def marker(m) -> Marker:
        return Marker(m.row, m.col, (m.colOff or 0) / _EMU_PER_PX, (m.rowOff or 0) / _EMU_PER_PX)

    kind = type(anchor).__name__
    if kind == "TwoCellAnchor":
        behavior = _EDIT_AS.get(anchor.editAs or "twoCell", "move_and_size")
        return Anchor(marker(anchor._from), marker(anchor.to), None, behavior)
    if kind == "OneCellAnchor":
        size = (anchor.ext.width / _EMU_PER_PX, anchor.ext.height / _EMU_PER_PX)
        return Anchor(marker(anchor._from), None, size, "move")
    pos, ext = anchor.pos, anchor.ext  # AbsoluteAnchor
    return anchoring.anchored(
        sheet,
        pos.x / _EMU_PER_PX,
        pos.y / _EMU_PER_PX,
        ext.width / _EMU_PER_PX,
        ext.height / _EMU_PER_PX,
        "fixed",
    )


def _core_chart(chart, report: ImportReport) -> Chart | None:
    """None (reported) if unsupported."""
    name = type(chart).__name__
    if name not in _CHART_TYPES:
        report.add(_("charts of types Exqui cannot draw (radar, bubble, stock, …)"))
        return None
    if name.endswith("3D"):
        report.add(_("3D charts (shown flat)"))
    kind = _sub_kind(chart)
    series = []
    secondary_scale = AUTO
    # combined charts: a part per type; parts on another value axis are secondary
    parts = getattr(chart, "_charts", None) or [chart]
    main_axis = _axis_id(getattr(chart, "y_axis", None))
    for part in parts:
        part_name = type(part).__name__
        if part_name not in _CHART_TYPES:
            report.add(_("charts of types Exqui cannot draw (radar, bubble, stock, …)"))
            continue
        part_kind = _sub_kind(part)
        own_kind = (
            part_kind
            if part is not chart
            and part_kind != kind
            and kind in COMBINABLE
            and part_kind in COMBINABLE
            else None
        )
        # openpyxl keeps a part's axis ids only when they are its own
        ids = set(getattr(part, "axId", None) or ())
        secondary = (
            part is not chart
            and kind in COMBINABLE
            and bool(ids)
            and ids != set(getattr(chart, "axId", None) or ())
            and _axis_id(getattr(part, "y_axis", None)) != main_axis
        )
        if secondary:
            secondary_scale = _core_scale(getattr(part, "y_axis", None))
        for s in part.series:
            values = _chart_ref(s.yVal if kind == "scatter" else s.val)
            if values is None:
                continue
            categories = _chart_ref(s.xVal if kind == "scatter" else s.cat)
            title = None
            if s.tx is not None:
                title = _chart_ref(s.tx) or (String(s.tx.v) if s.tx.v else None)
            trendline, order = _core_trendline(s, report)
            series.append(
                Series(
                    values,
                    title,
                    categories,
                    _series_color(s, own_kind or kind),
                    secondary,
                    own_kind,
                    trendline,
                    order,
                    _point_colors(s) if kind in ("pie", "doughnut") else (),
                )
            )
    if not series:
        report.add(_("charts without data references"))
        return None
    labels = chart.dataLabels is not None and bool(
        chart.dataLabels.showVal or chart.dataLabels.showPercent
    )
    labels = labels or any(
        s.dLbls is not None and bool(s.dLbls.showVal or s.dLbls.showPercent) for s in chart.series
    )
    x_title = y_title = ""
    if kind not in ("pie", "doughnut"):
        x_title, y_title = (
            _rich_text(chart.x_axis.title),
            _rich_text(chart.y_axis.title),
        )
        if kind == "bar":  # openpyxl's x axis is the category axis (vertical here)
            x_title, y_title = y_title, x_title
    legend = "none" if chart.legend is None else _LEGEND.get(chart.legend.position, "right")
    pie = kind in ("pie", "doughnut")
    return Chart(
        kind,
        tuple(series),
        _GROUPINGS.get(getattr(chart, "grouping", None), "clustered"),
        _rich_text(chart.title),
        x_title,
        y_title,
        legend,
        labels,
        AUTO if pie else _core_scale(getattr(chart, "y_axis", None)),
        secondary_scale,
        _core_scale(getattr(chart, "x_axis", None)) if kind == "scatter" else AUTO,
    )


def _sub_kind(chart) -> str:
    name = type(chart).__name__
    return _CHART_TYPES[name] or ("bar" if getattr(chart, "barDir", "col") == "bar" else "column")


def _axis_id(axis):
    return getattr(axis, "axId", None) if axis is not None else None


def _core_scale(axis) -> AxisScale:
    """Bounds and own number format of an openpyxl value axis."""
    if axis is None:
        return AUTO
    scaling = getattr(axis, "scaling", None)
    low = getattr(scaling, "min", None) if scaling is not None else None
    high = getattr(scaling, "max", None) if scaling is not None else None
    fmt = getattr(axis, "numFmt", None)
    code = ""
    if fmt is not None and not getattr(fmt, "sourceLinked", False):
        code = getattr(fmt, "formatCode", "") or ""
    return AxisScale(
        float(low) if low is not None else None,
        float(high) if high is not None else None,
        "" if code == "General" else code,
    )


_CORE_TRENDLINES = {
    "linear": "linear",
    "exp": "exponential",
    "log": "logarithmic",
    "power": "power",
    "poly": "polynomial",
    "movingAvg": "moving_average",
}


def _core_trendline(series, report: ImportReport) -> tuple[str | None, int]:
    trend = getattr(series, "trendline", None)
    if trend is None:
        return None, 2
    kind = _CORE_TRENDLINES.get(getattr(trend, "trendlineType", None))
    if kind is None:
        report.add(_("chart trend lines of unknown types"))
        return None, 2
    order = (
        getattr(trend, "order", None) if kind == "polynomial" else getattr(trend, "period", None)
    )
    return kind, int(order) if order else 2


def _point_colors(series) -> tuple:
    """Pie slice colors, None where automatic."""
    points = getattr(series, "dPt", None) or []
    colors: dict[int, str] = {}
    for point in points:
        props = getattr(point, "graphicalProperties", None) or getattr(point, "spPr", None)
        fill = getattr(props, "solidFill", None) if props is not None else None
        rgb = getattr(fill, "srgbClr", None)
        value = getattr(rgb, "val", None) if rgb is not None and not isinstance(rgb, str) else rgb
        if isinstance(value, str) and len(value) == 6:
            colors[int(point.idx)] = "#" + value.lower()
    if not colors:
        return ()
    return tuple(colors.get(i) for i in range(max(colors) + 1))


def _series_color(series, kind: str) -> str | None:
    """Own RGB of fill, line (line charts) or markers (scatter); None for
    theme/unset."""
    props = series.graphicalProperties
    if kind == "scatter" and series.marker is not None:
        props = series.marker.graphicalProperties or props
    candidates = []
    if props is not None:
        line = props.line
        fill = line.solidFill if kind == "line" and line is not None else props.solidFill
        candidates.append(fill)
        if line is not None:
            candidates.append(line.solidFill)
    for fill in candidates:
        rgb = getattr(fill, "srgbClr", None)
        value = getattr(rgb, "val", None) if rgb is not None and not isinstance(rgb, str) else rgb
        if isinstance(value, str) and len(value) == 6:
            return "#" + value.lower()
    return None


def _chart_sheet(chartsheet, report: ImportReport) -> Sheet | None:
    """None (reported) if its chart cannot be drawn."""
    found = getattr(chartsheet, "_charts", [])
    core = _core_chart(found[0], report) if found else None
    if core is None:
        report.add(_("chart sheets without a chart Exqui can draw"))
        return None
    sheet = Sheet(chartsheet.title)
    sheet.chart = core
    sheet.hidden = chartsheet.sheet_state != "visible"
    return sheet


def _read_charts(book, wb: Workbook, report: ImportReport, frames: dict) -> None:
    """Worksheet charts; names/alt texts from `frames` matched by anchor."""
    for ws in book.worksheets:
        sheet = wb.sheet_by_name(ws.title)
        if sheet is None:
            continue
        unclaimed = list(frames.get(sheet, []))
        for chart in getattr(ws, "_charts", []):
            core = _core_chart(chart, report)
            anchor = _openpyxl_anchor(chart.anchor, sheet)
            match = next((f for f in unclaimed if f[0] == anchor), None)
            if match is not None:
                unclaimed.remove(match)
            if core is not None:
                name, alt = (match[1], match[2]) if match is not None else ("", "")
                sheet.drawings.append(Drawing(anchor, None, name, alt, core))


# ---------------------------------------------------------------- pictures
# parsed from the zip: openpyxl needs Pillow for images

_EMU_PER_PX = 9525
_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}
_EDIT_AS = {"twoCell": "move_and_size", "oneCell": "move", "absolute": "fixed"}


def _part(base: str, target: str) -> str:
    """Zip member of a relationship target relative to `base`."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _relationships(archive, part: str, external: bool = False) -> dict[str, str]:
    """{rel id: target part}; external: {rel id: target} of external
    targets (e.g. hyperlinks)."""
    rels = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    try:
        root = _parse_xml(archive.read(rels))
    except KeyError:
        return {}
    return {
        # "#Sheet2!A1": a workbook location, not a part
        rel.get("Id"): rel.get("Target", "")
        if external or rel.get("Target", "").startswith("#")
        else _part(part, rel.get("Target", ""))
        for rel in root.findall("rel:Relationship", _NS)
        if (rel.get("TargetMode") == "External") == external
    }


def _marker(element) -> Marker:
    def number(tag):
        found = element.find(f"xdr:{tag}", _NS)
        return int(found.text) if found is not None and found.text else 0

    return Marker(
        number("row"),
        number("col"),
        number("colOff") / _EMU_PER_PX,
        number("rowOff") / _EMU_PER_PX,
    )


def _extent(element) -> tuple[float, float]:
    return int(element.get("cx", 0)) / _EMU_PER_PX, int(element.get("cy", 0)) / _EMU_PER_PX


def _read_pictures(package: _Package, wb: Workbook, report: ImportReport) -> dict:
    """Adds worksheet pictures (needs row/column sizes). Returns chart
    frames {sheet: [(anchor, name, alt)]}."""
    frames: dict = {}
    archive = package.archive
    try:
        for sheet in wb.sheets:
            part = package.sheets.get(sheet.name)
            if part is None or sheet.chart is not None:  # chart sheets have no pictures
                continue
            for target in _relationships(archive, part).values():
                if "/drawings/" in target and target.endswith(".xml"):
                    found = frames.setdefault(sheet, [])
                    sheet.drawings += _drawing_pictures(archive, target, sheet, report, found)
    except KeyError, zipfile.BadZipFile, SyntaxError, ValueError:
        report.add(_("pictures that could not be read"))
    return frames


def _anchor(anchor_element, sheet: Sheet) -> Anchor:
    kind = anchor_element.tag.rsplit("}", 1)[-1]
    if kind == "twoCellAnchor":
        return Anchor(
            _marker(anchor_element.find("xdr:from", _NS)),
            _marker(anchor_element.find("xdr:to", _NS)),
            None,
            _EDIT_AS.get(anchor_element.get("editAs", "twoCell"), "move_and_size"),
        )
    if kind == "oneCellAnchor":
        size = _extent(anchor_element.find("xdr:ext", _NS))
        return Anchor(_marker(anchor_element.find("xdr:from", _NS)), None, size, "move")
    pos = anchor_element.find("xdr:pos", _NS)  # absoluteAnchor
    x, y = int(pos.get("x", 0)) / _EMU_PER_PX, int(pos.get("y", 0)) / _EMU_PER_PX
    w, h = _extent(anchor_element.find("xdr:ext", _NS))
    return anchoring.anchored(sheet, x, y, w, h, "fixed")


def _drawing_pictures(archive, part: str, sheet: Sheet, report: ImportReport, frames: list) -> list:
    """Pictures of a drawing part; appends (anchor, name, alt) of chart
    frames to `frames` (openpyxl does not read these)."""
    media = _relationships(archive, part)
    out = []
    for anchor_element in _parse_xml(archive.read(part)):
        pic = anchor_element.find("xdr:pic", _NS)
        if pic is None:
            frame = anchor_element.find("xdr:graphicFrame", _NS)
            if frame is not None:
                props = frame.find("xdr:nvGraphicFramePr/xdr:cNvPr", _NS)
                if props is not None:
                    anchor = _anchor(anchor_element, sheet)
                    frames.append((anchor, props.get("name", ""), props.get("descr", "")))
            elif anchor_element.find("xdr:sp", _NS) is not None:
                report.add(_("shapes and text boxes"))
            continue
        blip = pic.find("xdr:blipFill/a:blip", _NS)
        target = media.get(blip.get(f"{{{_NS['r']}}}embed")) if blip is not None else None
        try:
            data = archive.read(target) if target else None
        except KeyError:
            data = None
        if not data:
            report.add(_("pictures that could not be read"))
            continue
        extension = image_type(data) or target.rsplit(".", 1)[-1].lower()
        anchor = _anchor(anchor_element, sheet)
        props = pic.find("xdr:nvPicPr/xdr:cNvPr", _NS)
        name = props.get("name", "") if props is not None else ""
        alt = props.get("descr", "") if props is not None else ""
        crop = NO_CROP
        src_rect = pic.find("xdr:blipFill/a:srcRect", _NS)
        if src_rect is not None:  # 1/1000 %
            crop = tuple(max(0.0, int(src_rect.get(side, 0) or 0) / 100000) for side in "ltrb")
        xfrm = pic.find("xdr:spPr/a:xfrm", _NS)
        rotation = (int(xfrm.get("rot", 0) or 0) / 60000) % 360 if xfrm is not None else 0.0
        flip_h = xfrm is not None and xfrm.get("flipH") in ("1", "true")
        flip_v = xfrm is not None and xfrm.get("flipV") in ("1", "true")
        border = _picture_border(pic.find("xdr:spPr/a:ln", _NS))
        effects = pic.find("xdr:spPr/a:effectLst", _NS)
        if effects is not None and len(effects):
            report.add(_("picture effects (shadows, glow, …)"))
        click = props.find("a:hlinkClick", _NS) if props is not None else None
        link = _picture_link(archive, part, click) if click is not None else None
        picture = Drawing(
            anchor,
            DrawingImage(data, extension),
            name,
            alt,
            None,
            crop,
            rotation,
            link,
            flip_h,
            flip_v,
            border,
        )
        out.append(picture)
    return out


def _picture_border(line):
    """("#rrggbb", width px) of a solid RGB a:ln, else None."""
    if line is None or line.find("a:noFill", _NS) is not None:
        return None
    rgb = line.find("a:solidFill/a:srgbClr", _NS)
    if rgb is None or len(rgb.get("val", "")) != 6:
        return None
    width = int(line.get("w", 9525) or 9525) / _EMU_PER_PX
    return "#" + rgb.get("val").lower(), round(width, 2)


def _picture_link(archive, part: str, click):
    """Hyperlink of an a:hlinkClick (URL or workbook location)."""
    rid = click.get(f"{{{_NS['r']}}}id")
    target = _relationships(archive, part, external=True).get(rid, "") if rid else ""
    if not target:  # workbook location: internal relationship
        target = _relationships(archive, part).get(rid, "") if rid else ""
        target = target if target.startswith("#") else ""
    if not target:
        return None
    return Hyperlink(target, click.get("tooltip", "") or "")


class _ProgressFile(io.RawIOBase):
    """Reports the fraction of bytes read (≈ zip progress); stops reading
    once canceled."""

    def __init__(self, data: bytes, callback, cancellable=None):
        super().__init__()
        self._file = io.BytesIO(data)
        self._size = max(1, len(data))
        self._read = 0
        self._callback = callback
        self._cancellable = cancellable

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        gfile.raise_if_canceled(self._cancellable)
        n = self._file.readinto(buffer)
        self._read += n or 0
        self._callback(min(1.0, self._read / self._size))
        return n

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._file.seek(offset, whence)

    def tell(self) -> int:
        return self._file.tell()

    def close(self) -> None:
        self._file.close()
        super().close()


class _Progress:
    """Throttled to whole percent: reading 0–60 %, converting 60–98 %."""

    def __init__(self, callback):
        self.callback = callback
        self.last = -1

    def __call__(self, fraction: float) -> None:
        if self.callback is None:
            return
        percent = int(fraction * 100)
        if percent > self.last:
            self.last = percent
            self.callback(percent / 100)

    def reading(self, fraction: float) -> None:
        self(0.6 * fraction)

    def converting(self, fraction: float) -> None:
        self(0.6 + 0.38 * fraction)


def load(target: gfile.Target, progress=None, cancellable=None) -> tuple[Workbook, ImportReport]:
    """XlsxError if unreadable, OSError if the file cannot be read,
    gfile.Canceled once `cancellable` (Gio.Cancellable) is canceled.
    progress(fraction 0..1) is called from the loading thread."""
    return load_data(gfile.read(target, cancellable)[0], progress, cancellable)


def load_data(data: bytes, progress=None, cancellable=None) -> tuple[Workbook, ImportReport]:
    """`load` for file contents already read."""
    steps = _Progress(progress)
    book = _open_book(data, steps, progress is not None, cancellable)
    total_rows = max(1, sum(ws.max_row for ws in book.worksheets))
    done_rows = 0

    def row_done() -> None:
        nonlocal done_rows
        done_rows += 1
        if done_rows % 500 == 0:
            gfile.raise_if_canceled(cancellable)
            steps.converting(done_rows / total_rows)

    report = ImportReport()
    try:
        package = _Package(data)
    except zipfile.BadZipFile as e:  # openpyxl read it, so hardly possible
        raise XlsxError(str(e)) from e
    try:
        return _load_book(book, data, package, report, row_done, steps)
    finally:
        package.close()


def _load_book(book, data: bytes, package: _Package, report: ImportReport, row_done, steps):
    _report_macros(package, report)
    styles = _StyleReader(book, report)
    wb = Workbook()
    pending: list = []
    names = _FileNames(_defined_names(book), _read_external(book, wb, report))
    chart_sheets = {cs.title: cs for cs in book.chartsheets}
    for title in book.sheetnames:  # worksheets and chart sheets, in order
        if title in chart_sheets:
            sheet = _chart_sheet(chart_sheets[title], report)
            if sheet is not None:
                wb.insert_sheet(sheet, len(wb.sheets))
            continue
        ws = book[title]
        sheet = Sheet(ws.title)
        wb.insert_sheet(sheet, len(wb.sheets))
        _report_sheet_features(ws, report)
        _read_dimensions(ws, sheet)
        _read_line_locks(ws, sheet, package)
        _read_sheet_parts(ws, sheet, styles, report)
        sheet.edit_ranges = _edit_ranges(package, ws.title, report)
        sheet.scenarios = _read_scenarios(ws, report)
        uncalculable = _read_cells(ws, sheet, wb, styles, report, row_done, names)
        pending.append((sheet, ws.title, uncalculable))
    _apply_cached_results(wb, data, pending, report)
    frames = _read_pictures(package, wb, report)
    _read_charts(book, wb, report, frames)
    _read_names(book, wb, report)
    _read_pivots(book, wb, report)  # after names and tables: sources may use them
    wb.protection = _workbook_protection(book)
    wb.ensure_visible_sheet()
    steps(1.0)
    return wb, report


def _open_book(data: bytes, steps, with_progress: bool, cancellable=None):
    """openpyxl workbook with formulas; XlsxError if encrypted, .xls,
    damaged or empty."""
    import openpyxl

    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        # OLE compound file: encrypted .xlsx or .xls
        raise XlsxError(
            _(
                "the file is password-protected or in the old Excel 97–2003 format, which is not supported"
            )
        )
    source = _ProgressFile(data, steps.reading, cancellable) if with_progress else io.BytesIO(data)
    try:
        book = openpyxl.load_workbook(source, data_only=False, keep_links=True)
    except gfile.Canceled:
        raise
    except Exception as e:  # openpyxl raises many types for bad files
        raise XlsxError(str(e) or type(e).__name__) from e
    finally:
        source.close()
    if not book.worksheets:
        raise XlsxError(_("the workbook contains no worksheets"))
    return book


def _report_macros(package: _Package, report: ImportReport) -> None:
    if any(n.lower().endswith("vbaproject.bin") for n in package.archive.namelist()):
        report.add(_("macros (not run, not kept)"))


def _read_dimensions(ws, sheet: Sheet) -> None:
    """Sizes and hidden rows/columns."""
    fmt = ws.sheet_format
    if fmt.defaultColWidth:
        sheet.cols.set_default(width_to_px(float(fmt.defaultColWidth)))
    else:
        sheet.cols.set_default(EXCEL_DEFAULT_COL_PX)
    if fmt.defaultRowHeight:
        sheet.rows.set_default(points_to_px(float(fmt.defaultRowHeight)))
    for cd in ws.column_dimensions.values():
        if cd.customWidth and cd.width:
            px = width_to_px(float(cd.width))
            for col in _dim_cols(cd):
                sheet.cols.set_size(col, px)
    for r, rd in ws.row_dimensions.items():
        if rd.height is not None and 1 <= r <= MAX_ROWS:
            sheet.rows.set_size(r - 1, points_to_px(float(rd.height)))
    sheet.rows.set_hidden(
        r - 1 for r, rd in ws.row_dimensions.items() if rd.hidden and 1 <= r <= MAX_ROWS
    )
    sheet.cols.set_hidden(
        col for cd in ws.column_dimensions.values() if cd.hidden for col in _dim_cols(cd)
    )


def _dim_cols(cd) -> range:
    """0-based columns of an openpyxl column dimension (min/max are 1-based)."""
    return range((cd.min or 1) - 1, min(cd.max or cd.min or 1, MAX_COLS))


def _read_line_locks(ws, sheet: Sheet, package: _Package) -> None:
    """Lock flags of column and row formats (for cells without their own)."""
    unlocked: set[int] = set()
    for cd in ws.column_dimensions.values():
        if getattr(cd.protection, "locked", True) is False:
            unlocked.update(_dim_cols(cd))
    if MAX_COLS - 1 in unlocked:  # e.g. all columns: unlocked unless listed
        sheet.cols.set_locks(False, {c: True for c in range(MAX_COLS) if c not in unlocked})
    else:
        sheet.cols.set_locks(None, dict.fromkeys(unlocked, False))
    if unlocked:
        # openpyxl reads a locked row format like no format, but over
        # unlocked columns that differs
        rows = _row_locks(package, ws.title)
    else:  # locked rows change nothing over locked columns
        rows = {
            r - 1: False
            for r, rd in ws.row_dimensions.items()
            if rd.has_style and rd.protection.locked is False and 1 <= r <= MAX_ROWS
        }
    sheet.rows.set_locks(None, rows)


def _sheet_parts(archive) -> list[tuple[str, str | None]]:
    """(name, zip member) of the workbook's sheets, in order (chart sheets
    included)."""
    book_part = "xl/workbook.xml"
    parts = _relationships(archive, book_part)
    root = _parse_xml(archive.read(book_part))
    return [
        (s.get("name"), parts.get(s.get(f"{{{_NS['r']}}}id")))
        for s in root.findall("main:sheets/main:sheet", _NS)
    ]


def _worksheet_parts(archive) -> list[str]:
    """Zip members of the worksheets (not chart sheets), in order."""
    return [p for _name, p in _sheet_parts(archive) if p and "/worksheets/" in p]


class _Package:
    """The xlsx zip, opened once per load, for what openpyxl does not read;
    parsed workbook parts are cached."""

    def __init__(self, data: bytes):
        self.archive = zipfile.ZipFile(io.BytesIO(data))

    def close(self) -> None:
        self.archive.close()

    @functools.cached_property
    def sheets(self) -> dict[str, str | None]:
        """{sheet name: zip member}"""
        return dict(_sheet_parts(self.archive))

    @functools.cached_property
    def xf_locked(self) -> list[bool]:
        """Lock flag per cell format (cellXfs index)."""
        book_parts = _relationships(self.archive, "xl/workbook.xml")
        style_part = next((p for p in book_parts.values() if p.endswith("/styles.xml")), None)
        styles = _parse_xml(self.archive.read(style_part or "xl/styles.xml"))
        out = []
        for xf in styles.findall("main:cellXfs/main:xf", _NS):
            found = xf.find("main:protection", _NS)
            out.append(found is None or found.get("locked") not in ("0", "false"))
        return out


# openpyxl drops <protectedRanges>; read from the sheet XML (any namespace prefix)
_PROTECTED_RANGES = re.compile(
    rb"<(?:\w+:)?protectedRanges\b.*?</(?:\w+:)?protectedRanges>", re.DOTALL
)
_PROTECTED_RANGE = re.compile(rb"<(?:\w+:)?protectedRange\b([^>]*?)/?>")
_ATTRIBUTE = re.compile(rb'([\w:]+)="([^"]*)"')


def _edit_ranges(package: _Package, title: str, report: ImportReport) -> list:
    """Allow Edit Ranges of worksheet `title` (protection.EditRange)."""
    try:
        part = package.sheets.get(title)
        if part is None:
            return []
        found = _PROTECTED_RANGES.search(package.archive.read(part))
    except KeyError, zipfile.BadZipFile, SyntaxError, ValueError:
        return []
    out = []
    for element in _PROTECTED_RANGE.finditer(found.group(0) if found else b""):
        attrs = {
            k.decode().rsplit(":", 1)[-1]: html.unescape(v.decode())
            for k, v in _ATTRIBUTE.findall(element.group(1))
        }
        try:
            ranges = tuple(Range.parse(t) for t in attrs.get("sqref", "").split())
        except ValueError:
            ranges = ()
        if not ranges or not attrs.get("name"):
            report.add(_("ranges editable on a protected sheet that could not be read"))
            continue
        password = _password(
            attrs.get("hashValue"),
            attrs.get("algorithmName"),
            attrs.get("saltValue"),
            attrs.get("spinCount"),
            attrs.get("password"),
        )
        out.append(protection.EditRange(attrs["name"], ranges, password))
    return out


def _row_locks(package: _Package, title: str) -> dict[int, bool]:
    """{row: locked} of the row formats of worksheet `title`, from the XML."""
    main = "{" + _NS["main"] + "}"
    try:
        part = package.sheets.get(title)
        if part is None:
            return {}
        xf_locked = package.xf_locked
        out: dict[int, bool] = {}
        number = 0
        with package.archive.open(part) as f:
            for _event, element in _iterparse(f):
                if element.tag == main + "row":
                    number = int(element.get("r", number + 1))
                    s = element.get("s")
                    custom = element.get("customFormat") in ("1", "true")
                    if custom and s is not None and 1 <= number <= MAX_ROWS:
                        index = int(s)
                        out[number - 1] = xf_locked[index] if index < len(xf_locked) else True
                    element.clear()
                elif element.tag == main + "sheetData":
                    break
        return out
    except KeyError, zipfile.BadZipFile, SyntaxError, ValueError:
        return {}


def _read_scenarios(ws, report: ImportReport) -> list:
    """core.scenarios of the sheet; values kept as constants."""
    found = getattr(getattr(ws, "scenarios", None), "scenario", None) or ()
    out = []
    for item in found:
        cells = []
        for inp in item.inputCells or ():
            if inp.deleted or not inp.r:
                continue
            try:
                pos = parse_cell(inp.r)
            except ValueError:
                continue
            # val is plain text: number-like text ("007") comes back as a number
            val = inp.val or ""
            cells.append((pos, val if _is_number(val) else literal_raw(val)))
        scenario = Scenario(
            item.name or "",
            tuple(cells),
            item.comment or "",
            item.user or "",
            bool(item.locked),
            bool(item.hidden),
        )
        if scenarios.is_valid(scenario):
            out.append(scenario)
        else:
            report.add(_("scenarios that could not be read"))
    return out


# Excel subtotal functions of data fields that Exqui computes
_PIVOT_FUNCTIONS = {
    "sum": "sum",
    "count": "count",
    "average": "average",
    "min": "min",
    "max": "max",
}


def _shared_values(cache_field) -> list:
    """Values of a pivot cache field's shared items, by index."""
    out = []
    for item in getattr(cache_field.sharedItems, "_fields", None) or ():
        out.append(getattr(item, "v", None))
    return out


def _pivot_source(cache, wb: Workbook):
    """Source Area of a pivot cache, or None (other workbook, unknown name)."""
    ws_source = getattr(getattr(cache, "cacheSource", None), "worksheetSource", None)
    if ws_source is None:
        return None
    if ws_source.ref and ws_source.sheet:
        return pivots.make_source(ws_source.sheet, Range.parse(ws_source.ref))
    if ws_source.name:  # a table or defined name
        table_sheet, table = tables.find(wb, ws_source.name)
        if table is not None:
            return pivots.make_source(table_sheet.name, table.range)
        defined = wb.names.get(ws_source.name.casefold())
        found = name_range(wb, defined) if defined is not None else None
        if found is not None:
            return pivots.make_source(found[0].name, found[1])
    return None


def _read_pivots(book, wb: Workbook, report: ImportReport) -> None:
    """Pivot table definitions, recomputed by Exqui (its own, simpler layout
    at the same place); options Exqui lacks are reported."""
    for ws in book.worksheets:
        sheet = wb.sheet_by_name(ws.title)
        for table in getattr(ws, "_pivots", None) or ():
            pivot = _pivot_from_file(table, wb, report)
            if pivot is None:
                report.add(_("pivot tables that could not be read (kept as values)"))
            else:
                sheet.pivots.append(pivot)
                report.add(_("pivot table layouts (recalculated in Exqui's simpler layout)"))


def _pivot_from_file(table, wb: Workbook, report: ImportReport):
    try:
        cache = table.cache
        source = _pivot_source(cache, wb)
        names = [f.name for f in cache.cacheFields]
        location = Range.parse(table.location.ref)
    except AttributeError, TypeError, ValueError:
        return None
    if source is None:
        return None

    def field_names(fields) -> tuple:
        # x = -2 is the "Values" pseudo field
        return tuple(names[f.x] for f in fields or () if f.x is not None and 0 <= f.x < len(names))

    values = []
    for d in table.dataFields or ():
        function = _PIVOT_FUNCTIONS.get(d.subtotal or "sum")
        if function is None:
            report.add(_("pivot table functions other than sum, count, average, min and max"))
            function = "sum"
        if d.fld is not None and 0 <= d.fld < len(names):
            values.append((names[d.fld], function))
    item_filters = []
    for i, pivot_field in enumerate(table.pivotFields or ()):
        if i >= len(names):
            break
        shared = _shared_values(cache.cacheFields[i])
        hidden = {it.x for it in pivot_field.items or () if it.h and it.x is not None}
        if hidden and shared:
            shown = tuple(pivots.item_text(v) for x, v in enumerate(shared) if x not in hidden)
            item_filters.append((names[i], shown))
    for page in table.pageFields or ():
        if page.item is None or page.fld is None or not 0 <= page.fld < len(names):
            continue
        items = table.pivotFields[page.fld].items or ()
        shared = _shared_values(cache.cacheFields[page.fld])
        x = items[page.item].x if page.item < len(items) else None
        if x is not None and x < len(shared):
            item_filters.append((names[page.fld], (pivots.item_text(shared[x]),)))
    return PivotTable(
        table.name or pivots.unique_name(wb),
        source,
        (location.top, location.left),
        field_names(table.rowFields),
        field_names(table.colFields),
        tuple(values),
        tuple(item_filters),
        table.colGrandTotals is not False,  # Excel: the totals row
        table.rowGrandTotals is not False,  # Excel: the totals column
        location,
    )


def _read_sheet_parts(ws, sheet: Sheet, styles: _StyleReader, report: ImportReport) -> None:
    """Visibility, panes, protection and range-based parts (before cells)."""
    # "veryHidden" (macro-only in Excel) is treated as hidden
    sheet.hidden = ws.sheet_state in ("hidden", "veryHidden")
    if ws.freeze_panes:
        row, col = parse_cell(ws.freeze_panes)
        sheet.freeze_rows, sheet.freeze_cols = row, col
    sheet.protection = _sheet_protection(ws, report)
    sheet.conditional = _conditional_rules(ws, styles)
    # before the cells: their formulas are bound to the tables
    sheet.tables = _tables(ws, report)
    _read_filters(ws, sheet, report)
    sheet.validation = _validation_rules(ws, report)
    sheet.merges = merges.cleaned(_ranges(ws.merged_cells.ranges))


def _read_cells(
    ws,
    sheet: Sheet,
    wb: Workbook,
    styles: _StyleReader,
    report: ImportReport,
    row_done,
    names: _FileNames = _NO_NAMES,
) -> dict[tuple[int, int], tuple[_Content, Style]]:
    """Cells, notes and links (after _read_sheet_parts). Returns cells with
    uncalculable formulas, for their cached results."""
    from openpyxl.cell.cell import MergedCell

    threaded = 0
    uncalculable: dict[tuple[int, int], tuple[_Content, Style]] = {}
    # array formula results: recomputed by Exqui
    spills: list[tuple[tuple[int, int], Range]] = []
    for row in ws.iter_rows():
        row_done()
        for cell in row:
            if isinstance(cell, MergedCell):
                continue
            r, c = cell.row - 1, cell.column - 1
            if cell.comment is not None and cell.comment.text:
                text = cell.comment.text
                # openpyxl only sees Excel's legacy placeholder note
                if text.startswith("[Threaded comment]"):
                    threaded += 1
                sheet.notes[(r, c)] = Note(text, _note_author(cell.comment.author))
            link = cell.hyperlink
            if link is not None and (link.target or link.location):
                # external: target; internal: location
                target = link.target or "#" + link.location
                sheet.links[(r, c)] = Hyperlink(target, link.tooltip or "")
            content = _cell_content(cell, report, names)
            if content is not None and content.spill is not None and not content.problem:
                spills.append(((r, c), content.spill))
            elif (
                content is not None
                and content.formula is None
                and any(a != (r, c) and area.contains(r, c) for a, area in spills)
            ):
                content = None  # cached spilled value
            style = styles.style(cell) if cell.has_style else DEFAULT_STYLE
            # own lock flag only where it differs from the row's/column's
            locked = cell.protection.locked is not False
            if locked != protection.line_locked(sheet, r, c):
                style = style.with_(locked=locked)
            if content is not None and content.problem:
                uncalculable[(r, c)] = (content, style)
            elif content is not None:
                wb.load_cell(sheet, r, c, content.raw, style, content.value, content.formula)
            elif style != DEFAULT_STYLE:
                wb.load_cell(sheet, r, c, "", style, None)
    report.add(_("threaded comments (only Excel's placeholder note)"), threaded)
    return uncalculable


# [1]Sheet1!A1 / '[1]My Sheet'!A1: linked book by number (outside strings)
_BOOK_NUMBER = re.compile(
    r"\"[^\"]*\"|'\[(\d+)\]|(?<![\w'\[\]])\[(\d+)\](?=[^\W\d]|_)([^!'\[\]]*)!"
)


def _with_book_names(text: str, books: tuple) -> str:
    """Linked book numbers replaced by names."""
    if not books or "[" not in text:
        return text

    def name(number: str) -> str | None:
        index = int(number) - 1
        return books[index].replace("'", "''") if 0 <= index < len(books) else None

    def replace_number(match):
        quoted, plain, sheet = match.group(1), match.group(2), match.group(3)
        if quoted is not None and (book := name(quoted)) is not None:
            return f"'[{book}]"
        if plain is not None and (book := name(plain)) is not None:
            sheet = sheet.replace("'", "''")
            return f"'[{book}]{sheet}'!"
        return match.group(0)  # a string, or an unknown number

    return _BOOK_NUMBER.sub(replace_number, text)


def _link_path(target: str) -> str:
    """Path from an Excel/LibreOffice link target (file: URL or URI)."""
    from urllib.parse import unquote, urlparse

    if target.startswith("file:"):
        url = urlparse(target)
        host, path = unquote(url.netloc), unquote(url.path)
        if host and host.casefold() != "localhost":
            # file://server/share/…, file://C:/… or file://\\server\…
            path = host + path if ntpath.isabs(host + path) else f"//{host}{path}"
        if path.startswith("/") and ntpath.isabs(path[1:]):  # file:///C:/…, file:///\\server\…
            path = path[1:]
        return path or target
    return unquote(target)


def _read_external(book, wb: Workbook, report: ImportReport) -> tuple:
    """Linked books with their cached values; returns names by number ([1] first)."""
    names = []
    for link in getattr(book, "_external_links", []):
        target = link.file_link.Target if link.file_link is not None else ""
        data = link.externalBook
        if not target or data is None:
            names.append(None)
            report.add(_("links to other kinds of data (not workbooks)"))
            continue
        path = _link_path(target)
        name = re.split(r"[\\/]", path)[-1]
        sheet_names = [s for s in (data.sheetNames.sheetName if data.sheetNames else [])]
        sheets = {}
        for sheet_data in data.sheetDataSet.sheetData if data.sheetDataSet else []:
            if sheet_data.sheetId >= len(sheet_names):
                continue
            values = {}
            for row in sheet_data.row:
                for cell in row.cell:
                    if cell.r and cell.v is not None:
                        values[parse_cell(cell.r)] = _external_value(cell.t, cell.v)
            sheet_name = sheet_names[sheet_data.sheetId]
            sheets[sheet_name] = value_sheet(sheet_name, values)
        for sheet_name in sheet_names:
            sheets.setdefault(sheet_name, value_sheet(sheet_name, {}))
        wb.external[name.casefold()] = ExternalBook(name, path, sheets)
        names.append(name)
    return tuple(names)


def _external_value(kind: str | None, text: str):
    if kind == "b":
        return text in ("1", "true", "TRUE")
    if kind == "e":
        return CellError(text) if text in ERROR_CODES else text
    if kind in ("s", "str", "inlineStr"):
        return text
    try:
        return float(text)
    except ValueError:
        return text


def _defined_names(book) -> frozenset:
    """Casefolded workbook and sheet names, without built-ins."""
    names = set(book.defined_names)
    for ws in book.worksheets:
        names |= set(getattr(ws, "defined_names", {}))
    return frozenset(n.casefold() for n in names if not n.startswith("_xlnm."))


def _read_names(book, wb: Workbook, report: ImportReport) -> None:
    scopes = [(None, book.defined_names)]
    scopes += [
        (wb.sheet_by_name(ws.title), getattr(ws, "defined_names", {})) for ws in book.worksheets
    ]
    for scope, defined_names in scopes:
        for name, dn in defined_names.items():
            if name.startswith("_xlnm."):
                continue  # print areas and other built-in names
            home = scope.name if scope is not None else wb.sheets[0].name
            try:
                # relative refs are relative to A1
                target = parse_definition(
                    _FUTURE_PREFIX.sub("", dn.attr_text or ""), home, stored=True
                )
            except ValueError:
                target = None
            if target is None or not is_valid_name(name):
                report.add(_("names with unsupported definitions"))
                continue
            wb.define_name(name, target, scope, bool(dn.hidden), dn.comment or "")


def _value_from_file(value):
    """Cached formula result -> cell value (None if absent)."""
    if value is None or isinstance(value, str) and value == "":
        return None
    if isinstance(value, bool):
        return value
    if is_number(value):
        return float(value)
    if isinstance(value, str):
        return CellError(value) if value in ERROR_CODES else value
    serial = _serial(value)
    return serial if serial is not None else str(value)


def _apply_cached_results(wb: Workbook, data: bytes, pending: list, report: ImportReport) -> None:
    """Load uncalculable formulas with the file's cached results (second
    values-only read, only when needed)."""
    if not any(cells for _s, _t, cells in pending):
        return
    import openpyxl

    try:
        values_book = openpyxl.load_workbook(
            io.BytesIO(data), data_only=True, read_only=True, keep_links=False
        )
    except Exception:
        values_book = None
    try:
        for sheet, title, cells in pending:
            if not cells:
                continue
            cached: dict[tuple[int, int], object] = {}
            if values_book is not None:
                columns_by_row: dict[int, list[int]] = {}
                for r, c in cells:
                    columns_by_row.setdefault(r, []).append(c)
                last = max(columns_by_row) + 1
                for r, row in enumerate(
                    values_book[title].iter_rows(max_row=last, values_only=True)
                ):
                    for c in columns_by_row.get(r, ()):
                        if c < len(row):
                            cached[(r, c)] = _value_from_file(row[c])
            for (r, c), (content, style) in cells.items():
                fallback = cached.get((r, c))
                if fallback is not None:
                    report.add(_("formulas showing the file's last result (not recalculated)"))
                elif content.problem == "syntax":
                    report.add(_("formulas with unsupported syntax"))
                elif content.problem == "links":
                    report.add(_("formulas referring to other workbooks without their data"))
                else:
                    report.add(_("formulas with unsupported functions"))
                if content.formula is not None:
                    wb.load_cell(sheet, r, c, content.raw, style, None, content.formula, fallback)
                else:  # unparsable: shows the fallback or #ERROR!
                    wb.load_cell(sheet, r, c, content.raw, style, fallback=fallback)
    finally:
        if values_book is not None:
            values_book.close()


# ----------------------------------------------------------------- export


def _xw_criteria(operator: str) -> str:
    """XlsxWriter criteria of a stored comparison operator (format and
    validation rules); XlsxWriter accepts all but notBetween as stored."""
    return "not between" if operator == "notBetween" else operator


_CF_TEXT_CRITERIA = {
    "contains": "containing",
    "notContains": "not containing",
    "beginsWith": "begins with",
    "endsWith": "ends with",
}


def _cf_value(text: str):
    """Number if numeric, else formula text."""
    try:
        return float(text)
    except ValueError:
        return text


def _font_fill_props(get) -> dict:
    """XlsxWriter props shared by cell styles and conditional formats;
    get(field) -> value or None."""
    props: dict = {}
    if get("bold"):
        props["bold"] = True
    if get("italic"):
        props["italic"] = True
    if get("underline"):
        props["underline"] = 1
    if get("strikethrough"):
        props["font_strikeout"] = True
    if get("fg"):
        props["font_color"] = get("fg")
    if get("bg"):
        props["bg_color"] = get("bg")
    return props


def _cf_options(rule, book) -> dict | None:
    """XlsxWriter conditional_format() options."""
    if rule.kind == "scale":
        colors = rule.colors
        names = ("min", "max") if len(colors) == 2 else ("min", "mid", "max")
        options = {"type": f"{len(colors)}_color_scale"}
        for name, color, (kind, text) in zip(names, colors, rule.scale_thresholds(), strict=True):
            options[f"{name}_color"] = color
            options[f"{name}_type"] = kind
            if kind not in ("min", "max"):
                options[f"{name}_value"] = float(text)
        return options
    options: dict = {"format": book.add_format(_font_fill_props(rule.changes().get))}
    if rule.stop:
        options["stop_if_true"] = True
    if rule.kind == "cell":
        options.update(type="cell", criteria=_xw_criteria(rule.operator))
        if rule.operator in ("between", "notBetween"):
            options.update(minimum=_cf_value(rule.values[0]), maximum=_cf_value(rule.values[1]))
        else:
            options["value"] = _cf_value(rule.values[0])
    elif rule.kind == "text":
        options.update(type="text", criteria=_CF_TEXT_CRITERIA[rule.operator], value=rule.values[0])
    elif rule.kind == "formula":
        options.update(type="formula", criteria="=" + rule.values[0])
    else:
        return None
    return options


_DV_VALIDATE = {
    "any": "any",
    "whole": "integer",
    "decimal": "decimal",
    "list": "list",
    "date": "date",
    "time": "time",
    "length": "length",
    "custom": "custom",
}
# core comparison operators -> XlsxWriter filter expressions
_XW_OPERATORS = {"=": "==", "<>": "!=", ">": ">", ">=": ">=", "<": "<", "<=": "<="}


def _utf16_cut(text: str, limit: int) -> str:
    """Cut to `limit` UTF-16 code units (Excel's limits)."""
    out, n = [], 0
    for ch in text:
        n += 2 if ord(ch) > 0xFFFF else 1
        if n > limit:
            break
        out.append(ch)
    return "".join(out)


def _dv_options(rule) -> dict:
    """XlsxWriter data_validation() options."""
    options: dict = {
        "validate": _DV_VALIDATE[rule.kind],
        "ignore_blank": rule.ignore_blank,
        "show_input": rule.show_prompt,
        "show_error": rule.show_error,
        "error_type": rule.severity,
    }
    if rule.prompt_title:
        options["input_title"] = _utf16_cut(rule.prompt_title, 32)
    if rule.prompt:
        options["input_message"] = _utf16_cut(rule.prompt, 255)
    if rule.error_title:
        options["error_title"] = _utf16_cut(rule.error_title, 32)
    if rule.error:
        options["error_message"] = _utf16_cut(rule.error, 255)
    # '=' strings are written as formulas
    formulas = ["=" + text for text in rule.values]
    if rule.kind == "list":
        options.update(source=formulas[0], dropdown=rule.dropdown)
    elif rule.kind == "custom":
        options["value"] = formulas[0]
    elif rule.kind != "any":
        options["criteria"] = _xw_criteria(rule.operator)
        if rule.operator.two_bounds:
            options.update(minimum=formulas[0], maximum=formulas[1])
        else:
            options["value"] = formulas[0]
    return options


# core.tables totals functions -> XlsxWriter total_function
_XW_TOTALS = {
    "average": "average",
    "count": "count",
    "countNums": "count_nums",
    "max": "max",
    "min": "min",
    "stdDev": "std_dev",
    "sum": "sum",
    "var": "var",
}


def _table_options(table) -> dict:
    """XlsxWriter add_table() options."""
    columns = []
    for column in table.columns:
        spec: dict = {"header": column.name}
        if column.total_function in _XW_TOTALS:
            spec["total_function"] = _XW_TOTALS[column.total_function]
        elif column.total_label:
            spec["total_string"] = column.total_label
        if column.formula:
            with suppress(ParseError):
                tree = parse_formula("=" + column.formula)
                spec["formula"] = to_formula(tree, file_form=True)
        columns.append(spec)
    return {
        "name": table.name,
        "header_row": table.header,
        "total_row": table.totals,
        "banded_rows": table.banded,
        "style": table.style,
        "autofilter": table.header and table.filter_buttons,
        "columns": columns,
    }


def _xw_url(link: Hyperlink) -> str:
    """XlsxWriter URL of a link: "internal:" for targets in the workbook."""
    return "internal:" + link.target[1:] if link.internal else link.target


def _is_number(value) -> bool:
    """A finite number in plain notation (file values may be numbers or text)."""
    return value is not None and number_from_text(str(value)) is not None


def _xw_operand(text: str) -> str:
    return text if _is_number(text) else '"' + text.replace('"', '""') + '"'


def _write_autofilter(ws, af) -> None:
    """Top N filters are not written (XlsxWriter); their rows stay hidden."""
    rng = af.range
    ws.autofilter(rng.top, rng.left, rng.bottom, rng.right)
    for c in af.criteria:
        col = rng.left + c.column
        if c.kind == "values":
            ws.filter_column_list(col, [v if v else "Blanks" for v in c.values])
        elif c.kind == "condition" and c.operands:
            value = c.operands[0]
            if c.operator == "between":
                ws.filter_column(
                    col,
                    f"x >= {_xw_operand(value)} and x <= {_xw_operand(c.operands[-1])}",
                )
            elif c.operator in filter_state.TEXT_CONDITIONS:
                pattern = {
                    "contains": "*{}*",
                    "notContains": "*{}*",
                    "beginsWith": "{}*",
                    "endsWith": "*{}",
                }[c.operator].format(value)
                op = "!=" if c.operator == "notContains" else "=="
                ws.filter_column(col, f"x {op} {_xw_operand(pattern)}")
            elif c.operator in _XW_OPERATORS:
                ws.filter_column(col, f"x {_XW_OPERATORS[c.operator]} {_xw_operand(value)}")


def _format_props(style: Style) -> dict:
    props = _font_fill_props(lambda field: getattr(style, field))
    if style.font:
        props["font_name"] = style.font
    if style.font_size:
        props["font_size"] = style.font_size
    if style.bg:
        props["pattern"] = 1
    if style.align in ("left", "center", "right", "justify"):
        props["align"] = style.align
    if style.valign != DEFAULT_STYLE.valign:
        props["valign"] = {"top": "top", "center": "vcenter", "bottom": "bottom"}[style.valign]
    if style.wrap:
        props["text_wrap"] = True
    if style.number_format and style.number_format != GENERAL:
        props["num_format"] = style.number_format
    for side in ("top", "bottom", "left", "right"):
        border = parse_border(getattr(style, f"border_{side}"))
        if border is not None:
            props[side] = _BORDER_OUT[border.line]
            if border.color:
                props[f"{side}_color"] = border.color
    diagonal = parse_border(style.border_diagonal)
    if diagonal is not None and (style.diagonal_down or style.diagonal_up):
        # XlsxWriter: 1 up, 2 down, 3 both
        props["diag_type"] = (1 if style.diagonal_up else 0) + (2 if style.diagonal_down else 0)
        props["diag_border"] = _BORDER_OUT[diagonal.line]
        if diagonal.color:
            props["diag_color"] = diagonal.color
    if style.locked is False:
        props["locked"] = False
    return props


def _would_intersect(tree) -> bool:
    """A legacy (non-dynamic array) formula would gain an '@'."""
    return legacy.from_file(legacy.to_legacy(tree), False) != tree


def _has_array_function(tree) -> bool:
    """Uses a function that would make XlsxWriter use a dynamic array and drop
    the '@' implied by the legacy form."""
    from xlsxwriter.worksheet import FUTURE_FUNCTIONS

    return any(FUTURE_FUNCTIONS.get(name, 0) > 0 for name in function_names(tree))


def _excel_formula(cell, dynamic: bool) -> str:
    """Excel form: _xlpm. params (XlsxWriter adds _xlfn.), full structured refs, A1#, @ and
    trim references as functions; '@' implied in non-dynamic formulas."""
    tree = cell.formula
    if tree is None:
        return cell.raw
    if not dynamic:
        tree = legacy.to_legacy(tree)
    if not _PARAMETER_FUNCTIONS & set(function_names(tree)):
        # differ in file form
        special = any(mark in cell.raw for mark in ("[", "#", "@", ".:", ":.", "TRIMRANGE"))
        return to_formula(tree, file_form=True) if special or tree != cell.formula else cell.raw
    return to_formula(_prefix_parameters(tree), file_form=True)


_PARAMETER_FUNCTIONS = frozenset({"LET", "LAMBDA"})


def _parameters(node: Call) -> set[str]:
    """Casefolded names a LET or LAMBDA call defines."""
    names = node.args[:-1:2] if node.name == "LET" else node.args[:-1]
    return {
        a.name.casefold()
        for a in names
        if isinstance(a, Optional) or (isinstance(a, Name) and a.sheet is None)
    }


def _local_names(tree) -> set[str]:
    return {
        name
        for node in walk(tree)
        if isinstance(node, Call) and node.name in _PARAMETER_FUNCTIONS
        for name in _parameters(node)
    }


def _prefix_parameters(tree):
    """_xlpm. prefix on LET/LAMBDA params and calls of their LAMBDAs."""

    def fn(node):
        if not (isinstance(node, Call) and node.name in _PARAMETER_FUNCTIONS):
            return None
        params = _parameters(node)

        def rename(inner):
            if isinstance(inner, Name) and inner.sheet is None and inner.name.casefold() in params:
                return Name("_xlpm." + inner.name)
            if isinstance(inner, Optional):  # [y]
                return Optional("_xlpm." + inner.name)
            if isinstance(inner, Call) and inner.name.casefold() in params:
                return Call("_xlpm." + inner.name, inner.args)
            return None

        return Call(node.name, tuple(transform(a, rename) for a in node.args))

    return transform(tree, fn)


def _future_prefixed(text: str) -> str:
    """Adds _xlfn. prefixes (XlsxWriter does so only in cells, not names)."""
    from xlsxwriter.worksheet import FUTURE_FUNCTIONS, RE_FUNCTION_NAME

    def expand(match):
        kind = FUTURE_FUNCTIONS.get(match.group(1))
        if not kind:
            return match.group(0)
        return ("_xlfn._xlws." if kind == 2 else "_xlfn.") + match.group(0)

    return RE_FUNCTION_NAME.sub(expand, text)


# chart groupings (core.model.chart) -> XlsxWriter subtypes
_SUBTYPES = {"clustered": None, "stacked": "stacked", "percent": "percent_stacked"}


def _excel_chart(book, chart: Chart):
    """XlsxWriter chart, None without usable series."""
    options = {"type": chart.kind}
    if chart.grouped and _SUBTYPES[chart.grouping]:
        options["subtype"] = _SUBTYPES[chart.grouping]
    if chart.kind == "scatter":
        options["subtype"] = "marker_only"
    out = book.add_chart(options)
    # combined charts: one XlsxWriter chart per other series type
    others: dict[str, object] = {}
    added = 0
    for s in chart.series:
        if not isinstance(s.values, (Ref, Area)):
            continue  # e.g. #REF!
        kind = chart_series.series_kind(chart, s)
        target = out
        if kind != chart.kind:
            if kind not in others:
                sub = {"type": kind}
                if kind != "line" and _SUBTYPES[chart.grouping]:
                    sub["subtype"] = _SUBTYPES[chart.grouping]
                others[kind] = book.add_chart(sub)
            target = others[kind]
        target.add_series(_excel_series(chart, s, kind))
        added += 1
    if not added:
        return None
    for sub in others.values():
        out.combine(sub)
    # else Excel titles single-series charts with the series name
    out.set_title({"name": chart.title} if chart.title else {"none": True})
    if chart.legend == "none":
        out.set_legend({"none": True})
    else:
        out.set_legend({"position": chart.legend})
    if chart.kind not in ("pie", "doughnut"):
        # XlsxWriter's x axis is horizontal (values in bar charts); scatter
        # has values on both
        x_axis = {"name": chart.x_title} if chart.x_title else {}
        y_axis = {"name": chart.y_title} if chart.y_title else {}
        value_axis = x_axis if chart.kind == "bar" else y_axis
        value_axis.update(_excel_scale(chart.value_axis))
        if chart.kind == "scatter":
            x_axis.update(_excel_scale(chart.x_axis))
        if x_axis:
            out.set_x_axis(x_axis)
        if y_axis:
            out.set_y_axis(y_axis)
        if chart_series.has_secondary(chart) and chart.secondary_axis != AUTO:
            # set on the parts holding secondary series
            kinds = {
                chart_series.series_kind(chart, x)
                for x in chart.series
                if chart_series.on_secondary(chart, x)
            }
            for kind in kinds:
                (out if kind == chart.kind else others[kind]).set_y2_axis(
                    _excel_scale(chart.secondary_axis)
                )
    return out


_TRENDLINES = {
    "linear": "linear",
    "exponential": "exponential",
    "logarithmic": "log",
    "power": "power",
    "polynomial": "polynomial",
    "moving_average": "moving_average",
}


def _excel_scale(scale: AxisScale) -> dict:
    out = {}
    if scale.min is not None:
        out["min"] = scale.min
    if scale.max is not None:
        out["max"] = scale.max
    if scale.number_format:
        out["num_format"] = scale.number_format
    return out


def _excel_series(chart: Chart, s: Series, kind: str) -> dict:
    """XlsxWriter add_series() options."""
    series = {"values": to_formula(s.values)}
    if isinstance(s.categories, (Ref, Area)):
        series["categories"] = to_formula(s.categories)
    if isinstance(s.name, String):
        series["name"] = s.name.value
    elif isinstance(s.name, (Ref, Area)):
        series["name"] = to_formula(s.name)
    pie = kind in ("pie", "doughnut")
    if chart.data_labels:
        series["data_labels"] = {"percentage": True} if pie else {"value": True}
    if s.color and not pie:  # pies use point colors
        fill = {"color": s.color}
        if kind == "line":
            series["line"] = fill
        elif kind == "scatter":
            series["marker"] = {"type": "circle", "fill": fill, "border": fill}
        else:
            series["fill"] = fill
    if pie and any(s.points):
        series["points"] = [{"fill": {"color": c}} if c else None for c in s.points]
    if chart_series.on_secondary(chart, s):
        series["y2_axis"] = True
    if s.trendline and not pie:
        trend = {"type": _TRENDLINES[s.trendline]}
        if s.trendline == "polynomial":
            trend["order"] = max(2, min(6, s.trend_order))
        elif s.trendline == "moving_average":
            trend["period"] = regression.moving_average_period(
                s.trend_order, _range_cell_count(s.values)
            )
        if trend.get("period", 2) is not None:  # too few points: none drawn either
            series["trendline"] = trend
    return series


def _range_cell_count(values) -> int | None:
    if isinstance(values, Ref):
        return 1
    if isinstance(values, Area) and values.kind == "cells":
        return values.range.size
    return None


def _links_elsewhere(tree) -> bool:
    return any(isinstance(n, (Ref, Area)) and n.book is not None for n in walk(tree))


def _value_for_file(value):
    """Formula result in XlsxWriter's form."""
    if isinstance(value, CellError):
        return value.code
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if value is None:
        return 0
    return value


class ExportResult(NamedTuple):
    """Counts of content written lossily."""

    as_values: int  # formulas written as values (external links)
    pictures_skipped: int  # formats XlsxWriter cannot write (SVG, WebP)
    pivots_as_values: int = 0  # pivot tables written as their output values
    etag: str | None = None  # of the written file (overwrite only)


def save(
    wb: Workbook, target: gfile.Target, overwrite: bool = False, etag: str | None = None
) -> ExportResult:
    """Write a new file: FileExistsError if it exists, unless overwrite specified. Built in memory
    first, so failures leave no file."""
    import xlsxwriter

    if not overwrite and gfile.exists(target):  # fail before the work; create() checks again
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), gfile.basename(target))
    result, data = _write_book(xlsxwriter, wb)
    if overwrite:
        return result._replace(etag=gfile.replace(target, data, etag))
    else:
        gfile.create(target, data)
    return result


def _write_book(xlsxwriter, wb: Workbook) -> tuple[ExportResult, bytes]:
    """(counts, file contents); XML patches applied after XlsxWriter."""
    out = io.BytesIO()
    book = xlsxwriter.Workbook(
        out,
        {
            "in_memory": True,
            "strings_to_numbers": False,
            "strings_to_formulas": False,
            "strings_to_urls": False,
            "use_future_functions": True,
        },
    )
    formats = _Formats(book)
    # {zip member: [(old, new)]} for what XlsxWriter cannot write
    patches: dict[str, list[tuple[str, str]]] = {}
    as_values = skipped = 0
    drawing_objects: list[dict] = []  # per worksheet: _SheetWriter.objects
    try:
        for sheet in wb.sheets:
            if sheet.chart is not None:  # chart sheet
                chartsheet = book.add_chartsheet(sheet.name)
                chart = _excel_chart(book, sheet.chart)
                if chart is not None:
                    chartsheet.set_chart(chart)
                if sheet.hidden:
                    chartsheet.hide()
                continue
            writer = _SheetWriter(book, sheet, formats, patches)
            writer.write()
            as_values += writer.as_values
            skipped += writer.pictures_skipped
            drawing_objects.append(writer.objects)
        # a hidden sheet cannot be active
        visible = [
            ws for ws, sheet in zip(book.worksheets(), wb.sheets, strict=True) if not sheet.hidden
        ]
        if visible:
            visible[0].activate()
        _write_names(book, wb, patches)
        if wb.protection is not None:
            patches.setdefault("xl/workbook.xml", []).append(
                ("<bookViews>", _workbook_protection_xml(wb.protection) + "<bookViews>")
            )
    finally:
        book.close()
    data = out.getvalue()
    for part, changes in _drawing_patches(data, drawing_objects).items():
        patches.setdefault(part, []).extend(changes)
    if patches:
        data = _patch_zip(data, patches)
    return ExportResult(as_values, skipped, sum(len(s.pivots) for s in wb.sheets)), data


class _Formats:
    """Cached XlsxWriter format per style (None for the default)."""

    def __init__(self, book):
        self.book = book
        self.cache: dict[Style, object] = {}

    def __call__(self, style: Style):
        if style == DEFAULT_STYLE:
            return None
        if style not in self.cache:
            self.cache[style] = self.book.add_format(_format_props(style))
        return self.cache[style]

    @functools.cached_property
    def locked(self):
        """Like the default, but still a format: a locked row format over
        unlocked columns."""
        return self.book.add_format({"locked": True})


class _SheetWriter:
    """write() orders parts as XlsxWriter needs (tables before cells, cells
    rewritten after merges and links)."""

    def __init__(self, book, sheet: Sheet, formats: _Formats, patches: dict):
        self.book, self.sheet, self.fmt, self.patches = book, sheet, formats, patches
        self.ws = book.add_worksheet(sheet.name)
        self.unlocked = formats(DEFAULT_STYLE.with_(locked=False))
        self.as_values = 0  # formulas written as values
        self.pictures_skipped = 0
        # written pictures/charts, in order
        self.objects: dict[str, list] = {"pic": [], "chart": []}

    def write(self) -> None:
        self.write_dimensions()
        self.write_sheet_options()
        self.write_tables()
        for (r, c), cell in sorted(self.sheet.cells.items()):
            self.write_cell(r, c, cell)
        self.write_merges()
        self.write_conditional()
        self.write_links()
        self.write_notes()
        self.write_validation()
        self.write_pictures()

    def style(self, style: Style, r: int, c: int) -> Style:
        """Lock flag unset in Exqui: the row's/column's (.xlsx cells have their own)."""
        if style.locked is None and not protection.line_locked(self.sheet, r, c):
            return style.with_(locked=False)
        return style

    def write_cell(self, r: int, c: int, cell) -> None:
        ws, f = self.ws, self.fmt(self.style(cell.style, r, c))
        value = cell.value
        spill = self.sheet.spills.get((r, c))
        if cell.formula is not None and cell.fallback is None and _links_elsewhere(cell.formula):
            self.as_values += 1  # XlsxWriter cannot write external links
            self.value(r, c, value, f)
            for rr, cc, ghost in self.sheet.iter_range(spill.area) if spill else ():
                if (rr, cc) != (r, c):
                    self.value(rr, cc, ghost.value, self.fmt(self.style(ghost.style, rr, cc)))
        elif (
            spill is not None
            or (r, c) in self.sheet.blocked_spills
            or (
                cell.formula is not None
                and (_would_intersect(cell.formula) or _has_array_function(cell.formula))
            )
        ):
            area = spill.area if spill is not None else Range.cell(r, c)
            ws.write_dynamic_array_formula(
                r,
                c,
                area.bottom,
                area.right,
                _excel_formula(cell, True),
                f,
                _value_for_file(value),
            )
        elif cell.formula is not None or (cell.raw.startswith("=") and len(cell.raw) > 1):
            # incl. unparsable ones: Excel may understand them
            ws.write_formula(r, c, _excel_formula(cell, False), f, _value_for_file(value))
        else:
            self.value(r, c, value, f)

    def value(self, r: int, c: int, value, f) -> None:
        ws = self.ws
        if value is None:
            ws.write_blank(r, c, None, f)
        elif isinstance(value, bool):
            ws.write_boolean(r, c, value, f)
        elif is_number(value):
            ws.write_number(r, c, value, f)
        elif isinstance(value, CellError):
            ws.write_formula(r, c, "=" + value.code, f, value.code)
        else:
            ws.write_string(r, c, str(value), f)

    # core.model.drawing behavior -> XlsxWriter object_position
    _OBJECT_POSITION = {"move_and_size": 1, "move": 2, "fixed": 3}

    def write_pictures(self) -> None:
        from xlsxwriter.image import Image as XlsxImage

        for d in self.sheet.drawings:
            if d.chart is not None:
                self.chart(d)
                continue
            if d.image is None:
                continue
            if d.image.extension not in XLSX_PICTURE_TYPES:
                self.pictures_skipped += 1
                continue
            data = io.BytesIO(d.image.data)
            try:
                native = XlsxImage(data)
            except Exception:  # unreadable for XlsxWriter
                self.pictures_skipped += 1
                continue
            _x, _y, w, h = anchoring.rect(self.sheet, d.anchor)
            # XlsxWriter size: width * scale * 96 / dpi px
            x_scale = w / (native.width * 96 / (native.x_dpi or 96)) if native.width else 1
            y_scale = h / (native.height * 96 / (native.y_dpi or 96)) if native.height else 1
            start = d.anchor.start
            options = self._object_options(d, x_scale, y_scale)
            options["image_data"] = io.BytesIO(d.image.data)
            if d.link is not None:
                options["url"] = _xw_url(d.link)
                if d.link.tooltip:
                    options["tip"] = d.link.tooltip
            name = d.name or "picture"
            self.ws.insert_image(start.row, start.col, f"{name}.{d.image.extension}", options)
            self.objects["pic"].append(d)

    def chart(self, d) -> None:
        """XlsxWriter scales from its default 480 × 288 px."""
        chart = _excel_chart(self.book, d.chart)
        if chart is None:
            return
        _x, _y, w, h = anchoring.rect(self.sheet, d.anchor)
        start = d.anchor.start
        self.ws.insert_chart(start.row, start.col, chart, self._object_options(d, w / 480, h / 288))
        self.objects["chart"].append(d)

    def _object_options(self, d, x_scale: float, y_scale: float) -> dict:
        """XlsxWriter placement options shared by pictures and charts."""
        start = d.anchor.start
        return {
            "x_offset": round(start.dx),
            "y_offset": round(start.dy),
            "x_scale": x_scale,
            "y_scale": y_scale,
            "object_position": self._OBJECT_POSITION[d.anchor.behavior],
            # else XlsxWriter uses the file name
            "description": d.alt_text,
        }

    def write_dimensions(self) -> None:
        """Sizes, hidden and filtered rows/columns, row/column lock flags."""
        ws, sheet = self.ws, self.sheet
        cols, rows = sheet.cols, sheet.rows
        _rows, used_cols = sheet.extent()

        def col_format(lock):
            return self.unlocked if lock is False else None

        def row_format(lock):
            return {None: None, False: self.unlocked, True: self.fmt.locked}[lock]

        ws.set_default_row(px_to_points(rows.default))
        last = MAX_COLS - 1 if cols.lock is False else max(used_cols, 26) - 1
        ws.set_column_pixels(0, last, cols.default, col_format(cols.lock))
        for col in sorted(set(cols.sizes) | cols.hidden | set(cols.locks)):
            options = {"hidden": True} if col in cols.hidden else None
            ws.set_column_pixels(
                col, col, cols.stored_size(col), col_format(cols.locked(col)), options
            )
        for row in sorted(set(rows.sizes) | rows.hidden | rows.filtered | set(rows.locks)):
            options = {"hidden": True} if rows.is_hidden(row) else None
            ws.set_row_pixels(row, rows.sizes.get(row), row_format(rows.locked(row)), options)

    def write_sheet_options(self) -> None:
        """AutoFilter, hidden sheet, frozen panes, protection."""
        ws, sheet = self.ws, self.sheet
        if sheet.autofilter is not None:
            _write_autofilter(ws, sheet.autofilter)
        if sheet.hidden:
            ws.hide()
        if sheet.freeze_rows or sheet.freeze_cols:
            ws.freeze_panes(sheet.freeze_rows, sheet.freeze_cols)
        if sheet.protection is not None:
            _protect(ws, sheet.protection, len(self.book.worksheets()), self.patches)
        for edit in sheet.edit_ranges:
            _edit_range(ws, edit, len(self.book.worksheets()), self.patches)
        if sheet.scenarios:  # XlsxWriter cannot write them
            xml = _scenarios_xml(sheet.scenarios)
            self.patches.setdefault(
                f"xl/worksheets/sheet{len(self.book.worksheets())}.xml", []
            ).append((None, lambda text: _insert_scenarios(text, xml)))

    def write_tables(self) -> None:
        # before cells: add_table() writes plain headers, real cells overwrite
        for table in self.sheet.tables:
            rng = table.range
            self.ws.add_table(rng.top, rng.left, rng.bottom, rng.right, _table_options(table))

    def write_merges(self) -> None:
        for m in self.sheet.merges:
            # merge_range() writes the first cell: rewrite the real one
            anchor = self.sheet.cell(m.top, m.left)
            style = anchor.style if anchor else DEFAULT_STYLE
            f = self.fmt(self.style(style, m.top, m.left))
            self.ws.merge_range(m.top, m.left, m.bottom, m.right, "", f)
            if anchor is not None:
                self.write_cell(m.top, m.left, anchor)

    def write_conditional(self) -> None:
        for rule in self.sheet.conditional:
            options = _cf_options(rule, self.book)
            if options is not None:
                self._ranged(self.ws.conditional_format, rule.ranges, options)

    def write_links(self) -> None:
        for (r, c), link in sorted(self.sheet.links.items()):
            # write_url() writes a string: rewrite the real cell
            cell = self.sheet.cell(r, c)
            self.ws.write_url(r, c, _xw_url(link), None, None, link.tooltip or None)
            if cell is not None:
                self.write_cell(r, c, cell)

    def write_notes(self) -> None:
        for (r, c), note in sorted(self.sheet.notes.items()):
            options = {"author": note.author} if note.author else {}
            if note.visible:
                options["visible"] = True
            self.ws.write_comment(r, c, note.text, options)

    def write_validation(self) -> None:
        for rule in self.sheet.validation:
            # top-left range first, as the importer expects
            rule = validation.reanchored(
                rule, tuple(sorted(rule.ranges, key=lambda r: (r.top, r.left)))
            )
            self._ranged(self.ws.data_validation, rule.ranges, _dv_options(rule))

    @staticmethod
    def _ranged(method, ranges, options: dict) -> None:
        """First range as position, all as multi_range."""
        first = ranges[0]
        if len(ranges) > 1:
            options["multi_range"] = " ".join(r.to_a1() for r in ranges)
        method(first.top, first.left, first.bottom, first.right, options)


def _write_names(book, wb: Workbook, patches: dict) -> None:
    """Workbook and sheet names (Sheet!Name); hidden flags and comments
    patched into workbook.xml."""
    for scope, defined in all_names(wb):
        name = defined.name if scope is None else f"{quote_sheet(scope.name)}!{defined.name}"
        text = to_formula(_prefix_parameters(defined.target), file_form=True)
        book.define_name(name, _future_prefixed(text))
        if defined.hidden or defined.comment:
            old = f'<definedName name="{escape(defined.name, _QUOTES)}"'
            if scope is not None:
                old += f' localSheetId="{wb.sheets.index(scope)}"'
            extra = ' hidden="1"' if defined.hidden else ""
            if defined.comment:
                extra += f' comment="{escape(defined.comment, _QUOTES)}"'
            patches.setdefault("xl/workbook.xml", []).append((old, old + extra))


def _protect(ws, sheet_protection, number: int, patches) -> None:
    """Iterated-hash passwords (imported) are patched into the XML."""
    options = {
        action.value: sheet_protection.allows(action) for action in protection.ActionProtection
    }
    ws.protect("", options)
    password = sheet_protection.password
    if password is None:
        return
    if not password.algorithm:
        ws.protect_options["password"] = password.hash  # already hashed
        return
    attrs = _hash_attrs("", password)
    patches.setdefault(f"xl/worksheets/sheet{number}.xml", []).append(
        ("<sheetProtection ", f"<sheetProtection {attrs} ")
    )


def _edit_range(ws, edit, number: int, patches) -> None:
    """Allow Edit Range with its imported password hash (XlsxWriter only hashes
    plain passwords: legacy hashes go in directly, iterated ones are patched
    into the XML)."""
    sqref = " ".join(rng.to_a1() for rng in edit.ranges)
    password = edit.password
    legacy = password.hash if password is not None and not password.algorithm else None
    ws.protected_ranges.append((sqref, edit.name, legacy))
    ws.num_protected_ranges += 1
    if password is not None and password.algorithm:
        name = f'name="{escape(edit.name, _QUOTES)}"/>'
        patches.setdefault(f"xl/worksheets/sheet{number}.xml", []).append(
            (name, f"{name[:-2]} {_hash_attrs('', password)}/>")
        )


# elements that follow <scenarios> in a worksheet (CT_Worksheet order);
# XlsxWriter always writes <pageMargins>
_AFTER_SCENARIOS = (
    "<autoFilter",
    "<sortState",
    "<dataConsolidate",
    "<customSheetViews",
    "<mergeCells",
    "<phoneticPr",
    "<conditionalFormatting",
    "<dataValidations",
    "<hyperlinks",
    "<printOptions",
    "<pageMargins",
)


def _scenarios_xml(scenarios: list) -> str:
    out = []
    for s in scenarios:
        attrs = f'name="{escape(s.name, _QUOTES)}" count="{len(s.cells)}"'
        if s.locked:
            attrs += ' locked="1"'
        if s.hidden:
            attrs += ' hidden="1"'
        if s.user:
            attrs += f' user="{escape(s.user, _QUOTES)}"'
        if s.comment:
            attrs += f' comment="{escape(s.comment, _QUOTES)}"'
        cells = "".join(
            f'<inputCells r="{cell_name(*pos)}" val="{escape(raw.removeprefix(chr(39)), _QUOTES)}"/>'
            for pos, raw in s.cells
        )
        out.append(f"<scenario {attrs}>{cells}</scenario>")
    return "<scenarios>" + "".join(out) + "</scenarios>"


def _insert_scenarios(text: str, xml: str) -> str:
    at = min((i for tag in _AFTER_SCENARIOS if (i := text.find(tag)) >= 0), default=-1)
    if at < 0:
        raise ValueError("cannot place scenarios in the sheet XML")
    return text[:at] + xml + text[at:]


def _hash_attrs(prefix: str, password) -> str:
    def name(attr: str) -> str:
        return prefix + attr[0].upper() + attr[1:] if prefix else attr

    return " ".join(
        f"{name(attr)}={quoteattr(str(value))}"
        for attr, value in (
            ("algorithmName", password.algorithm),
            ("hashValue", password.hash),
            ("saltValue", password.salt),
            ("spinCount", password.spin),
        )
    )


def _workbook_protection_xml(wb_protection) -> str:
    attrs = []
    password = wb_protection.password
    if password is not None:
        if password.algorithm:
            attrs.append(_hash_attrs("workbook", password))
        else:
            attrs.append(f"workbookPassword={quoteattr(str(password.hash))}")
    if wb_protection.structure:
        attrs.append('lockStructure="1"')
    if wb_protection.windows:
        attrs.append('lockWindows="1"')
    return "<workbookProtection " + " ".join(attrs) + "/>"


_QUOTES = {'"': "&quot;"}


def _drawing_patches(data: bytes, objects: list[dict]) -> dict:
    """Patches for drawing attributes XlsxWriter cannot write (names, crop,
    rotation, flip, border). Drawing parts list objects in written order,
    per kind."""
    patches: dict[str, list[tuple[str, str]]] = {}
    if not any(_needs_patch(d) for kinds in objects for d in kinds["pic"] + kinds["chart"]):
        return patches
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for part, kinds in zip(_worksheet_parts(archive), objects, strict=True):
            drawing = next(
                (
                    t
                    for t in _relationships(archive, part).values()
                    if "/drawings/" in t and t.endswith(".xml")
                ),
                None,
            )
            if drawing is None:
                continue
            old = archive.read(drawing).decode("utf-8")
            pending = {kind: iter(kinds[kind]) for kind in kinds}

            def patched(match, pending=pending):
                kind = "pic" if match.group(1) == "pic" else "chart"
                d = next(pending[kind], None)
                return _patch_object(match.group(0), d) if d is not None else match.group(0)

            new = re.sub(
                r"<xdr:(pic|graphicFrame)\b[^>]*>.*?</xdr:\1>",
                patched,
                old,
                flags=re.DOTALL,
            )
            if new != old:
                patches[drawing] = [(old, new)]
    return patches


def _needs_patch(d) -> bool:
    return (
        bool(d.name)
        or d.crop != NO_CROP
        or bool(d.rotation)
        or d.flip_h
        or d.flip_v
        or d.border is not None
    )


def _patch_object(xml: str, d) -> str:
    """<xdr:pic>/<xdr:graphicFrame> element with d's extra attributes."""
    if d.name:
        xml = re.sub(
            r'(<xdr:cNvPr\b[^>]*?\bname=)"[^"]*"',
            lambda m: f'{m.group(1)}"{escape(d.name, _QUOTES)}"',
            xml,
            count=1,
        )
    if d.crop != NO_CROP:
        values = " ".join(
            f'{side}="{round(v * 100000)}"' for side, v in zip("ltrb", d.crop, strict=True)
        )
        xml = re.sub(
            r"(<a:blip\b[^>]*/>|</a:blip>)",
            lambda m: m.group(1) + f"<a:srcRect {values}/>",
            xml,
            count=1,
        )
    attrs = ""
    if d.rotation:
        attrs += f' rot="{round(d.rotation * 60000)}"'
    if d.flip_h:
        attrs += ' flipH="1"'
    if d.flip_v:
        attrs += ' flipV="1"'
    if attrs:
        xml = xml.replace("<a:xfrm", "<a:xfrm" + attrs, 1)
    if d.border is not None:
        color, width = d.border
        line = (
            f'<a:ln w="{round(width * _EMU_PER_PX)}"><a:solidFill>'
            f'<a:srgbClr val="{color.lstrip("#").upper()}"/></a:solidFill></a:ln>'
        )
        xml = re.sub(r"(</a:prstGeom>)", lambda m: m.group(1) + line, xml, count=1)
    return xml


def _patch_zip(data: bytes, patches: dict[str, list[tuple]]) -> bytes:
    """Zip `data` with the first occurrence of each old text replaced in its
    members; a patch (None, fn) replaces the member's text by fn(text)."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            member = src.read(info.filename)
            for old, new in patches.get(info.filename, ()):
                text = member.decode("utf-8")
                if old is None:
                    member = new(text).encode("utf-8")
                    continue
                if old not in text:
                    raise ValueError(f"cannot patch {info.filename}")
                member = text.replace(old, new, 1).encode("utf-8")
            dst.writestr(info, member)
    return out.getvalue()
