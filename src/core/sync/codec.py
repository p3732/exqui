# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Commands and workbooks as JSON-compatible data for copies of a document.

encode(): an applied command's effect, sheets by Sheet.id, items as in the
native format. decode(): the command for a copy in the same state, giving the
same stored state. encode_workbook/decode_workbook: whole workbook with ids.

{"type": "<Command class>", "label": "…", …fields}, e.g.
{"type": "SetCells", "sheet": "<id>", "cells": [[row, col, raw, {style}], [row, col]]}
([row, col]: cleared).
"""

import base64
import json
from collections.abc import Callable

from ..base.address import Axis, Range
from ..base.values import REF
from ..editing.commands import (
    AddSheet,
    Command,
    DeleteLines,
    InsertLines,
    MoveCells,
    MoveNameScope,
    MoveSheet,
    RemoveSheet,
    RenameName,
    RenameSheet,
    RenameTable,
    RenameTableColumn,
    RestoreRaw,
    SetCells,
    SetEntries,
    SetExternal,
    SetFiltered,
    SetFreeze,
    SetHidden,
    SetLineLocks,
    SetName,
    SetSheetAttr,
    SetSizes,
    SetWorkbookProtection,
    SpliceItems,
    Transaction,
    UndoRename,
)
from ..fileio import native
from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import ErrorLit
from ..model.chart import chart_from_dict, chart_to_dict
from ..model.filter_state import AutoFilter
from ..model.format_rule import FormatRule
from ..model.hyperlink import Hyperlink
from ..model.notes import Note
from ..model.pivot_table import PivotTable
from ..model.protection import EditRange, SheetProtection, WorkbookProtection
from ..model.scenario import Scenario
from ..model.sheet import Content, Sheet, Style
from ..model.tables import Table
from ..model.validation_rule import ValidationRule
from ..model.workbook import Workbook

VERSION = 1


class WireError(ValueError):
    """Invalid data, or an unknown sheet."""


# ------------------------------------------------------------- values


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _optional(fn: Callable) -> Callable:
    return lambda value: None if value is None else fn(value)


def _drawing_out(drawing) -> dict:
    media: dict[str, bytes] = {}
    out = native.drawing_to_dict(drawing, media)
    if media:
        ((part, data),) = media.items()
        out["image"] = [part, _b64(data)]
    return out


def _drawing_in(data: dict):
    data, media = dict(data), {}
    if "image" in data:
        part, encoded = data["image"]
        media[part] = base64.b64decode(encoded, validate=True)
        data["image"] = part
    return native.drawing_from_dict(data, media)


# (encode, decode) per item of list attributes (SpliceItems) ...
_LIST_ITEMS: dict[str, tuple[Callable, Callable]] = {
    "merges": (Range.to_a1, Range.parse),
    "conditional": (FormatRule.to_dict, FormatRule.from_dict),
    "validation": (ValidationRule.to_dict, ValidationRule.from_dict),
    "edit_ranges": (EditRange.to_dict, EditRange.from_dict),
    "tables": (Table.to_dict, Table.from_dict),
    "scenarios": (Scenario.to_dict, Scenario.from_dict),
    "pivots": (PivotTable.to_dict, PivotTable.from_dict),
    "drawings": (_drawing_out, _drawing_in),
}
# ... per value of {(row, col): value} attributes (SetEntries) ...
_DICT_ITEMS: dict[str, tuple[Callable, Callable]] = {
    "notes": (Note.to_data, Note.from_data),
    "links": (Hyperlink.to_data, Hyperlink.from_data),
    "source_text": (list, tuple),
}
# ... of other sheet attributes (SetSheetAttr)
_SCALARS: dict[str, tuple[Callable, Callable]] = {
    "hidden": (bool, bool),
    "autofilter": (_optional(AutoFilter.to_dict), _optional(AutoFilter.from_dict)),
    "protection": (_optional(SheetProtection.to_dict), _optional(SheetProtection.from_dict)),
    "chart": (_optional(chart_to_dict), _optional(chart_from_dict)),
}


def _attr_codec(table: dict, attr: str) -> tuple[Callable, Callable]:
    try:
        return table[attr]
    except KeyError:
        raise WireError(f"sheet attribute {attr!r} cannot be sent") from None


def _content(content: Content | None) -> list:
    if content is None:
        return []
    out = [content.raw, content.style.to_dict()]
    if content.fallback is not None:
        out.append(native.encode_value(content.fallback))
    return out


def _content_in(data: list) -> Content | None:
    if not data:
        return None
    fallback = native.decode_value(data[2]) if len(data) > 2 else None
    return Content(str(data[0]), Style.from_dict(data[1]), fallback)


def _target(target) -> str | None:
    return None if target is None else to_formula(target)[1:]


def _target_in(text: str | None):
    if text is None:
        return None
    try:
        return parse_formula("=" + text, keep_order=True)
    except ParseError:
        return ErrorLit(REF)


def _sheet_out(sheet: Sheet) -> dict:
    styles: list[Style] = []
    media: dict[str, bytes] = {}
    entry = native.sheet_to_dict(sheet, styles, {}, media)
    return {
        "sheet": entry,
        "styles": [s.to_dict() for s in styles],
        "media": {part: _b64(data) for part, data in media.items()},
        "source_text": [[r, c, *text] for (r, c), text in sorted(sheet.source_text.items())],
    }


def _sheet_in(data: dict, sheet_id: str) -> Sheet:
    """Built in a scratch workbook, like a loaded file's."""
    entry = data["sheet"]
    scratch = Workbook()
    sheet = Sheet(str(entry["name"]), sheet_id)
    scratch.insert_sheet(sheet, 0)
    styles = [Style.from_dict(s) for s in data.get("styles", [])]
    media = {part: base64.b64decode(v, validate=True) for part, v in data["media"].items()}
    native.read_sheet(scratch, entry, styles, media)
    native.read_names(scratch, sheet, entry.get("names", {}))
    sheet.source_text = {(r, c): tuple(text) for r, c, *text in data.get("source_text", [])}
    return sheet


