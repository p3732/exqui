# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Graphene


def draw_border_line(
    snapshot, color, border, horizontal: bool, pos: float, start: float, end: float
):
    """Border line centered on `pos`, extended by half its width so corners join."""
    width = border.width
    start, end = start - width / 2, end + width / 2
    offsets = (
        [(-width / 2, 1), (width / 2 - 1, 1)] if border.line == "double" else [(-width / 2, width)]
    )
    dash = border.dash
    rect = Graphene.Rect
    for offset, thickness in offsets:
        a = start
        while a < end:
            b = min(end, a + dash[0]) if dash else end
            if horizontal:
                snapshot.append_color(color, rect().init(a, pos + offset, b - a, thickness))
            else:
                snapshot.append_color(color, rect().init(pos + offset, a, thickness, b - a))
            a = b + (dash[1] if dash else 0)
