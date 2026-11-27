# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Conversions between stored colors ("#rrggbb", CSS specs) and Gdk.RGBA."""

from gi.repository import Gdk

from ...core.util.colors import rgb_hex


def rgba(spec: str | None) -> Gdk.RGBA | None:
    """None for no color or an unparsable spec."""
    color = Gdk.RGBA()
    return color if spec and color.parse(spec) else None


def rgb(spec: str | None) -> tuple[float, float, float] | None:
    """(red, green, blue) in 0..1 for cairo; None like rgba()."""
    color = rgba(spec)
    return None if color is None else (color.red, color.green, color.blue)


def to_hex(color: Gdk.RGBA) -> str:
    """'#rrggbb' (alpha dropped), the form styles store."""
    return rgb_hex(color.red, color.green, color.blue)
