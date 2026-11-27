"""Image data of drawings as GTK textures (screen) and cairo surfaces (print),
cached per image."""

import io
from collections import OrderedDict
from typing import Callable

import cairo
from gi.repository import Gdk, GLib

from ...core.features.drawings import Image


class _DecodedCache:
    """Least recently used decoded images, limited by their decoded size
    (a photo of a few MB on disk takes ~100 MB as pixels), not their count."""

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
    """The image as a texture; None when GTK cannot read it."""
    return _textures(image)


def natural_size(image: Image) -> tuple[int, int] | None:
    tex = texture(image)
    return None if tex is None else (tex.get_width(), tex.get_height())


def _surface(image: Image) -> cairo.ImageSurface | None:
    tex = texture(image)
    if tex is None:
        return None
    return cairo.ImageSurface.create_from_png(io.BytesIO(tex.save_to_png_bytes().get_data()))


# printing only: smaller, and cleared after each print job (release_print_cache)
_surfaces = _DecodedCache(_surface, budget=64 * 1024 * 1024)


def surface(image: Image) -> cairo.ImageSurface | None:
    """The image as a cairo surface."""
    return _surfaces(image)


def release_print_cache() -> None:
    """Free the cairo surfaces decoded for a print job."""
    _surfaces.cache_clear()


def png_image(tex: Gdk.Texture) -> Image:
    """Texture as PNG image data."""
    return Image(tex.save_to_png_bytes().get_data(), "png")
