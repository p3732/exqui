# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Workbook -> OpenDocument spreadsheet (ODF 1.3, LibreOffice's conditional formats).

Formulas carry their results; spills become matrix formulas. What ODF cannot
hold is listed in the result.
"""

import errno
import io
import itertools
import os
import zipfile
from dataclasses import replace
from typing import NamedTuple
from xml.sax.saxutils import escape, quoteattr

from ...base import dates
from ...base.address import MAX_COLS, MAX_ROWS, Range
from ...base.values import CellError, is_number
from ...features import anchoring
from ...formula import ParseError, legacy, parse_formula
from ...formula.nodes import Area, Ref, transform, walk
from ...model import tables as table_model
from ...model.borders import parse_border
from ...model.drawing import NO_CROP
from ...model.names import all_names
from ...model.sheet import DEFAULT_STYLE, Sheet, Style
from ...model.workbook import Workbook
from ...text.formatting import GENERAL, format_value
from ...util.image_type import image_type
from .. import gfile
from . import charts, numbers
from . import formula as odf_formula
from .common import (
    CHART_MIMETYPE,
    MIMETYPE,
    XMLNS,
    address,
    cell_text,
    inline,
    paragraphs,
    pt_length,
    px_length,
    quote_sheet,
    range_address,
)

ODS_EXTENSIONS = (".ods",)

# size (px) of a chart sheet's chart, put on a sheet (ODF has no chart sheets)
_CHART_SHEET_SIZE = (800.0, 500.0)
_MIME = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "tiff": "image/tiff",
}


class ExportResult(NamedTuple):
    """What was written lossily."""

    as_values: int = 0  # formulas linking other workbooks, written as values
    pictures_skipped: int = 0
    pivots_as_values: int = 0
    etag: str | None = None  # of the written file (overwrite only)
    lost: tuple[str, ...] = ()  # user texts of features not written


def save(
    wb: Workbook, target: gfile.Target, overwrite: bool = False, etag: str | None = None
) -> ExportResult:
    """New file (FileExistsError if it exists, unless overwrite); built in memory
    first, so failures leave no file."""
    if not overwrite and gfile.exists(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), gfile.basename(target))
    result, data = to_bytes(wb)
    if overwrite:
        return result._replace(etag=gfile.replace(target, data, etag))
    gfile.create(target, data)
    return result


def to_bytes(wb: Workbook) -> tuple[ExportResult, bytes]:
    writer = _Writer(wb)
    content = writer.content()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        # mimetype first, uncompressed (ODF packaging)
        z.writestr(zipfile.ZipInfo("mimetype"), MIMETYPE, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr("styles.xml", writer.styles_xml())
        z.writestr("settings.xml", writer.settings_xml())
        z.writestr("meta.xml", _META)
        for path, data, _mime in writer.files:
            z.writestr(path, data)
        z.writestr("META-INF/manifest.xml", writer.manifest())
    return writer.result(), out.getvalue()


_META = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f'<office:document-meta {XMLNS} office:version="1.3">'
    "<office:meta><meta:generator>Exqui</meta:generator></office:meta>"
    "</office:document-meta>"
)


# ------------------------------------------------------------------ styles


def _border_spec(spec: str | None) -> str | None:
    border = parse_border(spec)
    if border is None:
        return None
    width, line = {
        "thin": ("0.74pt", "solid"),
        "medium": ("1.76pt", "solid"),
        "thick": ("2.49pt", "solid"),
        "dashed": ("0.74pt", "dashed"),
        "dotted": ("0.74pt", "dotted"),
        "double": ("2.6pt", "double"),
    }[border.line]
    return f"{width} {line} {border.color or '#000000'}"


_ALIGN = {"left": "start", "center": "center", "right": "end", "justify": "justify"}
_VALIGN = {"top": "top", "bottom": "bottom"}


class _StyleNames:
    """Names automatic cell, data, column and row styles as needed."""

    def __init__(self):
        self.cells: dict[Style, str] = {}
        self.data: dict[str, str] = {}
        self.columns: dict[int, str] = {}
        self.rows: dict[int, str] = {}
        self.fonts: set[str] = set()
        self.conditional: dict[tuple, str] = {}

    def cell(self, style: Style) -> str | None:
        if style == DEFAULT_STYLE:
            return None
        if style not in self.cells:
            self.cells[style] = f"ce{len(self.cells) + 1}"
            if style.number_format != GENERAL and style.number_format not in self.data:
                self.data[style.number_format] = f"N{len(self.data) + 1}"
            if style.font:
                self.fonts.add(style.font)
        return self.cells[style]

    def column(self, width: int) -> str:
        return self.columns.setdefault(width, f"co{len(self.columns) + 1}")

    def row(self, height: int) -> str:
        return self.rows.setdefault(height, f"ro{len(self.rows) + 1}")

    def conditional_style(self, fmt: tuple) -> str:
        return self.conditional.setdefault(fmt, f"ExquiConditional{len(self.conditional) + 1}")

    def cell_xml(self) -> str:
        out = []
        for style, name in self.cells.items():
            data = ""
            if style.number_format != GENERAL:
                data = f' style:data-style-name="{self.data[style.number_format]}"'
            out.append(
                f'<style:style style:name="{name}" style:family="table-cell"'
                f' style:parent-style-name="Default"{data}>{_properties(style)}</style:style>'
            )
        return "".join(out)

    def data_xml(self) -> str:
        return "".join("".join(numbers.to_styles(code, name)) for code, name in self.data.items())

    def line_xml(self) -> str:
        out = [
            f'<style:style style:name="{name}" style:family="table-column">'
            f'<style:table-column-properties style:column-width="{px_length(width)}"/>'
            "</style:style>"
            for width, name in self.columns.items()
        ]
        out += [
            f'<style:style style:name="{name}" style:family="table-row">'
            f'<style:table-row-properties style:row-height="{px_length(height)}"'
            ' style:use-optimal-row-height="false"/></style:style>'
            for height, name in self.rows.items()
        ]
        out.append(
            '<style:style style:name="ta1" style:family="table">'
            '<style:table-properties table:display="true"/></style:style>'
            '<style:style style:name="ta2" style:family="table">'
            '<style:table-properties table:display="false"/></style:style>'
        )
        return "".join(out)

    def font_xml(self) -> str:
        return "".join(
            f"<style:font-face style:name={quoteattr(f)} svg:font-family={quoteattr(_family(f))}/>"
            for f in sorted(self.fonts)
        )

    def conditional_xml(self) -> str:
        out = []
        for fmt, name in self.conditional.items():
            changes = dict(fmt)
            text = _text_properties(changes)
            cell = ""
            if changes.get("bg"):
                cell = f'<style:table-cell-properties fo:background-color="{changes["bg"]}"/>'
            out.append(
                f'<style:style style:name="{name}" style:family="table-cell"'
                f' style:parent-style-name="Default">{cell}{text}</style:style>'
            )
        return "".join(out)


def _family(font: str) -> str:
    return f"'{font}'" if " " in font else font


def _text_properties(p: dict, font: str | None = None, size: float | None = None) -> str:
    attrs = []
    if p.get("bold"):
        attrs.append(
            ' fo:font-weight="bold" style:font-weight-asian="bold" style:font-weight-complex="bold"'
        )
    if p.get("italic"):
        attrs.append(
            ' fo:font-style="italic" style:font-style-asian="italic"'
            ' style:font-style-complex="italic"'
        )
    if p.get("underline"):
        attrs.append(
            ' style:text-underline-style="solid" style:text-underline-width="auto"'
            ' style:text-underline-color="font-color"'
        )
    if p.get("strikethrough"):
        attrs.append(' style:text-line-through-style="solid" style:text-line-through-type="single"')
    if p.get("fg"):
        attrs.append(f' fo:color="{p["fg"]}"')
    if font:
        attrs.append(f" style:font-name={quoteattr(font)}")
    if size:
        attrs.append(f' fo:font-size="{pt_length(size)}"')
    return f"<style:text-properties{''.join(attrs)}/>" if attrs else ""


def _properties(style: Style) -> str:
    cell = []
    if style.bg:
        cell.append(f' fo:background-color="{style.bg}"')
    for side in ("top", "bottom", "left", "right"):
        spec = _border_spec(getattr(style, f"border_{side}"))
        if spec:
            cell.append(f' fo:border-{side}="{spec}"')
    diagonal = _border_spec(style.border_diagonal)
    if diagonal and style.diagonal_down:
        cell.append(f' style:diagonal-tl-br="{diagonal}"')
    if diagonal and style.diagonal_up:
        cell.append(f' style:diagonal-bl-tr="{diagonal}"')
    if style.valign in _VALIGN:
        cell.append(f' style:vertical-align="{_VALIGN[style.valign]}"')
    else:
        cell.append(' style:vertical-align="middle"')
    if style.wrap:
        cell.append(' fo:wrap-option="wrap"')
    if style.locked is False:
        cell.append(' style:cell-protect="none"')
    paragraph = ""
    if style.align in _ALIGN:
        cell.append(' style:text-align-source="fix"')
        paragraph = f'<style:paragraph-properties fo:text-align="{_ALIGN[style.align]}"/>'
    text = _text_properties(
        {
            "bold": style.bold,
            "italic": style.italic,
            "underline": style.underline,
            "strikethrough": style.strikethrough,
            "fg": style.fg,
        },
        style.font,
        style.font_size,
    )
    cells = f"<style:table-cell-properties{''.join(cell)}/>" if cell else ""
    return cells + paragraph + text


# ------------------------------------------------------------------ values


def _iso_duration(days: float) -> str:
    sign = "-" if days < 0 else ""
    seconds = round(abs(days) * 86400, 3)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{sign}PT{int(hours):02d}H{int(minutes):02d}M{secs:06.3f}S".replace(".000S", "S")


def _value_attrs(value, number_format: str) -> tuple[str, str]:
    """(value attributes, display text)."""
    if value is None:
        return "", ""
    text = format_value(value, number_format)
    if isinstance(value, bool):
        flag = "true" if value else "false"
        return (
            (
                f' office:value-type="boolean" office:boolean-value="{flag}"'
                ' calcext:value-type="boolean"'
            ),
            text,
        )
    if isinstance(value, CellError):
        return ' office:value-type="string" office:string-value="" calcext:value-type="error"', text
    if is_number(value):
        x = float(value)
        kind = numbers.value_type(number_format) if number_format != GENERAL else "float"
        if kind == "date":
            try:
                stamp = dates.from_serial(x)
            except OverflowError, ValueError:
                kind = "float"
            else:
                iso = stamp.isoformat(
                    timespec="seconds" if stamp.microsecond == 0 else "milliseconds"
                )
                iso = iso.removesuffix("T00:00:00")
                return (
                    f' office:value-type="date" office:date-value="{iso}" calcext:value-type="date"',
                    text,
                )
        if kind == "time":
            return (
                (
                    f' office:value-type="time" office:time-value="{_iso_duration(x)}"'
                    ' calcext:value-type="time"'
                ),
                text,
            )
        number = repr(x) if x != int(x) or abs(x) >= 1e15 else str(int(x))
        if kind == "percentage":
            return (
                (
                    f' office:value-type="percentage" office:value="{number}"'
                    ' calcext:value-type="percentage"'
                ),
                text,
            )
        return (
            f' office:value-type="float" office:value="{number}" calcext:value-type="float"',
            text,
        )
    return ' office:value-type="string" calcext:value-type="string"', str(value)


def _needs_matrix(tree) -> bool:
    """Read back as an ordinary formula, tree would gain an '@'."""
    return legacy.from_file(legacy.to_legacy(tree), False) != tree


def _trims_as_ranges(tree, wb: Workbook, sheet: Sheet | None):
    """As the range covered now; LibreOffice has no trim references. sheet: the formula's own."""
    if not any(isinstance(n, Area) and n.trim for n in walk(tree)):
        return tree

    def fix(node):
        if not (isinstance(node, Area) and node.trim):
            return None
        plain = replace(node, trim_leading=False, trim_trailing=False)
        first = sheet if node.sheet is None else wb.sheet_by_name(node.sheet)
        if node.book is not None or first is None:
            return plain
        sheets = [first]
        if node.sheet_end is not None:
            last = wb.sheet_by_name(node.sheet_end)
            if last is None:
                return plain
            i, j = sorted((wb.sheets.index(first), wb.sheets.index(last)))
            sheets = wb.sheets[i : j + 1]
        found = [s.trimmed(node.range, node.trim, node.trim) for s in sheets if s.chart is None]
        ranges = [r for r in found if r is not None]
        if not ranges:  # empty: first cell, as when evaluating
            ranges = [Range.cell(node.top, node.left)]
        return replace(
            plain,
            top=min(r.top for r in ranges),
            left=min(r.left for r in ranges),
            bottom=max(r.bottom for r in ranges),
            right=max(r.right for r in ranges),
            kind="cells",
        )

    return transform(tree, fix)


