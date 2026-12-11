# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Copy/paste blocks of cells (clipboard core)."""

import csv
import io
from dataclasses import dataclass, field

from ..base.address import Range
from ..features import validation
from ..formula.refshift import shift_raw
from ..model.drawing import Drawing
from ..model.sheet import Content, Sheet
from ..model.tables import column_map, explicit_raw
from ..text.formatting import format_value
from ..text.localization import CANONICAL, NumberLocale
from ..text.userinput import value_raw
from .commands import SetSheetAttr

# sheet attributes copied with a block (= Extras/Parts field names)
PASTED = ("merges", "notes", "links", "validation")


@dataclass(slots=True)
class Extras:
    """PASTED parts copied with a block, at source positions."""

    merges: list[Range] = field(default_factory=list)
    notes: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)
    validation: list = field(default_factory=list)

    @classmethod
    def of(cls, sheet: Sheet, rng: Range) -> Extras:
        return cls(
            [m for m in sheet.merges if rng.contains_range(m)],
            {pos: n for pos, n in sheet.notes.items() if rng.contains(*pos)},
            {pos: link for pos, link in sheet.links.items() if rng.contains(*pos)},
            validation.extract(sheet.validation, rng)[1] if sheet.validation else [],
        )


@dataclass(slots=True)
class Parts:
    """Working copy of a sheet's PASTED parts for building a paste or fill."""

    merges: list[Range]
    notes: dict
    links: dict
    validation: list

    @classmethod
    def of(cls, sheet: Sheet) -> Parts:
        return cls(*(type(v)(v) for v in (getattr(sheet, attr) for attr in PASTED)))

    def commands(self, sheet: Sheet) -> list:
        """Commands applying changed parts to sheet."""
        return [
            SetSheetAttr(sheet, attr, getattr(self, attr), "Paste")
            for attr in PASTED
            if getattr(self, attr) != getattr(sheet, attr)
        ]


def paste_parts(
    parts: Parts, extras: Extras, drow: int, dcol: int, area: Range, notes: bool = True
) -> None:
    """Replace parts within area by extras moved by (drow, dcol); extras
    outside area (clipped fill tile) dropped. notes=False leaves notes alone."""
    parts.merges = [m for m in parts.merges if m.intersect(area) is None]
    parts.merges += [
        moved for m in extras.merges if area.contains_range(moved := m.shifted(drow, dcol))
    ]
    for attr in ("notes", "links") if notes else ("links",):
        kept = {pos: v for pos, v in getattr(parts, attr).items() if not area.contains(*pos)}
        for (r, c), v in getattr(extras, attr).items():
            if area.contains(r + drow, c + dcol):
                kept[(r + drow, c + dcol)] = v
        setattr(parts, attr, kept)
    rules = validation.remove_area(parts.validation, area)
    for rule in extras.validation:
        ranges = tuple(
            piece
            for rng in rule.ranges
            if (piece := rng.shifted(drow, dcol).intersect(area)) is not None
        )
        if ranges:
            rules.append(validation.reanchored(rule, ranges))
    parts.validation = rules


@dataclass(slots=True)
class Block:
    top: int
    left: int
    cells: list[list[Content | None]]
    text: str
    table_columns: dict = field(default_factory=dict)  # for shifting structured refs
    extras: Extras = field(default_factory=Extras)

    @property
    def rows(self) -> int:
        return len(self.cells)

    @property
    def cols(self) -> int:
        return len(self.cells[0]) if self.cells else 0

    def contents_at(self, row: int, col: int) -> dict[tuple[int, int], Content | None]:
        """Contents for pasting with the top-left corner at (row, col)."""
        dr, dc = row - self.top, col - self.left
        out: dict[tuple[int, int], Content | None] = {}
        for i, line in enumerate(self.cells):
            for j, content in enumerate(line):
                if content is not None:
                    content = Content(
                        shift_raw(content.raw, dr, dc, self.table_columns), content.style
                    )
                out[(row + i, col + j)] = content
        return out


@dataclass
class ClipboardState:
    """What Exqui put on the clipboard (one per process).

    Pasting text still equal to `text` pastes `block` (cells with formulas and
    styles) instead; a `cut` range of `sheet` is moved by the paste. A copied
    picture is kept as `drawing` (other apps get its image)."""

    text: str
    block: Block | None
    sheet: Sheet
    cut: Range | None
    drawing: Drawing | None = None

    def cut_in(self, sheet: Sheet) -> Range | None:
        """Range of `sheet` to be moved by a paste, if any."""
        return self.cut if self.sheet is sheet else None


def clip_to_used(sheet: Sheet, rng: Range) -> Range:
    rows, cols = sheet.extent()
    bottom = max(rng.top, min(rng.bottom, rows - 1))
    right = max(rng.left, min(rng.right, cols - 1))
    return Range(rng.top, rng.left, bottom, right)


def copy_block(sheet: Sheet, rng: Range, loc: NumberLocale = CANONICAL, wb=None) -> Block:
    """Copy cells; text holds displayed values in `loc`. wb lets structured
    references shift on paste."""
    rng = clip_to_used(sheet, rng)
    cells, texts = [], []
    for r in range(rng.top, rng.bottom + 1):
        line, tline = [], []
        for c in range(rng.left, rng.right + 1):
            cell = sheet.cell(r, c)
            if (r, c) in sheet.spilled and (cell is None or not cell.raw):
                # spilled cells copy as values
                style = sheet.style(r, c)
                v = sheet.value(r, c)
                line.append(Content(value_raw(v), style))
                tline.append(format_value(v, style.number_format, loc))
                continue
            line.append(None if cell is None else Content(explicit_raw(cell), cell.style))
            tline.append(
                "" if cell is None else format_value(cell.value, cell.style.number_format, loc)
            )
        cells.append(line)
        texts.append(tline)
    columns = column_map(wb) if wb is not None else {}
    return Block(rng.top, rng.left, cells, to_tsv(texts), columns, Extras.of(sheet, rng))


def to_tsv(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, dialect="excel-tab", lineterminator="\n")
    writer.writerows(rows)
    return buf.getvalue()


def parse_tsv(text: str) -> list[list[str]]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.removesuffix("\n")
    if "\t" not in text and "\n" not in text:
        return [[text]]
    return [row for row in csv.reader(io.StringIO(text), dialect="excel-tab")] or [[""]]
