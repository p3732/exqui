"""Colour arithmetic on stored colours ('#rrggbb') and channels in 0..1 (GTK-free).

Parsing other colour specs into Gdk.RGBA lives in ui/colors.py."""


def channels(color: str) -> tuple[float, float, float]:
    """(red, green, blue) in 0..1 of '#rrggbb'."""
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return red, green, blue


def rgb_hex(red: float, green: float, blue: float) -> str:
    """'#rrggbb' of channels in 0..1."""
    return "#{:02x}{:02x}{:02x}".format(*(round(v * 255) for v in (red, green, blue)))


def luminance(red: float, green: float, blue: float) -> float:
    """Relative luminance (WCAG 2) of an sRGB colour, channels in 0..1."""

    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(red) + 0.7152 * lin(green) + 0.0722 * lin(blue)


# black and white contrast equally with a colour of this luminance
EQUAL_CONTRAST = 0.179
