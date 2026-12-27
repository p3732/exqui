# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Charts, images, links, notes."""

from gi.repository import Gtk

from .menu_section import MenuSection
from .section_button import SectionButton  # noqa: F401  (used in insert_section.blp)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/insert_section.ui")
class InsertSection(MenuSection):
    __gtype_name__ = "ExquiInsertSection"
