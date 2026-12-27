# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Color button: shows its color as a ColorBlob, opens a Gtk.ColorDialog."""

from gi.repository import Gdk, GLib, GObject, Gtk

from ..util.lifetime import connect_weak
from .color_blob import ColorBlob


class ColorButton(Gtk.Button):
    """Emits notify::rgba like GtkColorDialogButton.

    role 'fg': icon in the color on a black/white blob; 'bg': blob in the color with a
    black/white icon. rgba None: plain icon."""

    __gtype_name__ = "ExquiColorButton"

    rgba = GObject.Property(type=Gdk.RGBA)
    title = GObject.Property(type=str, default="")
    icon_name = GObject.Property(type=str, default="")
    role = GObject.Property(type=str, default="fg")
    in_menu = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs):
        self.blob = ColorBlob()
        label = Gtk.Label(xalign=0, visible=False)
        super().__init__(**kwargs)
        self.bind_property("title", label, "label", GObject.BindingFlags.SYNC_CREATE)
        self.bind_property("in-menu", label, "visible", GObject.BindingFlags.SYNC_CREATE)
        box = Gtk.Box(spacing=5)  # text aligned with entries whose icon has no blob
        box.append(self.blob)
        box.append(label)
        self.set_child(box)
        for prop in ("rgba", "icon-name", "role"):
            connect_weak(self, f"notify::{prop}", self._on_look_changed)
        self._update_blob()

    def _on_look_changed(self, *_args) -> None:
        self._update_blob()

    def _update_blob(self) -> None:
        self.blob.show_color(*self.content())

    def content(self) -> tuple[str, Gdk.RGBA | None, str]:
        """Shown icon, color, role."""
        return self.props.icon_name, self.props.rgba, self.props.role

    def get_rgba(self) -> Gdk.RGBA | None:
        return self.props.rgba

    def set_rgba(self, rgba: Gdk.RGBA | None) -> None:
        self.props.rgba = rgba

    def do_clicked(self):
        # close potential popover parent
        widget = self.get_ancestor(Gtk.Popover)
        if widget is not None:
            widget.popdown()
        dialog = Gtk.ColorDialog(title=self.props.title, with_alpha=False)
        root = self.get_root()
        dialog.choose_rgba(
            root if isinstance(root, Gtk.Window) else None, self.props.rgba, None, self._on_chosen
        )

    def _on_chosen(self, dialog, result):
        try:
            rgba = dialog.choose_rgba_finish(result)
        except GLib.Error:
            return  # canceled
        if rgba is not None:
            self.set_rgba(rgba)
