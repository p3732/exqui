# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell text layout for screen and print, via a `make_layout(text) -> Pango.Layout` factory."""

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Pango

from ...core.base.values import is_number
from ...core.model.sheet import Cell, Sheet, Style
from ...core.text.formatting import FILL, default_alignment, format_value
from ...core.text.localization import NumberLocale

PAD = 5  # horizontal text padding inside cells
VPAD = 2  # vertical text padding for top/bottom alignment

LayoutFactory = Callable[[str], Pango.Layout]

_PANGO_ALIGN = {
    "left": Pango.Alignment.LEFT,
    "center": Pango.Alignment.CENTER,
    "right": Pango.Alignment.RIGHT,
    "justify": Pango.Alignment.LEFT,
}


def font_attributes(style: Style) -> Pango.AttrList | None:
    attrs = []
    if style.bold:
        attrs.append(Pango.attr_weight_new(Pango.Weight.BOLD))
    if style.italic:
        attrs.append(Pango.attr_style_new(Pango.Style.ITALIC))
    if style.underline:
        attrs.append(Pango.attr_underline_new(Pango.Underline.SINGLE))
    if style.strikethrough:
        attrs.append(Pango.attr_strikethrough_new(True))
    if style.font:
        attrs.append(Pango.attr_family_new(style.font))
    if style.font_size:
        attrs.append(Pango.attr_size_new(int(style.font_size * Pango.SCALE)))
    if not attrs:
        return None
    lst = Pango.AttrList()
    for a in attrs:
        lst.insert(a)
    return lst


def build_layout(
    make_layout: LayoutFactory,
    text: str,
    style: Style,
    wrap_width: float | None = None,
    align: str = "left",
) -> Pango.Layout:
    layout = make_layout(text)
    attrs = font_attributes(style)
    if attrs is not None:
        layout.set_attributes(attrs)
    if wrap_width is not None:
        layout.set_width(int(max(1, wrap_width) * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_alignment(_PANGO_ALIGN.get(align, Pango.Alignment.LEFT))
        layout.set_justify(align == "justify")
    return layout


def _expand_fill(make_layout: LayoutFactory, text: str, style: Style, width: float) -> str:
    """Repeat the fill character (format code '*x') to fill `width`."""
    index = text.index(FILL)
    char = text[index + 1 : index + 2] or " "
    rest = (text[:index] + text[index + 2 :]).replace(FILL, "")

    def exact_width(part: str) -> float:
        return build_layout(make_layout, part, style).get_size()[0] / Pango.SCALE

    # rounded widths would add up with every repetition
    char_width = max(1, exact_width(char * 50) / 50)
    rest_width = exact_width(rest) if rest else 0
    count = max(1, int((int(width) - rest_width) / char_width))
    return text[:index] + char * count + text[index + 2 :].replace(FILL, "")


def effective_align(style: Style, value) -> str:
    return style.align if style.align != "general" else default_alignment(value)


@dataclass(slots=True)
class PlacedText:
    layout: Pango.Layout
    x: float  # layout origin
    y: float
    clip: tuple[float, float, float, float]


def place_cell_text(
    make_layout: LayoutFactory,
    sheet: Sheet,
    r: int,
    c: int,
    cell: Cell,
    x: float,
    y: float,
    w: float,
    h: float,
    overflow_end: int,
    loc: NumberLocale,
    overflow: bool = True,
    overflow_start: int = 0,
    blocked: tuple[int, int] | None = None,
) -> PlacedText | None:
    """Lay out a cell's text inside the rectangle (x, y, w, h).

    Unwrapped text that does not fit overflows into empty, unmerged neighbors like in Excel
    (unless overflow=False): Overflow ends at overflow_start/overflow_end respectively. Numbers that
    do not fit become '###'. `blocked` can be a cell being edited which also stops overflowing.
    """
    style, value = cell.style, cell.value
    text = format_value(value, style.number_format, loc, fill=not style.wrap)
    if not text:
        return None
    if FILL in text:
        text = _expand_fill(make_layout, text, style, w - 2 * PAD)
    align = effective_align(style, value)
    if style.wrap:
        layout = build_layout(make_layout, text, style, w - 2 * PAD, align)
        tw, th = layout.get_pixel_size()
        tx = x + PAD
        clip = (x, y, w, h)
    else:
        text = text.replace("\n", " ")
        layout = build_layout(make_layout, text, style)
        tw, th = layout.get_pixel_size()
        clip_x, clip_w = x, w
        if tw + 2 * PAD > w:
            if is_number(value):
                per_char = tw / max(1, len(text))
                layout = build_layout(
                    make_layout, "#" * max(1, int((w - 2 * PAD) // max(1, per_char))), style
                )
                tw, th = layout.get_pixel_size()
                align = "right"
            elif overflow:
                need = tw + 2 * PAD - w  # beyond the cell
                if align == "center":
                    left = right = need / 2
                elif align == "right":
                    left, right = need, 0
                else:
                    left, right = 0, need
                if right > 0:
                    clip_w += _spread(sheet, r, range(c + 1, overflow_end + 1), right, blocked)
                if left > 0:
                    extra = _spread(
                        sheet, r, range(c - 1, max(overflow_start, 0) - 1, -1), left, blocked
                    )
                    clip_x -= extra
                    clip_w += extra
        if align == "right":
            tx = x + w - PAD - tw
        elif align == "center":
            tx = x + (w - tw) / 2
        else:
            tx = x + PAD
        clip = (clip_x, y, clip_w, h)
    if style.valign == "top":
        ty = y + VPAD
    elif style.valign == "bottom":
        ty = y + h - VPAD - th
    else:
        ty = y + (h - th) / 2
    return PlacedText(layout, tx, ty, clip)


def _spread(
    sheet: Sheet, r: int, cols: range, need: float, blocked: tuple[int, int] | None = None
) -> float:
    """Width of the empty, unmerged cells of row r in `cols` (in order) covered by text
    overflowing by `need` px, up to the first filled, merged or `blocked` cell."""
    width = 0.0
    for cc in cols:
        if (
            width >= need
            or (r, cc) == blocked
            or sheet.filled(r, cc)
            or (sheet.merges and sheet.merge_at(r, cc))
        ):
            break
        width += sheet.cols.size(cc)
    return width


def required_height(make_layout: LayoutFactory, cell: Cell, width: float, loc: NumberLocale) -> int:
    """Row height to show the cell's text completely."""
    text = format_value(cell.value, cell.style.number_format, loc)
    if not text:
        return 0
    if cell.style.wrap:
        layout = build_layout(
            make_layout, text, cell.style, width - 2 * PAD, effective_align(cell.style, cell.value)
        )
    else:
        layout = build_layout(make_layout, text.replace("\n", " "), cell.style)
    return layout.get_pixel_size()[1] + 2 * VPAD + 2


def required_width(make_layout: LayoutFactory, cell: Cell, loc: NumberLocale) -> int:
    text = format_value(cell.value, cell.style.number_format, loc)
    if not text or cell.style.wrap:
        return 0
    layout = build_layout(make_layout, text.replace("\n", " "), cell.style)
    return layout.get_pixel_size()[0] + 2 * PAD + 4