# ----------------------------------------------------------- commands


class _Context:
    """Sheets by id; AddSheet adds its sheet for later commands."""

    def __init__(self, workbook: Workbook, reused: dict[str, Sheet]):
        self.workbook = workbook
        self.sheets = {s.id: s for s in workbook.sheets}
        self.reused = reused

    def sheet(self, sheet_id) -> Sheet:
        try:
            return self.sheets[sheet_id]
        except KeyError, TypeError:
            raise WireError(f"unknown sheet {sheet_id!r}") from None

    def scope(self, sheet_id) -> Sheet | None:
        return None if sheet_id is None else self.sheet(sheet_id)


_Encoder = Callable[[Command], dict]
_Decoder = Callable[[dict, _Context], Command]
_ENCODERS: dict[type, _Encoder] = {}
_DECODERS: dict[str, _Decoder] = {}


def _register(cls: type, encode: _Encoder, decode: _Decoder) -> None:
    _ENCODERS[cls] = encode
    _DECODERS[cls.__name__] = decode


def has_codec(cls: type) -> bool:
    return any(c in _ENCODERS for c in cls.__mro__)


def encode(command: Command) -> dict:
    """The applied command's effect."""
    return _encode(command.effect())


def _encode(command: Command) -> dict:
    cls = next((c for c in type(command).__mro__ if c in _ENCODERS), None)
    if cls is None:
        raise WireError(f"{type(command).__name__} cannot be sent")
    data = {"type": cls.__name__}
    if command.label:
        data["label"] = command.label
    data.update(_ENCODERS[cls](command))
    return data


def decode(data: dict, workbook: Workbook, reused: dict[str, Sheet] | None = None) -> Command:
    """Command for `workbook`. A `reused` sheet can be passed to keep references valid."""
    return _decode(data, _Context(workbook, reused or {}))


def _decode(data: dict, ctx: _Context) -> Command:
    try:
        decoder = _DECODERS[data["type"]]
        return decoder(data, ctx)
    except WireError:
        raise
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as e:
        kind = data.get("type") if isinstance(data, dict) else type(data).__name__
        raise WireError(f"damaged command {kind!r}: {e}") from e


def _label(data: dict) -> str:
    return str(data.get("label", ""))


def _cells_in(cells: list) -> dict:
    return {(int(r), int(c)): _content_in(rest) for r, c, *rest in cells}


_register(
    Transaction,
    lambda t: {"commands": [_encode(c) for c in t.commands]},
    lambda d, ctx: Transaction([_decode(c, ctx) for c in d["commands"]], _label(d)),
)
_register(
    SetCells,
    lambda t: {
        "sheet": t.sheet.id,
        "cells": [[r, c, *_content(v)] for (r, c), v in t.changes.items()],
    },
    lambda d, ctx: SetCells(ctx.sheet(d["sheet"]), _cells_in(d["cells"]), _label(d)),
)
_register(
    RestoreRaw,
    lambda t: {"sheet": t.sheet.id, "raws": [[r, c, raw] for (r, c), raw in t.raws.items()]},
    lambda d, ctx: RestoreRaw(
        ctx.sheet(d["sheet"]), {(int(r), int(c)): str(raw) for r, c, raw in d["raws"]}
    ),
)
_register(
    SetSizes,
    lambda t: {"sheet": t.sheet.id, "axis": t.axis.value, "sizes": list(t.sizes.items())},
    lambda d, ctx: SetSizes(
        ctx.sheet(d["sheet"]),
        Axis(d["axis"]),
        {int(i): None if s is None else int(s) for i, s in d["sizes"]},
        _label(d),
    ),
)
for _lines in (InsertLines, DeleteLines):
    _register(
        _lines,
        lambda t: {"sheet": t.sheet.id, "axis": t.axis.value, "index": t.index, "count": t.count},
        lambda d, ctx, cls=_lines: cls(
            ctx.sheet(d["sheet"]), Axis(d["axis"]), int(d["index"]), int(d["count"]), _label(d)
        ),
    )


