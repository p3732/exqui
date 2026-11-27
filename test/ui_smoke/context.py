"""The context a step gets: a fresh window whose workbook holds the base table."""

from dataclasses import dataclass, field

from exqui.core.editing.commands import SetCells
from exqui.core.model.address import Range
from exqui.core.model.sheet import DEFAULT_STYLE
from gi.repository import Adw, Gtk

# The base table every step starts from (A1:D5); canonical text, as stored.
BASE_CELLS = {
    (0, 0): "Item", (0, 1): "Price", (0, 2): "Qty", (0, 3): "Total",
    (1, 0): "Apple", (1, 1): "1.5", (1, 2): "4", (1, 3): "=B2*C2",
    (2, 0): "Banana", (2, 1): "0.25", (2, 2): "12", (2, 3): "=B3*C3",
    (3, 0): "Cherry", (3, 1): "3", (3, 2): "7", (3, 3): "=B4*C4",
    (4, 3): "=SUM(D2:D4)",
}  # fmt: skip


@dataclass
class Ctx:
    """What a step works with: the app, its window, the grid and sheet worked on."""

    app: Adw.Application
    win: Adw.ApplicationWindow
    wb: object
    grid: Gtk.Widget
    sheet: object
    loc: object
    launched: list = field(default_factory=list)  # links the window was asked to open
    outdir: str = "."  # where files and screenshots go

    def n(self, text):
        """Canonical number -> locale input."""
        return text.replace(".", self.loc.decimal)

    def f(self, text):
        """Canonical formula -> locale formula."""
        return text.replace(",", self.loc.arg_sep)

    def date_text(self):
        """26 November 2026 (serial 46352) as typed in the locale."""
        parts = {"d": "26", "m": "11", "y": "2026"}
        return self.loc.date_sep.join(parts[p] for p in self.loc.date_order)

    def current(self):
        """Work on the window's current grid and sheet from now on."""
        self.grid = self.win.grid()
        self.sheet = self.grid.sheet
        return self.grid, self.sheet


def configure():
    """Process-wide settings for all steps."""
    # no animations: dialogs complete at once for screenshots
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)


def fresh(app, outdir):
    """A new window holding only the base table, other windows closed (yield from);
    returns its Ctx. Steps so start alike, whatever ran before."""
    old = list(app.get_windows())
    win = app.new_window()
    ctx = Ctx(app, win, win.workbook, None, None, win.locale, outdir=outdir)
    win.launch_uri = ctx.launched.append  # don't open links externally
    win.set_default_size(1000, 640)
    win.present()
    for w in old:  # after the new one exists, so the app keeps running
        if getattr(w, "workbook", None) is not None:
            w.workbook.history.mark_saved()
        w.destroy()
    yield
    grid, sheet = ctx.current()
    ctx.wb.execute(
        SetCells(sheet, {pos: (text, DEFAULT_STYLE) for pos, text in BASE_CELLS.items()})
    )
    ctx.wb.history.clear()  # undo in a step never removes the base table
    ctx.wb.history.mark_saved()
    grid.select_range(Range.parse("A1"))
    yield
    return ctx
