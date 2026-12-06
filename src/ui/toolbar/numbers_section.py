# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Decimal places."""

from gi.repository import Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/numbers_section.ui")
class NumbersSection(Gtk.Box):
    __gtype_name__ = "ExquiNumbersSection"