def _links_elsewhere(tree) -> bool:
    return any(isinstance(n, (Ref, Area)) and n.book is not None for n in walk(tree))


def _link_href(target: str) -> str:
    """ "#'Sheet 2'!A1" -> "#'Sheet 2'.A1" (ODF's form)."""
    if not target.startswith("#"):
        return target
    try:
        node = parse_formula("=" + target[1:])
    except ParseError:
        return target
    if isinstance(node, (Ref, Area)) and node.book is None and node.sheet_end is None:
        return "#" + address(node, sheet_abs=False)
    return target


# ------------------------------------------------------------------ writer


class _CellPlace(NamedTuple):
    row: int
    col: int
    cell: object  # Cell or None
    merge: Range | None  # spanned from this cell
    attrs: str  # validation name
    covered: bool  # inside a merge, not its first cell


class _Writer:
    def __init__(self, wb: Workbook):
        self.wb = wb
        self.styles = _StyleNames()
        self.files: list[tuple[str, bytes, str]] = []  # (path, data, media type)
        self.objects: list[str] = []  # "Object 1", …
        self.as_values = 0
        self.lost: dict[str, int] = {}
        self.validation_names: dict[int, str] = {}  # id(rule) -> name
        self.validation_xml: list[str] = []
        self.picture_count = 0

    def lose(self, what: str) -> None:
        self.lost[what] = self.lost.get(what, 0) + 1

    def result(self) -> ExportResult:
        pivots = sum(len(s.pivots) for s in self.wb.sheets)
        return ExportResult(self.as_values, 0, pivots, None, tuple(self.lost))

    # -------------------------------------------------------------- content

    def content(self) -> str:
        wb = self.wb
        for sheet in wb.sheets:
            for rule in sheet.validation:
                self._validation(sheet, rule)
        tables = [self._table(sheet) for sheet in wb.sheets]
        names = self._names(None)
        if wb.protection is not None:
            self.lose(_("workbook protection"))
        validations = ""
        if self.validation_xml:
            validations = (
                f"<table:content-validations>{''.join(self.validation_xml)}"
                "</table:content-validations>"
            )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<office:document-content {XMLNS} office:version="1.3">'
            f"<office:font-face-decls>{self.styles.font_xml()}</office:font-face-decls>"
            "<office:automatic-styles>"
            f"{self.styles.line_xml()}{self.styles.data_xml()}{self.styles.cell_xml()}"
            "</office:automatic-styles>"
            "<office:body><office:spreadsheet>"
            f"{validations}{''.join(tables)}{names}"
            "</office:spreadsheet></office:body></office:document-content>"
        )

    def styles_xml(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<office:document-styles {XMLNS} office:version="1.3">'
            f"<office:font-face-decls>{self.styles.font_xml()}</office:font-face-decls>"
            "<office:styles>"
            '<style:style style:name="Default" style:family="table-cell"/>'
            f"{self.styles.conditional_xml()}"
            "</office:styles>"
            "</office:document-styles>"
        )

    def settings_xml(self) -> str:
        entries = []
        for sheet in self.wb.sheets:
            items = []
            if sheet.freeze_cols:
                items += [
                    ("HorizontalSplitMode", "short", 2),
                    ("HorizontalSplitPosition", "int", sheet.freeze_cols),
                    ("PositionLeft", "int", 0),
                    ("PositionRight", "int", sheet.freeze_cols),
                ]
            if sheet.freeze_rows:
                items += [
                    ("VerticalSplitMode", "short", 2),
                    ("VerticalSplitPosition", "int", sheet.freeze_rows),
                    ("PositionTop", "int", 0),
                    ("PositionBottom", "int", sheet.freeze_rows),
                ]
            if sheet.freeze_cols or sheet.freeze_rows:
                pane = 2 if sheet.freeze_rows else 3
                items.append(("ActiveSplitRange", "short", pane))
            if not items:
                continue
            body = "".join(
                f'<config:config-item config:name="{n}" config:type="{t}">{v}</config:config-item>'
                for n, t, v in items
            )
            entries.append(
                f"<config:config-item-map-entry config:name={quoteattr(sheet.name)}>"
                f"{body}</config:config-item-map-entry>"
            )
        visible = self.wb.visible_sheets()
        active = visible[0].name if visible else self.wb.sheets[0].name
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<office:document-settings {XMLNS} office:version="1.3"><office:settings>'
            '<config:config-item-set config:name="ooo:view-settings">'
            '<config:config-item-map-indexed config:name="Views"><config:config-item-map-entry>'
            '<config:config-item config:name="ViewId" config:type="string">view1</config:config-item>'
            f'<config:config-item-map-named config:name="Tables">{"".join(entries)}'
            "</config:config-item-map-named>"
            '<config:config-item config:name="ActiveTable" config:type="string">'
            f"{escape(active)}</config:config-item>"
            "</config:config-item-map-entry></config:config-item-map-indexed>"
            "</config:config-item-set></office:settings></office:document-settings>"
        )

    def manifest(self) -> str:
        entries = [
            (
                f'<manifest:file-entry manifest:full-path="/" manifest:version="1.3"'
                f' manifest:media-type="{MIMETYPE}"/>'
            ),
        ]
        for path in ("content.xml", "styles.xml", "settings.xml", "meta.xml"):
            entries.append(
                f'<manifest:file-entry manifest:full-path="{path}" manifest:media-type="text/xml"/>'
            )
        for obj in self.objects:
            entries.append(
                f"<manifest:file-entry manifest:full-path={quoteattr(obj + '/')}"
                f' manifest:version="1.3" manifest:media-type="{CHART_MIMETYPE}"/>'
            )
        for path, _data, mime in self.files:
            entries.append(
                f"<manifest:file-entry manifest:full-path={quoteattr(path)}"
                f" manifest:media-type={quoteattr(mime)}/>"
            )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"'
            ' manifest:version="1.3">' + "".join(entries) + "</manifest:manifest>"
        )

    # --------------------------------------------------------------- sheets

    def _table(self, sheet: Sheet) -> str:
        style = "ta2" if sheet.hidden else "ta1"
        head = f'<table:table table:name={quoteattr(sheet.name)} table:style-name="{style}">'
        if sheet.chart is not None:
            self.lose(_("chart sheets (saved as sheets with the chart)"))
            w, h = _CHART_SHEET_SIZE
            frame = self._chart_frame(sheet, sheet.chart, 0, 0, 0.0, 0.0, w, h, "Chart 1", "", "")
            column = f'<table:table-column table:style-name="{self.styles.column(100)}"/>'
            row = "<table:table-row><table:table-cell/></table:table-row>"
            return f"{head}<table:shapes>{frame}</table:shapes>{column}{row}</table:table>"
        self._report_losses(sheet)
        in_cells, fixed = self._frames(sheet)
        shapes = f"<table:shapes>{''.join(fixed)}</table:shapes>" if fixed else ""
        body = self._columns(sheet) + self._rows(sheet, in_cells)
        return f"{head}{shapes}{body}{self._names(sheet)}{self._conditional(sheet)}</table:table>"

    def _report_losses(self, sheet: Sheet) -> None:
        if sheet.tables:
            self.lose(_("tables (saved as plain cells)"))
        if sheet.autofilter is not None or any(t.criteria for t in sheet.tables):
            self.lose(_("filters"))
        if sheet.protection is not None or sheet.edit_ranges:
            self.lose(_("sheet protection"))
        if sheet.scenarios:
            self.lose(_("scenarios"))

    def _columns(self, sheet: Sheet) -> str:
        out = []
        for first, count, size, hidden in _line_runs(sheet.cols, MAX_COLS):
            repeat = f' table:number-columns-repeated="{count}"' if count > 1 else ""
            visibility = ' table:visibility="collapse"' if hidden else ""
            out.append(
                f'<table:table-column table:style-name="{self.styles.column(size)}"{repeat}'
                f'{visibility} table:default-cell-style-name="Default"/>'
            )
        return "".join(out)

    def _rows(self, sheet: Sheet, frames: dict) -> str:
        by_row: dict[int, dict[int, object]] = {}
        for (r, c), cell in sheet.cells.items():
            by_row.setdefault(r, {})[c] = cell
        special = set(by_row)
        special.update(r for r, _c in sheet.notes)
        special.update(r for r, _c in sheet.links)
        special.update(r for r, _c in sheet.spilled)
        special.update(r for r, _c in frames)
        merge_rows: dict[int, list[Range]] = {}
        for m in sheet.merges:
            for r in range(m.top, m.bottom + 1):
                merge_rows.setdefault(r, []).append(m)
        special.update(merge_rows)
        rules = [(rule, self.validation_names[id(rule)]) for rule in sheet.validation]
        bounds = {0, MAX_ROWS}
        for r in special:
            bounds.update((r, r + 1))
        for rule, _name in rules:
            for rng in rule.ranges:
                bounds.update((rng.top, rng.bottom + 1))
        for k in itertools.chain(sheet.rows.sizes, sheet.rows.hidden, sheet.rows.filtered):
            bounds.update((k, k + 1))
        edges = sorted(b for b in bounds if b <= MAX_ROWS)
        out = []
        for top, end in itertools.pairwise(edges):
            spans = [
                (rng.left, rng.right, name)
                for rule, name in rules
                for rng in rule.ranges
                if rng.top <= top <= rng.bottom
            ]
            cells = self._row_cells(
                sheet, top, by_row.get(top, {}), merge_rows.get(top, ()), spans, frames
            )
            height = sheet.rows.stored_size(top)
            attrs = f' table:style-name="{self.styles.row(height)}"'
            if end - top > 1:
                attrs += f' table:number-rows-repeated="{end - top}"'
            if top in sheet.rows.filtered:
                attrs += ' table:visibility="filter"'
            elif top in sheet.rows.hidden:
                attrs += ' table:visibility="collapse"'
            cells = cells or "<table:table-cell/>"
            out.append(f"<table:table-row{attrs}>{cells}</table:table-row>")
        return "".join(out)

    def _row_cells(self, sheet: Sheet, r: int, cells: dict, merged, spans, frames) -> str:
        """Cells of row r with merges and validation."""
        items = set(cells)
        for positions in (sheet.notes, sheet.links, sheet.spilled, frames):
            items.update(c for (rr, c) in positions if rr == r)
        bounds = {0}
        for c in items:
            bounds.update((c, c + 1))
        for m in merged:
            bounds.update((m.left, m.left + 1, m.right + 1))
        for left, right, _name in spans:
            bounds.update((left, right + 1))
        out: list[str] = []
        last = 0  # trailing empty cells are left out
        for left, end in itertools.pairwise(sorted(b for b in bounds if b <= MAX_COLS)):
            merge = next((m for m in merged if m.left <= left <= m.right), None)
            covered = merge is not None and (merge.top, merge.left) != (r, left)
            name = next((n for a, b, n in spans if a <= left <= b), None)
            attrs = f" table:content-validation-name={quoteattr(name)}" if name else ""
            if left in items or (merge is not None and not covered):
                cell = _CellPlace(
                    r, left, cells.get(left), None if covered else merge, attrs, covered
                )
                out.append(self._cell(sheet, cell, frames.get((r, left), ())))
                last = len(out)
                continue
            repeat = f' table:number-columns-repeated="{end - left}"' if end - left > 1 else ""
            tag = "table:covered-table-cell" if covered else "table:table-cell"
            out.append(f"<{tag}{repeat}{attrs}/>")
            if covered or name:
                last = len(out)
        return "".join(out[:last])

    def _cell(self, sheet: Sheet, place: _CellPlace, frames) -> str:
        r, c, cell, merge, attrs = place.row, place.col, place.cell, place.merge, place.attrs
        style = cell.style if cell is not None else DEFAULT_STYLE
        name = self.styles.cell(style)
        if name:
            attrs += f' table:style-name="{name}"'
        if merge is not None:
            if merge.right > merge.left:
                attrs += f' table:number-columns-spanned="{merge.right - merge.left + 1}"'
            if merge.bottom > merge.top:
                attrs += f' table:number-rows-spanned="{merge.bottom - merge.top + 1}"'
        value = sheet.value(r, c)
        if cell is not None and cell.raw.startswith("=") and len(cell.raw) > 1:
            formula_attrs, value = self._formula(sheet, r, c, cell)
            attrs += formula_attrs
        value_attrs, text = _value_attrs(value, style.number_format)
        attrs += value_attrs
        inner = []
        note = sheet.notes.get((r, c))
        if note is not None:
            display = ' office:display="true"' if note.visible else ""
            author = f"<dc:creator>{escape(note.author)}</dc:creator>" if note.author else ""
            inner.append(
                f"<office:annotation{display}>{author}{paragraphs(note.text)}</office:annotation>"
            )
        link = sheet.links.get((r, c))
        if text or link is not None:
            if link is not None:
                href = quoteattr(_link_href(link.target))
                title = f" office:title={quoteattr(link.tooltip)}" if link.tooltip else ""
                lines = text.split("\n") if text else [link.target]
                inner.extend(
                    f'<text:p><text:a xlink:href={href} xlink:type="simple"{title}>'
                    f"{inline(line)}</text:a></text:p>"
                    for line in lines
                )
            else:
                inner.append(paragraphs(text))
        inner.extend(frames)
        tag = "table:covered-table-cell" if place.covered else "table:table-cell"
        if not inner:
            return f"<{tag}{attrs}/>"
        return f"<{tag}{attrs}>{''.join(inner)}</{tag}>"

    def _formula(self, sheet: Sheet, r: int, c: int, cell) -> tuple[str, object]:
        """(formula attributes, cached value)."""
        value = cell.value
        tree = cell.formula
        if tree is None:
            # unparsable: Excel syntax, for programs that read it
            return f" table:formula={quoteattr('msoxl:' + cell.raw)}", value
        if cell.fallback is None and _links_elsewhere(tree):
            self.as_values += 1
            return "", value
        tree = _trims_as_ranges(tree, self.wb, sheet)
        if "[" in cell.raw:
            for table in (t for s in self.wb.sheets for t in s.tables):
                tree = table_model.to_references(tree, self.wb, sheet, r, c, table.name)
        spill = sheet.spills.get((r, c))
        if spill is None and not _needs_matrix(tree) and (r, c) not in sheet.blocked_spills:
            return f" table:formula={quoteattr(odf_formula.write_formula(tree))}", value
        # dynamic: matrix formula, even for one cell (ordinary ones reduce ranges like '@')
        area = spill.area if spill is not None else Range.cell(r, c)
        text = odf_formula.write_formula(tree, legacy_form=False)
        attrs = (
            f" table:formula={quoteattr(text)}"
            f' table:number-matrix-columns-spanned="{area.right - area.left + 1}"'
            f' table:number-matrix-rows-spanned="{area.bottom - area.top + 1}"'
        )
        return attrs, spill.value(r, c) if spill is not None else value

    # ------------------------------------------------------------- drawings

    def _frames(self, sheet: Sheet) -> tuple[dict, list[str]]:
        """({(row, col): [frame xml]} anchored to cells, [frame xml] fixed on the sheet)."""
        in_cells: dict[tuple[int, int], list[str]] = {}
        fixed: list[str] = []
        for z, d in enumerate(sheet.drawings):
            x, y, w, h = anchoring.rect(sheet, d.anchor)
            start = d.anchor.start
            end = ""
            if d.anchor.behavior == "fixed":
                position = (x, y)
            else:
                position = (start.dx, start.dy)
                if d.anchor.behavior == "move_and_size" and d.anchor.end is not None:
                    e = d.anchor.end
                    cell = quote_sheet(sheet.name) + "." + cell_text(e.row, e.col)
                    end = (
                        f" table:end-cell-address={quoteattr(cell)}"
                        f' table:end-x="{px_length(e.dx)}" table:end-y="{px_length(e.dy)}"'
                    )
            if d.crop != NO_CROP or d.rotation or d.flip_h or d.flip_v or d.border or d.link:
                self.lose(_("picture settings (cropping, rotation, borders, links)"))
            if d.chart is not None:
                xml = self._chart_frame(sheet, d.chart, z, *position, w, h, d.name, d.alt_text, end)
            elif d.image is not None:
                xml = self._image_frame(d, z, *position, w, h, end)
            else:
                continue
            if d.anchor.behavior == "fixed":
                fixed.append(xml)
            else:
                in_cells.setdefault((start.row, start.col), []).append(xml)
        return in_cells, fixed

    @staticmethod
    def _frame_head(z: int, x: float, y: float, w: float, h: float, name: str, end: str) -> str:
        label = f" draw:name={quoteattr(name)}" if name else ""
        return (
            f'<draw:frame draw:z-index="{z}"{label} svg:width="{px_length(w)}"'
            f' svg:height="{px_length(h)}" svg:x="{px_length(x)}" svg:y="{px_length(y)}"{end}>'
        )

    def _image_frame(self, d, z, x, y, w, h, end) -> str:
        image = d.image
        ext = image_type(image.data) or image.extension or "png"
        self.picture_count += 1
        path = f"Pictures/image{self.picture_count}.{'jpg' if ext == 'jpeg' else ext}"
        self.files.append((path, image.data, _MIME.get(ext, "application/octet-stream")))
        desc = f"<svg:desc>{escape(d.alt_text)}</svg:desc>" if d.alt_text else ""
        return (
            self._frame_head(z, x, y, w, h, d.name, end)
            + f'<draw:image xlink:href="{path}" xlink:type="simple" xlink:show="embed"'
            ' xlink:actuate="onLoad"><text:p/></draw:image>' + desc + "</draw:frame>"
        )

    def _chart_frame(self, sheet, chart, z, x, y, w, h, name, alt, end) -> str:
        obj = f"Object {len(self.objects) + 1}"
        self.objects.append(obj)
        content = charts.write(chart, self.wb, sheet, w, h)
        self.files.append((f"{obj}/content.xml", content.encode(), "text/xml"))
        self.files.append((f"{obj}/styles.xml", charts.STYLES_XML.encode(), "text/xml"))
        ranges = " ".join(charts.ranges(chart))
        desc = f"<svg:desc>{escape(alt)}</svg:desc>" if alt else ""
        return (
            self._frame_head(z, x, y, w, h, name, end)
            + f"<draw:object draw:notify-on-update-of-ranges={quoteattr(ranges)}"
            f' xlink:href="./{obj}" xlink:type="simple" xlink:show="embed" xlink:actuate="onLoad"/>'
            + desc
            + "</draw:frame>"
        )

    # ----------------------------------------------------- formats and names

    def _conditional(self, sheet: Sheet) -> str:
        """LibreOffice applies only a format's first matching condition: consecutive
        stopping rules over the same ranges share one format."""
        groups: list[list] = []
        for rule in sheet.conditional:
            previous = groups[-1] if groups else None
            if (
                previous is not None
                and rule.kind != "scale"
                and all(r.stop and r.kind != "scale" for r in previous)
                and previous[0].ranges == rule.ranges
            ):
                previous.append(rule)
            else:
                groups.append([rule])
        out = []
        for group in groups:
            body = "".join(filter(None, (self._condition(sheet, rule) for rule in group)))
            if not body:
                continue
            target = " ".join(range_address(sheet.name, rng) for rng in group[0].ranges)
            out.append(
                f"<calcext:conditional-format calcext:target-range-address={quoteattr(target)}>"
                f"{body}</calcext:conditional-format>"
            )
        if not out:
            return ""
        return f"<calcext:conditional-formats>{''.join(out)}</calcext:conditional-formats>"

    def _condition(self, sheet: Sheet, rule) -> str | None:
        if rule.kind == "scale":
            entries = []
            for (kind, value), color in zip(rule.scale_thresholds(), rule.colors):
                odf_kind = {"min": "minimum", "max": "maximum", "num": "number"}.get(kind, kind)
                entries.append(
                    f'<calcext:color-scale-entry calcext:value="{escape(value or "0")}"'
                    f' calcext:type="{odf_kind}" calcext:color="{color}"/>'
                )
            return f"<calcext:color-scale>{''.join(entries)}</calcext:color-scale>"
        value = _condition_value(rule)
        if value is None:
            self.lose(_("conditional formats of unsupported kinds"))
            return None
        top, left = rule.anchor
        base = quote_sheet(sheet.name) + "." + cell_text(top, left)
        style = self.styles.conditional_style(rule.format)
        return (
            f"<calcext:condition calcext:apply-style-name={quoteattr(style)}"
            f" calcext:value={quoteattr(value)}"
            f" calcext:base-cell-address={quoteattr(base)}/>"
        )

    def _validation(self, sheet: Sheet, rule) -> None:
        condition = _validation_condition(rule)
        name = f"val{len(self.validation_xml) + 1}"
        self.validation_names[id(rule)] = name
        top, left = rule.anchor
        attrs = f' table:name="{name}"'
        if condition:
            attrs += f" table:condition={quoteattr(condition)}"
        attrs += f' table:allow-empty-cell="{"true" if rule.ignore_blank else "false"}"'
        if rule.kind == "list":
            attrs += f' table:display-list="{"unsorted" if rule.dropdown else "none"}"'
        base = quote_sheet(sheet.name) + "." + cell_text(top, left)
        attrs += f" table:base-cell-address={quoteattr(base)}"
        inner = []
        if rule.prompt or rule.prompt_title:
            inner.append(_message("help", rule.prompt_title, rule.prompt, rule.show_prompt))
        inner.append(_message("error", rule.error_title, rule.error, rule.show_error, rule.style))
        self.validation_xml.append(
            f"<table:content-validation{attrs}>{''.join(inner)}</table:content-validation>"
        )

    def _names(self, scope: Sheet | None) -> str:
        out = []
        for owner, defined in all_names(self.wb):
            if owner is not scope:
                continue
            target = defined.target
            if _links_elsewhere(target):
                self.lose(_("names referring to other workbooks"))
                continue
            target = _trims_as_ranges(target, self.wb, scope)
            name = quoteattr(defined.name)
            plain = isinstance(target, (Ref, Area)) and target.sheet_end is None
            if plain and target.sheet is not None:
                base = f"${quote_sheet(target.sheet)}.$A$1"
                out.append(
                    f"<table:named-range table:name={name}"
                    f" table:base-cell-address={quoteattr(base)}"
                    f" table:cell-range-address={quoteattr(address(target))}/>"
                )
                continue
            first = scope.name if scope is not None else self.wb.sheets[0].name
            base = f"${quote_sheet(first)}.$A$1"
            expression = odf_formula.write(target, legacy_form=False)
            out.append(
                f"<table:named-expression table:name={name}"
                f" table:base-cell-address={quoteattr(base)}"
                f" table:expression={quoteattr(expression)}/>"
            )
        if not out:
            return ""
        return f"<table:named-expressions>{''.join(out)}</table:named-expressions>"


