# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import GObject, Gtk

from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in rules_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/rules_section.ui")
class RulesSection(MenuSection):
    __gtype_name__ = "ExquiRulesSection"

    # of the selected cells
    has_locked = GObject.Property(type=bool, default=False)
    has_unlocked = GObject.Property(type=bool, default=True)
