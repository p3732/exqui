"""The cell type (number format) menu: a button showing the current type,
its popover lists the types with an example each (core.formatting)."""

from gi.repository import GObject, Gtk

from ...core.presentation.formatting import CELL_TYPE_SAMPLES, cell_type_format, format_value


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_row.ui")
class CellTypeRow(Gtk.ListBoxRow):
    __gtype_name__ = "ExquiCellTypeRow"

    check: Gtk.Image = Gtk.Template.Child()
    title_label: Gtk.Label = Gtk.Template.Child()
    example_label: Gtk.Label = Gtk.Template.Child()

    kind = GObject.Property(type=str, default="")

    @GObject.Property(type=str, default="")
    def title(self) -> str:
        return self.title_label.get_label()

    @title.setter
    def title(self, value: str) -> None:
        self.title_label.set_label(value)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/cell_type_button.ui")
class CellTypeButton(Gtk.MenuButton):
    """Emits "chosen" with a cell type (core.formatting.CELL_TYPES) or
    "custom" (asks for a format)."""

    __gtype_name__ = "ExquiCellTypeButton"
    __gsignals__ = {"chosen": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    popover: Gtk.Popover = Gtk.Template.Child()
    type_label: Gtk.Label = Gtk.Template.Child()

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
        """Check the current type and name it on the button ("Custom" for
        formats of no type)."""
        title = None
        for row in self.rows():
            current = row.kind == kind
            row.check.set_opacity(1.0 if current else 0.0)
            if current:
                title = row.title
        self.type_label.set_label(title or _("Custom"))

    def choose(self, kind: str) -> None:
        self.popover.popdown()
        self.emit("chosen", kind)

    @Gtk.Template.Callback()
    def on_row_activated(self, _listbox, row):
        self.choose(row.kind)