def _scalar_out(t: SetSheetAttr) -> dict:
    encode_value = _attr_codec(_SCALARS, t.attr)[0]
    return {"sheet": t.sheet.id, "attr": t.attr, "value": encode_value(t.value)}


def _scalar_in(d: dict, ctx: _Context) -> Command:
    decode_value = _attr_codec(_SCALARS, d["attr"])[1]
    return SetSheetAttr(ctx.sheet(d["sheet"]), d["attr"], decode_value(d["value"]), _label(d))


def _splices_out(t: SpliceItems) -> dict:
    encode_item = _attr_codec(_LIST_ITEMS, t.attr)[0]
    splices = [[i, n, [encode_item(x) for x in items]] for i, n, items in t.splices]
    return {"sheet": t.sheet.id, "attr": t.attr, "splices": splices}


def _splices_in(d: dict, ctx: _Context) -> Command:
    decode_item = _attr_codec(_LIST_ITEMS, d["attr"])[1]
    splices = [(int(i), int(n), [decode_item(x) for x in items]) for i, n, items in d["splices"]]
    return SpliceItems(ctx.sheet(d["sheet"]), d["attr"], splices, _label(d))


def _entries_out(t: SetEntries) -> dict:
    encode_value = _attr_codec(_DICT_ITEMS, t.attr)[0]
    entries = [[r, c, None if v is None else encode_value(v)] for (r, c), v in t.entries.items()]
    return {"sheet": t.sheet.id, "attr": t.attr, "entries": entries}


def _entries_in(d: dict, ctx: _Context) -> Command:
    decode_value = _attr_codec(_DICT_ITEMS, d["attr"])[1]
    entries = {(int(r), int(c)): None if v is None else decode_value(v) for r, c, v in d["entries"]}
    return SetEntries(ctx.sheet(d["sheet"]), d["attr"], entries, _label(d))


_register(SetSheetAttr, _scalar_out, _scalar_in)
_register(SpliceItems, _splices_out, _splices_in)
_register(SetEntries, _entries_out, _entries_in)
_register(
    SetFreeze,
    lambda t: {"sheet": t.sheet.id, "rows": t.rows, "cols": t.cols},
    lambda d, ctx: SetFreeze(ctx.sheet(d["sheet"]), int(d["rows"]), int(d["cols"]), _label(d)),
)
_register(
    SetHidden,
    lambda t: {"sheet": t.sheet.id, "axis": t.axis.value, "hidden": sorted(t.hidden)},
    lambda d, ctx: SetHidden(
        ctx.sheet(d["sheet"]), Axis(d["axis"]), {int(i) for i in d["hidden"]}, _label(d)
    ),
)
_register(
    SetLineLocks,
    lambda t: {
        "sheet": t.sheet.id,
        "axis": t.axis.value,
        "lock": t.lock,
        "locks": sorted(t.locks.items()),
    },
    lambda d, ctx: SetLineLocks(
        ctx.sheet(d["sheet"]),
        Axis(d["axis"]),
        None if d["lock"] is None else bool(d["lock"]),
        {int(i): bool(v) for i, v in d["locks"]},
        _label(d),
    ),
)
_register(
    SetFiltered,
    lambda t: {"sheet": t.sheet.id, "rows": sorted(t.rows)},
    lambda d, ctx: SetFiltered(ctx.sheet(d["sheet"]), {int(r) for r in d["rows"]}, _label(d)),
)
_register(
    SetExternal,
    lambda t: {"external": native.external_to_list(t.external)},
    lambda d, ctx: SetExternal(native.external_from_list(d["external"]), _label(d)),
)
_register(
    SetWorkbookProtection,
    lambda t: {"protection": None if t.protection is None else t.protection.to_dict()},
    lambda d, ctx: SetWorkbookProtection(
        _optional(WorkbookProtection.from_dict)(d["protection"]), _label(d)
    ),
)
_register(
    RenameTable,
    lambda t: {"old": t.old, "new": t.new},
    lambda d, ctx: RenameTable(str(d["old"]), str(d["new"]), _label(d)),
)
_register(
    RenameTableColumn,
    lambda t: {"table": t.table, "old": t.old, "new": t.new},
    lambda d, ctx: RenameTableColumn(str(d["table"]), str(d["old"]), str(d["new"]), _label(d)),
)
_register(
    UndoRename,
    lambda t: {
        "forward": _encode(t.forward),
        "back": _encode(t.back),
        "rewritten": [[s.id, r, c, raw] for (s, r, c), raw in t.rewritten.items()],
    },
    lambda d, ctx: UndoRename(
        _decode(d["forward"], ctx),
        _decode(d["back"], ctx),
        {(ctx.sheet(s), int(r), int(c)): str(raw) for s, r, c, raw in d["rewritten"]},
    ),
)
_register(
    MoveCells,
    lambda t: {
        "src_sheet": t.src_sheet.id,
        "src": t.src.to_a1(),
        "dst_sheet": t.dst_sheet.id,
        "row": t.row,
        "col": t.col,
    },
    lambda d, ctx: MoveCells(
        ctx.sheet(d["src_sheet"]),
        Range.parse(d["src"]),
        ctx.sheet(d["dst_sheet"]),
        int(d["row"]),
        int(d["col"]),
        _label(d),
    ),
)
_register(
    SetName,
    lambda t: {
        "name": t.name,
        "target": _target(t.target),
        "scope": None if t.scope is None else t.scope.id,
        "hidden": t.hidden,
        "comment": t.comment,
    },
    lambda d, ctx: SetName(
        str(d["name"]),
        _target_in(d["target"]),
        _label(d),
        ctx.scope(d["scope"]),
        bool(d["hidden"]),
        str(d["comment"]),
    ),
)
_register(
    RenameName,
    lambda t: {"old": t.old, "new": t.new, "scope": None if t.scope is None else t.scope.id},
    lambda d, ctx: RenameName(str(d["old"]), str(d["new"]), _label(d), ctx.scope(d["scope"])),
)
_register(
    MoveNameScope,
    lambda t: {
        "name": t.name,
        "old_scope": None if t.old_scope is None else t.old_scope.id,
        "new_scope": None if t.new_scope is None else t.new_scope.id,
    },
    lambda d, ctx: MoveNameScope(
        str(d["name"]), ctx.scope(d["old_scope"]), ctx.scope(d["new_scope"]), _label(d)
    ),
)


