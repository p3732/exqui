"""Colour button of the toolbar and dialogs: shows its colour as a ColorBlob, opens a
Gtk.ColorDialog."""

from gi.repository import Gdk, GLib, GObject, Gtk

from .color_blob import ColorBlob


class ColorButton(Gtk.Button):
    """Button opening a colour dialog; emits notify::rgba like GtkColorDialogButton.

    role 'fg': icon in the colour on a contrasting black or white blob; role 'bg': blob in the
    colour with a black or white icon. With rgba None only the plain icon is shown."""

    __gtype_name__ = "ExquiColorButton"

    rgba = GObject.Property(type=Gdk.RGBA)
    title = GObject.Property(type=str, default="")
    icon_name = GObject.Property(type=str, default="")
    role = GObject.Property(type=str, default="fg")

    def __init__(self, **kwargs):
        self._blob = ColorBlob()
        super().__init__(**kwargs)
        self.set_child(self._blob)
        # look like an icon-only button (flat, square padding)
        self.add_css_class("flat")
        self.add_css_class("image-button")
        for prop in ("rgba", "icon-name", "role"):
            self.connect(f"notify::{prop}", lambda *_: self._update_blob())
        self._update_blob()

    def _update_blob(self) -> None:
        self._blob.show_color(*self.content())

    def content(self) -> tuple[str, Gdk.RGBA | None, str]:
        """What the button shows (for ColorBlob.show_color): icon, colour, role."""
        return self.props.icon_name, self.props.rgba, self.props.role

    def get_rgba(self) -> Gdk.RGBA | None:
        return self.props.rgba

    def set_rgba(self, rgba: Gdk.RGBA | None) -> None:
        self.props.rgba = rgba

    def do_clicked(self):
        dialog = Gtk.ColorDialog(title=self.props.title, with_alpha=False)
        root = self.get_root()
        dialog.choose_rgba(
            root if isinstance(root, Gtk.Window) else None, self.props.rgba, None, self._on_chosen
        )

    def _on_chosen(self, dialog, result):
        try:
            rgba = dialog.choose_rgba_finish(result)
        except GLib.Error:
            return  # cancelled
        if rgba is not None:
            self.set_rgba(rgba)
