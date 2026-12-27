# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Gtk

from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in rules_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/rules_section.ui")
class RulesSection(MenuSection):
    __gtype_name__ = "ExquiRulesSection"
