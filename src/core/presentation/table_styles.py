# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Approximate looks of Excel's built-in table styles.

TableStyleLight1–21, Medium1–28, Dark1–11. Within a family, each group of
seven shares a pattern; the position picks the color: gray/black, then the
six Office theme accents. Close, not pixel-exact.
"""

import re
from dataclasses import dataclass

from ..base.address import Range
from ..model.tables import Table
from ..util.colors import contrast_text, shade, tint

# gray/black, then the Office theme's accents 1–6
COLORS = ("#595959", "#4472c4", "#ed7d31", "#a5a5a5", "#ffc000", "#5b9bd5", "#70ad47")
_NAME = re.compile(r"TableStyle(Light|Medium|Dark)(\d+)", re.IGNORECASE)
_COUNTS = {"light": 21, "medium": 28, "dark": 11}


@dataclass(frozen=True, slots=True)
class TableLook:
    header_bg: str | None = None
    header_fg: str | None = None  # None: automatic (contrasting with header_bg)
    body_bg: str | None = None  # every data row
    band_bg: str | None = None  # every other data row (with banded rows)
    body_fg: str | None = None
    line: str | None = None  # lines between the rows
    outline: str | None = None  # around the table and below the header


PLAIN = TableLook()  # no style: only the bold header and totals


def parse(name: str | None) -> tuple[str, int] | None:
    """(family, number) of a built-in style name, None for others."""
    m = _NAME.fullmatch(name or "")
    if m is None:
        return None
    family, number = m.group(1).lower(), int(m.group(2))
    return (family, number) if 1 <= number <= _COUNTS[family] else None


def look(name: str | None) -> TableLook:
    """Custom or unknown names: PLAIN."""
    found = parse(name)
    if found is None:
        return PLAIN
    family, number = found
    group, index = divmod(number - 1, 7)
    color = COLORS[index]
    white, black = "#ffffff", "#000000"
    if family == "light":
        if group == 0:  # lines in the color, light banding
            return TableLook(band_bg=tint(color, 0.8), outline=color)
        if group == 1:  # filled header
            return TableLook(header_bg=color, header_fg=white, outline=color)
        return TableLook(band_bg=tint(color, 0.8), line=tint(color, 0.4), outline=color)
    if family == "medium":
        if group == 0:  # filled header, light banding, lines
            return TableLook(
                header_bg=color, header_fg=white, band_bg=tint(color, 0.8), line=tint(color, 0.4)
            )
        if group == 1:  # filled header, tinted body, white lines
            return TableLook(
                header_bg=color,
                header_fg=white,
                body_bg=tint(color, 0.8),
                band_bg=tint(color, 0.6),
                line=white,
            )
        if group == 2:  # dark header
            return TableLook(
                header_bg=black, header_fg=white, band_bg=tint(color, 0.8), line=tint(color, 0.4)
            )
        return TableLook(
            body_bg=tint(color, 0.8), band_bg=tint(color, 0.6), line=tint(color, 0.4), outline=color
        )
    if group == 0:  # dark body, white text
        return TableLook(
            header_bg=black,
            header_fg=white,
            body_bg=shade(color, 0.25),
            band_bg=color,
            body_fg=white,
        )
    return TableLook(
        header_bg=black, header_fg=white, body_bg=tint(color, 0.8), band_bg=tint(color, 0.6)
    )


# preset styles, in display order
PRESETS = (
    "",
    "TableStyleMedium2",
    "TableStyleMedium3",
    "TableStyleMedium7",
    "TableStyleMedium5",
    "TableStyleMedium1",
    "TableStyleLight9",
    "TableStyleDark2",
)


# ----------------------------------------------------------- appearance


def _row_fills(table: Table) -> dict[int, str]:
    """{row: background} painted by the table style."""
    style = look(table.style)
    out: dict[int, str] = {}
    data = table.data
    for r in range(data.top, data.bottom + 1):
        banded = table.banded and (r - data.top) % 2 == 0 and style.band_bg
        bg = style.band_bg if banded else style.body_bg
        if bg:
            out[r] = bg
    if table.header and style.header_bg:
        out[table.range.top] = style.header_bg
    return out


def fills(table: Table) -> list[tuple[Range, str]]:
    """(row range, background color) the table's style paints."""
    rng = table.range
    return [(Range(r, rng.left, r, rng.right), bg) for r, bg in sorted(_row_fills(table).items())]


def row_lines(table: Table) -> list[tuple[int, str]]:
    """(row, color) of style lines at a row's top edge (bottom + 1: below the table)."""
    style = look(table.style)
    rng, data = table.range, table.data
    out = []
    if style.line:
        out += [(r, style.line) for r in range(data.top + 1, data.bottom + 1)]
    if style.outline:
        out += [(rng.top, style.outline), (rng.bottom + 1, style.outline)]
        if table.header:
            out.append((data.top, style.outline))
    if table.totals:
        out.append((rng.bottom, style.outline or style.header_bg or "#000000"))
    return out


def display_changes(sheet, region: Range) -> dict[tuple[int, int], dict]:
    """Per-cell style changes of the table look: bold header/totals, readable
    text on fills (unless the cell has its own fg)."""
    out: dict[tuple[int, int], dict] = {}
    for table in sheet.tables:
        rng = table.range.intersect(region)
        if rng is None:
            continue
        style = look(table.style)
        row_fills = _row_fills(table)
        for r in range(rng.top, rng.bottom + 1):
            bold = r in (table.header_row, table.totals_row)
            bg = row_fills.get(r)
            fg = style.header_fg if r == table.header_row else style.body_fg
            if fg is None and bg is not None:
                fg = contrast_text(bg)
            if not bold and fg is None:
                continue
            for c in range(rng.left, rng.right + 1):
                change = {"bold": True} if bold else {}
                if fg is not None and sheet.style(r, c).fg is None:
                    change["fg"] = fg
                if change:
                    out[(r, c)] = change
    return out
