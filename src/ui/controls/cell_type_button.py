# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell type (number format) menu button; its popover lists the types with an example each."""

from gi.repository import GObject, Gtk, Pango

from ...core.text.formatting import CELL_TYPE_SAMPLES, cell_type_format, format_value


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_row.ui")
class CellTypeRow(Gtk.ListBoxRow):
    __gtype_name__ = "ExquiCellTypeRow"

    example_label: Gtk.Label = Gtk.Template.Child()

    kind = GObject.Property(type=str, default="")
    title = GObject.Property(type=str, default="")
    current = GObject.Property(type=bool, default=False)  # checked: the cell's type

    @Gtk.Template.Callback()
    def check_opacity(self, _image, current: bool) -> float:
        return 1.0 if current else 0.0


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_button.ui")
class CellTypeButton(Gtk.MenuButton):
    """Emits "chosen" with a cell type (core.formatting.CELL_TYPES) or "custom"."""

    __gtype_name__ = "ExquiCellTypeButton"
    __gsignals__ = {"chosen": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    popover: Gtk.Popover = Gtk.Template.Child()
    type_stack: Gtk.Stack = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        titles = {row.kind: row.title for row in self.rows()}
        titles["custom"] = _("Custom")  # the menu entry has an ellipsis
        for kind, title in titles.items():
            # shortened with "…" when the window is very narrow (long translations)
            label = Gtk.Label(
                label=title, xalign=0, width_chars=4, ellipsize=Pango.EllipsizeMode.END
            )
            self.type_stack.add_named(label, kind)

    def rows(self) -> list[CellTypeRow]:
        out = []
        box = self.popover.get_child().get_child()
        if isinstance(box, Gtk.Viewport):
            box = box.get_child()
        child = box.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.ListBox):
                row = child.get_first_child()
                while row is not None:
                    if isinstance(row, CellTypeRow):
                        out.append(row)
                    row = row.get_next_sibling()
            child = child.get_next_sibling()
        return out

    def set_locale(self, loc) -> None:
        """Examples in the locale's conventions (currency, date order)."""
        self.locale = loc
        for row in self.rows():
            sample = CELL_TYPE_SAMPLES.get(row.kind)
            text = ""
            if sample is not None:
                text = format_value(sample, cell_type_format(row.kind, loc), loc).strip()
            row.example_label.set_label(text)

    def show_type(self, kind: str | None) -> None:
        """Check and label the current type ("Custom" for formats of no type)."""
        for row in self.rows():
            row.current = row.kind == kind
        self.type_stack.set_visible_child_name(kind or "custom")
        # else screen readers read the labels of all types
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.shown_type()])

    def shown_type(self) -> str:
        return self.type_stack.get_visible_child().get_label()

    def choose(self, kind: str) -> None:
        self.popover.popdown()
        self.emit("chosen", kind)

    @Gtk.Template.Callback()
    def on_row_activated(self, _listbox, row):
        self.choose(row.kind)