def _line_runs(lines, limit: int) -> list[tuple[int, int, int, bool]]:
    """(first, count, size, hidden) runs of equal lines over the whole sheet."""
    keys = sorted(k for k in set(lines.sizes) | lines.hidden | lines.filtered if k < limit)
    runs: list[list] = []

    def add(first: int, count: int, size: int, hidden: bool) -> None:
        if count <= 0:
            return
        if runs and runs[-1][2:] == [size, hidden] and runs[-1][0] + runs[-1][1] == first:
            runs[-1][1] += count
        else:
            runs.append([first, count, size, hidden])

    pos = 0
    for k in keys:
        add(pos, k - pos, lines.default, False)
        add(k, 1, lines.stored_size(k), k in lines.hidden or k in lines.filtered)
        pos = k + 1
    add(pos, limit - pos, lines.default, False)
    return [tuple(r) for r in runs]


def _odf_value(text: str) -> str:
    """Canonical formula text (no '=') as ODFF."""
    try:
        return odf_formula.write(parse_formula("=" + text), legacy_form=True)
    except ParseError:
        return text


_CF_TEXT = {
    "contains": "contains-text",
    "notContains": "not-contains-text",
    "beginsWith": "begins-with",
    "endsWith": "ends-with",
}


def _condition_value(rule) -> str | None:
    if rule.kind == "cell":
        values = [_odf_value(v) for v in rule.values]
        if rule.operator in ("between", "notBetween") and len(values) == 2:
            name = "between" if rule.operator == "between" else "not-between"
            return f"{name}({values[0]},{values[1]})"
        if values:
            op = "!=" if rule.operator == "<>" else rule.operator
            return f"{op}{values[0]}"
        return None
    if rule.kind == "formula" and rule.values:
        return f"formula-is({_odf_value(rule.values[0])})"
    if rule.kind == "text" and rule.operator in _CF_TEXT and rule.values:
        literal = '"' + rule.values[0].replace('"', '""') + '"'
        return f"{_CF_TEXT[rule.operator]}({literal})"
    return None


