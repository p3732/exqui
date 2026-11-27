"""A rounded colour blob with a symbolic icon (toolbar colour buttons, their collapsed
overview, conditional formatting previews), and black or white for contrast."""

import gi

gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gsk, Gtk  # noqa: E402

from ...core.presentation.colors import EQUAL_CONTRAST, luminance  # noqa: E402

_BLACK = Gdk.RGBA(red=0, green=0, blue=0, alpha=1)
_WHITE = Gdk.RGBA(red=1, green=1, blue=1, alpha=1)


def contrast_color(c: Gdk.RGBA) -> Gdk.RGBA:
    """Black or white, whichever contrasts more with c."""
    return _BLACK if luminance(c.red, c.green, c.blue) > EQUAL_CONTRAST else _WHITE


class ColorBlob(Gtk.Widget):
    """A rounded blob in one colour with a symbolic icon in another.

    Without a background no blob is drawn; without a foreground the icon
    uses the widget's text colour."""

    __gtype_name__ = "ExquiColorBlob"

    SIZE = 24
    ICON = 16
    RADIUS = 6

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.icon_name = ""
        self.background: Gdk.RGBA | None = None
        self.foreground: Gdk.RGBA | None = None

    def set_colors(
        self, icon_name: str, background: Gdk.RGBA | None, foreground: Gdk.RGBA | None
    ) -> None:
        self.icon_name, self.background, self.foreground = icon_name, background, foreground
        self.queue_draw()

    def show_color(self, icon_name: str, color: Gdk.RGBA | None, role: str) -> None:
        """How a ColorButton of `role` shows `color` (None: the plain icon)."""
        if color is None:
            self.set_colors(icon_name, None, None)
            return
        other = contrast_color(color)
        if role == "bg":
            self.set_colors(icon_name, color, other)
        else:
            self.set_colors(icon_name, other, color)

    def do_measure(self, _orientation, _for_size):
        return self.SIZE, self.SIZE, -1, -1

    @staticmethod
    def _fill(snapshot, x, y, size, radius, color):
        rect = Graphene.Rect()
        rect.init(x, y, size, size)
        # keep the struct referenced: init_from_rect() returns a pointer into it
        # and a temporary would be freed before the snapshot reads it
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(rect, radius)
        snapshot.push_rounded_clip(rounded)
        snapshot.append_color(color, rect)
        snapshot.pop()

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w < self.SIZE or h < self.SIZE:
            return
        x, y = (w - self.SIZE) / 2, (h - self.SIZE) / 2
        if self.background is not None:
            # faint outline (slightly larger blob) keeps a blob in the toolbar's colour visible
            outline = self.get_color()
            outline.alpha = 0.15
            self._fill(snapshot, x, y, self.SIZE, self.RADIUS, outline)
            self._fill(snapshot, x + 1, y + 1, self.SIZE - 2, self.RADIUS - 1, self.background)
        if not self.icon_name:
            return
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        icon = theme.lookup_icon(
            self.icon_name, None, self.ICON, self.get_scale_factor(), self.get_direction(), 0
        )
        snapshot.save()
        offset = Graphene.Point()
        offset.init((w - self.ICON) / 2, (h - self.ICON) / 2)
        snapshot.translate(offset)
        icon.snapshot_symbolic(
            snapshot, self.ICON, self.ICON, [self.foreground or self.get_color()]
        )
        snapshot.restore()
