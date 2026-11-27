# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Bottom-bar sheet switcher: tab bar with hidden sheets menu and "Add Sheet", or in narrow
windows (visible child "narrow") the selected sheet's name and the tab overview button."""

import logging
from collections.abc import Iterator

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ...core.util.mainloop import SourceId
from ..util.lifetime import connect_weak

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

    view = GObject.Property(type=Adw.TabView)  # the sheets shown

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._warned = False  # tab_texts: failures are logged once
        self._relabel = SourceId()  # pending relabel_overview (bursts merged)

    def do_unroot(self):
        self._relabel.remove()
        Gtk.Stack.do_unroot(self)

    @property
    def overview(self) -> Adw.TabOverview | None:
        """Looked up, not kept: a reference to this ancestor keeps a closed window alive."""
        return self.get_ancestor(Adw.TabOverview)

    def setup(self, view: Adw.TabView, overview: Adw.TabOverview) -> None:
        """Show `view`'s sheets; `overview` gets the hidden sheets menu."""
        assert overview is self.overview
        self.view = view  # bound to the tab bar, tab button and sheet name
        self._install_tab_texts(view, overview)

    def set_hidden_sheets(self, names: list[str]) -> None:
        """Menu entries showing these sheets; button and overview menu only if any."""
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
    # libadwaita has no API for their texts, which speak of tabs ("2 Tabs",
    # "New Tab", "Search tabs", "Close Tab", "View Open Tabs", …). Below,
    # internal widgets are found by type and style class (libadwaita 1.10
    # layout) and relabeled. Internals can change with any release, so every
    # replacement is optional: unfound widgets keep libadwaita's text, no
    # exception escapes (failures logged once). The UI smoke test
    # (window.narrow_window) checks the texts, so breakage shows up there.
    # ------------------------------------------------------------------

    def _install_tab_texts(self, view: Adw.TabView, overview: Adw.TabOverview) -> None:
        """Relabel now and whenever the overview may rebuild (sheet count change, opening)."""
        try:
            connect_weak(view, "notify::n-pages", self._relabel_later)
            connect_weak(overview, "notify::open", self._relabel_later)
        except Exception:
            self._warn_once("watching Adw.TabOverview failed", exc_info=True)
        self.relabel_overview()
        self.relabel_tab_button()

    def _relabel_later(self, *_args) -> None:
        self._relabel.ensure_idle(self.relabel_overview)

    def relabel_tab_button(self) -> bool:
        """Tooltip of the inner button ("View Open Tabs", shown instead of the TabButton's);
        True if found."""
        try:
            inner = self.tab_button.get_first_child()
            if isinstance(inner, Gtk.Button):
                inner.set_tooltip_text(_("Show Sheets"))
                return True
            self._warn_once("Adw.TabButton internals not found, tab wording kept")
        except Exception:
            self._warn_once("relabeling Adw.TabButton failed", exc_info=True)
        return False

    def relabel_overview(self) -> bool:
        """True if every expected widget was found."""
        try:
            return self._relabel_overview()
        except Exception:  # internals changed: keep libadwaita's texts
            self._warn_once("relabeling Adw.TabOverview failed", exc_info=True)
            return False

    def _warn_once(self, message: str, **kwargs) -> None:
        if not self._warned:
            self._warned = True
            _log.warning(message, **kwargs)

    def overview_internals(self) -> Iterator[Gtk.Widget]:
        """The overview's own widgets, not its child's (the window content)."""
        overview = self.overview
        if overview is None:  # no longer in the window
            return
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
        overview = self.overview
        n = overview.get_view().get_n_pages() if overview is not None else 0
        return ngettext("{count} Sheet", "{count} Sheets", n).format(count=n)

    def _follow_title(self, title: Adw.WindowTitle) -> None:
        """Set the sheet count, and again after libadwaita sets its own."""
        if not getattr(title, "_exqui_follows", False):
            title._exqui_follows = True
            connect_weak(title, "notify::title", self._on_title)
        title.set_title(self._sheets_title())

    def _on_title(self, title: Adw.WindowTitle, _pspec) -> None:
        wanted = self._sheets_title()
        if title.get_title() != wanted:
            title.set_title(wanted)


def _descendants(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _descendants(child)
        child = child.get_next_sibling()
