"""The formula bar: cell reference (name box), formula entry, cell type menu and the search
bar (debounced search field, options, replace row) that replaces the formula entry while
searching.

It only shows what the window gives it and reports input as signals; what a typed
reference means, committing to the grid and running the search stay in the window."""

from gi.repository import Gdk, GObject, Gtk

from ...core.source import SourceId
from ..feedback import mark_error
from . import cell_type_button  # noqa: F401  (registers the template used in formula_bar.blp)

_ENTER = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/formula_bar.ui")
class FormulaBar(Gtk.Box):
    __gtype_name__ = "ExquiFormulaBar"
    __gsignals__ = {
        # text typed into the name box (Enter)
        "reference-entered": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # the user changed the formula entry's text
        "formula-edited": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # Enter (move: True, go to the next row) or Ctrl+Enter (move: False)
        "formula-confirmed": (GObject.SignalFlags.RUN_FIRST, None, (str, bool)),
        # Escape in the formula entry
        "edit-cancelled": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "cell-type-chosen": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # search text changed (debounced by SEARCH_DELAY_MS while typing)
        "search-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # Enter / Shift+Enter / Escape in the search field
        "search-next": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "search-previous": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "search-stop": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # Enter in the replace entry
        "replace-activate": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    name_group: Gtk.Box = Gtk.Template.Child()
    name_box: Gtk.Entry = Gtk.Template.Child()
    names_button: Gtk.Button = Gtk.Template.Child()
    formula_stack: Gtk.Stack = Gtk.Template.Child()
    formula_entry: Gtk.Entry = Gtk.Template.Child()
    search_field: Gtk.Box = Gtk.Template.Child()
    search_text: Gtk.Text = Gtk.Template.Child()
    filter_button: Gtk.MenuButton = Gtk.Template.Child()
    search_nav: Gtk.Box = Gtk.Template.Child()
    replace_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    replace_row: Gtk.Box = Gtk.Template.Child()
    replace_entry: Gtk.Entry = Gtk.Template.Child()
    replace_button = Gtk.Template.Child()
    number_format = Gtk.Template.Child()
    search_button: Gtk.ToggleButton = Gtk.Template.Child()

    SEARCH_DELAY_MS = 100

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._quiet = False  # formula text set from outside: no "formula-edited"
        self._search_timeout = SourceId()  # pending debounced "search-changed"
        self.show_lock(False)

    def do_unroot(self):
        self._search_timeout.remove()  # no late "search-changed" from a closed window
        Gtk.Widget.do_unroot(self)

    # ------------------------------------------------------------ showing a cell

    def set_locale(self, loc) -> None:
        self.number_format.set_locale(loc)

    def show_cell(
        self, reference: str, named: bool, text: str | None, dimmed: bool, cell_type: str
    ) -> None:
        """The active cell: reference (a name if `named`), its edit text (None: keep the
        current text, e.g. while the cell is edited), dimmed for a read-only spilled value,
        and the type of its number format."""
        self.name_box.set_text(reference)
        self.names_button.set_icon_name(
            "exqui-range-filled-symbolic" if named else "exqui-range-symbolic"
        )
        if text is not None:
            self.set_formula_text(text)
        if dimmed:
            self.formula_entry.add_css_class("dim-label")
        else:
            self.formula_entry.remove_css_class("dim-label")
        self.number_format.show_type(cell_type)

    def clear(self) -> None:
        """No cell (chart sheets): empty and read-only."""
        self.name_box.set_text("")
        self.set_formula_text("")
        self.formula_entry.set_editable(False)

    def show_lock(self, locked: bool) -> None:
        """Lock icon in the name box; an empty paintable keeps its width."""
        icon = Gtk.EntryIconPosition.SECONDARY
        if locked:
            self.name_box.set_icon_from_icon_name(icon, "exqui-lock-symbolic")
        else:
            self.name_box.set_icon_from_paintable(icon, Gdk.Paintable.new_empty(16, 16))
        self.name_box.set_icon_tooltip_text(icon, _("Locked") if locked else None)

    def set_editable(self, editable: bool) -> None:
        self.formula_entry.set_editable(editable)

    def set_format_sensitive(self, sensitive: bool) -> None:
        self.number_format.set_sensitive(sensitive)

    def set_formula_text(self, text: str) -> None:
        """Show `text` without reporting it as an edit (e.g. typed into the cell editor)."""
        if self.formula_entry.get_text() == text:
            return
        self._quiet = True
        try:
            self.formula_entry.set_text(text)
        finally:
            self._quiet = False

    def formula_text(self) -> str:
        return self.formula_entry.get_text()

    # ---------------------------------------------------------------- search

    def set_search_mode(self, active: bool) -> None:
        """The search bar in place of the formula entry; the cell type menu hides to free
        room on narrow windows."""
        self.formula_stack.set_visible_child_name("search" if active else "formula")
        self.number_format.set_visible(not active)

    def set_replace_visible(self, show: bool) -> None:
        self.replace_row.set_visible(show)

    def set_reference_visible(self, visible: bool) -> None:
        """Narrow windows hide the name box while searching."""
        self.name_group.set_visible(visible)

    def focus_name_box(self) -> None:
        """Focus the cell reference with its text selected, to type a cell, range or name."""
        if self.name_box.grab_focus():
            self.name_box.select_region(0, -1)

    def name_box_has_focus(self) -> bool:
        """Whether the name box (its inner text widget) has the keyboard focus."""
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        return focus is not None and (focus is self.name_box or focus.is_ancestor(self.name_box))

    def search_has_focus(self) -> bool:
        """Whether the search or the replace entry has the keyboard focus."""
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        return focus is not None and (
            focus is self.search_text
            or focus.is_ancestor(self.search_field)
            or focus.is_ancestor(self.replace_entry)
        )

    def focus_search(self) -> None:
        self.search_text.grab_focus()
        self.search_text.select_region(0, -1)

    def focus_replace(self) -> None:
        self.replace_entry.grab_focus()

    def search_query(self) -> str:
        return self.search_text.get_text()

    def set_search_query(self, text: str) -> None:
        """Set the search text and report it at once (no debounce)."""
        self.search_text.set_text(text)
        self._search_changed_now()

    def replace_text(self) -> str:
        return self.replace_entry.get_text()

    def set_search_error(self, error: bool) -> None:
        mark_error(self.search_field, error)

    def set_filter_active(self, active: bool) -> None:
        """Highlight the search filter button while any of its options is on."""
        if active:
            self.filter_button.add_css_class("active-filter")
        else:
            self.filter_button.remove_css_class("active-filter")

    # ------------------------------------------------------------- callbacks

    @Gtk.Template.Callback()
    def on_name_activate(self, entry):
        self.emit("reference-entered", entry.get_text())

    @Gtk.Template.Callback()
    def on_formula_changed(self, entry):
        if not self._quiet:
            self.emit("formula-edited", entry.get_text())

    @Gtk.Template.Callback()
    def on_formula_activate(self, entry):
        self.emit("formula-confirmed", entry.get_text(), True)

    @Gtk.Template.Callback()
    def on_formula_key(self, _ctrl, keyval, _keycode, state):
        """Ctrl+Enter confirms without moving; Escape cancels. Captured before the entry's
        own Return handling."""
        if keyval in _ENTER and state & Gdk.ModifierType.CONTROL_MASK:
            self.emit("formula-confirmed", self.formula_entry.get_text(), False)
            return True
        if keyval == Gdk.KEY_Escape:
            self.emit("edit-cancelled")
            return True
        return False

    @Gtk.Template.Callback()
    def on_cell_type(self, _button, kind: str):
        self.emit("cell-type-chosen", kind)

    def _search_changed_now(self) -> None:
        self._search_timeout.remove()
        self.emit("search-changed")

    @Gtk.Template.Callback()
    def on_search_text_changed(self, _text):
        self._search_timeout.add_timeout(self.SEARCH_DELAY_MS, lambda: self.emit("search-changed"))

    @Gtk.Template.Callback()
    def on_search_text_activate(self, _text):
        if self._search_timeout.added:
            self._search_changed_now()  # search the typed text before going to a match
        self.emit("search-next")

    @Gtk.Template.Callback()
    def on_search_key(self, _ctrl, keyval, _keycode, state):
        """Escape stops searching, Shift+Enter goes to the previous match."""
        if keyval == Gdk.KEY_Escape:
            self.emit("search-stop")
            return True
        if keyval in _ENTER and state & Gdk.ModifierType.SHIFT_MASK:
            self.emit("search-previous")
            return True
        return False

    @Gtk.Template.Callback()
    def on_replace_activate(self, _entry):
        self.emit("replace-activate")
