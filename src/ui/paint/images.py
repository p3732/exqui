# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Drawing images as GTK textures (screen) and cairo surfaces (print), cached per image."""

import io
from collections import OrderedDict
from collections.abc import Callable

import cairo
from gi.repository import Gdk, GLib

from ...core.fileio.xlsx_io import XLSX_PICTURE_TYPES
from ...core.model.drawing import Image


class _DecodedCache:
    """LRU of decoded images, limited by decoded size (a few-MB photo takes ~100 MB as
    pixels), not count."""

    def __init__(self, decode: Callable, budget: int):
        self.decode, self.budget = decode, budget
        self.entries: OrderedDict = OrderedDict()  # image -> (decoded, bytes)
        self.size = 0

    def __call__(self, image: Image):
        if image in self.entries:
            self.entries.move_to_end(image)
            return self.entries[image][0]
        decoded = self.decode(image)
        cost = _pixel_bytes(decoded)
        self.entries[image] = (decoded, cost)
        self.size += cost
        # drop the oldest, but always keep the newest entry
        while self.size > self.budget and len(self.entries) > 1:
            _old, (_decoded, old_cost) = self.entries.popitem(last=False)
            self.size -= old_cost
        return decoded

    def cache_clear(self) -> None:
        self.entries.clear()
        self.size = 0


def _pixel_bytes(decoded) -> int:
    if decoded is None:
        return 0
    return decoded.get_width() * decoded.get_height() * 4


def _texture(image: Image) -> Gdk.Texture | None:
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(image.data))
    except GLib.Error:
        return None


# shared by all windows of the process
_textures = _DecodedCache(_texture, budget=256 * 1024 * 1024)


def texture(image: Image) -> Gdk.Texture | None:
    """None when GTK cannot read the image."""
    return _textures(image)


def natural_size(image: Image) -> tuple[int, int] | None:
    tex = texture(image)
    return None if tex is None else (tex.get_width(), tex.get_height())


def _surface(image: Image) -> cairo.ImageSurface | None:
    tex = texture(image)
    if tex is None:
        return None
    return cairo.ImageSurface.create_from_png(io.BytesIO(tex.save_to_png_bytes().get_data()))


# print only: smaller, cleared after each print job (release_print_cache)
_surfaces = _DecodedCache(_surface, budget=64 * 1024 * 1024)


def surface(image: Image) -> cairo.ImageSurface | None:
    return _surfaces(image)


def release_print_cache() -> None:
    """Free cairo surfaces decoded for a print job."""
    _surfaces.cache_clear()


def png_image(tex: Gdk.Texture) -> Image:
    """Texture as PNG image data."""
    return Image(tex.save_to_png_bytes().get_data(), "png")


def insertable(image: Image) -> tuple[Image | None, bool]:
    """The image and, whether it was converted to PNG because Excel files cannot
    " hold its format; None if GTK cannot read it."""
    if image.extension in XLSX_PICTURE_TYPES:
        return image, False
    tex = _texture(image)  # uncached: the original is not kept
    return (None, False) if tex is None else (png_image(tex), True)
