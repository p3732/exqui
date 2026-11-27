# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Adw, Gtk

from ..grid.view import GridView


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sheet_view.ui")
class SheetView(Adw.Bin):
    """Tab page: scrolled grid of one sheet."""

    __gtype_name__ = "ExquiSheetView"

    grid: GridView = Gtk.Template.Child()
