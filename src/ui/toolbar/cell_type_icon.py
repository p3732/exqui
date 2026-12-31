# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Adw, GObject, Gtk

from ..widgets import icon_text  # noqa: F401  (used in cell_type_icon.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_icon.ui")
class CellTypeIcon(Adw.Bin):
    """Icon of a cell type, for percent and currencies their sign as text."""

    __gtype_name__ = "ExquiCellTypeIcon"

    ICONS = {
        "automatic": "exqui-magic-wand-symbolic",
        "text": "exqui-text-t-symbolic",
        "number": "exqui-numbers-symbolic",
        "scientific": "exqui-scientific-symbolic",
        "date": "exqui-calendar-symbolic",
        "time": "exqui-clock-symbolic",
        "datetime": "exqui-calendar-symbolic",
        "duration": "exqui-stopwatch-symbolic",
        "custom": "document-edit-symbolic",
    }

    kind = GObject.Property(type=str, default="custom")
    currency = GObject.Property(type=str, default="")
    wide = GObject.Property(type=bool, default=False)  # room for a currency code

    @Gtk.Template.Callback()
    def page(self, _icon, kind: str) -> str:
        return "icon" if kind in self.ICONS else "text"

    @Gtk.Template.Callback()
    def icon(self, _icon, kind: str) -> str | None:
        return self.ICONS.get(kind)

    @Gtk.Template.Callback()
    def text(self, _icon, kind: str, currency: str) -> str:
        if kind == "percent":
            return "%"
        return currency if len(currency) <= 3 else currency[:2] + "…"
