# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Bold, italic, underline, strikethrough."""

from gi.repository import Gtk

from .section import ToolbarSection


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/text_style_section.ui")
class TextStyleSection(ToolbarSection):
    __gtype_name__ = "ExquiTextStyleSection"
    SECTION = "edit"

    content = Gtk.Template.Child()
    summary = Gtk.Template.Child()
    overview = Gtk.Template.Child()
    collapse = Gtk.Template.Child()
