# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Image file type sniffed from the data (no Pillow needed)."""

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"BM", "bmp"),
    (b"RIFF", "webp"),  # also needs b"WEBP" at offset 8
)


def image_type(data: bytes) -> str | None:
    """Extension sniffed from the data's first bytes; None if unknown."""
    head = data[:512]
    for signature, extension in _SIGNATURES:
        if head.startswith(signature):
            if extension == "webp" and head[8:12] != b"WEBP":
                continue
            return extension
    text = head.lstrip().lower()
    if text.startswith(b"<svg") or (text.startswith(b"<?xml") and b"<svg" in text):
        return "svg"
    return None
