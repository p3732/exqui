# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from exqui.core.util.image_type import image_type

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def test_image_type():
    assert image_type(PNG) == "png"
    assert image_type(b"\xff\xd8\xff\xe0abc") == "jpeg"
    assert image_type(b"GIF89a...") == "gif"
    assert image_type(b"<?xml version='1.0'?><svg xmlns='x'/>") == "svg"
    assert image_type(b"RIFF\x00\x00\x00\x00WAVE") is None
    assert image_type(b"hello") is None
