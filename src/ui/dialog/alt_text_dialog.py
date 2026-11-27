# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Picture alt text dialog."""

from gi.repository import Adw, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/alt_text_dialog.ui")
class AltTextDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiAltTextDialog"

    entry: Gtk.Entry = Gtk.Template.Child()

    def __init__(self, text: str, **kwargs):
        super().__init__(**kwargs)
        self.entry.set_text(text)

    @property
    def text(self) -> str:
        return self.entry.get_text().strip()