_TYPE_CHECKS = {
    "whole": "cell-content-is-whole-number()",
    "decimal": "cell-content-is-decimal-number()",
    "date": "cell-content-is-date()",
    "time": "cell-content-is-time()",
}


def _validation_condition(rule) -> str | None:
    values = [_odf_value(v) for v in rule.values]
    if rule.kind == "any":
        return None
    if rule.kind == "list" and rule.values:
        text = rule.values[0]
        if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
            items = [i.strip() for i in text[1:-1].split(",")]
            quoted = ";".join('"' + i.replace('"', '""') + '"' for i in items)
            return f"of:cell-content-is-in-list({quoted})"
        return f"of:cell-content-is-in-list({values[0]})"
    if rule.kind == "custom" and values:
        return f"of:is-true-formula({values[0]})"
    subject = "cell-content-text-length" if rule.kind == "length" else "cell-content"
    if rule.operator in ("between", "notBetween") and len(values) == 2:
        name = "-is-between" if rule.operator == "between" else "-is-not-between"
        check = f"{subject}{name}({values[0]},{values[1]})"
    elif values:
        op = "!=" if rule.operator == "<>" else rule.operator
        check = f"{subject}(){op}{values[0]}"
    else:
        check = ""
    prefix = _TYPE_CHECKS.get(rule.kind)
    if prefix and check:
        return f"of:{prefix} and {check}"
    if prefix:
        return f"of:{prefix}"
    return f"of:{check}" if check else None


def _message(kind: str, title: str, text: str, display: bool, style: str = "") -> str:
    """table:help-message or table:error-message of a validation."""
    attrs = f' table:message-type="{style}"' if style else ""
    if title:
        attrs += f" table:title={quoteattr(title)}"
    attrs += f' table:display="{"true" if display else "false"}"'
    body = paragraphs(text) if text else ""
    return f"<table:{kind}-message{attrs}>{body}</table:{kind}-message>"
