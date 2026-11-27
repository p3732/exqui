# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Picture border dialog (core.model.drawing.Drawing.border)."""

from gi.repository import Adw, GObject, Gtk

from ..util import color_conversion


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/picture_border_dialog.ui")
class PictureBorderDialog(Adw.Dialog):
    """Emits "chosen" with ("#rrggbb", width) or ("", 0) for no border."""

    __gtype_name__ = "ExquiPictureBorderDialog"
    __gsignals__ = {"chosen": (GObject.SignalFlags.RUN_FIRST, None, (str, float))}

    border_row: Adw.SwitchRow = Gtk.Template.Child()
    color_row: Adw.ActionRow = Gtk.Template.Child()
    color_button: Gtk.ColorDialogButton = Gtk.Template.Child()
    width_row: Adw.SpinRow = Gtk.Template.Child()

    def __init__(self, border, **kwargs):
        super().__init__(**kwargs)
        self.color_button.set_rgba(color_conversion.rgba(border[0] if border else "#000000"))
        self.width_row.set_value(border[1] if border else 1.0)
        self.border_row.set_active(border is not None)
        self.on_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        on = self.border_row.get_active()
        self.color_row.set_sensitive(on)
        self.width_row.set_sensitive(on)

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        if self.border_row.get_active():
            color = color_conversion.to_hex(self.color_button.get_rgba())
            self.emit("chosen", color, self.width_row.get_value())
        else:
            self.emit("chosen", "", 0.0)
        self.close()
