from gi.repository import Adw, Gtk

from ..grid.view import GridView  # noqa: F401  (registers the type for the template)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sheet_view.ui")
class SheetView(Adw.Bin):
    """A tab page: the scrolled grid of one sheet."""

    __gtype_name__ = "ExquiSheetView"

    grid: GridView = Gtk.Template.Child()
