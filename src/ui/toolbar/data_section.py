# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Tables, filters, sorting, validation."""

from gi.repository import Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/data_section.ui")
class DataSection(Gtk.Box):
    __gtype_name__ = "ExquiDataSection"
