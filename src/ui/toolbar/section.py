# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Base of the toolbar's collapsible sections."""

from gi.repository import Gtk, Pango

from ..widgets.color_blob import ColorBlob


class ToolbarSection(Gtk.Box):
    """Buttons `content` (ending in `collapse`), or while collapsed `summary` showing `overview`.

    Subclass templates declare these children: PyGObject binds only a class's own.
    SECTION: name in win.collapse-<section>-buttons.
    """

    __gtype_name__ = "ExquiToolbarSection"

    SECTION = ""
    MORE = "view-more-horizontal-symbolic"

    content: Gtk.Box
    summary: Gtk.Button
    overview: Gtk.Box
    collapse: Gtk.Button

    def set_collapsed(self, collapsed: bool) -> None:
        """Overview button instead of the buttons."""
        self.content.set_visible(not collapsed)
        self.summary.set_visible(collapsed)

    def show_overview(self, items: list[tuple[str, object]], first_icon: str) -> None:
        """Items ("icon", name), ("text", text), ("color", ColorButton.content()), else
        `first_icon`; then 'more'."""
        items = (items or [("icon", first_icon)]) + [("icon", self.MORE)]
        if getattr(self, "_shown", None) == items:
            return
        self._shown = items
        box = self.overview
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        for kind, value in items:
            if kind == "icon":
                box.append(Gtk.Image(icon_name=value))
            elif kind == "color":  # as the color button draws it
                blob = ColorBlob()
                blob.show_color(*value)
                box.append(blob)
            else:
                box.append(
                    Gtk.Label(label=value, ellipsize=Pango.EllipsizeMode.END, max_width_chars=16)
                )
