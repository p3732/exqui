# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Collapsible toolbar section."""

from gi.repository import GObject, Gtk, Pango

from ..widgets.color_blob import ColorBlob


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/section.ui")
class ToolbarSection(Gtk.Box):
    """Collapsible `content`, shown in a popover while collapsed."""

    __gtype_name__ = "ExquiToolbarSection"

    MORE = "pan-down-symbolic"

    summary = Gtk.Template.Child()
    popover = Gtk.Template.Child()
    overview = Gtk.Template.Child()

    section = GObject.Property(type=str)  # as in win.collapse-<section>-buttons
    title = GObject.Property(type=str)

    def __init__(self, **kwargs):
        self._content: Gtk.Widget | None = None
        self._collapsed = False
        super().__init__(**kwargs)

    @GObject.Property(type=Gtk.Widget)
    def content(self) -> Gtk.Widget | None:
        return self._content

    @content.setter
    def content(self, widget: Gtk.Widget | None) -> None:
        if self._content is not None:
            self._release_content()
        self._content = widget
        self._place_content()

    @GObject.Property(type=bool, default=False)
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, collapsed: bool) -> None:
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        if self._content is not None:
            self._release_content()
            self._place_content()

    def _release_content(self) -> None:
        if self._content.get_parent() is self:
            self.remove(self._content)
        else:
            self.popover.popdown()
            self.popover.set_child(None)

    def _place_content(self) -> None:
        if self._content is None:
            return
        # optional: adjust for the popover
        if (show_collapsed := getattr(self._content, "show_collapsed", None)) is not None:
            show_collapsed(self._collapsed)
        if self._collapsed:
            self.popover.set_child(self._content)
        else:
            self.prepend(self._content)

    @Gtk.Template.Callback()
    def separator_icon(self, _button, collapsed: bool) -> str:
        return "pan-end-symbolic" if collapsed else "pan-start-symbolic"

    @Gtk.Template.Callback()
    def separator_margin(self, _button, collapsed: bool) -> int:
        return 0 if collapsed else 6  # next to the overview, else apart from the buttons

    @Gtk.Template.Callback()
    def separator_tooltip(self, _button, collapsed: bool) -> str:
        return _("Expand Section") if collapsed else _("Collapse Section")

    @Gtk.Template.Callback()
    def separator_action(self, _button, section: str) -> str | None:
        return f"win.collapse-{section}-buttons" if section else None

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
