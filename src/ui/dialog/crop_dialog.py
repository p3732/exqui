# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Picture crop dialog: share cut away per side (see core.features.anchoring.cropped)."""

from gi.repository import Adw, GObject, Gtk

from ...core.features.anchoring import MAX_CROP
from ..util.feedback import mark_error


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/crop_dialog.ui")
class CropDialog(Adw.Dialog):
    """Emits "cropped" (left, top, right, bottom as shares 0–1)."""

    __gtype_name__ = "ExquiCropDialog"
    __gsignals__ = {"cropped": (GObject.SignalFlags.RUN_FIRST, None, (float, float, float, float))}

    group: Adw.PreferencesGroup = Gtk.Template.Child()
    left_row: Adw.SpinRow = Gtk.Template.Child()
    top_row: Adw.SpinRow = Gtk.Template.Child()
    right_row: Adw.SpinRow = Gtk.Template.Child()
    bottom_row: Adw.SpinRow = Gtk.Template.Child()
    remove_button: Gtk.Button = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, crop, **kwargs):
        super().__init__(**kwargs)
        self._description = self.group.get_description()
        for row, share in zip(self._rows(), crop, strict=True):
            row.set_value(round(share * 100))
        self.on_changed()

    def _rows(self):
        return (self.left_row, self.top_row, self.right_row, self.bottom_row)

    def crop(self) -> tuple[float, float, float, float]:
        return tuple(row.get_value() / 100 for row in self._rows())

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        left, top, right, bottom = self.crop()
        wide, high = left + right > MAX_CROP + 1e-9, top + bottom > MAX_CROP + 1e-9
        for row, bad in zip(self._rows(), (wide, high, wide, high), strict=True):
            mark_error(row, bad)
        self.apply_button.set_sensitive(not (wide or high))
        self.group.set_description(
            _("At least 5 % of the picture must stay") if wide or high else self._description
        )

    @Gtk.Template.Callback()
    def on_remove(self, *_args):
        self.emit("cropped", 0.0, 0.0, 0.0, 0.0)
        self.close()

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        if not self.apply_button.get_sensitive():
            return
        self.emit("cropped", *self.crop())
        self.close()
