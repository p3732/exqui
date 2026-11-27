# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import pytest
from exqui.core.util.colors import (
    EQUAL_CONTRAST,
    channels,
    contrast_text,
    luminance,
    rgb_hex,
)


def test_channels_and_hex_round_trip():
    assert channels("#ff8000") == (1.0, 128 / 255, 0.0)
    assert rgb_hex(*channels("#1c71d8")) == "#1c71d8"
    assert rgb_hex(1, 0.5, 0) == "#ff8000"


@pytest.mark.parametrize(
    "color, expected",
    [("#000000", 0.0), ("#ffffff", 1.0), ("#ff0000", 0.2126), ("#00ff00", 0.7152)],
)
def test_luminance(color, expected):
    assert luminance(*channels(color)) == pytest.approx(expected)


def test_contrast_text_switches_at_equal_contrast():
    assert contrast_text("#ffffff") == "#000000" and contrast_text("#000000") == "#ffffff"
    assert contrast_text("#f6d32d") == "#000000"  # yellow
    assert contrast_text("#1c71d8") == "#ffffff"  # blue
    light, dark = 0.47, 0.45  # grays just above and below EQUAL_CONTRAST
    assert luminance(dark, dark, dark) < EQUAL_CONTRAST < luminance(light, light, light)
    assert contrast_text(rgb_hex(light, light, light)) == "#000000"
    assert contrast_text(rgb_hex(dark, dark, dark)) == "#ffffff"