def _same_data(a, b) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _add_sheet_in(d: dict, ctx: _Context) -> Command:
    sheet_id = str(d["sheet"])
    if sheet_id in ctx.sheets:
        raise WireError(f"sheet {sheet_id!r} already present")
    sheet = ctx.reused.get(sheet_id)
    if sheet is None or not _same_data(_sheet_out(sheet), d["content"]):
        sheet = _sheet_in(d["content"], sheet_id)
    ctx.sheets[sheet_id] = sheet
    return AddSheet(sheet, int(d["index"]), _label(d))


_register(
    AddSheet,
    lambda t: {"sheet": t.sheet.id, "index": t.index, "content": _sheet_out(t.sheet)},
    _add_sheet_in,
)
_register(
    RemoveSheet,
    lambda t: {"sheet": t.sheet.id},
    lambda d, ctx: RemoveSheet(ctx.sheet(d["sheet"]), _label(d)),
)
_register(
    RenameSheet,
    lambda t: {"sheet": t.sheet.id, "name": t.name},
    lambda d, ctx: RenameSheet(ctx.sheet(d["sheet"]), str(d["name"]), _label(d)),
)
_register(
    MoveSheet,
    lambda t: {"sheet": t.sheet.id, "index": t.index},
    lambda d, ctx: MoveSheet(ctx.sheet(d["sheet"]), int(d["index"]), _label(d)),
)


# ---------------------------------------------------------- workbooks


def encode_workbook(workbook: Workbook) -> dict:
    """Stored state with sheet ids."""
    media: dict[str, bytes] = {}
    data = native.to_dict(workbook, media)
    return {
        "version": VERSION,
        "workbook": data,
        "media": {part: _b64(content) for part, content in media.items()},
        "sheet_ids": [s.id for s in workbook.sheets],
        "source_text": [
            [[r, c, *text] for (r, c), text in sorted(s.source_text.items())]
            for s in workbook.sheets
        ],
    }


def decode_workbook(data: dict) -> Workbook:
    try:
        if data["version"] > VERSION:
            raise WireError("workbook data of a newer version")
        media = {part: base64.b64decode(v, validate=True) for part, v in data["media"].items()}
        workbook = native.from_dict(data["workbook"], media)
        ids, texts = data["sheet_ids"], data["source_text"]
        if not len(ids) == len(texts) == len(workbook.sheets) or len(set(ids)) != len(ids):
            raise WireError("sheet ids do not match the sheets")
        for sheet, sheet_id, text in zip(workbook.sheets, ids, texts, strict=True):
            sheet.id = str(sheet_id)
            sheet.source_text = {(r, c): tuple(t) for r, c, *t in text}
    except WireError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        raise WireError(f"damaged workbook data: {e}") from e
    return workbook
