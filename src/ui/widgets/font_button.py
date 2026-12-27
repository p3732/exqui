# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Font button: shows its font family, opens a Gtk.FontDialog."""

from gi.repository import GLib, GObject, Gtk, Pango


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/font_button.ui")
class FontButton(Gtk.Button):
    """Unlike GtkFontDialogButton: fixed width, and a missing font's name instead of "None"."""

    __gtype_name__ = "ExquiFontButton"

    family = GObject.Property(type=str, default="")
    in_menu = GObject.Property(type=bool, default=False)

    dialog: Gtk.FontDialog = Gtk.Template.Child()
    missing_icon: Gtk.Image = Gtk.Template.Child()
    family_label: Gtk.Label = Gtk.Template.Child()

    def _installed(self, name: str | None) -> Pango.FontFamily | None:
        families = self.get_pango_context().list_families()
        return next((f for f in families if f.get_name() == name), None)

    @Gtk.Template.Callback()
    def is_missing(self, _button, family: str | None) -> bool:
        return bool(family) and self._installed(family) is None

    @Gtk.Template.Callback()
    def spacing(self, _button, in_menu: bool) -> int:
        return 9 if in_menu else 6

    @Gtk.Template.Callback()
    def tooltip(self, _button, family: str | None) -> str:
        if self.is_missing(self, family):
            return _("Font: {name} (not installed)").format(name=family)
        return _("Font: {name}").format(name=family or "")

    @Gtk.Template.Callback()
    def font_attributes(self, _button, family: str | None) -> Pango.AttrList:
        """The family's own font, not bold as buttons are."""
        desc = Pango.FontDescription()
        desc.set_family(family or "")
        desc.set_weight(Pango.Weight.NORMAL)
        attributes = Pango.AttrList()
        attributes.insert(Pango.attr_font_desc_new(desc))
        return attributes

    @Gtk.Template.Callback()
    def on_clicked(self, _button):
        # close potential popover parent
        popover = self.get_ancestor(Gtk.Popover)
        if popover is not None:
            popover.popdown()
        root = self.get_root()
        self.dialog.choose_family(
            root if isinstance(root, Gtk.Window) else None,
            self._installed(self.props.family),
            None,
            self._on_chosen,
        )

    def _on_chosen(self, dialog, result):
        try:
            family = dialog.choose_family_finish(result)
        except GLib.Error:
            return  # canceled
        if family is not None:
            self.props.family = family.get_name()
