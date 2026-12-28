# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Color arithmetic on stored colors ('#rrggbb') and channels in 0..1."""


def channels(color: str) -> tuple[float, float, float]:
    """(red, green, blue) in 0..1 of '#rrggbb'."""
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return red, green, blue


def rgb_hex(red: float, green: float, blue: float) -> str:
    """'#rrggbb' of channels in 0..1."""
    return "#{:02x}{:02x}{:02x}".format(*(round(v * 255) for v in (red, green, blue)))


def luminance(red: float, green: float, blue: float) -> float:
    """Relative luminance (WCAG 2) of an sRGB color, channels in 0..1."""

    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(red) + 0.7152 * lin(green) + 0.0722 * lin(blue)


# black and white contrast equally with a color of this luminance
EQUAL_CONTRAST = 0.179


def contrast_text(background: str) -> str:
    """Black or white ('#rrggbb'), whichever contrasts more with background."""
    return "#000000" if luminance(*channels(background)) > EQUAL_CONTRAST else "#ffffff"


def mix(a: str, b: str, t: float) -> str:
    """'#rrggbb' between a (t = 0) and b (t = 1)."""
    ca = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(
        *(round(x + (y - x) * t) for x, y in zip(ca, cb, strict=True))
    )


def tint(color: str, t: float) -> str:
    """color lightened toward white by t (0..1)."""
    return mix(color, "#ffffff", t)


def shade(color: str, t: float) -> str:
    """color darkened toward black by t (0..1)."""
    return mix(color, "#000000", t)
