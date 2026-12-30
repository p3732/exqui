# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import GObject, Graphene, Gtk

from ..util.lifetime import connect_weak


class IconText(Gtk.Widget):
    """Text in the size of an icon or of a currency code, scaled down if it is wider."""

    __gtype_name__ = "ExquiIconText"

    SIZE = 16

    text = GObject.Property(type=str, default="")
    wide = GObject.Property(type=bool, default=False)  # room for a currency code

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        connect_weak(self, "notify::text", self._on_text)
        connect_weak(self, "notify::wide", self._on_wide)

    def _on_text(self, *_args) -> None:
        self.queue_draw()

    def _on_wide(self, *_args) -> None:
        self.queue_resize()

    def do_measure(self, orientation, _for_size):
        size = self.SIZE
        if self.props.wide and orientation == Gtk.Orientation.HORIZONTAL:
            size = max(size, self.create_pango_layout("USD").get_pixel_size()[0])
        return size, size, -1, -1

    def do_snapshot(self, snapshot):
        if not self.props.text:
            return
        layout = self.create_pango_layout(self.props.text)
        width, height = layout.get_pixel_size()
        scale = min(1, self.get_width() / width)
        offset = Graphene.Point()
        offset.init(
            (self.get_width() - width * scale) / 2, (self.get_height() - height * scale) / 2
        )
        snapshot.translate(offset)
        snapshot.scale(scale, scale)
        snapshot.append_layout(layout, self.get_color())
