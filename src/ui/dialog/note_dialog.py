# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell note dialog."""

from gi.repository import Adw, Gio, GLib, Gtk

from ...core.base.address import cell_name
from ...core.editing import sheet_ops


def _author() -> str:
    """Real user name, or "" if unknown."""
    name = GLib.get_real_name()
    return "" if name in ("", "Unknown") else name


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/note_dialog.ui")
class NoteDialog(Adw.Dialog):
    """Active cell's note; saving empty text deletes it."""

    __gtype_name__ = "ExquiNoteDialog"

    text_view: Gtk.TextView = Gtk.Template.Child()
    window_title: Adw.WindowTitle = Gtk.Template.Child()

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.document = window.document
        self.workbook = window.workbook
        grid = window.grid()
        self.sheet = grid.sheet
        self.row, self.col = grid.selection.active
        note = self.sheet.notes.get((self.row, self.col))
        self.set_title(_("Edit Note") if note else _("Add Note"))
        self.window_title.set_title(self.get_title())
        self.window_title.set_subtitle(_("Cell {cell}").format(cell=cell_name(self.row, self.col)))
        if note is not None:
            self.text_view.get_buffer().set_text(note.text)
        actions = Gio.SimpleActionGroup()
        save = Gio.SimpleAction.new("save", None)
        save.connect("activate", lambda *_: self.save())
        actions.add_action(save)
        self.insert_action_group("note", actions)

    def text(self) -> str:
        buffer = self.text_view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def save(self) -> None:
        command = sheet_ops.set_note(self.sheet, self.row, self.col, self.text(), _author())
        if command is not None:
            self.document.execute(command)
        self.close()
