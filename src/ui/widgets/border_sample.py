# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Gdk, GLib, GObject, Gtk

from ...core.model.borders import Border
from ..paint.border_line import draw_border_line
from ..util.lifetime import connect_weak


class BorderSample(Gtk.Widget):
    __gtype_name__ = "ExquiBorderSample"

    line = GObject.Property(type=str, default="thin")
    rgba = GObject.Property(type=Gdk.RGBA)

    WIDTH, HEIGHT = 48, 16

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        for prop in ("line", "rgba"):
            connect_weak(self, f"notify::{prop}", self._on_changed)

    def _on_changed(self, *_args) -> None:
        self.queue_draw()

    def do_measure(self, orientation, _for_size):
        size = self.WIDTH if orientation == Gtk.Orientation.HORIZONTAL else self.HEIGHT
        return size, size, -1, -1

    def do_snapshot(self, snapshot):
        border = Border(self.props.line)
        half = border.width / 2
        center = self.get_height() // 2 - border.width // 2 + half  # on whole pixels
        color = self.props.rgba or self.get_color()
        draw_border_line(snapshot, color, border, True, center, half, self.get_width() - half)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/border_line_check.ui")
class BorderLineCheck(Gtk.CheckButton):
    __gtype_name__ = "ExquiBorderLineCheck"

    title = GObject.Property(type=str)
    line = GObject.Property(type=str)
    rgba = GObject.Property(type=Gdk.RGBA)

    @Gtk.Template.Callback()
    def on_line(self, *_args):
        self.set_action_target_value(GLib.Variant.new_string(self.props.line))
