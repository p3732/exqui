# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Native file format, extension .exqui: UTF-8 JSON; with images a zip
container like xlsx files: the JSON as "workbook.json", each image as a part
"media/image<n>.<ext>" referred to from the JSON (version 2).

{
  "format": "exqui", "version": 1,
  "styles": [{"bold": true}, ...],
  "sheets": [{"name": "Sheet1",
              "cells": {"A1": "text" | ["raw", style_index | null]
                              | ["raw", style_index | null, {"value": v} | {"error": "#N/A"}]},
                        (third item: imported result of a formula Exqui cannot calculate)
              "cols": {"0": 140}, "rows": {"3": 40},
              "freeze": [rows, cols],              (optional)
              "merges": ["A1:B2", ...],            (optional)
              "notes": {"B2": "text" | {"text": "…", "author": "…"}},  (optional)
              "links": {"C4": "https://…" | "#Sheet2!A1" | {"target": "…", "tooltip": "…"}},
                        (optional)
              "tables": [{"name": "Table1", "range": "A1:C9", "columns": [{"name": …}],
                          "totals": true, …}],   (optional, see core.tables)
              "hidden_rows": [3, 4], "hidden_cols": [0], "hidden": true,  (optional)
              "autofilter": {"range": "A1:D9", "criteria": [...], "sort": [col, desc]},
              "filtered_rows": [4, 5],   (optional, rows hidden by filters; see core.filters)
              "conditional": [{"ranges": ["A1:A9"], "kind": "cell", ...}],
                        (optional, highest priority first, see core.features.conditional_formatting)
              "validation": [{"ranges": ["B2:B9"], "kind": "list", "values": ["\"Yes,No\""]}],
                        (optional, see core.validation)
              "protection": {"allowed": ["select_locked_cells", …],
                             "password": {"hash": "CBEB"}},  (optional, core.protection)
              "edit_ranges": [{"name": "Range1", "ranges": ["B2:C9"],
                               "password": {"hash": "CBEB"}}],
                        (optional; cells editable on a protected sheet, core.protection)
              "col_locks": {"*": false, "3": true}, "row_locks": {"5": true},
                        (optional, lock flag of empty cells: "*" all lines, else
                         per line; see core.protection)
              "names": {"Left": "Sheet1!XFD1"},  (optional, names of this sheet only)
              "drawings": [{"image": "media/image1.png", "name": "Picture 1",
                            "alt": "…", "crop": [l, t, r, b], "rotation": 90,
                            "link": "https://…" | {"target", "tooltip"},
                            "flip": "h" | "v" | "hv", "border": ["#rrggbb", width],
                            "anchor": {"from": "B2", "from_offset": [4, 2],
                                                   "to": "E9" | "size": [w, h],
                                                   "behavior": "move"}}],
                        (optional, back to front, see core.model.drawing)
              "chart": {"type": "column", "series": [{"values": "Data!$B$2:$B$9"}], …},
                        (only on chart sheets: the sheet is this chart, no cells;
                         see core.model.chart)
              "default_col": 64, "default_row": 20}], (optional, px)
  "names": {"Tax": "Sheet1!$B$1", "Rate": "0.19", "Total": "SUM(Sheet1!$A:$A)",
            "Old": {"ref": "Sheet1!$C$1", "hidden": true, "comment": "…"}}
                        (optional; ranges, constants or formulas, relative references
                         relative to A1, see core.names)
  "protection": {"structure": true, "password": {…}}  (optional, workbook structure)
  "external": [{"name": "Prices.xlsx", "path": "../Prices.xlsx",
                "sheets": {"Sheet1": {"A1": {"value": 3} | {"error": "#N/A"}}}}]
                        (optional; linked workbooks and the referenced values as
                         last read, see core.external)
}
Styles carry the cell protection flag "locked" (default true).
"""

import io
import json
import zipfile

from ..base.address import Range, cell_name, parse_cell
from ..base.values import REF, CellError
from ..features import conditional_formatting, pivots, scenarios, validation
from ..formula import ParseError, parse_formula
from ..formula.nodes import ErrorLit
from ..model import merges, protection, tables
from ..model.chart import chart_from_dict, chart_to_dict
from ..model.drawing import NO_CROP, Drawing, Image, anchor_from_dict, anchor_to_dict
from ..model.external_book import ExternalBook, value_sheet
from ..model.filter_state import AutoFilter
from ..model.format_rule import FormatRule
from ..model.hyperlink import Hyperlink
from ..model.names import is_valid_name
from ..model.notes import Note
from ..model.pivot_table import PivotTable
from ..model.scenario import Scenario
from ..model.sheet import (
    DEFAULT_COL_WIDTH,
    DEFAULT_ROW_HEIGHT,
    DEFAULT_STYLE,
    Sheet,
    Style,
)
from ..model.validation_rule import ValidationRule
from ..model.workbook import Workbook
from ..util.image_type import image_type
from . import gfile

FORMAT = "exqui"
VERSION = 2  # newest readable; 1: plain JSON, 2: zip with images
JSON_PART = "workbook.json"
MEDIA_DIR = "media/"
EXTENSION = ".exqui"


class FileFormatError(ValueError):
    pass


# (Sheet attribute, class, valid(item)): lists via to_dict()/from_dict(); invalid items dropped
_LIST_PARTS = (
    ("tables", tables.Table, tables.is_valid),
    ("conditional", FormatRule, conditional_formatting.is_valid),
    ("validation", ValidationRule, validation.is_valid),
    ("edit_ranges", protection.EditRange, lambda _item: True),
    ("scenarios", Scenario, scenarios.is_valid),
    ("pivots", PivotTable, pivots.is_valid),
)
# {(row, col): object} attributes, saved as {"A1": to_data()}, read with from_data()
_POSITION_PARTS = (
    ("links", Hyperlink, lambda link: bool(link.target)),
    ("notes", Note, lambda note: bool(note.text)),
)


def encode_value(value):
    if isinstance(value, CellError):
        return {"error": value.code}
    return {"value": value}


def decode_value(data):
    if "error" in data:
        return CellError(data["error"])
    return data["value"]


def sheet_to_dict(
    sheet: Sheet, styles: list[Style], index: dict[Style, int], media: dict[str, bytes] | None
) -> dict:
    """Entry of "sheets"; appends new styles to `styles` (positions in `index`),
    images to `media` (None: dropped)."""
    cells = {}
    for (r, c), cell in sorted(sheet.cells.items()):
        style_index = None
        if cell.style != DEFAULT_STYLE:
            if cell.style not in index:
                index[cell.style] = len(styles)
                styles.append(cell.style)
            style_index = index[cell.style]
        if cell.fallback is not None:
            cells[cell_name(r, c)] = [cell.raw, style_index, encode_value(cell.fallback)]
        elif style_index is not None:
            cells[cell_name(r, c)] = [cell.raw, style_index]
        else:
            cells[cell_name(r, c)] = cell.raw
    entry = {
        "name": sheet.name,
        "cells": cells,
        "cols": {str(k): v for k, v in sorted(sheet.cols.sizes.items())},
        "rows": {str(k): v for k, v in sorted(sheet.rows.sizes.items())},
    }
    if sheet.freeze_rows or sheet.freeze_cols:
        entry["freeze"] = [sheet.freeze_rows, sheet.freeze_cols]
    if sheet.merges:
        entry["merges"] = [m.to_a1() for m in sheet.merges]
    for key, _cls, _keep in _LIST_PARTS:
        if items := getattr(sheet, key):
            entry[key] = [item.to_dict() for item in items]
    for key, _cls, _keep in _POSITION_PARTS:
        if items := getattr(sheet, key):
            entry[key] = {cell_name(r, c): v.to_data() for (r, c), v in sorted(items.items())}
    if sheet.rows.hidden:
        entry["hidden_rows"] = sorted(sheet.rows.hidden)
    if sheet.autofilter is not None:
        entry["autofilter"] = sheet.autofilter.to_dict()
    if sheet.rows.filtered:
        entry["filtered_rows"] = sorted(sheet.rows.filtered)
    if sheet.cols.hidden:
        entry["hidden_cols"] = sorted(sheet.cols.hidden)
    if sheet.hidden:
        entry["hidden"] = True
    if sheet.protection is not None:
        entry["protection"] = sheet.protection.to_dict()
    for key, lines in (("col_locks", sheet.cols), ("row_locks", sheet.rows)):
        if lines.lock is not None or lines.locks:
            entry[key] = _locks_dict(lines)
    if sheet.names:
        entry["names"] = _names(sheet.names)
    if sheet.drawings and media is not None:
        entry["drawings"] = [drawing_to_dict(d, media) for d in sheet.drawings]
    elif any(d.chart is not None for d in sheet.drawings):  # charts need no media
        entry["drawings"] = [drawing_to_dict(d, {}) for d in sheet.drawings if d.chart is not None]
    if sheet.chart is not None:
        entry["chart"] = chart_to_dict(sheet.chart)
    if sheet.cols.default != DEFAULT_COL_WIDTH:
        entry["default_col"] = sheet.cols.default
    if sheet.rows.default != DEFAULT_ROW_HEIGHT:
        entry["default_row"] = sheet.rows.default
    return entry


def to_dict(wb: Workbook, media: dict[str, bytes] | None = None) -> dict:
    """JSON data; images go into media {part: bytes} (dropped without it)."""
    styles: list[Style] = []
    index: dict[Style, int] = {}
    sheets = [sheet_to_dict(sheet, styles, index, media) for sheet in wb.sheets]
    data = {
        "format": FORMAT,
        "version": 2 if media or any(s.get("drawings") or "chart" in s for s in sheets) else 1,
        "styles": [s.to_dict() for s in styles],
        "sheets": sheets,
    }
    if wb.names:
        data["names"] = _names(wb.names)
    if wb.protection is not None:
        data["protection"] = wb.protection.to_dict()
    if wb.external:
        data["external"] = external_to_list(wb.external)
    return data


def external_to_list(external: dict[str, ExternalBook]) -> list:
    return [
        {
            "name": book.name,
            "path": book.path,
            "sheets": {
                name: {
                    cell_name(r, c): encode_value(cell.value)
                    for (r, c), cell in sorted(sheet.cells.items())
                }
                for name, sheet in book.sheets.items()
            },
        }
        for book in external.values()
    ]


def external_from_list(entries: list) -> dict[str, ExternalBook]:
    """{casefolded name: book}, as Workbook.external."""
    out = {}
    for entry in entries:
        sheets = {
            name: value_sheet(name, {parse_cell(a1): decode_value(v) for a1, v in values.items()})
            for name, values in entry.get("sheets", {}).items()
        }
        book = ExternalBook(str(entry["name"]), str(entry["path"]), sheets)
        out[book.name.casefold()] = book
    return out


def _names(names: dict) -> dict:
    """{name: text | {"ref", "hidden", "comment"}}; relative refs from A1."""
    out = {}
    for d in sorted(names.values(), key=lambda d: d.name.casefold()):
        if d.hidden or d.comment:
            entry = {"ref": d.ref_text()}
            if d.hidden:
                entry["hidden"] = True
            if d.comment:
                entry["comment"] = d.comment
            out[d.name] = entry
        else:
            out[d.name] = d.ref_text()
    return out


def _locks_dict(lines) -> dict:
    out: dict = {} if lines.lock is None else {"*": lines.lock}
    out.update((str(i), v) for i, v in sorted(lines.locks.items()))
    return out


def _read_locks(lines, data: dict) -> None:
    lock = data.get("*")
    locks = {int(k): bool(v) for k, v in data.items() if k != "*" and 0 <= int(k) < lines.count}
    lines.set_locks(None if lock is None else bool(lock), locks)


def drawing_to_dict(drawing: Drawing, media: dict[str, bytes]) -> dict:
    out: dict = {"anchor": anchor_to_dict(drawing.anchor)}
    if drawing.image is not None:
        # stored once per distinct image
        part = next((p for p, data in media.items() if data == drawing.image.data), None)
        if part is None:
            part = f"{MEDIA_DIR}image{len(media) + 1}.{drawing.image.extension}"
            media[part] = drawing.image.data
        out["image"] = part
    if drawing.chart is not None:
        out["chart"] = chart_to_dict(drawing.chart)
    if drawing.name:
        out["name"] = drawing.name
    if drawing.alt_text:
        out["alt"] = drawing.alt_text
    if drawing.crop != NO_CROP:
        out["crop"] = list(drawing.crop)
    if drawing.rotation:
        out["rotation"] = drawing.rotation
    if drawing.link is not None:
        out["link"] = drawing.link.to_data()
    if drawing.flip_h or drawing.flip_v:
        out["flip"] = ("h" if drawing.flip_h else "") + ("v" if drawing.flip_v else "")
    if drawing.border is not None:
        out["border"] = [drawing.border[0], drawing.border[1]]
    return out


def drawing_from_dict(data: dict, media: dict[str, bytes]) -> Drawing:
    image = None
    if "image" in data:
        part = str(data["image"])
        content = media[part]  # KeyError: damaged container
        image = Image(content, image_type(content) or part.rsplit(".", 1)[-1])
    chart = chart_from_dict(data["chart"]) if "chart" in data else None
    link = data.get("link")
    return Drawing(
        anchor_from_dict(data["anchor"]),
        image,
        data.get("name", ""),
        data.get("alt", ""),
        chart,
        tuple(float(v) for v in data["crop"]) if "crop" in data else NO_CROP,
        float(data.get("rotation", 0.0)),
        Hyperlink.from_data(link) if link else None,
        "h" in data.get("flip", ""),
        "v" in data.get("flip", ""),
        (str(data["border"][0]), float(data["border"][1])) if "border" in data else None,
    )


def read_sheet(wb: Workbook, sd: dict, styles: list[Style], media: dict[str, bytes]) -> None:
    """Fill wb's last sheet from its "sheets" entry, except names (read_names).
    Raises KeyError, IndexError, TypeError, ValueError."""
    sheet = wb.sheets[-1]
    sheet.cols.set_default(int(sd.get("default_col", DEFAULT_COL_WIDTH)))
    sheet.rows.set_default(int(sd.get("default_row", DEFAULT_ROW_HEIGHT)))
    for k, v in sd.get("cols", {}).items():
        sheet.cols.set_size(int(k), int(v))
    for k, v in sd.get("rows", {}).items():
        sheet.rows.set_size(int(k), int(v))
    freeze = sd.get("freeze", [0, 0])
    sheet.freeze_rows, sheet.freeze_cols = int(freeze[0]), int(freeze[1])
    sheet.merges = merges.cleaned(Range.parse(text) for text in sd.get("merges", []))
    # before the cells: their formulas are bound to the tables
    for key, cls, keep in _LIST_PARTS:
        setattr(sheet, key, [x for x in map(cls.from_dict, sd.get(key, [])) if keep(x)])
    for key, cls, keep in _POSITION_PARTS:
        items = {parse_cell(name): cls.from_data(v) for name, v in sd.get(key, {}).items()}
        setattr(sheet, key, {pos: x for pos, x in items.items() if keep(x)})
    sheet.rows.set_hidden(int(r) for r in sd.get("hidden_rows", []))
    if "autofilter" in sd:
        sheet.autofilter = AutoFilter.from_dict(sd["autofilter"])
    sheet.rows.set_filtered(int(r) for r in sd.get("filtered_rows", []))
    sheet.cols.set_hidden(int(c) for c in sd.get("hidden_cols", []))
    sheet.hidden = bool(sd.get("hidden", False))
    sheet.drawings = [drawing_from_dict(d, media or {}) for d in sd.get("drawings", [])]
    if "chart" in sd:
        sheet.chart = chart_from_dict(sd["chart"])
    if "protection" in sd:
        sheet.protection = protection.SheetProtection.from_dict(sd["protection"])
    for key, lines in (("col_locks", sheet.cols), ("row_locks", sheet.rows)):
        if key in sd:
            _read_locks(lines, sd[key])
    for name, entry in sd.get("cells", {}).items():
        r, c = parse_cell(name)
        fallback = None
        if isinstance(entry, str):
            raw, style = entry, DEFAULT_STYLE
        else:
            raw = entry[0]
            style = DEFAULT_STYLE if entry[1] is None else styles[entry[1]]
            if len(entry) > 2:
                fallback = decode_value(entry[2])
        wb.set_cell(sheet, r, c, raw, style, fallback)


def read_names(wb: Workbook, scope: Sheet | None, names: dict) -> None:
    """Scope None: workbook."""
    for name, entry in names.items():
        if not is_valid_name(name):
            raise ValueError(f"invalid name {name!r}")
        details = entry if isinstance(entry, dict) else {"ref": entry}
        try:
            target = parse_formula("=" + str(details["ref"]), keep_order=True)
        except ParseError:
            target = ErrorLit(REF)
        hidden, comment = bool(details.get("hidden")), str(details.get("comment", ""))
        wb.define_name(name, target, scope, hidden, comment)


def from_dict(data: dict, media: dict[str, bytes] | None = None) -> Workbook:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise FileFormatError("not an Exqui workbook")
    if data.get("version", 0) > VERSION:
        raise FileFormatError("workbook was written by a newer version")
    try:
        styles = [Style.from_dict(s) for s in data.get("styles", [])]
        wb = Workbook()
        for i, sd in enumerate(data["sheets"]):
            wb.insert_sheet(Sheet(sd["name"]), i)
            read_sheet(wb, sd, styles, media or {})
        scopes = [(None, data.get("names", {}))]
        scopes += [
            (sheet, sd.get("names", {}))
            for sheet, sd in zip(wb.sheets, data["sheets"], strict=True)
        ]
        for scope, names in scopes:
            read_names(wb, scope, names)
        if "protection" in data:
            wb.protection = protection.WorkbookProtection.from_dict(data["protection"])
        wb.external.update(external_from_list(data.get("external", [])))
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise FileFormatError(f"damaged workbook: {e}") from e
    if not wb.sheets:
        raise FileFormatError("workbook has no sheets")
    wb.ensure_visible_sheet()
    return wb


def dumps(wb: Workbook) -> bytes:
    """File contents: plain JSON, or zip when there are images."""
    media: dict[str, bytes] = {}
    data = json.dumps(to_dict(wb, media), ensure_ascii=False, separators=(",", ":"))
    if not media:
        return data.encode("utf-8")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(JSON_PART, data)
        for part, content in media.items():
            # images are compressed already
            z.writestr(part, content, compress_type=zipfile.ZIP_STORED)
    return out.getvalue()


def loads(data: bytes) -> Workbook:
    if zipfile.is_zipfile(io.BytesIO(data)):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                parsed = json.loads(z.read(JSON_PART).decode("utf-8"))
                media = {name: z.read(name) for name in z.namelist() if name.startswith(MEDIA_DIR)}
        except (KeyError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise FileFormatError(f"not an Exqui workbook: {e}") from e
        return from_dict(parsed, media)
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise FileFormatError(f"not an Exqui workbook: {e}") from e
    return from_dict(parsed)


def save(wb: Workbook, target: gfile.Target, etag: str | None = None) -> str | None:
    """Write atomically; returns the new etag. With `etag`: see `gfile.replace`."""
    return gfile.replace(target, dumps(wb), etag)


def load(target: gfile.Target) -> Workbook:
    return loads(gfile.read(target)[0])
