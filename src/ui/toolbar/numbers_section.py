# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Decimal places."""

from gi.repository import Gtk

from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/numbers_section.ui")
class NumbersSection(ToolbarSection):
    __gtype_name__ = "ExquiNumbersSection"
    SECTION = "number"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
