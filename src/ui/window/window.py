# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Main window: sheet tabs, actions, formula bar, name box.

Template callbacks must live here (GObject ignores mixin ones) and delegate to the mixins.
"""

import os

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ...core.base.address import Axis, Range
from ...core.editing import book_ops, sheet_ops
from ...core.editing.commands import (
    AddSheet,
    HideSheet,
    OperationError,
    RenameSheet,
    SetName,
    SetWorkbookProtection,
    UndoStack,
)
from ...core.editing.document import ChangeSet, Document
from ...core.editing.pivot_refresh import PivotRefresher
from ...core.editing.selection import SelectionMode
from ...core.features import external, linking, protection_checks
from ...core.fileio import csv_io, gfile, xlsx_io
from ...core.formula import to_formula
from ...core.model import names, tables
from ...core.model.drawing import Image
from ...core.model.names import is_valid_name, target_for_range
from ...core.model.operations import Operation, SheetOperation
from ...core.model.protection import WorkbookProtection
from ...core.model.sheet import Sheet
from ...core.model.workbook import Workbook
from ...core.text.localization import system_locale
from ...core.text.userinput import edit_text
from ...core.util.image_type import image_type
from ...core.util.mainloop import SourceId
from ..controls.chart_sidebar import ChartSidebar
from ..controls.conditional_sidebar import ConditionalSidebar
from ..controls.formula_bar import FormulaBar  # noqa: F401  (used in window.blp)
from ..controls.names_sidebar import NamesSidebar
from ..controls.pivot_sidebar import PivotSidebar
from ..controls.scenario_sidebar import ScenarioSidebar
from ..controls.selection_indicator import SelectionIndicator  # noqa: F401  (used in window.blp)
from ..controls.sheet_switcher import SheetSwitcher  # noqa: F401  (used in window.blp)
from ..controls.sidebar import Sidebar
from ..dialog.alt_text_dialog import AltTextDialog
from ..dialog.crop_dialog import CropDialog
from ..dialog.dialogs import RenameDialog
from ..dialog.link_dialog import LinkDialog
from ..dialog.name_dialog import NameDialog
from ..dialog.note_dialog import NoteDialog
from ..dialog.picture_border_dialog import PictureBorderDialog
from ..dialog.protect_dialog import ProtectDialog, unprotect
from ..dialog.sort_dialog import SortDialog
from ..dialog.table_dialog import TableDialog, TableOptionsDialog
from ..dialog.validation_alert import ValidationAlert
from ..dialog.validation_dialog import ValidationDialog
from ..grid.drawings import CHART_HEIGHT, CHART_WIDTH
from ..grid.modes import ProtectedCells
from ..grid.view import GridView
from ..pages.chart_sheet import ChartSheetView
from ..pages.sheet_view import SheetView
from ..paint import images
from ..toolbar.section_menu_entry import SectionMenuEntry  # noqa: F401  (used in window.blp)
from ..toolbar.text_section import TEXT_STYLES
from ..toolbar.toolbar import Toolbar
from ..util.feedback import present_alert
from ..util.lifetime import connect_weak, dispose_later, weak_callback
from .file_watch import FileWatchMixin
from .files import FilesMixin
from .format import FormatMixin
from .search import SearchMixin
from .sidebar import PAGES as SIDEBAR_PAGES
from .sidebar import SidebarMixin
from .workbook_links import LinksMixin

APP_ID = "io.github.p3732.exqui"
_settings: list = []


def app_settings() -> Gio.Settings | None:
    """App GSettings, or None if the schema is not installed."""
    if not _settings:
        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup(APP_ID, True) if source is not None else None
        _settings.append(Gio.Settings.new_full(schema, None, None) if schema is not None else None)
    return _settings[0]


def _setting_action(key: str, default: bool) -> Gio.Action:
    """State per window if the schema is outdated or missing, as in the build tree."""
    settings = app_settings()
    if settings is not None and settings.props.settings_schema.has_key(key):
        return settings.create_action(key)
    return Gio.SimpleAction.new_stateful(key, None, GLib.Variant.new_boolean(default))


def _lines_operation(grid, insert: bool) -> tuple[Operation, ProtectedCells | None] | None:
    """GUARDED spec for inserting/deleting selected whole rows/columns, else None."""
    mode = grid.selection.mode
    if mode == SelectionMode.ROWS:
        return (
            (Operation.INSERT_ROWS, None)
            if insert
            else (Operation.DELETE_ROWS, ProtectedCells.ROWS)
        )
    if mode == SelectionMode.COLS:
        return (
            (Operation.INSERT_COLUMNS, None)
            if insert
            else (Operation.DELETE_COLUMNS, ProtectedCells.COLS)
        )
    return None


# action -> (protection operation, ProtectedCells) or fn(grid) returning that.
# Forbidden actions are disabled and rechecked on run.
GUARDED = {
    "cut": (Operation.EDIT, ProtectedCells.SELECTION),
    "paste": (Operation.EDIT, ProtectedCells.ACTIVE),
    "clear": (Operation.EDIT, ProtectedCells.SELECTION),
    "increase-value": (Operation.EDIT, ProtectedCells.SELECTION),
    "decrease-value": (Operation.EDIT, ProtectedCells.SELECTION),
    "fill-down": (Operation.EDIT, ProtectedCells.SELECTION),
    "fill-right": (Operation.EDIT, ProtectedCells.SELECTION),
    **{
        name: (Operation.FORMAT, ProtectedCells.SELECTION)
        for name in (
            "bold",
            "italic",
            "underline",
            "strikethrough",
            "wrap",
            "align",
            "valign",
            "borders",
            "repeat-border",
            "cell-type",
            "clear-style",
            "more-decimals",
            "fewer-decimals",
        )
    },
    "insert-rows-above": (Operation.INSERT_ROWS, None),
    "insert-rows-below": (Operation.INSERT_ROWS, None),
    "insert-cols-left": (Operation.INSERT_COLUMNS, None),
    "insert-cols-right": (Operation.INSERT_COLUMNS, None),
    "delete-rows": (Operation.DELETE_ROWS, ProtectedCells.ROWS),
    "delete-cols": (Operation.DELETE_COLUMNS, ProtectedCells.COLS),
    # act on selected whole rows/columns only
    "insert-cells": lambda grid: _lines_operation(grid, insert=True),
    "delete-cells": lambda grid: _lines_operation(grid, insert=False),
    "merge": (Operation.MERGE, ProtectedCells.SELECTION),
    "toggle-merge": (Operation.MERGE, ProtectedCells.SELECTION),
    "hide-rows": (Operation.FORMAT_ROWS, None),
    "show-rows": (Operation.FORMAT_ROWS, None),
    "hide-cols": (Operation.FORMAT_COLUMNS, None),
    "show-cols": (Operation.FORMAT_COLUMNS, None),
    "conditional": (Operation.CONDITIONAL, ProtectedCells.SELECTION),
    "validation": (Operation.VALIDATION, ProtectedCells.SELECTION),
    "edit-note": (Operation.NOTE, None),
    "toggle-note-visible": (Operation.NOTE, None),
    **{
        name: (Operation.DRAWING, None)
        for name in (
            "insert-image",
            "delete-drawing",
            "drawing-front",
            "drawing-back",
            "drawing-reset-size",
            "drawing-alt-text",
            "drawing-crop",
            "drawing-crop-mode",
            "drawing-rotate",
            "drawing-flip",
            "drawing-border",
            "drawing-link",
            "drawing-remove-link",
            "insert-chart",
            "edit-chart",
            "chart-to-sheet",
        )
    },
    "delete-notes": (Operation.NOTE, None),
    "edit-link": (Operation.LINK, ProtectedCells.ACTIVE),
    "remove-links": (Operation.LINK, ProtectedCells.SELECTION),
    "create-table": (Operation.TABLE, ProtectedCells.SELECTION),
    "table-options": (Operation.TABLE, ProtectedCells.SELECTION),
    "filter": (Operation.FILTER_BUTTONS, ProtectedCells.SELECTION),
    "toggle-filter": (Operation.FILTER_BUTTONS, ProtectedCells.SELECTION),
    "sort-ascending": (Operation.SORT, ProtectedCells.SORT),
    "sort-descending": (Operation.SORT, ProtectedCells.SORT),
    "sort-dialog": (Operation.SORT, ProtectedCells.SORT),
    "clear-filters": (Operation.FILTER, None),
    "reapply-filters": (Operation.FILTER, None),
    "lock-cells": (Operation.CELL_PROTECTION, None),
    "unlock-cells": (Operation.CELL_PROTECTION, None),
    "add-sheet": (SheetOperation.ADD, None),
    "rename-sheet": (SheetOperation.RENAME, None),
    "delete-sheet": (SheetOperation.DELETE, None),
    "hide-sheet": (SheetOperation.HIDE, None),
    "show-sheet": (SheetOperation.HIDE, None),
    "unhide-sheet": (SheetOperation.HIDE, None),
}

DECIMAL_STEPS = {"more-decimals": 1, "fewer-decimals": -1}

# need a single range: refused while several are selected
SINGLE_RANGE = frozenset(
    (
        "cut",
        "copy",
        "paste",
        "fill-down",
        "fill-right",
        "insert-rows-above",
        "insert-rows-below",
        "insert-cols-left",
        "insert-cols-right",
        "delete-rows",
        "delete-cols",
        "insert-cells",
        "delete-cells",
        "merge",
        "toggle-merge",
        "validation",
        "add-name",
        "create-table",
        "table-options",
        "sort-ascending",
        "sort-descending",
        "sort-dialog",
        "filter",
        "toggle-filter",
        "insert-chart",
    )
)


ZOOM_LEVELS = (50, 75, 90, 100, 125, 150, 200)  # percent
TOGGLED_STYLES = (*TEXT_STYLES, "wrap")  # stateful window actions of the same names


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/window.ui")
class ExquiWindow(
    SearchMixin,
    SidebarMixin,
    FilesMixin,
    FileWatchMixin,
    FormatMixin,
    LinksMixin,
    Adw.ApplicationWindow,
):
    __gtype_name__ = "ExquiWindow"

    toast_overlay = Gtk.Template.Child()
    save_button = Gtk.Template.Child()
    window_title = Gtk.Template.Child()
    save_content = Gtk.Template.Child()
    print_button = Gtk.Template.Child()
    toolbar: Toolbar = Gtk.Template.Child()
    pdf_filter = Gtk.Template.Child()
    pdf_dialog = Gtk.Template.Child()
    xlsx_filter = Gtk.Template.Child()
    xlsx_dialog = Gtk.Template.Child()
    ods_filter = Gtk.Template.Child()
    ods_dialog = Gtk.Template.Child()
    toolbar_view: Adw.ToolbarView = Gtk.Template.Child()
    sidebar_split: Adw.OverlaySplitView = Gtk.Template.Child()
    sidebar: Sidebar = Gtk.Template.Child()
    names_sidebar: NamesSidebar = Gtk.Template.Child()
    chart_sidebar: ChartSidebar = Gtk.Template.Child()
    conditional_sidebar: ConditionalSidebar = Gtk.Template.Child()
    pivot_sidebar: PivotSidebar = Gtk.Template.Child()
    scenario_sidebar: ScenarioSidebar = Gtk.Template.Child()
    tab_view = Gtk.Template.Child()
    selection_slot: Gtk.Box = Gtk.Template.Child()
    selection_button: Gtk.MenuButton = Gtk.Template.Child()
    selection_menu: Gtk.PopoverMenu = Gtk.Template.Child()
    selection_indicator = Gtk.Template.Child()
    name_box_slot: Adw.Bin = Gtk.Template.Child()
    file_changed_banner = Gtk.Template.Child()
    links_changed_banner = Gtk.Template.Child()
    formula_bar = Gtk.Template.Child()
    main_menu_button: Gtk.MenuButton = Gtk.Template.Child()
    section_entries: Gtk.ListBox = Gtk.Template.Child()
    tab_overview = Gtk.Template.Child()
    sheet_switcher = Gtk.Template.Child()
    zoom_button = Gtk.Template.Child()
    exqui_filter = Gtk.Template.Child()
    csv_filter = Gtk.Template.Child()
    supported_filter = Gtk.Template.Child()
    open_dialog = Gtk.Template.Child()
    image_dialog = Gtk.Template.Child()
    save_dialog = Gtk.Template.Child()
    export_dialog = Gtk.Template.Child()

    def __init__(self, **kwargs):
        self._last_focus_ref = None
        super().__init__(**kwargs)
        # shown grid's signals only (target follows the selected tab); the groups hold
        # handlers in C, invisible to the GC, so they must not keep the window alive
        # (ui/util/lifetime.py)
        self._grid_signals = GObject.SignalGroup.new(GridView)
        for signal, handler in (
            ("selection-changed", self._on_grid_selection),
            ("edit-changed", self._on_grid_edit),
            ("message", self._on_grid_message),
            ("validation-failed", self._on_validation_failed),
            ("drawing-selected", self._on_drawing_selected),
            ("link-activated", self._on_grid_link),
            ("zoom-step", self._on_grid_zoom),
        ):
            self._grid_signals.connect_closure(signal, weak_callback(handler), False)
        # signals of the shown document and its undo history
        self._document_signals = GObject.SignalGroup.new(Document)
        self._document_signals.connect_closure(
            "changed", weak_callback(self._on_document_changed), False
        )
        self._document_signals.connect_closure(
            "applied", weak_callback(self._on_document_applied), False
        )
        self._document_signals.connect_closure(
            "preview-dropped", weak_callback(self._on_preview_dropped), False
        )
        self._history_signals = GObject.SignalGroup.new(UndoStack)
        self._history_signals.connect_closure(
            "changed", weak_callback(self._on_history_changed), False
        )
        self._history_bindings = GObject.BindingGroup.new()
        self.document: Document | None = None
        self.workbook: Workbook | None = None  # the document's
        self._pivot_refresher = PivotRefresher(self._pivot_problems)
        self.file: Gio.File | None = None  # where the workbook is saved
        self._etag: str | None = None  # of `file` as last read or written
        self.origin: Gio.File | None = None  # untitled copy imported from
        self._origin_etag: str | None = None
        self._watched_file: Gio.File | None = None
        self._file_monitor: Gio.FileMonitor | None = None
        self._pending_check = SourceId()
        self.title_hint: str | None = None
        # set while `file` is a CSV file (saved back to it)
        self.csv_format: csv_io.CsvFormat | None = None
        self.csv_sheet = None
        self._csv_accepted: tuple = ()  # CSV losses accepted for this file
        self._loading = 0  # xlsx files loading in the background
        self._exporting = 0  # PDFs being copied to other computers
        self._pages: dict[Sheet, Adw.TabPage] = {}
        self._peeked: Sheet | None = None  # hidden sheet, shown until another is selected
        self._grids: dict[Sheet, GridView] = {}
        self._chart_views: dict[Sheet, ChartSheetView] = {}
        self._syncing = False
        self._updating_ui = False
        self._menu_page: Adw.TabPage | None = None
        self._close_confirmed = False
        self._closed = False  # released by _release(); background results go elsewhere
        self._last_toast: Adw.Toast | None = None
        self._undo_toast_state: int | None = None  # of the history, None: nothing to undo
        self._toast_change: int | None = None  # state after the change the toast is about
        self._new_change: int | None = None  # state, until the main loop goes on
        self._new_change_over = SourceId()
        self._last_border = "all"  # last-used border preset
        self.locale = system_locale()
        self._sidebar_page = "names"
        self._page_open = self._chart_open = False
        self._last_chart = self._shown_chart = None
        self._narrow = False
        self._zoom = 100  # percent, all sheets
        self._search_matches: list = []
        self._search_status = ""
        self._spilled_formula = False  # formula bar shows a spilled-from formula
        self._link_base: str | None = None  # folder relative links start from
        self._link_access: dict[str, str] = {}  # linked files picked this session
        self._link_servers: set[str] = set()
        self._link_monitors: dict[str, tuple[str, Gio.FileMonitor]] = {}
        self._link_etags: dict[str, str | None] = {}
        self._changed_links: set[str] = set()
        self._pending_link_check = SourceId()
        self._jumping_to_match = False
        self.toolbar.numbers.cell_type.set_locale(self.locale)

        self._setup_actions()
        self.sheet_switcher.setup(self.tab_view, self.tab_overview)
        self.selection_button.set_create_popup_func(weak_callback(self._on_selection_menu))
        for name in ("undo", "redo"):
            self._history_bindings.bind(
                f"can-{name}",
                self.lookup_action(name),
                "enabled",
                GObject.BindingFlags.SYNC_CREATE,
            )
        open_filters = [self.supported_filter, self.exqui_filter, self.csv_filter, self.ods_filter]
        if xlsx_io.can_import():
            open_filters.append(self.xlsx_filter)
        self.open_dialog.set_filters(self._filters(*open_filters))
        self.xlsx_dialog.set_filters(self._filters(self.xlsx_filter))
        self.ods_dialog.set_filters(self._filters(self.ods_filter))
        save_filters = [self.exqui_filter, self.ods_filter, self.csv_filter]
        if xlsx_io.can_export():
            save_filters.insert(0, self.xlsx_filter)
            self.save_dialog.set_default_filter(self.xlsx_filter)
        self.save_dialog.set_filters(self._filters(*save_filters))
        self.export_dialog.set_filters(self._filters(self.csv_filter))
        self.pdf_dialog.set_filters(self._filters(self.pdf_filter))
        self._print_settings: Gtk.PrintSettings | None = None
        self._page_setup: Gtk.PageSetup | None = None

        self.set_document(Document(), None)

    # ---------------------------------------------------------- actions

    def _setup_actions(self):
        def add(name, callback, param=None, state=None):
            if name in GUARDED:
                callback = self._guarded(name, callback)
            if name in SINGLE_RANGE:
                callback = self._single_range(callback)
            if state is not None:
                action = Gio.SimpleAction.new_stateful(name, param, state)
            else:
                action = Gio.SimpleAction.new(name, param)
            action.connect("activate", callback)
            self.add_action(action)
            return action

        def on_grid(fn):
            """Callback running fn(grid) if a grid is shown."""

            def callback(*_args):
                grid = self.grid()
                if grid is not None:
                    fn(grid)

            return callback

        def open_dialog(cls):
            """Callback finishing the edit, then opening cls."""
            return lambda *_: self._finish_edit() and self.grid() and cls(self).present(self)

        add("undo", lambda *_: self._undo())
        add("redo", lambda *_: self._redo())
        add("cut", on_grid(lambda g: g.copy(cut=True)))
        add("copy", on_grid(lambda g: g.copy()))
        add("paste", on_grid(lambda g: g.paste()))
        add("clear", on_grid(lambda g: g.clear_contents()))
        add("increase-value", on_grid(lambda g: g.step_values(1)))
        add("decrease-value", on_grid(lambda g: g.step_values(-1)))
        add("select-all", on_grid(lambda g: g.select_all()))
        add("select-rows", on_grid(lambda g: g.select_lines(Axis.ROW)))
        add("select-cols", on_grid(lambda g: g.select_lines(Axis.COL)))
        add("select-region", on_grid(lambda g: g.select_region()))
        add(
            "cell-type",
            lambda _a, p: self._on_cell_type(p.get_string()),
            GLib.VariantType.new("s"),
        )
        add("fill-down", on_grid(lambda g: g.fill_direction("down")))
        add("fill-right", on_grid(lambda g: g.fill_direction("right")))
        for attr in TOGGLED_STYLES:
            add(
                attr,
                on_grid(lambda g, attr=attr: g.toggle_style(attr)),
                state=GLib.Variant.new_boolean(False),
            )
        add(
            "align",
            self._on_align,
            GLib.VariantType.new("s"),
            GLib.Variant.new_string("general"),
        )
        add(
            "insert-rows-above",
            on_grid(lambda g: g.insert_lines(Axis.ROW, after=False)),
        )
        add("insert-rows-below", on_grid(lambda g: g.insert_lines(Axis.ROW, after=True)))
        add("insert-cols-left", on_grid(lambda g: g.insert_lines(Axis.COL, after=False)))
        add("insert-cols-right", on_grid(lambda g: g.insert_lines(Axis.COL, after=True)))
        add("delete-rows", on_grid(lambda g: g.delete_lines(Axis.ROW)))
        add("delete-cols", on_grid(lambda g: g.delete_lines(Axis.COL)))
        add("insert-cells", lambda *_: self._insert_or_delete_lines(insert=True))
        add("delete-cells", lambda *_: self._insert_or_delete_lines(insert=False))
        add("add-sheet", lambda *_: self.add_sheet())
        add("rename-sheet", lambda *_: self._rename_sheet_dialog())
        add("delete-sheet", lambda *_: self._delete_sheet(self._menu_sheet()))
        add("hide-sheet", lambda *_: self._hide_sheet())
        add("unhide-sheet", lambda *_: self._unhide_sheet())
        add(
            "show-sheet",
            lambda _a, p: self._show_sheet(p.get_string()),
            GLib.VariantType.new("s"),
        )
        add(
            "chart-to-worksheet",
            lambda _a, p: self._chart_to_worksheet(p.get_string()),
            GLib.VariantType.new("s"),
        )
        add("open", lambda *_: self._open_dialog())
        add("save", lambda *_: self.save())
        add("save-as", lambda *_: self.save_as())
        add("export-csv", lambda *_: self._export_csv_dialog())
        add("export-pdf", lambda *_: self._export_pdf_dialog())
        add("export-xlsx", lambda *_: self._export_xlsx_dialog()).set_enabled(xlsx_io.can_export())
        add("export-ods", lambda *_: self._export_ods_dialog())
        add("print", lambda *_: self.print_sheet())
        # enabled while the header bar hides the print button
        add("print-from-menu", lambda *_: self.print_sheet()).set_enabled(False)
        add("clear-style", on_grid(lambda g: g.clear_style()))
        for name, delta in DECIMAL_STEPS.items():
            add(name, lambda *_, delta=delta: self._change_decimals(delta))
        add(
            "freeze",
            on_grid(lambda g: g.toggle_freeze()),
            state=GLib.Variant.new_boolean(False),
        )
        add(
            "merge",
            lambda *_: self._toggle_merge(),
            state=GLib.Variant.new_boolean(False),
        )
        # stateless variants (menu labels follow the state)
        add("toggle-merge", lambda *_: self._toggle_merge())
        add("toggle-filter", lambda *_: self._toggle_filter())
        add("unavailable", lambda *_: None).set_enabled(False)  # insensitive menu entries
        for name, axis, hide in (
            ("hide-rows", Axis.ROW, True),
            ("show-rows", Axis.ROW, False),
            ("hide-cols", Axis.COL, True),
            ("show-cols", Axis.COL, False),
        ):
            add(name, lambda *_, axis=axis, hide=hide: self._hide_lines(axis, hide))
        add(
            "borders",
            lambda _a, p: self._apply_borders(p.get_string()),
            GLib.VariantType.new("s"),
        )
        add("repeat-border", lambda *_: self._apply_borders(self._last_border))
        add(
            "border-line",
            lambda _a, p: self._set_border_line(p),
            GLib.VariantType.new("s"),
            GLib.Variant.new_string("thin"),
        )
        add("sidebar", lambda *_: self._toggle_sidebar(), state=GLib.Variant.new_boolean(False))
        add(
            "sidebar-page",
            lambda _a, p: self._switch_page(p.get_string()),
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(""),
        )
        for name in SIDEBAR_PAGES:
            add(
                name,
                lambda *_, name=name: self._toggle_page(name),
                state=GLib.Variant.new_boolean(False),
            )
        add("add-name", open_dialog(NameDialog))
        add("validation", open_dialog(ValidationDialog))
        add("choose-from-list", on_grid(lambda g: g.show_list()))
        add("edit-note", open_dialog(NoteDialog))
        add("delete-notes", on_grid(lambda g: g.delete_notes()))
        add("edit-link", open_dialog(LinkDialog))
        add("open-link", lambda *_: self._open_active_link())
        add("create-table", lambda *_: self._create_table())
        add(
            "filter",
            lambda *_: self._toggle_filter(),
            state=GLib.Variant.new_boolean(False),
        )
        add("sort-ascending", lambda *_: self._sort(False))
        add("sort-descending", lambda *_: self._sort(True))
        add("sort-dialog", open_dialog(SortDialog))
        add(
            "clear-filters",
            on_grid(lambda g: g.execute_command(sheet_ops.clear_filters(g.sheet))),
        )
        add(
            "reapply-filters",
            on_grid(lambda g: g.execute_command(sheet_ops.reapply_filters(g.sheet))),
        )
        add("table-options", lambda *_: self._table_options())
        add("remove-links", on_grid(lambda g: g.remove_links()))
        add(
            "search",
            lambda a, _p: self.set_search(not a.get_state().get_boolean()),
            state=GLib.Variant.new_boolean(False),
        )
        add("find", lambda *_: self.set_search(True))
        add("find-replace", lambda *_: self.set_search(True, replace=True))
        add("find-next", lambda *_: self.find_step(backwards=False))
        add("go-to-cell", lambda *_: self._go_to_cell())
        add("next-pane", lambda *_: self._cycle_pane(1))
        add("previous-pane", lambda *_: self._cycle_pane(-1))
        add("find-previous", lambda *_: self.find_step(backwards=True))
        add("replace-one", lambda *_: self.replace_one())
        add("replace-all", lambda *_: self.replace_all())
        for name in (
            "search-match-case",
            "search-whole-word",
            "search-whole-cell",
            "search-in-values",
            "search-current-sheet",
        ):
            add(name, self._on_search_option, state=GLib.Variant.new_boolean(False))
        add(
            "search-replace",
            lambda a, _p: self._show_replace(not a.get_state().get_boolean()),
            state=GLib.Variant.new_boolean(False),
        )
        add(
            "valign",
            self._on_valign,
            GLib.VariantType.new("s"),
            GLib.Variant.new_string("center"),
        )
        add("close", lambda *_: self.close())
        # pictures
        add("insert-image", lambda *_: self._insert_image_dialog())
        add("delete-drawing", on_grid(lambda g: g.delete_drawing()))
        add("drawing-front", on_grid(lambda g: g.reorder_drawing(to_front=True)))
        add("drawing-back", on_grid(lambda g: g.reorder_drawing(to_front=False)))
        add("drawing-reset-size", on_grid(lambda g: g.reset_drawing_size()))
        add("drawing-alt-text", lambda *_: self._drawing_alt_text())
        add("drawing-crop", lambda *_: self._drawing_crop())
        add("drawing-crop-mode", on_grid(lambda g: g.start_cropping()))
        add(
            "drawing-rotate",
            lambda _a, p: (
                self.grid() and self.grid().rotate_drawing(-90 if p.get_string() == "left" else 90)
            ),
            GLib.VariantType.new("s"),
        )
        add(
            "drawing-flip",
            lambda _a, p: self.grid() and self.grid().flip_drawing(p.get_string() == "h"),
            GLib.VariantType.new("s"),
        )
        add("drawing-border", lambda *_: self._drawing_border())
        add("drawing-link", lambda *_: self._drawing_link())
        add("drawing-open-link", lambda *_: self._open_drawing_link())
        add("drawing-remove-link", on_grid(lambda g: g.set_drawing_link(None)))
        add("insert-chart", lambda *_: self._insert_chart())
        add("edit-chart", lambda *_: self._edit_chart())
        add("chart-to-sheet", lambda *_: self._chart_to_sheet())
        add(
            "toggle-note-visible",
            on_grid(
                lambda g: g.execute_command(
                    sheet_ops.toggle_note_visible(g.sheet, *g.selection.active)
                )
            ),
        )
        add(
            "zoom",
            lambda _a, value: self._set_zoom(int(value.get_string())),
            GLib.VariantType.new("s"),
            GLib.Variant.new_string("100"),
        )
        add(
            "circle-invalid",
            lambda a, _p: self._circle_invalid(not a.get_state().get_boolean()),
            state=GLib.Variant.new_boolean(False),
        )
        add(
            "protect-sheet",
            lambda *_: self._sheet_protection_dialog(),
            state=GLib.Variant.new_boolean(False),
        )
        add("lock-cells", lambda *_: self._set_lock(True))
        add("unlock-cells", lambda *_: self._set_lock(False))
        # stateless variant
        add("sheet-protection", lambda *_: self._sheet_protection_dialog())
        add(
            "protect-workbook",
            lambda *_: self._toggle_workbook_protection(),
            state=GLib.Variant.new_boolean(False),
        )
        add("update-links", lambda *_: self.update_links())
        add("reload", lambda *_: self.reload())
        action = _setting_action("show-active-note", default=True)
        action.connect("notify::state", lambda *_: self._on_show_note_changed())
        self.add_action(action)
        self._setup_toolbar_groups()

    # ------------------------------------------------------- protection

    def _guarded(self, name: str, callback):
        def run(action, param):
            message = self._blocked_reason(name)
            if message is not None:
                self.toast(message)
                return
            callback(action, param)

        return run

    def _single_range(self, callback):
        def run(action, param):
            grid = self.grid()
            if grid is not None and grid.selection.is_multiple:
                self.toast(_("This command cannot be used on multiple selections"))
                return
            callback(action, param)

        return run

    def _blocked_reason(self, name: str) -> str | None:
        spec = GUARDED[name]
        if not callable(spec) and isinstance(spec[0], SheetOperation):
            return protection_checks.structure_blocked(self.workbook, spec[0])
        grid = self.grid()
        if grid is None or grid.sheet.protection is None:
            return None
        if callable(spec):
            spec = spec(grid)
            if spec is None:
                return None
        operation, cells = spec
        refusal = grid.blocked(operation, grid.protected_range(cells))
        return refusal[0] if refusal is not None else None

    def update_protection_ui(self):
        """Disable forbidden actions; reflect protection state."""
        grid = self.grid()
        sheet = grid.sheet if grid is not None else None
        protected = sheet is not None and sheet.protection is not None
        for name in GUARDED:
            enabled = self._blocked_reason(name) is None
            if enabled and name in DECIMAL_STEPS:
                enabled = self._decimals_format(DECIMAL_STEPS[name]) is not None
            self.lookup_action(name).set_enabled(enabled)
        self._update_hide_actions()
        self.lookup_action("protect-sheet").set_state(GLib.Variant.new_boolean(protected))
        self.lookup_action("protect-sheet").set_enabled(sheet is not None)
        locked = grid is not None and protection_checks.is_locked(sheet, *grid.selection.active)
        rules = self.toolbar.rules.props
        rules.has_locked, rules.has_unlocked = (
            grid.locked_and_unlocked() if grid is not None else (False, True)
        )
        self.lookup_action("protect-workbook").set_state(
            GLib.Variant.new_boolean(self.workbook.protection is not None)
        )
        can_format = (
            not protected
            or grid.blocked(Operation.FORMAT, grid.protected_range(ProtectedCells.SELECTION))
            is None
        )
        for widget in (
            self.toolbar.numbers_group,
            self.toolbar.font_group,
            self.toolbar.cells.borders_button,
            self.toolbar.text.valign_button,
        ):
            widget.set_sensitive(can_format)
        if grid is not None:
            self.formula_bar.editable = not locked and not self._spilled_formula
        for tab_sheet, page in self._pages.items():
            page.set_icon(self._tab_icon(tab_sheet))

    def _insert_image_dialog(self) -> None:
        """Pick a picture file and insert it at the active cell."""
        grid = self.grid()
        if grid is None or not self._finish_edit():
            return

        def loaded(file, result):
            name = file.get_basename()
            try:
                _ok, data, _etag = file.load_contents_finish(result)
            except GLib.Error as e:
                self.toast(_("Could not open “{name}”: {error}").format(name=name, error=e.message))
                return
            data = bytes(data)
            kind = image_type(data)
            image, converted = images.insertable(Image(data, kind)) if kind else (None, False)
            if image is None or not grid.insert_image(image):
                self.toast(_("“{name}” is not a picture Exqui can show").format(name=name))
            elif converted:
                self.toast(_("Inserted image was converted to PNG").format(name=name))

        self._ask_open_file(self.image_dialog, lambda file: file.load_contents_async(None, loaded))

    def _circle_invalid(self, on: bool) -> None:
        """Circle cells failing data validation (all sheets)."""
        self.lookup_action("circle-invalid").set_state(GLib.Variant.new_boolean(on))
        for grid in self._grids.values():
            grid.circle_invalid = on
            grid.queue_draw()

    def _selected_drawing(self, pictures_only: bool = False):
        """(grid, selected drawing) of the shown sheet, or (None, None); pictures_only:
        charts count as none selected."""
        grid = self.grid()
        d = grid.selected_drawing() if grid is not None else None
        if d is None or (pictures_only and d.image is None):
            return None, None
        return grid, d

    def _run(self, build) -> bool:
        """Execute build() (command, or None: nothing to do); OperationError as toast.
        True if it ran."""
        try:
            command = build()
        except OperationError as e:
            self.toast(str(e))
            return False
        if command is not None:
            self.document.execute(command)
        return True

    def _chart_to_sheet(self) -> None:
        """Move the selected chart to a new chart sheet after this one."""
        grid, drawing = self._selected_drawing()
        if drawing is None or drawing.chart is None or not grid.allowed(Operation.DRAWING):
            return
        try:
            command, sheet = book_ops.chart_to_sheet(self.workbook, grid.sheet, grid.drawing)
        except OperationError as e:
            self.toast(str(e))
            return
        grid.select_drawing(None)
        self.document.execute(command)
        self.tab_view.set_selected_page(self._pages[sheet])

    def _chart_to_worksheet(self, name: str) -> None:
        """Move the shown chart sheet's chart to worksheet `name` at its active cell,
        removing the chart sheet."""
        page = self.tab_view.get_selected_page()
        chart_sheet = self._sheet_of(page) if page is not None else None
        target = self.workbook.sheet_by_name(name)
        if chart_sheet is None or chart_sheet.chart is None or target is None:
            return
        grid = self._grids[target]
        r, c = grid.selection.active
        size = (CHART_WIDTH, CHART_HEIGHT)
        if not self._run(
            lambda: book_ops.chart_to_worksheet(self.workbook, chart_sheet, target, r, c, size)
        ):
            return
        self.tab_view.set_selected_page(self._pages[target])
        grid.select_drawing(len(target.drawings) - 1)

    def _on_validation_failed(self, grid, rule) -> None:
        """Ask whether to keep a value that breaks `rule`; the grid acts on the answer."""
        alert = ValidationAlert(rule)
        alert.connect("response", lambda _a, response: grid.validation_response(response))
        alert.connect("closed", lambda _a: grid.validation_closed())
        alert.present(self)

    def _on_drawing_selected(self, grid) -> None:
        """Enable link actions per the selected picture."""
        self._update_sidebar()
        d = grid.selected_drawing()
        has_link = d is not None and d.link is not None
        self.lookup_action("drawing-open-link").set_enabled(has_link)
        self.lookup_action("drawing-remove-link").set_enabled(
            has_link and grid.allowed(Operation.DRAWING)
        )

    def _drawing_crop(self) -> None:
        grid, d = self._selected_drawing(pictures_only=True)
        if d is None:
            return
        dialog = CropDialog(d.crop)
        dialog.connect("cropped", lambda _d, *crop: grid.crop_drawing(crop))
        dialog.present(self)

    def _drawing_border(self) -> None:
        grid, d = self._selected_drawing(pictures_only=True)
        if d is None:
            return
        dialog = PictureBorderDialog(d.border)
        dialog.connect(
            "chosen",
            lambda _d, color, width: grid.set_drawing_border((color, width) if color else None),
        )
        dialog.present(self)

    def _drawing_link(self) -> None:
        if self._selected_drawing(pictures_only=True)[1] is not None:
            LinkDialog(self, picture=True).present(self)

    def _open_drawing_link(self) -> None:
        grid, d = self._selected_drawing()
        if d is not None and d.link is not None:
            self.open_link(d.link.target, grid.sheet)

    def _drawing_alt_text(self) -> None:
        grid, drawing = self._selected_drawing()
        if drawing is None:
            return
        dialog = AltTextDialog(drawing.alt_text)
        present_alert(dialog, self, {"save": lambda: grid.set_drawing_alt_text(dialog.text)})

    def _set_lock(self, locked: bool) -> None:
        """Lock (protecting the sheet) or unlock the selection."""
        grid = self.grid()
        if grid is not None:
            grid.execute_command(
                sheet_ops.set_cell_protection(grid.sheet, grid.selection.ranges, locked=locked)
            )

    def _set_zoom(self, percent: int) -> None:
        """Zoom all sheets; updates the zoom button."""
        self._zoom = percent
        self.lookup_action("zoom").set_state(GLib.Variant.new_string(str(percent)))
        self.zoom_button.set_label(f"{percent}%")
        for grid in self._grids.values():
            grid.set_zoom(percent / 100)

    def _step_zoom(self, step: int) -> None:
        """Next zoom level up (step > 0) or down."""
        if step > 0:
            bigger = [z for z in ZOOM_LEVELS if z > self._zoom]
            if bigger:
                self._set_zoom(bigger[0])
        else:
            smaller = [z for z in ZOOM_LEVELS if z < self._zoom]
            if smaller:
                self._set_zoom(smaller[-1])

    def _sheet_protection_dialog(self):
        grid = self.grid()
        if grid is None or not self._finish_edit():
            return
        ProtectDialog(self, grid.sheet).present(self)
        self.update_protection_ui()  # the action state changes only with the model

    def _toggle_workbook_protection(self):
        if not self._finish_edit():
            return
        if self.workbook.protection is None:
            self.document.execute(SetWorkbookProtection(WorkbookProtection()))
        else:
            unprotect(self, self.workbook.protection, SetWorkbookProtection(None))
        self.update_protection_ui()

    def _setup_toolbar_groups(self):
        entries = {entry.props.section: entry for entry in self.section_entries}
        for section in self.toolbar.sections():
            action = _setting_action(f"collapse-{section.props.section}-buttons", default=False)
            action.connect(
                "notify::state",
                lambda a, _p, s=section: s.set_property("collapsed", a.get_state().get_boolean()),
            )
            self.add_action(action)
            section.props.collapsed = action.get_state().get_boolean()
            section.bind_property(
                "collapsed",
                entries[section.props.section],
                "collapsed",
                GObject.BindingFlags.SYNC_CREATE,
            )
            connect_weak(section.summary, "notify::active", self._on_section_menu)

    # tooltips of the last-used border button
    _BORDER_LABELS = {
        "none": _("No Borders"),
        "all": _("All Borders"),
        "outside": _("Outside Borders"),
        "inside": _("Inside Borders"),
        "inside-vertical": _("Vertical Inside Borders"),
        "inside-horizontal": _("Horizontal Inside Borders"),
        "vertical": _("Vertical Borders"),
        "horizontal": _("Horizontal Borders"),
        "top": _("Top Border"),
        "bottom": _("Bottom Border"),
        "left": _("Left Border"),
        "right": _("Right Border"),
        "diagonal-down": _("Diagonal Down Border"),
        "diagonal-up": _("Diagonal Up Border"),
        "diagonal-cross": _("Diagonal Cross Borders"),
    }

    def _go_to_cell(self) -> None:
        """Focus the name box; from the name box or search/replace entry: next match
        (opens the search if inactive)."""
        bar = self.formula_bar
        if bar.search_has_focus() or bar.name_box_has_focus():
            self.find_step(backwards=False)
        else:
            self.formula_bar.focus_name_box()

    def _panes(self) -> list[Gtk.Widget]:
        """Focus cycle order: sheet, sidebar, tabs, toolbar, formula bar (Excel: sheet, status
        bar, ribbon)."""
        return [
            self.tab_view,
            self.sidebar,
            self.sheet_switcher,
            self.toolbar,
            self.formula_bar,
        ]

    def _cycle_pane(self, step: int) -> None:
        """Focus the next/previous pane that takes focus; not while editing a cell or with
        focus in a dialog or popover."""
        focus = self.get_focus()
        if focus is not None and (
            focus.get_ancestor(Adw.Dialog) is not None
            or focus.get_ancestor(Gtk.Popover) is not None
        ):
            return
        grid = self.grid()
        if grid is not None and grid.editing:
            return
        panes = self._panes()
        current = next(
            (i for i, pane in enumerate(panes) if focus is not None and focus.is_ancestor(pane)),
            None,
        )
        if current is None:  # focus elsewhere (header bar, nothing): start from the sheet
            current = 0 if step < 0 else len(panes) - 1
        for k in range(1, len(panes) + 1):
            if self._focus_pane(panes[(current + step * k) % len(panes)]):
                return

    def _focus_pane(self, pane: Gtk.Widget) -> bool:
        if not pane.is_drawable():
            return False
        if pane is self.tab_view:
            grid = self.grid()
            if grid is not None:
                return grid.grab_focus()
            page = self.tab_view.get_selected_page()
            return page is not None and page.get_child().child_focus(Gtk.DirectionType.TAB_FORWARD)
        return pane.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _apply_borders(self, preset: str) -> None:
        """Apply a border preset with the chosen line; it becomes the repeat preset."""
        grid = self.grid()
        if grid is not None:
            grid.apply_borders(preset, None if preset == "none" else self._border_spec())
        if preset in self._BORDER_LABELS and preset != self._last_border:
            self._last_border = preset
            button = self.toolbar.cells.last_border_button
            button.set_icon_name(f"exqui-border-{preset}-symbolic")
            button.set_tooltip_text(self._BORDER_LABELS[preset])

    def _active_note_shown(self) -> bool:
        action = self.lookup_action("show-active-note")
        return action is None or action.get_state().get_boolean()

    def _on_show_note_changed(self) -> None:
        show = self._active_note_shown()
        for grid in self._grids.values():
            grid.show_active_note = show
            grid.queue_draw()

    def _hide_lines(self, axis: Axis, hide: bool):
        grid = self.grid()
        if grid is not None:
            grid.hide_lines(axis, hide)  # refusals are shown by the grid

    def _toggle_merge(self):
        grid = self.grid()
        if grid is None:
            return
        if grid.selection.range.is_cell and not grid.sheet.merge_at(*grid.selection.active):
            self.toast(_("Select several cells to merge them"))
            return
        if grid.toggle_merge():
            self.toast(_("Merged cells keep only the top-left value"), undo=True)

    def _insert_or_delete_lines(self, insert: bool):
        grid = self.grid()
        if grid is None:
            return
        mode = grid.selection.mode
        if mode == SelectionMode.COLS:
            grid.insert_lines(Axis.COL, after=False) if insert else grid.delete_lines(Axis.COL)
        elif mode == SelectionMode.ROWS:
            grid.insert_lines(Axis.ROW, after=False) if insert else grid.delete_lines(Axis.ROW)
        else:
            self.toast(_("Select whole rows or columns to insert or delete them"))

    def _undo(self):
        grid = self.grid()
        if grid is not None and grid.editing:
            grid.cancel_edit()
        if not self.document.undo():
            self.toast(_("Nothing to undo"))

    def _redo(self):
        grid = self.grid()
        if grid is not None and grid.editing:
            grid.cancel_edit()
        self.document.redo()

    # ---------------------------------------------------------- workbook

    def set_document(
        self,
        document: Document,
        file: Gio.File | None,
        title_hint: str | None = None,
        origin: Gio.File | None = None,
        csv_format=None,
        etag: str | None = None,
    ):
        """Show the document saved in file. etag: of file, else origin, as read; origin:
        imported from; csv_format: file is a CSV of the first sheet."""
        self._new_change = None
        if self._toast_change is not None:
            self._last_toast.dismiss()
        self.document = document
        self.workbook = workbook = document.workbook
        self.file = file
        self._etag = etag if file is not None else None
        self.origin = origin if file is None else None
        self._origin_etag = etag if file is None else None
        self.title_hint = title_hint
        self.csv_format = csv_format
        self.csv_sheet = workbook.sheets[0] if csv_format is not None else None
        self._csv_accepted = ()
        self._syncing = True
        try:
            for sheet, page in list(self._pages.items()):
                grid = self._grids.pop(sheet, None)  # chart sheets have none
                if grid is not None:
                    grid.detach()
                self.tab_view.close_page(page)
            self._pages.clear()
            self._chart_views.clear()
            self._peeked = None
        finally:
            self._syncing = False
        for content in (self.chart_sidebar, self.conditional_sidebar, self.pivot_sidebar):
            content.clear()  # they keep the last workbook
        self.scenario_sidebar.reset()
        self._document_signals.set_target(document)
        self._history_signals.set_target(document.history)
        self._history_bindings.set_source(document.history)
        self._sync_tabs()
        self.tab_view.set_selected_page(self._pages[workbook.visible_sheets()[0]])
        self._update_title()
        source = file or origin
        self._start_links(source.get_path() if source is not None else None)
        self._watch_file()
        self._pivot_refresher.set_document(document)
        self._update_cell_ui()

    def is_pristine(self) -> bool:
        wb, history = self.workbook, self.document.history
        return (
            self.file is None
            and not history.can_undo
            and not history.can_redo
            and len(wb.sheets) == 1
            and not wb.sheets[0].cells
        )

    def _release(self) -> None:
        """Untie this closing window from process-wide state (StyleManager, clipboard) and
        the workbook from it; late background results check `_closed`."""
        if self._closed:
            return
        self._closed = True
        self._unwatch_file()
        self._unwatch_links()
        dialog = self.get_visible_dialog()
        if dialog is not None:  # e.g. DocumentDialog stops listening to the document
            dialog.force_close()
        self._grid_signals.set_target(None)
        self._pivot_refresher.stop()
        self._new_change_over.remove()
        for grid in self._grids.values():
            grid.detach()
        self._document_signals.set_target(None)
        self._history_signals.set_target(None)
        self._history_bindings.set_source(None)
        state = GridView.clipboard_state
        if state is not None and state.sheet in self.workbook.sheets:
            GridView.clipboard_state = None

    def _on_workbook_changed(self, cs: ChangeSet):
        self._pivot_refresher.changed(cs)
        self.pivot_sidebar.data_changed(cs)
        if cs.structure:
            self._sync_tabs()
        # a formula may name another workbook
        links_edited = cs.structure or any("]" in sheet.raw(r, c) for sheet, r, c in cs.cells)
        if self.links_changed_banner.get_revealed():
            if not external.has_external_refs(self.workbook):
                self.links_changed_banner.set_revealed(False)
        elif links_edited:
            self._update_links_banner(new_only=True)
        if links_edited or self._link_monitors:
            self._watch_links()
        for grid in self._grids.values():
            grid.on_model_changed(cs)
        for chart_view in self._chart_views.values():
            chart_view.refresh()
        if self._search_active():
            self._update_search(select=False)
        self._update_cell_ui()

    @property
    def local_path(self) -> str | None:
        """Local path of `file` (None: untitled, or a location without one)."""
        return self.file.get_path() if self.file is not None else None

    def _update_title(self):
        """Window title, subtitle and Save tooltip: file name, folder, modified mark."""
        hist = self.document.history
        if self.file is not None:
            title = gfile.basename(self.file)
            subtitle = gfile.folder(self.file)
            home = os.path.expanduser("~")
            if subtitle == home or subtitle.startswith(home + os.sep):
                subtitle = "~" + subtitle[len(home) :]
        else:
            title = self.title_hint or _("Untitled Workbook")
            subtitle = ""
        if hist.modified:
            title = "• " + title
        self.set_title(title)
        self.window_title.set_subtitle(subtitle)
        where = f" ({subtitle})" if subtitle else ""
        self.save_button.set_tooltip_text(
            _("Save {title}{where} (Ctrl+S)").format(title=title, where=where)
        )

    # -------------------------------------------------------------- tabs

    def grid(self) -> GridView | None:
        """Grid of the shown sheet (None for chart sheets)."""
        sheet = self._sheet_of(self.tab_view.get_selected_page())
        return self._grids.get(sheet) if sheet is not None else None

    def current_sheet(self) -> Sheet | None:
        return self._sheet_of(self.tab_view.get_selected_page())

    @staticmethod
    def _tab_icon(sheet: Sheet):
        if sheet.hidden:
            return Gio.ThemedIcon.new("exqui-eye-closed-symbolic")
        if sheet.protection:
            return Gio.ThemedIcon.new("exqui-lock-symbolic")
        if sheet.chart is not None:
            return Gio.ThemedIcon.new("exqui-chart-symbolic")
        return None

    def _sheet_of(self, page: Adw.TabPage | None) -> Sheet | None:
        for sheet, p in self._pages.items():
            if p is page:
                return sheet
        return None

    def refresh_pivots(self) -> None:
        """Recompute all pivot tables now (after their definitions changed)."""
        self._pivot_refresher.refresh_now()

    def _pivot_problems(self, names: list[str]) -> None:
        self.toast(
            ngettext(
                "Pivot table “{names}” was not updated: other cells are in the way or its "
                "source cannot be read",
                "Pivot tables {names} were not updated: other cells are in the way or their "
                "sources cannot be read",
                len(names),
            ).format(names="“" + "”, “".join(names) + "”" if len(names) > 1 else names[0])
        )

    def select_sheet(self, sheet: Sheet) -> None:
        """Show the sheet's tab (it must have one)."""
        self.tab_view.set_selected_page(self._pages[sheet])

    def _show_range(self, sheet: Sheet, rng: Range) -> None:
        """Switch to the sheet, select rng there and focus the grid."""
        self.tab_view.set_selected_page(self._pages[sheet])
        grid = self._grids.get(sheet)
        if grid is not None:  # None for chart sheets
            grid.select_range(rng)
            grid.grab_focus()

    def _tab_sheets(self) -> list[Sheet]:
        """Sheets with a tab: visible ones and the peeked hidden one."""
        return [s for s in self.workbook.sheets if not s.hidden or s is self._peeked]

    def _sync_tabs(self):
        if self._peeked is not None and (
            self._peeked not in self.workbook.sheets or not self._peeked.hidden
        ):
            self._peeked = None  # deleted or unhidden
        self._syncing = True
        try:
            # hidden sheets have no tab, except the peeked one
            sheets = self._tab_sheets()
            for sheet in [s for s in self._pages if s not in sheets]:
                grid = self._grids.pop(sheet, None)
                if grid is not None:
                    grid.detach()
                self._chart_views.pop(sheet, None)
                self.tab_view.close_page(self._pages.pop(sheet))
            for i, sheet in enumerate(sheets):
                page = self._pages.get(sheet)
                if page is None and sheet.chart is not None:
                    chart_view = ChartSheetView()
                    chart_view.bind(self.workbook, sheet, self.locale)
                    page = self.tab_view.insert(chart_view, i)
                    page.set_icon(self._tab_icon(sheet))
                    self._pages[sheet] = page
                    self._chart_views[sheet] = chart_view
                elif page is None:
                    view = SheetView()
                    grid = view.grid
                    grid.bind(self.document, sheet, self.locale)
                    grid.set_zoom(self._zoom / 100)
                    grid.show_active_note = self._active_note_shown()
                    circle = self.lookup_action("circle-invalid")  # None while starting
                    grid.circle_invalid = circle is not None and circle.get_state().get_boolean()
                    page = self.tab_view.insert(view, i)
                    self._pages[sheet] = page
                    self._grids[sheet] = grid
                elif self.tab_view.get_page_position(page) != i:
                    self.tab_view.reorder_page(page, i)
                page.set_title(sheet.name)
                page.set_icon(self._tab_icon(sheet))
        finally:
            self._syncing = False
        # pages inserted while syncing may be selected before they are known
        self._grid_signals.set_target(self.grid())
        self._update_hidden_sheets()

    @Gtk.Template.Callback()
    def on_focus_widget(self, *_):
        """The grid gets the focus when a toolbar, main, selection or sidebar menu or a dialog opened from
        them closes. GTK would focus the menu's button, where the grid's shortcuts do not work."""
        focus, last = self.get_focus(), self._last_focus_ref and self._last_focus_ref()
        if focus is None:
            return
        self._last_focus_ref = focus.weak_ref()
        button = self._focused_menu_button()
        if button is None or last is None:
            return
        from_menu = (
            last.get_ancestor(Gtk.Popover) is not None
            and last.get_ancestor(Gtk.MenuButton) is button
        )
        if from_menu or last.get_ancestor(Adw.Dialog) is not None:
            self._focus_grid()

    def _focused_menu_button(self) -> Gtk.MenuButton | None:
        focus = self.get_focus()
        button = focus.get_ancestor(Gtk.MenuButton) if focus is not None else None
        if button is None or not (
            button in (self.main_menu_button, self.selection_button, self.sidebar.page_button)
            or button.is_ancestor(self.toolbar)
        ):
            return None
        return button if focus.get_ancestor(Gtk.Popover) is None else None

    def _focus_grid(self) -> None:
        grid = self.grid()
        if grid is not None and not grid.editing:
            grid.grab_focus()

    def _on_section_menu(self, button, _pspec):
        """Menus with only disabled entries never have the focus, see on_focus_widget."""
        if not button.get_active():
            self.document.preview.confirm()
            GLib.idle_add(weak_callback(self._on_section_menu_closed), button.weak_ref())

    def _on_section_menu_closed(self, button_ref) -> bool:
        button = self._focused_menu_button()
        if button is not None and button is button_ref():
            self._focus_grid()
        return GLib.SOURCE_REMOVE

    @Gtk.Template.Callback()
    def on_visible_dialog(self, *_):
        dialog = self.get_visible_dialog()
        if dialog is not None:
            self.toolbar.close_popovers()
        if dialog is not None and not getattr(dialog, "_exqui_dispose_on_close", False):
            dialog._exqui_dispose_on_close = True
            dialog.connect("closed", dispose_later)  # else closed dialogs are never freed

    @Gtk.Template.Callback()
    def on_page_selected(self, *_):
        self._grid_signals.set_target(self.grid())
        if self._syncing:
            return
        if self._peeked is not None and self.current_sheet() is not self._peeked:
            GLib.idle_add(self._end_peek)  # not while the tab view switches pages
        grid = self.grid()
        if grid is not None and not self._jumping_to_match:
            grid.grab_focus()
        self._update_cell_ui()

    @Gtk.Template.Callback()
    def on_close_page(self, view, page):
        if self._syncing:
            view.close_page_finish(page, True)
            return Gdk.EVENT_STOP
        view.close_page_finish(page, False)
        self._delete_sheet(self._sheet_of(page))
        return Gdk.EVENT_STOP

    @Gtk.Template.Callback()
    def on_page_reordered(self, view, page, position):
        if self._syncing:
            return
        sheet = self._sheet_of(page)
        if sheet is None:
            return
        tabs = self._tab_sheets()
        if not self._run(lambda: book_ops.move_sheet_to_tab(self.workbook, sheet, position, tabs)):
            GLib.idle_add(self._sync_tabs)  # back to the old order

    @Gtk.Template.Callback()
    def on_setup_menu(self, _view, page):
        self._menu_page = page  # None: closed, the sheet menu is for the selected page
        self._update_hide_actions()

    def _update_hide_actions(self):
        sheet = self._menu_sheet()
        hidden = sheet is not None and sheet.hidden
        allowed = self._blocked_reason("hide-sheet") is None
        self.lookup_action("hide-sheet").set_enabled(allowed and sheet is not None and not hidden)
        self.lookup_action("unhide-sheet").set_enabled(allowed and hidden)

    def _end_peek(self) -> bool:
        if self._peeked is not None and self.current_sheet() is not self._peeked:
            self._peeked = None
            self._sync_tabs()
        return GLib.SOURCE_REMOVE

    def _update_hidden_sheets(self):
        self.sheet_switcher.set_hidden_sheets([s.name for s in self.workbook.sheets if s.hidden])

    def _menu_sheet(self) -> Sheet | None:
        page = self._menu_page or self.tab_view.get_selected_page()
        return self._sheet_of(page) if page is not None else None

    @Gtk.Template.Callback()
    def on_create_tab(self, _overview) -> Adw.TabPage:
        """Add a sheet; the overview shows the returned page."""
        self.add_sheet()
        return self.tab_view.get_selected_page()

    def add_sheet(self):
        grid = self.grid()
        if grid is not None and grid.editing and not grid.commit_edit():
            return
        sheet = Sheet(self.workbook.unique_sheet_name())
        index = (
            self.workbook.sheets.index(grid.sheet) + 1
            if grid is not None
            else len(self.workbook.sheets)
        )
        self.document.execute(AddSheet(sheet, index))
        self.tab_view.set_selected_page(self._pages[sheet])

    def _delete_sheet(self, sheet: Sheet | None):
        self._menu_page = None
        if sheet is None:
            return
        if not self._run(lambda: book_ops.delete_sheet(self.workbook, sheet)):
            return
        self.toast(_("Deleted sheet “{name}”").format(name=sheet.name), undo=True)

    def _hide_sheet(self):
        sheet = self._menu_sheet()
        self._menu_page = None
        if sheet is None or sheet.hidden:
            return
        self._run(lambda: book_ops.hide_sheet(self.workbook, sheet))

    def _unhide_sheet(self):
        sheet = self._menu_sheet()
        self._menu_page = None
        if sheet is not None and sheet.hidden:
            self.document.execute(HideSheet(sheet, False))

    def _show_sheet(self, name: str):
        sheet = self.workbook.sheet_by_name(name)
        if sheet is None or not sheet.hidden:
            return
        self._peeked = sheet
        self._sync_tabs()
        self.tab_view.set_selected_page(self._pages[sheet])

    def _rename_sheet_dialog(self):
        sheet = self._menu_sheet()
        self._menu_page = None
        if sheet is None:
            return
        dialog = RenameDialog(sheet.name)

        def rename():
            name = dialog.name
            if not name or name == sheet.name:
                return
            problem = self.workbook.sheet_name_problem(name, sheet)
            if problem is not None:
                self.toast(problem)
                return
            self.document.execute(RenameSheet(sheet, name))

        present_alert(dialog, self, {"rename": rename})
        dialog.entry.grab_focus()

    # ------------------------------------------------ formula bar & co.

    # Toolbar font/color signals
    @Gtk.Template.Callback()
    def on_font_family(self, _toolbar):
        self._on_font_family(self.toolbar.font.font_button, None)

    @Gtk.Template.Callback()
    def on_font_size(self, _toolbar):
        self._on_font_size(self.toolbar.font.font_size)

    @Gtk.Template.Callback()
    def on_color(self, _toolbar, attr: str):
        font = self.toolbar.font
        self._on_color(font.bg_color if attr == "bg" else font.fg_color, None, attr)

    @Gtk.Template.Callback()
    def on_close_request(self, window):
        return self._on_close_request(window)

    def _on_grid_message(self, _grid, message: str) -> None:
        self.toast(message)

    def _on_grid_link(self, grid, target: str) -> None:
        self.open_link(target, grid.sheet)

    def _on_grid_zoom(self, _grid, step: int) -> None:
        self._step_zoom(step)

    def _on_document_changed(self, _document, cs: ChangeSet) -> None:
        self._on_workbook_changed(cs)

    def _on_preview_dropped(self, _document) -> None:
        grid = self.grid()
        if grid is not None:
            grid.filter_popover.popdown()  # it still shows the dropped filter
        self.toast(_("Change dropped because of another user's edit"))

    def _on_history_changed(self, history) -> None:
        self._update_title()
        if history.previewing or history.state != self._undo_toast_state:
            self._dismiss_undo_toast()  # undo is about something else now
        if self._toast_change is not None and not history.is_applied(self._toast_change):
            self._last_toast.dismiss()

    def _on_document_applied(self, document, _command) -> None:
        """Toasts until the main loop goes on are about this change."""
        self._new_change = document.history.state
        self._new_change_over.add_idle(weak_callback(self._forget_new_change))

    def _forget_new_change(self) -> None:
        self._new_change = None

    def _on_grid_selection(self, _grid):
        self._update_cell_ui()

    def _on_grid_edit(self, _grid, text):
        self.formula_bar.set_formula_text(text)

    def _update_cell_ui(self):
        grid = self.grid()
        self._update_sidebar()
        self.lookup_action("add-name").set_enabled(grid is not None)
        self.selection_button.set_visible(grid is not None)
        if grid is None:
            self._clear_cell_ui()
            self.update_protection_ui()  # e.g. workbook structure on chart sheets
            return
        self._updating_ui = True
        try:
            r, c = grid.selection.active
            sheet = grid.sheet
            self.lookup_action("filter").set_state(GLib.Variant.new_boolean(grid.filter_shown()))
            name = self._name_for_selection(grid)
            frozen, merged = grid.frozen_and_merged()
            self.lookup_action("freeze").set_state(GLib.Variant.new_boolean(frozen))
            self.lookup_action("merge").set_state(GLib.Variant.new_boolean(merged))
            # a spilled value shows its formula, dimmed and read-only
            anchor = sheet.spilled.get((r, c)) if not sheet.raw(r, c) else None
            self._spilled_formula = anchor is not None
            r, c = anchor or (r, c)
            text = None if grid.editing else edit_text(sheet.cell(r, c), self.locale)
            r, c = grid.selection.active
            style = sheet.style(r, c)
            self.formula_bar.show_cell(
                name or grid.active_cell_name(),
                name is not None,
                text,
                self._spilled_formula,
            )
            for attr in TOGGLED_STYLES:
                self.lookup_action(attr).set_state(GLib.Variant.new_boolean(getattr(style, attr)))
            self.lookup_action("align").set_state(GLib.Variant.new_string(style.align))
            self.lookup_action("valign").set_state(GLib.Variant.new_string(style.valign))
            self._update_status()
            self.toolbar.show_cell(
                style,
                self._base_font(grid),
                filtered=grid.filter_shown(),
                in_table=tables.table_at(sheet, r, c) is not None,
            )
            self.formula_bar.locked = protection_checks.blocks_editing(sheet, r, c)
            self.update_protection_ui()
        finally:
            self._updating_ui = False

    def _clear_cell_ui(self) -> None:
        """Blank the cell UI (chart sheets)."""
        self._updating_ui = True
        try:
            self.formula_bar.clear()
        finally:
            self._updating_ui = False

    def _on_selection_menu(self, button) -> None:
        """Before the menu opens: the grid's context menu for the current selection."""
        grid = self.grid()
        if grid is None or not self._finish_edit():
            button.set_popover(None)  # stays closed while the edit is invalid
            button.popdown()
            return
        self.selection_menu.set_menu_model(grid.selection_menu())
        button.set_popover(self.selection_menu)

    def _update_status(self) -> None:
        """Search or filter status, else the selection statistics."""
        grid = self.grid()
        text = self._search_status or (grid.filter_status() if grid else "")
        if text:
            self.selection_indicator.show_text(text)
        else:
            self.selection_indicator.show_stats(grid.selection_stats() if grid else None)

    # ------------------------------------------- adaptive layout & search

    @Gtk.Template.Callback()
    def on_narrow(self, *_args):
        self._narrow = True
        self.lookup_action("print-from-menu").set_enabled(True)
        self.formula_bar.remove(self.formula_bar.name_group)
        self.name_box_slot.set_child(self.formula_bar.name_group)
        self._update_toolbar_visibility()

    @Gtk.Template.Callback()
    def on_wide(self, *_args):
        self._narrow = False
        self.lookup_action("print-from-menu").set_enabled(False)
        self.name_box_slot.set_child(None)
        self.formula_bar.prepend(self.formula_bar.name_group)
        self._update_toolbar_visibility()

    def _update_toolbar_visibility(self):
        """Narrow: replace row hides the toolbar, search shows its status instead of the name box
        (fits 360x294)."""
        replacing = self.lookup_action("search-replace").get_state().get_boolean()
        self.formula_bar.reference_visible = not (self._narrow and self._search_active())
        self.selection_slot.set_visible(not self._narrow or self._search_active())
        self.toolbar.set_visible(not (self._narrow and replacing))

    @Gtk.Template.Callback()
    def on_search_changed(self, _bar):
        self._update_search(select=True)

    @Gtk.Template.Callback()
    def on_search_next(self, _bar):
        self.find_step(backwards=False)

    @Gtk.Template.Callback()
    def on_search_previous(self, _bar):
        self.find_step(backwards=True)

    @Gtk.Template.Callback()
    def on_search_stop(self, _bar):
        self.set_search(False)

    @Gtk.Template.Callback()
    def on_replace_activate(self, _bar):
        self.replace_one()

    def _focus_grid(self):
        grid = self.grid()
        if grid is not None and not grid.editing:
            grid.grab_focus()

    # ------------------------------------------- name box & formula bar

    @Gtk.Template.Callback()
    def on_name_box(self, _bar, text: str):
        """Go to a range, name or table, else define a new name for the selection."""
        grid = self.grid()
        if grid is None:
            return
        text = text.strip()
        try:
            rng = Range.parse(text)
        except ValueError:
            rng = None
        qualified = names.parse_qualified(self.workbook, text) if rng is None else None
        if rng is not None:
            grid.select_range(rng)
            grid.grab_focus()
        elif qualified is not None:
            self._goto_or_define_sheet_name(grid, *qualified)
        elif names.lookup(self.workbook, grid.sheet, text) is not None:
            self.goto_name(text)
        elif (found := tables.find(self.workbook, text))[1] is not None:
            sheet, table = found
            self._show_range(sheet, table.data)
        elif is_valid_name(text):
            target = target_for_range(grid.sheet.name, grid.selection.range)
            self.document.execute(SetName(text, target))
            self.toast(
                _("Defined name “{name}” for {target}").format(
                    name=text, target=to_formula(target, self.locale)[1:]
                )
            )
            grid.grab_focus()
        else:
            self.toast(_("“{text}” is neither a cell reference nor a valid name").format(text=text))

    def _goto_or_define_sheet_name(self, grid, sheet, name: str) -> None:
        """Go to sheet's local name, or define it (sheet scope) for the selection."""
        defined = sheet.names.get(name.casefold())
        if defined is not None:
            self.goto_name(defined.name, defined)
            return
        target = target_for_range(grid.sheet.name, grid.selection.range)
        self.document.execute(SetName(name, target, scope=sheet))
        self.toast(
            _("Defined name “{name}” of sheet “{sheet}” for {target}").format(
                name=name, sheet=sheet.name, target=to_formula(target, self.locale)[1:]
            )
        )
        grid.grab_focus()

    def _toggle_filter(self) -> None:
        grid = self.grid()
        if grid is not None:
            grid.toggle_filter()
            self._update_cell_ui()

    def _set_border_line(self, line: GLib.Variant) -> None:
        self.lookup_action("border-line").set_state(line)
        self.toolbar.cells.show_border_line(line.get_string())

    def _sort(self, descending: bool) -> None:
        grid = self.grid()
        if grid is not None:
            grid.sort_by_column(grid.selection.active[1], descending)

    def _create_table(self) -> None:
        self._table_dialog(create=True)

    def _table_options(self) -> None:
        self._table_dialog(create=False)

    def _table_dialog(self, create: bool) -> None:
        """Options of the table at the active cell; outside tables with `create`: a dialog
        creating one."""
        grid = self.grid()
        if grid is None or not self._finish_edit():
            return
        table = tables.table_at(grid.sheet, *grid.selection.active)
        if table is not None:
            TableOptionsDialog(self, table).present(self)
        elif create:
            TableDialog(self).present(self)

    def _open_active_link(self) -> None:
        grid = self.grid()
        if grid is None:
            return
        link = linking.link_at(self.workbook, grid.sheet, *grid.selection.active)
        if link is not None:
            self.open_link(link.target, grid.sheet)

    def open_link(self, target: str, sheet) -> None:
        """Go to an internal "#" target or open web/e-mail links externally; other schemes
        are refused."""
        if target.startswith("#"):
            try:
                to_sheet, rng = linking.resolve(self.workbook, sheet, target)
            except ValueError as e:
                self.toast(str(e))
                return
            if to_sheet.hidden:
                self.toast(
                    _("The link points to the hidden sheet “{name}”").format(name=to_sheet.name)
                )
                return
            self._show_range(to_sheet, rng)
            return
        if not linking.opens_externally(target):
            self.toast(_("Only web and e-mail links are opened – this link is kept as it is"))
            return
        self.launch_uri(target)

    def launch_uri(self, uri: str) -> None:
        """Open a URI in another app; the only launch point, so tests can stub it."""
        launcher = Gtk.UriLauncher.new(uri)
        launcher.launch(self, None, self._on_link_launched)

    def _on_link_launched(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as e:
            if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                self.toast(_("Could not open the link: {error}").format(error=e.message))

    def goto_name(self, name: str, defined=None):
        """Select a defined name's range (switching sheets); looked up from the current
        sheet unless `defined` is given."""
        grid = self.grid()
        if defined is None:
            defined = names.lookup(self.workbook, grid.sheet if grid else None, name)
        r, c = grid.selection.active if grid is not None else (0, 0)
        found = names.name_range(self.workbook, defined, r, c) if defined else None
        if found is None:
            self.toast(_("“{name}” does not refer to a range").format(name=name))
            return
        sheet, rng = found
        if sheet.hidden:
            self.toast(
                _("“{name}” is on the hidden sheet “{sheet}”").format(name=name, sheet=sheet.name)
            )
            return
        self._show_range(sheet, rng)

    # sidebar, see SidebarMixin

    @Gtk.Template.Callback()
    def bottom_bar_style(self, _view, sidebar_shown: bool) -> Adw.ToolbarStyle:
        return Adw.ToolbarStyle.RAISED_BORDER if sidebar_shown else Adw.ToolbarStyle.FLAT

    @Gtk.Template.Callback()
    def on_sidebar_shown(self, *_args):
        self._on_sidebar_shown()

    @Gtk.Template.Callback()
    def on_name_go_to(self, _sidebar, item):
        self._on_name_go_to(item)

    @Gtk.Template.Callback()
    def on_name_edit(self, _sidebar, item):
        self._on_name_edit(item)

    @Gtk.Template.Callback()
    def on_name_delete(self, _sidebar, item):
        self._on_name_delete(item)

    @Gtk.Template.Callback()
    def on_rules_changed(self, _sidebar, rules: list, label: str):
        self._on_rules_changed(rules, label)

    @Gtk.Template.Callback()
    def on_pivot_apply(self, _sidebar, sheet, old, new, on_new_sheet: bool):
        self._on_pivot_apply(sheet, old, new, on_new_sheet)

    @Gtk.Template.Callback()
    def on_pivot_delete(self, _sidebar, sheet, pivot):
        self._on_pivot_delete(sheet, pivot)

    @Gtk.Template.Callback()
    def on_scenario_show(self, _sidebar, scenario):
        self._on_scenario_show(scenario)

    @Gtk.Template.Callback()
    def on_scenario_save(self, _sidebar, old, new):
        self._on_scenario_save(old, new)

    @Gtk.Template.Callback()
    def on_scenario_delete(self, _sidebar, scenario):
        self._on_scenario_delete(scenario)

    @Gtk.Template.Callback()
    def on_scenario_summary(self, _sidebar, shown: list, positions: list):
        self._on_scenario_summary(shown, positions)

    @Gtk.Template.Callback()
    def on_chart_changed(self, _sidebar, chart):
        self._on_chart_changed(chart)

    def _name_for_selection(self, grid) -> str | None:
        """A name (seen from this sheet) of exactly the selected range."""
        r, c = grid.selection.active
        return names.name_for_range(self.workbook, grid.sheet, grid.selection.range, r, c)

    @Gtk.Template.Callback()
    def on_formula_edited(self, _bar, text: str):
        if self._updating_ui:
            return
        grid = self.grid()
        if grid is not None and grid.editing:
            grid.set_editor_text(text)

    @Gtk.Template.Callback()
    def on_formula_confirmed(self, _bar, text: str, move: bool):
        """Commit text; move: to the next row, else stay."""
        grid = self.grid()
        if grid is None:
            return
        if grid.editing:
            grid.set_editor_text(text)
            grid.commit_edit(move=(1, 0) if move else None)
            return
        r, c = grid.selection.active
        if grid.set_cell_text(r, c, text, on_accepted=grid.grab_focus):
            grid.grab_focus()

    @Gtk.Template.Callback()
    def on_edit_canceled(self, _bar):
        grid = self.grid()
        if grid is not None:
            grid.cancel_edit()
            grid.grab_focus()
        self._update_cell_ui()

    def toast(self, message: str, undo: bool = False):
        """undo: add a button to undo the last change, the next one dismisses the toast."""
        toast = Adw.Toast(title=GLib.markup_escape_text(message), timeout=4)
        if undo:
            toast.set_timeout(5)
            toast.set_button_label(_("Undo"))
            toast.set_action_name("win.undo")
            toast.connect("button-clicked", self._on_toast_button)
        self.show_toast(toast)
        if undo:
            self._undo_toast_state = self._toast_change = self.document.history.state

    def show_toast(self, toast: Adw.Toast):
        """Show a toast, dismiss potential previous toast."""
        if self._last_toast is not None:
            self._last_toast.dismiss()
        self._last_toast = toast
        self._toast_change = self._new_change
        toast.connect("dismissed", self._on_toast_dismissed)
        self.toast_overlay.add_toast(toast)

    def _on_toast_button(self, _toast: Adw.Toast):
        self._focus_grid()  # else the button takes the focus with it

    def _on_toast_dismissed(self, toast: Adw.Toast):
        if self._last_toast is toast:
            self._last_toast = self._undo_toast_state = self._toast_change = None

    def _dismiss_undo_toast(self) -> None:
        if self._undo_toast_state is not None:
            self._last_toast.dismiss()
