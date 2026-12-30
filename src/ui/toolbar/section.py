# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Collapsible toolbar section."""

from gi.repository import GObject, Gtk

from ..widgets.color_blob import ColorBlob
from .cell_type_icon import CellTypeIcon


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/section.ui")
class ToolbarSection(Gtk.Box):
    """A popover shows the content while collapsed. The content can bring its `own_popover` instead
    and is then hidden itself."""

    __gtype_name__ = "ExquiToolbarSection"

    MORE = "pan-down-symbolic"

    summary = Gtk.Template.Child()
    content_popover: Gtk.Popover = Gtk.Template.Child()
    overview = Gtk.Template.Child()

    section = GObject.Property(type=str)  # as in win.collapse-<section>-buttons
    title = GObject.Property(type=str)
    separator = GObject.Property(type=bool, default=True)

    def __init__(self, **kwargs):
        self._content: Gtk.Widget | None = None
        self._collapsed = False
        super().__init__(**kwargs)

    @property
    def popover(self) -> Gtk.Popover:
        return self.summary.get_popover()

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
        self.popover.popdown()
        if self._content.get_parent() is self:
            self.remove(self._content)
        else:
            self.content_popover.set_child(None)
        if self.popover is not self.content_popover:
            self.summary.set_popover(self.content_popover)

    def _place_content(self) -> None:
        if self._content is None:
            return
        # optional: adjust for the popover
        if (show_collapsed := getattr(self._content, "show_collapsed", None)) is not None:
            show_collapsed(self._collapsed)
        own_popover = getattr(self._content, "own_popover", None)
        self._content.set_visible(not self._collapsed or own_popover is None)
        if self._collapsed and own_popover is not None:
            self.summary.set_popover(own_popover)
            self.append(self._content)
        elif self._collapsed:
            for name in getattr(self._content, "POPOVER_STYLES", ()):
                self.content_popover.add_css_class(name)
            self.content_popover.set_child(self._content)
        else:
            self.append(self._content)

    def show_overview(self, items: list[tuple[str, object]], first_icon: str) -> None:
        """Items ("icon", name), ("text", text), ("blob", (icon, background, foreground)),
        ("cell-type", (kind, currency)), else `first_icon`; then 'more'."""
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
            elif kind == "blob":
                blob = ColorBlob()
                blob.set_colors(*value)
                box.append(blob)
            elif kind == "cell-type":
                box.append(CellTypeIcon(kind=value[0], currency=value[1], wide=True))
            else:
                # fixed width for up to 3 digits (font size)
                box.append(Gtk.Label(label=value, width_chars=3, css_classes=["numeric"]))
