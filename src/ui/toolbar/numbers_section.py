# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Decimal places."""

from gi.repository import Gtk

from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in numbers_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/numbers_section.ui")
class NumbersSection(MenuSection):
    __gtype_name__ = "ExquiNumbersSection"
