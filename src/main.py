import locale
import sys
from contextlib import suppress

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gio, Gtk

from .core.fileio import gfile
from .ui.window.window import ExquiWindow


class ExquiApplication(Adw.Application):
    def __init__(self, version: str):
        super().__init__(
            application_id="io.github.p3732.exqui",
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
            resource_base_path="/io/github/p3732/exqui",
        )
        self.version = version
        self.set_option_context_parameter_string(_("[FILE…]"))
        self.set_option_context_summary(_("Edit spreadsheets."))
        self.set_option_context_description(
            _(
                "Each FILE opens in its own window; a file that is already open is "
                "brought to the foreground.\n"
                "\n"
                "Supported files:\n"
                "  .exqui              Exqui workbook, saved back to the same file\n"
                "  .xlsx, .xlsm        Excel workbook, opened as a copy: saving asks for\n"
                "                      a new Exqui workbook, the original is never changed\n"
                "  .csv, .tsv, .txt    text table, saved back to the same file in its\n"
                "                      format; asks first when the workbook uses what\n"
                "                      CSV cannot hold (formatting, more sheets, …)\n"
                "\n"
                "Without FILE an empty workbook is opened."
            )
        )
        self.create_action("quit", lambda *_: self.quit_all(), ["<primary>q"])
        self.create_action("about", self.on_about_action)
        self.create_action("new-window", lambda *_: self.new_window().present(), ["<primary>n"])
        self.create_action("next-window", lambda *_: self.next_window(), ["<primary>Tab"])
        self.set_accels_for_action("win.open", ["<primary>o"])
        self.set_accels_for_action("win.save", ["<primary>s"])
        self.set_accels_for_action("win.save-as", ["<primary><shift>s"])
        self.set_accels_for_action("win.close", ["<primary>w"])
        self.set_accels_for_action("win.print", ["<primary>p"])
        self.set_accels_for_action("win.find", ["<primary>f"])
        self.set_accels_for_action("win.find-replace", ["<primary>h"])
        # Next Match in the search entries, else focus the name box
        self.set_accels_for_action("win.go-to-cell", ["<primary>g"])
        # focus the next/previous part of the window (sheet, tabs, toolbar, formula bar)
        self.set_accels_for_action("win.next-pane", ["F6"])
        self.set_accels_for_action("win.previous-pane", ["<shift>F6"])

    def new_window(self) -> ExquiWindow:
        return ExquiWindow(application=self)

    def next_window(self) -> None:
        """Raise the least recently used window; repeating cycles through all of them."""
        windows = [w for w in self.get_windows() if isinstance(w, ExquiWindow)]
        if len(windows) > 1:
            windows[-1].present()

    def do_activate(self):
        win = self.props.active_window
        if not win:
            win = self.new_window()
        win.present()

    def do_open(self, files, n_files, hint):
        for file in files:
            self.open_file(file)

    def open_file(self, file: Gio.File | str, origin: ExquiWindow | None = None) -> None:
        """Open a file (or raise its window), reusing `origin` if pristine."""
        file = gfile.as_file(file)
        for win in self.get_windows():
            if isinstance(win, ExquiWindow) and win.file is not None and win.file.equal(file):
                win.present()
                return
        if origin is not None and origin.is_pristine():
            win = origin
        else:
            win = self.new_window()
        win.present()

        def failed():
            # drop a window opened only for this file
            if win is not origin and origin is not None and win.is_pristine():
                win.close()  # pristine: closes without asking, releasing the window

        win.load_file_async(file, failed)

    def quit_all(self):
        for win in list(self.get_windows()):
            win.close()

    def on_about_action(self, *_args):
        about = Adw.AboutDialog(
            application_name="Exqui",
            application_icon="io.github.p3732.exqui",
            developer_name=_("The Exqui Developers"),
            version=self.version,
            license_type=Gtk.License.GPL_3_0,
            comments=_("A spreadsheet editor"),
            website="https://github.com/p3732/exqui/",
            issue_url="https://github.com/p3732/exqui/issues",
        )
        about.present(self.props.active_window)

    def create_action(self, name, callback, shortcuts=None):
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f"app.{name}", shortcuts)


def main(version: str) -> int:
    # user input follows the locale's number/date/currency conventions
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:  # some category's locale is not installed: keep the others
        for category in (
            locale.LC_CTYPE,
            locale.LC_NUMERIC,
            locale.LC_TIME,
            locale.LC_COLLATE,
            locale.LC_MONETARY,
            *([locale.LC_MESSAGES] if hasattr(locale, "LC_MESSAGES") else []),  # not on Windows
        ):
            with suppress(locale.Error):
                locale.setlocale(category, "")
    app = ExquiApplication(version)
    return app.run(sys.argv)
