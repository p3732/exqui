"""Sheet switcher in the window's bottom bar: the tab bar with the hidden
sheets menu and "Add Sheet", or in narrow windows (visible child "narrow",
set by the window's breakpoint) the selected sheet's name and the button
opening the tab overview."""

import logging
from collections.abc import Iterator

from gi.repository import Adw, Gio, GLib, Gtk

from ...core.source import SourceId

_log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/sheet_switcher.ui")
class SheetSwitcher(Gtk.Stack):
    __gtype_name__ = "ExquiSheetSwitcher"

    tab_bar: Adw.TabBar = Gtk.Template.Child()
    hidden_sheets_button: Gtk.MenuButton = Gtk.Template.Child()
    hidden_sheets_menu: Gio.Menu = Gtk.Template.Child()
    hidden_sheets_section: Gio.Menu = Gtk.Template.Child()
    sheet_label: Gtk.Label = Gtk.Template.Child()
    tab_button: Adw.TabButton = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.overview: Adw.TabOverview | None = None
        self._warned = False  # tab_texts: failures are logged once
        self._relabel = SourceId()  # pending relabel_overview (bursts merged)

    def do_unroot(self):
        self._relabel.remove()
        Gtk.Stack.do_unroot(self)

    def setup(self, view: Adw.TabView, overview: Adw.TabOverview) -> None:
        """Show the sheets of `view`; `overview` (around the window content)
        is opened by the tab button and gets the hidden sheets menu."""
        self.overview = overview
        self.tab_bar.set_view(view)
        self.tab_button.set_view(view)
        selected = Gtk.PropertyExpression.new(Adw.TabView, None, "selected-page")
        title = Gtk.PropertyExpression.new(Adw.TabPage, selected, "title")
        title.bind(self.sheet_label, "label", view)
        self._install_tab_texts(view, overview)

    def set_hidden_sheets(self, names: list[str]) -> None:
        """Menu entries showing these sheets (win.show-sheet); the button and
        the overview's menu only while there are any."""
        self.hidden_sheets_section.remove_all()
        for name in names:
            label = name.replace("_", "__")  # no mnemonics from the name
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("win.show-sheet", GLib.Variant.new_string(name))
            self.hidden_sheets_section.append_item(item)
        self.hidden_sheets_button.set_visible(bool(names))
        if self.overview is not None:  # replaces the tab bar in narrow windows
            self.overview.set_secondary_menu(self.hidden_sheets_menu if names else None)

    # ------------------------------------------------------------------
    # HACK: sheet wording in Adw.TabOverview and Adw.TabButton.
    #
    # libadwaita has no API for their own texts, which speak of tabs
    # ("2 Tabs", "New Tab", "Search tabs", "Close Tab", "View Open Tabs", …)
    # where Exqui shows sheets. The methods below find the internal widgets
    # by type and style class – as laid out by libadwaita 1.10 – and replace
    # their texts.
    #
    # Internal widgets can change with any libadwaita release. Every
    # replacement is therefore optional: a widget that is not found keeps
    # libadwaita's text, and no exception leaves these methods (failures are
    # logged once). The UI smoke test (window.narrow_window) checks the
    # texts, so a libadwaita update that breaks this shows up there and not
    # as a crash.
    # ------------------------------------------------------------------

    def _install_tab_texts(self, view: Adw.TabView, overview: Adw.TabOverview) -> None:
        """Replace the texts now and whenever the overview may have rebuilt
        them (sheet count changes, opening the overview)."""
        try:

            def later(*_args):
                self._relabel.ensure_idle(self.relabel_overview)

            view.connect("notify::n-pages", later)
            overview.connect("notify::open", later)
        except Exception:
            self._warn_once("watching Adw.TabOverview failed", exc_info=True)
        self.relabel_overview()
        self.relabel_tab_button()

    def relabel_tab_button(self) -> bool:
        """Tooltip of the tab button's inner button ("View Open Tabs", shown
        instead of the TabButton's own); True if found."""
        try:
            inner = self.tab_button.get_first_child()
            if isinstance(inner, Gtk.Button):
                inner.set_tooltip_text(_("Show Sheets"))
                return True
            self._warn_once("Adw.TabButton internals not found, tab wording kept")
        except Exception:
            self._warn_once("relabelling Adw.TabButton failed", exc_info=True)
        return False

    def relabel_overview(self) -> bool:
        """Replace the overview's texts; True if every expected widget was found."""
        try:
            return self._relabel_overview()
        except Exception:  # internals changed: keep libadwaita's texts
            self._warn_once("relabelling Adw.TabOverview failed", exc_info=True)
            return False

    def _warn_once(self, message: str, **kwargs) -> None:
        if not self._warned:
            self._warned = True
            _log.warning(message, **kwargs)

    def overview_internals(self) -> Iterator[Gtk.Widget]:
        """The overview's own widgets, not those of its child (the window content)."""
        overview = self.overview
        content = overview.get_child()
        top = overview.get_first_child()
        while top is not None:
            if content is None or not (top is content or content.is_ancestor(top)):
                yield from _descendants(top)
            top = top.get_next_sibling()

    def _relabel_overview(self) -> bool:
        found = set()
        for widget in self.overview_internals():
            if isinstance(widget, Adw.WindowTitle) and widget.has_css_class("numeric"):
                self._follow_title(widget)
                found.add("title")
            elif isinstance(widget, Gtk.Button) and widget.has_css_class("new-tab-button"):
                content = widget.get_child()
                if isinstance(content, Adw.ButtonContent):
                    content.set_label(_("New _Sheet"))
                    found.add("new")
            elif isinstance(widget, Gtk.Button) and widget.has_css_class("tab-close-button"):
                widget.set_tooltip_text(_("Delete Sheet"))
            elif (
                isinstance(widget, Gtk.ToggleButton)
                and widget.get_icon_name() == "edit-find-symbolic"
            ):
                widget.set_tooltip_text(_("Search Sheets"))
                found.add("search")
            elif isinstance(widget, Gtk.SearchEntry):
                widget.set_placeholder_text(_("Search sheets"))
                found.add("entry")
            elif isinstance(widget, Adw.StatusPage):
                if widget.get_icon_name() == "view-grid-symbolic":
                    widget.set_title(_("No Sheets"))
                    found.add("empty")
                elif widget.get_icon_name() == "edit-find-symbolic":
                    widget.set_title(_("No Sheets Found"))
                    found.add("not-found")
        missing = {"title", "new", "search", "entry", "empty", "not-found"} - found
        if missing:
            self._warn_once(
                f"Adw.TabOverview internals not found, tab wording kept: {sorted(missing)}"
            )
        return not missing

    def _sheets_title(self) -> str:
        n = self.overview.get_view().get_n_pages()
        return ngettext("{count} Sheet", "{count} Sheets", n).format(count=n)

    def _follow_title(self, title: Adw.WindowTitle) -> None:
        """Set the sheet count, and again after libadwaita sets its own."""
        if not getattr(title, "_exqui_follows", False):
            title._exqui_follows = True

            def on_title(widget, _pspec):
                wanted = self._sheets_title()
                if widget.get_title() != wanted:
                    widget.set_title(wanted)

            title.connect("notify::title", on_title)
        title.set_title(self._sheets_title())


def _descendants(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _descendants(child)
        child = child.get_next_sibling()
