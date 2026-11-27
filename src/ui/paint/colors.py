"""Conversions between stored colours ("#rrggbb", CSS specs) and Gdk.RGBA. GTK-free colour
arithmetic is in core/presentation/colors.py."""

from gi.repository import Gdk

from ...core.presentation.colors import rgb_hex


def rgba(spec: str | None) -> Gdk.RGBA | None:
    """Parsed colour, None for no colour or an unparsable spec."""
    color = Gdk.RGBA()
    return color if spec and color.parse(spec) else None


def rgb(spec: str | None) -> tuple[float, float, float] | None:
    """(red, green, blue) in 0..1 for cairo; None like rgba()."""
    color = rgba(spec)
    return None if color is None else (color.red, color.green, color.blue)


def to_hex(color: Gdk.RGBA) -> str:
    """'#rrggbb' (alpha dropped), the form styles store."""
    return rgb_hex(color.red, color.green, color.blue)
