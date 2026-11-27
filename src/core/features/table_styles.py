"""Approximate looks of Excel's built-in table styles (GTK-free).

TableStyleLight1–21, Medium1–28, Dark1–11. Within a family, each group of
seven shares a pattern; the position picks the colour: grey/black, then the
six Office theme accents. Close, not pixel-exact.
"""

import re
from dataclasses import dataclass

# grey/black, then the Office theme's accents 1–6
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


def _mix(a: str, b: str, t: float) -> str:
    """t = 0: a, t = 1: b."""
    ca = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def tint(color: str, t: float) -> str:
    return _mix(color, "#ffffff", t)


def shade(color: str, t: float) -> str:
    return _mix(color, "#000000", t)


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
        if group == 0:  # lines in the colour, light banding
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
